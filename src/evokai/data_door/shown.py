"""What a call would send, written so that a person sees all of it before they say yes.

The text comes from an app that may want the person to miss something. So nothing is cut and nothing
is drawn as it is when it can hide or move other text: what has no shape of its own (control,
formatting and ignorable characters, blanks that are not a space) is written as a code. Strings are
written as JSON, so the text ``"7"`` and the number ``7`` differ, and so do a real character and
somebody writing its code. A long run of empty lines or of spaces, which would push the rest out of
sight, becomes a mark that says how many there were.
"""

from __future__ import annotations

import json
import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass
from typing import Any

_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp", "Zs"})
_HIDDEN = (
    # Default_Ignorable_Code_Point (Unicode), less what the categories above cover already.
    (0x034F, 0x034F),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFFA0, 0xFFA0),
    (0xE0100, 0xE01EF),
    # Drawn as nothing though they are letters or symbols.
    (0x2800, 0x2800),
    (0x13441, 0x13442),
    (0x16FE4, 0x16FE4),
    (0x1D159, 0x1D159),
)
_HIDDEN_BY_START = sorted(_HIDDEN)
_STARTS = [first for first, _ in _HIDDEN_BY_START]
MARKS = 2
"""Accents in a row on one letter: more of them can cover the lines around."""
LONG_CHARS, LONG_LINES = 200, 5
"""From here on a value says how long it is."""
_EMPTY_LINES = re.compile(r"(?:^ *\\n\n){3,}", re.M)
_SPACES = re.compile(r" {25,}")


def _hidden(c: str) -> bool:
    if c == " ":
        return False
    if unicodedata.category(c) in _HIDDEN_CATEGORIES:
        return True
    at = bisect_right(_STARTS, ord(c)) - 1
    return at >= 0 and ord(c) <= _HIDDEN_BY_START[at][1]


def _code(c: str) -> str:
    n = ord(c)
    return f"\\u{n:04x}" if n <= 0xFFFF else f"\\u{{{n:x}}}"


def _plain(text: str) -> str:
    """A text with a code in place of every character that does not show.

    Returns:
        The text.
    """
    if text.isascii() and text.isprintable():
        return text
    out = []
    marks = 0
    for i, c in enumerate(text):
        marks = marks + 1 if unicodedata.category(c) in ("Mn", "Me") else 0
        alone = marks and (i == 0 or text[i - 1].isspace())
        out.append(_code(c) if marks > MARKS or alone or _hidden(c) else c)
    return "".join(out)


def label(text: str) -> str:
    """A name or a short text on one line, with codes for what would not show.

    Returns:
        The text.
    """
    return _plain(text.replace("\\", "\\\\"))


@dataclass(frozen=True)
class Shown:
    """A value as it is drawn."""

    parts: list[str | tuple[int, str]]
    """Texts, and between them how many ``lines`` or ``spaces`` are not drawn."""
    size: tuple[int, int] | None = None
    """Characters and lines, when the value is long."""

    def stored(self) -> dict[str, Any]:
        """The value for the console.

        Returns:
            value (each part a ``text``, or ``empty`` with ``of``), size (``chars``, ``lines``).
        """
        return {
            "value": [
                {"text": p} if isinstance(p, str) else {"empty": p[0], "of": p[1]}
                for p in self.parts
            ],
            "size": {"chars": self.size[0], "lines": self.size[1]} if self.size else None,
        }


def value(given: Any) -> Shown:
    """A value of a call, all of it.

    Returns:
        How to draw it.
    """
    if isinstance(given, str):
        # A line ends where it ended, after its code: a written backslash is doubled by JSON.
        text = re.sub(r"(?<!\\)((?:\\\\)*)\\n", "\\1\\\\n\n", json.dumps(given, ensure_ascii=False))
        chars, lines = len(given), given.count("\n") + 1
    else:
        text = json.dumps(given, ensure_ascii=False, indent=2)
        chars, lines = len(text), text.count("\n") + 1
    text = "\n".join(_plain(line) for line in text.split("\n"))
    parts: list[str | tuple[int, str]] = []
    for part, lines_left_out in _split(text, _EMPTY_LINES):
        if lines_left_out:
            parts.append((part.count("\n"), "lines"))
            continue
        for piece, spaces in _split(part, _SPACES):
            parts.append((len(piece), "spaces") if spaces else piece)
    long = chars > LONG_CHARS or lines > LONG_LINES
    return Shown(parts, (chars, lines) if long else None)


def _split(text: str, runs: re.Pattern[str]) -> list[tuple[str, bool]]:
    """A text cut around every run.

    Returns:
        Its pieces in order, and whether each is a run.
    """
    out = []
    at = 0
    for found in runs.finditer(text):
        out += [(text[at : found.start()], False), (found.group(0), True)]
        at = found.end()
    out.append((text[at:], False))
    return [(piece, run) for piece, run in out if piece]
