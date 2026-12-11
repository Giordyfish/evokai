"""The workflow examples in docs/workflows.md parse and read what their agents answer."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from evokai.workflows.definitions import parse
from evokai.workflows.expressions import render

DOC = Path(__file__).resolve().parents[1] / "docs" / "workflows.md"
DRAFT = "Dear customer, your return is overdue."


def _example(title: str) -> dict:
    text = DOC.read_text(encoding="utf-8")
    section = text[text.index(f"## {title}") :]
    block = re.search(r"```yaml\n(.*?)```", section, re.S)
    assert block is not None
    return yaml.safe_load(block.group(1))


def test_example_1_shows_and_sends_the_drafted_text() -> None:
    raw = _example("Example 1")
    defn, problems = parse(raw)
    assert defn is not None and problems == []
    steps = {s["id"]: s for s in raw["steps"]}
    # reminder-writer answers text: the step's output is the string itself.
    ctx = {
        "input": {"since": "2026-11-16"},
        "steps": {
            "draft": {"output": DRAFT},
            "approve": {
                "output": {"approved": True, "values": DRAFT, "changes": [], "edited": False}
            },
        },
    }
    assert render(steps["approve"]["details"], ctx) == {"message": DRAFT}
    assert render(steps["send"]["arguments"]["message"], ctx) == DRAFT
