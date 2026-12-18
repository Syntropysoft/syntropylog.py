"""
Log-injection safety boundary for slpy.

Strips ANSI escape sequences and control characters (C0, DEL and C1) from string
values and field names before they reach a transport — a malicious `user_agent` can't fake a log
line, clear the operator's terminal, or smuggle escape codes into a viewer.

Pure functions only. The common (clean) path returns the same object it
received — nothing is allocated when there is nothing to remove.
"""

import re
from typing import Any

_ESC = "\x1b"
_CSI = "\x9b"      # the one-character form of ESC [

# The same characters as `_is_control`. Every string and field name of every entry is
# checked, so the check runs in C instead of one Python call per character.
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f]")


def _is_control(ch: str) -> bool:
    return ch < " " or "\x7f" <= ch <= "\x9f"


def _skip_ansi(value: str, esc_index: int) -> int:
    """Index of the last char of the escape sequence starting at esc_index."""
    i = esc_index + 1
    if value[esc_index] == _ESC:
        if i >= len(value) or value[i] != "[":
            return esc_index                 # lone ESC (or non-CSI) → drop just the ESC
        i += 1
    while i < len(value) and " " <= value[i] <= "?":
        i += 1                               # parameter/intermediate bytes
    if i < len(value) and "@" <= value[i] <= "~":
        return i                             # final byte — consume it
    return i - 1


def clean(value: str) -> str:
    """Strip control chars and ANSI sequences. Same reference when clean."""
    if _CONTROL.search(value) is None:
        return value

    out = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == _ESC or ch == _CSI:
            i = _skip_ansi(value, i) + 1     # drop the whole escape sequence
            continue
        if not _is_control(ch):
            out.append(ch)
        i += 1
    return "".join(out)


_CUT = "..."


def _clean_and_cut(value: str, limit: int) -> str:
    """`clean`, keeping `limit` characters (0 is no limit). The mark goes on after cleaning:
    a cut can split an escape sequence, and what is left of it would take the mark along."""
    if limit <= 0 or len(value) <= limit:
        return clean(value)
    if limit <= len(_CUT):
        return clean(value[:limit])
    return clean(value[:limit - len(_CUT)]) + _CUT


def clean_tree(value: Any, depth: int = 10, max_string: int = 0) -> Any:
    """Recursively sanitize every string in a structure, cutting the ones over
    `max_string`. Same reference when there is nothing to do. Depth-bounded like the
    masking walk. Field names are cleaned and never cut: two could become one."""
    if isinstance(value, str):
        return _clean_and_cut(value, max_string)
    if depth <= 0:
        return value
    if isinstance(value, dict):
        pairs = [
            (clean(k) if isinstance(k, str) else k, clean_tree(v, depth - 1, max_string))
            for k, v in value.items()
        ]
        same = all(k is a and v is b for (k, v), (a, b) in zip(pairs, value.items()))
        return value if same else dict(pairs)
    if isinstance(value, (list, tuple)):
        items = [clean_tree(v, depth - 1, max_string) for v in value]
        if all(a is b for a, b in zip(items, value)):
            return value
        return items if isinstance(value, list) else tuple(items)
    return value
