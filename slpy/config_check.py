"""
Does a config say something slpy can do? Pure functions: each returns the problems it
found, as sentences, and `ConfigManager.validate` raises them together.

`SETTINGS` is the one list of the keys that exist. A key outside it is refused: ignored,
`'masking': {'rule': [...]}` starts, and the field it was written for goes out in clear.
SyntropyLog and sl4n ignore unknown keys; this is a deliberate divergence.
"""

import difflib
import inspect
from typing import Any, Callable, Dict, Iterable, List

Check = Callable[[str, Any], List[str]]


#: Keys of older versions → what does their job now.
_RENAMED = {"propagation": "outbound", "targets": "outbound"}


def unknown_keys(raw: Dict[Any, Any], known: Iterable[str], prefix: str = "") -> List[str]:
    """One sentence per key of `raw` that is not in `known`, with the closest one that is."""
    names = list(known)
    problems = []
    for key in raw:
        if key in names:
            continue
        renamed = _RENAMED.get(str(key))
        close = [renamed] if renamed in names else difflib.get_close_matches(str(key), names, n=1)
        hint = "Did you mean '{}'?".format(close[0]) if close else "Valid keys: {}.".format(", ".join(names))
        problems.append("{}{} is not a key slpy knows. {}".format(prefix, key, hint))
    return problems


def _must_be(what: str, path: str, value: Any) -> List[str]:
    return ["{} must be {}, not {!r}".format(path, what, value)]


def _any(path: str, value: Any) -> List[str]:
    return []


def _switch(path: str, value: Any) -> List[str]:
    return [] if isinstance(value, bool) else _must_be("True or False", path, value)


def _hook(path: str, value: Any) -> List[str]:
    return [] if value is None or callable(value) else _must_be("a function or None", path, value)


def _whole(path: str, value: Any) -> List[str]:
    if isinstance(value, bool) or not isinstance(value, int):
        return _must_be("a whole number", path, value)
    return []


def _at_least(minimum: int) -> Check:
    def check(path: str, value: Any) -> List[str]:
        if _whole(path, value) or value < minimum:
            return _must_be("a whole number, {} or more".format(minimum), path, value)
        return []
    return check


def _list(path: str, value: Any) -> List[str]:
    return [] if isinstance(value, (list, tuple)) else _must_be("a list", path, value)


def _names(path: str, value: Any) -> List[str]:
    if isinstance(value, (list, tuple, set, frozenset)) and all(isinstance(v, str) for v in value):
        return []
    return _must_be("a list of names", path, value)


def _mapping(path: str, value: Any) -> List[str]:
    """Source or target → {field: wire name}."""
    if isinstance(value, dict) and all(
        isinstance(names, dict) and all(isinstance(name, str) for name in names.values())
        for names in value.values()
    ):
        return []
    return _must_be("a dict of dicts, e.g. {'http': {'correlation_id': 'X-Correlation-ID'}}", path, value)


def _optional_dict(path: str, value: Any) -> List[str]:
    return [] if value is None or isinstance(value, dict) else _must_be("a dict", path, value)


def _transport_problem(path: str, item: Any, method: str) -> List[str]:
    if not callable(getattr(item, method, None)):
        return _must_be("a transport, an object with a `{}` method".format(method), path, item)
    if isinstance(item, type) and inspect.isfunction(inspect.getattr_static(item, method)):
        return ["{} is the class itself: write {}()".format(path, item.__name__)]
    return []


def _transports(method: str) -> Check:
    def check(path: str, value: Any) -> List[str]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            return _must_be("a list of transports", path, value)
        return [problem for index, item in enumerate(value)
                for problem in _transport_problem("{}[{}]".format(path, index), item, method)]
    return check


#: Section → key → what its value must be. `level`, the rules, the matrix and the policies
#: are checked in depth by the module that reads them.
SETTINGS: Dict[str, Dict[str, Check]] = {
    "logger": {
        "level": _any,
        "transports": _transports("log"),
        "on_log_failure": _hook,
        "capture_stdlib": _switch,
        "max_string_length": _at_least(0),
        "max_list_items": _at_least(0),
        "max_dict_keys": _at_least(0),
    },
    "masking": {
        "enable_default_rules": _switch,
        "rules": _list,
        "max_depth": _at_least(1),
        "on_masking_error": _hook,
        "exempt_transports": _names,
    },
    "context": {
        "inbound": _mapping,
        "outbound": _mapping,
        "custom_headers": _names,
        "max_inbound_length": _whole,
        "parse_traceparent": _switch,
    },
    "observability": {
        "transports": _transports("emit"),
        "enabled": _switch,
    },
}
_NAMED_BY_THE_APP: Dict[str, Check] = {
    "logging_matrix": _optional_dict,
    "retention_policies": _optional_dict,
}


def _section_problems(name: str, section: Any) -> List[str]:
    if not isinstance(section, dict):
        return _must_be("a dict", name, section)
    checks = SETTINGS[name]
    wrong = [problem for key, value in section.items() if key in checks
             for problem in checks[key]("{}.{}".format(name, key), value)]
    return unknown_keys(section, checks, name + ".") + wrong


def config_problems(raw: Any) -> List[str]:
    """Everything wrong with the config as written."""
    if not isinstance(raw, dict):
        return _must_be("a dict", "The config", raw)
    sections = [problem for name in SETTINGS if name in raw
                for problem in _section_problems(name, raw[name])]
    own = [problem for name, check in _NAMED_BY_THE_APP.items()
           for problem in check(name, raw.get(name))]
    return unknown_keys(raw, [*SETTINGS, *_NAMED_BY_THE_APP]) + sections + own
