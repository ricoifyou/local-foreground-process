"""Run the test suite and examples using the installed wheel, outside src/."""

from importlib import metadata
import os
from pathlib import Path
import subprocess
import sys
import unittest

import local_foreground_process as lfp


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    dist = metadata.distribution("local-foreground-process")
    location = Path(lfp.__file__).resolve()
    expected = dist.locate_file("local_foreground_process/__init__.py").resolve()
    if location != expected or location.is_relative_to(root / "src"):
        raise SystemExit("Use a non-editable wheel installation in a fresh environment.")
    if dist.requires:
        raise SystemExit("Unexpected runtime dependency.")
    print(f"Testing installed {dist.name} {dist.version} on {sys.version.split()[0]}", flush=True)
    suite = unittest.defaultTestLoader.discover(str(root / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.testsRun or not result.wasSuccessful():
        raise SystemExit("Test suite empty or unsuccessful.")
    if os.name == "nt" and result.skipped:
        raise SystemExit("Windows checks cannot be skipped.")
    examples = sorted((root / "examples").glob("*.py"))
    if not examples:
        raise SystemExit("No examples found.")
    for script in examples:
        if script.name == "timeout_tree.py" and os.name != "nt":
            continue
        print(f"Running {script.name}", flush=True)
        # Only the examples' short summaries cross this pipe. Their own
        # commands are monitored separately by the installed runner.
        run = subprocess.run(
            [sys.executable, "-I", "-B", str(script)],
            cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        sys.stdout.buffer.write(run.stdout)
        sys.stdout.flush()
        if run.returncode:
            raise SystemExit(run.returncode)
    print("Installed-package checks passed.")


if __name__ == "__main__":
    main()
