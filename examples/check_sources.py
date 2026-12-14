"""Use a real Python compiler as a local release check.

Compile a disposable copy of the installed library. Then add one broken file
to demonstrate a genuine command failure with a successful supervisor.
"""

import json
from pathlib import Path
import shutil
import sys
import tempfile

import local_foreground_process as lfp


def main() -> None:
    runner = lfp.SupervisedProcessRunner()
    with tempfile.TemporaryDirectory(prefix="lfp-compile-") as cwd:
        package = Path(lfp.__file__).resolve().parent
        target = Path(cwd) / "candidate"
        shutil.copytree(package, target, ignore=shutil.ignore_patterns("__pycache__"))

        def compile_sources():
            return runner.run(
                [sys.executable, "-I", "-m", "compileall", "-q", "-f", target.name],
                cwd=cwd, env=None, input_bytes=b"", timeout_seconds=20,
                max_stdout_bytes=8192, max_stderr_bytes=4096,
            )

        clean = compile_sources()
        if clean.error_code or clean.returncode != 0:
            raise SystemExit(f"Compilation failed {clean!r}")
        (target / "broken.py").write_text("def bad(:\n", encoding="utf-8")
        broken = compile_sources()
        if (broken.error_code or broken.returncode != 1
                or b"broken.py" not in broken.stdout + broken.stderr):
            raise SystemExit(f"Unexpected compiler result {broken!r}")
        print(json.dumps({
            "sources_compiled": len(list(package.glob("*.py"))),
            "clean_exit": clean.returncode,
            "invalid_exit": broken.returncode,
            "supervision_error": broken.error_code,
        }))


if __name__ == "__main__":
    main()
