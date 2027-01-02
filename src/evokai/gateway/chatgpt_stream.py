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
import logging
import math
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from typing import Any

from evokai.gateway import marks
from evokai.gateway.actions import Said, Watch
from evokai.gateway.masking import (
    TOKEN,
    Channels,
    Restore,
    Transform,
    _event_end,
    _sse,
    _sse_data,
    covered,
    held,
    restore,
    restore_any,
    restore_said,
)

log = logging.getLogger("evokai.gateway")

KEPT = 3600
"""Seconds a notice waits for its answer on the WebSocket: a long reasoning comes late."""
QUIET = 15
"""Seconds after an answer went on elsewhere: the page's WebSocket has said something by then."""
RECENT = 600
"""A page whose WebSocket spoke here this long before is read."""
MAX_TURNS = 50
MAX_ITEMS = 20_000
MAX_LINE = 8 * 1024 * 1024
SHAPES = 24

_PART = re.compile(r"^/message/content/(?:parts/\d+(?:/text)?|text)$")
_PARTS = "/message/content/parts"
_OBJECT = re.compile(r"^/message/content/parts/(\d+)$")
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


def _written(name: str | None, payload: dict[str, Any]) -> bytes:
    """An event, also with half of a character (the other half comes in the next one).

    Returns:
        Its bytes.
    """
    try:
        return _sse(name, payload)
    except UnicodeEncodeError:
        data = json.dumps(payload, separators=(",", ":"))
        return (f"event: {name}\n" if name else "").encode() + f"data: {data}\n\n".encode()


def _dumped(value: Any) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    except UnicodeEncodeError:
        return json.dumps(value, separators=(",", ":")).encode()


def _role(message: dict[str, Any], default: str = "assistant") -> Any:
    author = message.get("author")
    return author.get("role", default) if isinstance(author, dict) else author or default


def _own_covered(payload: dict[str, Any]) -> dict[str, Any]:
    """An event with the person's own message as the site has it: a lock, and no value put back.

    Returns:
        The event (the same object when it has no such message, or nothing was hidden in it).
    """
    for key in ("input_message", "message", "v"):
        said = payload.get(key)
        if not isinstance(said, dict):
            continue
        if key == "v":
            new = _own_covered(said) if isinstance(said.get("message"), dict) else said
        else:
            content = said.get("content")
            parts = content.get("parts") if isinstance(content, dict) else None
            if _role(said, "") != "user" or not isinstance(parts, list):
                continue
            shown = [covered(p) if isinstance(p, str) else p for p in parts]
            new = said if shown == parts else {**said, "content": {**content, "parts": shown}}
        if new is not said:
            payload = {**payload, key: new}
    return payload


class _Message:
    """The message a channel is writing."""

    def __init__(self, *, spoken: bool, seen: bool = False) -> None:
        self.spoken = spoken
        """Whether it is the answer a person reads."""
        self.seen = seen
        """Whether it was seen from its start: a place nothing was written in is empty."""
        self.parts = 0
        """Its parts so far (when ``seen``)."""
        self.mark = ""
        self.at = ""
        """The path of the text that carries the mark."""
        self.id = ""


_DRAWN = "/message/metadata/model_dil_v2"
"""Where an answer has the small program that draws it, with its texts apart."""
_PROGRAM = re.compile(
    r"(?P<head>.*?;return )(?P<body>__dil\.jsx\(.*\))(?P<end>;\},\{[^{}]*\}\)\);?\s*)\Z", re.DOTALL
)
"""That program: what it returns is what the page shows."""
_CODE = re.compile(r'__dil\.jsx\("code[\w-]*",(?:null|\{[^{}]*\}),__dilConstants\["(\w+)"\]')
"""The texts it shows as code."""


class _Drawn:
    """The program that draws an answer: its page shows these texts, not the message's.

    A text comes whole every time it grows. The program changes as the answer gets longer.
    A placeholder in bold may be cut in more texts (``[EMAIL``, ``_``, ``0000]``): its value goes in
    the last of them.
    """

    def __init__(
        self,
        show: Callable[[Any, str, bool], str],
        values: dict[str, str],
        *,
        ended: bool = False,
        said: Said | None = None,
    ) -> None:
        """Nothing was drawn yet.

        Args:
            show: A text a person reads, with its values back (by its name, and whether it is code).
            values: Placeholder to value.
            ended: Whether nothing is added to it: it is a saved one, which is read once more.
            said: What the policy takes out of the answer's text, if anything.
        """
        self.show = show
        self.ended = ended
        self.said = said
        self.values = values
        self.code: str | None = None
        self.copied: str | None = None
        self.texts: dict[str, str] = {}
        self._shown: dict[str, str] = {}

    def _back(self, value: Any) -> Any:
        """A part nobody describes, such as the address of a link, as a text the person reads.

        Returns:
            It, without what the policy takes out and with the values back.
        """
        if isinstance(value, list):
            return [self._back(v) for v in value]
        if isinstance(value, dict):
            return {k: self._back(v) for k, v in value.items()}
        if not isinstance(value, str):
            return value
        value = value if self.said is None else self.said.whole(value)
        return restore_said(value, self.values, marks.Locks(), lock=False, again=self.ended)

    def whole(self, said: dict[str, Any], mark: str) -> dict[str, Any]:
        """All of it at once.

        Returns:
            It, as the app gets it.
        """
        self.code = self.copied = None
        out = dict(said)
        for name in ("code", "constants", "fallbackMarkdown"):
            if name in said:
                out[name] = self.patch("/" + name, "add", said[name], mark)[1]
        return out

    def patch(self, path: str, op: str, value: Any, mark: str) -> tuple[str, Any]:
        """One operation on a part of it.

        Returns:
            The operation and the value the app gets.
        """
        if path == "/code" and isinstance(value, str):
            if op == "append" and self.code is None:
                return op, value  # its start was not seen
            self.code = (self.code or "") + value if op == "append" else value
            return "replace" if op == "append" else op, self.marked(mark)
        if path == "/fallbackMarkdown" and isinstance(value, str):
            if op == "append" and self.copied is None:
                return op, unescaped(value, self.values)
            self.copied = (self.copied or "") + value if op == "append" else value
            new = self.copied if self.said is None else self.said.whole(self.copied)
            new = unescaped(new, self.values)
            same = op == "append" and new == self.copied
            return (op, value) if same else ("replace" if op == "append" else op, new)
        if path == "/constants" and isinstance(value, dict):
            if op != "append":
                self.texts, self._shown = {}, {}
            self.texts.update({k: v for k, v in value.items() if isinstance(v, str)})
            others = {k: self._back(v) for k, v in value.items() if k not in self.texts}
            return op, others | self._changed(value)
        name = path.removeprefix("/constants/")
        if name != path and "/" not in name and isinstance(value, str):
            if op == "append" and name not in self.texts:
                return op, self._back(value)
            self.texts[name] = self.texts[name] + value if op == "append" else value
            return "replace" if op == "append" else op, self._changed([name])[name]
        return op, self._back(value)

    def _changed(self, given: Iterable[str]) -> dict[str, str]:
        """What the page gets for the texts just given, and for those they change.

        Returns:
            Name to text, in the order the page has them.
        """
        code = set(_CODE.findall(self.code or ""))
        new = {k: self.show(k, v, k in code) for k, v in self._pieces().items()}
        given = set(given)
        out = {k: v for k, v in new.items() if k in given or self._shown.get(k) != v}
        self._shown = new
        return out

    def _pieces(self) -> dict[str, str]:
        """The texts with every placeholder whole in one of them.

        Returns:
            Name to text: what may be the start of a placeholder waits, unless the answer is over.
        """
        out: dict[str, str] = {}
        waits: list[tuple[str, str]] = []
        for name in sorted(self.texts, key=lambda k: (int(k) if k.isdecimal() else 1 << 30, k)):
            before = "".join(part for _, part in waits)
            text = before + self.texts[name]
            if before and held(text) and not TOKEN.match(text):
                for whose, part in waits:  # it was no placeholder
                    out[whose] += part
                before, waits, text = "", [], self.texts[name]
            cut = held(text)
            out[name] = text[:cut]
            if cut:
                waits = []
                before = ""
            if cut < len(text):
                waits.append((name, text[max(cut, len(before)) :]))
        for whose, part in waits if self.ended else ():
            out[whose] += part
        return out

    def marked(self, mark: str) -> str:
        """The program, with the mark as the first thing it draws.

        Returns:
            It (as it is when it has a shape nobody knows).
        """
        code = self.code or ""
        found = _PROGRAM.match(code) if mark else None
        if found is None:
            return code
        lines = [json.dumps(x, ensure_ascii=False) for x in plain(mark).strip().splitlines()]
        drawn = "".join(f'__dil.jsx("text",null,{line}),' for line in lines)
        inside = f"__dil.jsx(__dil.Fragment,null,{drawn}{found['body']})"
        return found["head"] + inside + found["end"]


def saved(
    message: dict[str, Any], values: dict[str, str], *, lock: bool, said: Said | None = None
) -> bool:
    """An answer of a conversation read again: its program shows what it did when it came.

    Args:
        message: The answer, changed in place.
        values: Placeholder to value (``marked``: the marks the answers had, by their id).
        lock: Whether the values get a lock.
        said: What the policy takes out of the answer's text, if anything.

    Returns:
        Whether anything changed.
    """
    marked = getattr(values, "marked", {})
    # The placeholders it names stay: everything else gets its value after this.
    mark = TOKEN.sub(lambda m: f"[{marks.JOIN}{m[0][1:]}", marked.get(message.get("id"), ""))
    meta = message.get("metadata")
    dil = meta.get("model_dil_v2") if isinstance(meta, dict) else None
    changed = False
    if isinstance(dil, dict):

        def show(_name: Any, text: str, code: bool) -> str:
            text = text if said is None else said.whole(text)
            locked = lock and not code
            return restore_said(text, values, marks.Locks(), lock=locked, again=True)

        new = _Drawn(show, values, ended=True, said=said).whole(dil, mark)
        changed = new != dil
        dil.update(new)
    content = message.get("content")
    parts = content.get("parts") if isinstance(content, dict) else None
    if mark and isinstance(parts, list):
        at = next((i for i, p in enumerate(parts) if isinstance(p, str) and p), None)
        if at is not None:
            parts[at] = mark + parts[at]
            changed = True
    return changed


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
        self.ch = Channels(self.r.values, self.r.said, lock=self.r.lock)
        # Channel, operation and path a patch takes from the one before: as received, as sent.
        self._last: tuple[int, str, str] = (0, "add", "")
        self._sent = self._last
        self._messages: dict[int, _Message] = {}
        self._raw: dict[tuple[int, str], str] = {}
        self._open: dict[int, str] = {}
        self._drawn: dict[int, _Drawn] = {}

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One event. One that cannot be read passes as it came: the answer goes on.

        Returns:
            What goes out for it.
        """
        before = self._last
        try:
            return self._event(name, payload, raw)
        except Exception as e:
            log.warning("chatgpt_event_not_read", extra={"error": type(e).__name__})
            return self._as_it_came(name, payload, raw, before)

    def _as_it_came(
        self, name: str | None, payload: Any, raw: bytes, before: tuple[int, str, str]
    ) -> bytes:
        if not isinstance(payload, dict) or "v" not in payload:
            return raw
        channel, op, path = before
        full = {"c": channel, "o": op, "p": path, **payload}
        same = before == self._sent
        self._last = self._sent = (full["c"], full["o"], full["p"])
        # What it leaves out may no longer be what the app was given last.
        return raw if same else _written(name, full)

    def _event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        if name == "delta_encoding":
            self._begin()  # an answer read again from its start
            return raw
        if not isinstance(payload, dict):
            # ``[DONE]``: what is still held goes out before the end.
            return self.left(name) + raw if b"[DONE]" in raw else raw
        self._learn(payload)
        came, payload = payload, _own_covered(payload)
        if isinstance(payload.get("message"), dict):
            # The older stream: every event has the whole text so far.
            self._note("whole", payload["message"])
            new = restore_any(self._without(payload), self.r.values, said=True)
            message = _Message(spoken=True)
            message.mark = self._older
            self._opening(new["message"], message)
            self._older = message.mark
            return _written(name, new)
        if "v" not in payload:
            # Such as ``input_message``: the person's own message, which the page then shows.
            self._note(f"type {_word(payload.get('type'))}")
            back = restore_any(payload, self.r.values, said=True)
            return raw if back == came else _written(name, back)
        new = self._delta(payload)
        return raw if new == came else _written(name, new)

    def _without(self, payload: dict[str, Any]) -> dict[str, Any]:
        """An event with the whole text so far, without what the policy takes out of it.

        Returns:
            The event.
        """
        content = payload["message"].get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        if self.r.said is None or not isinstance(parts, list):
            return payload
        parts = [self.r.said.whole(p) if isinstance(p, str) else p for p in parts]
        return {
            **payload,
            "message": {**payload["message"], "content": {**content, "parts": parts}},
        }

    def left(self, name: str | None = "delta") -> bytes:
        """What is still held back when nothing more comes.

        Returns:
            Events of its own (nothing when no text ends with the start of a placeholder).
        """
        out = b""
        for channel in list(self._open):
            for item in self._tail(channel):
                out += _written(name or "delta", {**item, "c": channel})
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
            role = _role(message, "")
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
            base = path
            if any(isinstance(i, _Tail) for i in items):
                # The end of another text: the list says where from the start of the message.
                items = [
                    {**i, "p": path + str(i.get("p", ""))}
                    if isinstance(i, dict) and not isinstance(i, _Tail)
                    else i
                    for i in items
                ]
                path = ""
            new = {**payload, "v": items}
            if self._sent != before or path != base:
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
        new = {**one, "v": last["v"]}
        if last["o"] != op and isinstance(op, str):
            new["o"] = last["o"]
        return [*more, new]

    def _tail(self, channel: int) -> list[dict[str, Any]]:
        path = self._open.pop(channel, "")
        text = self.ch.flush((channel, path)) if path else ""
        return [_Tail(p=path, o="append", v=text)] if text else []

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
        if path.startswith(_DRAWN + "/"):
            drawn = self._drawn.get(channel) or self._draws(channel, message)
            op, value = drawn.patch(path.removeprefix(_DRAWN), op, value, message.mark)
        elif op == "append" and path == _PARTS:
            value = value if isinstance(value, list) else [value]
            new = restore_any(value, self.r.values, said=True)
            if message.seen:  # else nobody knows how many it has
                self._parts(value, new, message, channel, after=message.parts)
            value = new
        elif op == "append" and isinstance(value, str):
            if text and (key in self._raw or message.seen):
                self._raw[key] = self._raw.get(key, "") + value
            value = self.ch.push(key, value, said=text, lock=message.spoken)
            self._open[channel] = path
            if text and value and not message.mark and (mark := self._mark(message)):
                message.at = path
                value = mark + value
                drawn = self._drawn.get(channel)
                if drawn is not None and (code := drawn.marked(mark)) != (drawn.code or ""):
                    out.append({"p": f"{_DRAWN}/code", "o": "replace", "v": code})
        elif text and op in ("add", "replace") and isinstance(value, str):
            self.ch.flush(key)
            self._raw[key] = value
            if found := _OBJECT.match(path):
                message.parts = max(message.parts, int(found[1]) + 1)
            value = self._whole(message, key, value)
        elif text and op == "truncate" and isinstance(value, int):
            if key in self._raw:
                # Its length is that of the text without the values and the notice.
                self.ch.flush(key)
                self._raw[key] = _cut(self._raw[key], value)
                op, value = "replace", self._whole(message, key, self._raw[key])
            else:
                out += self._tail(channel)  # its start was not seen: the app cuts what it has
        elif isinstance(value, dict | list | str):
            new = restore_any(value, self.r.values, said=True)
            self._object(channel, path, value, new, message)
            value = new
        out.append({"p": path, "o": op, "v": value})
        return out

    def _whole(self, message: _Message, key: tuple[int, str], text: str) -> str:
        """A text given whole: the start of a placeholder at its end waits for the rest.

        Returns:
            It, with the values and the mark it has to carry.
        """
        path = key[1]
        text = self._ready(key, text)
        if self.r.said is not None:
            text = self.r.said.whole(text)
        text = self.ch.whole(key, text, lock=message.spoken)
        if text and not message.mark and self._mark(message):
            message.at = path
        return message.mark + text if message.at == path else text

    def _ready(self, key: tuple[int, str], text: str) -> str:
        cut = held(text)
        if cut < len(text):
            self.ch._held[key] = text[cut:]
            self._open[key[0]] = key[1]
        return text[:cut]

    def _object(self, channel: int, path: str, said: Any, new: Any, message: _Message) -> None:
        """A message, or a part of one, given whole: the notice opens the answer's text.

        Args:
            channel: Its channel.
            path: Where it goes.
            said: It, as the site sent it.
            new: The same with the values, changed in place.
            message: The message being written there.
        """
        if path == "" and isinstance(said, dict) and isinstance(said.get("message"), dict):
            said, new, path = said["message"], new["message"], "/message"
        if path == "/message" and isinstance(said, dict):
            self._messages[channel] = message = _Message(spoken=True, seen=True)
            self._forget(channel)
            self._note("message", said)
            self._opening(new, message, channel, said)
            self._drawn.pop(channel, None)
            meta = said.get("metadata")
            if isinstance(meta, dict) and isinstance(meta.get("model_dil_v2"), dict):
                self._object(channel, "/message/metadata", meta, new["metadata"], message)
        elif path == "/message/content" and isinstance(said, dict):
            self._forget(channel)
            self._content(said, new, message, channel)
        elif path == _PARTS and isinstance(said, list):
            self._forget(channel)
            self._parts(said, new, message, channel)
        elif found := _OBJECT.match(path):
            at = int(found[1])
            self._parts([said], [new], message, channel, after=at)
        elif path in ("/message/metadata", _DRAWN) and isinstance(said, dict):
            holder = new if path == _DRAWN else new.get("model_dil_v2")
            if isinstance(holder, dict):
                was = said if path == _DRAWN else said["model_dil_v2"]
                holder.update(self._draws(channel, message).whole(was, message.mark))
        elif path == "/message/recipient":
            message.spoken = message.spoken and said == "all"

    def _draws(self, channel: int, message: _Message) -> _Drawn:
        def show(name: Any, text: str, code: bool) -> str:
            text = text if self.r.said is None else self.r.said.whole(text)
            return self.ch.whole((channel, _DRAWN, name), text, lock=message.spoken and not code)

        self._drawn[channel] = drawn = _Drawn(show, self.r.values, said=self.r.said)
        return drawn

    def _forget(self, channel: int) -> None:
        for key in [k for k in self._raw if k[0] == channel]:
            del self._raw[key]

    def _mark(self, message: _Message) -> str:
        if message.spoken and not message.mark:
            message.mark = self.r.take_notice()
            self.carried = self.carried or bool(message.mark)
            answered = getattr(self.r.values, "answered", None)
            if message.mark and message.id and answered is not None:
                answered(message.id, message.mark)
        return message.mark

    def _opening(
        self,
        new: dict[str, Any],
        message: _Message,
        channel: int = 0,
        said: dict[str, Any] | None = None,
    ) -> None:
        """A message begins: is it what a person reads, and has it a text already."""
        message.id = str(new.get("id") or "")
        content = new.get("content")
        content = content if isinstance(content, dict) else {}
        meta = new.get("metadata")
        hidden = isinstance(meta, dict) and meta.get("is_visually_hidden_from_conversation")
        message.spoken = (
            _role(new) == "assistant"
            and new.get("recipient", "all") == "all"
            and (new.get("channel") or "final") == "final"
            and content.get("content_type", "text") in _TEXT
            and not hidden
        )
        self._content(said["content"] if said and content else None, content, message, channel)

    def _content(self, said: Any, new: Any, message: _Message, channel: int) -> None:
        """What a message says, given whole (``said`` is None when more never comes to it)."""
        parts = new.get("parts")
        if isinstance(parts, list):
            self._parts(said["parts"] if said else None, parts, message, channel)
        if isinstance(new.get("text"), str):
            path = "/message/content/text"
            self._given(said["text"] if said else None, (new, "text"), message, (channel, path))

    def _parts(
        self, said: Any, new: list[Any], message: _Message, channel: int, after: int = 0
    ) -> None:
        last = len(new) - 1
        for i, part in enumerate(new):
            path = f"{_PARTS}/{after + i}"
            where: tuple[Any, Any] = (new, i)
            was = said[i] if said is not None else None
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                path, where = f"{path}/text", (part, "text")
                was = was["text"] if was is not None else None
            elif not isinstance(part, str):
                continue
            self._given(was, where, message, (channel, path), ends=i < last)
        message.parts = max(after + len(new), message.parts if after else 0)

    def _given(
        self,
        said: str | None,
        where: tuple[Any, Any],
        message: _Message,
        key: tuple[int, str],
        *,
        ends: bool = False,
    ) -> None:
        """A text inside an object: remembered as it was sent, and opened by the mark."""
        holder, name = where
        if said is not None:
            self._raw[key] = said
            ready = said if ends else self._ready(key, said)
            ready = ready if self.r.said is None else self.r.said.whole(ready)
            holder[name] = self.ch.whole(key, ready, lock=message.spoken)
        text = holder[name]
        if text and message.spoken and message.at in ("", key[1]) and self._mark(message):
            message.at = key[1]
            holder[name] = message.mark + text


class _Tail(dict[str, Any]):
    """The end of a text that was held back: its path is from the start of the message."""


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
    def elsewhere(self) -> bool:
        """Whether the request's own answer had no message: it can only come on the WebSocket."""
        return self.left or (
            self.events is not None and not self.events.carried and not self.events._messages
        )

    @property
    def left(self) -> bool:
        """Whether the notice waits for the WebSocket alone."""
        return self.events is not None and self.events.handed and not self.events.carried

    def owed(self) -> None:
        """No answer carried it: the next one does."""
        if self.r.owe is not None:
            self.r.owe(self.notice)


class _TurnRestore(Restore):
    """What a turn's answer needs: its notice is looked for when there is a text to carry it."""

    def __init__(self, turns: Turns) -> None:
        super().__init__(turns.values, watch=turns.watch())
        self.lock = getattr(turns.values, "lock", False)
        self.turns = turns
        self.events: ChatGPTEvents | None = None
        self.conversation = ""
        self.asked = 0

    def take_notice(self) -> str:
        """The notice of this conversation's last message: once each time the answer is read.

        It opens the answer or does not come at all: a text already begun has none.

        Returns:
            The notice.
        """
        start = self.events.starts if self.events else 0
        if self.asked == start:
            return ""
        self.asked = start
        if not self.notice:
            known = self.conversation or (self.events.conversation if self.events else "")
            self.notice = self.turns.take(known)
        return self.notice or ""


class _Turn:
    """An answer on the WebSocket: read again from its start, it gets the same events again."""

    def __init__(self, turns: Turns, conversation: str) -> None:
        r = _TurnRestore(turns)
        r.conversation = conversation
        self.events = r.events = ChatGPTEvents(r, resumed=True)
        self.sent: dict[str, tuple[list[dict[str, Any]], str]] = {}
        """Each step: those put before it, and its text."""
        self.end: list[dict[str, Any]] = []
        """The steps put before the end."""


class Turns:
    """The answers ChatGPT sends on its WebSocket, with the values and the notice.

    The same methods as ``wire.Joiner``: the engine gives it every message of the server. One for
    the whole computer: the app opens a new WebSocket when it wants, and asks for what it missed.
    """

    waiting = False

    def __init__(
        self,
        values: dict[str, str],
        shown: Callable[[str], None],
        rules: Callable[[], Watch | None] = lambda: None,
    ) -> None:
        """Start.

        Args:
            values: Placeholder to value.
            shown: Told the notice an answer carried here, so that it is not owed any more.
            rules: The controls on an answer's text as they are now, for an answer whose message
                nobody saw here.
        """
        self.rules = rules
        self._sent: Watch | None = None
        self.values = values
        self.shown = shown
        self._due: list[_Due] = []
        self._heard = -math.inf
        self._unheard: float | None = None
        self._turns: OrderedDict[str, _Turn] = OrderedDict()
        self._lock = threading.Lock()  # requests are decided on another thread

    def expect(self, r: Restore | None, conversation: str) -> None:
        """A message was sent: its answer, wherever it comes, carries this notice (if it has one).

        One that still waited in the same conversation, or for too long, is owed to the next answer.
        """
        with self._lock:
            self._sent = r.watch if r is not None else None
            over = [
                d
                for d in self._due
                if time.monotonic() - d.at > KEPT
                or (conversation and d.conversation == conversation)
            ]
            self._due = [d for d in self._due if d not in over]
            if r is not None and r.notice:
                self._due.append(_Due(r, r.notice, conversation))
        for due in over:
            if due.left:
                due.owed()

    def watch(self) -> Watch | None:
        """The controls on the text of an answer that comes here: those of the last message sent.

        Returns:
            They, or None when no control is on.
        """
        return self._sent or self.rules()

    def follow(self, r: Restore, events: ChatGPTEvents) -> None:
        """The request's own answer began: it may name the conversation, or go on here."""
        with self._lock:
            for due in self._due:
                if due.r is r:
                    due.events = events
                    events.follow = True

    def ended(self, r: Restore) -> None:
        """The request is over: its notice waits here only if the site said where it goes on.

        An answer that carried it may be read again here, when its conversation is known.
        """
        with self._lock:
            due = next((d for d in self._due if d.r is r), None)
            if due is None:
                return
            if not due.elsewhere:
                self._unheard = None  # the page reads its answers here
            elif self._heard < due.at - RECENT:
                self._unheard = time.monotonic()
            stays = due.events is not None and (due.events.handed or due.events.carried)
            if stays and due.conversation:
                return
            self._due.remove(due)
        if due.left:
            due.owed()  # nobody can tell which answer is its own

    @property
    def stale(self) -> bool:
        """Whether the page gets its answers on a WebSocket that does not come through here.

        It opened it before Evokai read the site, and keeps it until it is loaded again.
        """
        return self._unheard is not None and time.monotonic() - self._unheard >= QUIET

    def take(self, conversation: str) -> str:
        """The notice an answer on the WebSocket has to carry.

        It names what was hidden in one conversation, so it is never given to another: a message
        whose conversation is not known yet keeps it.

        Returns:
            It, or an empty text.
        """
        with self._lock:
            due = next(
                (
                    d
                    for d in self._due
                    if conversation
                    and d.conversation == conversation
                    and time.monotonic() - d.at < KEPT
                ),
                None,
            )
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
        self._heard, self._unheard = time.monotonic(), None
        try:
            message = json.loads(data)
        except (ValueError, UnicodeDecodeError):
            return [data]
        try:
            if not isinstance(message, list):
                new = self._frames([message])
                return [data] if new == [message] else [_dumped(one) for one in new]
            new = self._frames(message)
        except Exception as e:
            log.warning("chatgpt_message_not_read", extra={"error": type(e).__name__})
            return [data]
        return [data] if new == message else [_dumped(new)]

    def finish(self) -> list[bytes]:
        """Nothing waits.

        Returns:
            Nothing.
        """
        return []

    def _other(self, value: Any) -> Any:
        """A message with nothing of an answer that is known: the values alone.

        Returns:
            It.
        """
        if isinstance(value, list):
            return [self._other(v) for v in value]
        if isinstance(value, dict):
            return {
                k: restore(v, self.values, escape=True)  # an event, with its JSON
                if k == "encoded_item" and isinstance(v, str)
                else self._other(v)
                if isinstance(v, dict | list)
                else restore_any(v, self.values, k, said=k != "arguments")
                for k, v in value.items()
            }
        return restore_any(value, self.values, said=True)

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
            # Asked for again, the end comes after the same steps.
            turn.end = self._left(turn, item) or turn.end
            return [*turn.end, item]
        if item.get("type") != "stream-item" or not isinstance(item.get("encoded_item"), str):
            return [item]
        if turn is None:
            turn = _Turn(self, str(item.get("conversation_id") or ""))
            self._turns[name] = turn
            while len(self._turns) > MAX_TURNS:
                self._turns.popitem(last=False)
        said, step = item["encoded_item"], item.get("stream_item_id")
        if isinstance(step, str) and step in turn.sent:
            before, again = turn.sent[step]
            return [*before, item if again == said else {**item, "encoded_item": again}]
        raw = said.encode("utf-8", "surrogatepass")
        ends = "[DONE]" in said and _sse_data(raw)[1] is None
        before = self._left(turn, item) if ends else []
        new = turn.events.event(*_sse_data(raw), raw)
        text = said if new is raw or ends else new.decode("utf-8", "surrogatepass")
        if isinstance(step, str) and len(turn.sent) < MAX_ITEMS:
            turn.sent[step] = (before, text)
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
                "encoded_item": rest[: cut[1]].decode("utf-8", "surrogatepass"),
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


_ESCAPED = re.compile(r"\\\[[A-Za-z0-9_\\]{3,60}\\\]")
"""A placeholder in Markdown that shows it as it is."""


def unescaped(text: str, values: dict[str, str]) -> str:
    """A text to copy, in which a placeholder has its own signs escaped, with the values back.

    Returns:
        The text.
    """
    locks, out, at = marks.Locks(), [], 0
    for m in _ESCAPED.finditer(text):
        locks.see(text[at : m.start()])
        value = None if locks.sends() else values.get(m[0].replace("\\", ""))
        out += [text[at : m.start()], m[0] if value is None else value]
        locks.see(marks.JOIN)
        at = m.end()
    return "".join([*out, text[at:]])


_PLAIN = re.compile(r"\A🪄[^\n]{0,3}Evokai · [^\n]*\n(?:(?:🔒|👀|⚠️|✋)[^\n]*\n)*\n")
"""What ``plain`` wrote, at the start of an answer."""


def without_plain(text: str) -> str:
    """A visitor's earlier answer without the notice, when the page sends it again.

    Returns:
        The text (unchanged when it has none).
    """
    return _PLAIN.sub("", text, count=1)


class GuestLines:
    """The answer to somebody without an account: a JSON object for each line.

    The same methods as ``masking.Transform``.
    """

    may_wait = False
    decompresses = False

    def __init__(self, r: Restore) -> None:
        """Start an answer."""
        self.r = r
        self.ch = Channels(r.values, r.said, lock=r.lock)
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
        new = restore_any(said, self.r.values, said=True)
        if said.get("type") == "content":
            if isinstance(grown, str) and grown:
                new["markdown"] = self._markdown(grown, whole=said.get("mode") == "replace")
            if said.get("status", "streaming") != "streaming" and isinstance(grown, str):
                new["markdown"] += self.ch.flush("markdown")
            if isinstance(texts, dict):
                new["dil"] = self._drawn(texts)
        if new == said:
            return line
        return json.dumps(new, ensure_ascii=False, separators=(",", ":")).encode()

    def _markdown(self, text: str, *, whole: bool) -> str:
        if whole:
            self.ch.flush("markdown")
        text = self.ch.push("markdown", text, said=True)
        if text and (whole or not self.mark):
            self.mark = self.mark or self.r.take_notice()
            self.carried = bool(self.mark)
            text = self.mark + text
        return text

    def _drawn(self, said: dict[str, Any]) -> dict[str, Any]:
        """What the page draws: every line has all of it, so each one carries the notice.

        Returns:
            It, with the values and the notice.
        """

        def show(name: Any, text: str, code: bool) -> str:
            text = text if self.r.said is None else self.r.said.whole(text)
            return self.ch.whole(("dil", name), text, lock=not code)

        drawn = _Drawn(show, self.r.values, said=self.r.said)
        code, texts = said.get("code"), said.get("constants")
        begun = isinstance(texts, dict) and any(isinstance(v, str) and v for v in texts.values())
        if begun and isinstance(code, str) and _PROGRAM.match(code):
            self.mark = self.mark or self.r.take_notice()
        new = drawn.whole(said, self.mark)
        self.carried = self.carried or (bool(self.mark) and new.get("code") != code)
        return new
