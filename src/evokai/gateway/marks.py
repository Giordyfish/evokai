"""How an answer shows what Evokai touched in the person's message.

One short block opens the answer, once for each message of the person: the values that were hidden
and the placeholder the model read instead (🔒), those only reported, which went as they were (👀),
and those the person chose to send (⚠️). It is markdown that also reads well as plain text, so coding
tools and chats show the same. The block is taken out of the history on the next request: the model
never reads it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from evokai.guard import pii
from evokai.guard.words import KIND

HEAD = "> 🪄 **Evokai**"
"""How the block begins: an assistant text that starts with it loses the block."""
HIDDEN = "🔒"
SEEN = "👀"
SENT = "⚠️"
MOST = 3
"""Values named in a block; the others are counted."""
LONGEST = 48
"""Characters of a value that are shown."""
_BLOCK = re.compile(
    rf"\A(?:{re.escape(HEAD)}[^\n]*\n(?:>[^\n]*\n)*|\[Evokai\][^\n]*\n|◈ Evokai\n)\n"
)
"""The block, and the lines versions before 0.23 wrote."""
_UNDER = "🪄 Evokai · "
_BELOW = re.compile(rf"\n\n{_UNDER}{HIDDEN}[^\n]*(?:\n{HIDDEN}[^\n]*)*\s*\Z")
"""What ``under`` wrote, at the end of a message."""
_STARTS = (HEAD, "[Evokai]", "◈ Evokai")
_ENDS = frozenset({"credential", "card", "card_detail"})
_MARKDOWN = re.compile(r"([\\`*_\[\]<>|~#])")


@dataclass(frozen=True)
class Touched:
    """A value of the person's message that a control acted on."""

    value: str
    kind: str
    """Its rule or type."""
    token: str = ""
    """The placeholder the model read (empty: the value went as it was)."""

    @property
    def secret(self) -> bool:
        """Whether only its ends are shown: a password, a key, a payment card.

        Returns:
            True for them, and for a kind nobody knows.
        """
        known = self.kind in pii._LABELS or self.kind in pii.EXTRA_LABELS or self.kind == KIND
        return self.kind in _ENDS or not known


def ends(value: str) -> str:
    """The ends of a value, enough for who wrote it to know which one it is.

    Returns:
        Four characters and three, or dots when it is short.
    """
    text = " ".join(value.split())
    return f"{text[:4]}…{text[-3:]}" if len(text) >= 16 else "•••"


def plain(it: Touched) -> str:
    """A value on one line, short; a secret by its ends only.

    Returns:
        Its text.
    """
    text = " ".join(it.value.split())
    if it.secret:
        return ends(text)
    return text[: LONGEST - 1] + "…" if len(text) > LONGEST else text


def _shown(it: Touched) -> str:
    """``plain``, as markdown.

    Returns:
        It.
    """
    return _MARKDOWN.sub(r"\\\1", plain(it))


def _lines(mark: str, items: list[Touched]) -> list[str]:
    named = items if len(items) == MOST + 1 else items[:MOST]
    lines = [
        f"{mark} {_shown(it)}" + (f" → `{it.token[1:-1]}`" if it.token and mark == HIDDEN else "")
        for it in named
    ]
    more = len(items) - len(named)
    return [*lines, f"{mark} +{more}"] if more else lines


def _counts(texts: Any, groups: list[tuple[str, str, list[Touched]]]) -> list[str]:
    return [
        texts.get(f"mark.{name}{'' if len(items) == 1 else '.n'}", n=len(items))
        for _, name, items in groups
        if items
    ]


def line(
    texts: Any,
    hidden: Iterable[Touched],
    seen: Iterable[Touched],
    sent: Iterable[Touched],
) -> str:
    """What a tool writes beneath a message it shows the marks in: the values are in it already.

    Returns:
        The counts, with what the model read instead of the hidden values.
    """
    read = [it.token[1:-1] for it in hidden]
    names = ", ".join(read[:MOST]) + (f" +{len(read) - MOST}" if len(read) > MOST else "")
    said = _counts(
        texts,
        [
            (HIDDEN, "hidden", list(hidden)),
            (SEEN, "seen", list(seen)),
            (SENT, "sent", list(sent)),
        ],
    )
    if read:
        said[0] += f": {names}"
    return ", ".join(said)


def block(
    texts: Any,
    hidden: Iterable[Touched],
    seen: Iterable[Touched],
    sent: Iterable[Touched] = (),
) -> str:
    """What opens the answer.

    Args:
        texts: The gateway's wording (``Texts``).
        hidden: The values the model did not read.
        seen: The values only reported.
        sent: The values the person chose to send.

    Returns:
        The block and the blank line after it; an empty text when nothing was touched.
    """
    groups = [
        (HIDDEN, "hidden", list(hidden)),
        (SEEN, "seen", list(seen)),
        (SENT, "sent", list(sent)),
    ]
    said = _counts(texts, groups)
    if not said:
        return ""
    lines = [f"{HEAD} · {', '.join(said)}"]
    for mark, _, items in groups:
        lines += _lines(mark, items)
    # Two spaces keep each line on its own in markdown.
    return "  \n".join([lines[0], *(f"> {line}" for line in lines[1:])]) + "\n\n"


def under(hidden: Iterable[Touched]) -> str:
    """What a chat shows beneath the person's own message, once it is saved: plain text.

    Returns:
        The lines, or an empty text when nothing was hidden.
    """
    items = list(hidden)
    if not items:
        return ""
    named = items if len(items) == MOST + 1 else items[:MOST]
    lines = [f"{HIDDEN} {plain(it)} → {it.token[1:-1]}" for it in named]
    if more := len(items) - len(named):
        lines.append(f"{HIDDEN} +{more}")
    return f"\n\n{_UNDER}" + "\n".join(lines)


def without_under(text: str) -> str:
    """A message the person edited and sends again, without what ``under`` added to it.

    Returns:
        The text (unchanged when it has none).
    """
    return _BELOW.sub("", text) if _UNDER in text else text


def starts(text: str) -> bool:
    """Whether a text begins with Evokai's block.

    Returns:
        True when it does.
    """
    return text.startswith(_STARTS)


def strip(text: str) -> str:
    """An assistant text without the block the gateway put at its start.

    Returns:
        The text (unchanged when it has none).
    """
    return _BLOCK.sub("", text, count=1) if starts(text) else text
