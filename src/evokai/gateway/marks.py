"""How an answer shows what Evokai touched in the person's message.

One line opens the answer, once for each message of the person: how many values were hidden (🔒),
which ones, and the placeholder the model read instead when it is one alone; those only reported,
which went as they were (👀), and those the person chose to send (⚠️). It is markdown that also
reads well as plain text, so coding tools and chats show the same. The line is taken out of the
history on the next request: the model never reads it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from evokai.guard import pii

HEAD = "> 🪄 **Evokai**"
"""How the block begins: an assistant text that starts with it loses the block."""
HIDDEN = "🔒"
SEEN = "👀"
SENT = "⚠️"
MOST = 3
"""Values named in the line; the others are counted."""
LONGEST = 40
"""Characters of a value that are shown."""
_BLOCK = re.compile(
    rf"\A(?:{re.escape(HEAD)}[^\n]*\n(?:>[^\n]*\n)*|\[Evokai\][^\n]*\n|◈ Evokai\n)\n"
)
"""The block, and the lines versions before 0.23 wrote."""
_UNDER = "🪄 Evokai · "
_BELOW = re.compile(rf"\n\n{_UNDER}(?:{HIDDEN}[^\n]*(?:\n{HIDDEN}[^\n]*)*|\d+ [^\n]*)\s*\Z")
"""What ``within`` writes at the end of a message, and what 0.23 did."""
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
        return self.kind in _ENDS or not (self.kind in pii._LABELS or self.kind in pii.EXTRA_LABELS)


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


def _named(mark: str, items: list[Touched], *, arrow: bool) -> str:
    named = items if len(items) == MOST + 1 else items[:MOST]
    said = ", ".join(f"{mark} {_shown(it)}" for it in named)
    if arrow and items[0].token:
        said += f" → `{items[0].token}`"
    more = len(items) - len(named)
    return f"{said} +{more}" if more else said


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
        What the model read instead of the hidden values, and how many went as they were.
    """
    read = [it.token for it in hidden]
    said = []
    if read:
        more = f" +{len(read) - MOST}" if len(read) > MOST else ""
        said.append(texts.get("mark.read", names=", ".join(read[:MOST]) + more))
    said += _counts(texts, [(SEEN, "went", list(seen)), (SENT, "sent", list(sent))])
    return " · ".join(said)


def block(
    texts: Any,
    hidden: Iterable[Touched],
    seen: Iterable[Touched],
    sent: Iterable[Touched] = (),
) -> str:
    """What opens the answer: one line, however many values.

    Args:
        texts: The gateway's wording (``Texts``).
        hidden: The values the model did not read.
        seen: The values only reported.
        sent: The values the person chose to send.

    Returns:
        The line and the blank line after it; an empty text when nothing was touched.
    """
    groups = [
        (HIDDEN, "hidden", list(hidden)),
        (SEEN, "seen", list(seen)),
        (SENT, "sent", list(sent)),
    ]
    groups = [g for g in groups if g[2]]
    if not groups:
        return ""
    alone = len(groups) == 1 and len(groups[0][2]) == 1
    said = [
        f"{count}: {_named(mark, items, arrow=alone and mark == HIDDEN)}"
        for count, (mark, _, items) in zip(_counts(texts, groups), groups, strict=True)
    ]
    return f"{HEAD} · {' · '.join(said)}\n\n"


def within(texts: Any, text: str, hidden: Iterable[str]) -> str:
    """A message of the person in a conversation opened again, with the marks in it: plain text.

    Args:
        texts: The wording (``Texts``).
        text: The message, with its placeholders.
        hidden: The placeholders of this computer that are in it.

    Returns:
        The message with 🔒 before each hidden value and how many they are beneath; unchanged when
        nothing was hidden.
    """
    tokens = list(hidden)
    if not tokens:
        return text
    for token in tokens:
        text = text.replace(token, f"{HIDDEN} {token}")
    count = texts.get(f"mark.hidden{'' if len(tokens) == 1 else '.n'}", n=len(tokens))
    return f"{text}\n\n{_UNDER}{count}"


def without_under(text: str) -> str:
    """A message the person edited and sends again, without what ``within`` added to it.

    Returns:
        The text (unchanged when it has none).
    """
    if _UNDER not in text or not (below := _BELOW.search(text)):
        return text
    return text[: below.start()].replace(f"{HIDDEN} ", "")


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
