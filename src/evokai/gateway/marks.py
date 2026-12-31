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
from evokai.guard.words import KIND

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
_JOIN = "\u2060"
"""An invisible character: it tells what ``covered`` wrote from what the person did."""
LOCK = f"{HIDDEN}{_JOIN} "
"""What goes before a value put back in an answer."""
NOTE = (
    "[Evokai, for the AI: some personal data here or in the attached files is replaced by "
    "placeholders, a label and a code in square brackets like [EMAIL_xxxxxxxx]. The person did not "
    "write them, and reads the real values in their place. Wherever you need a value, also in a "
    "file you make, write its placeholder exactly as it is.]"
)
"""What the AI of a chat is told, at the end of the message: a chat has no other place for it. It
is taken out wherever the page shows the message again (:func:`without_note`)."""
_NOTED = re.compile(rf"(?:\n|\\n)*{re.escape(NOTE)}")
"""The second way is a text inside JSON."""
_DATA = re.compile(r"[{<]|\[[\s\"\[{\d]")
_FENCE = re.compile(r"[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+)*(`{3,}|~{3,})")
_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)")
_GLUED = re.compile(r"(?:[\w:/=@&?#%+.\\$\"'-]|\]\([^)\s]*|<[^>]*|(?:://|mailto:)\S*)$")
"""An address, a text in quotes, a longer word: the value is a part of it."""
_WITHIN = re.compile(rf"\n*{_UNDER}{_JOIN}(?:[^\n{_JOIN}]*{_JOIN})?")
_BELOW = re.compile(rf"\n\n{_UNDER}(?:{HIDDEN} (?:[^\n]* → [A-Z][A-Z0-9_]*_[0-9a-f]+|\+\d+)\n?)+")
"""What 0.23 and 0.24 wrote at the end of a message."""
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
    added: Iterable[Touched] = (),
) -> str:
    """What opens the answer: one line, however many values.

    Args:
        texts: The gateway's wording (``Texts``).
        hidden: The values the model did not read.
        seen: The values only reported.
        sent: The values the person chose to send.
        added: Those hidden in what the tool put beside the message: its notes, a file, what a
            command printed.

    Returns:
        The line and the blank line after it; an empty text when nothing was touched.
    """
    groups = [
        (HIDDEN, "hidden", list(hidden)),
        (HIDDEN, "added", list(added)),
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


def without_note(text: str) -> str:
    """A text without what was said to the AI.

    Args:
        text: The text, or JSON that has it in its strings.

    Returns:
        It.
    """
    return _NOTED.sub("", text) if NOTE in text else text


def covered(text: str, hidden: Iterable[str]) -> str:
    """A message of the person with what the site has in place of each hidden value, and a lock.

    An invisible character in the placeholder keeps the value from being put back there.

    Args:
        text: The message, with its placeholders.
        hidden: Those of this computer that are in it.

    Returns:
        The message.
    """
    for token in hidden:
        text = text.replace(token, f"{HIDDEN}{_JOIN} [{_JOIN}{token[1:]}")
    return text


def without_under(text: str) -> str:
    """A message the person edited and sends again, without what ``covered`` added to it.

    What the person wrote after it, or beside it, stays.

    Returns:
        The text (unchanged when it has none).
    """
    if _JOIN in text:
        text = (
            _WITHIN
            .sub("", text)
            .replace(f"{HIDDEN}{_JOIN} ", "")
            .replace(f"{HIDDEN}{_JOIN}", "")
            .replace(f"[{_JOIN}", "[")
        )
    return _BELOW.sub("", text) if _UNDER in text else text


class Locks:
    """Where a value put back in one text of an answer gets a lock before it.

    Never in code, in an address, or in an answer that is itself data: there the lock would become
    part of what is copied. What decides is only the text before the value, so an answer that
    streams and the same answer whole get the same locks.
    """

    def __init__(self) -> None:
        """Start a text."""
        self._first = ""
        self._line = ""
        self._fence = ""
        self._open = ""

    def see(self, text: str) -> None:
        """Take the next piece of the text, as the model wrote it."""
        if len(self._first) < 2:
            self._first = (self._first + text).lstrip()[:2]
        *whole, rest = text.split("\n")
        for part in whole:
            self._ends(self._line + part)
            self._line = ""
        self._line += rest

    def before(self) -> str:
        """What goes before a value that comes now.

        Returns:
            The lock, or nothing.
        """
        line = self._line
        inside = (
            _DATA.match(self._first)
            or self._fence
            or _FENCE.match(line)
            or line.startswith(("    ", "\t"))
            or line.lstrip().startswith(("{", '"', "<"))
            or "`" in _CODE.sub("", self._open + line)
            or _GLUED.search(line)
        )
        return "" if inside else LOCK

    def _ends(self, line: str) -> None:
        found = _FENCE.match(line)
        if not self._fence:
            self._fence = found[1] if found else ""
            # Code between backticks may go on in the next line, not in the next paragraph.
            rest = _CODE.sub("", self._open + line) if line.strip() and not found else ""
            self._open = rest[at:] if (at := rest.find("`")) >= 0 else ""
        elif found and found[1].startswith(self._fence) and not line[found.end() :].strip():
            self._fence = ""


def unlocked(text: str) -> str:
    """A text without the locks of :class:`Locks`.

    Returns:
        The text (unchanged when it has none).
    """
    return text.replace(LOCK, "") if LOCK in text else text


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
