"""
Logging Matrix for slpy.

A declarative whitelist that decides WHICH CONTEXT FIELDS appear at each log
level. A context field not whitelisted for a level never reaches a transport.

The matrix governs only the auto-propagating context (slpy.context(...) /
ContextManager fields). Core fields (level, message, timestamp, service),
child() bindings and per-call kwargs are never filtered — if you don't want a
per-call field logged, don't pass it.

Config:

    await slpy.init({
        'logging_matrix': {
            'default': ['correlation_id'],
            'info':    ['correlation_id', 'user_id', 'operation'],
            'error':   ['*'],
        },
    })

Semantics (identical across SyntropyLog / sl4n / slpy):
- No matrix configured           → every context field passes (backward compatible).
- Level listed                   → only those fields pass.
- Level not listed               → the 'default' entry applies.
- Neither level nor 'default'    → ALL context is dropped for that level
                                   (strict whitelist — always define 'default').
- A list containing '*'          → every context field passes at that level.
"""

from typing import Dict, FrozenSet, List, Optional

from .config_check import unknown_keys

DEFAULT_KEY = "default"
WILDCARD = "*"

_LEVELS = (DEFAULT_KEY, "debug", "info", "warn", "error", "audit", "silent")

_EMPTY: FrozenSet[str] = frozenset()


def _is_list_of_names(fields: object) -> bool:
    return isinstance(fields, (list, tuple, set, frozenset)) and all(
        isinstance(name, str) for name in fields
    )


class LoggingMatrix:
    """
    Per-level whitelist of context fields. Build via LoggingMatrix.create().

    allowed_fields(level) returns:
        None            → every context field is allowed
        empty frozenset → drop all context fields
        frozenset       → only these fields are allowed
    """

    def __init__(self, by_level: Dict[str, FrozenSet[str]], configured: bool) -> None:
        self._by_level = by_level
        self._configured = configured

    @classmethod
    def create(cls, matrix: Optional[Dict[str, List[str]]]) -> "LoggingMatrix":
        """Build a matrix from config. None/empty → no filtering.

        A level that is not a list of names raises ValueError: `'info': 'user_id'`
        would read as its letters and drop every context field in silence. So does a
        level that does not exist: `'eror'` would leave `error` to the default.
        """
        if not matrix:
            return cls({}, configured=False)
        unknown = unknown_keys({str(level).lower(): None for level in matrix}, _LEVELS, "logging_matrix.")
        if unknown:
            raise ValueError("; ".join(unknown))
        for level, fields in matrix.items():
            if not _is_list_of_names(fields):
                raise ValueError(
                    "logging_matrix[{!r}] must be a list of field names, e.g. ['*'] "
                    "([] drops all context), not {!r}".format(level, fields)
                )
        by_level = {str(level).lower(): frozenset(fields) for level, fields in matrix.items()}
        return cls(by_level, configured=True)

    @property
    def is_configured(self) -> bool:
        return self._configured

    def allowed_fields(self, level: str) -> Optional[FrozenSet[str]]:
        if not self._configured:
            return None
        allowed = self._by_level.get(level.lower())
        if allowed is None:
            allowed = self._by_level.get(DEFAULT_KEY)
        if allowed is None:
            return _EMPTY          # configured, but no level & no default → drop all context
        if WILDCARD in allowed:
            return None            # '*' → allow every context field
        return allowed

    def filter_context(self, level: str, ctx: Dict) -> Dict:
        """Return the subset of ctx allowed at this level (same dict if all pass)."""
        allowed = self.allowed_fields(level)
        if allowed is None:
            return ctx
        if not allowed:
            return {}
        return {k: v for k, v in ctx.items() if k in allowed}


#: A matrix that lets every context field through at every level.
EMPTY_MATRIX = LoggingMatrix({}, configured=False)
