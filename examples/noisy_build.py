"""Preserve a diagnostic while a simulated build emits megabytes of progress."""

import json
import os
import sys

from local_foreground_process import SupervisedProcessRunner

runner = SupervisedProcessRunner()
build = runner.run(
    [sys.executable, "-I", "-c",
     "import sys; sys.stdout.buffer.write(b'building file\\n' * 200000); "
     "sys.stderr.buffer.write(b'missing config.toml'); sys.exit(2)"],
    cwd=os.getcwd(), env=None, input_bytes=b"", timeout_seconds=10,
    max_stdout_bytes=4096, max_stderr_bytes=2048,
)
if (build.error_code or build.returncode != 2 or not build.stdout_truncated
        or len(build.stdout) != 4096 or build.stderr != b"missing config.toml"):
    raise SystemExit(f"Unexpected build result {build!r}")

# Abort a runaway command on the first byte beyond the combined budget.
stop = runner.run(
    [sys.executable, "-I", "-c",
     "import sys,time; sys.stdout.buffer.write(b'X'*131072); "
     "sys.stdout.flush(); time.sleep(15)"],
    cwd=os.getcwd(), env=None, input_bytes=b"", timeout_seconds=10,
    max_output_bytes=65536,
)
if stop.error_code != "PROCESS_OUTPUT_LIMIT" or len(stop.stdout) != 65536:
    raise SystemExit(f"Unexpected budget result {stop!r}")
print(json.dumps({
    "build_exit": build.returncode, "stdout_seen": build.stdout_bytes_seen,
    "stdout_kept": len(build.stdout), "diagnostic": build.stderr.decode("ascii"),
    "runaway_stop": stop.error_code, "runaway_bytes_kept": len(stop.stdout),
}))
