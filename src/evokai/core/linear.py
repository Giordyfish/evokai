r"""Regular expressions somebody else wrote: run without letting one hold the process.

Python's ``re`` tries every way to match, which a short pattern can make endless, and keeps the
interpreter while it does. Here a pattern runs on RE2, whose time is linear in the text. One RE2
cannot run (a lookaround, a backreference) runs on ``regex`` with a time limit: past it the answer
is an error, never a guess.

RE2 knows only the letters of English: for it ``\bperché\b`` is found nowhere, and ``\w`` is not an
«à». A pattern that asks for such a class runs on ``regex`` too, on a text with other letters.

Every pattern that comes from a request, a configuration or a saved definition goes through here.
"""

from __future__ import annotations

import contextlib
import re
from functools import lru_cache
from typing import Any

import re2
import regex

SECONDS = 0.1
"""What a pattern RE2 cannot run may take."""
MAX_PATTERN = 2_000
MAX_SLOW_TEXT = 20_000
"""The longest text a pattern RE2 cannot run is tried on."""
MAX_LETTERS = 200_000
"""The longest text with other letters than English ones whose classes are read right."""
_PARTS = re.compile(r"(?s)\\.|\[\^?\]?(?:\\.|[^\]\\])*+(?:\]|\Z)|\$")
_CLASSES = re.compile(r"(?s)\\(?:([wWbBdDsS])|.)")


class PatternError(ValueError):
    """A pattern that cannot be used, or that took too long. Its text never quotes the pattern."""


def _options(ignore_case: bool, dot_all: bool) -> Any:
    out = re2.Options()
    out.log_errors = False
    out.max_mem = 1 << 20
    out.case_sensitive = not ignore_case
    out.dot_nl = dot_all
    return out


def _ends(pattern: str) -> str:
    """A pattern whose ``$`` is the end of the text, as in RE2, and not a last line's too.

    Returns:
        It; as it is when it may ask for the ends of the lines (``(?m)``).
    """
    if "(?" in pattern and re.search(r"\(\?[a-zA-Z]*m", pattern):
        return pattern
    return _PARTS.sub(lambda m: r"\Z" if m[0] == "$" else m[0], pattern)


class Pattern:
    """A pattern ready to run."""

    def __init__(self, pattern: str, *, ignore_case: bool = False, dot_all: bool = False) -> None:
        """Prepare a pattern.

        Args:
            pattern: The regular expression.
            ignore_case: Whether capitals do not count.
            dot_all: Whether a dot also matches the end of a line.

        Raises:
            PatternError: It is not a regular expression, or it is too long.
        """
        if not isinstance(pattern, str) or len(pattern) > MAX_PATTERN:
            raise PatternError(f"a regular expression has at most {MAX_PATTERN} characters")
        self.text = pattern
        self._slow: Any = None
        self._letters: Any = None
        try:
            self._fast: Any = re2.compile(pattern, _options(ignore_case, dot_all))
        except (re2.error, UnicodeError):
            self._fast = None
        flags = (regex.I if ignore_case else 0) | (regex.S if dot_all else 0)
        if self._fast is not None:
            if any(m[1] for m in _CLASSES.finditer(pattern)):
                with contextlib.suppress(regex.error, UnicodeError, OverflowError, RecursionError):
                    self._letters = regex.compile(_ends(pattern), flags)
        else:
            try:
                self._slow = regex.compile(pattern, flags)
            except (regex.error, UnicodeError, OverflowError, RecursionError) as e:
                raise PatternError("not a regular expression") from e

    @property
    def linear(self) -> bool:
        """Whether its time is linear in the text."""
        return self._fast is not None

    def _run(self, how: str, text: str) -> bool:
        if self._fast is not None:
            if self._letters is not None and not text.isascii() and len(text) <= MAX_LETTERS:
                with contextlib.suppress(TimeoutError):
                    return getattr(self._letters, how)(text, timeout=SECONDS) is not None
            return self.plain(text, how)
        if len(text) > MAX_SLOW_TEXT:
            raise PatternError("the text is too long for this regular expression")
        try:
            return getattr(self._slow, how)(text, timeout=SECONDS) is not None
        except TimeoutError as e:
            raise PatternError("the regular expression takes too long") from e

    def plain(self, text: str, how: str = "search") -> bool:
        """The answer of RE2 alone, for a pattern nobody here wrote (``linear`` must be true).

        Args:
            text: The text.
            how: ``search``, ``match`` or ``fullmatch``.

        Returns:
            True when it is found.
        """
        return getattr(self._fast, how)(text.encode("utf-8", "replace").decode()) is not None

    def search(self, text: str) -> bool:
        """Whether it is found in a text (``PatternError``: it took too long).

        Returns:
            True when it is.
        """
        return self._run("search", text)

    def match(self, text: str) -> bool:
        """Whether it matches the start of a text (``PatternError``: it took too long).

        Returns:
            True when it does.
        """
        return self._run("match", text)

    def fullmatch(self, text: str) -> bool:
        """Whether it matches a whole text (``PatternError``: it took too long).

        Returns:
            True when it does.
        """
        return self._run("fullmatch", text)


@lru_cache(maxsize=1024)
def compiled(pattern: str, *, ignore_case: bool = False, dot_all: bool = False) -> Pattern:
    """A pattern ready to run, remembered (``PatternError``: it cannot be used).

    Args:
        pattern: The regular expression.
        ignore_case: Whether capitals do not count.
        dot_all: Whether a dot also matches the end of a line.

    Returns:
        It.
    """
    return Pattern(pattern, ignore_case=ignore_case, dot_all=dot_all)
