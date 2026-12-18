"""Every script in `examples/` runs. Number 09 went on configuring
`context.targets` long after the key was renamed, and printed empty headers.
"""

import pathlib
import runpy

import pytest

from slpy import slpy

EXAMPLES = sorted((pathlib.Path(__file__).resolve().parent.parent / "examples").glob("*.py"))


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.stem)
def test_the_example_runs(path, capsys, monkeypatch):
    monkeypatch.delenv("SLPY_LOG_LEVEL", raising=False)
    if "fastapi" in path.name:
        pytest.importorskip("fastapi")
    # The FastAPI one is a module for uvicorn to serve: running it only defines the app.
    runpy.run_path(str(path), run_name="__main__")
    assert not slpy.is_initialized
    assert capsys.readouterr().out or "fastapi" in path.name


def test_the_propagation_example_shows_the_names_of_each_target(capsys):
    path, = [path for path in EXAMPLES if path.name.startswith("09")]
    runpy.run_path(str(path), run_name="__main__")
    out = capsys.readouterr().out
    assert "{'correlationId': 'req-002', 'traceId': 'trace-abc'}" in out
    assert "{'X-Correlation-ID': 'req-001'}" in out
