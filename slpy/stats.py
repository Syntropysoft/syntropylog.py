"""
Self-observability for slpy — the Python equivalent of SyntropyLog's
getStats() and sl4n's Sl4nStats.

The pipeline already survives every failure silently (Silent Observer);
these counters are how you SEE those survivals. Read them from a health
endpoint via slpy.get_stats().
"""

import threading
import time
from dataclasses import dataclass
from typing import Iterable, List, Set


@dataclass(frozen=True)
class StatsSnapshot:
    """Immutable point-in-time view of the pipeline counters."""

    logs_processed: int
    transport_failures: int
    masking_failures: int
    uptime_seconds: float
    native_active: bool
    #: Entries that could not be built, or only in part.
    failed_entries: int = 0
    #: Caller fields dropped because the framework writes a field of that name.
    reserved_field_drops: int = 0
    #: With `capture_stdlib`: records written through `logging` by a transport or a failure
    #: hook while it worked. Emitting one would produce another, forever.
    sink_log_drops: int = 0


class SlpyStats:
    """Thread-safe counters. Incremented by the pipeline, read via snapshot()."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._logs_processed = 0
        self._transport_failures = 0
        self._failed_entries = 0
        self._reserved_field_drops = 0
        self._sink_log_drops = 0
        self._reserved_reported: Set[str] = set()
        self._started_at = time.monotonic()

    def incr_logs_processed(self) -> None:
        with self._lock:
            self._logs_processed += 1

    def incr_transport_failures(self) -> None:
        with self._lock:
            self._transport_failures += 1

    def incr_failed_entries(self) -> None:
        with self._lock:
            self._failed_entries += 1

    def incr_sink_log_drops(self) -> None:
        with self._lock:
            self._sink_log_drops += 1

    def count_reserved_drops(self, names: Iterable[str]) -> List[str]:
        """Count each dropped field; return the names never reported before, so one
        call site in a loop is one report and not a flood."""
        with self._lock:
            dropped = list(names)
            self._reserved_field_drops += len(dropped)
            fresh = [n for n in dropped if n not in self._reserved_reported]
            self._reserved_reported.update(fresh)
            return fresh

    def snapshot(self, masking_failures: int = 0, native_active: bool = False) -> StatsSnapshot:
        with self._lock:
            return StatsSnapshot(
                logs_processed=self._logs_processed,
                transport_failures=self._transport_failures,
                masking_failures=masking_failures,
                uptime_seconds=time.monotonic() - self._started_at,
                native_active=native_active,
                failed_entries=self._failed_entries,
                reserved_field_drops=self._reserved_field_drops,
                sink_log_drops=self._sink_log_drops,
            )
