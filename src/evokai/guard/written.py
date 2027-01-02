r"""A text as it reads, with every position kept.

A value may be written escaped: ``\nOlivia`` in a JSON string is a line end and a name, not the
word ``nOlivia``; ``Nicol\u00f2``, ``Nicol&ograve;`` and ``Nicol%C3%B2`` are one name. Identifiers,
secrets and what the levels of ``pii.model`` add are looked for in the text as it reads
(:class:`View`) and hidden in the text as it is written: a view knows where each of its characters
comes from, and an escape is hidden whole or not at all, so what is left stays valid.
"""

from __future__ import annotations

import html
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

DEPTH = 6
"""How many times a text is decoded: JSON in a string of JSON in a string."""


@dataclass(frozen=True)
class Span:
    """A value found in a text."""

    start: int
    end: int
    type: str
    value: str


class View:
    """A text, or a part of another view's text, or another view's text decoded once."""

    __slots__ = (
        "_at",
        "_at_end",
        "_from",
        "_from_end",
        "_quotes",
        "offset",
        "parent",
        "text",
        "written",
    )

    def __init__(self, text: str, parent: View | None = None, offset: int = 0) -> None:
        """Hold a text.

        Args:
            text: The text.
            parent: The view it was taken from (None: the text as it is written).
            offset: Where it starts there.
        """
        self.text = text
        self.parent = parent
        self.offset = offset
        self.written: View = self
        """Where a value is read from to be put back later: the view itself, or for entities and
        percent encoding the text that holds them (a value in an address of a page goes back as
        it was there)."""
        self._at: list[int] = []  # each decoded unit here, and in the parent
        self._at_end: list[int] = []
        self._from: list[int] = []
        self._from_end: list[int] = []
        self._quotes: list[list[int]] | None = None

    def part(self, start: int, end: int) -> View:
        """A part of the text.

        Returns:
            Its view.
        """
        return View(self.text[start:end], self, start)

    def decoded(self, unit: re.Pattern[str], read: Callable[[str], str]) -> View:
        """The text with every unit read as what it stands for.

        Returns:
            The view (this one when nothing changes).
        """
        out: list[str] = []
        view = View("", self)
        at = size = 0
        for m in unit.finditer(self.text):
            raw = m.group(0)
            if (char := read(raw)) == raw:
                continue
            out += [self.text[at : m.start()], char]
            size += m.start() - at
            view._at.append(size)
            size += len(char)
            view._at_end.append(size)
            view._from.append(m.start())
            view._from_end.append(m.end())
            at = m.end()
        if not out:
            return self
        out.append(self.text[at:])
        view.text = "".join(out)
        return view

    def _up(self, start: int, end: int) -> tuple[int, int]:
        """A stretch of this view in its parent, an escape taken whole.

        Returns:
            (start, end).
        """
        if self._at:
            k = bisect_right(self._at, start) - 1
            if k >= 0:
                inside = start < self._at_end[k]
                start = self._from[k] if inside else self._from_end[k] + start - self._at_end[k]
            last = end - 1
            k = bisect_right(self._at, last) - 1
            if k >= 0:
                inside = last < self._at_end[k]
                end = self._from_end[k] + (0 if inside else end - self._at_end[k])
        return start + self.offset, end + self.offset

    def origin(self, start: int, end: int) -> tuple[int, int]:
        """Where a stretch of this view is in the text as it is written.

        Returns:
            (start, end).
        """
        view: View | None = self
        while view is not None:
            start, end = view._up(start, end)
            view = view.parent
        return start, end

    def here(self, at: int) -> int:
        """Where a position of the text as it is written is in this view.

        Returns:
            The position (the start of an escape it falls in).
        """
        if self.parent is not None:
            at = self.parent.here(at)
        at -= self.offset
        k = bisect_right(self._from, at) - 1
        if k < 0:
            return at
        return self._at[k] if at < self._from_end[k] else self._at_end[k] + at - self._from_end[k]

    def span(self, start: int, end: int, kind: str) -> Span:
        """What was found in this view, as a span of the text as it is written.

        Returns:
            The span; its value is as it reads, or as it is written in a web address or a page.
        """
        a, b = start, end
        view: View = self
        while view is not self.written and view.parent is not None:
            a, b = view._up(a, b)
            view = view.parent
        value = view.text[a:b]
        return Span(*self.origin(start, end), kind, value)

    def clip(self, deeper: Sequence[View], start: int, end: int) -> tuple[int, int]:
        r"""A stretch of this view without the halves of the escapes the ``deeper`` ones read in it.

        An escape is one inside a string: ``CORP\\nina@…`` in a JSON string that holds no other
        JSON is a backslash and a name, and nothing is taken from it.

        Returns:
            The stretch: ``nolivia@…`` after a backslash starts at its ``o``.
        """
        a, b = here = self.origin(start, end) if deeper else (0, 0)
        for inner in deeper:
            if (above := inner.parent) is None or not inner._from:
                continue
            for at in (a, b):
                x = above.here(at)
                k = bisect_right(inner._from, x) - 1
                if k < 0 or not inner._from[k] < x < inner._from_end[k]:
                    continue
                whole = above.origin(inner._from[k], inner._from_end[k])
                if not above._in_string(whole[0]):
                    continue
                a, b = (whole[1], b) if at == a else (a, whole[0])
        return (start, end) if (a, b) == here else (self.here(a), self.here(b))

    def _in_string(self, at: int) -> bool:
        r"""Whether a place of the text as it is written is inside a string of this view.

        A quote of JSON in a string of JSON is written ``\"``, one deeper ``\\\"``: the quotes
        before the place say how deep it is.

        Returns:
            True when the last quotes before it open a string of this view or of a deeper one.
        """
        level = 0
        view: View = self
        while view.parent is not None:
            level += bool(view._from)
            view = view.parent
        if view._quotes is None:
            view._quotes = _quotes(view.text)
        last = [q[n - 1] if (n := bisect_right(q, at)) else -1 for q in view._quotes[: level + 1]]
        return len(last) > level and last[level] >= 0 and last[level] == max(last)


_QUOTE = {'"': re.compile(r'(?<!\\)(\\*+)"'), "'": re.compile(r"(?<!\\)(\\*+)'")}
_FIRST_QUOTE = re.compile(r"\"|(?<!\w)'")


def _quotes(text: str) -> list[list[int]]:
    """Where the quotes of a text are, by how many times each is escaped.

    Returns:
        A list for the quotes written as they are, one for those escaped once...
    """
    out: list[list[int]] = [[] for _ in range(DEPTH + 1)]
    if first := _FIRST_QUOTE.search(text):
        for m in _QUOTE[first[0]].finditer(text):
            n, level = len(m[1]), 0
            while n % 2 and level < DEPTH:
                n, level = n // 2, level + 1
            out[level].append(m.end() - 1)
    return out


_ESCAPE = re.compile(
    r"\\(?:u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2}|u[0-9a-fA-F]{4}"
    r"|x[0-9a-fA-F]{2}|[\"'\\/bfnrt])"
)
_SHORT = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def _unescape(unit: str) -> str:
    kind = unit[1]
    if kind == "x":
        return chr(int(unit[2:], 16))
    if kind != "u":
        return _SHORT.get(kind, kind)
    code = int(unit[2:6], 16)
    if len(unit) == 12:
        return chr(0x10000 + ((code - 0xD800) << 10) + int(unit[8:], 16) - 0xDC00)
    return "\ufffd" if 0xD800 <= code < 0xE000 else chr(code)


_ENCODED = re.compile(
    r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31})(?:;|\Z)|(?:%[0-9a-fA-F]{2})+"
    r"|[\u00ad\u200b-\u200d\u2060\ufeff]"
)
_MARKED = re.compile(r"[^\W\d_][\u0300-\u036f]{1,30}")


def _decode(unit: str) -> str:
    if unit[0] == "&":
        return html.unescape(unit)
    if unit[0] == "%":
        return bytes.fromhex(unit.replace("%", "")).decode("utf-8", "replace")
    return ""  # a character nobody sees: it cannot part a name


def _compose(unit: str) -> str:
    return unicodedata.normalize("NFC", unit)


def unescaped(view: View) -> View:
    r"""A view with its backslash escapes read once (JSON's, and ``\'`` and ``\xf2``).

    Returns:
        The view, or the same one when it has none.
    """
    return view.decoded(_ESCAPE, _unescape) if "\\" in view.text else view


def plain(view: View) -> View:
    """A view with entities, percent encoding, accents written apart and invisible characters read.

    Returns:
        The view, or the same one when it has none.
    """
    out = view.decoded(_ENCODED, _decode)
    if not out.text.isascii():
        out = out.decoded(_MARKED, _compose)
    if out is not view:
        out.written = view.written
    return out


_JSON_OPENS = {
    "{": ('"', "'", "}"),
    "[": ('"', "'", "{", "[", "]", "-", "true", "false", "null", "None"),
}


def is_json(text: str) -> bool:
    """Whether a text is JSON (or a Python literal), whole or cut at its end.

    Returns:
        True when it starts like one.
    """
    text = text.lstrip()
    if text[:1] not in ("{", "["):
        return False
    inside = text[1:].lstrip()
    if not inside or inside.startswith(_JSON_OPENS[text[0]]):
        return True
    return text[0] == "[" and inside[0].isdecimal()


def readings(text: str) -> list[View]:
    """The ways a text can be read: as it is, and with its escapes decoded, once or more.

    In JSON a backslash is always an escape, so the text as it is written is not one of them. In
    any other text it may be a path or JSON in a sentence: both readings count.

    Returns:
        The views, the least decoded first.
    """
    view = View(text)
    chain = [view]
    for _ in range(DEPTH):
        inner = unescaped(chain[-1])
        if inner is chain[-1]:
            break
        chain.append(inner)
    if len(chain) > 1 and is_json(text):
        chain = chain[1:]
    return chain


Split = Callable[[str], tuple[list[Span], list[Span]]]
"""What finds values in a text whose escapes are read: (spans to hide, spans left as written)."""


Reading = tuple[View, Sequence[View]]
"""A way to read a text, and the ones that decode it further."""


def escaped(text: str, *, as_is: bool = False) -> list[Reading]:
    """The ways to read a text that holds escapes.

    Args:
        text: The text.
        as_is: The text as it is written is one of them in JSON too.

    Returns:
        The readings, the least decoded first; none for a text without escapes, which reads as it
        is written.
    """
    if "\\" not in text:
        return []
    views = readings(text)
    if as_is and views[0].parent is not None:
        views.insert(0, views[0].parent)
    if len(views) == 1 and views[0].parent is None:
        return []
    return [(view, views[n + 1 :]) for n, view in enumerate(views)]


def gather(text: str, found: Sequence[Reading], split: Split) -> tuple[list[Span], list[Span]]:
    """What is found in any reading of a text.

    A value one reading sees whole and another in part (``+39 338 ...`` and ``338 ...``) is the
    whole one.

    Args:
        text: The text.
        found: Its readings (:func:`escaped`).
        split: What finds the values in one reading.

    Returns:
        (spans to hide, without overlaps; spans left as written), in text order.
    """
    hide: list[Span] = []
    kept: list[Span] = []
    for view, deeper in found:
        here, allowed = split(view.text)
        hide += clipped(view, deeper, here)
        kept += clipped(view, deeper, allowed)
    if len(found) < 2:
        return hide, kept
    hide.sort(key=lambda s: s.start - s.end)
    if kept:
        kept = _outside(sorted(dict.fromkeys(kept), key=lambda s: s.start), hide)
    return merge(text, [], kept, hide, found[-1][0]), kept


def _outside(kept: list[Span], hide: list[Span]) -> list[Span]:
    """The values left as written, less those that are a part of a value to hide.

    Returns:
        The spans.
    """
    out = []
    by_start = sorted(hide, key=lambda s: s.start)
    n = reach = 0
    at = -1
    for k in kept:
        while n < len(by_start) and by_start[n].start <= k.start:
            if by_start[n].end > reach:
                at, reach = by_start[n].start, by_start[n].end
            n += 1
        if reach < k.end or (at, reach) == (k.start, k.end):
            out.append(k)
    return out


def merge(
    text: str, base: list[Span], kept: list[Span], extra: Iterable[Span], view: View | None = None
) -> list[Span]:
    """The built-in spans, then what the extra ones add where nothing is covered yet.

    An allowed value (``kept``) stays as written and a built-in identifier keeps its type; an
    extra span that runs over one of them gives its remaining pieces, so that nothing found is
    left half visible. Earlier extras win over later ones.

    Args:
        text: The text.
        base: The built-in spans.
        kept: The allowed ones.
        extra: The others.
        view: The text with its escapes decoded: a piece never starts in the middle of one.

    Returns:
        Spans in text order, without overlaps.
    """
    view = view or View(text)
    covered = bytearray(len(text))
    for s in [*base, *kept]:
        covered[s.start : s.end] = b"\x01" * (s.end - s.start)
    out = list(base)
    for s in extra:
        at = s.start
        while (a := covered.find(0, at, s.end)) >= 0:
            b = covered.find(1, a, s.end)
            b = at = s.end if b < 0 else b
            if (a, b) == (s.start, s.end):
                out.append(s)
                break
            x, y = view.here(a), view.here(b)
            while x < y and not view.text[x].isalnum():
                x += 1
            while y > x and not view.text[y - 1].isalnum():
                y -= 1
            if x < y:
                out.append(view.span(x, y, s.type))
        covered[s.start : s.end] = b"\x01" * (s.end - s.start)
    return sorted(out, key=lambda s: s.start)


def clipped(view: View, deeper: Sequence[View], spans: list[Span]) -> list[Span]:
    """Spans of a view as spans of the text as it is written.

    Returns:
        The spans, without the half of an escape they may start or end with.
    """
    out = []
    for s in spans:
        a, b = view.clip(deeper, s.start, s.end)
        if a < b:
            out.append(view.span(a, b, s.type))
    return out
