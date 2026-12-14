"""Send raw bytes once and verify the command's exit status."""

import os
import sys

from local_foreground_process import SupervisedProcessRunner

result = SupervisedProcessRunner().run(
    [sys.executable, "-I", "-c",
     "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read().upper())"],
    cwd=os.getcwd(),
    env=None,
    input_bytes=b"hello",
    timeout_seconds=10,
)
if result.error_code or result.returncode != 0 or result.stdout != b"HELLO":
    raise SystemExit(f"Unexpected command result {result!r}")
print(result.stdout.decode("ascii"))
