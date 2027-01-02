"""The Gemini API's format (``generateContent``) for masking and the controls.

A conversation is ``contents``: turns of ``user`` and ``model`` with ``parts`` (a text, a function
call, its response, bytes). A streamed answer is a series of whole answers, each with the parts
that follow; a function call is always in one of them. The API reads its fields in camel case and
in snake case, so both are read here: a name written the other way must not go unmasked.
"""

from __future__ import annotations

from typing import Any

from evokai.gateway import defined, marks
from evokai.gateway.masking import (
    FORMATS,
    Channels,
    Format,
    Restore,
    _sse,
    _Texts,
    restore_any,
    runs_commands,
    strip_notice,
)

GEMINI = "gemini"
_SIGNED = frozenset({"thoughtsignature", "thought"})
_PLAIN = frozenset({"videometadata", "mediaresolution"})
_SETTINGS = frozenset({
    "cachedcontent",
    "contents",
    "generatecontentrequest",
    "generationconfig",
    "model",
    "safetysettings",
    "systeminstruction",
    "toolconfig",
    "tools",
})
"""Fields of a request that say how to answer, or are read on their own."""
_BYTES = {"inlinedata": "image", "filedata": "file"}


def _name(key: str) -> str:
    return key.replace("_", "").lower()


def _field(holder: Any, name: str) -> tuple[str, Any]:
    """A field by its name in either spelling.

    Returns:
        The key as it is written, and the value (an empty key when there is none).
    """
    for k, v in holder.items() if isinstance(holder, dict) else []:
        if isinstance(k, str) and _name(k) == name:
            return k, v
    return "", None


def _parts(content: Any) -> list[dict[str, Any]]:
    parts = content.get("parts") if isinstance(content, dict) else content
    if isinstance(parts, dict):
        parts = [parts]
    return [p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else []


def _thinks(part: dict[str, Any]) -> bool:
    return part.get("thought") is True and not _field(part, "functioncall")[0]


def _signed(part: dict[str, Any], role: Any) -> bool:
    """Whether a part of a request is a thought of the model that may not change.

    Returns:
        False for one the person's turn calls a thought, or with no signature: it is read.
    """
    return role == "model" and _thinks(part) and bool(_field(part, "thoughtsignature")[1])


def _part(found: _Texts, part: dict[str, Any], role: Any = None) -> None:
    if _signed(part, role):
        return
    for k, v in list(part.items()):
        name = _name(k)
        if name in _SIGNED or name in _PLAIN:
            continue
        if name in _BYTES:
            found.unread[_BYTES[name]] += 1
        elif name in ("functioncall", "functionresponse"):
            for inner in ("args", "response"):
                key, value = _field(v, inner)
                if isinstance(value, dict | list):
                    found.walk(value, free=True)
                elif key:
                    found.add(v, key)
            for p in _parts(v):
                _part(found, p)
        elif isinstance(v, dict | list):
            found.walk(v, free=True)
        else:
            found.add(part, k)


def _texts(body: dict[str, Any]) -> tuple[_Texts, bool]:
    """The texts of a request, its history without the notices.

    Returns:
        The texts, and whether a notice was taken out.
    """
    found = _Texts()
    stripped = False
    key, system = _field(body, "systeminstruction")
    if isinstance(system, str):
        found.add(body, key)
    for p in _parts(system):
        _part(found, p)
    inner = _field(body, "generatecontentrequest")[1]
    if isinstance(inner, dict):  # what a count of tokens may hold in place of the contents
        more, stripped = _texts(inner)
        found.more(more)
    for k, v in body.items():
        if _name(k) in _SETTINGS:
            continue
        if isinstance(v, dict | list):
            found.walk(v, free=True)
        elif isinstance(v, str):
            found.add(body, k)
    for content in body.get("contents") or []:
        parts = _parts(content)
        role = content.get("role") if isinstance(content, dict) else None
        if isinstance(content, dict) and content.get("role") == "model":
            for p in parts:
                if isinstance(p.get("text"), str) and marks.LOCK in p["text"]:
                    p["text"], stripped = marks.unlocked(p["text"]), True
            for p in parts:
                if isinstance(p.get("text"), str) and not _thinks(p):
                    new = strip_notice(p["text"])
                    if new and new != p["text"]:
                        p["text"] = new
                        stripped = True
                    break
        for p in parts:
            _part(found, p, role)
    found.defined += defined.texts(body)
    return found, stripped


def readable(body: dict[str, Any]) -> bool:
    """Whether a request has the shape masking reads: anything else must not go on.

    Returns:
        True for a list of turns, each with its parts, and no field written twice; also for a whole
        request inside another, as a count of tokens may have it.
    """
    contents = body.get("contents")
    key, inner = _field(body, "generatecontentrequest")
    if key:
        if not isinstance(inner, dict) or not readable(inner):
            return False
        contents = [] if contents is None else contents
    if not isinstance(contents, list) or len({_name(k) for k in body}) != len(body):
        return False
    for c in contents:
        parts = c.get("parts", []) if isinstance(c, dict) else None
        if isinstance(parts, dict):
            continue
        if not isinstance(parts, list) or not all(isinstance(p, dict) for p in parts):
            return False
    return True


def _bytes(part: dict[str, Any]) -> dict[str, Any] | None:
    """A part with a picture or a file in it, or with its address, as a block of Messages.

    Returns:
        The block, with what tells it from another; None for a part that is read.
    """
    if _field(part, "inlinedata")[0]:
        held = _field(part, "inlinedata")[1]
        data = _field(held, "data")[1] if isinstance(held, dict) else held
        source = {"type": "base64", "data": data}
        return {"type": "image", "source": source}
    if _field(part, "filedata")[0]:
        return {"type": "input_file", "file_id": _field(part, "filedata")[1]}
    return None


def as_messages(body: dict[str, Any]) -> dict[str, Any]:
    """The conversation as Anthropic Messages, for the checks that only read it.

    Returns:
        ``messages`` (the strings are the request's own).
    """
    inner = _field(body, "generatecontentrequest")[1]
    messages = as_messages(inner)["messages"] if isinstance(inner, dict) else []
    for content in body.get("contents") or []:
        blocks: list[dict[str, Any]] = []
        for p in _parts(content):
            if content.get("role") == "model" and _thinks(p):
                continue
            _, call = _field(p, "functioncall")
            _, result = _field(p, "functionresponse")
            if isinstance(call, dict):
                args = _field(call, "args")[1]
                blocks.append({
                    "type": "tool_use",
                    "name": str(call.get("name") or ""),
                    "input": args if args is not None else {},
                })
            elif isinstance(result, dict):
                found = _Texts()
                _part(found, p)
                inside: list[dict[str, Any]] = [{"type": "text", "text": t} for t in found.texts()]
                inside += [b for x in _parts(result) if (b := _bytes(x)) is not None]
                blocks.append({"type": "tool_result", "content": inside})
            elif (held := _bytes(p)) is not None:
                blocks.append(held)
            else:
                found = _Texts()
                _part(found, p)
                blocks += [{"type": "text", "text": t} for t in found.texts()]
        role = "assistant" if content.get("role") == "model" else "user"
        messages.append({"role": role, "content": blocks})
    return {"messages": messages}


def results(body: dict[str, Any]) -> list[tuple[Any, Any]]:
    """Where a request holds what tools returned.

    Returns:
        (container, key) of each text.
    """
    found = _Texts()
    for content in body.get("contents") or []:
        for p in _parts(content):
            response = _field(_field(p, "functionresponse")[1], "response")[1]
            if isinstance(response, dict | list):
                found.walk(response, free=True)
    return [(o, k) for o, k in found.refs if isinstance(o[k], str)]


def add_instructions(body: dict[str, Any], text: str) -> bool:
    """Add standing instructions after the tool's own, in place.

    Returns:
        True.
    """
    key, system = _field(body, "systeminstruction")
    own = [{"text": system}] if isinstance(system, str) else _parts(system)
    rest = system if isinstance(system, dict) else {}
    body[key or "systemInstruction"] = {**rest, "parts": [*own, {"text": text}]}
    return True


class GeminiEvents:
    """Puts the values back in a streamed answer."""

    def __init__(self, r: Restore) -> None:
        """Start an answer."""
        self.r = r
        self.ch = Channels(r.values, r.said, lock=r.lock)

    def event(self, name: str | None, payload: Any, raw: bytes) -> bytes:
        """One piece of the answer.

        Returns:
            What goes out for it.
        """
        return _sse(name, payload) if self.read(payload) else raw

    def read(self, payload: Any, *, last: bool = False) -> bool:
        """Put the values back in one piece, in place (``last``: nothing follows it).

        Returns:
            Whether it holds an answer.
        """
        candidates = payload.get("candidates") if isinstance(payload, dict) else None
        if not isinstance(candidates, list) or not candidates:
            return False
        for c in candidates:
            if not isinstance(c, dict):
                continue
            at = c.get("index") or 0
            content = c.get("content")
            parts: list[Any] = []
            for p in _parts(content):
                if isinstance(p.get("text"), str) and not _thinks(p):
                    text = self._said(self.ch.push(at, p["text"], said=True))
                    if text or len(p) > 1:
                        parts.append({**p, "text": text})
                    continue
                if not _thinks(p):
                    if tail := self._said(self.ch.flush(at)):
                        parts.append({"text": tail})
                    call = _field(p, "functioncall")[1]
                    runs = isinstance(call, dict) and runs_commands(call.get("name"))
                    p = restore_any(p, self.r.values, runs=runs)
                parts.append(p)
            if (last or c.get("finishReason")) and (tail := self._said(self.ch.flush(at))):
                parts.append({"text": tail})
            if isinstance(content, dict) or parts:
                own = content if isinstance(content, dict) else {"role": "model"}
                c["content"] = {**own, "parts": parts} if parts or "parts" in own else own
        return True

    def _said(self, text: str) -> str:
        return self.r.take_notice() + text if text else ""


def _whole(data: Any, r: Restore) -> Any:
    """An answer that is not a stream of events, with the values back.

    Returns:
        The answer (a list of pieces when the stream was asked as JSON).
    """
    events = GeminiEvents(r)
    pieces = data if isinstance(data, list) else [data]
    for i, piece in enumerate(pieces):
        events.read(piece, last=i == len(pieces) - 1)
    return data


FORMATS[GEMINI] = Format(_texts, GeminiEvents, _whole)
