"""Drain both pipes while keeping only bounded prefixes in memory."""

from __future__ import annotations

import subprocess
import threading
import time
from typing import BinaryIO

_CHUNK = 64 * 1024


class Capture:
    """One writer per stream. The shared limit is applied before buffering."""

    def __init__(self, stdout_limit: int, stderr_limit: int, total: int | None):
        self._limits = (stdout_limit, stderr_limit)
        self._total = total
        self._buffers = (bytearray(), bytearray())
        self._seen = [0, 0]
        self._lock = threading.Lock()
        self._workers: list[threading.Thread] = []
        self.failed = threading.Event()
        self.exceeded = threading.Event()

    def feed(self, stream: int, data: bytes) -> None:
        with self._lock:
            buf = self._buffers[stream]
            room = self._limits[stream] - len(buf)
            if self._total is not None:
                remaining = max(0, self._total - sum(self._seen))
                room = min(room, remaining)
                if len(data) > remaining:
                    self.exceeded.set()
            self._seen[stream] += len(data)
            if room:
                buf.extend(memoryview(data)[:room])

    def _read(self, pipe: BinaryIO, stream: int) -> None:
        try:
            with pipe:
                # read1 returns available bytes without waiting to fill a block.
                # read(n) on an unbuffered FileIO has the same property.
                read = getattr(pipe, "read1", pipe.read)
                while data := read(_CHUNK):
                    self.feed(stream, data)
        except (OSError, ValueError):
            self.failed.set()

    def _write(self, pipe: BinaryIO, data: bytes) -> None:
        try:
            with pipe:
                remaining = memoryview(data)
                while remaining:
                    count = pipe.write(remaining[:_CHUNK])
                    if not count:
                        raise OSError("stdin closed")
                    remaining = remaining[count:]
        except BrokenPipeError:
            # A command may finish without needing all input.
            pass
        except (OSError, ValueError):
            self.failed.set()

    def start(self, proc: subprocess.Popen[bytes], data: bytes) -> None:
        if proc.stdin is None or proc.stdout is None or proc.stderr is None:
            raise ValueError("expected three binary pipes")
        # Never let backpressure on stdin delay cancellation or either reader.
        for name, target, args in (
            ("stdout", self._read, (proc.stdout, 0)),
            ("stderr", self._read, (proc.stderr, 1)),
            ("stdin", self._write, (proc.stdin, data)),
        ):
            worker = threading.Thread(
                target=target, args=args, name=f"lfp-{name}", daemon=True
            )
            worker.start()
            self._workers.append(worker)

    def finish(self, timeout: float = 2.0) -> bool:
        deadline = time.monotonic() + timeout
        for worker in self._workers:
            worker.join(max(0.0, deadline - time.monotonic()))
        return all(not worker.is_alive() for worker in self._workers)

    def snapshot(self) -> tuple[bytes, bytes, int, int]:
        with self._lock:
            return bytes(self._buffers[0]), bytes(self._buffers[1]), *self._seen
