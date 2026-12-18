"""One log line has a size, whatever it is given.

Defaults decided for 2.2.0: a text keeps 500 characters, a list 1000 items and a dict 500
keys (the last two are SyntropyLog's), all configurable, and a traceback is never cut.
"""

import json
import logging

import pytest

from slpy import slpy
from slpy.testing import SpyTransport


@pytest.fixture(params=["native", "python"])
async def start(request, monkeypatch):
    """Start slpy over a spy, once per masking engine."""
    if request.param == "python":
        monkeypatch.setattr("slpy.masking._native", None)

    async def _start(spy=None, logger=None, **config):
        spy = spy or SpyTransport()
        await slpy.init(dict(config, logger=dict(logger or {}, transports=[spy])))
        return spy

    if slpy.is_initialized:
        await slpy.shutdown()
    yield _start
    if slpy.is_initialized:
        await slpy.shutdown()


def log(**fields):
    slpy.get_logger("svc").info("m", **fields)


def nested(levels, inner):
    for _ in range(levels):
        inner = {"n": inner}
    return inner


# --- texts ------------------------------------------------------------------------

async def test_a_text_keeps_500_characters_by_default(start):
    spy = await start()
    log(body="x" * 501, fits="y" * 500)
    assert spy.last_entry["body"] == "x" * 497 + "..."
    assert spy.last_entry["fits"] == "y" * 500


async def test_the_message_and_nested_texts_are_cut_too(start):
    spy = await start(logger={"max_string_length": 10})
    slpy.get_logger("svc").info("m" * 50, a={"b": ["z" * 50]}, t=("z" * 50,))
    entry = spy.last_entry
    assert entry["message"] == "mmmmmmm..."
    assert entry["a"] == {"b": ["zzzzzzz..."]}
    assert list(entry["t"]) == ["zzzzzzz..."]


async def test_the_limit_is_configurable_and_zero_turns_it_off(start):
    spy = await start(logger={"max_string_length": 0, "max_list_items": 0, "max_dict_keys": 0})
    log(body="x" * 5000, items=list(range(3000)), keys={str(n): n for n in range(900)})
    assert len(spy.last_entry["body"]) == 5000
    assert len(spy.last_entry["items"]) == 3000
    assert len(spy.last_entry["keys"]) == 900


@pytest.mark.parametrize("limit", [1, 2, 3, 4])
async def test_a_cut_text_is_never_longer_than_its_limit(start, limit):
    spy = await start(logger={"max_string_length": limit})
    log(body="x" * 50)
    assert len(spy.last_entry["body"]) == limit


async def test_a_text_is_masked_whole_and_then_cut(start):
    spy = await start()
    log(card_number="4111-1111-1111-" + "1" * 600 + "9876", password="p" * 900)
    assert "1" not in spy.last_entry["card_number"]
    assert spy.last_entry["password"] == "[REDACTED]"


async def test_a_cut_cannot_leave_half_an_escape_sequence(start):
    spy = await start(logger={"max_string_length": 10})
    log(body="abcde\x1b[31mred" + "x" * 50)
    assert spy.last_entry["body"] == "abcde..."


async def test_a_value_that_becomes_a_long_text_is_cut_as_one(start):
    spy = await start(logger={"max_string_length": 40})
    log(error=ValueError("v" * 900), raw=b"b" * 900)
    assert spy.last_entry["error"] == ("ValueError: " + "v" * 900)[:37] + "..."
    assert len(spy.last_entry["raw"]) == 40


async def test_a_value_that_fits_keeps_its_type(start):
    spy = await start()
    error = ValueError("short")
    log(error=error)
    assert spy.last_entry["error"] is error


# --- a traceback is never cut -------------------------------------------------------

async def test_a_traceback_is_never_cut(start):
    spy = await start(logger={"capture_stdlib": True, "max_string_length": 50})
    try:
        raise RuntimeError("the end " + "x" * 900)
    except RuntimeError:
        logging.getLogger("lib").exception("failed")
    assert spy.last_entry["exception"].startswith("Traceback")
    assert spy.last_entry["exception"].endswith("x" * 900)


async def test_nor_one_the_application_puts_in_exception(start):
    spy = await start(logger={"max_string_length": 50})
    log(exception="T" * 900, nested={"exception": "T" * 900})
    assert spy.last_entry["exception"] == "T" * 900
    assert len(spy.last_entry["nested"]["exception"]) == 50


# --- lists and dicts ----------------------------------------------------------------

async def test_a_list_keeps_1000_items_and_says_how_many_it_lost(start):
    spy = await start()
    log(items=list(range(1500)), fits=list(range(1000)))
    assert len(spy.last_entry["items"]) == 1001
    assert spy.last_entry["items"][-1] == "[500 items omitted]"
    assert spy.last_entry["fits"] == list(range(1000))


async def test_a_dict_keeps_500_keys_and_says_how_many_it_lost(start):
    spy = await start()
    log(data={"k{}".format(n): n for n in range(620)})
    assert len(spy.last_entry["data"]) == 501
    assert spy.last_entry["data"]["_truncated"] == "120 keys omitted"


async def test_too_many_fields_never_push_out_the_ones_slpy_writes(start):
    spy = await start(logger={"max_dict_keys": 2}, retention_policies={"SOX": {"years": 7}})
    slpy.get_logger("svc").with_retention("SOX").info("m", a=1, b=2, c=3)
    entry = spy.last_entry
    assert (entry["a"], entry["b"], "c" in entry) == (1, 2, False)
    assert entry["_truncated"] == "1 keys omitted"
    assert {"level", "message", "timestamp", "service", "retention", "retention_until"} <= set(entry)


async def test_the_value_the_caller_passed_is_not_modified(start):
    await start()
    items, data = list(range(1500)), {str(n): "x" * 900 for n in range(600)}
    log(items=items, data=data)
    assert (len(items), len(data), len(data["0"])) == (1500, 600, 900)


# --- depth --------------------------------------------------------------------------

async def test_nothing_under_the_depth_limit_goes_out_in_clear(start):
    """Masking stops at `masking.max_depth`, and what lay below used to travel as it was."""
    spy = await start()
    log(d=nested(12, {"password": "hunter2"}))
    assert "hunter2" not in json.dumps(spy.last_entry)
    assert "[MAX_DEPTH]" in json.dumps(spy.last_entry)


async def test_every_level_masking_reaches_still_travels(start):
    spy = await start(masking={"max_depth": 20})
    log(d=nested(15, {"password": "hunter2", "ok": "x\x1b[2Jy", "long": "z" * 900}))
    text = json.dumps(spy.last_entry)
    assert "[REDACTED]" in text and "[MAX_DEPTH]" not in text
    assert "xy" in text and "z" * 498 not in text


async def test_a_value_inside_itself_ends_where_it_repeats(start):
    """Followed down to the depth limit, this list would have 900 ** 10 items."""
    spy = await start()
    loop = []
    loop.extend([loop] * 900)
    log(d=loop, twice=[{"a": 1}] * 2)
    assert spy.last_entry["d"] == ["[Circular]"] * 900
    assert spy.last_entry["twice"] == [{"a": 1}, {"a": 1}]


# --- who is bound by them --------------------------------------------------------------

async def test_an_exempt_sink_is_bound_by_the_limits_too(start):
    """Exempt skips the masking and nothing else, as in SyntropyLog."""
    spy = SpyTransport()
    spy.name = "ledger"
    await start(spy, logger={"max_string_length": 10}, masking={"exempt_transports": ["ledger"]})
    log(email="john@example.com")
    assert spy.last_entry["email"] == "john@ex..."


@pytest.mark.parametrize("name", ["max_string_length", "max_list_items", "max_dict_keys"])
@pytest.mark.parametrize("value", [-1, 1.5, "500", True, None])
async def test_a_limit_must_be_a_whole_number(start, name, value):
    with pytest.raises(ValueError, match="logger." + name):
        await start(logger={name: value})
