"""Private script launched with -I -S. Wait for assignment to the Windows Job."""

import json
from pathlib import Path
import subprocess
import sys
import time


def main(release: Path, command: str) -> int:
    deadline = time.monotonic() + 10
    while not release.exists():
        if time.monotonic() >= deadline:
            release.with_suffix(".expired").touch()
            return 124
        time.sleep(0.01)

    try:
        return subprocess.run(json.loads(command), check=False).returncode
    except (OSError, ValueError):
        # Keep an actual exit code of 126 distinct from a launch failure.
        release.with_suffix(".failed").touch()
        return 126


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2]))
