"""The messages that did not go, taken out of what a coding tool sends later.

A coding tool sends the whole conversation every time, with the messages its person cancelled, or
that a control stopped: they would be asked about again at every new message, and go with it. On a
person's own computer the gateway takes them out. What is remembered is a keyed digest of the
message and its conversation, never its words.

A whole message is recognised, never a piece of one: the same file attached to another message is
that message's. Between two answers a tool may send several messages, and some put them in one
(Claude Code, Gemini CLI): the last of them is the one that was answered, or the one being sent now,
and it always stays, also when it repeats one that did not go: the person is trying again.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from evokai.gateway import checks, typed

FORMATS = ("anthropic", "gemini", "completions", "responses")
"""The formats whose requests repeat the conversation."""
KEEP = 2000
"""Messages remembered for a person; the oldest go first."""
KEEP_SENT = 500
"""Messages sent that are remembered: it matters only until they are answered."""
SHARED_SECONDS = 86_400
_FRAME = re.compile(r"</?image\b[^>]*>")
"""What Codex writes around a picture: no words of the person's."""
_ROWS = {"messages": "content", "contents": "parts", "input": "content"}
"""Where each format keeps the conversation, and a message its parts."""
_MERGED = {"anthropic", "gemini"}
"""The formats where a tool puts the messages nobody answered in one."""
_ATTACHED = re.compile(r"\s*<system-reminder>\s*(?:Called the|Result of calling the) \w+ tool")
"""How Claude Code writes, beside a message, a file named in it."""
_CALLS = {"tool_result", "functionResponse", "function_response"}


def _text(block: Any) -> str | None:
    text = block.get("text") if isinstance(block, dict) else block
    return text if isinstance(text, str) else None


def _words(block: Any) -> str:
    """What the person wrote in a part of a message.

    Returns:
        It; empty for a picture, a tool's result and what the tool added.
    """
    own = typed.own_part(_text(block) or "")
    return "" if _FRAME.fullmatch(own) else own


def _result(block: Any) -> bool:
    if not isinstance(block, dict):
        return False
    return str(block.get("type")) in _CALLS or not _CALLS.isdisjoint(block)


def _added(block: Any) -> bool:
    """Whether a part is the tool's, and stays when the message it is in goes.

    Returns:
        True for a tool's result, and for a text the tool wrote.
    """
    if _result(block):
        return True
    text = _text(block)
    return text is not None and not typed.own_part(text)


@dataclass(frozen=True)
class Message:
    """A message of the person in a request."""

    row: int
    blocks: tuple[int, ...]
    """Its parts in that row: words, and the pictures sent with them."""
    words: tuple[str, ...]


def _split(words: list[str], known: Callable[[tuple[str, ...]], bool]) -> list[int]:
    """Where each message begins in a row that may hold several, the known ones first.

    Returns:
        The indexes; what is left after the known ones is one message, and never nothing.
    """
    starts, at = [0], 0
    while at < len(words):
        ends = range(len(words) - 1, at, -1)
        end = next((n for n in ends if known(tuple(words[at:n]))), None)
        if end is None:
            break
        starts.append(end)
        at = end
    return starts


def _messages(
    row: int, blocks: list[Any], known: Callable[[tuple[str, ...]], bool] | None, *, single: bool
) -> list[Message]:
    """The person's messages in a row.

    Args:
        row: Its place.
        blocks: Its parts.
        known: Whether some words are a message seen before; None when a row is one message.
        single: A message has one text only (Claude Code).

    Returns:
        Them, each with its pictures.
    """
    mine = [n for n, b in enumerate(blocks) if not _added(b)]
    said = [(n, own) for n in mine if (own := _words(blocks[n]))]
    if not said:
        return []
    words = [own for _, own in said]
    if known is None:
        starts = [0]
    else:
        starts = list(range(len(said))) if single else _split(words, known)
    before = mine[0] != said[0][0]  # the pictures come before their words
    out = []
    for a, b in zip(starts, [*starts[1:], len(said)], strict=True):
        if before:
            low = said[a - 1][0] + 1 if a else 0
            high = said[b - 1][0] + 1 if b < len(said) else len(blocks)
        else:
            low, high = said[a][0], said[b][0] if b < len(said) else len(blocks)
        parts = tuple(n for n in mine if low <= n < high)
        out.append(Message(row, parts, tuple(words[a:b])))
    return out


def _answers(row: dict[str, Any], blocks: list[Any]) -> bool:
    """Whether a message answers those before it: they were sent.

    Returns:
        True for the model's, and for a tool's result.
    """
    if row.get("role") in ("assistant", "model", "tool"):
        return True
    if "role" not in row:
        return checks._from_model(row) or str(row.get("type")).endswith("_output")
    return any(map(_result, blocks))


def turns(
    body: dict[str, Any],
    how: str,
    known: Callable[[tuple[str, ...]], bool],
    *,
    single: bool = False,
) -> list[list[Message]]:
    """The person's messages, by the answer they came before.

    Args:
        body: The request.
        how: Its format (``FORMATS``).
        known: Whether some words are a message seen before in this conversation.
        single: As in ``_messages``.

    Returns:
        The messages between two answers, the last ones last: of each group only the last message
        was surely sent.
    """
    out: list[list[Message]] = [[]]
    for i, blocks, row in _rows(body):
        if _answers(row, blocks) and out[-1]:
            out.append([])
        if row.get("role") == "user":
            merged = known if how in _MERGED else None
            out[-1] += _messages(i, blocks, merged, single=single)
    return [x for x in out if x]


def _rows(body: dict[str, Any]) -> list[tuple[int, list[Any], dict[str, Any]]]:
    where = next((k for k in _ROWS if isinstance(body.get(k), list)), None)
    if where is None:
        return []
    out = []
    for i, row in enumerate(body[where]):
        if isinstance(row, dict):
            said = row.get(_ROWS[where])
            out.append((i, said if isinstance(said, list) else [said], row))
    return out


def _attached(body: dict[str, Any]) -> list[tuple[int, int, str]]:
    """The files Claude Code put beside the messages.

    Returns:
        The row, the part and the text of each.
    """
    return [
        (i, n, text)
        for i, blocks, row in _rows(body)
        if row.get("role") == "user"
        for n, b in enumerate(blocks)
        if (text := _text(b)) and not _result(b) and _ATTACHED.match(text)
    ]


def _remove(body: dict[str, Any], gone: dict[int, set[int]]) -> None:
    where = next(k for k in _ROWS if isinstance(body.get(k), list))
    rows, key = body[where], _ROWS[where]
    for i in sorted(gone, reverse=True):
        said = rows[i].get(key)
        left = [b for n, b in enumerate(said) if n not in gone[i]] if isinstance(said, list) else []
        if left:
            rows[i][key] = left
        else:
            del rows[i]


@dataclass(frozen=True)
class Turn:
    """The message a request is sent for."""

    changed: bool = False
    """Something was taken out of the request."""
    last: str = ""
    """What the message is remembered by; empty when there is none."""
    before: tuple[str, ...] = ()
    """The same for those nobody answered yet."""
    files: tuple[str, ...] = ()
    """The same for the files the tool put beside them."""
    decided: frozenset[str] = field(default_factory=frozenset)
    """The texts of ``before`` that were sent: the person already decided about them."""


class Unsent:
    """The messages of each person that did not go."""

    def __init__(self, svc: Any) -> None:
        """Hold the services."""
        self.svc = svc
        self._lock = asyncio.Lock()

    @staticmethod
    def _key(key_id: str) -> str:
        return f"gateway.unsent:{key_id}"

    def _name(self, key_id: str, talk: str, *words: str) -> str:
        text = "\0".join(w.strip() for w in words)
        said = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
        return self.svc.guard.keyed("gateway-unsent", key_id, talk, said)[:32]

    async def _every(self, key_id: str) -> dict[str, dict[str, int]]:
        """What is remembered of a person's messages.

        Returns:
            ``unsent`` and ``sent``: name to when.
        """
        raw = await self.svc.shared.get(self._key(key_id))
        if raw is not None:
            return json.loads(raw)
        held = await self.svc.store.console_settings.get(self._key(key_id)) or {}
        held = {k: held.get(k) or {} for k in ("unsent", "sent")}
        await self.svc.shared.set(self._key(key_id), json.dumps(held), SHARED_SECONDS)
        return held

    async def out_of(
        self, key_id: str, talk: str, body: dict[str, Any], how: str, *, single: bool = False
    ) -> Turn:
        """Take out of a request the messages of its conversation that did not go.

        Args:
            key_id: The person's gateway key.
            talk: The conversation (``typed.conversation``).
            body: The request, changed in place.
            how: Its format (``FORMATS``).
            single: The tool is Claude Code: a message has one text only.

        Returns:
            The message it is sent for.
        """
        held = await self._every(key_id)
        unsent, sent = held["unsent"], held["sent"]
        names: dict[tuple[str, ...], str] = {}

        def name(words: tuple[str, ...]) -> str:
            if words not in names:
                names[words] = self._name(key_id, talk, *words)
            return names[words]

        def known(words: tuple[str, ...]) -> bool:
            return name(words) in unsent or name(words) in sent

        found = turns(body, how, known, single=single)
        if not found:
            return Turn()
        gone: dict[int, set[int]] = {}
        kept: list[Message] = []
        for group in found:
            out = [m for m in group[:-1] if name(m.words) in unsent]
            for m in out:
                gone.setdefault(m.row, set()).update(m.blocks)
            kept = [m for m in group if m not in out]
        *before, last = kept
        files = []
        # A message that names a file may be the one it is there for.
        again = any("@" in w for w in last.words)
        for i, n, text in _attached(body) if single else ():
            file = name((text,))
            if file in unsent and not again:
                gone.setdefault(i, set()).add(n)
            elif i >= found[-1][0].row:
                files.append(file)
        if gone:
            _remove(body, gone)
        went = {w for m in before if name(m.words) in sent for w in m.words}
        return Turn(
            bool(gone),
            name(last.words),
            tuple(name(m.words) for m in before),
            tuple(files),
            frozenset(went - set(last.words)),
        )

    async def ended(self, key_id: str, turn: Turn, *, went: bool) -> None:
        """Remember how a message ended.

        Args:
            key_id: The person's gateway key.
            turn: What :meth:`out_of` said of it.
            went: It was sent. Else it did not go, nor did those before it that were never sent.
        """
        if not turn.last:
            return
        async with self._lock:
            held = await self._every(key_id)
            unsent, sent = held["unsent"], held["sent"]
            now = dict.fromkeys((*turn.before, *turn.files, turn.last), int(time.time()))
            if went:
                if all(n in sent and n not in unsent for n in now):
                    return
                unsent = {n: at for n, at in unsent.items() if n not in now}
                sent = {n: at for n, at in sent.items() if n not in now} | now
            else:
                now = {n: at for n, at in now.items() if n not in sent or n == turn.last}
                sent = {n: at for n, at in sent.items() if n != turn.last}
                unsent = {n: at for n, at in unsent.items() if n not in now} | now
            held = {
                "unsent": dict(list(unsent.items())[-KEEP:]),
                "sent": dict(list(sent.items())[-KEEP_SENT:]),
            }
            await self.svc.store.console_settings.put(self._key(key_id), held, "gateway")
            await self.svc.shared.set(self._key(key_id), json.dumps(held), SHARED_SECONDS)

    async def forget(self, key_id: str) -> None:
        """Forget all of a person's messages (their key is revoked)."""
        await self.svc.store.console_settings.delete(self._key(key_id))
        await self.svc.shared.delete(self._key(key_id))
