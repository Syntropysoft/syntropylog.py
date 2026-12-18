"""`logger.capture_stdlib`: everything written through Python's `logging` goes through slpy.

Off by default; when on, it takes over (Gabriel, 2026-12-18): the handlers that were there
stop writing until `shutdown()`, which puts them back. Adding one handler next to uvicorn's
would have left an unmasked copy of every line.
"""

import asyncio
import io
import json
import logging
import logging.config
import threading

import pytest

from slpy import AdapterTransport, ConsoleTransport, PrettyConsoleTransport, UniversalAdapter, slpy
from slpy.testing import SpyTransport

# What uvicorn installs (uvicorn.config.LOGGING_CONFIG): its own handlers, and `propagate`
# off, so nothing attached to the root logger ever sees these records.
UVICORN = {
    "version": 1, "disable_existing_loggers": False,
    "handlers": {"default": {"class": "logging.StreamHandler"}, "access": {"class": "logging.StreamHandler"}},
    "loggers": {
        "uvicorn": {"handlers": ["default"], "level": "INFO", "propagate": False},
        "uvicorn.error": {"level": "INFO"},
        "uvicorn.access": {"handlers": ["access"], "level": "INFO", "propagate": False},
    },
}


@pytest.fixture
def root():
    """Root logger and uvicorn's, left as they were."""
    touched = [logging.getLogger(n) for n in (None, "uvicorn", "uvicorn.error", "uvicorn.access", "lib", "quiet")]
    before = [(log, list(log.handlers), log.propagate, log.level) for log in touched]
    yield logging.getLogger()
    for log, handlers, propagate, level in before:
        log.handlers, log.propagate = handlers, propagate
        log.setLevel(level)


@pytest.fixture
async def start(root):
    async def _start(transport=None, capture=True, level="info", **config):
        spy = transport or SpyTransport()
        logger = dict(level=level, transports=[spy], capture_stdlib=capture, **config.pop("logger", {}))
        await slpy.init(dict(config, logger=logger))
        return spy

    if slpy.is_initialized:
        await slpy.shutdown()
    yield _start
    if slpy.is_initialized:
        await slpy.shutdown()


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


# --- taking over, and giving back ---------------------------------------------------

async def test_it_is_off_by_default(root, start):
    before = list(root.handlers)
    spy = SpyTransport()
    await slpy.init({"logger": {"transports": [spy]}})
    logging.getLogger("lib").error("x")
    assert spy.count == 0
    assert root.handlers == before


async def test_a_library_log_becomes_an_entry(start):
    spy = await start()
    logging.getLogger("lib").warning("pool at %d%%", 90)
    entry = spy.last_entry
    assert (entry["level"], entry["service"], entry["message"]) == ("warn", "lib", "pool at 90%")


async def test_uvicorn_is_captured_and_writes_nowhere_else(start):
    logging.config.dictConfig(UVICORN)
    stream = io.StringIO()
    for name in ("uvicorn", "uvicorn.access"):
        logging.getLogger(name).handlers[0].setStream(stream)
    spy = await start()
    logging.getLogger("uvicorn.error").info("started")
    logging.getLogger("uvicorn.access").info('%s - "%s %s"', "1.2.3.4", "GET", "/p")
    assert [(e["service"], e["message"]) for e in spy.entries] == [
        ("uvicorn.error", "started"), ("uvicorn.access", '1.2.3.4 - "GET /p"')]
    assert stream.getvalue() == ""


async def test_shutdown_puts_everything_back(root, start):
    logging.config.dictConfig(UVICORN)
    root.setLevel(logging.WARNING)
    loggers = [root, logging.getLogger("uvicorn"), logging.getLogger("uvicorn.access")]
    before = [(list(log.handlers), log.propagate, log.level) for log in loggers]
    await start()
    assert [list(log.handlers) for log in loggers[1:]] == [[], []]
    await slpy.shutdown()
    assert [(list(log.handlers), log.propagate, log.level) for log in loggers] == before


async def test_shutdown_keeps_what_the_app_changed_meanwhile(root, start):
    await start()
    added = logging.NullHandler()
    root.addHandler(added)
    root.setLevel(logging.ERROR)
    await slpy.shutdown()
    assert added in root.handlers
    assert root.level == logging.ERROR


async def test_a_logger_silenced_on_purpose_stays_silent(start):
    quiet = logging.getLogger("quiet")
    quiet.propagate = False
    quiet.addHandler(logging.NullHandler())
    spy = await start()
    quiet.error("x")
    assert spy.count == 0


async def test_a_failed_init_touches_nothing(root, start):
    before = list(root.handlers)
    with pytest.raises(ValueError):
        await start(logging_matrix={"info": "*"})
    assert root.handlers == before


@pytest.mark.parametrize("value", ["yes", 1, None])
async def test_the_switch_must_be_a_boolean(start, value):
    with pytest.raises(ValueError, match="capture_stdlib"):
        await start(capture=value)


# --- the same pipeline ---------------------------------------------------------------

async def test_extra_fields_are_masked_and_the_context_travels(start):
    spy = await start(logging_matrix={"default": ["request_id"]})
    async with slpy.context(request_id="r-1", dropped="x"):
        logging.getLogger("lib").info("login", extra={"email": "john@example.com", "attempt": 2})
    entry = spy.last_entry
    assert (entry["email"], entry["attempt"], entry["request_id"]) == ("j***@example.com", 2, "r-1")
    assert "dropped" not in entry


async def test_only_the_callers_fields_are_added(start):
    spy = await start()
    logging.getLogger("uvicorn.error").info("up", extra={"color_message": "\x1b[1mup"})
    assert set(spy.last_entry) == {"level", "message", "timestamp", "service"}


async def test_named_arguments_are_masked_in_the_message_too(start):
    """`%(email)s` names its value, so masking by name reaches it. `%s` does not."""
    spy = await start()
    logging.getLogger("lib").info("user %(email)s tried %(n)d times", {"email": "john@example.com", "n": 3})
    entry = spy.last_entry
    assert entry["message"] == "user j***@example.com tried 3 times"
    assert (entry["email"], entry["n"]) == ("j***@example.com", 3)


async def test_a_masked_argument_that_no_longer_fits_leaves_the_template(start):
    spy = await start()
    logging.getLogger("lib").info("pin %(password)d", {"password": 1234})
    assert spy.last_entry["message"] == "pin %(password)d"


async def test_positional_arguments_are_free_text(start):
    """By design, as everywhere in slpy: pinned so nobody reads more into the capture."""
    spy = await start()
    logging.getLogger("lib").info("user %s", "john@example.com")
    assert spy.last_entry["message"] == "user john@example.com"


async def test_a_reserved_extra_is_dropped(start):
    spy = await start()
    logging.getLogger("lib").info("m", extra={"level": "forged", "service": "forged"})
    assert (spy.last_entry["level"], spy.last_entry["service"]) == ("info", "lib")


async def test_the_timestamp_is_the_records_own(start):
    spy = await start()
    record = logging.LogRecord("lib", logging.INFO, "f", 1, "m", (), None)
    record.created = 0.0
    logging.getLogger("lib").handle(record)
    assert spy.last_entry["timestamp"].startswith("1970-01-01T00:00:00.000")


# --- exceptions ----------------------------------------------------------------------

async def test_an_exception_travels_with_its_traceback(start):
    spy = await start()
    try:
        raise RuntimeError("boom \x1b[31mred")
    except RuntimeError:
        logging.getLogger("lib").exception("failed")
    entry = spy.last_entry
    lines = entry["exception"].split("\n")
    assert entry["level"] == "error"
    assert lines[0] == "Traceback (most recent call last):"
    assert lines[-1] == "RuntimeError: boom red"


async def test_a_rule_can_redact_the_traceback(start):
    spy = await start(masking={"rules": [{"pattern": "^exception$", "strategy": "password"}]})
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logging.getLogger("lib").exception("failed")
    assert spy.last_entry["exception"] == "[REDACTED]"


async def test_exception_outside_an_except_block_adds_nothing(start):
    spy = await start()
    logging.getLogger("lib").exception("failed")
    assert "exception" not in spy.last_entry


# --- levels ----------------------------------------------------------------------------

@pytest.mark.parametrize("number,expected", [(10, "debug"), (15, "debug"), (20, "info"),
                                             (25, "info"), (30, "warn"), (40, "error"), (50, "error")])
async def test_levels_map_to_slpys(start, number, expected):
    spy = await start(level="debug")
    logging.getLogger("lib").log(number, "m")
    assert spy.last_entry["level"] == expected


async def test_slpys_level_decides_and_changes_at_runtime(start):
    spy = await start(level="warn")
    log = logging.getLogger("lib")
    log.info("hidden")
    assert not log.isEnabledFor(logging.INFO)          # libraries skip the work, too
    slpy.set_level("debug")
    log.debug("shown")
    slpy.set_level("silent")
    log.critical("hidden")
    assert [e["message"] for e in spy.entries] == ["shown"]


# --- it never raises, and never feeds itself --------------------------------------------

async def test_a_malformed_call_still_emits_its_template(start):
    spy = await start()
    logging.getLogger("lib").info("%d items", "many")
    assert spy.last_entry["message"] == "%d items"
    assert slpy.get_stats().failed_entries == 1


async def test_a_sink_whose_library_logs_does_not_loop(start):
    sent = []

    def executor(entry):
        logging.getLogger("httpx").info("HTTP Request: POST /logs")
        sent.append(entry["message"])

    await start(AdapterTransport(name="http", adapter=UniversalAdapter(executor=executor)))
    logging.getLogger("lib").info("one")
    slpy.get_logger("svc").info("two")
    assert sent == ["one", "two"]
    assert slpy.get_stats().sink_log_drops == 2


async def test_an_async_sink_whose_library_logs_does_not_loop(start):
    sent = []

    async def executor(entry):
        await asyncio.sleep(0)
        logging.getLogger("httpx").info("HTTP Request: POST /logs")
        sent.append(entry["message"])

    await start(AdapterTransport(name="http", adapter=UniversalAdapter(executor=executor)))
    logging.getLogger("lib").info("one")
    await settle()
    logging.getLogger("lib").info("two")               # the caller is not inside a delivery
    await settle()
    assert sent == ["one", "two"]


async def test_a_failure_hook_that_logs_does_not_loop(start):
    def down(entry):
        raise OSError("down")

    await start(AdapterTransport(name="a", adapter=UniversalAdapter(executor=down)),
                logger={"on_log_failure": lambda exc, t: logging.getLogger("alerts").error("sink: %s", exc)})
    logging.getLogger("lib").info("x")
    assert slpy.get_stats().transport_failures == 1


async def test_a_sink_waiting_for_a_thread_that_logs_does_not_deadlock(start):
    """logging.Handler holds a lock while it emits; this one must not."""
    done = []

    def executor(entry):
        if entry["message"] != "one":
            return
        worker = threading.Thread(target=lambda: logging.getLogger("pool").info("from the pool"), daemon=True)
        worker.start()
        worker.join(2)
        done.append(not worker.is_alive())

    await start(AdapterTransport(name="a", adapter=UniversalAdapter(executor=executor)))
    logging.getLogger("lib").info("one")
    assert done == [True]


async def test_the_console_writes_it_as_one_json_line(start, capsys):
    await start(ConsoleTransport())
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logging.getLogger("lib").exception("failed")
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    assert json.loads(out)["exception"].endswith("RuntimeError: boom")


async def test_the_pretty_console_writes_the_traceback_below_the_entry(start, capsys):
    await start(PrettyConsoleTransport(colors=True))
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logging.getLogger("lib").exception("failed", extra={"attempt": 2})
    first, *rest = capsys.readouterr().out.rstrip("\n").split("\n")
    assert "failed" in first and "attempt=2" in first
    assert rest[0] == "Traceback (most recent call last):"
    assert rest[-1] == "RuntimeError: boom"


async def test_a_disabled_logger_stays_out(start):
    """The documented way to silence uvicorn's access line."""
    spy = await start()
    access = logging.getLogger("uvicorn.access")
    access.disabled = True
    try:
        access.info('GET /reset?token=abc')
    finally:
        access.disabled = False
    assert spy.count == 0


async def test_an_exempt_sink_gets_the_fields_unmasked_and_the_whole_traceback(start):
    spy = SpyTransport()
    spy.name = "ledger"
    await start(spy, masking={"exempt_transports": ["ledger"]})
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        logging.getLogger("lib").exception("failed", extra={"email": "john@example.com"})
    assert spy.last_entry["email"] == "john@example.com"
    assert "\n" in spy.last_entry["exception"]
