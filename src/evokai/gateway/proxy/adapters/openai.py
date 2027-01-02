"""OpenAI: Codex (CLI, IDE, desktop app) with a ChatGPT login, the OpenAI API, ChatGPT's chat.

- ``openai.codex_ws``: the WebSocket ``chatgpt.com/backend-api/codex/responses`` (and the OpenAI
  API's ``api.openai.com/v1/responses``). Each ``response.create`` message from Codex is one model
  request: its new items (the person's input and the tool outputs since the model's last item) are
  checked. A refusal **rewrites** the message: the person's input becomes the instruction to repeat
  the refusal and an offending tool output becomes a notice carrying it, so the real model answers
  and Codex shows the refusal as its reply (the conversation goes on). A refusal before the checks
  (format, account, organisation) drops the message and answers Codex itself with a synthetic event
  sequence in the public Responses streaming format. Measured; verified with the Codex CLI 0.167.2.
- ``openai.responses_http``: ``POST chatgpt.com/backend-api/codex/responses`` and
  ``POST api.openai.com/v1/responses`` (Codex without WebSocket, other Responses clients). A
  refusal is a **synthetic answer** in the public Responses format (SSE when ``stream``, JSON
  otherwise), as the base URL door reads it. Tested with fixtures.
- ``openai.chatgpt``: ``POST chatgpt.com/backend-api/conversation`` (ChatGPT on the web and the
  desktop app). The newest user message's text parts are checked and, on a refusal, rewritten to
  the instruction. The answer comes back in the request, on the WebSocket of ``ws.chatgpt.com``
  (``openai.chatgpt_ws``), or on both.
- ``openai.chatgpt_guest``: the form somebody without an account sends. Measured.

Identity: every request carries the ChatGPT login's JWT, whose claims name the user, the e-mail
and the ChatGPT account (``evokai.gateway.proxy.identity.openai_identity``).
"""

from __future__ import annotations

import copy
import json
import re
import time
import uuid
from collections import Counter
from typing import Any, ClassVar
from urllib.parse import parse_qsl, urlencode

from evokai.gateway import chat_formats, checks, wire
from evokai.gateway.proxy.adapters.base import (
    Adapter,
    Answer,
    FormatUnknown,
    Frame,
    FrameAdapter,
    Inspection,
    Request,
    Rewrite,
    Verdict,
    json_answer,
)
from evokai.gateway.proxy.identity import Claims, Key, openai_identity
from evokai.gateway.proxy.texts import Texts

CHATGPT = "chatgpt.com"
CHATGPT_SOCKET = "ws.chatgpt.com"
CHATGPT_ENCODING = "x-openai-web-sse-compression"
"""A header of the site: it asks for a compressed answer, whatever ``accept-encoding`` says."""
API = "api.openai.com"
CODEX_PATH = "/backend-api/codex/responses"
API_PATH = "/v1/responses"
CONVERSATION_PATHS = frozenset({
    "/backend-api/conversation",
    "/backend-api/f/conversation",
    "/backend-anon/conversation",  # without an account
    "/backend-anon/f/conversation",
})
GUEST_PATH = "/unauth-mweb/conversation/updates"
RESUME = re.compile(r"^/backend-(?:api|anon)/f/conversation/resume$")
"""An answer cut half way, from where it stopped."""
SOCKET_ADDRESS = re.compile(r"^/backend-(?:api|anon)/celsius/ws/user$")
"""Tells the app the address of its WebSocket."""
_ENDS = {
    "response.completed": "forwarded",
    "response.incomplete": "forwarded",
    "response.failed": "upstream_error",
    "error": "upstream_error",
}


def _key(req: Request) -> Key | None:
    found = openai_identity(req.header("authorization"))
    return found[0] if found else None


def _claims(req: Request) -> Claims | None:
    found = openai_identity(req.header("authorization"))
    return found[1] if found else None


def _responses_body(data: Any) -> dict[str, Any]:
    """A Responses request, checked for the fields the checks read.

    Returns:
        The body.

    Raises:
        FormatUnknown: No input, or a model that is not a string.
    """
    if not isinstance(data, dict) or not isinstance(data.get("input"), list | str):
        raise FormatUnknown("no input list")
    if not isinstance(data.get("model", ""), str):
        raise FormatUnknown("model is not a string")
    return data


def response_events(model: str, text: str) -> list[dict[str, Any]]:
    """A whole answer saying the text, as the public Responses streaming events.

    Returns:
        The events, from ``response.created`` to ``response.completed``.
    """
    rid = "resp_evokai_" + uuid.uuid4().hex[:24]
    mid = "msg_evokai_" + uuid.uuid4().hex[:24]
    response: dict[str, Any] = {
        "id": rid,
        "object": "response",
        "created_at": int(time.time()),
        "status": "in_progress",
        "model": model,
        "output": [],
        "usage": None,
    }
    item = {"id": mid, "type": "message", "status": "in_progress", "role": "assistant"}
    part = {"type": "output_text", "text": text, "annotations": []}
    done = {**item, "status": "completed", "content": [part]}
    at = {"item_id": mid, "output_index": 0, "content_index": 0}
    usage = {
        "input_tokens": 0,
        "input_tokens_details": {"cached_tokens": 0},
        "output_tokens": 0,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": 0,
    }
    events: list[dict[str, Any]] = [
        {"type": "response.created", "response": response},
        {"type": "response.in_progress", "response": response},
        {"type": "response.output_item.added", "output_index": 0, "item": {**item, "content": []}},
        {"type": "response.content_part.added", **at, "part": {**part, "text": ""}},
        {"type": "response.output_text.delta", **at, "delta": text},
        {"type": "response.output_text.done", **at, "text": text},
        {"type": "response.content_part.done", **at, "part": part},
        {"type": "response.output_item.done", "output_index": 0, "item": done},
        {
            "type": "response.completed",
            "response": {**response, "status": "completed", "output": [done], "usage": usage},
        },
    ]
    for n, event in enumerate(events):
        event["sequence_number"] = n
    return events


def synthetic(model: str, text: str, *, stream: bool) -> Answer:
    """An answer in the public Responses format, saying the text.

    Returns:
        The answer (200): SSE when ``stream``, else the response object.
    """
    events = response_events(model or "gpt", text)
    if not stream:
        return json_answer(200, events[-1]["response"], **{"x-evokai-proxy": "refused"})
    body = b"".join(
        f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n".encode()
        for e in events
    )
    return Answer(
        200,
        {
            "content-type": "text/event-stream; charset=utf-8",
            "cache-control": "no-cache",
            "x-evokai-proxy": "refused",
        },
        body,
    )


_LEFT = "left"
"""An item after the person's last one: the tool put it there, as if the model had said it."""
_FIELD = "field"
"""The texts a request has beside its items."""


def _new_parts(data: dict[str, Any]) -> tuple[list[tuple[int, str, str]], str]:
    """What is new in a Responses request, part by part, and all together.

    Returns:
        (index in ``input``, kind, text) of each part, and the text of ``checks.openai_new_text``.
    """
    items = checks.openai_new_items(data)
    entries = data.get("input")
    if isinstance(entries, list):
        last = max((i for i, it in enumerate(entries) if checks._from_person(it)), default=-1)
        items += [
            (i, _LEFT, "\n".join(checks._strings([entries[i]])))
            for i in range(last + 1, len(entries))
            if last >= 0
        ]
    beside = checks.openai_new_parts({**data, "input": []})
    if beside:
        items.append((-1, _FIELD, "\n".join(beside)))
    return items, "\n".join(text for _, _, text in items if text)


def rewrite_items(
    data: dict[str, Any], offending: set[int] | None, texts: Texts, refusal: str
) -> dict[str, Any]:
    """A Responses request whose offending new items say the refusal instead.

    The person's input becomes the instruction to repeat the refusal; a tool output becomes a
    notice that carries the same instruction. What the tool put after them, or beside them, goes.

    Args:
        data: The request.
        offending: Which new items break the policy (None: every one).
        texts: The gateway's texts.
        refusal: What the person reads.

    Returns:
        The new request.
    """
    data = copy.deepcopy(data)
    items, _ = _new_parts(data)
    entries: Any = data.get("input")
    gone: list[int] = []
    for n, (i, kind, _) in enumerate(items):
        if offending is not None and n not in offending:
            continue
        if kind == _LEFT:
            gone.append(i)
        elif kind == _FIELD:
            data.pop("metadata", None)
            if isinstance(data.get("prompt"), dict):
                data["prompt"].pop("variables", None)
        elif i < 0:
            data["input"] = texts.instruction(refusal)
        elif kind == "user":
            entries[i]["content"] = [{"type": "input_text", "text": texts.instruction(refusal)}]
        else:
            entries[i]["output"] = texts.get("tool_notice", refusal=refusal)
    for i in reversed(gone):
        del entries[i]
    if offending is not None and offending <= {n for n, x in enumerate(items) if x[1] in _MORE}:
        # None of the person's words changed, and the refusal has to be said somewhere.
        entries = [data["input"]] if isinstance(data["input"], str) else data["input"]
        said = [{"type": "input_text", "text": texts.instruction(refusal)}]
        data["input"] = [
            {"type": "message", "role": "user", "content": e} if isinstance(e, str) else e
            for e in entries
        ] + [{"type": "message", "role": "user", "content": said}]
    return data


_MORE = (_LEFT, _FIELD)


_CREATES = ("response.create", "response.append")
_CONTROL = ("response.cancel", "response.processed")
"""The messages with which Codex says what it did: they name an answer, and nothing else."""
_STEP = re.compile(r"[a-z_]{1,40}(?:\.[a-z_]{1,40}){0,3}")
_CONTROL_FIELDS = frozenset({"type", "event_id", "response_id"})


class CodexSocket(FrameAdapter):
    """``response.create`` messages on Codex's Responses WebSocket."""

    name: ClassVar[str] = "openai.codex_ws"
    provider: ClassVar[str] = "openai"
    gateway_provider: ClassVar[str] = "openai"
    masks: ClassVar[str] = "responses"
    asks: ClassVar[bool] = True
    event_surface: ClassVar[str] = "codex"

    def matches(self, host: str, path: str) -> bool:
        """Whether this adapter reads a WebSocket.

        Returns:
            True for the Codex backend's and the OpenAI API's Responses WebSocket.
        """
        return (host == CHATGPT and path == CODEX_PATH) or (host == API and path == API_PATH)

    def key(self, upgrade: Request) -> Key | None:
        """The ChatGPT login of the request that opened the WebSocket.

        Returns:
            The key, or None.
        """
        return _key(upgrade)

    def claims(self, upgrade: Request) -> Claims | None:
        """The account the login's JWT names.

        Returns:
            The claims, or None.
        """
        return _claims(upgrade)

    def proves(self, upgrade: Request, content: bytes) -> bool:  # ruff: ignore[unused-method-parameter]
        """An answer began: only a valid login gets one.

        Returns:
            True for ``response.created``.
        """
        if b'"response.created"' not in content:
            return False
        try:
            data = json.loads(content)
        except ValueError:
            return False
        return isinstance(data, dict) and data.get("type") == "response.created"

    def inspect(self, content: bytes) -> Inspection | None:
        """A ``response.create`` message's new items.

        A warm-up (``generate: false``, no output) is not a model request, but what it holds goes
        to the provider all the same: it is read, and masked, as any other.

        Returns:
            What to check, or None for a message that only says what the app did.

        Raises:
            FormatUnknown: It is not JSON, or not one of the messages Codex sends.
        """
        try:
            data = json.loads(content)
        except (ValueError, RecursionError) as e:
            raise FormatUnknown("a message that is not JSON") from e
        kind = data.get("type") if isinstance(data, dict) else None
        if kind in _CONTROL and all(k in _CONTROL_FIELDS for k in data):
            return None
        if kind not in _CREATES and list(data) == ["type"] and _STEP.fullmatch(str(kind)):
            return None
        if kind not in _CREATES:
            raise FormatUnknown("a message of another type")
        data = _responses_body(data)
        items, text = _new_parts(data)
        warm = data.get("generate") is False and not text
        if warm and not data["input"] and not data.get("instructions"):
            return None
        return Inspection(
            text=text,
            model=str(data.get("model") or ""),
            count=warm,
            record=not warm,
            usage=not warm,
            surface="codex",
            data=data,
            parts=[t for _, _, t in items],
        )

    def refuse(self, content: bytes, found: Inspection, texts: Texts, notice: str) -> bytes:  # ruff: ignore[unused-method-parameter]
        """The offending items say the refusal; the real model repeats it.

        Returns:
            The new message.
        """
        new = rewrite_items(found.data, found.offending, texts, notice)
        return json.dumps(new, ensure_ascii=False).encode()

    def failed(self, content: bytes, found: Inspection | None, texts: Texts, message: str) -> Frame:  # ruff: ignore[unused-method-parameter]
        """The message is not sent: Codex gets the refusal as a whole synthetic answer.

        Returns:
            Drop it, and the synthetic events.
        """
        model = found.model if found is not None else ""
        reply = [
            json.dumps(e, ensure_ascii=False).encode() for e in response_events(model, message)
        ]
        return Frame(drop=True, reply=reply)

    def ends(self, content: bytes) -> str | None:
        """Whether a server message ends an answer (``response.completed`` and the failures).

        Returns:
            The outcome, or None.
        """
        if not any(f'"{kind}"'.encode() in content for kind in _ENDS):
            return None
        try:
            data = json.loads(content)
        except (ValueError, UnicodeDecodeError):
            return None
        return _ENDS.get(data.get("type")) if isinstance(data, dict) else None


class Responses(Adapter):
    """``POST chatgpt.com/backend-api/codex/responses`` and ``POST api.openai.com/v1/responses``."""

    name: ClassVar[str] = "openai.responses_http"
    provider: ClassVar[str] = "openai"
    gateway_provider: ClassVar[str] = "openai"
    surface: ClassVar[str] = "codex"
    masks: ClassVar[str] = "responses"

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True when it does.
        """
        return method == "POST" and (
            (host == CHATGPT and path == CODEX_PATH) or (host == API and path == API_PATH)
        )

    def key(self, req: Request) -> Key | None:
        """The ChatGPT login (or the API key).

        Returns:
            The key, or None.
        """
        return _key(req)

    def claims(self, req: Request) -> Claims | None:
        """The account the login's JWT names.

        Returns:
            The claims, or None.
        """
        return _claims(req)

    def inspect(self, req: Request) -> Inspection | None:
        """The new items, as the base URL door reads them.

        Returns:
            What to check.
        """
        body = _responses_body(req.json())
        _, text = _new_parts(body)
        return Inspection(
            text=text,
            model=str(body.get("model") or ""),
            usage=True,
            surface="codex",
            data=body,
        )

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:  # ruff: ignore[unused-method-parameter]
        """A synthetic answer saying the refusal.

        Returns:
            The answer.
        """
        body = found.data if isinstance(found.data, dict) else {}
        return synthetic(found.model, refusal, stream=bool(body.get("stream")))

    def failed(self, req: Request, message: str) -> Answer:
        """Refusals before the checks are synthetic answers too.

        Returns:
            The answer.
        """
        try:
            body = req.json()
        except FormatUnknown:
            body = {}
        body = body if isinstance(body, dict) else {}
        return synthetic(
            str(body.get("model") or ""), message, stream=body.get("stream") is not False
        )


UPLOADED = "uploaded"
"""A file a message names, that went to the site's storage before it (``Inspection.unread``)."""


def _for_visitors(path: str) -> bool:
    """Whether an address of ChatGPT serves who has no account: a login there proves nothing.

    Returns:
        True when it does.
    """
    return path.startswith(("/backend-anon/", "/unauth-"))


class ChatGPT(Adapter):
    """``POST chatgpt.com/backend-api/conversation``, with an account.

    The answer's format is the one the site's own scripts read (``evokai.gateway.chatgpt_stream``);
    the request's was not recorded.
    """

    name: ClassVar[str] = "openai.chatgpt"
    provider: ClassVar[str] = "openai"
    gateway_provider: ClassVar[str] = "openai"
    surface: ClassVar[str] = "chatgpt"
    hides: ClassVar[str] = chat_formats.CHATGPT

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True when it does.
        """
        return method == "POST" and host == CHATGPT and path in CONVERSATION_PATHS

    def key(self, req: Request) -> Key | None:
        """The ChatGPT login, where the site looks at it.

        Returns:
            The key, or None (and on the addresses of who has no account).
        """
        return None if _for_visitors(req.path) else _key(req)

    def claims(self, req: Request) -> Claims | None:
        """The account the login's JWT names.

        Returns:
            The claims, or None.
        """
        return None if _for_visitors(req.path) else _claims(req)

    @staticmethod
    def messages(body: Any) -> list[dict[str, Any]]:
        """The messages a conversation request sends, whoever they say they are of.

        Returns:
            Them; none for an answer asked again.

        Raises:
            FormatUnknown: No messages list, or a message without an author or text parts.
        """
        if not isinstance(body, dict):
            raise FormatUnknown("the body is not an object")
        messages = body.get("messages")
        if not messages and body.get("action") not in (None, "next"):
            return []
        if not isinstance(messages, list) or not messages:
            raise FormatUnknown("no messages list")
        for one in messages:
            author = one.get("author") if isinstance(one, dict) else None
            if not isinstance(author, dict) or not isinstance(author.get("role"), str):
                raise FormatUnknown("a message without an author")
            content = one.get("content")
            if not isinstance(content, dict) or not isinstance(content.get("parts"), list):
                raise FormatUnknown("a message without content parts")
        return messages

    def inspect(self, req: Request) -> Inspection | None:
        """The text parts of every message sent: the history stays on ChatGPT's servers.

        An answer asked again (``regenerate``) has no message, and is a request like the others.

        Returns:
            What to check.
        """
        body = req.json()
        parts: list[str] = []
        unread: Counter[str] = Counter()
        for one in self.messages(body):
            given = 0
            for p in one["content"]["parts"]:
                if isinstance(p, str):
                    parts.append(p)
                elif isinstance(p, dict) and isinstance(p.get("text"), str):
                    parts.append(p["text"])
                elif isinstance(p, dict) and "asset_pointer" in p:
                    given += 1
                else:
                    unread["file"] += 1
            meta = one.get("metadata")
            files = meta.get("attachments") if isinstance(meta, dict) else None
            files = files if isinstance(files, list) else [files] if files else []
            names = [a.get("name") if isinstance(a, dict) else a for a in files]
            parts += [n for n in names if isinstance(n, str)]
            # A picture is both a part and an attachment.
            if given := max(given, len(files)):
                unread[UPLOADED] += given
        return Inspection(
            text="\n".join(dict.fromkeys([*parts, *chat_formats.beside(body)])),
            model=str(body.get("model") or ""),
            surface="chatgpt",
            data=body,
            unread=dict(unread),
        )

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:
        """The person's message becomes the instruction to repeat the refusal; the rest goes.

        Returns:
            The rewritten request (an error for an answer asked again: nobody would say it).
        """
        body = copy.deepcopy(found.data)
        if not (messages := self.messages(body)):
            return self.failed(req, refusal)
        mine = [m for m in messages if m["author"]["role"] == "user"]
        last = mine[-1] if mine else {**messages[-1], "author": {"role": "user"}}
        body["messages"] = [last]
        last["content"] = {"content_type": "text", "parts": [texts.instruction(refusal)]}
        meta = last.get("metadata")
        if isinstance(meta, dict):
            meta.pop("attachments", None)
            chat_formats.beside(body, clear=True)
        return Rewrite(json.dumps(body, ensure_ascii=False).encode())

    def failed(self, req: Request, message: str) -> Answer:  # ruff: ignore[unused-method-parameter]
        """An error ChatGPT shows (its ``detail``).

        Returns:
            The answer.
        """
        return json_answer(403, {"detail": message})


class ChatGPTGuest(ChatGPT):
    """What somebody without an account writes on chatgpt.com: a form, measured on 2026-12-31."""

    name: ClassVar[str] = "openai.chatgpt_guest"
    hides: ClassVar[str] = chat_formats.CHATGPT_GUEST

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True when it does.
        """
        return method == "POST" and host == CHATGPT and path == GUEST_PATH

    def inspect(self, req: Request) -> Inspection | None:
        """The message written, and every other text of the form: the earlier messages too.

        Returns:
            What to check.

        Raises:
            FormatUnknown: Another shape.
        """
        fields = _form(req)
        said = [v for k, v in fields if k == "prompt"]
        if len(said) != 1:
            raise FormatUnknown("a form without its message")
        # The rest of the form may hold the earlier messages, inside JSON of the page's own.
        others = urlencode([(k, v) for k, v in fields if k != "prompt"]).encode()
        try:
            rest = wire.read(others, "application/x-www-form-urlencoded")
        except wire.Unreadable as e:
            raise FormatUnknown(str(e)) from e
        unread = Counter(rest.unread)
        pictures = next((v for k, v in fields if k == "imageAttachments"), "[]")
        if pictures not in ("", "[]") and not unread:
            unread["image"] = 1

        def write(changed: dict[str, Any]) -> bytes:
            new = iter(parse_qsl(rest.write(changed["rest"]).decode(), keep_blank_values=True))
            return urlencode([
                (k, changed["prompt"]) if k == "prompt" else next(new) for k, _ in fields
            ]).encode()

        return Inspection(
            text="\n".join([said[0], *rest.texts]),
            parts=[said[0], *rest.texts],
            check_model=False,
            surface="chatgpt",
            data={"prompt": said[0], "rest": list(rest.texts)},
            write=write,
            unread=unread,
        )

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:
        """The message becomes the instruction to repeat the refusal; pictures go.

        So do the earlier messages: what was hidden in them is there again as it was written.

        Returns:
            The rewritten request.
        """
        found.parts = found.parts or []
        new = {"prompt": texts.instruction(refusal), "imageAttachments": "[]"}
        fields = [(k, new.get(k, v)) for k, v in _form(req)]
        fields = [(k, _without_messages(v) if k == "conversationState" else v) for k, v in fields]
        others = urlencode([(k, v) for k, v in fields if k not in new]).encode()
        rest = wire.read(others, "application/x-www-form-urlencoded")
        # Of what is left, what breaks the policy, or all that somebody wrote.
        bad = None if found.offending is None else {found.parts[n] for n in found.offending}
        kept = rest.write([
            "" if (_SPACE.search(t) if bad is None else t in bad) else t for t in rest.texts
        ]).decode()
        left = iter(parse_qsl(kept, keep_blank_values=True))
        return Rewrite(urlencode([(k, v) if k in new else next(left) for k, v in fields]).encode())


_SPACE = re.compile(r"[\s@]")


def _form(req: Request) -> list[tuple[str, str]]:
    try:
        return parse_qsl(req.body.decode(), keep_blank_values=True, strict_parsing=True)
    except ValueError as e:
        raise FormatUnknown("a body that is not a form") from e


def _without_messages(state: str) -> str:
    try:
        said = json.loads(state)
    except ValueError:
        return "{}"
    if not isinstance(said, dict):
        return "{}"
    return json.dumps({**said, "messages": []}, separators=(",", ":"))


def _about_the_browser(content: bytes) -> set[str]:
    """What ChatGPT's page says of the browser it is in, every time it comes to the front.

    Returns:
        The texts of a ``presence`` command's ``codex_usage_`` fields.
    """
    try:
        said = json.loads(content)
    except ValueError:
        return set()
    out: set[str] = set()
    for one in said if isinstance(said, list) else [said]:
        command = one.get("command") if isinstance(one, dict) else None
        if not isinstance(command, dict) or command.get("type") != "presence":
            continue
        more = command.get("metadata")
        for name, value in more.items() if isinstance(more, dict) else ():
            if name.startswith("codex_usage_") and isinstance(value, str) and "@" not in value:
                out.add(value)
    return out


class ChatGPTSocket(FrameAdapter):
    """ChatGPT's WebSocket: the server's answers come on it, the app only asks for them.

    Read on Evokai Desktop alone, where the values are kept
    (``evokai.gateway.chatgpt_stream.Turns``).
    """

    name: ClassVar[str] = "openai.chatgpt_ws"
    provider: ClassVar[str] = "openai"
    gateway_provider: ClassVar[str] = "openai"
    event_surface: ClassVar[str] = "chatgpt"
    hides: ClassVar[str] = chat_formats.CHATGPT

    def matches(self, host: str, path: str) -> bool:
        """Whether this adapter reads a WebSocket.

        Returns:
            True on ChatGPT's own host for them.
        """
        del path
        return host == CHATGPT_SOCKET

    def key(self, upgrade: Request) -> Key | None:
        """The ChatGPT login, if the opening request has one.

        Returns:
            The key, or None.
        """
        return _key(upgrade)

    def inspect(self, content: bytes) -> Inspection | None:
        """A command (subscribe, a ping, that the page is open) has no text of the person's.

        Returns:
            None.

        Raises:
            FormatUnknown: Something was written in it: it is then read as any other message.
        """
        try:
            body = wire.read(content)
        except wire.Unreadable as e:
            raise FormatUnknown(str(e)) from e
        about = _about_the_browser(content)
        if body.unread or any(
            (" " in t.strip() or "@" in t) and t not in about for t in body.texts
        ):
            raise FormatUnknown("a text on the WebSocket")
        return None
