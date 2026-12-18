"""A log that cannot be delivered is counted, reported or spooled — never lost in silence.

Until 2.0.0 `AdapterTransport` and the console transports swallowed their own errors, so
the logger's isolation, `get_stats()` and `DurableFileTransport` never heard of them: the
README's durable audit example lost every entry of an outage with every counter at zero.
"""

import asyncio
import datetime
import decimal
import io
import json
import os
import uuid

import pytest

from slpy import (AdapterTransport, ConsoleTransport, DurableFileTransport,
                  PrettyConsoleTransport, UniversalAdapter, slpy)


@pytest.fixture
async def fresh_slpy():
    if slpy.is_initialized:
        await slpy.shutdown()
    yield slpy
    if slpy.is_initialized:
        await slpy.shutdown()


class Store:
    """A destination that can be down. `save` is sync, `asave` is async."""

    def __init__(self, down=False):
        self.down = down
        self.saved = []

    def save(self, entry):
        if self.down:
            raise OSError("store down")
        self.saved.append(entry["message"])

    async def asave(self, entry):
        await asyncio.sleep(0)
        self.save(entry)


class Sink:
    def __init__(self, down=False):
        self.down = down
        self.got = []

    def log(self, entry):
        if self.down:
            raise OSError("sink down")
        self.got.append(entry["message"])


def adapter(executor, **kwargs):
    return AdapterTransport(name="audit", adapter=UniversalAdapter(executor=executor), **kwargs)


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


async def start(app, transport, **logger):
    await app.init({"logger": dict(transports=[transport], **logger)})
    return app.get_logger("svc")


# ---------------------------------------------------------------------------
# AdapterTransport — a failure is visible
# ---------------------------------------------------------------------------

async def test_a_failing_sync_executor_is_counted_and_reported(fresh_slpy):
    seen = []
    log = await start(fresh_slpy, adapter(Store(down=True).save),
                      on_log_failure=lambda exc, t: seen.append((type(exc), t.name)))
    log.info("x")
    assert fresh_slpy.get_stats().transport_failures == 1
    assert seen == [(OSError, "audit")]


async def test_a_failing_formatter_is_counted(fresh_slpy):
    log = await start(fresh_slpy, adapter(Store().save, formatter=lambda e: e["nope"]))
    log.info("x")
    assert fresh_slpy.get_stats().transport_failures == 1


async def test_a_failing_async_executor_is_counted_and_reported(fresh_slpy):
    seen = []
    log = await start(fresh_slpy, adapter(Store(down=True).asave),
                      on_log_failure=lambda exc, t: seen.append(type(exc)))
    log.info("x")
    await settle()
    assert fresh_slpy.get_stats().transport_failures == 1
    assert seen == [OSError]


async def test_a_lambda_that_returns_a_coroutine_is_awaited(fresh_slpy):
    store = Store()
    log = await start(fresh_slpy, adapter(lambda e: store.asave(e)))
    log.info("x")
    await settle()
    assert store.saved == ["x"]


def test_an_async_executor_runs_without_a_loop():
    store = Store()
    adapter(store.asave).log({"message": "x"})
    assert store.saved == ["x"]


# ---------------------------------------------------------------------------
# DurableFileTransport over AdapterTransport — the README's example
# ---------------------------------------------------------------------------

async def test_the_documented_durable_adapter_survives_an_outage(fresh_slpy, tmp_path):
    store, spool = Store(down=True), str(tmp_path / "s.jsonl")
    log = await start(fresh_slpy, DurableFileTransport(adapter(store.save), spool))
    log.audit("one")
    log.audit("two")
    assert os.path.exists(spool)
    store.down = False
    log.audit("three")
    assert store.saved == ["one", "two", "three"]
    assert not os.path.exists(spool)


async def test_a_durable_async_adapter_survives_an_outage(fresh_slpy, tmp_path):
    store, spool = Store(down=True), str(tmp_path / "s.jsonl")
    log = await start(fresh_slpy, DurableFileTransport(adapter(store.asave), spool))
    log.audit("one")
    await settle()
    log.audit("two")
    await settle()
    assert [json.loads(line)["message"] for line in open(spool)] == ["one", "two"]
    store.down = False
    log.audit("three")
    log.audit("four")                      # arrives while the backlog is being drained
    await settle()
    assert store.saved == ["one", "two", "three", "four"]
    assert not os.path.exists(spool)


async def test_an_async_spool_is_kept_until_delivery_is_confirmed(tmp_path):
    spool = tmp_path / "s.jsonl"
    spool.write_text('{"message":"one"}\n')
    gate, store = asyncio.Event(), Store()

    async def slow(entry):
        await gate.wait()
        store.save(entry)

    DurableFileTransport(adapter(slow), str(spool))
    await settle()
    assert spool.exists()                  # in flight, not delivered: still on disk
    gate.set()
    await settle()
    assert store.saved == ["one"]
    assert not spool.exists()


# ---------------------------------------------------------------------------
# The spool itself
# ---------------------------------------------------------------------------

def test_a_truncated_spool_line_does_not_stop_the_start(tmp_path):
    spool = tmp_path / "s.jsonl"
    spool.write_text('{"message":"ok"}\n"not an entry"\n{"mess')
    sink, corrupt = Sink(), []
    DurableFileTransport(sink, str(spool), on_corrupt_line=lambda exc, line: corrupt.append(line))
    assert sink.got == ["ok"]
    assert corrupt == ['"not an entry"', '{"mess']
    assert not spool.exists()


def test_an_entry_spooled_after_a_truncated_line_survives(tmp_path):
    spool = tmp_path / "s.jsonl"
    spool.write_text('{"mess')
    sink = Sink(down=True)
    durable = DurableFileTransport(sink, str(spool))
    durable.log({"message": "one"})
    spool_text = '{"mess'                  # a crash mid-append, with the sink still down
    with open(str(spool), "a") as f:
        f.write(spool_text)
    durable.log({"message": "two"})
    sink.down = False
    durable.log({"message": "three"})
    assert sink.got == ["one", "two", "three"]


def test_an_unwritable_spool_does_not_stop_the_sink_from_being_retried(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    sink = Sink(down=True)
    durable = DurableFileTransport(sink, str(blocker / "s.jsonl"))
    with pytest.raises(OSError):           # lost, and the logger counts it
        durable.log({"message": "one"})
    sink.down = False
    durable.log({"message": "two"})
    durable.log({"message": "three"})
    assert sink.got == ["two", "three"]


def test_an_outage_and_its_recovery_are_reported_once(tmp_path):
    events, sink = [], Sink(down=True)
    durable = DurableFileTransport(
        sink, str(tmp_path / "s.jsonl"),
        on_outage_started=lambda exc: events.append(("down", type(exc))),
        on_backlog_drained=lambda delivered: events.append(("up", delivered)),
    )
    durable.log({"message": "one"})
    durable.log({"message": "two"})
    sink.down = False
    durable.log({"message": "three"})
    durable.log({"message": "four"})
    assert events == [("down", OSError), ("up", 3)]


def test_a_broken_durable_callback_does_not_break_delivery(tmp_path):
    def broken(_):
        raise RuntimeError("callback")

    sink = Sink(down=True)
    durable = DurableFileTransport(sink, str(tmp_path / "s.jsonl"),
                                   on_outage_started=broken, on_backlog_drained=broken)
    durable.log({"message": "one"})
    sink.down = False
    durable.log({"message": "two"})
    assert sink.got == ["one", "two"]


# ---------------------------------------------------------------------------
# Console — a value json cannot write does not cost the line
# ---------------------------------------------------------------------------

CYCLE = {}
CYCLE["self"] = CYCLE


class Unprintable:
    def __str__(self):
        raise RuntimeError("no str")


@pytest.mark.parametrize("value,expected", [
    (datetime.datetime(2026, 1, 2, 3, 4), "2026-01-02T03:04:00"),
    (datetime.date(2026, 1, 2), "2026-01-02"),
    (uuid.UUID(int=1), "00000000-0000-0000-0000-000000000001"),
    (decimal.Decimal("1.50"), "1.50"),
    ({1}, "{1}"),
    (ValueError("boom"), "ValueError: boom"),
    (float("nan"), "NaN"),
    (float("inf"), "Infinity"),
    (float("-inf"), "-Infinity"),
    ([1.5, float("nan")], [1.5, "NaN"]),
    ({(1, 2): "v"}, {"(1, 2)": "v"}),
    (Unprintable(), "<unserializable Unprintable>"),
], ids=lambda v: type(v).__name__)
@pytest.mark.parametrize("transport", [ConsoleTransport, lambda: PrettyConsoleTransport(colors=False)],
                         ids=["console", "pretty"])
async def test_the_console_writes_every_value(fresh_slpy, capsys, transport, value, expected):
    log = await start(fresh_slpy, transport())
    log.info("m", v=value)

    def refuse(name):
        raise AssertionError("%s is not JSON" % name)

    assert json.loads(capsys.readouterr().out, parse_constant=refuse)["v"] == expected


async def test_the_console_writes_a_cyclic_value(fresh_slpy, capsys):
    log = await start(fresh_slpy, ConsoleTransport())
    log.info("m", v=CYCLE)
    out = capsys.readouterr().out
    assert json.loads(out)["message"] == "m"
    assert "[Circular]" in out


@pytest.mark.parametrize("encoding,text", [("ascii", "ñandú"), ("utf-8", "\ud800")])
async def test_the_console_writes_what_stdout_cannot_encode(fresh_slpy, monkeypatch, encoding, text):
    raw = io.BytesIO()
    monkeypatch.setattr("sys.stdout", io.TextIOWrapper(raw, encoding=encoding))
    log = await start(fresh_slpy, ConsoleTransport())
    log.info("m", v=text)
    assert json.loads(raw.getvalue().decode("ascii"))["v"] == text


async def test_a_closed_stdout_is_counted(fresh_slpy, monkeypatch):
    class Closed:
        def write(self, _):
            raise BrokenPipeError()

        def flush(self):
            pass

    log = await start(fresh_slpy, ConsoleTransport())
    monkeypatch.setattr("sys.stdout", Closed())
    log.info("m")
    assert fresh_slpy.get_stats().transport_failures == 1


def test_the_spool_keeps_a_non_finite_number(tmp_path):
    spool = tmp_path / "s.jsonl"
    DurableFileTransport(Sink(down=True), str(spool)).log({"message": "x", "v": float("nan")})
    assert '"v":"NaN"' in spool.read_text()
