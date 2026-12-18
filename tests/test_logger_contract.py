"""What a log call can never do: raise, or overwrite a field the framework writes.

The framework's value wins and the caller's is dropped, counted and reported once per
name — the rule sl4n took on 2026-12-12 (its R11), adapted to keyword fields.
"""

import datetime

import pytest

from slpy import ReservedFieldError, slpy
from slpy.sanitize import clean, clean_tree


class Spy:
    def __init__(self):
        self.entries = []

    def log(self, entry):
        self.entries.append(entry)


@pytest.fixture
async def app():
    if slpy.is_initialized:
        await slpy.shutdown()
    spy, seen = Spy(), []
    await slpy.init({
        "logger": {"transports": [spy], "on_log_failure": lambda exc, t: seen.append((exc, t))},
        "retention_policies": {"SOX": {"days": 90, "class": "SOX"}},
    })
    slpy.spy, slpy.seen = spy, seen
    yield slpy
    await slpy.shutdown()


@pytest.mark.parametrize("field", ["level", "message", "timestamp", "service"])
async def test_a_reserved_field_in_a_call_never_raises_and_never_wins(app, field):
    app.get_logger("svc").info("real", **{field: "forged", "kept": 1})
    entry = app.spy.entries[0]
    assert entry["level"] == "info"
    assert entry["message"] == "real"
    assert entry["service"] == "svc"
    assert entry["timestamp"] != "forged"
    assert entry["kept"] == 1
    assert app.get_stats().reserved_field_drops == 1


async def test_the_context_cannot_overwrite_the_core_fields(app):
    async with app.context(level="forged", message="forged", user_id="u"):
        app.get_logger("svc").info("real")
    entry = app.spy.entries[0]
    assert (entry["level"], entry["message"], entry["user_id"]) == ("info", "real", "u")


async def test_bindings_cannot_overwrite_the_core_fields(app):
    app.get_logger("svc").child(service="forged", a=1).info("real")
    assert (app.spy.entries[0]["service"], app.spy.entries[0]["a"]) == ("svc", 1)


async def test_nobody_but_with_retention_writes_the_retention_fields(app):
    forged = dict(retention="X", retention_class="X", retention_days=1, retention_until="2000-01-01")
    app.get_logger("svc").with_retention("SOX").child(**forged).info("tagged", **forged)
    app.get_logger("svc").info("untagged", **forged)
    tagged, untagged = app.spy.entries
    assert (tagged["retention"], tagged["retention_class"], tagged["retention_days"]) == ("SOX", "SOX", 90)
    assert tagged["retention_until"] > datetime.date.today().isoformat()
    assert not [k for k in untagged if k.startswith("retention")]


async def test_a_reserved_field_is_reported_once_per_name(app):
    log = app.get_logger("svc")
    log.info("a", level="x")
    log.info("b", level="x")
    log.info("c", service="x")
    assert [(type(e), e.field, t) for e, t in app.seen] == [
        (ReservedFieldError, "level", None), (ReservedFieldError, "service", None)]
    assert app.get_stats().reserved_field_drops == 3


async def test_the_message_can_still_be_passed_by_keyword(app):
    app.get_logger("svc").info(message="by keyword", a=1)
    assert app.spy.entries[0]["message"] == "by keyword"
    assert app.get_stats().reserved_field_drops == 0


async def test_a_field_named_force_does_not_bypass_the_level(app):
    app.get_logger("svc").debug("hidden", _force=True)
    assert app.spy.entries == []


async def test_an_entry_that_cannot_be_built_is_counted_not_raised(app, monkeypatch):
    def broken(*_):
        raise RuntimeError("sanitizer")

    monkeypatch.setattr("slpy.logger.clean_tree", broken)
    app.get_logger("svc").info("x")
    assert app.get_stats().failed_entries == 1
    assert isinstance(app.seen[0][0], RuntimeError)
    assert app.seen[0][1] is None


async def test_switching_policy_leaves_nothing_of_the_first(app):
    log = app.get_logger("svc").with_retention("SOX").with_retention({"years": 1, "class": "PCI"})
    log.info("x")
    entry = app.spy.entries[0]
    assert entry["retention_class"] == "PCI"
    assert "retention" not in entry and "retention_days" not in entry


# --- runtime changes reach every logger, derived ones included -----------------

async def test_set_level_reaches_child_loggers(app):
    child = app.get_logger("svc").child(a=1)
    tagged = app.get_logger("svc").with_retention("SOX")
    app.set_level("error")
    child.info("hidden")
    tagged.info("hidden")
    assert app.spy.entries == []


async def test_set_level_refuses_a_level_that_does_not_exist(app):
    with pytest.raises(ValueError, match="verbose"):
        app.set_level("verbose")


async def test_a_new_matrix_reaches_child_loggers(app):
    child = app.get_logger("svc").child(a=1)
    app.reconfigure_logging_matrix({"default": []})
    async with app.context(secret_plan="x"):
        child.info("m")
    assert "secret_plan" not in app.spy.entries[0]


# --- the sanitizer covers keys, tuples and C1 controls ---------------------------

def test_the_sanitizer_cleans_c1_controls():
    assert clean("a\x9b31mb\x85c") == "abc"


def test_the_fast_check_agrees_with_the_definition_of_a_control():
    from slpy.sanitize import _CONTROL, _is_control
    assert all(bool(_CONTROL.search(chr(n))) == _is_control(chr(n)) for n in range(0x3000))


def test_the_sanitizer_cleans_tuples_and_keys():
    assert clean_tree({"a\x1b[2J": ("\x1b[31mx",)}) == {"a": ("x",)}


def test_the_sanitizer_still_returns_a_clean_tuple_as_is():
    value = ("a", 1)
    assert clean_tree(value) is value
