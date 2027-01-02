"""What every kind of document shares: its result, and a new text given to the old pieces."""

from __future__ import annotations

import bisect
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from difflib import SequenceMatcher

TOKEN = re.compile(r"\[[A-Z][A-Z0-9_]*_[0-9a-f]{4,}\]")
"""A placeholder."""
MAX_WORDS = 1_000_000
"""Words of a text by words of the new one, past which they are not compared."""
Values = Mapping[str, str]
"""Placeholder to value: what the change of a text put, or took."""


class Unreadable(ValueError):
    """A file that cannot be opened. The message says why, for a log: it holds nothing of it."""


@dataclass
class Document:
    """A document, with its texts changed."""

    data: bytes
    """The file: the very same bytes when nothing changed."""
    texts: list[str] = field(default_factory=list)
    """Its texts, as they were."""
    unread: Counter[str] = field(default_factory=Counter)
    """What it holds that was not read, by kind: ``image``, ``media``, ``file``, ``page`` for a page
    that is a picture (a scan), and ``version`` for what it keeps of itself before a change."""


def spread(old: list[str], new: str, values: Values | None = None) -> list[str]:
    """Give each piece of a text its part of the new one, so that its look stays.

    A value in bold in the middle of a line is one piece, or several. What replaces it goes where
    it began, and every word that did not change stays in its own piece.

    Args:
        old: The pieces, in order.
        new: The whole new text.
        values: What changed, when it is known.

    Returns:
        As many pieces: together they are the new text.
    """
    whole = "".join(old)
    out = [""] * len(old)
    ends, end = [], 0
    for piece in old:
        end += len(piece)
        ends.append(end)

    def owner(at: int) -> int:
        return min(bisect.bisect_right(ends, at), len(old) - 1)

    for kind, a, b, c, d in operations(whole, new, values):
        if kind == "equal":
            while a < b:
                i = owner(a)
                stop = min(b, ends[i]) if ends[i] > a else b
                out[i] += new[c : c + stop - a]
                a, c = stop, c + stop - a
        elif c < d:
            out[owner(a)] += new[c:d]
    return out


def operations(
    old: str, new: str, values: Values | None = None
) -> Iterator[tuple[str, int, int, int, int]]:
    """What changes from a text to another, word by word: a value is never cut in letters.

    Lines and cells are compared one with the other, when they are as many: what was in a cell
    stays in it.

    Args:
        old: The text before.
        new: The text after.
        values: What changed, when it is known: then nothing has to be guessed.

    Yields:
        As ``SequenceMatcher.get_opcodes``, with places counted in letters.
    """
    if values and (known := _known(old, new, values)) is not None:
        yield from known
        return
    parts = [re.split(r"([\n\t])", t) for t in (old, new)]
    if parts[0][1::2] != parts[1][1::2]:
        parts = [[old], [new]]
    at_a = at_b = 0
    for a, b in zip(*parts, strict=True):
        if a == b:
            if a:
                yield "equal", at_a, at_a + len(a), at_b, at_b + len(b)
        else:
            for kind, i, j, k, m in _words(a, b):
                yield kind, at_a + i, at_a + j, at_b + k, at_b + m
        at_a += len(a)
        at_b += len(b)


def _known(old: str, new: str, values: Values) -> list[tuple[str, int, int, int, int]] | None:
    """The changes from a text to another that differ only by placeholders.

    Returns:
        Them, or None when something else changed too.
    """
    found = _walk(old, new, values)
    if found is not None:
        return found
    back = _walk(new, old, values)
    return back and [(kind, c, d, a, b) for kind, a, b, c, d in back]


def _walk(plain: str, marked: str, values: Values) -> list[tuple[str, int, int, int, int]] | None:
    out: list[tuple[str, int, int, int, int]] = []
    at = said = 0
    for m in TOKEN.finditer(marked):
        value = values.get(m[0])
        if value is None:
            continue
        i = at + m.start() - said
        if plain.startswith(m[0], i) or not plain.startswith(value, i):
            continue  # it was there already; anything else is seen below
        if plain[at:i] != marked[said : m.start()]:
            return None
        if at < i:
            out.append(("equal", at, i, said, m.start()))
        out.append(("replace", i, i + len(value), m.start(), m.end()))
        at, said = i + len(value), m.end()
    if plain[at:] != marked[said:]:
        return None
    if at < len(plain):
        out.append(("equal", at, len(plain), said, len(marked)))
    return out


def _words(old: str, new: str) -> Iterator[tuple[str, int, int, int, int]]:
    a, b = (re.findall(r"\[[A-Z][A-Z0-9_]*_[0-9a-f]{4,}\]|\w+|\s+|[^\w\s]", t) for t in (old, new))
    if len(a) * len(b) > MAX_WORDS:
        raise Unreadable("size")
    at_a, at_b = [0], [0]
    for words, at in ((a, at_a), (b, at_b)):
        for w in words:
            at.append(at[-1] + len(w))
    for kind, i, j, k, m in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        yield kind, at_a[i], at_a[j], at_b[k], at_b[m]


def removed(old: str, new: str, values: Values | None = None) -> list[str]:
    """What a text had and the new one has not.

    Args:
        old: The text before.
        new: The text after.
        values: What changed, when it is known.

    Returns:
        The words, each run of them as one.
    """
    return [
        old[a:b] for kind, a, b, _, _ in operations(old, new, values) if kind != "equal" and a < b
    ]


_HEAD = 4
_FEW = 50


def counts(text: str, words: Iterable[str]) -> Counter[str]:
    """How many times each of many words is in a text, reading it once.

    Args:
        text: The text.
        words: The words.

    Returns:
        Word to count, without those that are not there.
    """
    known = {w for w in words if w}
    if len(known) < _FEW:
        return Counter({w: n for w in known if (n := text.count(w))})
    found = Counter({w: n for w in known if len(w) < _HEAD and (n := text.count(w))})
    by: dict[str, list[str]] = {}
    for w in known:
        if len(w) >= _HEAD:
            by.setdefault(w[:_HEAD], []).append(w)
    for i in range(len(text) - _HEAD + 1):
        for w in by.get(text[i : i + _HEAD], ()):
            if text.startswith(w, i):
                found[w] += 1
    return found


_PART = re.compile(r"\w+|[^\w\s]")


def whole_in(text: str, words: Iterable[str]) -> bool:
    """Whether any of many words is in a text, and not as a piece of a longer one.

    Args:
        text: The text.
        words: The words.

    Returns:
        True when one is.
    """
    by: dict[str, list[str]] = {}
    for w in words:
        if (m := _PART.search(w)) is not None:
            by.setdefault(m[0], []).append(w[m.start() :])
    for m in _PART.finditer(text):
        for w in by.get(m[0], ()):
            at, end = m.start(), m.start() + len(w)
            if (
                text.startswith(w, at)
                and not (end < len(text) and _joined(text[end]))
                and not (at and _joined(text[at - 1]))
            ):
                return True
    return False


def _joined(letter: str) -> bool:
    return letter.isalnum() or letter == "_"
