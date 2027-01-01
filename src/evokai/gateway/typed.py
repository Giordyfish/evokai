"""Which part of a request is the person's own message.

Evokai asks before it hides something (``evokai.gateway.force``), and about a blocked tool, only
when the person has just written: never for the steps of a tool, its results, the files and notes it
adds, a title it asks for, or a token count. Before hiding it also has to know that nobody else
wrote it: an agent's prompt to another agent looks the same (:meth:`Typed.own`).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time
from collections.abc import Iterable
from typing import Any

from evokai.core.util import TtlCache
from evokai.gateway import checks
from evokai.gateway.masking import content_strings

AGENTS = ("claude_code", "codex", "opencode", "gemini_cli", "vibe")
"""The tools that work by themselves: a request of theirs without tools (a title, a summary, a page
they read) is not the person's message."""
CHATS = ("claude", "chatgpt", "gemini", "m365_copilot", "le_chat", "grok")
"""Where every new message is the person's."""
_NOTE, _NOTE_END = "<system-reminder>", "</system-reminder>"
_TAG = re.compile(r"<([a-z]+(?:[-_][a-z]+)+)>")
"""How a tool wraps a text of its own: where the person is, what a command printed."""
_ADDED = (
    "# AGENTS.md instructions",
    "[Request interrupted by user",
    "<skill>",  # Codex: the skill a message names, after it
    # What is left of a long conversation: Claude Code's words, and Codex's.
    "This session is being continued from a previous conversation",
    "Another language model started to solve this problem",
)
HEARD_SECONDS = 6 * 3600
MUTE_SECONDS = 900
"""How long a Claude Code session that does not say what the person writes is remembered."""
WAITING_SECONDS = 120
"""How long a message sent waits for its answer, and one cancelled is not sent in a title."""


def words(
    body: dict[str, Any], view: dict[str, Any], kind: str, tool: str, text: str | None
) -> list[str]:
    """What the person wrote in a request, without what their tool added.

    Args:
        body: The request.
        view: The same with its ``messages`` (``gemini.as_messages`` of a Gemini one).
        kind: Its format (``masking.FORMATS``).
        tool: The tool it comes from.
        text: The new text, when a proxy's adapter read it.

    Returns:
        Its texts; none when the request is a step of the tool, or something it asks for itself.
    """
    return [own for p in _new(body, view, kind, tool, text) if (own := own_part(p))]


def notes(
    body: dict[str, Any], view: dict[str, Any], kind: str, tool: str, text: str | None
) -> list[str]:
    """What the tool put beside the person's message: its memory, the files they named.

    Args:
        body: As in :func:`words`.
        view: The same.
        kind: The same.
        tool: The same.
        text: The same.

    Returns:
        Its texts, whole; none where :func:`words` has none. A tool's results are not among them.
    """
    return [p for p in _new(body, view, kind, tool, text) if own_part(p) != p.strip()]


def _new(
    body: dict[str, Any], view: dict[str, Any], kind: str, tool: str, text: str | None
) -> list[str]:
    if checks.structured(body) or (tool in AGENTS and not _has_tools(body)):
        return []
    said: list[Any] = []
    if kind in ("anthropic", "gemini", "completions"):
        for m in checks._new_messages(view.get("messages"), ("user", "tool")):
            content = m.get("content")
            if m.get("role") == "tool":
                said = []  # what the person writes comes after a tool's result
            elif m.get("role") == "user":
                for block in content if isinstance(content, list) else [content]:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        said = []
                    else:
                        said.append(block if isinstance(block, str) else [block])
    elif kind == "responses" and isinstance(view.get("input"), list):
        items = view["input"]
        start, last = checks._new_range(items)
        for item in items[start : last + 1]:
            if isinstance(item, dict) and str(item.get("type")).endswith("_output"):
                said = []
            elif isinstance(item, dict) and item.get("role") == "user":
                said.append(item.get("content"))
    else:
        said = [text or str(view.get("input") or "")]
    return [s for c in said for s in ([c] if isinstance(c, str) else content_strings(c)[0])]


def _has_tools(body: dict[str, Any]) -> bool:
    items = body.get("input")
    return bool(body.get("tools")) or (
        isinstance(items, list)
        and any(isinstance(i, dict) and i.get("type") == "additional_tools" for i in items)
    )


def own_part(part: str) -> str:
    """What the person wrote in a text, without what their tool added to it.

    Returns:
        It; empty when all of it is the tool's.
    """
    first, *rest = part.split(_NOTE)
    part = (first + "".join(r.partition(_NOTE_END)[2] for r in rest)).strip()
    tag = _TAG.match(part)
    if part.startswith(_ADDED) or (tag and part.endswith(f"</{tag[1]}>")):
        return ""
    return part


def _of_the_person(body: dict[str, Any]) -> bool:
    """Whether Codex says that a request is a turn of the conversation its person writes in.

    Returns:
        False for another agent's, and when it does not say.
    """
    said = body.get("client_metadata")
    try:
        turn = json.loads(said["x-codex-turn-metadata"]) if isinstance(said, dict) else None
    except (KeyError, TypeError, ValueError):
        return False
    return (
        isinstance(turn, dict)
        and turn.get("thread_source") == "user"
        and turn.get("agent_name") in (None, "/root")
        and turn.get("request_kind") in (None, "turn")
    )


def _session_of(body: dict[str, Any]) -> str:
    said = body.get("metadata")
    session = said.get("user_id") if isinstance(said, dict) else None
    return session if isinstance(session, str) else ""


def place(body: dict[str, Any]) -> str:
    """What a request says of the conversation it belongs to: Claude Code's session, Codex's thread.

    Returns:
        It, or an empty text.
    """
    said = body.get("client_metadata")
    try:
        turn = json.loads(said["x-codex-turn-metadata"]) if isinstance(said, dict) else None
    except (KeyError, TypeError, ValueError):
        turn = None
    names = ("session_id", "thread_id", "turn_id")
    thread = [str(turn.get(k) or "") for k in names] if isinstance(turn, dict) else []
    return "|".join([_session_of(body), str(body.get("prompt_cache_key") or ""), *thread])


def named(body: dict[str, Any]) -> str:
    """The conversation as its tool names it, the same for the titles it asks for.

    Returns:
        It; empty for a tool that says nothing.
    """
    said = body.get("client_metadata")
    try:
        turn = json.loads(said["x-codex-turn-metadata"]) if isinstance(said, dict) else None
    except (KeyError, TypeError, ValueError):
        turn = None
    thread = turn.get("thread_id") if isinstance(turn, dict) else ""
    return _session_of(body) or str(body.get("prompt_cache_key") or thread or "")


def conversation(body: dict[str, Any]) -> str:
    """What tells a request's conversation from the person's others, the same at every message.

    Returns:
        What the tool says of it, or its first message for a tool that says nothing.
    """
    if told := named(body):
        return told
    rows = body.get("messages") or body.get("contents") or body.get("input")
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, dict) and row.get("role") == "user":
            said = row.get("content") or row.get("parts")
            texts = [said] if isinstance(said, str) else content_strings(said)[0]
            # Not the tool's own words: they are the same everywhere, and change place.
            if first := next((own for t in texts if (own := own_part(t))), ""):
                return hashlib.sha256(first.encode("utf-8", "surrogatepass")).hexdigest()
    return ""


def _digest(key_id: str, text: str) -> str:
    said = hashlib.sha256(text.strip().encode("utf-8", "surrogatepass")).hexdigest()
    return f"{key_id}:{said}"


def _written(parts: Iterable[str]) -> tuple[str, ...]:
    return tuple(said for p in parts if (said := p.strip()))


class Typed:
    """What each person typed, and what they answered about it (in this process, for a while)."""

    def __init__(self) -> None:
        """Nobody has typed yet."""
        self._heard: TtlCache[str, bool] = TtlCache(10_000, HEARD_SECONDS)
        self._waiting: TtlCache[str, bool] = TtlCache(10_000, WAITING_SECONDS)
        self._cancelled: TtlCache[str, tuple[tuple[str, ...], ...]] = TtlCache(
            1000, WAITING_SECONDS
        )
        self._begun: TtlCache[str, bool] = TtlCache(10_000, HEARD_SECONDS)
        self._talks: TtlCache[str, dict[str, bool]] = TtlCache(1000, HEARD_SECONDS)
        """The values asked about in a conversation, by placeholder: whether they go in clear."""
        self._speaks: TtlCache[str, bool] = TtlCache(1000, HEARD_SECONDS)
        self._mute: dict[tuple[str, str], float] = {}
        self._open: dict[tuple[str, tuple[str, ...]], tuple[float, asyncio.Event]] = {}

    def begins(self, key_id: str, message: str) -> bool:
        """Whether a message is seen for the first time, and not in a retry or a later step.

        Args:
            key_id: The person's key.
            message: What tells it from the others (``checks.turn_of``).

        Returns:
            True once for each.
        """
        key = _digest(key_id, message)
        if self._begun.get(key):
            return False
        self._begun.set(key, True)
        return True

    def decided(self, key_id: str, talk: str) -> dict[str, bool]:
        """What the person was asked about in a conversation, which goes on as they chose.

        Args:
            key_id: The person's key.
            talk: The conversation (:func:`conversation`).

        Returns:
            Placeholder to whether it goes in clear.
        """
        key = _digest(key_id, talk)
        held = self._talks.get(key) if talk else None
        if held:
            self._talks.set(key, held)
        return held or {}

    def decide(self, key_id: str, talk: str, said: dict[str, bool]) -> None:
        """Remember it, over what was said before."""
        if talk and said:
            self._talks.set(_digest(key_id, talk), {**self.decided(key_id, talk), **said})

    def take_back(self, key_id: str, name: str) -> None:
        """The person hides again a value they had sent: in the open conversations too.

        Args:
            key_id: The person's key.
            name: Its placeholder.
        """
        for key in self._talks.keys():
            held = self._talks.get(key) if key.startswith(f"{key_id}:") else None
            if held and held.get(name):
                self._talks.set(key, {**held, name: False})

    def note(self, key_id: str, text: str) -> None:
        """Remember a message Claude Code's component says the person is about to send."""
        self._heard.set(_digest(key_id, text), True)

    def begins_with(self, key_id: str, tool: str, text: str) -> bool:
        """Whether a message of Claude Code surely begins with this text.

        Args:
            key_id: The person's key.
            tool: The tool.
            text: One of the texts it put in one message.

        Returns:
            True for what its component said the person was sending, and for a command.
        """
        return tool == "claude_code" and (
            text.startswith("<command-") or self._heard.get(_digest(key_id, text)) is True
        )

    def own(self, key_id: str, tool: str, body: dict[str, Any], parts: list[str]) -> list[str]:
        """The texts that surely are the person's, and not what an agent wrote to another.

        Args:
            key_id: The person's key.
            tool: The tool.
            body: The request.
            parts: :func:`words` of it.

        Returns:
            Them; none where nothing tells the two apart.
        """
        if tool == "claude_code":
            heard = [p for p in parts if self._heard.get(_digest(key_id, p))]
            if parts and not parts[0].startswith("<command-"):
                self._session(key_id, body, speaks=bool(heard))
            return heard
        if tool == "codex":
            return parts if _of_the_person(body) else []
        return parts if tool in CHATS else []

    def cannot_tell(self, key_id: str, tool: str, body: dict[str, Any]) -> bool:
        """Whether nothing tells the person's message from an agent's in this request.

        Args:
            key_id: The person's key.
            tool: The tool.
            body: The request.

        Returns:
            True for the tools that say nothing, and for a Claude Code session without the
            component.
        """
        if tool == "claude_code":
            session = _session_of(body)
            return not session or not self._speaks.get(_digest(key_id, session))
        return tool != "codex"

    def _session(self, key_id: str, body: dict[str, Any], *, speaks: bool) -> None:
        """Whether a Claude Code session has the component that says what the person writes."""
        session = _session_of(body)
        if not session:
            return
        key = _digest(key_id, session)
        if speaks:
            self._speaks.set(key, True)
            self._mute.pop((key_id, key), None)
        elif not self._speaks.get(key):
            now = time.monotonic()
            self._mute = {k: at for k, at in self._mute.items() if at > now - MUTE_SECONDS}
            self._mute[key_id, key] = now

    def mute(self, key_id: str) -> bool:
        """Whether a Claude Code session in use cannot make the window open.

        Args:
            key_id: The person's key.

        Returns:
            True for one opened before Evokai added its component, and for ``claude -p``.
        """
        now = time.monotonic()
        return any(k == key_id and at > now - MUTE_SECONDS for (k, _), at in self._mute.items())

    def waits(self, key_id: str, text: str, *, now: bool) -> bool:
        """Whether a message waits for the person's answer.

        Args:
            key_id: The person's key.
            text: The message.
            now: It is about to be sent.

        Returns:
            True for a moment after it was sent, or until it goes.
        """
        key = _digest(key_id, text)
        if now:
            self._waiting.set(key, True)
            self.asking(key_id, [text])
        return self._waiting.get(key) is True or any(
            of == key_id and text.strip() in said and at == math.inf
            for (of, said), (at, _) in self._open.items()
        )

    def asking(self, key_id: str, parts: Iterable[str], *, held: bool = False) -> None:
        """The person is about to be asked about a message.

        Args:
            key_id: The person's key.
            parts: Its texts.
            held: The question is there: it is open until ``answered``, however long that takes.
        """
        now = time.monotonic()
        for k in [k for k, (at, _) in self._open.items() if at < now - WAITING_SECONDS]:
            self._open.pop(k)[1].set()
        if not (said := _written(parts)):
            return  # a file, not a message
        key = (key_id, said)
        _, event = self._open.get(key) or (now, asyncio.Event())
        self._open[key] = (math.inf if held else now, event)

    def answered(self, key_id: str, parts: Iterable[str], *, cancelled: bool) -> None:
        """A message waits no more.

        Args:
            key_id: The person's key.
            parts: Its texts.
            cancelled: The person chose not to send it.
        """
        if not (said := _written(parts)):
            return  # no words to look for: they would be found in every text
        if cancelled:
            before = self._cancelled.get(key_id) or ()
            self._cancelled.set(key_id, (*before[-4:], said))
        else:
            for p in said:
                self._waiting.pop(_digest(key_id, p))
        for key in [k for k in self._open if k[0] == key_id and set(k[1]) <= set(said)]:
            self._open.pop(key)[1].set()

    async def cancelled(self, key_id: str, text: str, by: float) -> bool:
        """Whether what a tool sends by itself repeats a message the person did not send.

        While they are asked about that message, this waits for the answer.

        Args:
            key_id: The person's key.
            text: A title request, a summary, a token count.
            by: Until when it can wait for a question to open (``time.monotonic``).

        Returns:
            True when it must not go.
        """
        for (key, said), (_, event) in list(self._open.items()):
            if key == key_id and all(p in text for p in said):
                try:
                    await asyncio.wait_for(event.wait(), max(0.0, by - time.monotonic()))
                except TimeoutError:
                    if self._open.get((key, said), (0.0,))[0] != math.inf:
                        return False
                    await event.wait()  # the person is still looking at the question
        return any(all(p in text for p in said) for said in self._cancelled.get(key_id) or ())
