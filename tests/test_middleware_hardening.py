"""SyntropyMiddleware as plain ASGI: no framework needed, and it never breaks a request."""

import pytest

from slpy import slpy
from slpy.fastapi import SyntropyMiddleware

NAMES = {"correlation_id": "X-Correlation-ID", "tenant_id": "X-Tenant"}


class Spy:
    def __init__(self):
        self.entries = []

    def log(self, entry):
        self.entries.append(entry)


@pytest.fixture
async def spy():
    if slpy.is_initialized:
        await slpy.shutdown()
    yield Spy()
    if slpy.is_initialized:
        await slpy.shutdown()


async def start(spy, **context):
    await slpy.init({
        "logger": {"transports": [spy]}, "observability": {"enabled": False},
        "context": dict({"inbound": {"default": NAMES}, "outbound": {"http": NAMES}}, **context),
    })


async def ok(scope, receive, send):
    if slpy.is_initialized:
        slpy.get_logger("svc").info("in")
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


async def request(app, headers=(), scope_type="http"):
    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {"type": scope_type, "method": "GET", "path": "/p",
             "headers": [(k.lower().encode(), v.encode("latin-1")) for k, v in dict(headers).items()]}
    await SyntropyMiddleware(app)(scope, receive, send)
    return {k.decode().lower(): v.decode() for k, v in sent[0].get("headers", [])} if sent else {}


async def test_an_inbound_value_that_is_too_long_is_replaced_not_cut(spy):
    await start(spy, custom_headers=["X-Flag"])
    headers = await request(ok, {"X-Correlation-ID": "A" * 129, "X-Tenant": "B" * 129, "X-Flag": "C" * 129})
    entry = spy.entries[0]
    assert len(entry["correlation_id"]) == 36
    assert headers["x-correlation-id"] == entry["correlation_id"]
    assert "tenant_id" not in entry and "x_flag" not in entry


async def test_an_inbound_value_at_the_limit_is_kept(spy):
    await start(spy)
    await request(ok, {"X-Correlation-ID": "A" * 128})
    assert spy.entries[0]["correlation_id"] == "A" * 128


@pytest.mark.parametrize("limit,length,kept", [(10, 11, False), (0, 5000, True)])
async def test_the_inbound_limit_is_configurable(spy, limit, length, kept):
    await start(spy, max_inbound_length=limit)
    await request(ok, {"X-Tenant": "B" * length})
    assert ("tenant_id" in spy.entries[0]) is kept


async def test_a_request_before_init_is_served(spy):
    assert await request(ok) == {}


async def test_a_header_the_app_set_wins(spy):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"x-correlation-id", b"from-app")]})

    await start(spy)
    assert (await request(app, {"X-Correlation-ID": "inbound"}))["x-correlation-id"] == "from-app"


async def test_other_scopes_pass_through_untouched(spy):
    seen = []

    async def app(scope, receive, send):
        seen.append((scope["type"], slpy.get("method")))

    await start(spy)
    await request(app, scope_type="websocket")
    assert seen == [("websocket", None)]


async def test_an_unhandled_500_carries_the_header_when_slpy_wraps_the_app(spy):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    api = FastAPI()

    @api.get("/boom")
    async def boom():
        raise RuntimeError("x")

    await start(spy)
    client = TestClient(SyntropyMiddleware(api), raise_server_exceptions=False)
    response = client.get("/boom", headers={"X-Correlation-ID": "req-1"})
    assert response.status_code == 500
    assert response.headers["x-correlation-id"] == "req-1"


async def test_a_handled_error_carries_the_header_with_add_middleware(spy):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    api = FastAPI()
    api.add_middleware(SyntropyMiddleware)

    @api.get("/down")
    async def down():
        raise HTTPException(503)

    await start(spy)
    response = TestClient(api).get("/down", headers={"X-Correlation-ID": "req-1"})
    assert (response.status_code, response.headers["x-correlation-id"]) == (503, "req-1")


# --- W3C traceparent, resolved as SyntropyLog does -----------------------------------

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
TRACEPARENT = "00-%s-00f067aa0ba902b7-01" % TRACE


async def test_the_trace_id_is_the_correlation_id_when_there_is_no_other(spy):
    await start(spy)
    headers = await request(ok, {"traceparent": TRACEPARENT.upper()})
    assert spy.entries[0]["correlation_id"] == TRACE
    assert headers["x-correlation-id"] == TRACE


async def test_the_declared_header_wins_over_traceparent(spy):
    await start(spy)
    await request(ok, {"X-Correlation-ID": "mine", "traceparent": TRACEPARENT})
    assert spy.entries[0]["correlation_id"] == "mine"


async def test_a_declared_header_over_the_cap_falls_back_to_traceparent(spy):
    await start(spy)
    await request(ok, {"X-Correlation-ID": "A" * 129, "traceparent": TRACEPARENT})
    assert spy.entries[0]["correlation_id"] == TRACE


@pytest.mark.parametrize("value", [
    "", "garbage", "00-" + "0" * 32 + "-00f067aa0ba902b7-01", TRACEPARENT + "-extra",
    TRACEPARENT[:-1], TRACEPARENT.replace("4", "g"), TRACEPARENT + "\n" + TRACE,
])
async def test_an_invalid_traceparent_is_ignored(spy, value):
    await start(spy)
    await request(ok, {"traceparent": value})
    assert len(spy.entries[0]["correlation_id"]) == 36


async def test_traceparent_can_be_turned_off(spy):
    await start(spy, parse_traceparent=False)
    await request(ok, {"traceparent": TRACEPARENT})
    assert len(spy.entries[0]["correlation_id"]) == 36
