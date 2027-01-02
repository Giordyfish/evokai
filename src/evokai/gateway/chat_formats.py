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

from evokai.gateway import defined, marks
from evokai.gateway.actions import Said
from evokai.gateway.chatgpt_stream import ChatGPTEvents, saved, without_plain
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
    _unlock,
    covered,
    loose,
    restore,
    restore_any,
    restore_said,
    runs_commands,
    strip_notice,
)

CLAUDE_CHAT = "claude_chat"
CHATGPT = "chatgpt"
CHATGPT_GUEST = "chatgpt_guest"
ELSEWHERE = "answer_elsewhere"
"""A message whose answer comes on another request (``evokai.gateway.chat_answers``)."""
COMPLETIONS = "completions"


def _unmark(holder: Any, key: Any) -> bool:
    """Take ``marks.covered`` out of a message.

    Returns:
        Whether it was there.
    """
    said = holder[key] if isinstance(holder, list) else holder.get(key)
    if not isinstance(said, str) or (new := marks.without_under(said)) == said:
        return False
    holder[key] = new
    return True


# claude.ai

_CLAUDE_OWN = frozenset({
    "attachments",
    "completion_request_id",
    "effort",
    "files",
    "locale",
    "model",
    "personalized_styles",
    "prompt",
    "rendering_mode",
    "thinking_mode",
    "timezone",
    "tools",
    "turn_message_uuids",
})
"""Fields of a message of claude.ai read one by one, or that its page writes by itself."""
_ATTACHED_OWN = frozenset({"extracted_content", "file_name", "file_type"})


def claude_beside(body: dict[str, Any], found: _Texts | None = None) -> _Texts:
    """Every other text of a message of claude.ai, also in a field that did not exist before.

    Args:
        body: The request.
        found: Where they are added (default: a new one).

    Returns:
        It.
    """
    found = _Texts() if found is None else found
    for key, value in body.items():
        if isinstance(value, dict | list) and key not in _CLAUDE_OWN:
            found.walk(value)
        elif isinstance(value, str) and key not in _CLAUDE_OWN:
            found.add(body, key, always=True)
    for a in body.get("attachments") or []:
        for key, value in a.items() if isinstance(a, dict) else ():
            if isinstance(value, str) and key not in _ATTACHED_OWN:
                found.add(a, key, always=True)
    return found


def _claude_texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """The prompt, the attachments' text and names, and the person's own styles.

    Returns:
        The texts, and whether the mark was taken out of a message edited and sent again.
    """
    found = _Texts()
    marked = _unmark(body, "prompt")
    if isinstance(body.get("prompt"), str):
        found.add(body, "prompt", always=True)
    for a in body.get("attachments") or []:
        if isinstance(a, dict):
            for key in ("extracted_content", "file_name"):
                if key in a:
                    found.add(a, key, always=True)
    for style in body.get("personalized_styles") or []:
        if isinstance(style, dict) and isinstance(style.get("prompt"), str):
            found.add(style, "prompt", always=True)
    claude_beside(body, found)
    found.defined = defined.texts(body)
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


_APP = frozenset({
    "action",
    "asset_pointer",
    "author",
    "channel",
    "client_contextual_info",
    "client_prepare_state",
    "content_type",
    "conversation_mode",
    "conversation_origin",
    "id",
    "kind",
    "library_file_id",
    "mime_type",
    "mimeType",
    "model",
    "recipient",
    "role",
    "selected_github_repos",
    "selected_sources",
    "serialization_metadata",
    "source",
    "status",
    "supported_encodings",
    "system_hints",
    "thinking_effort",
    "timezone",
    "turnstile",
    "type",
})
"""Fields of ChatGPT's page that are its own: names, numbers, what its page can do."""
_OWN = re.compile(r"(?:^|_)(?:id|ids|token|state|hash|version|slug|override)$|[a-z]Ids?$")


def _written(found: _Texts, value: Any) -> None:
    """Every text of a value but the app's own: also in a field that did not exist before."""
    for k in list(value) if isinstance(value, dict) else range(len(value)):
        if isinstance(k, str) and (k in _APP or _OWN.search(k)):
            continue
        if isinstance(value[k], dict | list):
            _written(found, value[k])
        elif isinstance(value[k], str):
            found.add(value, k, always=True)


_WORD = re.compile(r"(?!\D*(?:\d\D*){7})[\w$.:/-]{1,40}")
"""A word an app says to its server, such as ``auto``."""


def beside(body: dict[str, Any], *, clear: bool = False) -> list[str]:
    """What the messages of a ChatGPT request say out of their parts, such as a quoted passage.

    Args:
        body: The request.
        clear: Take it out: the message is refused.

    Returns:
        The texts.
    """
    found = _Texts()
    _written(found, {k: v for k, v in body.items() if k != "messages"})
    said = _Texts()
    for one in body.get("messages") or []:
        _written(said, one.get("metadata") or {} if clear else {**one, "content": None})
    if clear:
        for obj, key, *_ in said.refs:
            obj[key] = obj[key] if _WORD.fullmatch(obj[key]) else ""
    return [t for t in [*found.texts(), *said.texts()] if t and not _WORD.fullmatch(t)]


def _chatgpt_texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """What the messages sent hold (the new one; the history stays on ChatGPT's servers).

    A passage of an answer somebody quotes is beside their words, and has the values the page shows.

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
    _written(found, body)
    return found, marked


def _guest_texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """What a visitor without an account wrote, and every other text of the form.

    The earlier messages are among them: the page may send them again, with the values and the
    marks it shows.

    Returns:
        The texts, and whether a mark was taken out of them.
    """
    found = _Texts()
    marked = _unmark(body, "prompt")
    if isinstance(body.get("prompt"), str):
        found.add(body, "prompt", always=True)
    rest: list[str] = body.get("rest") or []
    for i, text in enumerate(rest):
        new = without_plain(marks.without_under(strip_notice(text)))
        if new != text:
            rest[i] = new
            marked = True
        found.add(rest, i, always=True)
    return found, marked


# GitHub Copilot (the chat completions format, and inline suggestions)


def _completions_texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """Every message with its tool calls, or the code around the cursor.

    Returns:
        The texts, and whether a notice was taken out of the history.
    """
    found = _Texts()
    stripped = False
    rows = body.get("messages")
    for message in rows if isinstance(rows, list) else ():
        if not isinstance(message, dict):
            continue
        said, key = message, "content"
        if isinstance(message.get("content"), list):  # typed parts: the notice is in the first text
            texts = (
                p for p in message["content"] if isinstance(p, dict) and p.get("type") == "text"
            )
            said, key = next(texts, {}), "text"
        if message.get("role") == "assistant" and _unlock(message):
            stripped = True
        if message.get("role") == "assistant" and isinstance(said.get(key), str):
            new = strip_notice(said[key])
            if new and new != said[key]:
                said[key] = new
                stripped = True
        found.walk(message)
    found.more(loose(body, "messages"))
    found.defined = defined.texts(body)
    return found, stripped


class CompletionsEvents:
    """The chat completions stream (``choices[].delta``), or a suggestion's (``.text``)."""

    def __init__(self, r: Restore) -> None:
        """Start an answer."""
        self.r = r
        self.ch = Channels(r.values, r.said, lock=r.lock)
        self._runs: set[Any] = set()
        """The actions whose tool runs commands."""
        self._custom: set[Any] = set()
        """The ones of a tool that takes a text."""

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
                    if isinstance(call, dict):
                        self._call(call, (i, "call", call.get("index")), ends=ends)
                older = (i, "call", None)
                if ends and older in self.ch._held:
                    delta.setdefault("function_call", {"arguments": ""})
                if isinstance(delta.get("function_call"), dict):
                    self._call({"function": delta["function_call"]}, older, ends=ends)
            elif "text" in choice:
                self._text(choice, "text", (i, "text"), ends=ends)
        return _sse(name, payload)

    def _call(self, call: dict[str, Any], key: Any, *, ends: bool) -> None:
        """A piece of an action: its arguments are JSON, or the text of a tool that takes one."""
        for shape, field, escape in (("function", "arguments", True), ("custom", "input", False)):
            said = call.get(shape)
            if isinstance(said, dict):
                if runs_commands(said.get("name")):
                    self._runs.add(key)
                self._text(said, field, key, ends=ends, escape=escape, action=True)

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
            {"index": key[2], "custom": {"input": ""}}
            if key in self._custom
            else {"index": key[2], "function": {"arguments": ""}}
            for key in list(self.ch._held)
            if key[:2] == (choice, "call") and key[2] is not None and key[2] not in here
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
        action: bool = False,
    ) -> None:
        value, runs = obj.get(field), key in self._runs
        if action and not escape:
            self._custom.add(key)
        text = (
            self.ch.push(key, value, escape=escape, said=not action, runs=runs)
            if isinstance(value, str)
            else ""
        )
        if ends:
            text += self.ch.flush(key, escape=escape, runs=runs)
        if text and notice:
            text = self.r.take_notice() + text
        if isinstance(value, str) or text:
            obj[field] = text


def _completion(data: Any, r: Restore) -> Any:
    """An answer that is not streamed, with the values back.

    Returns:
        The answer.
    """
    choices = data.get("choices") if isinstance(data, dict) else None
    texts: list[tuple[Any, Any, str]] = []
    """Where each text a person reads is, and it: its values have a way of their own."""
    for choice in choices if isinstance(choices, list) else []:
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(message, dict):
            if isinstance(choice, dict) and isinstance(choice.get("text"), str):
                choice["text"] = r.text(choice["text"], record=True)
            continue
        said = message.get("content")
        if isinstance(said, str):
            texts.append((message, "content", r.text(said, record=True)))
        parts = said if isinstance(said, list) else []
        texts += [
            (p, "text", r.text(p["text"], record=True))
            for p in parts
            if isinstance(p, dict) and isinstance(p.get("text"), str)
        ]
        for key, value in message.items():
            if key in ("tool_calls", "function_call"):
                message[key] = _calls(value, r)
            elif key != "content":
                message[key] = restore_any(value, r.values, said=True)
    for n, (holder, key, text) in enumerate(texts):
        holder[key] = (r.take_notice() if not n else "") + text
    return data


def _calls(value: Any, r: Restore) -> Any:
    """The actions of a message, with the values back.

    Returns:
        Them.
    """
    if isinstance(value, list):
        return [_calls(v, r) for v in value]
    named = value if isinstance(value, dict) else {}
    named = named.get("function") or named.get("custom") or named
    runs = isinstance(named, dict) and runs_commands(named.get("name"))
    return restore_any(value, r.values, runs=runs)


FORMATS.update({
    CLAUDE_CHAT: Format(_claude_texts, ClaudeChatEvents, _any),
    CHATGPT: Format(_chatgpt_texts, ChatGPTEvents, _any),
    CHATGPT_GUEST: Format(_guest_texts, ChatGPTEvents, _any),
    ELSEWHERE: Format(_guest_texts, ChatGPTEvents, _any),
    COMPLETIONS: Format(_completions_texts, CompletionsEvents, _completion),
})


_ADDRESS = re.compile(r"\s*(?:https?:)?//", re.IGNORECASE)


class Reread:
    """A saved conversation as the app loads it again (JSON): known placeholders get their values.

    The same two methods as ``masking.Transform``.
    """

    def __init__(
        self,
        values: dict[str, str],
        encoding: str,
        *,
        lock: bool = False,
        said: Said | None = None,
    ) -> None:
        """Start an answer.

        Args:
            values: Placeholder to value.
            encoding: Empty, ``gzip`` or ``deflate``.
            lock: Whether the answers' values get a lock (``marks.Locks``).
            said: What the policy takes out of an answer's text, as when it came.
        """
        self.said = said
        self.lock = lock
        self.values = values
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
        """The conversation, with what was hidden still covered in each message of the person.

        Returns:
            Its JSON (unchanged when nothing was hidden, or in another shape).
        """
        marked = getattr(self.values, "marked", {})
        if self.said is None and not TOKEN.search(text) and not any(i in text for i in marked):
            return text
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            return text
        found = False
        for holder, key in _own_messages(data):
            new = covered(holder[key])
            found = found or new != holder[key]
            holder[key] = new
        for holder, key in _answers(data):
            new = holder[key] if self.said is None else self.said.whole(holder[key])
            new = restore_said(new, self.values, marks.Locks(), lock=self.lock, again=True)
            found = found or new != holder[key]
            holder[key] = new
        for message in _of_chatgpt(data, "assistant"):
            found = saved(message, self.values, lock=self.lock, said=self.said) or found
        found = (isinstance(data, dict | list) and self._addresses(data)) or found
        return json.dumps(data) if found else text

    def _addresses(self, value: Any) -> bool:
        """Leave the placeholders in the fields that are an address, such as a source's.

        Returns:
            Whether there was one.
        """
        found = False
        for k in list(value) if isinstance(value, dict) else range(len(value)):
            v = value[k]
            if isinstance(v, dict | list):
                found = self._addresses(v) or found
            elif isinstance(v, str) and _ADDRESS.match(v) and TOKEN.search(v):
                value[k] = restore_said(v, self.values, marks.Locks(), lock=False, again=True)
                found = True
        return found


def _own_messages(data: Any) -> list[tuple[Any, Any]]:
    """The texts the person wrote in a saved conversation of claude.ai or ChatGPT.

    Returns:
        Where each one is: its holder, and its key.
    """
    return _messages(data, "human", "user")


def _answers(data: Any) -> list[tuple[Any, Any]]:
    """The answers a person reads in such a conversation: not a tool's call, nor its code.

    Returns:
        Where each text is: its holder, and its key.
    """
    return _messages(data, "assistant", "assistant")


def _of_chatgpt(data: Any, role: str) -> list[dict[str, Any]]:
    """The messages of a role in ChatGPT's conversation: a tree, or (since 12/2026) a list.

    Returns:
        Them, without those meant for a tool.
    """
    if not isinstance(data, dict):
        return []
    tree, flat = data.get("mapping"), data.get("messages")
    found = (
        [n.get("message") for n in tree.values() if isinstance(n, dict)]
        if isinstance(tree, dict)
        else []
    )
    found += flat if isinstance(flat, list) else []
    return [
        m
        for m in found
        if isinstance(m, dict)
        and isinstance(author := m.get("author"), dict)
        and author.get("role") == role
        and m.get("recipient", "all") == "all"
    ]


def _messages(data: Any, sender: str, role: str) -> list[tuple[Any, Any]]:
    out: list[tuple[Any, Any]] = []
    if not isinstance(data, dict):
        return out
    for m in data.get("chat_messages") or []:
        if isinstance(m, dict) and m.get("sender") == sender:
            content = m.get("content")
            texts = [p for p in content or [] if isinstance(p, dict)] if content else []
            out += [(h, "text") for h in (m, *texts) if isinstance(h.get("text"), str)]
    for m in _of_chatgpt(data, role):
        parts = (m.get("content") or {}).get("parts")
        if isinstance(parts, list):
            out += [(parts, i) for i, p in enumerate(parts) if isinstance(p, str)]
    return out
