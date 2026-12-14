# Troubleshooting Windows commands that appear stuck

## The parent exited, but the run is still waiting

A child can inherit the write end of a captured stdout or stderr pipe. The parent may exit while the child keeps the pipe open, so Python is still waiting for end of file. Check whether the original process exited and whether one of its descendants still owns a captured pipe. Avoid an unbounded second wait after killing only the parent. [mini-swe-agent issue #1000](https://github.com/SWE-agent/mini-swe-agent/issues/1000) documents this symptom in a separate runner.

## Read the exit code and supervisor status separately

Check `error_code` and `timed_out` alongside `returncode`. A nonzero exit with no supervision error usually signals a command failure. Treat cleanup errors as unresolved even when the exit code is zero. Output after a stop may be incomplete. Check the [result fields](../README.md#interpreting-results) before deciding whether to retry.

## Verify before rerunning

If you get `PROCESS_CLEANUP_FAILED`, disable automatic retries for that run. Keep the status and timestamps, verify the original process tree, and check the intended output or side effects for partial completion. A surviving child can still write, and even a confirmed stop does not undo an earlier write. Rerun only after confirming the original activity has stopped and determining that repeating it is safe. If either check is inconclusive, leave the run unresolved for manual review.
