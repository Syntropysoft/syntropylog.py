"""
How much of a value one log line carries. Pure functions only.

A text, a list or a dict of any size used to travel whole: 5 MB in one line, or a third of
a second inside one log call. Sizes are cut BEFORE masking, so its cost is bounded too;
texts AFTER it (see `sanitize.clean_tree`), so a mask always sees the whole value.
"""

import datetime
import decimal
import uuid
from dataclasses import dataclass
from itertools import islice
from typing import Any, Dict, List, Tuple

from .json_line import CIRCULAR, text_of

#: What stands for a dict or a list below the depth masking reaches. Going on with the
#: value itself would send it out unmasked.
MAX_DEPTH = "[MAX_DEPTH]"

#: The field of a cut dict that says how much is missing.
TRUNCATED = "_truncated"

#: Values that cannot be long: not worth rendering to find out.
_SHORT = (int, float, type(None), datetime.date, datetime.time, datetime.timedelta,
          uuid.UUID, decimal.Decimal)


@dataclass(frozen=True)
class Limits:
    """0 turns a limit off, except `max_depth`, which is `masking.max_depth`."""

    max_string_length: int = 500
    max_list_items: int = 1000
    max_dict_keys: int = 500
    max_depth: int = 10


def _bound_dict(value: Dict[Any, Any], limits: Limits, depth: int, path: Tuple[int, ...]) -> Dict[Any, Any]:
    keep = limits.max_dict_keys or len(value)
    kept = {k: bound(v, limits, depth - 1, path) for k, v in islice(value.items(), keep)}
    if len(value) > keep:
        kept[TRUNCATED] = "{} keys omitted".format(len(value) - keep)
    return kept


def _bound_list(value: Any, limits: Limits, depth: int, path: Tuple[int, ...]) -> List[Any]:
    keep = limits.max_list_items or len(value)
    kept = [bound(v, limits, depth - 1, path) for v in islice(value, keep)]
    if len(value) > keep:
        kept.append("[{} items omitted]".format(len(value) - keep))
    return kept


def _bound_other(value: Any, limits: Limits) -> Any:
    if not limits.max_string_length:
        return value
    text = text_of(value)
    return text if len(text) > limits.max_string_length else value


def bound(value: Any, limits: Limits, depth: int, path: Tuple[int, ...] = ()) -> Any:
    """`value` with its lists and dicts within the limits, in new containers. A value that
    would be written as too long a text becomes that text, to be cut as one. `path` is what
    contains it, by identity: a value inside itself ends there."""
    if isinstance(value, str) or isinstance(value, _SHORT):
        return value
    if not isinstance(value, (dict, list, tuple)):
        return _bound_other(value, limits)
    if id(value) in path:
        return CIRCULAR
    if depth <= 0:
        return MAX_DEPTH
    inner = path + (id(value),)
    if isinstance(value, dict):
        return _bound_dict(value, limits, depth, inner)
    kept = _bound_list(value, limits, depth, inner)
    return kept if isinstance(value, list) else tuple(kept)
