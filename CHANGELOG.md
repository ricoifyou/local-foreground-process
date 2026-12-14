# Changes

## 0.1.0rc1

Local review build. Install the wheel to use the existing `local_foreground_process` import.

- Standard output and error now retain the first 1 MiB each by default. Earlier source-only builds could return all output. Check the two truncation flags before using the result as a complete document.
- A combined byte threshold can stop a noisy process tree. Separate reader threads continue draining capped streams while stdin is being written.
- The Windows launcher distinguishes a missing executable from a real exit code of 126.
- The distribution includes an installed-wheel check and runnable local examples. No runtime dependencies are required.
