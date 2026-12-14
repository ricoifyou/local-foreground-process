"""Run against the installed distribution. The workers use only local fixtures."""

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import tracemalloc
import unittest
from unittest.mock import patch

import local_foreground_process as lfp


class CaptureTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory(prefix="lfp tests ")
        self.addCleanup(home.cleanup)
        work = Path(home.name) / '資料 output'
        work.mkdir()
        self.cwd = str(work)
        self.runner = lfp.SupervisedProcessRunner()

    def execute(self, code, *, data=b"", args=(), seconds=15, **options):
        return self.runner.run(
            [sys.executable, "-I", "-B", "-c", code, *args],
            cwd=self.cwd, env=None, input_bytes=data,
            timeout_seconds=seconds, **options,
        )

    def tearDown(self):
        workers = [t.name for t in threading.enumerate() if t.name.startswith("lfp-")]
        self.assertEqual(workers, [])

    def test_byte_prefixes_and_exact_boundary(self):
        result = self.execute(
            "import sys;sys.stdout.buffer.write(bytes([0,255,3,4]));"
            "sys.stderr.buffer.write(bytes([7,8,255,0]))",
            max_stdout_bytes=3, max_stderr_bytes=4,
        )
        self.assertIsNone(result.error_code)
        self.assertEqual(result.stdout, b"\x00\xff\x03")
        self.assertEqual(result.stderr, b"\x07\x08\xff\x00")
        self.assertTrue(result.stdout_truncated)
        self.assertFalse(result.stderr_truncated)
        self.assertFalse(result.output_limit_exceeded)
        self.assertEqual((result.stdout_bytes_seen, result.stderr_bytes_seen), (4, 4))

    def test_default_limits_and_no_deadlock_with_stdin(self):
        size = 2 * 1024 * 1024
        result = self.execute(
            "import sys; n=2**21; sys.stdout.buffer.write(b'o'*n); "
            "sys.stderr.buffer.write(b'e'*n); sys.exit(0 if "
            "sys.stdin.buffer.read()==b'i'*n else 5)",
            data=b"i" * size,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIsNone(result.error_code)
        self.assertEqual(result.stdout, b"o" * (1 << 20))
        self.assertEqual(result.stderr, b"e" * (1 << 20))
        self.assertTrue(result.stdout_truncated and result.stderr_truncated)
        self.assertEqual((result.stdout_bytes_seen, result.stderr_bytes_seen), (size, size))

    def test_zero_capture_still_drains(self):
        result = self.execute(
            "import sys; sys.stdout.buffer.write(b'abc'); sys.stderr.buffer.write(b'x'*300000)",
            max_stdout_bytes=0, max_stderr_bytes=0,
        )
        self.assertIsNone(result.error_code)
        self.assertEqual((result.stdout, result.stderr), (b"", b""))
        self.assertEqual((result.stdout_bytes_seen, result.stderr_bytes_seen), (3, 300000))
        self.assertTrue(result.stdout_truncated and result.stderr_truncated)

    def test_exact_combined_budget_without_termination(self):
        result = self.execute(
            "import sys; sys.stdout.buffer.write(b'123'); sys.stderr.buffer.write(b'45')",
            max_output_bytes=5,
        )
        self.assertIsNone(result.error_code)
        self.assertEqual((result.stdout, result.stderr), (b"123", b"45"))
        self.assertFalse(result.output_limit_exceeded)

    def test_shared_budget_across_pipes_includes_discarded_bytes(self):
        result = self.execute(
            "import sys; sys.stdout.buffer.write(b'abcd'); sys.stderr.buffer.write(b'efgh')",
            max_stdout_bytes=1, max_stderr_bytes=1, max_output_bytes=7,
        )
        self.assertEqual(result.error_code, "PROCESS_OUTPUT_LIMIT")
        self.assertTrue(result.output_limit_exceeded)
        self.assertFalse(result.timed_out)
        self.assertEqual((result.stdout, result.stderr), (b"a", b"e"))
        self.assertEqual(result.stdout_bytes_seen + result.stderr_bytes_seen, 8)

    def test_shared_budget_never_keeps_more_than_requested(self):
        result = self.execute(
            "import sys; sys.stdout.buffer.write(b'a'*100); sys.stderr.buffer.write(b'b'*100)",
            max_output_bytes=101,
        )
        self.assertTrue(result.output_limit_exceeded)
        self.assertEqual(result.error_code, "PROCESS_OUTPUT_LIMIT")
        self.assertEqual(len(result.stdout) + len(result.stderr), 101)
        self.assertTrue(result.stdout_truncated or result.stderr_truncated)

    def test_zero_combined_budget_accepts_silence_only(self):
        self.assertIsNone(self.execute("pass", max_output_bytes=0).error_code)
        result = self.execute("print(1)", max_output_bytes=0)
        self.assertEqual(result.stdout, b"")
        self.assertTrue(result.stdout_truncated)
        self.assertEqual(result.error_code, "PROCESS_OUTPUT_LIMIT")

    def test_hard_stop_while_stdin_is_blocked(self):
        result = self.execute(
            "import sys,time; sys.stderr.buffer.write(b'x'*4097); "
            "sys.stderr.flush(); time.sleep(30)",
            data=b"i" * (2 << 20), max_output_bytes=4096, seconds=8,
        )
        self.assertEqual(result.error_code, "PROCESS_OUTPUT_LIMIT")
        self.assertFalse(result.timed_out)
        self.assertEqual(result.stderr, b"x" * 4096)
        self.assertTrue(result.stderr_truncated)

    def test_endless_output_hits_hard_stop_even_with_no_deadline(self):
        # Give the fixture its own deadline so a regression cannot run forever.
        result = self.execute(
            "import sys,time\nend=time.monotonic()+5\n"
            "while time.monotonic()<end:\n"
            "    sys.stdout.buffer.write(b'x'*32768)\n"
            "    time.sleep(.002)",
            max_output_bytes=25000, seconds=None,
        )
        self.assertEqual(result.error_code, "PROCESS_OUTPUT_LIMIT")
        self.assertGreater(result.stdout_bytes_seen, 25000)
        self.assertEqual(len(result.stdout), 25000)
        self.assertTrue(result.stdout_truncated)
        if os.name == "nt":
            self.assertIsNotNone(result.stop_observation)

    def test_timeout_after_truncation_preserves_prefix(self):
        result = self.execute(
            "import sys,time;sys.stdout.buffer.write(b'abcde');sys.stdout.flush();time.sleep(20)",
            seconds=2.5, max_stdout_bytes=2,
        )
        self.assertEqual(result.error_code, "PROCESS_TIMEOUT")
        self.assertTrue(result.timed_out)
        self.assertTrue(result.stdout_truncated)
        self.assertEqual((result.stdout, result.stdout_bytes_seen), (b"ab", 5))

    def test_invalid_limits_refused_before_launch(self):
        for key in ("max_stdout_bytes", "max_stderr_bytes", "max_output_bytes"):
            for value in (-1, 1.2, False, True, "1", b"9"):
                with self.subTest(key=key, value=value):
                    with self.assertRaises(ValueError):
                        self.execute("raise RuntimeError", **{key: value})
        for key in ("max_stdout_bytes", "max_stderr_bytes"):
            with self.assertRaises(ValueError):
                self.execute("pass", **{key: None})

    def test_32_mib_duplex_streams_have_bounded_python_allocations(self):
        program = (
            "import sys,threading\n"
            "def emit(pipe,byte):\n"
            "    for _ in range(256): pipe.write(byte*65536)\n"
            "t=threading.Thread(target=emit,args=(sys.stdout.buffer,b'a'))\n"
            "t.start();emit(sys.stderr.buffer,b'b');t.join()\n"
        )
        owned_trace = not tracemalloc.is_tracing()
        if owned_trace:
            tracemalloc.start()
        try:
            result = self.execute(program, seconds=30, max_stdout_bytes=4096, max_stderr_bytes=4096)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            if owned_trace:
                tracemalloc.stop()
        self.assertEqual(result.returncode, 0)
        self.assertIsNone(result.error_code)
        self.assertEqual(result.stdout, b"a" * 4096)
        self.assertEqual(result.stderr, b"b" * 4096)
        self.assertEqual(result.stdout_bytes_seen, 16 << 20)
        self.assertEqual(result.stderr_bytes_seen, 16 << 20)
        # This is a regression guard for whole-output buffering, not an RSS cap.
        if owned_trace:
            self.assertLess(peak, 8 << 20)
            print(f"32 MiB fixture: peak traced allocations = {peak} bytes")

    def test_cancel_while_draining_with_no_timeout(self):
        stop = threading.Event()
        marker = Path(self.cwd) / "ready"
        observed = threading.Event()

        def cancel_after_ready():
            end = time.monotonic() + 8
            while not marker.exists() and time.monotonic() < end:
                time.sleep(.02)
            if marker.exists():
                observed.set()
            stop.set()

        waiter = threading.Thread(target=cancel_after_ready)
        waiter.start()
        try:
            result = self.execute(
                "import pathlib,sys,time;sys.stderr.buffer.write(b'e'*300000);"
                "sys.stderr.flush();pathlib.Path('ready').touch();time.sleep(20)",
                seconds=None, cancel_event=stop, max_stderr_bytes=7,
            )
        finally:
            waiter.join()
        self.assertTrue(observed.is_set())
        self.assertEqual(result.error_code, "PROCESS_CANCELLED")
        self.assertEqual(result.stderr, b"eeeeeee")
        self.assertFalse(result.timed_out)

    def test_argv_and_raw_bytes_with_non_ascii_path(self):
        values = ["two words", "", "日誌🙂", "&", "%PATH%", "a\"b", "end\\"]
        result = self.execute(
            "import json,sys;sys.stdout.buffer.write(json.dumps(sys.argv[1:]).encode())",
            args=values,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), values)

    def test_command_exit_126_is_distinct_from_missing_executable(self):
        real = self.execute("raise SystemExit(126)")
        self.assertEqual(real.returncode, 126)
        self.assertIsNone(real.error_code)
        missing = self.runner.run(
            [str(Path(self.cwd) / "absent.exe")], cwd=self.cwd,
            env=None, input_bytes=b"", timeout_seconds=5,
        )
        self.assertIsNone(missing.returncode)
        self.assertEqual(missing.error_code, "PROCESS_START_FAILED")

    def test_nonzero_exit_and_repr_do_not_disclose_bytes(self):
        result = self.execute("import sys;sys.stderr.write('fixture-opaque');sys.exit(7)")
        self.assertIsNone(result.error_code)
        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stderr, b"fixture-opaque")
        self.assertNotIn("fixture-opaque", repr(result))

    @unittest.skipUnless(os.name == "nt", "Windows Job accounting")
    def test_cleanup_failure_has_priority_over_overflow(self):
        with patch.object(lfp.WindowsKillJob, "_wait_empty", return_value=False):
            result = self.execute("print('long')", max_output_bytes=1)
        self.assertTrue(result.output_limit_exceeded)
        self.assertEqual(result.error_code, "PROCESS_CLEANUP_FAILED")
        self.assertIsNone(result.stop_observation)

    @unittest.skipUnless(os.name == "nt", "Windows gate")
    def test_failed_assignment_never_releases_command(self):
        with patch.object(lfp.WindowsKillJob, "assign", return_value=False):
            result = self.execute("import pathlib; pathlib.Path('forbidden').touch()")
        self.assertEqual(result.error_code, "PROCESS_ISOLATION_FAILED")
        self.assertIsNone(result.stop_observation)
        self.assertFalse((Path(self.cwd) / "forbidden").exists())

    @unittest.skipUnless(os.name == "nt", "Windows Job accounting")
    def test_output_limit_terminates_descendant_before_it_can_write(self):
        code = (
            "import pathlib,sys,time;pathlib.Path('ready').touch();"
            "sys.stderr.buffer.write(b'z'*16384);sys.stderr.flush();"
            "time.sleep(2);pathlib.Path('late').touch()"
        )
        parent = (
            "import sys,subprocess,time; "
            "p=subprocess.Popen([sys.executable,'-I','-c',sys.argv[1]],"
            "stdout=sys.stdout,stderr=sys.stderr);time.sleep(8)"
        )
        result = self.execute(parent, args=[code], max_output_bytes=512)
        self.assertTrue((Path(self.cwd) / "ready").exists())
        self.assertEqual(result.error_code, "PROCESS_OUTPUT_LIMIT")
        self.assertIsNotNone(result.stop_observation)
        self.assertEqual(result.stderr, b"z" * 512)
        time.sleep(2.1)
        self.assertFalse((Path(self.cwd) / "late").exists())

    def test_presignalled_stop_never_launches(self):
        event = threading.Event()
        event.set()
        for kwargs, code in (
            ({"cancel_event": event}, "PROCESS_CANCELLED"),
            ({"authority_ends_at": time.time() - 1}, "PROCESS_AUTHORITY_EXPIRED"),
        ):
            with self.subTest(code=code):
                result = self.execute("import pathlib; pathlib.Path('ran').touch()", **kwargs)
                self.assertEqual(result.error_code, code)
                self.assertIsNone(result.returncode)
                self.assertFalse((Path(self.cwd) / "ran").exists())


if __name__ == "__main__":
    unittest.main()
