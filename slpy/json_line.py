"""
One entry as one JSON line. Shared by the console and the durable spool, so a value
cannot be written by one and lost by the other.

`json.dumps` refuses the values applications actually log (a datetime, a UUID, a
Decimal, an exception) and writes NaN as a bare word no JSON parser accepts. Either
one used to cost the whole line. Pure functions only.
"""

import datetime
import json
import math
from typing import Any, Tuple

_SEPARATORS = (",", ":")

#: What stands for a value found inside itself.
CIRCULAR = "[Circular]"


def text_of(value: Any) -> str:
    """A value JSON has no form for, as text. Never raises."""
    try:
        if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
            return value.isoformat()
        if isinstance(value, BaseException):
            return "{}: {}".format(type(value).__name__, value)
        return str(value)
    except Exception:
        return "<unserializable {}>".format(type(value).__name__)


def _finite(value: float) -> Any:
    """A non-finite number by name, as sl4n writes it: JSON has no NaN, and `null`
    (what JavaScript writes) would lose which one it was."""
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    return value


def _plain(value: Any, ancestors: Tuple[int, ...] = ()) -> Any:
    """`value` rebuilt with only what JSON can hold: the slow path, taken when
    `json.dumps` refused the entry as it came."""
    if isinstance(value, float):
        return _finite(value)
    if not isinstance(value, (dict, list, tuple)):
        return value
    if id(value) in ancestors:
        return CIRCULAR
    path = ancestors + (id(value),)
    if isinstance(value, dict):
        return {k if isinstance(k, str) else text_of(k): _plain(v, path) for k, v in value.items()}
    return [_plain(v, path) for v in value]


def dumps(value: Any, ensure_ascii: bool = False) -> str:
    """Compact, valid JSON for anything a log call can carry."""
    try:
        return json.dumps(value, separators=_SEPARATORS, ensure_ascii=ensure_ascii,
                          allow_nan=False, default=text_of)
    except (TypeError, ValueError):
        return json.dumps(_plain(value), separators=_SEPARATORS, ensure_ascii=ensure_ascii,
                          allow_nan=False, default=text_of)
