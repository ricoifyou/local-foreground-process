# Case study — when a timeout leaves a writer alive

A build command can start a worker that inherits its stdout handle. Killing only the original command leaves the worker able to write to the project. A reader waiting for EOF can then appear stuck until the worker exits.

A [mini-swe-agent report](https://github.com/SWE-agent/mini-swe-agent/issues/1000) describes this pattern on Windows. A [Codex Desktop report](https://github.com/openai/codex/issues/35193) describes a related timeout involving a browser child. These are independent reports. The example below uses a synthetic local process tree and makes no claim of integration with either project.

## Reproduce the condition

Install the wheel, then run the following from the extracted source directory using that environment.

```powershell
python -I examples/timeout_tree.py
```

1. A parent starts a worker with inherited output pipes. The worker creates a readiness marker and flushes its first line.
2. The worker plans to write a second marker after three seconds. The parent waits eight seconds.
3. The runner requests termination at two seconds. The test checks for an empty Windows Job and observes the scratch directory for a further 3.2 seconds.
4. The script exits successfully only if the worker started, the timeout fired, cleanup was confirmed, and the late marker stayed absent. A slow launch that misses the first marker is an inconclusive run and exits with an error.

The JSON output includes `writer_started`, `returned_seconds`, `reason`, `job_empty`, and `late_write`. The return time includes launcher and cleanup overhead. It excludes the extra observation window.

## Apply it to a build

Give the build an explicit working directory. Set an elapsed timeout even when ordinary progress messages continue. Keep stderr separately so a long stdout log cannot displace the first diagnostic. If a tool writes to shared storage, check its actual output before retrying. The runner cannot undo writes that completed before the stop.
