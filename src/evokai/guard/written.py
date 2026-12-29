r"""A text as it reads, with every position kept.

A value may be written escaped: ``\nOlivia`` in a JSON string is a line end and a name, not the
word ``nOlivia``; ``Nicol\u00f2``, ``Nicol&ograve;`` and ``Nicol%C3%B2`` are one name. The levels
of ``pii.model`` look for values in the text as it reads (:class:`View`) and hide them in the text
as it is written: a view knows where each of its characters comes from, and an escape is hidden
whole or not at all, so what is left stays valid.
"""

from __future__ import annotations

import html
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Callable

from evokai.guard.pii import Span

DEPTH = 4
"""How many times a text is decoded: JSON in a string of JSON in a string."""


class View:
    """A text, or a part of another view's text, or another view's text decoded once."""

    __slots__ = ("_at", "_at_end", "_from", "_from_end", "offset", "parent", "text", "written")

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

    def clip(self, inner: View, start: int, end: int) -> tuple[int, int]:
        """A stretch of this view without the halves of the escapes ``inner`` read in it.

        Returns:
            The stretch: ``nolivia@…`` after a backslash starts at its ``o``.
        """
        if inner is self or inner.parent is not self:
            return start, end
        k = bisect_right(inner._from, start) - 1
        if k >= 0 and inner._from[k] < start < inner._from_end[k]:
            start = inner._from_end[k]
        k = bisect_right(inner._from, end) - 1
        if k >= 0 and inner._from[k] < end < inner._from_end[k]:
            end = inner._from[k]
        return start, end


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
_MARKED = re.compile(r"[^\W\d_][\u0300-\u036f]+")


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


_JSON_TEXT = re.compile(r"\s*(?:\{\s*(?:[\"'}]|\Z)|\[\s*(?:[\"'{\[\]\d-]|\Z|true|false|null|None))")


def is_json(text: str) -> bool:
    """Whether a text is JSON (or a Python literal), whole or cut at its end.

    Returns:
        True when it starts like one.
    """
    return _JSON_TEXT.match(text) is not None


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
