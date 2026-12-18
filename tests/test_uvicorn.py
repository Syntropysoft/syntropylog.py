"""`capture_stdlib` under a real uvicorn: its own process, its own logging, real requests.

`test_stdlib_capture.py` reproduces uvicorn's logging by hand; this is what notices that
uvicorn changed it. CI installs uvicorn; elsewhere the file is skipped without it.
"""

import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

pytest.importorskip("uvicorn")

APP = '''
import logging

from slpy import slpy
from slpy.fastapi import SyntropyMiddleware


async def lifespan(receive, send):
    while True:
        message = await receive()
        if message["type"] == "lifespan.startup":
            await slpy.init({
                "logger": {"capture_stdlib": True},
                "context": {"inbound": {"default": {"correlation_id": "X-Id"}}},
            })
            await send({"type": "lifespan.startup.complete"})
            continue
        await slpy.shutdown()
        await send({"type": "lifespan.shutdown.complete"})
        return


async def routes(scope, receive, send):
    if scope["type"] == "lifespan":
        return await lifespan(receive, send)
    if scope["path"] == "/boom":
        raise RuntimeError("boom")
    logging.getLogger("lib").info("user %(email)s", {"email": "john@example.com"})
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


app = SyntropyMiddleware(routes)
'''


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _get(url, deadline):
    """The status of a GET, retried while the server is still starting."""
    request = urllib.request.Request(url, headers={"X-Id": "req-1"})
    while True:
        try:
            return urllib.request.urlopen(request, timeout=5).status
        except urllib.error.HTTPError as error:
            return error.code
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


@pytest.fixture(scope="module")
def output(tmp_path_factory):
    """What the process wrote while it served two requests and stopped, in lines."""
    folder = tmp_path_factory.mktemp("served")
    (folder / "served.py").write_text(APP)
    port = _free_port()
    repo = str(pathlib.Path(__file__).resolve().parent.parent)
    log = folder / "output.txt"
    with log.open("wb") as sink:
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "served:app", "--port", str(port)],
            cwd=str(folder), stdout=sink, stderr=subprocess.STDOUT,
            env=dict(os.environ, PYTHONPATH=os.pathsep.join([repo, str(folder)])),
        )
        try:
            deadline = time.monotonic() + 20
            url = "http://127.0.0.1:{}".format(port)
            assert _get(url + "/ok?token=abc", deadline) == 200, log.read_text()
            assert _get(url + "/boom", deadline) == 500
            server.send_signal(signal.SIGINT)
            server.wait(timeout=20)
        finally:
            if server.poll() is None:
                server.kill()
                server.wait()
    return log.read_text().splitlines()


@pytest.fixture(scope="module")
def entries(output):
    return [json.loads(line) for line in output if line.startswith("{")]


def _from(entries, service):
    return [entry for entry in entries if entry["service"] == service]


def test_while_slpy_is_up_nothing_is_written_outside_it(output):
    """uvicorn's own format is left only for before `init()` and after `shutdown()`."""
    captured = [index for index, line in enumerate(output) if line.startswith("{")]
    between = output[captured[0]:captured[-1] + 1]
    assert all(line.startswith("{") for line in between), output


def test_each_request_is_written_once_with_its_correlation_id(entries):
    ok = [entry for entry in _from(entries, "uvicorn.access") if "/ok" in entry["message"]]
    assert len(ok) == 1
    assert ok[0]["correlation_id"] == "req-1"


def test_the_access_line_carries_the_query_string_as_written(entries):
    """Free text, documented as such: masking goes by field name."""
    assert any("/ok?token=abc" in entry["message"] for entry in _from(entries, "uvicorn.access"))


def test_a_library_called_by_the_endpoint_is_masked_and_in_context(entries):
    line, = _from(entries, "lib")
    assert line["message"] == "user j***@example.com"
    assert line["correlation_id"] == "req-1"


def test_an_unhandled_exception_arrives_with_its_traceback(entries):
    error, = [entry for entry in _from(entries, "uvicorn.error") if entry["level"] == "error"]
    assert error["exception"].startswith("Traceback")
    assert "RuntimeError: boom" in error["exception"]
