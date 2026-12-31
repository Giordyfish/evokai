"""The messages that did not go, taken out of what a coding tool sends later.

A coding tool sends the whole conversation every time, with the messages its person cancelled, or
that a control stopped: they would be asked about again at every new message, and go with it. On a
person's own computer the gateway takes them out. What is remembered is a keyed digest of the
message and its conversation, never its words. The message being sent now always stays, also when
it repeats one that did not go: the person is trying again.
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import re
import time
from collections.abc import Callable, Iterable
from typing import Any

from evokai.core.util import TtlCache
from evokai.gateway import checks, typed

FORMATS = ("anthropic", "gemini", "completions", "responses")
"""The formats whose requests repeat the conversation."""
KEEP = 2000
"""Messages remembered for a person; the oldest go first."""
SHARED_SECONDS = 86_400
_FRAME = re.compile(r"</?image\b[^>]*>")
"""What Codex writes around a picture: no words of the person's."""
_ROWS = {"messages": "content", "contents": "parts", "input": "content"}
"""Where each format keeps the conversation, and a message its parts."""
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
    return isinstance(block, dict) and (block.get("type") in _CALLS or not _CALLS.isdisjoint(block))


def _added(block: Any) -> bool:
    """Whether a part is the tool's, and stays when the message it is in goes.

    Returns:
        True for a tool's result, and for a text the tool wrote.
    """
    if _result(block):
        return True
    text = _text(block)
    return text is not None and not typed.own_part(text)


def _groups(blocks: list[Any], *, whole: bool) -> list[list[int]]:
    """The parts of each message a tool put in one: its words, and the pictures sent with them.

    Args:
        blocks: The parts.
        whole: They are one message (Codex keeps each apart).

    Returns:
        The indexes of each message's parts.
    """
    mine = [n for n, b in enumerate(blocks) if not _added(b)]
    starts = [n for n in mine if _words(blocks[n])]
    if not starts:
        return []
    if whole or len(starts) == 1:
        return [mine]
    if mine[0] != starts[0]:  # the pictures come before their words
        ends = [-1, *starts[:-1], mine[-1]]
        return [[n for n in mine if a < n <= b] for a, b in itertools.pairwise(ends)]
    ends = [*starts, len(blocks)]
    return [[n for n in mine if a <= n < b] for a, b in itertools.pairwise(ends)]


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


def take_out(body: dict[str, Any], unsent: Callable[[str], bool]) -> bool:
    """Take the messages that did not go out of a request, in place.

    Args:
        body: The request.
        unsent: Whether a text is one of them.

    Returns:
        Whether there was one.
    """
    where = next((k for k in _ROWS if isinstance(body.get(k), list)), None)
    if where is None:
        return False
    rows, key = body[where], _ROWS[where]
    found: list[tuple[int, list[int]]] = []
    last: tuple[int, list[int]] | None = None
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        said = row.get(key)
        blocks = said if isinstance(said, list) else [said]
        if _answers(row, blocks):
            last = None
        if row.get("role") != "user":
            continue
        for group in _groups(blocks, whole=where == "input"):
            last = (i, group)
            if any((own := _words(blocks[n])) and unsent(own) for n in group):
                found.append(last)
    gone: dict[int, set[int]] = {}
    for i, group in found:
        if (i, group) != last:
            gone.setdefault(i, set()).update(group)
    for i in sorted(gone, reverse=True):
        said = rows[i].get(key)
        left = [b for n, b in enumerate(said) if n not in gone[i]] if isinstance(said, list) else []
        if left:
            rows[i][key] = left
        else:
            del rows[i]
    return bool(gone)


class Unsent:
    """The messages of each person that did not go."""

    def __init__(self, svc: Any) -> None:
        """Hold the services."""
        self.svc = svc
        self._lock = asyncio.Lock()
        self._went: TtlCache[str, bool] = TtlCache(10_000, typed.HEARD_SECONDS)

    @staticmethod
    def _key(key_id: str) -> str:
        return f"gateway.unsent:{key_id}"

    def _name(self, key_id: str, talk: str, text: str) -> str:
        said = hashlib.sha256(text.strip().encode("utf-8", "surrogatepass")).hexdigest()
        return self.svc.guard.keyed("gateway-unsent", key_id, talk, said)[:32]

    async def _every(self, key_id: str) -> dict[str, int]:
        raw = await self.svc.shared.get(self._key(key_id))
        if raw is not None:
            return json.loads(raw)
        held = await self.svc.store.console_settings.get(self._key(key_id)) or {}
        await self.svc.shared.set(self._key(key_id), json.dumps(held), SHARED_SECONDS)
        return held

    async def out_of(self, key_id: str, talk: str, body: dict[str, Any]) -> bool:
        """Take out of a request the messages of its conversation that did not go.

        Args:
            key_id: The person's gateway key.
            talk: The conversation (``typed.conversation``).
            body: The request, changed in place.

        Returns:
            Whether it changed.
        """
        held = await self._every(key_id)
        if not held:
            return False
        return take_out(body, lambda text: self._name(key_id, talk, text) in held)

    def went(self, key_id: str, talk: str, text: str) -> bool:
        """Whether a message of a conversation was already sent, though nobody answered it.

        Args:
            key_id: The person's gateway key.
            talk: The conversation.
            text: What the person wrote.

        Returns:
            True when it was, since this service started.
        """
        return self._went.get(self._name(key_id, talk, text)) is True

    async def ended(self, key_id: str, talk: str, parts: Iterable[str], *, went: bool) -> None:
        """Remember how a message ended.

        Args:
            key_id: The person's gateway key.
            talk: Its conversation (``typed.conversation``).
            parts: The texts the person wrote in the request, the message's last.
            went: It was sent. Else it did not go, nor did those before it that were never sent.
        """
        names = [self._name(key_id, talk, p) for p in parts if not _FRAME.fullmatch(p)]
        if not names:
            return
        if went:
            for name in names:
                self._went.set(name, True)
        else:
            names = [*(n for n in names[:-1] if not self._went.get(n)), names[-1]]
            self._went.pop(names[-1])
        async with self._lock:
            held = await self._every(key_id)
            left = {k: v for k, v in held.items() if k not in names}
            if not went:
                left |= dict.fromkeys(names, int(time.time()))
            elif left == held:
                return
            left = dict(list(left.items())[-KEEP:])
            await self.svc.store.console_settings.put(self._key(key_id), left, "gateway")
            await self.svc.shared.set(self._key(key_id), json.dumps(left), SHARED_SECONDS)

    async def forget(self, key_id: str) -> None:
        """Forget all of a person's messages (their key is revoked)."""
        await self.svc.store.console_settings.delete(self._key(key_id))
        await self.svc.shared.delete(self._key(key_id))
