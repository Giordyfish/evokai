#!/usr/bin/env python3
"""Measure what the three levels of ``pii.model`` find in invented texts (docs/pii-benchmark.md).

    uv run python scripts/pii_benchmark/run.py                      # basic and light
    uv run python scripts/pii_benchmark/run.py --model models/pii   # strong too
    uv run python scripts/pii_benchmark/run.py --model models/pii --details
    uv run python scripts/pii_benchmark/run.py --model models/pii --json > results.json

Nothing leaves the computer: ``strong`` runs the local model from its folder
(``scripts/fetch-pii-model.py``).

The texts are in the ``.txt`` files beside this script. ``## name`` starts a group and ``%%`` parts
two texts. ``[[type|value]]`` is personal data to cover; ``{{value}}`` does not count either way (a
city, a company, a date); anything else that is covered is a false alarm. ``@kind:body@`` is a
number whose check characters are computed here, so that every code is valid and none is copied
from a real document.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).resolve().parent
SETS = ("it-first", "it-second", "it-heldout", "en-first", "en-heldout")
LEVELS = ("basic", "light", "strong")

Mark = tuple[int, int, str]
"""(start, end, type)."""


@dataclass
class Text:
    """One text, its marks taken out."""

    group: str
    text: str
    gold: list[Mark] = field(default_factory=list)
    neutral: list[Mark] = field(default_factory=list)


@dataclass
class Score:
    """What a level did on a set."""

    total: Counter[str] = field(default_factory=Counter)
    found: Counter[str] = field(default_factory=Counter)
    partly: int = 0
    """Values hidden only in part: they count as missed."""
    false: list[tuple[str, str, str]] = field(default_factory=list)
    """(group, text, type) hidden without being personal data."""
    missed: list[tuple[str, str, str]] = field(default_factory=list)
    """(group, value, type)."""
    ms: list[float] = field(default_factory=list)


# numbers with their check characters

_ODD = [1, 0, 5, 7, 9, 13, 15, 17, 19, 21]
_ODD_LETTERS = [*_ODD, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]


def _codice_fiscale(body: str) -> str:
    total = 0
    for i, c in enumerate(body):
        at = int(c) if c.isdigit() else ord(c) - 65
        total += at if i % 2 else (_ODD if c.isdigit() else _ODD_LETTERS)[at]
    return body + chr(65 + total % 26)


def _luhn(body: str) -> str:
    total = 0
    for i, c in enumerate(reversed(body)):
        d = int(c) * (1 if i % 2 else 2)
        total += d - 9 if d > 9 else d
    return body + str(-total % 10)


def _iban(body: str) -> str:
    country, account = body[:2], body[2:]
    n = int("".join(str(int(c, 36)) for c in f"{account}{country}00"))
    return f"{country}{98 - n % 97:02d}{account}"


def _fours(value: str) -> str:
    return " ".join(value[i : i + 4] for i in range(0, len(value), 4))


def _pesel(body: str) -> str:
    weights = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
    return body + str(-sum(int(c) * w for c, w in zip(body, weights, strict=True)) % 10)


def _nhs(body: str) -> str:
    check = (11 - sum(int(d) * (10 - i) for i, d in enumerate(body)) % 11) % 11
    if check == 10:
        raise ValueError(f"no NHS number starts with {body}")
    return f"{body[:3]} {body[3:6]} {body[6:]}{check}"


MADE: dict[str, Callable[[str], str]] = {
    "cf": _codice_fiscale,
    "vat": _luhn,
    "card": lambda b: _fours(_luhn(b)),
    "iban": _iban,
    "iban-grouped": lambda b: _fours(_iban(b)),
    "nif": lambda b: b + "TRWAGMYFPDXBNJZSQVHLCKE"[int(b) % 23],
    "pesel": _pesel,
    "hetu": lambda b: f"{b[:6]}-{b[6:]}{'0123456789ABCDEFHJKLMNPRSTUVWXY'[int(b) % 31]}",
    "nhs": _nhs,
}
_MADE = re.compile(r"@([a-z-]+):(\w+)@")
_MARK = re.compile(r"\[\[(\w+)\|(.+?)\]\]|\{\{(.+?)\}\}")


def parse(raw: str) -> list[Text]:
    """The texts of a file.

    Returns:
        The texts, with where their values are.

    Raises:
        ValueError: A mark that is not closed.
    """
    out = []
    raw = _MADE.sub(lambda m: MADE[m[1]](m[2]), raw)
    for block in re.split(r"^## ", raw, flags=re.M)[1:]:
        group, _, texts = block.partition("\n")
        for marked in re.split(r"\n%%\n", texts.strip("\n")):
            one = Text(group.strip(), "")
            at = 0
            for m in _MARK.finditer(marked):
                one.text += marked[at : m.start()]
                value = m[2] or m[3]
                start = len(one.text)
                (one.gold if m[1] else one.neutral).append((start, start + len(value), m[1] or ""))
                one.text += value
                at = m.end()
            one.text += marked[at:]
            if re.search(r"\[\[\w+\||\{\{", one.text):
                raise ValueError(f"a mark is not closed: {one.text[:80]}")
            out.append(one)
    return out


def load(name: str) -> list[Text]:
    """A set of texts.

    Returns:
        The texts.
    """
    return parse((FOLDER / f"{name}.txt").read_text(encoding="utf-8"))


def score(texts: Sequence[Text], found: Sequence[Sequence[Mark]]) -> Score:
    """Compare what was found with what is there.

    A value counts as found only when every letter and digit of it is hidden, whatever its type.

    Returns:
        The score.
    """
    out = Score()
    for t, spans in zip(texts, found, strict=True):
        hidden = {i for a, b, _ in spans for i in range(a, b)}
        for a, b, kind in t.gold:
            need = [i for i in range(a, b) if t.text[i].isalnum()]
            got = sum(i in hidden for i in need)
            out.total[kind] += 1
            if got == len(need):
                out.found[kind] += 1
            else:
                out.partly += got > 0
                out.missed.append((t.group, t.text[a:b], kind))
        known = {i for a, b, _ in [*t.gold, *t.neutral] for i in range(a, b)}
        out.false += [
            (t.group, t.text[a:b], kind) for a, b, kind in spans if known.isdisjoint(range(a, b))
        ]
    return out


async def read(texts: Sequence[Text], level: str, detector: Any = None) -> tuple[Any, list[float]]:
    """What a level hides in each text, read on its own as a new conversation.

    Args:
        texts: The texts.
        level: ``basic``, ``light`` or ``strong``.
        detector: The local model (``strong``).

    Returns:
        The spans of each text, and the milliseconds each took.

    Raises:
        RuntimeError: The local model did not read a text.
    """
    from evokai.guard import pii
    from evokai.guard.extras import Extras, default_types, free_text

    types = frozenset(pii.PII_TYPES)
    found, ms = [], []
    for t in texts:
        t0 = time.perf_counter()
        if level == "basic":
            spans = pii.split(t.text, types, (), frozenset())[0]
        else:
            extras = Extras(level=level, types=default_types(level), builtin=types)
            extras.note(t.text)
            if level == "strong" and (parts := free_text(t.text)):
                reading = await detector.read([p.text for p in parts])
                if reading.error:
                    raise RuntimeError(f"the local model did not read a text: {reading.error}")
                for part, hits in zip(parts, reading.found, strict=True):
                    extras.model_found(t.text, part, hits)
            spans = extras.spans(t.text, lambda x: pii.split(x, types, (), frozenset()))
        ms.append((time.perf_counter() - t0) * 1000)
        found.append([(s.start, s.end, s.type) for s in spans])
    return found, ms


async def measure(sets: Sequence[str], levels: Sequence[str], model: str | None) -> Any:
    """Run the levels on the sets.

    Returns:
        The score by set and level.
    """
    detector = None
    if "strong" in levels:
        from evokai.guard.detector import PiiDetector

        detector = PiiDetector(model, threads=4, timeout=60)
        await detector.warm_up()
    try:
        out: dict[str, dict[str, Score]] = {}
        for name in sets:
            texts = load(name)
            for level in levels:
                found, ms = await read(texts, level, detector)
                result = score(texts, found)
                result.ms = ms
                out.setdefault(name, {})[level] = result
        return out
    finally:
        if detector is not None:
            detector.close()


def main() -> int:
    """The command line.

    Returns:
        The exit code.
    """
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--model", help="the local model's folder: adds the strong level")
    p.add_argument("--set", action="append", choices=SETS, help="only this set (repeatable)")
    p.add_argument("--details", action="store_true", help="list what was missed and false alarms")
    p.add_argument("--json", action="store_true", help="the results as JSON")
    a = p.parse_args()
    levels = LEVELS if a.model else LEVELS[:2]
    results = asyncio.run(measure(a.set or SETS, levels, a.model))
    if a.json:
        json.dump(
            {
                name: {
                    level: {
                        "values": s.total.total(),
                        "found": s.found.total(),
                        "partly": s.partly,
                        "falseAlarms": len(s.false),
                        "texts": len(s.ms),
                        "medianMs": round(statistics.median(s.ms), 1),
                        "byType": {k: [s.found[k], n] for k, n in sorted(s.total.items())},
                        "missed": s.missed,
                        "false": s.false,
                    }
                    for level, s in by_level.items()
                }
                for name, by_level in results.items()
            },
            sys.stdout,
            ensure_ascii=False,
            indent=2,
        )
        print()
        return 0
    print(
        f"{'set':12}{'texts':>6}  {'level':8}{'found':>12}{'':6}{'in part':>8}{'false alarms':>14}"
    )
    for name, by_level in results.items():
        for level, s in by_level.items():
            n, of = s.found.total(), s.total.total()
            print(
                f"{name:12}{len(s.ms):6}  {level:8}{f'{n} of {of}':>12}{100 * n / of:5.0f}%"
                f"{s.partly:8}{len(s.false):14}"
            )
            if a.details:
                for group, value, kind in s.missed:
                    print(f"    missed  {group:10}{kind:12}{value!r}")
                for group, value, kind in s.false:
                    print(f"    false   {group:10}{kind:12}{value!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
