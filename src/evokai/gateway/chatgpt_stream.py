"""How chatgpt.com sends an answer: patches in a stream, on a WebSocket, or a guest's lines.

Read on 2026-12-31 in the scripts the site serves to anybody and, for a visitor without an account,
in an answer recorded from the site. What a signed-in answer looks like was not recorded.

- **Patches** (:class:`ChatGPTEvents`). ``event: delta`` with ``c`` (channel), ``p`` (path), ``o``
  (operation) and ``v`` (value). What a patch leaves out is what the one before it said, and the
  app counts the events to resume an answer cut half way: one event in is one event out.
- **On a WebSocket** (:class:`Turns`). The request's own answer may end with ``stream_handoff``:
  the app then reads the answer again, from its start, from ``ws.chatgpt.com``. It may also be told
  on the WebSocket first, and then ignores the request's answer altogether. So the values and the
  notice are needed on both.
- **A visitor's lines** (:class:`GuestLines`). One JSON object for each line, with the whole text so
  far.

A shape nobody knows passes as it came. ``ChatGPTEvents.shape`` says what was seen, in the site's
own words for its fields and never the text, so that a notice that found no place can be explained.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from evokai.gateway.masking import (
    Channels,
    Restore,
    Transform,
    _event_end,
    _sse,
    _sse_data,
    restore_any,
)

KEPT = 3600
"""Seconds a notice waits for its answer on the WebSocket: a long reasoning comes late."""
MAX_TURNS = 50
MAX_ITEMS = 20_000
MAX_LINE = 8 * 1024 * 1024
SHAPES = 24

_PART = re.compile(r"^/message/content/(?:parts/\d+(?:/text)?|text)$")
_WORD = re.compile(r"^[a-z][a-z_]{0,39}$")
_TEXT = ("text", "multimodal_text")


def _word(name: Any) -> str:
    """A name of the site's own format, or ``?`` for anything that could be somebody's text.

    Returns:
        The name.
    """
    return name if isinstance(name, str) and _WORD.match(name) else "?"


def _where(path: str) -> str:
    return "/".join("N" if s.isdigit() else _word(s) if s else "" for s in path.split("/"))


def _cut(text: str, n: int) -> str:
    """The first ``n`` characters as JavaScript counts them.

    Returns:
        The text.
    """
    raw = text.encode("utf-16-le", "surrogatepass")[: 2 * n]
    return raw.decode("utf-16-le", "ignore")


class _Message:
    """The message a channel is writing."""

    def __init__(self, *, spoken: bool) -> None:
        self.spoken = spoken
        """Whether it is the answer a person reads."""
        self.mark = ""
        self.at = ""
        """The path of the text that carries the mark."""


class ChatGPTEvents:
    """ChatGPT's stream: patches to a message, or (older) the whole text so far."""

    def __init__(self, r: Restore, *, resumed: bool = False) -> None:
        """Start an answer.

        Args:
            r: What it needs.
            resumed: It may begin half way: the notice waits for a message whose start is seen.
        """
        self.r = r
        self.resumed = resumed
        self.carried = False
        """Whether the notice was written in it."""
        self.handed = False
        """Whether the site said that the answer goes on elsewhere."""
        self.conversation = ""
        self.shape: dict[str, None] = {}
        self.follow = False
        """Whether the notice can go with an answer handed to the WebSocket (:class:`Turns`)."""
        self.starts = 0
        self._older = ""
        self._begin()

    def _begin(self) -> None:
        self.starts += 1
        self.ch = Channels(self.r.values, self.r.said)
        # Channel, operation and path a patch takes from the one before: as received, as sent.
        self._last: tuple[int, str, str] = (0, "add", "")
        self._sent = self._last
        self._messages: dict[int, _Message] = {}
        self._raw: dict[tuple[int, str], str] = {}
        self._open: dict[int, str] = {}

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One event.

        Returns:
            What goes out for it.
        """
        if name == "delta_encoding":
            self._begin()  # an answer read again from its start
            return raw
        if not isinstance(payload, dict):
            # ``[DONE]``: what is still held goes out before the end.
            return self.left(name) + raw if b"[DONE]" in raw else raw
        self._learn(payload)
        if isinstance(payload.get("message"), dict):
            # The older stream: every event has the whole text so far.
            self._note("whole", payload["message"])
            new = restore_any(payload, self.r.values)
            message = _Message(spoken=True)
            message.mark = self._older
            self._opening(new["message"], message)
            self._older = message.mark
            return _sse(name, new)
        if "v" not in payload:
            self._note(f"type {_word(payload.get('type'))}")
            return raw
        new = self._delta(payload)
        return raw if new == payload else _sse(name, new)

    def left(self, name: str | None = "delta") -> bytes:
        """What is still held back when nothing more comes.

        Returns:
            Events of its own (nothing when no text ends with the start of a placeholder).
        """
        out = b""
        for channel in list(self._open):
            for item in self._tail(channel):
                out += _sse(name or "delta", {**item, "c": channel})
                self._sent = (channel, item["o"], item["p"])
        return out

    def _learn(self, payload: dict[str, Any]) -> None:
        value = payload.get("v")
        for holder in (payload, value):
            if isinstance(holder, dict) and isinstance(holder.get("conversation_id"), str):
                self.conversation = holder["conversation_id"]
        if payload.get("type") == "stream_handoff":
            self.handed = True
            if self.follow:
                self.r.notice_used = True  # it goes with the answer: owed to no other

    def _note(self, what: str, message: dict[str, Any] | None = None) -> None:
        if message is not None:
            content = message.get("content")
            kind = content.get("content_type", "text") if isinstance(content, dict) else None
            role = (message.get("author") or {}).get("role")
            to = "all" if message.get("recipient", "all") == "all" else "other"
            what += f" {_word(role)}/{_word(kind)}/{to}"
            if message.get("channel"):
                what += f"/{_word(message['channel'])}"
        if len(self.shape) < SHAPES:
            self.shape[what] = None

    # Patches

    def _delta(self, payload: dict[str, Any]) -> dict[str, Any]:
        """One patch, with the values back.

        Returns:
            The patch the app gets (it may carry the end of another text too).
        """
        before = self._last
        channel = payload.get("c", before[0])
        op, path = payload.get("o", before[1]), payload.get("p", before[2])
        if not (isinstance(channel, int) and isinstance(op, str) and isinstance(path, str)):
            return payload
        self._last = (channel, op, path)
        value = payload["v"]
        if op == "patch" and isinstance(value, list):
            items: list[Any] = []
            for one in value:
                items += self._item(channel, path, one) if isinstance(one, dict) else [one]
            new = {**payload, "v": items}
            if self._sent != before:
                new |= {"p": path, "o": op}
        else:
            items = self._one(channel, op, path, value)
            if len(items) > 1:
                new = {"p": "", "o": "patch", "v": items}
                op, path = "patch", ""
            else:
                new = {**payload, "v": items[0]["v"]}
                if items[0]["o"] != op or self._sent != before:
                    op = items[0]["o"]
                    new |= {"p": path, "o": op}
        if channel != self._sent[0]:
            new["c"] = channel
        self._sent = (channel, op, path)
        return new

    def _item(self, channel: int, base: str, one: dict[str, Any]) -> list[dict[str, Any]]:
        """A patch inside a list: it says its path and operation itself.

        Returns:
            The patches in its place.
        """
        op, path = one.get("o"), one.get("p")
        if not isinstance(path, str) or "v" not in one:
            return [one]
        *more, last = self._one(channel, op if isinstance(op, str) else "", base + path, one["v"])
        for item in more:
            item["p"] = item["p"].removeprefix(base)
        new = {**one, "v": last["v"]}
        if last["o"] != op and isinstance(op, str):
            new["o"] = last["o"]
        return [*more, new]

    def _tail(self, channel: int) -> list[dict[str, Any]]:
        path = self._open.pop(channel, "")
        text = self.ch.flush((channel, path)) if path else ""
        return [{"p": path, "o": "append", "v": text}] if text else []

    def _one(self, channel: int, op: str, path: str, value: Any) -> list[dict[str, Any]]:
        """One operation on one place.

        Returns:
            What goes out: the end of the text before it, if any was held, then itself.
        """
        self._note(f"{_word(op)} {_where(path)} {type(value).__name__}")
        out = self._tail(channel) if self._open.get(channel, path) != path else []
        key = (channel, path)
        message = self._messages.setdefault(channel, _Message(spoken=not self.resumed))
        text = _PART.match(path) is not None
        if op == "append" and isinstance(value, str):
            self._raw[key] = self._raw.get(key, "") + value if text else ""
            value = self.ch.push(key, value, said=text)
            self._open[channel] = path
            if text and value and not message.mark and (mark := self._mark(message)):
                message.at = path
                value = mark + value
        elif text and op in ("add", "replace") and isinstance(value, str):
            self.ch.flush(key)
            self._raw[key] = value
            value = self._whole(message, path, value)
        elif text and op == "truncate" and isinstance(value, int) and key in self._raw:
            # Its length is that of the text without the values and the notice.
            self.ch.flush(key)
            self._raw[key] = _cut(self._raw[key], value)
            op, value = "replace", self._whole(message, path, self._raw[key])
        elif isinstance(value, dict | list | str):
            value = restore_any(value, self.r.values)
            self._object(channel, path, value, message)
        out.append({"p": path, "o": op, "v": value})
        return out

    def _whole(self, message: _Message, path: str, text: str) -> str:
        """A text given whole.

        Returns:
            It, with the values and the mark it has to carry.
        """
        text = self.r.text(text)
        if text and not message.mark and self._mark(message):
            message.at = path
        return message.mark + text if message.at == path else text

    def _object(self, channel: int, path: str, value: Any, message: _Message) -> None:
        """A message, or a part of one, given whole: the notice opens the answer's text."""
        if path == "" and isinstance(value, dict) and isinstance(value.get("message"), dict):
            value, path = value["message"], "/message"
        if path == "/message" and isinstance(value, dict):
            self._messages[channel] = message = _Message(spoken=True)
            for key in [k for k in self._raw if k[0] == channel]:
                del self._raw[key]
            self._note("message", value)
            self._opening(value, message, channel)
        elif path == "/message/content" and isinstance(value, dict):
            self._parts(value.get("parts"), message, channel)
        elif path == "/message/content/parts":
            self._parts(value, message, channel)
        elif path == "/message/recipient":
            message.spoken = message.spoken and value == "all"

    def _mark(self, message: _Message) -> str:
        if message.spoken and not message.mark:
            message.mark = self.r.take_notice()
            self.carried = self.carried or bool(message.mark)
        return message.mark

    def _opening(self, said: dict[str, Any], message: _Message, channel: int = 0) -> None:
        """A message begins: is it what a person reads, and has it a text already."""
        content = said.get("content")
        content = content if isinstance(content, dict) else {}
        meta = said.get("metadata")
        hidden = isinstance(meta, dict) and meta.get("is_visually_hidden_from_conversation")
        message.spoken = (
            (said.get("author") or {}).get("role", "assistant") == "assistant"
            and said.get("recipient", "all") == "all"
            and (said.get("channel") or "final") == "final"
            and content.get("content_type", "text") in _TEXT
            and not hidden
        )
        self._parts(content.get("parts"), message, channel)

    def _parts(self, parts: Any, message: _Message, channel: int) -> None:
        for i, part in enumerate(parts if isinstance(parts, list) else []):
            if not isinstance(part, str):
                continue
            path = f"/message/content/parts/{i}"
            self._raw[channel, path] = part
            if part and message.spoken and message.at in ("", path) and self._mark(message):
                message.at = path
                parts[i] = message.mark + part


# The WebSocket


class _Due:
    """A notice whose answer may come on the WebSocket."""

    def __init__(self, r: Restore, notice: str, conversation: str) -> None:
        self.r = r
        self.notice = notice
        self.at = time.monotonic()
        self._conversation = conversation
        self.events: ChatGPTEvents | None = None
        """The request's own answer, once it began."""

    @property
    def conversation(self) -> str:
        """The conversation, as soon as it is known (a new one has no id in the request)."""
        return self._conversation or (self.events.conversation if self.events else "")

    @property
    def left(self) -> bool:
        """Whether the notice waits for the WebSocket alone."""
        return self.events is not None and self.events.handed and not self.events.carried


class _TurnRestore(Restore):
    """What a turn's answer needs: its notice is looked for when there is a text to carry it."""

    def __init__(self, turns: Turns) -> None:
        super().__init__(turns.values)
        self.turns = turns
        self.events: ChatGPTEvents | None = None
        self.conversation = ""
        self.told = 0

    def take_notice(self) -> str:
        """The notice of this conversation's last message: once each time the answer is read.

        Returns:
            The notice.
        """
        start = self.events.starts if self.events else 0
        if self.told == start:
            return ""
        if not self.notice:
            known = self.conversation or (self.events.conversation if self.events else "")
            self.notice = self.turns.take(known)
        if self.notice:
            self.told = start
        return self.notice or ""


class _Turn:
    """An answer on the WebSocket: read again from its start, it gets the same events again."""

    def __init__(self, turns: Turns, conversation: str) -> None:
        r = _TurnRestore(turns)
        r.conversation = conversation
        self.events = r.events = ChatGPTEvents(r, resumed=True)
        self.sent: OrderedDict[str, str] = OrderedDict()


class Turns:
    """The answers ChatGPT sends on its WebSocket, with the values and the notice.

    The same methods as ``wire.Joiner``: the engine gives it every message of the server. One for
    the whole computer: the app opens a new WebSocket when it wants, and asks for what it missed.
    """

    waiting = False

    def __init__(self, values: dict[str, str], shown: Callable[[str], None]) -> None:
        """Start.

        Args:
            values: Placeholder to value.
            shown: Told the notice an answer carried here, so that it is not owed any more.
        """
        self.values = values
        self.shown = shown
        self._due: list[_Due] = []
        self._turns: OrderedDict[str, _Turn] = OrderedDict()
        self._lock = threading.Lock()  # requests are decided on another thread

    def expect(self, r: Restore, conversation: str) -> None:
        """A message was sent: its answer, wherever it comes, carries this notice.

        One that still waited in the same conversation, or for too long, is owed to the next answer.
        """
        with self._lock:
            over = [
                d
                for d in self._due
                if time.monotonic() - d.at > KEPT
                or (conversation and d.conversation == conversation)
            ]
            self._due = [d for d in self._due if d not in over]
            if r.notice:
                self._due.append(_Due(r, r.notice, conversation))
        for due in over:
            if due.left and due.r.owe is not None:
                due.r.owe(due.notice)

    def follow(self, r: Restore, events: ChatGPTEvents) -> None:
        """The request's own answer began: it may name the conversation, or go on here."""
        with self._lock:
            for due in self._due:
                if due.r is r:
                    due.events = events
                    events.follow = True

    def take(self, conversation: str) -> str:
        """The notice an answer on the WebSocket has to carry.

        Returns:
            It, or an empty text.
        """
        with self._lock:
            fresh = [d for d in self._due if time.monotonic() - d.at < KEPT]
            mine = [d for d in fresh if d.conversation and d.conversation == conversation]
            new = [d for d in fresh if not d.conversation]
            due = next(iter(mine or new[-1:]), None)
            if due is None:
                return ""
            self._due.remove(due)
        due.r.notice_used = True
        self.shown(due.notice)
        return due.notice

    def resumed(self, encoding: str) -> Transform:
        """What reads an answer taken up again half way: the values, and its notice.

        Returns:
            The transform.
        """
        r = _TurnRestore(self)
        out = Transform("chatgpt", r, sse=True, encoding=encoding)
        out.events = r.events = ChatGPTEvents(r, resumed=True)
        return out

    # The messages

    def push(self, data: bytes, read_: Any = None) -> list[bytes]:
        """A message of the server.

        Returns:
            The message to give the app.
        """
        del read_
        try:
            message = json.loads(data)
        except (ValueError, UnicodeDecodeError):
            return [data]
        new = self._frames(message) if isinstance(message, list) else self._other(message)
        if new == message:
            return [data]
        return [json.dumps(new, ensure_ascii=False, separators=(",", ":")).encode()]

    def finish(self) -> list[bytes]:
        """Nothing waits.

        Returns:
            Nothing.
        """
        return []

    def _other(self, value: Any) -> Any:
        return restore_any(value, self.values) if self.values else value

    def _frames(self, frames: list[Any]) -> list[Any]:
        out: list[Any] = []
        for frame in frames:
            reply = frame.get("reply") if isinstance(frame, dict) else None
            if isinstance(reply, dict) and isinstance(reply.get("catchups"), list):
                caught = self._frames(reply["catchups"])
                out.append({**frame, "reply": {**reply, "catchups": caught}})
                continue
            payload = frame.get("payload") if isinstance(frame, dict) else None
            if not isinstance(payload, dict) or payload.get("type") != "conversation-turn-stream":
                out.append(self._other(frame))
                continue
            item = payload.get("payload")
            if not isinstance(item, dict):
                out.append(frame)
                continue
            out += [
                {**frame, "payload": {**payload, "payload": one}} if one is not item else frame
                for one in self._item(item)
            ]
        return out

    def _item(self, item: dict[str, Any]) -> list[dict[str, Any]]:
        """A step of an answer.

        Returns:
            The steps in its place: itself, and before the end what was still held back.
        """
        name = str(item.get("turn_id") or "")
        turn = self._turns.get(name)
        if item.get("type") == "done" and turn is not None:
            return [*self._left(turn, item), item]
        if item.get("type") != "stream-item" or not isinstance(item.get("encoded_item"), str):
            return [item]
        if turn is None:
            turn = _Turn(self, str(item.get("conversation_id") or ""))
            self._turns[name] = turn
            while len(self._turns) > MAX_TURNS:
                self._turns.popitem(last=False)
        said, step = item["encoded_item"], item.get("stream_item_id")
        if isinstance(step, str) and step in turn.sent:
            return [item if (again := turn.sent[step]) == said else {**item, "encoded_item": again}]
        raw = said.encode("utf-8", "surrogatepass")
        ends = "[DONE]" in said and _sse_data(raw)[1] is None
        before = self._left(turn, item) if ends else []
        new = turn.events.event(*_sse_data(raw), raw)
        text = said if new is raw or ends else new.decode("utf-8", "surrogatepass")
        if isinstance(step, str) and len(turn.sent) < MAX_ITEMS:
            turn.sent[step] = text
        return [*before, item if text == said else {**item, "encoded_item": text}]

    @staticmethod
    def _left(turn: _Turn, item: dict[str, Any]) -> list[dict[str, Any]]:
        """What the answer still held back, as steps of their own (a step is one event).

        Returns:
            The steps.
        """
        rest, out = turn.events.left(), []
        while (cut := _event_end(rest)) is not None:
            out.append({
                "type": "stream-item",
                "conversation_id": item.get("conversation_id") or "",
                "turn_id": item.get("turn_id") or "",
                "stream_item_id": None,
                "parent_stream_item_id": None,
                "encoded_item": rest[: cut[1]].decode(),
            })
            rest = rest[cut[1] :]
        return out


# Without an account


def plain(notice: str) -> str:
    """The notice for a place that shows text as it is, without its Markdown.

    Returns:
        The text.
    """
    lines = (re.sub(r"^\s*>\s?", "", line) for line in notice.splitlines())
    return "\n".join(lines).replace("**", "").replace("`", "").strip() + "\n\n"


_FIRST_TEXT = re.compile(r'__dil\.jsx\("text",null,__dilConstants\["(\d+)"\]\)')
"""In the small program that draws an answer, the first text a person reads."""
_ESCAPED = re.compile(r"\\\[[A-Za-z0-9_\\]{3,60}\\\]")
"""A placeholder in Markdown that shows it as it is."""


class GuestLines:
    """The answer to somebody without an account: a JSON object for each line.

    The same methods as ``masking.Transform``.
    """

    may_wait = False
    decompresses = False

    def __init__(self, r: Restore) -> None:
        """Start an answer."""
        self.r = r
        self.ch = Channels(r.values)
        self.mark = ""
        self.carried = False
        self.handed = False
        self.shape: dict[str, None] = {}
        self._buf = b""

    def feed(self, chunk: bytes) -> bytes:
        """Take a piece of the answer.

        Returns:
            The lines that are whole.
        """
        *lines, self._buf = (self._buf + chunk).split(b"\n")
        out = b"".join(self._line(line) + b"\n" for line in lines)
        if len(self._buf) > MAX_LINE:
            out, self._buf = out + self._buf, b""
        return out

    def finish(self) -> bytes:
        """The answer ended.

        Returns:
            What is left.
        """
        rest, self._buf = self._buf, b""
        out = self._line(rest) if rest else b""
        self.r.ended()
        return out

    def _line(self, line: bytes) -> bytes:
        try:
            said = json.loads(line)
        except ValueError:
            return line
        if not isinstance(said, dict):
            return line
        if len(self.shape) < SHAPES:
            self.shape[f"{_word(said.get('type'))} {_word(said.get('mode'))}"] = None
        texts = said.get("dil")
        grown = said.get("markdown")
        new = restore_any(said, self.r.values)
        if said.get("type") == "content":
            if isinstance(grown, str) and grown:
                new["markdown"] = self._markdown(grown, whole=said.get("mode") == "replace")
            if said.get("status", "streaming") != "streaming" and isinstance(grown, str):
                new["markdown"] += self.ch.flush("markdown")
            if isinstance(texts, dict):
                self._drawn(new["dil"])
        if new == said:
            return line
        return json.dumps(new, ensure_ascii=False, separators=(",", ":")).encode()

    def _markdown(self, text: str, *, whole: bool) -> str:
        if whole:
            self.ch.flush("markdown")
        text = self.ch.push("markdown", text)
        if text and (whole or not self.mark):
            self.mark = self.mark or self.r.take_notice()
            self.carried = bool(self.mark)
            text = self.mark + text
        return text

    def _drawn(self, dil: dict[str, Any]) -> None:
        """The text drawn by the page: every line has all of it, so each one carries the notice."""
        if isinstance(copied := dil.get("fallbackMarkdown"), str):
            dil["fallbackMarkdown"] = _ESCAPED.sub(self._unescaped, copied)
        texts, code = dil.get("constants"), dil.get("code")
        first = _FIRST_TEXT.search(code) if isinstance(code, str) else None
        if first is None or not isinstance(texts, dict):
            return
        said = texts.get(first[1])
        if isinstance(said, str) and said:
            self.mark = self.mark or self.r.take_notice()
            self.carried = bool(self.mark)
            if self.mark:
                texts[first[1]] = plain(self.mark) + said

    def _unescaped(self, found: re.Match[str]) -> str:
        return self.r.values.get(found[0].replace("\\", ""), found[0])
