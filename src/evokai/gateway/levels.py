"""``pii.model.level`` on a gateway: ``light`` and ``strong`` over a coding tool's requests.

An application's turn hides names, addresses, birth dates, documents and codes with
:mod:`evokai.guard.extras`. A gateway does the same with the same code, on other terms:

- **A tool sends its whole history again on every request.** What the rules found in a text is
  remembered as positions under a keyed hash of the text (:class:`Memo`): a conversation is read
  once, and no text is kept.
- **Most of what a tool sends is code.** ``username`` and ``device`` are left out unless the policy
  names them (``@dataclass`` reads as a handle, ``127.0.0.1`` as a device), and the local model of
  ``strong`` reads prose only (:func:`is_code`): the rules and the fields read everything.
- **The newest text is read first**, so that what the person adds now is covered when the local
  model runs out of time on a long history (``EVOKAI_PII_TIMEOUT_MS``). What it has read stays
  read: the next request goes on from there.
- **The person's own name and e-mail** are never hidden from their own requests.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
from collections import Counter, OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field

from evokai.gateway import scan
from evokai.guard.config import Effective
from evokai.guard.detector import PiiDetector
from evokai.guard.extras import Extras, default_types, free_text
from evokai.guard.pii import PII_TYPES
from evokai.guard.words import Words
from evokai.guard.written import Span, Split, View, is_json

NOT_ON_A_GATEWAY = frozenset({"username", "device"})
"""Types a coding tool's text is full of the shapes of: looked for only when the policy names them
(``pii.model.types``)."""
NOT_PEOPLE = (
    "Anthropic", "Azure", "Bash", "Bedrock", "ChatGPT", "Claude", "Claude Code", "Code", "Codex",
    "Copilot", "Cowork", "Docker", "Gemini", "Git", "GitHub", "Google", "Grep", "Java",
    "JavaScript", "Linux", "Mac", "Markdown", "Microsoft", "Mistral", "Node", "Ollama", "OpenAI",
    "Postgres", "Python", "React", "Read", "Redis", "Rust", "Sonnet", "Opus", "Haiku", "Tauri",
    "Task", "TypeScript", "Ubuntu", "Windows", "Write", "Edit",
)  # fmt: skip
"""Names every coding conversation is full of, which the local model takes for people's."""
MEMO_TEXTS = 20_000
"""Texts whose findings the process remembers (positions and types)."""
MEMO_MARKS = 200_000
"""Findings remembered in all: a text may hold thousands of them."""
THREAD_CHARS = 20_000
"""A request with more text than this is read off the event loop."""

Mark = tuple[int, int, str, bool]
"""(start, end, type, whether the value is looked for elsewhere)."""


class Memo:
    """What the rules and the fields found in texts already read: positions, never text."""

    def __init__(self, size: int = MEMO_TEXTS) -> None:
        """Start empty, with a key of this process."""
        self._key = os.urandom(32)
        self._size = size
        self._seen: OrderedDict[bytes, tuple[tuple[Mark, ...], tuple[Mark, ...]]] = OrderedDict()
        self._marks = 0

    def _digest(self, scope: str, text: str) -> bytes:
        h = hmac.new(self._key, scope.encode(), hashlib.sha256)
        h.update(b"\x00" + text.encode("utf-8", "surrogatepass"))
        return h.digest()

    def get(self, scope: str, text: str) -> tuple[Sequence[Mark], Sequence[Mark]] | None:
        """The findings of a text (fields, rules), or None when it was not read before.

        Returns:
            The findings.
        """
        key = self._digest(scope, text)
        hit = self._seen.get(key)
        if hit is not None:
            self._seen.move_to_end(key)
        return hit

    def put(self, scope: str, text: str, fields: Sequence[Mark], rules: Sequence[Mark]) -> None:
        """Remember the findings of a text."""
        if len(fields) + len(rules) > MEMO_MARKS // 50:
            return  # one text may not take the room of all the others
        key = self._digest(scope, text)
        if (old := self._seen.pop(key, None)) is not None:
            self._marks -= len(old[0]) + len(old[1])
        self._seen[key] = (tuple(fields), tuple(rules))
        self._marks += len(fields) + len(rules)
        while len(self._seen) > self._size or self._marks > MEMO_MARKS:
            _, (a, b) = self._seen.popitem(last=False)
            self._marks -= len(a) + len(b)


MEMO = Memo()


@dataclass
class Level:
    """The level of one request: what it has learned from its texts so far."""

    extras: Extras
    builtin: frozenset[str]
    """The identifiers with a checkable format the policy looks for."""
    own: tuple[str, ...]
    read: set[tuple[str, str]] = field(default_factory=set)
    """The (text, argument name) already learned from."""
    words: Words | None = None
    """The person's own words: those never to hide are left (they are in ``own`` too)."""

    @property
    def unchecked(self) -> bool:
        """Whether a text could not be read and the policy holds it (``on_error: closed``).

        Returns:
            True when the request must not go.
        """
        return bool(self.extras.unchecked)

    def note(self, texts: Sequence[str]) -> None:
        """Learn from texts with the rules and the fields only."""
        for text in texts:
            self.extras.note(text)
            self.read.add((text, ""))

    async def learn(
        self, texts: Sequence[str], detector: PiiDetector, names: Sequence[str] = ()
    ) -> None:
        """Read texts for the values to hide wherever they appear in the request.

        Args:
            texts: The texts, oldest first.
            detector: The deployment's local model (``strong`` only).
            names: Beside each text, the name of the tool argument it is the value of.
        """
        rows = [
            (t, names[i] if i < len(names) else "")
            for i, t in enumerate(texts)
            if t and (t, names[i] if i < len(names) else "") not in self.read
        ]

        def rules() -> None:
            for text, name in rows:
                self.extras.note(text, None, (name,) if name else ())

        if sum(len(t) for t, _ in rows) > THREAD_CHARS:
            await asyncio.to_thread(rules)
        else:
            rules()
        self.read.update(rows)
        if self.extras.level == "strong":
            await self._model([t for t, _ in reversed(rows)], detector)

    async def _model(self, texts: list[str], detector: PiiDetector) -> None:
        extras = self.extras
        free = []
        new = [t for t in dict.fromkeys(texts) if t not in extras.done]

        def sentences() -> list[list[View]]:
            return [_sentences(t, chat=extras.chat) for t in new]

        long = sum(len(t) for t in new) > THREAD_CHARS
        for text, parts in zip(
            new, await asyncio.to_thread(sentences) if long else sentences(), strict=True
        ):
            if parts:
                free.append((text, parts))
            else:
                extras.done.add(text)
        if not free:
            return
        reading = await detector.read([p.text for _t, parts in free for p in parts])
        found = iter(reading.found)
        for text, parts in free:
            read = True
            for part in parts:
                hits = next(found)
                if hits is None:
                    read = False
                else:
                    extras.model_found(text, part, hits)
            if read:
                extras.done.add(text)
                extras.unchecked.discard(text)
            elif extras.closed:
                extras.unchecked.add(text)

    def spans(self, text: str, name: str = "") -> list[Span]:
        """The personal data to hide in a text.

        Returns:
            Spans in text order, without overlaps.
        """
        own = {o.lower() for o in self.own}
        found = [
            s
            for s in self.extras.spans(text, self._split(), None, (name,) if name else ())
            if s.type == "credential" or s.value.lower() not in own
        ]
        return self.words.leave(text, found) if self.words else found

    def _split(self) -> Split:
        return scan.split(self.builtin, self.own)

    def counts(self, texts: Sequence[str]) -> dict[str, int]:
        """How many values of each type some texts hold.

        Returns:
            Type to count.
        """
        return dict(Counter(s.type for t in texts for s in self.spans(t)))


def open_(
    policy: Effective, own: tuple[str, ...] = (), memo: Memo | None = None, *, chat: bool = False
) -> Level | None:
    """The level a gateway's policy asks for, for one request.

    Args:
        policy: The gateway's effective policy.
        own: The person's own e-mail and name.
        memo: What was read before (the process's own by default).
        chat: The texts are a chat's or a person's file, not a coding tool's: a number alone is
            hidden when the local model takes it for somebody's.

    Returns:
        The level, or None at ``basic`` and when ``pii.model`` is off.
    """
    s = policy.settings.pii
    m = s.model if s else None
    if s is None or m is None or not policy.on("pii.model") or m.level not in ("light", "strong"):
        return None
    extra = default_types(m.level) - NOT_ON_A_GATEWAY if m.types is None else frozenset(m.types)
    allow = frozenset(s.allow or ())
    builtin = frozenset(t for t in (s.types or PII_TYPES) if t in PII_TYPES) - allow
    chosen = policy.words
    words = [w for o in own if "@" not in o for w in (o, *o.split())]
    extras = Extras(
        level=m.level,
        types=extra,
        builtin=builtin,
        allow=allow,
        declared_fields=m.fields,
        keep=[*(m.keep or ()), *own, *words, *NOT_PEOPLE, *(chosen.never if chosen else ())],
        closed=m.on_error == "closed",
        memo=memo or MEMO,
        code=True,
        chat=chat,
    )
    return Level(extras, builtin, (*own, *(chosen.never if chosen else ())), words=chosen)


def looking_for(types: frozenset[str], policy: Effective, own: tuple[str, ...] = ()) -> Level:
    """A reading for some types, whatever the policy does with personal data.

    What the policy leaves alone is left alone here too, and its fields and its local model find
    the same as when they hide.

    Args:
        types: The types to find.
        policy: The gateway's effective policy.
        own: The person's own e-mail and name.

    Returns:
        The level.
    """
    s = policy.settings.pii
    m = s.model if s else None
    allow = frozenset((s.allow if s else None) or ())
    builtin = frozenset(PII_TYPES) & types - allow
    words = [w for o in own if "@" not in o for w in (o, *o.split())]
    strong = m is not None and m.level == "strong" and policy.enforced("pii.model")
    extras = Extras(
        level="strong" if strong else "light",
        types=types - frozenset(PII_TYPES),
        builtin=builtin,
        allow=allow,
        declared_fields=m.fields if m else None,
        keep=[*((m.keep if m else None) or ()), *own, *words, *NOT_PEOPLE],
        memo=MEMO,
        code=True,
    )
    return Level(extras, builtin, own)


CODE_LINES = 0.3
"""Share of a text's lines written as code above which the whole text is code."""
_LINE_NUMBER = re.compile(r"^[ \t]*\d+(?:\t|\u2192|: |\| )")
_CODE_LINE = re.compile(
    r"[{};]\s*$|[\w\])]\(|=>|->|[=!<>]=|\s=\s|\w=[\w\"'{]|\w_\w|\b[a-z]{2,}[A-Z][a-z]"
    r"|</?[a-zA-Z][\w-]*[ >/]"
    r"|^\s*(?:@\w|//|/\*|\$\s|\+\+\+|---\s|@@|[\]})]+[,;]?\s*$)"
    r"|^\s*(?:def|class|import|from|const|let|return|else|elif|try|except|export)\b.{0,80}$"
    r"|^\s*[\"'][^\"']+[\"']\s*[:,]|[\"'`],\s*$|`[^`]+`"
)
"""A line of a program, a style sheet, a structured log, a diff or technical documentation."""


CODE_CHAT = 0.6
"""The same share in a chat, where who writes is a person."""
PIECE = 4_000
"""Characters of the pieces a long text is judged in: a program may hold a letter."""
_FEW = 3
_A_WORD = re.compile(r"[^\W\d_]{2,}")
_AN_ENTRY = re.compile(r"\s*[\"'][^\"']+[\"']\s*[:,]")
_SIGNS = re.compile(r"[{}\[\]();=<>_/\\|]")


def _said(line: str) -> bool:
    """Whether a line with something of a program in it is a sentence all the same.

    Returns:
        True with six words and hardly a sign.
    """
    if _AN_ENTRY.match(line):
        return False
    return len(_A_WORD.findall(line)) > 5 and len(_SIGNS.findall(line)) < 0.05 * len(line)


def _sentences(text: str, *, chat: bool) -> list[View]:
    """The parts of a text the local model reads: what is code is left out, piece by piece.

    Returns:
        The parts.
    """
    share = CODE_CHAT if chat else CODE_LINES
    if is_json(text):  # its long strings may be prose
        parts = free_text(text)
    else:
        parts = free_text(text, [p for p in _pieces(text) if not is_code(text[slice(*p)], share)])
    return [p for p in parts if not is_code(p.text, share)]


def _pieces(text: str) -> list[tuple[int, int]]:
    """A text in pieces of whole lines, and what is beside each other together when it is short.

    Returns:
        (start, end) of each.
    """
    out: list[tuple[int, int]] = []
    at = 0
    while len(text) - at > 1.5 * PIECE:
        end = text.rfind("\n", at + PIECE // 2, at + PIECE) + 1
        end = end or text.rfind(" ", at + PIECE // 2, at + PIECE) + 1 or at + PIECE
        out.append((at, end))
        at = end
    return [*out, (at, len(text))]


def is_code(text: str, share: float = CODE_LINES) -> bool:
    """Whether a text reads as source code, a log or data instead of sentences.

    Coding tools show files with their line numbers: those are not counted. An e-mail, a contract
    or the notes of a meeting is prose whatever its punctuation.

    Args:
        text: The text.
        share: The share of its lines above which it is.

    Returns:
        True for code.
    """
    lines = [x for x in text.splitlines() if x.strip()]
    few = len(lines) <= _FEW
    code = sum(
        1 for x in lines if _CODE_LINE.search(_LINE_NUMBER.sub("", x)) and not (few and _said(x))
    )
    return not lines or code / len(lines) > share
