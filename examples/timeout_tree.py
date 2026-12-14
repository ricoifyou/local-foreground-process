"""Reproduce an inherited-output-pipe timeout with disposable local files.

The script owns the entire fixture. The only possible late write is inside
a temporary directory. No browser, service, account, or network is required.
"""

import json
import os
from pathlib import Path
import sys
import tempfile
import time

from local_foreground_process import SupervisedProcessRunner, verify_process_stop

WORKER = """
from pathlib import Path
import time
Path("started").touch()
print("writer-ready", flush=True)
time.sleep(3)
Path("late").write_bytes(b"unexpected")
"""

PARENT = """
import subprocess, sys, time
child = subprocess.Popen(
    [sys.executable, "-I", "-c", sys.argv[1]],
    stdout=sys.stdout, stderr=sys.stderr,
)
time.sleep(8)
"""


def main() -> None:
    if os.name != "nt":
        raise SystemExit("This example verifies a Windows Job Object.")
    with tempfile.TemporaryDirectory(prefix="lfp-case-") as cwd:
        argv = [sys.executable, "-I", "-c", PARENT, WORKER]
        start = time.monotonic()
        result = SupervisedProcessRunner().run(
            argv, cwd=cwd, env=None, input_bytes=b"", timeout_seconds=2,
        )
        elapsed = time.monotonic() - start
        confirmed = verify_process_stop(
            result.stop_observation, argv=argv, cwd=cwd, input_bytes=b""
        )
        started = (Path(cwd) / "started").exists() and b"writer-ready" in result.stdout
        # Include the full worker delay, even if its launch was slow.
        time.sleep(3.2)
        late = (Path(cwd) / "late").exists()
        print(json.dumps({
            "writer_started": started, "returned_seconds": round(elapsed, 3),
            "reason": result.error_code, "job_empty": confirmed, "late_write": late,
        }))
        if not started:
            raise SystemExit("The worker did not signal readiness. Discard this run.")
        if not (result.timed_out and result.error_code == "PROCESS_TIMEOUT"
                and confirmed and not late):
            raise SystemExit("The process-tree check failed.")


if __name__ == "__main__":
    main()
