"""Covering what a policy hides in a write that is no model request (the adapter ``mask``).

Nothing is put back in the answers of these requests, so a value becomes a fixed mark and not a
placeholder. The reading is long for some texts (columns of short numbers), so it runs in a worker
thread, piece by piece, and stops at a time limit: the proxy serves everybody else meanwhile.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from evokai.gateway import scan
from evokai.gateway.levels import Level
from evokai.guard.words import KIND, Words
from evokai.guard.written import Span, merge

MARK = "[bloccato]"
SECONDS = 20.0
"""What reading one write may take. Ordinary text takes less than half a second a megabyte."""
STRANGER_SECONDS = 2.0
"""The same, for a sender nobody knows."""
PIECE = 64 * 1024
"""Bytes read at once: the time is looked at between two pieces."""
BEFORE = 64
"""Bytes before a piece that say whether a value really begins in it."""
AFTER = 16 * 1024
"""Bytes after it, for a value that begins in it and ends further on (a private key)."""
LEVEL_TEXT = 400_000
"""Characters that the ``light`` and ``strong`` levels read; over them only the identifiers with a
checkable format and the secrets are looked for."""


class TooSlow(Exception):
    """The texts take longer to read than they may."""


@dataclass
class Look:
    """What to look for, and what was found."""

    secrets: str = "off"
    """The mode of ``input.secrets``."""
    personal: str = "off"
    """The mode of ``pii.model``."""
    types: frozenset[str] = frozenset()
    known: tuple[str, ...] = ()
    own: tuple[str, ...] = ()
    level: Level | None = None
    words: Words | None = None
    covered: dict[str, int] = field(default_factory=dict)
    """Kind to count, of what was hidden."""
    seen: dict[str, int] = field(default_factory=dict)
    """The same, of what the policy only watches."""

    def cover(self, texts: list[str], seconds: float) -> list[str]:
        """Hide what the policy enforces, count what it monitors.

        Args:
            texts: The texts.
            seconds: How long it may take.

        Returns:
            The texts (the same objects when unchanged); ``TooSlow`` is raised past the time.
        """
        until = time.monotonic() + seconds

        def check() -> None:
            if time.monotonic() > until:
                raise TooSlow

        return [self._one(t, check) for t in texts]

    def _one(self, text: str, check: Callable[[], None]) -> str:
        check()
        data = text.encode("utf-8", "surrogatepass")
        out, pos = bytearray(), 0
        for start, end, kind in self._found(data, check):
            secret = kind in SECRETS
            if (self.secrets if secret else self.personal) != "enforce":
                self._count(self.seen, kind)
                continue
            self._count(self.covered, kind)
            out += data[pos:start] + MARK.encode()
            pos = end
        if pos:
            text = (out + data[pos:]).decode("utf-8", "surrogatepass")
        if self.level is not None:
            check()
            text = self._put(text, [s for s in self.level.spans(text) if s.type not in self.types])
        if self.words is not None and self.words.hide:
            check()
            found, view = self.words.hidden.find(text)
            text = self._put(text, merge(text, [], [], found, view), chosen=True)
        return text

    def _put(self, text: str, spans: list[Span], *, chosen: bool = False) -> str:
        hides = chosen or self.personal == "enforce"
        parts, pos = [], 0
        for s in spans:
            self._count(self.covered if hides else self.seen, s.type or KIND)
            if hides:
                parts += [text[pos : s.start], MARK]
                pos = s.end
        return "".join([*parts, text[pos:]]) if parts else text

    @staticmethod
    def _count(where: dict[str, int], kind: str) -> None:
        where[kind] = where.get(kind, 0) + 1

    def _found(self, data: bytes, check: Callable[[], None]) -> Iterator[tuple[int, int, str]]:
        if self.secrets == "off" and not self.types:
            return
        at = 0
        while at < len(data):
            check()
            left = _start(data, max(0, at - BEFORE))
            to = last = _start(data, at + PIECE)
            for a, b, kind in scan.spans(
                data[left : _start(data, last + AFTER)],
                secrets=self.secrets != "off",
                known=self.known,
                pii_types=self.types or None,
                allow=self.own,
            ):
                start, end = a + left, b + left
                if at <= start < last:
                    yield start, end, kind
                    to = max(to, end)
            at = to


def _start(data: bytes, at: int) -> int:
    """The beginning of the character a byte belongs to.

    Returns:
        Its place (the end of the text, past it).
    """
    at = min(at, len(data))
    while 0 < at < len(data) and data[at] & 0xC0 == 0x80:
        at -= 1
    return at


SECRETS = frozenset({r for r, _ in scan.SECRET_RULES} | {"deployment_secret"})
"""The kinds ``input.secrets`` acts on; any other is personal data."""
