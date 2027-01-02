"""The messages that did not go, taken out of what a coding tool sends later.

A coding tool sends the whole conversation every time, with the messages its person cancelled, or
that a control stopped: they would be asked about again at every new message, and go with it. On a
person's own computer the gateway takes them out. What is remembered is a keyed digest of the
message and its conversation, never its words.

Between two answers a tool may send several messages, and some put them in one (Claude Code, Gemini
CLI), so a message is recognised by where it ends: by all the person had sent since the last answer,
up to there. What follows the last known end is the message that was answered, or the one being sent
now, and it always stays whole, also when it repeats one that did not go: the person is trying
again.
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
_ROWS = {"messages": "content", "contents": "parts", "input": "content"}
"""Where each format keeps the conversation, and a message its parts."""
_ATTACHED = re.compile(r"\s*<system-reminder>\s*(?:Called the|Result of calling the) \w+ tool")
"""How Claude Code writes, beside a message, a file named in it."""
_FILE = re.compile(
    r"\s*(?:Called the \w+ tool|Result of calling|--- Content from referenced|\[Image: source)"
)
"""How OpenCode and Gemini CLI begin a file, in the message that names it; and Claude Code the
place of a picture."""
_WHOLE = ("completions", "responses")
"""Where every message has a row of its own."""
_NAMES_FILE = re.compile(r"(?:^|\s)@\S")
_CALLS = {"tool_result", "functionResponse", "function_response"}


def _text(block: Any) -> str | None:
    text = block.get("text") if isinstance(block, dict) else block
    return text if isinstance(text, str) else None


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


@dataclass(frozen=True)
class Part:
    """Something the person sent: a text, or a picture."""

    row: int
    block: int
    text: str
    """Their words; empty for a picture."""
    ends: str
    """A digest of all they sent since the last answer, up to here, and of which answer it was."""
    after: str = ""
    """The same with the words of that answer: a tool that shortens the conversation keeps them."""


def _part(block: Any) -> tuple[str, bytes]:
    """The words of a part, and what tells it from the others.

    Returns:
        Both; a tool's own marks on a part (``cache_control``) change place and do not count.
    """
    if (text := _text(block)) is not None:
        own = typed.own_part(text)
        return own, own.encode("utf-8", "surrogatepass")
    if isinstance(block, dict):
        block = {k: v for k, v in block.items() if k != "cache_control"}
    return "", json.dumps(block, sort_keys=True, default=str).encode("utf-8", "surrogatepass")


def groups(body: dict[str, Any]) -> list[list[Part]]:
    """What the person sent, by the answer it came before.

    Args:
        body: The request.

    Returns:
        The parts between two answers, the last ones last.
    """
    out: list[list[Part]] = [[]]
    seen, answer = hashlib.sha256(), ""
    for i, blocks, row in _rows(body):
        if _answers(row, blocks) and out[-1]:
            out.append([])
        if row.get("role") != "user":
            if said := "\n".join(t for b in blocks if (t := _text(b)) and t.strip()):
                answer = hashlib.sha256(said.encode("utf-8", "surrogatepass")).hexdigest()
            continue
        for n, block in enumerate(blocks):
            if block is None or _added(block):
                continue
            if not out[-1]:
                seen = hashlib.sha256(str(len(out)).encode())
                parts = hashlib.sha256()
            text, told = _part(block)
            seen.update(hashlib.sha256(told).digest())
            parts.update(hashlib.sha256(told).digest())
            after = f"{answer}:{parts.hexdigest()}" if answer else ""
            out[-1].append(Part(i, n, text, seen.hexdigest(), after))
    return [x for x in out if x]


def _may_end(parts: list[Part], n: int, how: str) -> bool:
    """Whether a message can end here, with another after it.

    Returns:
        False inside one: before the file it names, when no words follow, in a row of its own.
    """
    after = parts[n + 1 :]
    if not after or _FILE.match(after[0].text):
        return False
    if how in _WHOLE and after[0].row == parts[n].row:
        return False
    return any(p.text and not _FILE.match(p.text) for p in after)


def _start(last: list[Part], begins: Callable[[str], bool]) -> int:
    """Where the message a request is sent for begins, among what nobody answered.

    Returns:
        The index of its first part: its row's, or later in a row that holds several messages.
    """
    start = next(n for n, p in enumerate(last) if p.row == last[-1].row)
    sure = [n for n, p in enumerate(last) if n >= start and p.text and begins(p.text)]
    if sure:
        start = sure[0]
        while start and not last[start - 1].text and last[start - 1].row == last[start].row:
            start -= 1  # a picture before its words
    return start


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
    after: str = ""
    """The same, for when the tool has shortened the conversation."""
    before: str = ""
    """What came before it, where Evokai did not see it go: it is not part of the message."""
    files: tuple[str, ...] = ()
    """The same for the files the tool put beside it."""
    decided: frozenset[str] = field(default_factory=frozenset)
    """The texts of the messages before it that were sent, and nobody answered yet: the person
    already decided about them."""


class Unsent:
    """The messages of each person that did not go."""

    def __init__(self, svc: Any) -> None:
        """Hold the services."""
        self.svc = svc
        self._lock = asyncio.Lock()

    @staticmethod
    def _key(key_id: str) -> str:
        return f"gateway.unsent:{key_id}"

    def _name(self, key_id: str, talk: str, what: str) -> str:
        return self.svc.guard.keyed("gateway-unsent", key_id, talk, what)[:32]

    async def _every(self, key_id: str) -> dict[str, dict[str, int]]:
        """What is remembered of a person's messages.

        Returns:
            ``unsent``, ``sent`` and ``before``: name to when.
        """
        raw = await self.svc.shared.get(self._key(key_id))
        if raw is None:
            raw = json.dumps(await self.svc.store.console_settings.get(self._key(key_id)) or {})
            await self.svc.shared.set(self._key(key_id), raw, SHARED_SECONDS)
        held = json.loads(raw)
        return {k: held.get(k) or {} for k in ("unsent", "sent", "before")}

    async def out_of(
        self,
        key_id: str,
        talk: str,
        body: dict[str, Any],
        how: str,
        begins: Callable[[str], bool] = lambda _: False,
    ) -> Turn:
        """Take out of a request the messages of its conversation that did not go.

        Args:
            key_id: The person's gateway key.
            talk: The conversation (``typed.conversation``).
            body: The request, changed in place.
            how: Its format, one of :data:`FORMATS`.
            begins: Whether a message surely begins with a text, where a row holds several.

        Returns:
            The message it is sent for.
        """
        held = await self._every(key_id)
        found = groups(body)
        if not found:
            return Turn()
        gone: dict[int, set[int]] = {}
        decided: set[str] = set()
        last: list[Part] = []
        for parts in found:
            last, decided = [], set()
            for n, part in enumerate(parts):
                last.append(part)
                if not _may_end(parts, n, how):
                    continue
                name = self._name(key_id, talk, part.ends)
                after = self._name(key_id, "", part.after) if part.after else ""
                if name in held["sent"]:
                    decided.update(x.text for x in last)
                elif name in held["unsent"] or after in held["unsent"]:
                    for x in last:
                        gone.setdefault(x.row, set()).add(x.block)
                elif name not in held["before"]:
                    continue
                last = []
        files = []
        # A message that names a file may be the one it is there for.
        again = any(_NAMES_FILE.search(x.text) for x in last)
        for i, n, text in _attached(body):
            told = hashlib.sha256(text.strip().encode("utf-8", "surrogatepass")).hexdigest()
            file = self._name(key_id, talk, f"file:{told}")
            if file in held["unsent"] and not again:
                gone.setdefault(i, set()).add(n)
            elif i >= found[-1][0].row:
                files.append(file)
        if gone:
            _remove(body, gone)
        start = _start(last, begins)
        return Turn(
            changed=bool(gone),
            last=self._name(key_id, talk, last[-1].ends),
            after=self._name(key_id, "", last[-1].after) if last[-1].after else "",
            before=self._name(key_id, talk, last[start - 1].ends) if start else "",
            files=tuple(files),
            decided=frozenset(decided - {"", *(x.text for x in last)}),
        )

    async def ended(self, key_id: str, turn: Turn, *, went: bool) -> None:
        """Remember how a message ended.

        Args:
            key_id: The person's gateway key.
            turn: What :meth:`out_of` said of it.
            went: It was sent. Else it did not go, nor did what came before it that was never sent.
        """
        if not turn.last:
            return
        async with self._lock:
            held = await self._every(key_id)
            unsent, sent, before = held["unsent"], held["sent"], held["before"]
            now = dict.fromkeys((*turn.files, turn.last), int(time.time()))
            if went:
                if all(n in sent and n not in unsent for n in now):
                    return
                unsent = {n: at for n, at in unsent.items() if n not in now and n != turn.after}
                sent = {n: at for n, at in sent.items() if n not in now} | now
            else:
                now = {n: at for n, at in now.items() if n not in sent or n == turn.last}
                if turn.after:
                    now[turn.after] = now[turn.last]
                if turn.before:
                    before = {**before, turn.before: now[turn.last]}
                sent = {n: at for n, at in sent.items() if n != turn.last}
                unsent = {n: at for n, at in unsent.items() if n not in now} | now
            held = {
                "unsent": dict(list(unsent.items())[-KEEP:]),
                "sent": dict(list(sent.items())[-KEEP_SENT:]),
                "before": dict(list(before.items())[-KEEP_SENT:]),
            }
            await self.svc.store.console_settings.put(self._key(key_id), held, "gateway")
            await self.svc.shared.set(self._key(key_id), json.dumps(held), SHARED_SECONDS)

    async def forget(self, key_id: str) -> None:
        """Forget all of a person's messages (their key is revoked)."""
        await self.svc.store.console_settings.delete(self._key(key_id))
        await self.svc.shared.delete(self._key(key_id))
