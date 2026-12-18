"""The guides in `docs/` described, for months, a library that did not exist. Now each
example in them runs, and what it prints is what the page says it prints.
"""

import pathlib
import re

import pytest

from slpy import slpy

ROOT = pathlib.Path(__file__).resolve().parent.parent
GUIDES = ["data_masking.md", "logger_matrix.md", "lifecycle.md"]

_BLOCK = re.compile(r"^```(\w+)\n(.*?)^```$", re.MULTILINE | re.DOTALL)
_TIMESTAMP = re.compile(r'("timestamp":")[^"]+')
_LINK = re.compile(r"\]\((?!https?:)([^)#]+)")


def _examples(guide):
    """Each python block, with the block that follows it when that is its output."""
    blocks = _BLOCK.findall((ROOT / "docs" / guide).read_text(encoding="utf-8"))
    for index, (language, code) in enumerate(blocks):
        if language != "python":
            continue
        following = blocks[index + 1] if index + 1 < len(blocks) else ("", "")
        output = following[1] if following[0] in ("json", "text") else ""
        yield pytest.param(code, output, id="{}-{}".format(guide, index))


@pytest.fixture(autouse=True)
def stopped(monkeypatch):
    monkeypatch.delenv("SLPY_LOG_LEVEL", raising=False)
    yield
    assert not slpy.is_initialized


@pytest.mark.parametrize("code, output", [case for guide in GUIDES for case in _examples(guide)])
def test_the_example_prints_what_the_guide_says(code, output, capsys):
    if "fastapi" in code:
        pytest.importorskip("fastapi")
    exec(compile(code, "example", "exec"), {"__name__": "example"})
    assert _TIMESTAMP.sub(r"\1…", capsys.readouterr().out) == output


@pytest.mark.parametrize("guide", GUIDES)
def test_every_link_in_a_guide_leads_somewhere(guide):
    for target in _LINK.findall((ROOT / "docs" / guide).read_text(encoding="utf-8")):
        assert (ROOT / "docs" / target).exists(), target
