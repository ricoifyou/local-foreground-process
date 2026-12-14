"""Synchronous process supervision with bounded byte capture."""

from ._runner import (
    DEFAULT_STREAM_LIMIT,
    ProcessStopObservation,
    ProcessSupervisionError,
    SupervisedProcessResult,
    SupervisedProcessRunner,
    verify_process_stop,
)
from ._windows import WindowsKillJob

__all__ = [
    "DEFAULT_STREAM_LIMIT",
    "ProcessStopObservation",
    "ProcessSupervisionError",
    "SupervisedProcessResult",
    "SupervisedProcessRunner",
    "WindowsKillJob",
    "verify_process_stop",
]
