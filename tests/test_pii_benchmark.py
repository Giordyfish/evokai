"""The public accuracy test (docs/pii-benchmark.md): its texts, its score, what the page says."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
from pathlib import Path

import pytest

from evokai.guard import pii

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "pii_benchmark_run", ROOT / "scripts" / "pii_benchmark" / "run.py"
)
assert _SPEC and _SPEC.loader
run = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = run
_SPEC.loader.exec_module(run)


def test_a_value_covered_in_part_is_missed_and_a_neutral_one_does_not_count() -> None:
    (one,) = run.parse("## g\nSono [[who|Nora Tosi]] di {{Lecce}}, lotto 12, [[tel|333 1]]")
    text = one.text
    assert text == "Sono Nora Tosi di Lecce, lotto 12, 333 1"

    def at(value: str) -> tuple[int, int, str]:
        return text.rindex(value), text.rindex(value) + len(value), "x"

    s = run.score([one], [[at("Nora"), at("Lecce"), at("12"), at("333"), at(" 1")]])
    assert (s.total.total(), s.found.total(), s.partly) == (2, 1, 1)
    assert s.missed == [("g", "Nora Tosi", "who")]
    assert s.false == [("g", "12", "x")]


def test_a_mark_left_open_is_refused() -> None:
    with pytest.raises(ValueError, match="not closed"):
        run.parse("## g\nSono [[who|Nora")


def test_the_codes_made_for_the_texts_are_valid() -> None:
    kinds = {"cf": "codice_fiscale", "vat": "partita_iva", "card": "card", "iban": "iban"}
    seen = 0
    for name in run.SETS:
        for t in run.load(name):
            for a, b, kind in t.gold:
                if of := kinds.get(kind):
                    spans = pii.split(t.text, frozenset(pii.PII_TYPES), (), frozenset())[0]
                    assert any(s.type == of and s.start <= a and s.end >= b for s in spans), kind
                    seen += 1
    assert seen > 20


async def test_the_levels_are_not_worse_than_the_page_says() -> None:
    results = await run.measure(run.SETS, ("basic", "light"), None)
    page = (ROOT / "docs" / "pii-benchmark.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\|.*\| `(basic|light)` \| (\d+) \(\d+%\) \| (\d+) \|$", page, re.M)
    said = iter(rows)
    for name in ("it-heldout", "en-heldout", "it-first", "it-second", "en-first"):
        for level in ("basic", "light"):
            row, found, false = next(said)
            assert row == level
            s = results[name][level]
            assert s.found.total() >= int(found), (name, level, s.missed)
            assert len(s.false) <= int(false), (name, level, s.false)
    assert next(said, None) is None


def test_the_script_runs_by_itself() -> None:
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [sys.executable, str(ROOT / "scripts/pii_benchmark/run.py"), "--set", "en-first", "--json"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert json.loads(done.stdout)["en-first"]["light"]["values"] == 14
