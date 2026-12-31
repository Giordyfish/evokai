"""The chat apps' own formats for masking: claude.ai, ChatGPT and GitHub Copilot.

Added to ``masking.FORMATS`` when this module is imported (the proxy's adapters do). They are read
where the proxy keeps the values between requests (Evokai Desktop): claude.ai and ChatGPT hold the
conversation on their servers and send only the new message, so an answer may repeat a
placeholder of an earlier one.

Best effort: these formats are private and change without notice. An event in another shape
passes as it came, so the worst case is a placeholder shown in the answer, never a value sent.
"""

from __future__ import annotations

import json
import re
import zlib
from typing import Any

from evokai.gateway import marks
from evokai.gateway.masking import (
    FORMATS,
    MAX_JSON,
    TOKEN,
    AnthropicEvents,
    Channels,
    Format,
    Restore,
    _sse,
    _Texts,
    restore,
    restore_any,
    strip_notice,
)
from evokai.gateway.proxy.texts import Texts

CLAUDE_CHAT = "claude_chat"
CHATGPT = "chatgpt"
COMPLETIONS = "completions"


def _unmark(holder: Any, key: Any) -> bool:
    """Take ``marks.within`` out of a message.

    Returns:
        Whether it was there.
    """
    said = holder[key] if isinstance(holder, list) else holder.get(key)
    if not isinstance(said, str) or (new := marks.without_under(said)) == said:
        return False
    holder[key] = new
    return True


# claude.ai


def _claude_texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """The prompt, the attachments' text and names, and the person's own styles.

    Returns:
        The texts, and whether the mark was taken out of a message edited and sent again.
    """
    found = _Texts()
    marked = _unmark(body, "prompt")
    if isinstance(body.get("prompt"), str):
        found.add(body, "prompt")
    for a in body.get("attachments") or []:
        if isinstance(a, dict):
            for key in ("extracted_content", "file_name"):
                if key in a:
                    found.add(a, key)
    for style in body.get("personalized_styles") or []:
        if isinstance(style, dict) and isinstance(style.get("prompt"), str):
            found.add(style, "prompt")
    return found, marked


class ClaudeChatEvents(AnthropicEvents):
    """claude.ai's stream: the Messages events, or its older ``completion`` ones."""

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One event.

        Returns:
            What goes out for it.
        """
        if (
            isinstance(payload, dict)
            and payload.get("type") == "completion"
            and isinstance(payload.get("completion"), str)
        ):
            text = self.ch.push("completion", payload["completion"], said=True)
            if payload.get("stop_reason"):
                text += self.ch.flush("completion")
            if text:
                text = self.r.take_notice() + text
            if text == payload["completion"]:
                return raw
            return _sse(name, {**payload, "completion": text})
        return super().event(name, payload, raw)


def _any(data: Any, r: Restore) -> Any:
    return restore_any(data, r.values)


# ChatGPT


def _chatgpt_texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """The parts of the messages sent (the new one; the history stays on ChatGPT's servers).

    Returns:
        The texts, and whether the mark was taken out of a message edited and sent again.
    """
    found = _Texts()
    marked = False
    for message in body.get("messages") or []:
        content = message.get("content") if isinstance(message, dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        for i, part in enumerate(parts if isinstance(parts, list) else []):
            if isinstance(part, str):
                marked |= _unmark(parts, i)
                found.add(parts, i)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                found.add(part, "text")
        meta = message.get("metadata") if isinstance(message, dict) else None
        for a in (meta.get("attachments") or []) if isinstance(meta, dict) else []:
            if isinstance(a, dict) and isinstance(a.get("name"), str):
                found.add(a, "name")
    return found, marked


_PART = re.compile(r"^/message/content/(?:parts/\d+(?:/text)?|text)$")


class ChatGPTEvents:
    """ChatGPT's stream: patches to a message (``p``, ``o``, ``v``), or the whole text so far.

    A patch without a path goes on with the last one, so an event is never dropped: while the start
    of a placeholder is held back its text is empty.
    """

    def __init__(self, r: Restore) -> None:
        """Start an answer."""
        self.r = r
        self.ch = Channels(r.values, r.said)
        self.path = ""
        self.op = ""
        self.open = ""
        """The text path that may still hold the start of a placeholder."""
        self.spoken = True
        """Whether the message being written is the answer a person reads."""
        self.mark = ""

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One event.

        Returns:
            What goes out for it.
        """
        if not isinstance(payload, dict):
            # ``[DONE]``, the encoding's name: what is held goes out before the end.
            tail = self._tail() if b"[DONE]" in raw else []
            return self._patches(tail) + raw if tail else raw
        if isinstance(payload.get("message"), dict):
            # The older stream: every event has the whole text so far.
            new = restore_any(payload, self.r.values)
            self._opening(new["message"], again=True)
            return _sse(name, new)
        if "v" not in payload:
            return raw
        many = isinstance(payload["v"], list) and payload.get("o", self.op) == "patch"
        moved = self.open and payload.get("p") not in (None, self.open)
        tail = self._tail() if moved and not many else []
        new = self._patch(payload)
        if not tail and new == payload:
            return raw
        return self._patches(tail, name) + _sse(name, new)

    @staticmethod
    def _patches(events: list[dict[str, Any]], name: str | None = "delta") -> bytes:
        return b"".join(_sse(name, e) for e in events)

    def _tail(self) -> list[dict[str, Any]]:
        path, self.open = self.open, ""
        text = self.ch.flush(path) if path else ""
        return [{"p": path, "o": "append", "v": text}] if text else []

    def _patch(self, patch: dict[str, Any]) -> dict[str, Any]:
        """One patch (or a list of them), with the values back.

        Returns:
            The patch.
        """
        path = patch["p"] if isinstance(patch.get("p"), str) else self.path
        op = patch["o"] if isinstance(patch.get("o"), str) else self.op
        value = patch.get("v")
        if op == "patch" and isinstance(value, list):
            out: list[Any] = []
            for item in value:
                if not isinstance(item, dict):
                    out.append(item)
                    continue
                if self.open and item.get("p") not in (None, self.open):
                    out += self._tail()
                out.append(self._patch(item))
            self.path, self.op = path, op
            return {**patch, "v": out}
        self.path, self.op = path, op
        if isinstance(value, str) and op == "append" and _PART.match(path):
            text = self.ch.push(path, value, said=True)
            self.open = path
            if text and self.spoken:
                text = self.r.take_notice() + text
            return {**patch, "v": text}
        if isinstance(value, dict | list | str):
            new = restore_any(value, self.r.values)
            if isinstance(new, dict) and isinstance(new.get("message"), dict):
                self._opening(new["message"])
            return {**patch, "v": new}
        return patch

    def _opening(self, message: dict[str, Any], *, again: bool = False) -> None:
        """A message begins: the notice opens it when it is the answer and has text already.

        ``again``: every event has the whole message, so each one carries the notice.
        """
        content = message.get("content")
        content = content if isinstance(content, dict) else {}
        self.spoken = (
            (message.get("author") or {}).get("role", "assistant") == "assistant"
            and message.get("recipient", "all") == "all"
            and content.get("content_type", "text") == "text"
        )
        parts = content.get("parts")
        if self.spoken and isinstance(parts, list) and parts and isinstance(parts[0], str):
            if parts[0] and not (again and self.mark):
                self.mark = self.r.take_notice()
            if parts[0]:
                parts[0] = self.mark + parts[0]


# GitHub Copilot (the chat completions format, and inline suggestions)


def _completions_texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """Every message with its tool calls, or the code around the cursor.

    Returns:
        The texts, and whether a notice was taken out of the history.
    """
    found = _Texts()
    stripped = False
    for message in body.get("messages") or []:
        if not isinstance(message, dict):
            continue
        said, key = message, "content"
        if isinstance(message.get("content"), list):  # typed parts: the notice is in the first text
            texts = (
                p for p in message["content"] if isinstance(p, dict) and p.get("type") == "text"
            )
            said, key = next(texts, {}), "text"
        if message.get("role") == "assistant" and isinstance(said.get(key), str):
            new = strip_notice(said[key])
            if new and new != said[key]:
                said[key] = new
                stripped = True
        found.walk(message)
    for key in ("prompt", "suffix"):
        if isinstance(body.get(key), str):
            found.add(body, key)
    return found, stripped


class CompletionsEvents:
    """The chat completions stream (``choices[].delta``), or a suggestion's (``.text``)."""

    def __init__(self, r: Restore) -> None:
        """Start an answer."""
        self.r = r
        self.ch = Channels(r.values, r.said)

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One chunk.

        Returns:
            What goes out for it.
        """
        choices = payload.get("choices") if isinstance(payload, dict) else None
        if not isinstance(choices, list):
            return raw
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            i = choice.get("index")
            ends = bool(choice.get("finish_reason"))
            delta = choice.get("delta")
            if isinstance(delta, dict):
                if isinstance(delta.get("content"), list):
                    self._list(delta["content"], (i, "content"), ends=ends)
                else:
                    self._text(delta, "content", (i, "content"), ends=ends, notice=True)
                calls = delta.get("tool_calls") or []
                if ends:
                    calls = delta["tool_calls"] = [*calls, *self._left(i, calls)]
                    if not calls:
                        delta.pop("tool_calls")
                for call in calls:
                    fn = call.get("function") if isinstance(call, dict) else None
                    if isinstance(fn, dict):
                        key = (i, "call", call.get("index"))
                        self._text(fn, "arguments", key, ends=ends, escape=True)
            elif "text" in choice:
                self._text(choice, "text", (i, "text"), ends=ends)
        return _sse(name, payload)

    def _list(self, parts: list[Any], key: Any, *, ends: bool) -> None:
        """A text in typed parts, as Mistral's reasoning models send it."""
        if ends:
            parts.append({"type": "text", "text": ""})
        last = len(parts) - 1
        for n, p in enumerate(parts):
            if isinstance(p, dict) and p.get("type") == "text":
                self._text(p, "text", key, ends=ends and n == last, notice=True)
        if ends and not parts[-1]["text"]:
            parts.pop()

    def _left(self, choice: Any, calls: list[Any]) -> list[dict[str, Any]]:
        """Tool calls that still hold the start of a placeholder when the answer ends.

        Returns:
            An empty delta for each, to carry what is held.
        """
        here = {c.get("index") for c in calls if isinstance(c, dict)}
        return [
            {"index": key[2], "function": {"arguments": ""}}
            for key in list(self.ch._held)
            if key[0] == choice and key[1] == "call" and key[2] not in here
        ]

    def _text(
        self,
        obj: dict[str, Any],
        field: str,
        key: Any,
        *,
        ends: bool,
        escape: bool = False,
        notice: bool = False,
    ) -> None:
        value = obj.get(field)
        text = (
            self.ch.push(key, value, escape=escape, said=not escape)
            if isinstance(value, str)
            else ""
        )
        if ends:
            text += self.ch.flush(key, escape=escape)
        if text and notice:
            text = self.r.take_notice() + text
        if isinstance(value, str) or text:
            obj[field] = text


def _completion(data: Any, r: Restore) -> Any:
    """An answer that is not streamed, with the values back.

    Returns:
        The answer.
    """
    if r.said is not None and isinstance(data, dict):
        for choice in data.get("choices") or []:
            message = choice.get("message") if isinstance(choice, dict) else None
            if isinstance(message, dict) and isinstance(message.get("content"), str):
                message["content"] = r.said.whole(message["content"], record=True)
    data = restore_any(data, r.values)
    choices = data.get("choices") if isinstance(data, dict) else None
    for choice in choices if isinstance(choices, list) else []:
        message = choice.get("message") if isinstance(choice, dict) else None
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            message["content"] = r.take_notice() + message["content"]
            break
    return data


FORMATS.update({
    CLAUDE_CHAT: Format(_claude_texts, ClaudeChatEvents, _any),
    CHATGPT: Format(_chatgpt_texts, ChatGPTEvents, _any),
    COMPLETIONS: Format(_completions_texts, CompletionsEvents, _completion),
})


class Reread:
    """A saved conversation as the app loads it again (JSON): known placeholders get their values.

    The same two methods as ``masking.Transform``.
    """

    def __init__(
        self,
        values: dict[str, str],
        encoding: str,
        kinds: dict[str, str] | None = None,
        locale: str = "en",
    ) -> None:
        """Start an answer.

        Args:
            values: Placeholder to value.
            encoding: Empty, ``gzip`` or ``deflate``.
            kinds: Placeholder to kind, of those to mark in the person's messages.
            locale: The language of the mark.
        """
        self.texts = Texts(locale=locale)
        self.values = values
        self.kinds = kinds or {}
        self.decompresses = encoding in ("gzip", "deflate")
        self._inflate = (
            zlib.decompressobj(16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS)
            if self.decompresses
            else None
        )
        self._buf = b""
        self._long = False

    def feed(self, chunk: bytes) -> bytes:
        """Take a chunk: held until the end, as one placeholder may cross two.

        Returns:
            Nothing yet (or the bytes, for an answer too long to hold).
        """
        if self._inflate is not None:
            chunk = self._inflate.decompress(chunk)
        self._buf += chunk
        if self._long or len(self._buf) > MAX_JSON:
            self._long = True
            out, self._buf = self._buf, b""
            return out
        return b""

    def finish(self) -> bytes:
        """The answer ended.

        Returns:
            The whole answer.
        """
        data = self._buf + (self._inflate.flush() if self._inflate is not None else b"")
        if self._long:
            return data
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return data
        return restore(self._marked(text), self.values, escape=True).encode()

    def _marked(self, text: str) -> str:
        """The conversation, with what was hidden marked in each message of the person.

        Returns:
            Its JSON (unchanged when nothing was hidden, or in another shape).
        """
        if not self.kinds or not any(t in self.kinds for t in TOKEN.findall(text)):
            return text
        try:
            data = json.loads(text)
        except ValueError:
            return text
        found = False
        for holder, key in _own_messages(data):
            hidden = dict.fromkeys(
                t for t in TOKEN.findall(holder[key]) if t in self.kinds and t in self.values
            )
            holder[key] = marks.within(self.texts, holder[key], hidden)
            found = found or bool(hidden)
        return json.dumps(data) if found else text


def _own_messages(data: Any) -> list[tuple[Any, Any]]:
    """The texts the person wrote in a saved conversation of claude.ai or ChatGPT.

    Returns:
        Where each one is: its holder, and its key.
    """
    out: list[tuple[Any, Any]] = []
    if not isinstance(data, dict):
        return out
    for m in data.get("chat_messages") or []:
        if isinstance(m, dict) and m.get("sender") == "human":
            content = m.get("content")
            texts = [p for p in content or [] if isinstance(p, dict)] if content else []
            out += [(h, "text") for h in (m, *texts) if isinstance(h.get("text"), str)]
    mapping = data.get("mapping")
    for node in mapping.values() if isinstance(mapping, dict) else ():
        m = node.get("message") if isinstance(node, dict) else None
        if isinstance(m, dict) and (m.get("author") or {}).get("role") == "user":
            parts = (m.get("content") or {}).get("parts")
            if isinstance(parts, list):
                out += [(parts, i) for i, p in enumerate(parts) if isinstance(p, str)]
    return out
