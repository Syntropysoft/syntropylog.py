"""
Captures Python's own `logging`, where uvicorn, SQLAlchemy and nearly every library write,
so those records go through the same pipeline: matrix, masking, sanitizer, transports.

Opt-in, `logger.capture_stdlib: True`, and then it takes over: every handler already
installed stops writing until `shutdown()` puts it back. Adding one handler beside them
would leave an unmasked copy of each line; and uvicorn's loggers do not propagate, so the
root logger alone would never see theirs.

Masking is by field name here too. `extra={...}` and named arguments (`%(email)s`) have
names; what a positional `%s` puts in the message is free text and travels as written.
"""

import logging
import traceback
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Tuple

from .logger import is_emitting

if TYPE_CHECKING:
    from .core import SyntropyLog
    from .logger import Logger

#: What a LogRecord carries by itself: anything else came from the caller's `extra`.
#: `color_message` is uvicorn's second copy of its own message, with ANSI colors.
_RECORD_FIELDS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {
    "message", "asctime", "taskName", "color_message",
}

#: slpy level → the lowest stdlib level worth creating a record for.
_STDLIB_LEVELS = {
    "debug": logging.DEBUG, "info": logging.INFO, "warn": logging.WARNING, "error": logging.ERROR,
}
_NOTHING = logging.CRITICAL + 1     # `audit` and `silent`: no stdlib level reaches them


# ---------------------------------------------------------------------------
# From a LogRecord to an entry — pure
# ---------------------------------------------------------------------------

def level_of(number: int) -> str:
    """The slpy level of a stdlib one. slpy has no `critical`: it is an `error`."""
    if number >= logging.ERROR:
        return "error"
    if number >= logging.WARNING:
        return "warn"
    return "info" if number >= logging.INFO else "debug"


def _named_args(record: logging.LogRecord) -> Dict[str, Any]:
    """`log.info("%(user)s", {"user": ...})`: arguments that come with their names."""
    if not isinstance(record.args, Mapping):
        return {}
    return {str(name): value for name, value in record.args.items()}


def _fields_of(record: logging.LogRecord) -> Dict[str, Any]:
    extra = {name: value for name, value in vars(record).items() if name not in _RECORD_FIELDS}
    return {**_named_args(record), **extra}


def _exception_of(record: logging.LogRecord) -> Optional[str]:
    """The traceback and the stack, as `logging.Formatter` joins them."""
    parts = []
    if record.exc_info and record.exc_info[0] is not None:
        parts.append("".join(traceback.format_exception(*record.exc_info)).rstrip("\n"))
    elif record.exc_text:
        parts.append(record.exc_text)
    if record.stack_info:
        parts.append(record.stack_info)
    return "\n".join(parts) or None


def _message_of(record: logging.LogRecord, logger: "Logger") -> str:
    """The rendered message, with its named arguments masked. An argument whose mask no
    longer fits its placeholder (`%(pin)d`) leaves the template: its value is a field."""
    named = _named_args(record)
    masked = logger._masking.process(named) if named and logger._masking else named
    if masked == named:
        return record.getMessage()
    try:
        return str(record.msg) % masked
    except Exception:
        return str(record.msg)


class _CaptureHandler(logging.Handler):
    """The one handler left while slpy captures. Never raises."""

    def __init__(self, slpy: "SyntropyLog") -> None:
        super().__init__()
        self._slpy = slpy

    def handle(self, record: logging.LogRecord) -> bool:
        # Without the lock the base class takes: a transport that waits for another thread
        # which logs would deadlock. The pipeline holds no state this needs to protect.
        self.emit(record)
        return True

    def emit(self, record: logging.LogRecord) -> None:
        if is_emitting():
            # Written by a transport, or by what it calls (an HTTP client logging its own
            # request). Emitted, it would produce another, forever.
            self._slpy._count_sink_log_drop()
            return
        try:
            logger = self._slpy.get_logger(record.name)
        except RuntimeError:
            return                          # shut down while this record was on its way
        try:
            message = _message_of(record, logger)
        except Exception as exc:            # `log.info("%d", "x")`: the template is the best left
            logger._report_failed_entry(exc)
            message = str(record.msg)
        logger._emit(
            level_of(record.levelno), message, _fields_of(record),
            at=datetime.fromtimestamp(record.created, timezone.utc),
            exception=_exception_of(record),
        )


# ---------------------------------------------------------------------------
# Taking over, and giving back
# ---------------------------------------------------------------------------

def _writes(logger: logging.Logger) -> bool:
    """True when a logger has a handler of its own. A NullHandler writes nothing."""
    return any(not isinstance(handler, logging.NullHandler) for handler in logger.handlers)


def _existing_loggers() -> List[logging.Logger]:
    return [log for log in list(logging.Logger.manager.loggerDict.values())
            if isinstance(log, logging.Logger)]


class StdlibCapture:
    """Installs the handler and remembers how to undo it. A logger that did not propagate
    and wrote nowhere was silenced on purpose, and stays silent. One configured after
    `install()` with handlers of its own is not captured."""

    def __init__(self, slpy: "SyntropyLog") -> None:
        self._root = logging.getLogger()
        self._handler = _CaptureHandler(slpy)
        self._taken: List[Tuple[logging.Logger, List[logging.Handler], bool]] = []
        self._root_level = self._root.level
        self._level_set = self._root.level

    def install(self, level: str) -> None:
        for logger in [self._root] + [log for log in _existing_loggers() if _writes(log)]:
            self._taken.append((logger, list(logger.handlers), logger.propagate))
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
            logger.propagate = True
        self._root.addHandler(self._handler)
        self.set_level(level)

    def set_level(self, level: str) -> None:
        """Keep the root logger at slpy's level, so a library does not build records
        nobody will emit. A level set on a logger of its own is respected."""
        self._level_set = _STDLIB_LEVELS.get(level, _NOTHING)
        self._root.setLevel(self._level_set)

    def uninstall(self) -> None:
        """Back to how it was. What the application changed meanwhile stays changed."""
        self._root.removeHandler(self._handler)
        for logger, handlers, propagate in self._taken:
            for handler in handlers:
                logger.addHandler(handler)
            logger.propagate = propagate
        self._taken = []
        if self._root.level == self._level_set:
            self._root.setLevel(self._root_level)
