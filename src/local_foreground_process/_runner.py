"""Supervise a single local command. The caller chooses the command and environment."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from typing import Callable, Mapping, Sequence

from ._capture import Capture
from ._windows import WindowsKillJob, _windows_pid_exists, _windows_process_tree

DEFAULT_STREAM_LIMIT = 1024 * 1024
_STOP_OBSERVATION_SEAL = object()


@dataclass(frozen=True)
class ProcessStopObservation:
    """In-process observation, not a serializable grant or remote-writer proof."""

    request_sha256: str
    observation_id: str
    _seal: object = field(default=None, repr=False, compare=False)


def _request_digest(argv: Sequence[str], cwd: str, input_bytes: bytes) -> str:
    return hashlib.sha256(json.dumps(
        [list(argv), cwd, hashlib.sha256(input_bytes).hexdigest()],
        separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")).hexdigest()


def verify_process_stop(
    observation: ProcessStopObservation | None, *,
    argv: Sequence[str], cwd: str, input_bytes: bytes,
) -> bool:
    return bool(
        isinstance(observation, ProcessStopObservation)
        and observation._seal is _STOP_OBSERVATION_SEAL
        and observation.request_sha256 == _request_digest(argv, cwd, input_bytes)
    )


@dataclass(frozen=True)
class SupervisedProcessResult:
    returncode: int | None
    stdout: bytes = field(repr=False)
    stderr: bytes = field(repr=False)
    timed_out: bool
    error_code: str | None
    stop_observation: ProcessStopObservation | None = field(default=None, repr=False)
    stdout_bytes_seen: int = 0
    stderr_bytes_seen: int = 0
    output_limit_exceeded: bool = False

    @property
    def stdout_truncated(self) -> bool:
        return self.stdout_bytes_seen > len(self.stdout)

    @property
    def stderr_truncated(self) -> bool:
        return self.stderr_bytes_seen > len(self.stderr)


class ProcessSupervisionError(OSError):
    """A fixed, non-sensitive supervision failure category."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _failure(reason: str) -> SupervisedProcessResult:
    return SupervisedProcessResult(None, b"", b"", False, reason)


def _limit(n: int, name: str) -> None:
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError(f"{name} must be a non-negative integer")


class SupervisedProcessRunner:
    """Run one argv synchronously with independently drained byte streams."""

    _windows_pid_exists = staticmethod(_windows_pid_exists)
    _windows_process_tree = staticmethod(_windows_process_tree)

    def __init__(
        self,
        popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> None:
        self._popen = popen

    @staticmethod
    def _stop_tree(process: subprocess.Popen[bytes]) -> bool:
        """A gate that failed assignment has no child. POSIX owns a new group."""
        try:
            if os.name == "posix" and isinstance(process, subprocess.Popen):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            elif process.poll() is None:
                process.kill()
            process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return True

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str,
        env: Mapping[str, str] | None,
        input_bytes: bytes,
        timeout_seconds: float | None = None,
        authority_ends_at: float | None = None,
        cancel_event=None,
        observation_interval_seconds: float = 1.0,
        max_stdout_bytes: int = DEFAULT_STREAM_LIMIT,
        max_stderr_bytes: int = DEFAULT_STREAM_LIMIT,
        max_output_bytes: int | None = None,
    ) -> SupervisedProcessResult:
        """Keep each stream's prefix. A combined budget also stops excess output."""
        _limit(max_stdout_bytes, "max_stdout_bytes")
        _limit(max_stderr_bytes, "max_stderr_bytes")
        if max_output_bytes is not None:
            _limit(max_output_bytes, "max_output_bytes")
        if (
            isinstance(argv, (str, bytes))
            or not argv
            or any(not isinstance(item, str) for item in argv)
        ):
            raise ValueError("PROCESS_ARGV_INVALID")
        if not isinstance(cwd, str) or not cwd:
            raise ValueError("PROCESS_CWD_INVALID")
        if not isinstance(input_bytes, bytes):
            raise ValueError("PROCESS_INPUT_INVALID")
        if timeout_seconds is not None and (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("PROCESS_TIMEOUT_INVALID")
        if authority_ends_at is not None and (
            isinstance(authority_ends_at, bool)
            or not isinstance(authority_ends_at, (int, float))
            or not math.isfinite(authority_ends_at)
        ):
            raise ValueError("PROCESS_AUTHORITY_END_INVALID")
        if (
            isinstance(observation_interval_seconds, bool)
            or not isinstance(observation_interval_seconds, (int, float))
            or not math.isfinite(observation_interval_seconds)
            or observation_interval_seconds <= 0
        ):
            raise ValueError("PROCESS_OBSERVATION_INTERVAL_INVALID")
        if cancel_event is not None and not callable(getattr(cancel_event, "is_set", None)):
            raise ValueError("PROCESS_CANCEL_EVENT_INVALID")
        # A revoked/ended scope must not launch merely to terminate immediately.
        if authority_ends_at is not None and time.time() >= authority_ends_at:
            return SupervisedProcessResult(None, b"", b"", False, "PROCESS_AUTHORITY_EXPIRED")
        if cancel_event is not None and cancel_event.is_set():
            return SupervisedProcessResult(None, b"", b"", False, "PROCESS_CANCELLED")

        command = list(argv)
        capture = Capture(max_stdout_bytes, max_stderr_bytes, max_output_bytes)
        native = self._popen is subprocess.Popen
        with ExitStack() as owned:
            job = None
            gate = None
            launch = command
            flags = 0
            startup = {}
            if os.name == "nt":
                flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NEW_CONSOLE
                info = subprocess.STARTUPINFO()
                info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                info.wShowWindow = subprocess.SW_HIDE
                startup["startupinfo"] = info
                if native:
                    try:
                        job = WindowsKillJob()
                        owned.callback(job.close)
                        directory = owned.enter_context(
                            tempfile.TemporaryDirectory(prefix="lfp-gate-")
                        )
                        gate = Path(directory) / "release"
                        # Bypass the venv redirector for the gate only. The target
                        # still sees the exact interpreter passed in command.
                        launch = [
                            getattr(sys, "_base_executable", None) or sys.executable,
                            "-I", "-S", str(Path(__file__).with_name("_gate.py")),
                            str(gate), json.dumps(command, ensure_ascii=False),
                        ]
                    except OSError:
                        return _failure("PROCESS_ISOLATION_FAILED")

            try:
                process = self._popen(
                    launch, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, shell=False, cwd=cwd,
                    env=None if env is None else dict(env), creationflags=flags,
                    start_new_session=os.name != "nt", **startup,
                )
            except (OSError, ValueError):
                return _failure("PROCESS_START_FAILED")

            if job is not None and gate is not None:
                try:
                    if not job.assign(process):
                        raise OSError("job assignment failed")
                    gate.touch(exist_ok=False)
                except OSError:
                    ok = self._stop_tree(process)
                    for pipe in (process.stdin, process.stdout, process.stderr):
                        if pipe is not None:
                            pipe.close()
                    return _failure(
                        "PROCESS_ISOLATION_FAILED" if ok else "PROCESS_CLEANUP_FAILED"
                    )

            started = time.monotonic()
            reason = None
            deadline = None if timeout_seconds is None else started + timeout_seconds
            # Legacy injected transports may expose communicate() only. Native
            # pipes always use incremental capture, including during shutdown.
            adapter = not native and not hasattr(process, "stdout")
            sent = False
            partial = (b"", b"")
            try:
                if not adapter:
                    capture.start(process, input_bytes)
                while True:
                    now = time.monotonic()
                    if cancel_event is not None and cancel_event.is_set():
                        reason = "PROCESS_CANCELLED"
                    elif authority_ends_at is not None and time.time() >= authority_ends_at:
                        reason = "PROCESS_AUTHORITY_EXPIRED"
                    elif capture.exceeded.is_set():
                        reason = "PROCESS_OUTPUT_LIMIT"
                    elif capture.failed.is_set():
                        reason = "PROCESS_IO_FAILED"
                    elif deadline is not None and now >= deadline:
                        reason = "PROCESS_TIMEOUT"
                    if reason:
                        break
                    interval = float(observation_interval_seconds)
                    if not adapter:
                        interval = min(interval, 0.05)
                    if deadline is not None:
                        interval = min(interval, deadline - now)
                    if authority_ends_at is not None:
                        interval = min(interval, max(0.001, authority_ends_at - time.time()))
                    try:
                        if adapter:
                            kwargs = {} if sent else {"input": input_bytes}
                            sent = True
                            partial = process.communicate(timeout=interval, **kwargs)
                        else:
                            process.wait(timeout=interval)
                        break
                    except subprocess.TimeoutExpired as exc:
                        if adapter:
                            partial = (exc.output or b"", exc.stderr or b"")
                            if process.poll() is not None:
                                break
                            time.sleep(max(0, interval - (time.monotonic() - now)))
            except (KeyboardInterrupt, SystemExit):
                reason = "PROCESS_CANCELLED"
            except (OSError, ValueError, RuntimeError):
                reason = "PROCESS_IO_FAILED"
            finally:
                # Reap the job even after a clean parent exit. An inherited pipe
                # still held by a descendant must not delay the final drain.
                if job is not None:
                    stopped = job.terminate(process)
                elif not adapter or reason:
                    stopped = self._stop_tree(process)
                else:
                    stopped = True
                drained = capture.finish()

            if adapter:
                if reason:
                    try:
                        out, err = process.communicate(timeout=1)
                        partial = (out or partial[0], err or partial[1])
                    except (OSError, ValueError, subprocess.TimeoutExpired):
                        drained = False
                for stream, data in enumerate(partial):
                    capture.feed(stream, data)

            if reason is None:
                if capture.exceeded.is_set():
                    reason = "PROCESS_OUTPUT_LIMIT"
                elif capture.failed.is_set():
                    reason = "PROCESS_IO_FAILED"
                elif gate is not None and gate.with_suffix(".failed").exists():
                    reason = "PROCESS_START_FAILED"
                elif gate is not None and gate.with_suffix(".expired").exists():
                    reason = "PROCESS_ISOLATION_FAILED"

            observation = None
            if job is not None and stopped and drained:
                observation = ProcessStopObservation(
                    _request_digest(command, cwd, input_bytes), uuid.uuid4().hex,
                    _STOP_OBSERVATION_SEAL,
                )
            stdout, stderr, out_count, err_count = capture.snapshot()
            return SupervisedProcessResult(
                returncode=None if reason == "PROCESS_START_FAILED" else process.returncode,
                stdout=stdout,
                stderr=stderr,
                timed_out=reason == "PROCESS_TIMEOUT",
                error_code=reason if stopped and drained else "PROCESS_CLEANUP_FAILED",
                stop_observation=observation,
                stdout_bytes_seen=out_count,
                stderr_bytes_seen=err_count,
                output_limit_exceeded=capture.exceeded.is_set(),
            )
