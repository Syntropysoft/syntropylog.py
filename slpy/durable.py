"""
DurableFileTransport for slpy — delivery guarantees across outages AND
process restarts. The Python port of sl4n's DurableFileTransport.

It is a durability BUFFER in front of an inner transport — not a log
archive. In the happy path entries go straight to the inner transport and
nothing touches disk. When the inner transport raises, entries are spooled
to a JSONL file and retried on subsequent logs (and on restart); once the
backlog drains, the file is DELETED. The spool only ever holds the
undelivered backlog, so it self-empties on recovery — no rotation, no
archive, no cleanup to maintain.

    durable = DurableFileTransport(
        inner=AdapterTransport(name='audit', adapter=UniversalAdapter(executor=save)),
        spool_path='/var/log/app/audit-spool.jsonl',
    )

Delivery is at-least-once: a crash mid-delivery re-sends the current spool
on the next start — make the inner executor idempotent. Use a LOCAL disk
path: the spool is the safety net, not the destination.

An async executor (inside a running loop) is confirmed when its task ends: an entry in
the spool leaves it only then. An entry logged while the sink was believed healthy is
in memory until its task ends, and goes to the spool if it fails or is cancelled; a
process killed in that window loses it.
"""

import asyncio
import json
import os
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from .json_line import dumps
from .transport import Transport


def _parse(line: str) -> Dict[str, Any]:
    entry = json.loads(line)
    if not isinstance(entry, dict):
        raise ValueError("a spool line must be a JSON object")
    return entry


def _failure_of(delivery: "asyncio.Future[Any]") -> Optional[BaseException]:
    """Why a finished delivery failed, or None. Cancelled (the loop shut down with it
    in flight) is a failure: nobody confirmed the entry arrived."""
    if delivery.cancelled():
        return asyncio.CancelledError()
    return delivery.exception()


class DurableFileTransport(Transport):
    """Wraps any Transport with a self-emptying disk spool. Thread-safe.

    Optional callbacks make an outage visible — it is handled here, so the logger's
    own counters never see it. They run outside the lock and cannot break delivery:

    - `on_outage_started(exc)`: the sink just went down. Once per outage.
    - `on_backlog_drained(delivered)`: it is back and the spool is empty.
    - `on_corrupt_line(exc, line)`: a spool line that was never a complete entry (a
      crash mid-write) was skipped.
    """

    def __init__(
        self,
        inner: Transport,
        spool_path: str,
        on_outage_started: Optional[Callable[[BaseException], None]] = None,
        on_backlog_drained: Optional[Callable[[int], None]] = None,
        on_corrupt_line: Optional[Callable[[BaseException, str], None]] = None,
    ) -> None:
        self._inner = inner
        self._spool_path = spool_path
        self._on_outage_started = on_outage_started
        self._on_backlog_drained = on_backlog_drained
        self._on_corrupt_line = on_corrupt_line
        self._lock = threading.Lock()
        self._has_backlog = False
        self._delivered = 0                     # since the outage started
        self._drainer: Optional["asyncio.Future[Any]"] = None   # an async drain in progress
        self._events: List[Tuple[Any, ...]] = []
        try:
            with self._lock:
                self._has_backlog = os.path.exists(self._spool_path)
                self._drain()
        except OSError:
            pass                                # unreadable now → retried on the next log
        self._fire_events()

    def log(self, entry: Dict[str, Any]) -> None:
        """Deliver, or spool. Raises only when the entry could be neither delivered
        nor spooled: the logger counts it as a transport failure."""
        try:
            with self._lock:
                if self._has_backlog:
                    self._log_during_outage(entry)
                else:
                    self._log_live(entry)
        finally:
            self._fire_events()

    # ------------------------------------------------------------------
    # Internal — every method below runs with the lock held, unless it says so
    # ------------------------------------------------------------------

    def _log_live(self, entry: Dict[str, Any]) -> None:
        """Happy path: straight through, disk untouched."""
        try:
            self._submit_live(entry)
        except Exception as exc:
            self._start_outage(exc)
            self._append(entry)

    def _log_during_outage(self, entry: Dict[str, Any]) -> None:
        """Spool the entry (order preserved), then probe the sink. A spool that cannot
        be written must not stop the probe, or a recovered sink is never retried."""
        unspooled: Optional[Exception] = None
        try:
            self._append(entry)
        except Exception as exc:
            unspooled = exc
        self._drain()
        if unspooled is None:
            return
        if self._has_backlog:
            raise unspooled
        try:
            self._submit_live(entry)
        except Exception as exc:
            self._start_outage(exc)
            raise unspooled

    def _submit_live(self, entry: Dict[str, Any]) -> None:
        delivery = self._submit(entry)
        if delivery is not None:
            delivery.add_done_callback(lambda done: self._settle_live(done, entry))

    def _submit(self, entry: Dict[str, Any]) -> Optional["asyncio.Future[Any]"]:
        """Hand the entry to the sink. Raises when it fails; returns the pending
        delivery when the sink is async and nobody can know yet."""
        delivery: Any = self._inner.log(entry)  # type: ignore[func-returns-value]
        return delivery if isinstance(delivery, asyncio.Future) else None

    def _settle_live(self, done: "asyncio.Future[Any]", entry: Dict[str, Any]) -> None:
        """An async delivery finished. Called by the loop, without the lock."""
        failure = _failure_of(done)
        if failure is None:
            return
        try:
            with self._lock:
                if not self._has_backlog:
                    self._start_outage(failure)
                self._append(entry)
        finally:
            self._fire_events()

    def _start_outage(self, exc: BaseException) -> None:
        self._has_backlog = True
        self._delivered = 0
        self._events.append((self._on_outage_started, exc))

    def _drain(self) -> None:
        """Deliver spooled entries in order, stopping at the first failure. An async
        sink is drained by a task, one confirmed entry at a time; meanwhile new
        entries keep going to the spool, behind the ones before them."""
        if not self._has_backlog or self._drainer is not None:
            return
        lines = self._read_lines()
        for index, line in enumerate(lines):
            entry = self._entry_of(line)
            if entry is None:
                continue
            try:
                delivery = self._submit(entry)
            except Exception:
                self._consume(index)
                return
            if delivery is not None:
                self._drainer = asyncio.get_running_loop().create_task(
                    self._drain_async(lines, index, delivery)
                )
                return
            self._delivered += 1
        self._consume(len(lines))

    async def _drain_async(
        self, lines: List[str], index: int, delivery: "asyncio.Future[Any]"
    ) -> None:
        """The rest of `_drain` for an async sink: `delivery` is line `index`, already
        submitted. Runs without the lock; a line leaves the spool once confirmed."""
        confirmed = index
        try:
            await delivery
            self._delivered += 1
            confirmed += 1
            for line in lines[confirmed:]:
                entry = self._entry_of(line)
                if entry is not None:
                    pending = self._submit(entry)
                    if pending is not None:
                        await pending
                    self._delivered += 1
                confirmed += 1
        except Exception:
            pass                                # still down → the rest stays spooled
        finally:
            with self._lock:
                self._drainer = None
                self._consume(confirmed)
                if confirmed == len(lines):
                    self._drain()               # what was spooled in the meantime
            self._fire_events()

    def _entry_of(self, line: str) -> Optional[Dict[str, Any]]:
        """The entry in a spool line, or None for one that was never complete."""
        try:
            return _parse(line)
        except ValueError as exc:
            self._events.append((self._on_corrupt_line, exc, line))
            return None

    # --- the file -----------------------------------------------------------------

    def _read_lines(self) -> List[str]:
        if not os.path.exists(self._spool_path):
            return []
        with open(self._spool_path, "r", encoding="utf-8", errors="replace") as spool:
            return [line for line in (raw.rstrip("\n") for raw in spool) if line]

    def _consume(self, count: int) -> None:
        """Drop the first `count` lines. The file goes away with the last one; a
        remainder replaces it atomically, so a crash here cannot cut the spool."""
        remainder = self._read_lines()[count:]
        if not remainder:
            if os.path.exists(self._spool_path):
                os.remove(self._spool_path)
            self._has_backlog = False
            if self._delivered:
                self._events.append((self._on_backlog_drained, self._delivered))
            self._delivered = 0
            return
        if count == 0:
            return                              # still down, no progress → file intact
        temporary = self._spool_path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as spool:
            spool.write("\n".join(remainder) + "\n")
        os.replace(temporary, self._spool_path)

    def _append(self, entry: Dict[str, Any]) -> None:
        directory = os.path.dirname(self._spool_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        try:
            line = dumps(entry).encode("utf-8")
        except UnicodeEncodeError:
            line = dumps(entry, ensure_ascii=True).encode("utf-8")
        with open(self._spool_path, "ab+") as spool:
            # A crash mid-write leaves a line with no end: close it, or this entry
            # would be glued to it and both lost.
            if spool.tell() > 0:
                spool.seek(-1, os.SEEK_END)
                if spool.read(1) != b"\n":
                    line = b"\n" + line
            spool.write(line + b"\n")

    def _fire_events(self) -> None:
        """Run the pending callbacks. Never with the lock held: one that logs would
        come back here and wait for itself."""
        with self._lock:
            events, self._events = self._events, []
        for callback, *args in events:
            if callback is None:
                continue
            try:
                callback(*args)
            except Exception:
                pass                            # a callback must never break delivery
