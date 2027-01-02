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
JOIN = "\u2060"
"""An invisible character: it tells what ``covered`` wrote from what the person did."""
LOCK = f"{HIDDEN}{JOIN} "
"""What goes before a value put back in an answer."""
NOTE = (
    "[Evokai, for the AI: some personal data here or in the attached files is replaced by "
    "placeholders, a label and a code in square brackets like [EMAIL_xxxxxxxx]. The person did not "
    "write them, and reads the real values in their place. Wherever you need a value, also in a "
    "file you make, write its placeholder exactly as it is.]"
)
"""What the AI of a chat is told, at the end of the message: a chat has no other place for it. It
is taken out wherever the page shows the message again (:func:`without_note`)."""
_NOTED = re.compile(rf"(?<!\n)(?<!\\n)(?:\n|\\n)*+{re.escape(NOTE)}")
"""The second way is a text inside JSON. Tried once for each run of line breaks."""
_DATA = re.compile(r"[{<]|\[[\s\"\[{\d]")
_FENCE = re.compile(r"[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+)*(`{3,}|~{3,})")
_TICKS = re.compile(r"`+|[^`]+")
_GLUE = frozenset(":/=@&?#%+.\\$\"'-_")
"""What an address, a text in quotes or a longer word goes on with (a letter or a digit too)."""
_WEB = re.compile(
    r"(?i)(?<![a-z0-9+.:-])(?:https?|ftp|wss?)?:?//|;[a-z]*:?//|=[\"']?[/\\]{2}|(?<![\w@.-])www\."
)
"""An address a page makes a link of, also with its first letters written as ``&#104;``. Not one of
a database or of a program: nobody opens it by a click."""
_SAFE = re.compile(
    r"<?(?:(?:mailto|tel):|(?:file:///|[A-Za-z]:(?=[\\/])|#)?(?![\\/]{2})[\w ./\\~@+,%-]*)", re.I
)
"""Where a link may go with a value in it: a letter to that very address, a file of this computer,
a page of the same site."""
_LOCAL = re.compile(
    r"(?i)(?:[\w-]+\.)*localhost|127(?:\.\d+){3}|0\.0\.0\.0|10(?:\.\d+){3}|192\.168(?:\.\d+){2}"
    r"|172\.(?:1[6-9]|2\d|3[01])(?:\.\d+){2}|\[::1\]"
)
"""This computer and its own network: an address there takes nothing outside."""
_HOST = re.compile(r"(?:[^/?#\\]*@)?(\[[^\]]*\]|[^/?#\\:@]*)(?::\d*)?[/?#]")
_KEPT = 4096
"""Characters of a word, of a tag and of a line's start that are kept to judge what follows."""
_WITHIN = re.compile(rf"(?<!\n)\n*+{_UNDER}{JOIN}(?:[^\n{JOIN}]*{JOIN})?")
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
        text = text.replace(token, f"{HIDDEN}{JOIN} [{JOIN}{token[1:]}")
    return text


def without_under(text: str) -> str:
    """A message the person edited and sends again, without what ``covered`` added to it.

    What the person wrote after it, or beside it, stays.

    Returns:
        The text (unchanged when it has none).
    """
    if JOIN in text:
        text = (
            _WITHIN
            .sub("", text)
            .replace(f"{HIDDEN}{JOIN} ", "")
            .replace(f"{HIDDEN}{JOIN}", "")
            .replace(f"[{JOIN}", "[")
        )
    return _BELOW.sub("", text) if _UNDER in text else text


class Locks:
    """How a value put back in one text of an answer is shown: with a lock, alone, or not at all.

    The lock never goes in code, in an address, or in an answer that is itself data: there it would
    become part of what is copied. The value itself stays out of an address of another site
    (:meth:`sends`). What decides is only the text before the value, so an answer that streams and
    the same answer whole read the same. Every character is looked at once: nothing here goes back
    over a line that gets longer.
    """

    def __init__(self) -> None:
        """Start a text."""
        self._first = ""
        self._head = ""
        """The start of the line."""
        self._more = False
        """Whether the line goes on after it with something that is not a space."""
        self._last = ""
        self._fence = ""
        self._open = 0
        """The backticks that opened a code not closed yet, in this paragraph."""
        self._run = 0
        """Backticks at the very end: others may follow."""
        self._word = ""
        """What was written since the last space."""
        self._marks = False
        """Whether what came after the characters kept of the word holds an address."""
        self._edge = ""
        self._tag: str | None = None
        """What was written since a ``<`` with no ``>`` after it."""
        self._tagged = False
        """Whether that ``<`` is in this line."""

    def see(self, text: str) -> None:
        """Take the next piece of the text, as the model wrote it."""
        if len(self._first) < 2:
            self._first = (self._first + text).lstrip()[:2]
        *whole, rest = text.split("\n")
        for part in whole:
            self._piece(part)
            self._ends()
        self._piece(rest)

    def _piece(self, text: str) -> None:
        if not text:
            return
        room = _KEPT - len(self._head)
        self._head += text[:room]
        self._more = self._more or bool(text[room:].strip())
        self._last = text[-1]
        if self._run or "`" in text:
            for m in _TICKS.finditer(text):
                if m[0][0] == "`":
                    self._run += len(m[0])
                else:
                    self._ticked()
        *before, word = ("", "") if text[-1].isspace() else text.rsplit(None, 1)
        if before or text[0].isspace():
            self._word, self._marks, self._edge = "", False, ""
        room = _KEPT - len(self._word)
        self._word += word[:room]
        if len(word) > room:
            more = self._edge + word[room:]
            at = max(more.rfind("//"), more.rfind("]("))
            if at > (quote := more.rfind('"') if _DATA.match(self._first) else -1):
                self._marks = True
            elif quote >= 0:
                self._marks = False
        self._edge = (self._edge + word)[-2:]
        opened, closed = text.rfind("<"), text.rfind(">")
        if opened > closed:
            self._tag, self._tagged = text[opened:][:_KEPT], True
        elif closed >= 0:
            self._tag, self._tagged = None, False
        elif self._tag is not None:
            self._tag += text[: _KEPT - len(self._tag)]

    def _ticked(self) -> None:
        """A run of backticks is over: it opens a code, or closes the one it opened."""
        self._open, self._run = self._code(), 0

    def _code(self) -> int:
        if not self._run or self._open not in (0, self._run):
            return self._open
        return 0 if self._open else self._run

    def sends(self) -> bool:
        """Whether a value that comes now would go to another site, in the address of a link.

        A page loads the picture of an answer by itself, and a person opens a link without reading
        all of it: whoever steers the model with a hostile text would get the value there.

        Returns:
            True in such an address: the placeholder stays.
        """
        code = bool(self._fence or self._code())
        word, at = self._word, 0
        while (at := word.find("](")) >= 0:
            to = word[at + 2 :]
            if (shut := _shut(to)) is None:
                return "//" in to or "&#" in to if code else _SAFE.fullmatch(to) is None
            word = to[shut:]
        if code:
            return False
        if self._marks:
            return True
        tag = self._tag or ""
        if re.match(r"</?[A-Za-z/]", tag) and any(x in tag for x in ("//", "&#", "\\\\")):
            return True
        if (at := word.rfind("<")) >= 0:
            word = word[at + 1 :]
            if _WEB.match(word) and (shut := word.find(">")) >= 0:
                word = word[shut + 1 :]  # ``<https://...>`` ends there
        if _DATA.match(self._first):
            word = word[word.rfind('"') + 1 :]
        return any(not _local(word, web.end()) for web in _WEB.finditer(word))

    def before(self) -> str:
        """What goes before a value that comes now.

        Returns:
            The lock, or nothing.
        """
        line, last = self._head, self._last
        at = self._word.rfind("](")
        inside = (
            _DATA.match(self._first)
            or self._fence
            or _FENCE.match(line)
            or line.startswith(("    ", "\t"))
            or line.lstrip().startswith(("{", '"', "<"))
            or self._code()
            or last in _GLUE
            or last.isalnum()
            or self._tagged
            or self._marks
            or "://" in self._word
            or "mailto:" in self._word
            or (at >= 0 and ")" not in self._word[at:])
        )
        return "" if inside else LOCK

    def _ends(self) -> None:
        line = self._head
        found = _FENCE.match(line)
        if found and not self._fence and found[1][0] == "`" and "`" in line[found.end() :]:
            found = None  # a code in the line, not the start of a block
        blank = not self._more and not line.strip()
        self._ticked()
        if not self._fence:
            self._fence = found[1] if found else ""
            # Code between backticks may go on in the next line, not in the next paragraph.
            if blank or found:
                self._open = 0
        elif found and found[1].startswith(self._fence) and not self._more:
            if not line[found.end() :].strip():
                self._fence, self._open = "", 0
        if blank:
            self._tag = None
        elif self._tag is not None:
            self._tag += "\n"
        self._head = self._last = self._word = self._edge = ""
        self._more = self._marks = self._tagged = False


def _shut(to: str) -> int | None:
    """Where the address of a Markdown link ends, in what comes after its ``](``.

    Returns:
        The place after its parenthesis, or None while it is open.
    """
    if to.startswith("<"):
        end = re.search(r"(?:^|[^\\])>", to)
        to, past = (to[end.end() :], end.end()) if end else ("", 0)
    else:
        past = 0
    deep = 1
    for m in re.finditer(r"\\.|[()]", to):
        deep += {"(": 1, ")": -1}.get(m[0], 0)
        if not deep:
            return past + m.end()
    return None


def _local(text: str, at: int) -> bool:
    """Whether the address whose host starts at a place is on this computer or its network.

    Returns:
        True when its host is whole and is one of them.
    """
    host = _HOST.match(text, at)
    return host is not None and "\\" not in text and _LOCAL.fullmatch(host[1]) is not None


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
