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


def test_the_options_section_is_a_valid_definition() -> None:
    raw = _section_yaml("### Options")
    defn, problems = parse({"name": "options", "title": "Options", **raw})
    assert defn is not None and problems == []
    offices = raw["vars"]["offices"]
    office = render(
        "{{ (vars.offices | where('name', steps.pick.output.office) | first).address }}",
        {"vars": {"offices": offices}, "steps": {"pick": {"output": {"office": "Repairs"}}}},
    )
    assert office == "repairs@acme.example"


def test_the_mail_trigger_of_the_guide_is_valid() -> None:
    raw = _section_yaml("### A new message")
    defn, problems = parse({
        "name": "mail",
        "title": "Mail",
        **raw,
        "steps": [{"id": "wait", "kind": "wait", "seconds": 1}],
    })
    assert defn is not None and problems == []


def _section_yaml(heading: str) -> dict:
    text = DOC.read_text(encoding="utf-8")
    block = re.search(r"```yaml\n(.*?)```", text[text.index(f"{heading}\n") :], re.S)
    assert block is not None
    return yaml.safe_load(block.group(1))
