"""
Logger for slpy.

Named loggers with child() and with_meta() for declarative context binding.
Synchronous hot path — no background workers, no queues.
"""

import asyncio
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple, TYPE_CHECKING

from . import retention_window
from .limits import Limits, bound
from .sanitize import clean, clean_tree
from .transport import transport_name


def _iso_timestamp(at: datetime) -> str:
    """ISO-8601 with milliseconds and offset — the family timestamp format
    (identical to SyntropyLog and sl4n): 2026-07-09T14:00:00.123+00:00"""
    return at.isoformat(timespec="milliseconds")

if TYPE_CHECKING:
    from .masking import MaskingEngine
    from .context import ContextManager
    from .matrix import LoggingMatrix
    from .retention import RetentionPolicy, RetentionRegistry
    from .stats import SlpyStats
    from .transport import Transport

_LEVEL_ORDER = {"debug": 0, "info": 1, "warn": 2, "error": 3, "audit": 4, "silent": 99}

#: Fields the framework writes. A caller's field of the same name is dropped.
RESERVED_FIELDS = frozenset({
    "level", "message", "timestamp", "service",
    "retention", "retention_class", "retention_days", "retention_until",
})

# "No message was passed positionally": it may have come by keyword.
_NO_MESSAGE: Any = object()


# True while an entry is being built and delivered. A ContextVar and not a thread-local, so
# the tasks an async transport starts inherit it.
_emitting: ContextVar[bool] = ContextVar("_slpy_emitting", default=False)


def is_emitting() -> bool:
    """True inside a transport or a failure hook, and in the tasks they started."""
    return _emitting.get()


class ReservedFieldError(ValueError):
    """
    A context field, binding or call field has the name of one slpy writes, so it was
    dropped: a log line whose `level` or `retention_until` came from the caller cannot
    be trusted. Never raised — a log call does not raise — but handed to
    `on_log_failure`, once per name.
    """

    def __init__(self, field: str) -> None:
        self.field = field
        super().__init__(
            "'{}' is written by slpy and cannot be a log field: the value was dropped. "
            "Rename the field.".format(field)
        )


class _LiveSettings:
    """What can change after init(). One instance shared by a named logger and every
    logger derived from it, so a runtime change reaches them all."""

    __slots__ = ("level", "matrix")

    def __init__(self, level: str, matrix: Optional["LoggingMatrix"]) -> None:
        self.level = level
        self.matrix = matrix


def _without_reserved(*sources: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Merge the caller's fields (the last source wins), leaving out the reserved ones.
    Pure: returns the merged fields and the names that were dropped."""
    merged: Dict[str, Any] = {}
    for source in sources:
        merged.update(source)
    dropped = [name for name in merged if name in RESERVED_FIELDS]
    for name in dropped:
        del merged[name]
    return merged, dropped


def _clean_entry(entry: Dict[str, Any], limits: Limits, is_traceback: bool) -> Dict[str, Any]:
    """The injection boundary and the text limit. `exception` is never cut, because the
    error is at its end; and when slpy wrote it, it keeps its line breaks."""
    cleaned = clean_tree(entry, limits.max_depth, limits.max_string_length)
    text = entry.get("exception")
    if not isinstance(text, str):
        return cleaned
    lines = text.split("\n") if is_traceback else [text]
    return {**cleaned, "exception": "\n".join(clean(line) for line in lines)}


class Logger:
    """
    A named logger. Create via slpy.get_logger(name).

    Fluent API:
        logger.child(order_id="123").info("Processing")
        logger.with_meta({"ttl": 86400}).audit("Export complete")
    """

    def __init__(
        self,
        name: str,
        level: str,
        transports: List["Transport"],
        masking: Optional["MaskingEngine"],
        context_mgr: Optional["ContextManager"],
        bindings: Optional[Dict[str, Any]] = None,
        matrix: Optional["LoggingMatrix"] = None,
        stats: Optional["SlpyStats"] = None,
        on_log_failure: Optional[Callable[[BaseException, Optional["Transport"]], None]] = None,
        retention: Optional["RetentionRegistry"] = None,
        retention_policy: Optional["RetentionPolicy"] = None,
        exempt_transports: FrozenSet[str] = frozenset(),
        retention_stamp: Optional[Dict[str, Any]] = None,
        live: Optional[_LiveSettings] = None,
        limits: Limits = Limits(),
    ) -> None:
        self._name = name
        self._live = live or _LiveSettings(level, matrix)
        self._transports = transports
        self._masking = masking
        self._context_mgr = context_mgr
        self._bindings: Dict[str, Any] = bindings or {}
        self._stats = stats
        self._on_log_failure = on_log_failure
        self._retention = retention
        # Resolved ONCE, when with_retention() built this logger. The date it
        # implies cannot live in the bindings — see _emit.
        self._retention_policy = retention_policy
        self._retention_stamp: Dict[str, Any] = retention_stamp or {}
        # Names of transports that receive the entry unmasked. Validated at
        # init() against the configured pool; empty means the unmasked entry is
        # never built at all.
        self._exempt_transports = exempt_transports
        self._limits = limits

    # ------------------------------------------------------------------
    # Fluent API
    # ------------------------------------------------------------------

    def child(self, **bindings: Any) -> "Logger":
        """Return a new Logger with additional bound fields."""
        return self._derive({**self._bindings, **bindings}, self._retention_policy, self._retention_stamp)

    def _derive(
        self,
        bindings: Dict[str, Any],
        retention_policy: Optional["RetentionPolicy"],
        retention_stamp: Dict[str, Any],
    ) -> "Logger":
        return Logger(
            name=self._name,
            level=self._live.level,
            transports=self._transports,
            masking=self._masking,
            context_mgr=self._context_mgr,
            bindings=bindings,
            stats=self._stats,
            on_log_failure=self._on_log_failure,
            retention=self._retention,
            retention_policy=retention_policy,
            exempt_transports=self._exempt_transports,
            retention_stamp=retention_stamp,
            live=self._live,
            limits=self._limits,
        )

    def with_meta(self, payload: Dict[str, Any]) -> "Logger":
        """
        Attach arbitrary structured metadata to every log emitted by this logger.
        The payload travels sanitized to all transports as logEntry['meta'].

        Use cases:
        - Audit routing:  .with_meta({"ttl": 90, "destination": "audit-log"})
        - Compliance:     .with_meta({"regulation": "GDPR", "data_class": "PII"})
        - Feature flags:  .with_meta({"experiment": "checkout-v2"})
        """
        return self.child(meta=payload)

    def with_retention(self, name_or_policy: Any) -> "Logger":
        """
        Tag every log from this logger with a retention policy, so the
        transport can route and expire it by compliance rules.

            audit = logger.with_retention('SOX_AUDIT_TRAIL')   # registered name
            audit = logger.with_retention({'years': 7, 'class': 'SOX'})  # inline

        The stamped fields (retention / retention_class / retention_days) travel
        on every entry, are never filtered by the Logging Matrix and cannot be
        overwritten by a field of the caller. `retention_until` is added per entry,
        from that entry's own timestamp; see `_build`.

        Raises `RetentionPolicyNotFoundError` when the name is not registered, and
        `RetentionConfigurationError` for an inline policy that cannot be honoured.
        This is a logger-construction call, made once at wiring time, so it does
        not touch slpy's promise that a log call cannot throw. A typo here is a
        record persisted with no retention at all, found at audit time — that is
        worth a loud failure at startup.
        """
        from .retention import RetentionRegistry, parse_policy

        registry = self._retention or RetentionRegistry({})
        stamp = registry.stamp(name_or_policy)
        policy = (
            parse_policy(name_or_policy)
            if isinstance(name_or_policy, dict)
            else registry.require(name_or_policy)
        )
        return self._derive(self._bindings, policy, stamp)

    # ------------------------------------------------------------------
    # Log methods
    #
    # `__message` is the pre-3.8 spelling of a positional-only parameter (the floor is
    # 3.7; type checkers honour it). Named `message`, a field of that name arriving in
    # `**payload` would raise TypeError out of a log call. `message=` alone still works.
    # ------------------------------------------------------------------

    def debug(self, __message: str = _NO_MESSAGE, **kwargs: Any) -> None:
        self._emit("debug", __message, kwargs)

    def info(self, __message: str = _NO_MESSAGE, **kwargs: Any) -> None:
        self._emit("info", __message, kwargs)

    def warn(self, __message: str = _NO_MESSAGE, **kwargs: Any) -> None:
        self._emit("warn", __message, kwargs)

    def error(self, __message: str = _NO_MESSAGE, **kwargs: Any) -> None:
        self._emit("error", __message, kwargs)

    def audit(self, __message: str = _NO_MESSAGE, **kwargs: Any) -> None:
        """Audit level — always emitted regardless of the configured level."""
        self._emit("audit", __message, kwargs, force=True)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _should_emit(self, level: str) -> bool:
        return _LEVEL_ORDER.get(level, 0) >= _LEVEL_ORDER.get(self._live.level, 1)

    def _emit(
        self, level: str, message: Any, fields: Dict[str, Any], force: bool = False,
        at: Optional[datetime] = None, exception: Optional[str] = None,
    ) -> None:
        """Build the entry and hand it to every transport. Never raises."""
        if not force and not self._should_emit(level):
            return
        if message is _NO_MESSAGE:
            message = fields.pop("message", "")
        token = _emitting.set(True)
        try:
            self._deliver(level, message, fields, at or datetime.now(timezone.utc), exception)
        finally:
            _emitting.reset(token)

    def _deliver(
        self, level: str, message: Any, fields: Dict[str, Any], at: datetime, exception: Optional[str]
    ) -> None:
        try:
            masked, unmasked, dropped = self._build(level, message, fields, at, exception)
        except Exception as exc:
            self._report_failed_entry(exc)
            return

        if dropped:
            self._report_reserved(dropped)
        if self._stats is not None:
            self._stats.incr_logs_processed()

        for transport in self._transports:
            try:
                pending: Any = transport.log(  # type: ignore[func-returns-value]
                    self._entry_for(transport, masked, unmasked)
                )
            except Exception as exc:
                self._report_transport_failure(exc, transport)
                continue
            if isinstance(pending, asyncio.Future):
                self._watch(pending, transport)

    def _build(
        self, level: str, message: Any, fields: Dict[str, Any], at: datetime, exception: Optional[str]
    ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]], List[str]]:
        """The masked entry, the unmasked one (only if a sink is exempt) and the names
        of the caller's fields that were dropped for being reserved. `at` is the one
        instant everything in the entry is dated by; `exception`, a traceback."""
        # Logging Matrix filters ONLY the auto-propagating context —
        # core fields, bindings and per-call kwargs are never filtered.
        ctx = self._context_mgr.get() if self._context_mgr else {}
        matrix = self._live.matrix
        if matrix is not None:
            ctx = matrix.filter_context(level, ctx)

        # context → bindings → kwargs (most specific wins), and over the three the
        # fields slpy writes, which nobody else can.
        own, dropped = _without_reserved(ctx, self._bindings, fields)
        limits = self._limits
        entry: Dict[str, Any] = {
            "level": level,
            "message": bound(message, limits, limits.max_depth - 1),
            "timestamp": _iso_timestamp(at),
            "service": self._name,
            **bound(own, limits, limits.max_depth),
            **self._retention_stamp,
        }

        if exception is not None:
            entry["exception"] = exception

        # The compliance window is anchored to THIS entry's timestamp, not to
        # when the logger was built: a logger created at startup would otherwise
        # stamp the same date forever, and the window has to be reproducible from
        # the record.
        if self._retention_policy is not None:
            ends = retention_window.until(at.date(), self._retention_policy)
            if ends is not None:
                entry["retention_until"] = retention_window.to_iso(ends)

        # Masking, then the injection boundary (strip ANSI/control chars) and the text limit.
        is_traceback = exception is not None
        masked = _clean_entry(
            self._masking.process(entry) if self._masking else entry, limits, is_traceback)

        # The unmasked line is built ONLY when a sink is declared exempt, so the
        # feature costs nothing when unused. Exempt skips masking and nothing
        # else: the matrix already filtered the context above, and the sanitizer
        # and the limits run here too — an audit ledger still must not receive ANSI escapes.
        unmasked = _clean_entry(entry, limits, is_traceback) if self._exempt_transports else None
        return masked, unmasked, dropped

    def _entry_for(
        self, transport: "Transport", masked: Dict[str, Any], unmasked: Optional[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Which of the two lines this sink gets. Guard clauses; decides nothing else.

        The identity check lives HERE, in the logger, where the transport is
        known — never inside a transport, which must not be able to exempt
        itself. The first guard is also what keeps the cost at zero when nobody
        declared an exemption: no name is even computed.
        """
        if unmasked is None:
            return masked
        if transport_name(transport) not in self._exempt_transports:
            return masked
        return unmasked

    def _report_failed_entry(self, exc: BaseException) -> None:
        if self._stats is not None:
            self._stats.incr_failed_entries()
        self._notify_failure(exc, None)

    def _report_transport_failure(self, exc: BaseException, transport: "Transport") -> None:
        """Silent Observer: a broken transport never takes the app down —
        but the failure is counted and surfaced through the hook."""
        if self._stats is not None:
            self._stats.incr_transport_failures()
        self._notify_failure(exc, transport)

    def _watch(self, pending: "asyncio.Future[Any]", transport: "Transport") -> None:
        """An async delivery fails after the call returned: report it when it does."""
        def settle(done: "asyncio.Future[Any]") -> None:
            exc = asyncio.CancelledError() if done.cancelled() else done.exception()
            if exc is not None:
                self._report_transport_failure(exc, transport)

        pending.add_done_callback(settle)

    def _report_reserved(self, names: List[str]) -> None:
        if self._stats is None:
            return
        for name in self._stats.count_reserved_drops(names):
            self._notify_failure(ReservedFieldError(name), None)

    def _notify_failure(self, exc: BaseException, transport: Optional["Transport"]) -> None:
        """`transport` is None when no transport is to blame."""
        if self._on_log_failure is None:
            return
        token = _emitting.set(True)
        try:
            self._on_log_failure(exc, transport)
        except Exception:
            pass  # the failure hook must never take the pipeline down
        finally:
            _emitting.reset(token)
