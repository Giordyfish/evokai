"""The words a person chose for themselves: hidden wherever they are written, or never hidden.

A detector finds what looks like personal data. The name of a project, a customer, a pet looks like
nothing: only the person knows that it must not leave. Evokai Desktop keeps their words
(:mod:`evokai.desktop.words`) and the gateway's policy carries them (``Effective.words``), so every
way out of the computer follows them, whatever the level, and with every other control off.

- **Whole words**, capitals or not: ``Aurora`` is found in ``AURORA``, ``aurora_config`` and
  ``Progetto Aurora``, not in ``auroral``. Spaces and line ends between the words of one are alike.
- **As it reads**: a word written with escapes (JSON, a web address) is found too, and hidden as it
  is written.
- **They only add.** What the other controls find is theirs: a word that is a part of it changes
  nothing, and what is left of a word beside it is hidden too.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import cached_property

import re2

from evokai.guard.written import Span, View, clipped, plain, readings

KIND = "own_word"
"""What a hidden word is, in the record and in its placeholder (``[OWN_WORD_3f9a1c07]``)."""
SHORTEST = 3
LONGEST = 120
MOST = 200

_OPTIONS = re2.Options()
_OPTIONS.log_errors = False
_SPACE = r"[\s\pZ]+"
_CODED = re.compile(r"[\\&%\u0300-\u036f\u00ad\u200b-\u200d\u2060\ufeff]")
"""What a text has when it does not read as it is written."""


def clean(word: str) -> str:
    """A word as it is kept: composed accents, one space between its parts.

    Returns:
        The word.
    """
    return " ".join(unicodedata.normalize("NFC", word).split())


def same(word: str) -> str:
    """What two ways to write one word have in common.

    Returns:
        The word to compare.
    """
    return clean(word).casefold()


def _joined(a: str, b: str) -> bool:
    """Whether two characters beside each other are of one word.

    Scripts without capitals may write words with no space between them: there, never.

    Returns:
        True for two letters or digits.
    """
    return (
        a.isalnum()
        and b.isalnum()
        and "Lo"
        not in (
            unicodedata.category(a),
            unicodedata.category(b),
        )
    )


@dataclass(frozen=True)
class Finder:
    """Some words, looked for in texts."""

    words: tuple[str, ...]

    @cached_property
    def _each(self) -> list[re2._Regexp]:
        longest = sorted(self.words, key=len, reverse=True)
        return [
            re2.compile(("(?i)" + _SPACE.join(re2.escape(x) for x in w.split())).encode(), _OPTIONS)
            for w in longest
        ]

    @cached_property
    def _any(self) -> re2._Regexp:
        return re2.compile(b"(?i)" + b"|".join(p.pattern[4:] for p in self._each), _OPTIONS)

    def _in(self, text: str) -> list[tuple[int, int]]:
        """Where the words are in a text that reads as it is written.

        Returns:
            (start, end) of each, the longest at each place, without overlaps.
        """
        data = text.encode("utf-8", "surrogatepass")
        out: list[tuple[int, int]] = []
        at = 0
        while (m := self._any.search(data, at)) is not None:
            start = m.start()
            at = start + 1
            for pattern in self._each:
                if (whole := pattern.match(data, start)) is None:
                    continue
                end = whole.end()
                said = whole.group().decode("utf-8", "replace")
                before = data[max(0, start - 4) : start].decode("utf-8", "replace")
                after = data[end : end + 4].decode("utf-8", "replace")
                if (before and _joined(before[-1], said[0])) or (
                    after and _joined(said[-1], after[0])
                ):
                    continue
                out.append((start, end))
                at = end
                break
        if len(data) == len(text):
            return out
        found, chars, last = [], 0, 0
        for start, end in out:
            a = chars + len(data[last:start].decode("utf-8", "surrogatepass"))
            chars, last = a + len(data[start:end].decode("utf-8", "surrogatepass")), end
            found.append((a, chars))
        return found

    def find(self, text: str) -> tuple[list[Span], View]:
        """The words in a text, in every way it can be read.

        Returns:
            Spans of the text as it is written (they may overlap: the longest first), and the view
            that tells where an escape begins.
        """
        if not self.words or not text:
            return [], View(text)
        if not _CODED.search(text):
            view = View(text)
            return [view.span(a, b, KIND) for a, b in self._in(text)], view
        out: dict[Span, None] = {}
        chain = readings(text)
        for n, view in enumerate(chain):
            shown = plain(view)
            for one, deeper in ((view, chain[n + 1 :]), (shown, [])):
                if one is view or shown is not view:
                    spans = [Span(a, b, KIND, "") for a, b in self._in(one.text)]
                    out.update(dict.fromkeys(clipped(one, deeper, spans)))
        return sorted(out, key=lambda s: s.start - s.end), chain[-1]


@dataclass(frozen=True)
class Words:
    """What a person chose to hide and never to hide."""

    hide: tuple[str, ...] = ()
    never: tuple[str, ...] = ()
    hidden: Finder = field(init=False, compare=False)
    left: Finder = field(init=False, compare=False)

    def __post_init__(self) -> None:
        """Prepare the search."""
        object.__setattr__(self, "hidden", Finder(self.hide))
        object.__setattr__(self, "left", Finder(self.never))

    def __bool__(self) -> bool:
        """Whether there is any.

        Returns:
            False for none.
        """
        return bool(self.hide or self.never)

    def but(self, words: Iterable[str]) -> Words:
        """These, without some words to hide.

        Returns:
            The others.
        """
        out = {same(w) for w in words}
        return Words(tuple(w for w in self.hide if same(w) not in out), self.never)

    def count(self, text: str) -> int:
        """How many times a text holds a word to hide.

        Returns:
            The number.
        """
        end = n = 0
        for s in sorted(self.hidden.find(text)[0], key=lambda s: (s.start, -s.end)):
            if s.start >= end:
                n, end = n + 1, s.end
        return n

    def leave(self, text: str, spans: list[Span]) -> list[Span]:
        """What a level found, without what is inside a value never to hide.

        A password stays hidden: only the person's own yes about it lets one go.

        Returns:
            The spans left.
        """
        if not self.never or not spans:
            return spans
        kept = [(s.start, s.end) for s in self.left.find(text)[0]]
        return [
            s
            for s in spans
            if s.type == "credential" or not any(a <= s.start and s.end <= b for a, b in kept)
        ]
