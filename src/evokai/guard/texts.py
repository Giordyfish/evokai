"""What every kind of document shares: its result, and a new text given to the old pieces."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from difflib import SequenceMatcher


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
    """What it holds that was not read, by kind: ``image``, ``media``, ``file``, and
    ``page`` for a page that is a picture (a scan)."""


def spread(old: list[str], new: str) -> list[str]:
    """Give each piece of a text its part of the new one, so that its look stays.

    A value in bold in the middle of a line is one piece, or several. What replaces it goes where
    it began, and every word that did not change stays in its own piece.

    Args:
        old: The pieces, in order.
        new: The whole new text.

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
        return next((i for i, e in enumerate(ends) if at < e), len(old) - 1)

    for kind, a, b, c, d in operations(whole, new):
        if kind == "equal":
            while a < b:
                i = owner(a)
                stop = min(b, ends[i]) if ends[i] > a else b
                out[i] += new[c : c + stop - a]
                a, c = stop, c + stop - a
        elif c < d:
            out[owner(a)] += new[c:d]
    return out


def operations(old: str, new: str) -> Iterator[tuple[str, int, int, int, int]]:
    """What changes from a text to another, word by word: a value is never cut in letters.

    Lines and cells are compared one with the other, when they are as many: what was in a cell
    stays in it.

    Args:
        old: The text before.
        new: The text after.

    Yields:
        As ``SequenceMatcher.get_opcodes``, with places counted in letters.
    """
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


def _words(old: str, new: str) -> Iterator[tuple[str, int, int, int, int]]:
    a, b = (re.findall(r"\[[A-Z][A-Z0-9_]*\]|\w+|\s+|[^\w\s]", t) for t in (old, new))
    at_a, at_b = [0], [0]
    for words, at in ((a, at_a), (b, at_b)):
        for w in words:
            at.append(at[-1] + len(w))
    for kind, i, j, k, m in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        yield kind, at_a[i], at_a[j], at_b[k], at_b[m]


def removed(old: str, new: str) -> list[str]:
    """What a text had and the new one has not.

    Args:
        old: The text before.
        new: The text after.

    Returns:
        The words, each run of them as one.
    """
    return [old[a:b] for kind, a, b, _, _ in operations(old, new) if kind != "equal" and a < b]
