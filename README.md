# local-foreground-process

Run a command from Python, keep its output within a byte budget, and regain control when a Windows child process keeps a pipe open. The runner uses the Python standard library. It needs no service, account, or runtime package.

Designed for a local build, CLI tool, or automation step whose entire process tree should end with that step. Use another tool for persistent servers or work that must outlive the caller.

## Install from a local wheel

Use CPython 3.12 or later on Windows. These PowerShell commands create a disposable environment without changing your global installation. Run them in the directory containing the wheel.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-index --no-deps .\local_foreground_process-0.1.0rc1-py3-none-any.whl
```

This release candidate is distributed as a local file. The import name uses underscores. If your code previously inserted the old `scripts` directory into `sys.path`, remove that insertion so Python finds the installed package.

## First run

Save this snippet as `hello.py` and run `.\.venv\Scripts\python.exe -I hello.py`.

```python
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
if result.error_code:
    raise RuntimeError(result.error_code)
if result.returncode != 0:
    raise RuntimeError(f"Command exited with {result.returncode}")
print(result.stdout.decode("ascii"))  # HELLO
```

## Choose a capture policy

By default the runner keeps the first **1 MiB of each stream**. It keeps reading after a prefix fills so the command can finish. Separate limits leave room for diagnostics even when stdout is noisy.

```python
result = SupervisedProcessRunner().run(
    argv, cwd=workspace, env=None, input_bytes=b"",
    timeout_seconds=60,
    max_stdout_bytes=64 * 1024,
    max_stderr_bytes=16 * 1024,
    max_output_bytes=8 * 1024 * 1024,
)
```

In this example the result retains at most 80 KiB. The optional combined limit counts **all bytes read** across both pipes, including discarded bytes. Reading the first byte beyond 8 MiB asks the runner to stop the tree. If the command has already exited, the result still reports the overrun. The combined limit also caps the retained sum. When both streams are active, their share depends on read order.

| Keyword | Default | Behavior |
| --- | --- | --- |
| `max_stdout_bytes` | 1,048,576 | Bytes retained from the start of stdout. Zero discards all stdout. |
| `max_stderr_bytes` | 1,048,576 | Independent prefix of stderr. Zero discards all stderr. |
| `max_output_bytes` | `None` | Optional combined stop threshold. Zero permits silence only. |

Limits accept nonnegative integers. The default caps retained output while allowing unlimited traffic. Set a timeout or a combined limit for runaway commands. More bytes may arrive during polling and cleanup. The limits do not cap the worker's memory, kernel buffers, Python overhead, or the size of your input. No output is spooled to disk. A byte prefix can end inside a character. Decode with an explicit error policy when displaying truncated text.

## Command and timing options

Pass a nonempty sequence of strings as `argv`, a working directory string as `cwd`, a string mapping or `None` as `env`, and raw bytes as `input_bytes`. Use a fully qualified executable path. `env=None` inherits the caller's environment. The command runs with `shell=False`. Execute only commands you trust.

| Optional keyword | Meaning |
| --- | --- |
| `timeout_seconds` | Positive elapsed execution budget measured after launch. Default `None` waits without a timeout. |
| `authority_ends_at` | Absolute Unix timestamp. An expired deadline prevents launch. |
| `cancel_event` | Object with `is_set()`, such as `threading.Event`. A preset event prevents launch. |
| `observation_interval_seconds` | Positive maximum observation interval. Native waits request intervals no longer than 50 ms under normal scheduling. |

An observation tick does not end the task. Launch, process termination, and final pipe drainage take time. The deadline requests a stop and cannot guarantee an exact return time.

## Interpreting results

Check `error_code` first, then `returncode`. A nonzero command exit is reported separately. Invalid arguments raise `ValueError`.

| Result field | Meaning |
| --- | --- |
| `stdout`, `stderr` | Captured prefixes as raw bytes. The result representation hides their contents. |
| `stdout_bytes_seen`, `stderr_bytes_seen` | Bytes actually read. A stopped worker may have more buffered data. |
| `stdout_truncated`, `stderr_truncated` | At least one observed byte was discarded from that stream. |
| `output_limit_exceeded` | The combined threshold was crossed, including when cleanup later failed. |
| `timed_out` | The elapsed timeout caused the stop. Cancellation and expiry use their own codes. |
| `stop_observation` | Process-local evidence that the Windows Job was confirmed empty and the pipes drained. Can be absent. |

- `PROCESS_TIMEOUT`, `PROCESS_CANCELLED`, `PROCESS_AUTHORITY_EXPIRED`, and `PROCESS_OUTPUT_LIMIT` identify distinct stop conditions.
- `PROCESS_START_FAILED`, `PROCESS_ISOLATION_FAILED`, and `PROCESS_IO_FAILED` identify launch, supervision setup, and pipe failures.
- `PROCESS_CLEANUP_FAILED` takes priority when cleanup is uncertain. Check for surviving work and earlier side effects before any retry.

Use `verify_process_stop(result.stop_observation, argv=argv, cwd=workspace, input_bytes=data)` in the same Python process. The check binds the command, working-directory string, and input bytes. It does not check environment or executable contents, authorize another action, or prove that remote side effects stopped.

## Examples and troubleshooting

The source archive includes five runnable examples. Use the interpreter where you installed the wheel. All examples create their own inputs.

| Script | What to look for |
| --- | --- |
| [demo.py](examples/demo.py) | A raw-byte round trip prints `HELLO`. |
| [check_sources.py](examples/check_sources.py) | Run Python’s real compiler on the installed source, then detect a broken file in a disposable copy. |
| [noisy_build.py](examples/noisy_build.py) | Keep a useful error after a noisy build, then stop a runaway writer. |
| [timeout_tree.py](examples/timeout_tree.py) | Confirm the child actually started, the job emptied, and no delayed write occurred. |
| [cancel.py](examples/cancel.py) | Interrupt a silent command with a timer and an event. |

See the [Windows case study](docs/inherited-pipe.md) and [troubleshooting guide](docs/troubleshooting.md).

## Scope

The native CPython Windows runner starts a hidden console and admits a waiting helper to a kill-on-close Job Object before releasing the target. It cleans up remaining job members even after a normal parent exit. Applications can create their own windows. This library provides lifecycle management, not a security sandbox. Environment values, command lines, and output can contain secrets. Avoid passing secrets in arguments or printing raw results.

Windows is the validation target. The POSIX branch uses a new process group on a best-effort basis and issues no Windows Job observation. Descendants that leave that group may survive. Custom launch adapters own their own isolation and buffering guarantees. Prefer the default runner.

## Build and run the checks

From the extracted source root, use an environment with `uv` and the matching build backend available. With a compatible bundled uv backend, `uv build --offline` builds the source archive and a wheel without network access. The standard alternative is `python -m build` with the build tools available.

```powershell
uv build --offline
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --no-index --no-deps .\dist\local_foreground_process-0.1.0rc1-py3-none-any.whl
.\.venv\Scripts\python.exe -I -B tools/check_install.py
```

The check verifies the installation location, runs the regression suite, and exercises each applicable example. It intentionally refuses a source-tree import. See [release notes](CHANGELOG.md) and the [MIT license](LICENSE).
