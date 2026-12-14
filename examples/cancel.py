"""Cancel work that produces no output. Observation ticks are not a timeout."""

import os
import sys
import threading

from local_foreground_process import SupervisedProcessRunner

cancel = threading.Event()
timer = threading.Timer(1, cancel.set)
timer.start()
try:
    result = SupervisedProcessRunner().run(
        [sys.executable, "-I", "-c", "import time; time.sleep(20)"],
        cwd=os.getcwd(), env=None, input_bytes=b"",
        cancel_event=cancel, timeout_seconds=10,
    )
finally:
    timer.cancel()
    timer.join()

if result.error_code != "PROCESS_CANCELLED" or result.timed_out:
    raise SystemExit(f"Unexpected cancellation result {result!r}")
print(result.error_code)
