"""claude.ai: Claude Desktop's Chat and Cowork, the Cowork bridge, and every other write.

- ``claude.chat``: ``POST claude.ai/api/organizations/{org}/chat_conversations/{id}/completion``
  (gzip JSON). Checked: ``prompt`` and the attachments' extracted text. A refusal **rewrites** the
  request: the prompt becomes the instruction to repeat the refusal and the attachments and files
  are emptied, so the real model answers it and the conversation goes on. Measured, verified.
- ``claude.cowork``: ``POST claude.ai/v1/code/sessions/{id}/events``. Checked: each ``user``
  event's ``message.content``. Only the events that break the policy are rewritten, to a visible
  marker and the instruction (the app shows the substitute in the person's bubble). Measured,
  verified.
- ``claude.bridge``: the WebSocket of ``bridge.claudeusercontent.com``. A JSON-RPC result from the
  app (a file Cowork read on the PC) is checked, and replaced by a notice the agent relays.
  Measured, verified.
- ``mask``: any other write on an intercepted host (titles carried the text in the probe): matched
  values become ``[bloccato]``. Sign-in paths and fields that hold credentials are left alone.

The session key of a claude.ai request is its ``sessionKey`` cookie; the account comes from
``GET claude.ai/api/account``. The organisation is the ``x-organization-uuid`` header.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, ClassVar
from urllib.parse import unquote

from evokai.gateway import chat_answers, chat_formats, masking, wire
from evokai.gateway.proxy.adapters.base import (
    Adapter,
    FormatUnknown,
    Frame,
    FrameAdapter,
    Inspection,
    Request,
    Rewrite,
    Verdict,
)
from evokai.gateway.proxy.catalogue import GENERIC, provider_of
from evokai.gateway.proxy.identity import (
    Claims,
    Key,
    anthropic_key,
    claude_ai_key,
    copilot_key,
    openai_identity,
    session_in,
)
from evokai.gateway.proxy.texts import Texts

HOST = "claude.ai"
ACCOUNT_PATH = "/api/account"
COMPLETION = re.compile(r"^/api/organizations/([^/]+)/chat_conversations/[^/]+/completion$")
COWORK_EVENTS = re.compile(r"^/v1/code/sessions/[^/]+/events$")
_NAME = re.compile(r"[a-z]{1,20}(?:[-_/.][a-z]{1,20}){0,4}")
_SESSION_PATH = re.compile(r"^/v1/code/sessions/([A-Za-z0-9_-]{4,120})(?:/|$)")
_ORG_IN_PATH = re.compile(r"^/api/organizations/([^/]+)")


def session_of(path: str) -> str | None:
    """The Cowork session a claude.ai path is on (``/v1/code/sessions/{id}/...``).

    Returns:
        The session id, or None.
    """
    found = _SESSION_PATH.match(path)
    return found.group(1) if found else None


def surface(req: Request, kind: str) -> str:
    """Desktop's Chat or Cowork, or claude.ai in a browser.

    Returns:
        ``desktop_chat``, ``desktop_cowork`` or ``web_chat``.
    """
    ua = req.header("user-agent")
    if kind == "cowork":
        return "desktop_cowork"
    return "desktop_chat" if ("Electron" in ua or "Claude" in ua) else "web_chat"


def org_of(req: Request) -> tuple[str, ...]:
    """The organisations a claude.ai request names: its path's, then its header's.

    All are checked: a header naming an allowed organisation cannot stand in for another one
    in the path (the one claude.ai serves the request for), nor the other way round. What the path
    has there counts however it is written: one that is no identifier is no allowed one.

    Returns:
        The one in the path and every ``x-organization-uuid``, without repeats (maybe none).
    """
    found = _ORG_IN_PATH.match(req.path)
    named = (found.group(1) if found else "", *req.all("x-organization-uuid"))
    return tuple(dict.fromkeys(o.strip().lower() for o in named if o.strip()))


class _ClaudeAi(Adapter):
    provider: ClassVar[str] = "anthropic"
    gateway_provider: ClassVar[str] = "anthropic"
    surface: ClassVar[str] = "web_chat"

    def key(self, req: Request) -> Key | None:
        """The session cookie.

        Returns:
            The key, or None.
        """
        return claude_ai_key(req.all("cookie"), org_of(req))


def _blocks(content: Any) -> tuple[str, Counter[str]]:
    """The text of a message's content (a string, or blocks with tool results).

    Returns:
        The text, and the pictures and files in it, by kind.
    """
    texts, unread = masking.content_strings([content])
    return "\n".join(texts), unread


def _anything(value: Any) -> tuple[list[str], Counter[str]]:
    """Every text of a part whose shape nobody described.

    Returns:
        Them, and the pictures and files in it, by kind.

    Raises:
        FormatUnknown: It cannot be read.
    """
    try:
        body = wire.read(json.dumps(value).encode(), "application/json")
    except (wire.Unreadable, RecursionError) as e:
        raise FormatUnknown(str(e)) from e
    return body.texts, Counter(body.unread)


def _tells(value: Any) -> bool:
    texts, unread = _anything(value)
    return bool(unread) or _said(texts)


def _said(texts: list[str]) -> bool:
    """Whether something is said in these texts, or they are only names an app gives its steps.

    Returns:
        False for words such as ``initialize``.
    """
    return any(_NAME.fullmatch(t) is None for t in texts)


class Chat(_ClaudeAi):
    """``POST claude.ai/api/organizations/{org}/chat_conversations/{id}/completion``."""

    name: ClassVar[str] = "claude.chat"
    hides: ClassVar[str] = chat_formats.CLAUDE_CHAT

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True when it does.
        """
        return method == "POST" and host == HOST and COMPLETION.match(path) is not None

    def inspect(self, req: Request) -> Inspection | None:
        """The prompt, the attachments, the styles and every other text of the request.

        A request may leave its model out (the conversation's is then used): where only some are
        allowed, nobody can say that it is one of them.

        Returns:
            What to check.

        Raises:
            FormatUnknown: No prompt, or attachments in an unknown shape.
        """
        body = req.json()
        if not isinstance(body, dict) or not isinstance(body.get("prompt"), str):
            raise FormatUnknown("no prompt")
        attachments = body.get("attachments") or []
        if not isinstance(attachments, list):
            raise FormatUnknown("attachments is not a list")
        parts = [body["prompt"]]
        for a in attachments:
            if not isinstance(a, dict):
                raise FormatUnknown("an attachment is not an object")
            parts += [a[k] for k in ("extracted_content", "file_name") if isinstance(a.get(k), str)]
        styles = body.get("personalized_styles") or []
        if not isinstance(styles, list):
            raise FormatUnknown("personalized_styles is not a list")
        parts += masking.content_strings(styles)[0]
        parts += chat_formats.claude_beside(body).texts()
        params = body.get("create_conversation_params")
        named = (body.get("model"), params.get("model") if isinstance(params, dict) else None)
        models = tuple(dict.fromkeys(str(m) for m in named if m))
        return Inspection(
            text="\n".join(parts),
            model=models[0] if models else "",
            models=models,
            surface=surface(req, "chat"),
            data=body,
        )

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:  # ruff: ignore[unused-method-parameter]
        """The prompt becomes the instruction to repeat the refusal; attachments are dropped.

        Returns:
            The rewritten request.
        """
        body = json.loads(json.dumps(found.data))
        body["prompt"] = texts.instruction(refusal)
        body["attachments"] = []
        body["files"] = []
        body |= {k: [] for k in ("sync_sources", "personalized_styles") if k in body}
        for holder, key in chat_formats.claude_beside(body).refs:
            if isinstance(holder[key], str):
                holder[key] = ""
        return Rewrite(json.dumps(body, ensure_ascii=False).encode())


_SETTING = re.compile(
    r"claude-[a-z0-9.-]{1,40}|[A-Z][a-z]+(?:/[A-Z][A-Za-z_]+){1,2}|[a-z]{2,3}(?:-[A-Za-z]{2,4}){0,2}"
)
"""A model, a time zone or a language."""


class Rpc(_ClaudeAi):
    """``POST claude.ai/claudeai-rpc/<package>.ConversationService/PerformAction``.

    How claude.ai sends a message since December 2026 (``evokai.gateway.chat_answers``).
    """

    name: ClassVar[str] = "claude.rpc"
    hides: ClassVar[str] = chat_formats.ELSEWHERE

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True when it does.
        """
        found = chat_answers.CLAUDE_PATH.match(path)
        return method == "POST" and host == HOST and bool(found) and found[1] == "PerformAction"

    def inspect(self, req: Request) -> Inspection | None:
        """The message, and every other text beside it.

        Returns:
            What to check, or None for an empty body.

        Raises:
            FormatUnknown: It is not a message of this kind.
        """
        if not req.body:
            return None
        try:
            said, talk, _ = chat_answers.claude_message(req.body)
        except wire.Unreadable as e:
            raise FormatUnknown(str(e)) from e
        asked = said.prompt is not None
        model = (chat_answers.inside(req.body, 2, 7, 2) or b"").decode("utf-8", "replace")
        return Inspection(
            text="\n".join([*([said.prompt] if said.prompt else []), *said.rest]),
            model=model,
            check_model=asked,
            count=not asked,
            record=asked,
            surface=surface(req, "chat"),
            data={"prompt": said.prompt, "rest": list(said.rest), "conversation_id": talk},
            write=lambda new: said.write(new["prompt"], new["rest"]),
            unread=said.unread,
        )

    def answers(self, req: Request) -> tuple[str, str]:
        """The number of the answer this message will have.

        Returns:
            It, and where its mark waits when it has none (never here).
        """
        return chat_answers.claude_message(req.body)[2], ""

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:  # ruff: ignore[unused-method-parameter]
        """The message becomes the instruction to repeat the refusal; what was attached goes.

        So does every other text, wherever it is: what is left are the settings of the page.

        Returns:
            The rewritten request (an error for anything but a message).
        """
        if chat_answers.claude_message(req.body)[0].prompt is None:
            return self.failed(req, refusal)
        said = texts.instruction(refusal)
        new = chat_answers.claude_message(chat_answers.claude_refusal(req.body, said))[0]
        return Rewrite(new.write(said, [t if _SETTING.fullmatch(t) else "" for t in new.rest]))


class Cowork(_ClaudeAi):
    """``POST claude.ai/v1/code/sessions/{id}/events``."""

    name: ClassVar[str] = "claude.cowork"

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True when it does.
        """
        return method == "POST" and host == HOST and COWORK_EVENTS.match(path) is not None

    @staticmethod
    def user_events(body: Any) -> list[dict[str, Any]]:
        """The ``user`` events' payloads of an events request.

        Returns:
            The payloads.

        Raises:
            FormatUnknown: Not an events list, or a user event without a message.
        """
        if not isinstance(body, dict) or not isinstance(body.get("events"), list):
            raise FormatUnknown("no events list")
        out = []
        for ev in body["events"]:
            if (payload := _of_a_person(ev)) is None:
                continue
            msg = payload.get("message")
            if not isinstance(msg, dict) or not isinstance(msg.get("content"), str | list):
                raise FormatUnknown("a user event without message content")
            out.append(payload)
        return out

    @staticmethod
    def _beside(body: dict[str, Any]) -> tuple[list[Any], list[str]]:
        """What a request says out of the messages of the person, without the app's own steps.

        Returns:
            The other events (the answers of the PC's own tools are among them), and the names of
            the request's other fields.
        """
        others = [ev for ev in body["events"] if _of_a_person(ev) is None and _tells(ev)]
        return others, [k for k in body if k != "events" and _tells(body[k])]

    def inspect(self, req: Request) -> Inspection | None:
        """Every user event's content, then every text of each other event and field.

        Returns:
            What to check, or None for the app's own steps alone (``initialize``).
        """
        body = req.json()
        users = self.user_events(body)
        parts, unread = [], Counter[str]()
        for event in (ev for ev in body["events"] if _of_a_person(ev) is not None):
            payload = event["payload"]
            text, met = _blocks(payload["message"]["content"])
            message = {k: v for k, v in payload["message"].items() if k != "content"}
            beside, more = _anything({**event, "payload": {**payload, "message": message}})
            parts.append("\n".join([text, *(t for t in beside if _said([t]))]))
            unread += met + more
        others, fields = self._beside(body)
        for value in [*others, *(body[k] for k in fields)]:
            texts, met = _anything(value)
            parts.append("\n".join(texts))
            unread += met
        if not parts:
            return None
        return Inspection(
            text="\n".join(p for p in parts if p),
            parts=parts,
            check_model=False,
            count=not users,
            record=bool(users),
            surface="desktop_cowork",
            data=body,
            unread=dict(unread),
        )

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:
        """Rewrite the user events that break the policy (``found.offending``; None: every one).

        Any other event that breaks it does not go, nor does a field of the request.

        Returns:
            The rewritten request (an error when nothing of a person's is in it).
        """
        body = json.loads(json.dumps(found.data))
        replacement = texts.get("marker") + "\n\n" + texts.instruction(refusal)
        users = self.user_events(body)
        others, fields = self._beside(body)
        if not users:
            return self.failed(req, refusal)
        every = range(len(users) + len(others) + len(fields))
        bad = every if found.offending is None else found.offending
        mine = [ev for ev in body["events"] if _of_a_person(ev) is not None]
        for n, event in enumerate(mine):
            if n in bad:
                kept = {
                    k: v
                    for k, v in event["payload"].items()
                    if v is None or isinstance(v, bool) or _own(req, v)
                }
                event.clear()
                message = {"role": "user", "content": replacement}
                event["payload"] = {**kept, "message": message}
        gone = [id(ev) for n, ev in enumerate(others, len(users)) if n in bad]
        body["events"] = [ev for ev in body["events"] if id(ev) not in gone]
        for n, name in enumerate(fields, len(users) + len(others)):
            if n in bad:
                del body[name]
        return Rewrite(json.dumps(body, ensure_ascii=False).encode())


_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def _own(req: Request, value: Any) -> bool:
    """Whether a field of a person's event says where it is, not what was written.

    Returns:
        True for a name, an identifier, or the session the request is for.
    """
    if not isinstance(value, str):
        return False
    known = _NAME.fullmatch(value) or _UUID.fullmatch(value)
    return known is not None or value == session_in(req.path)


def _of_a_person(event: Any) -> dict[str, Any] | None:
    payload = event.get("payload") if isinstance(event, dict) else None
    return payload if isinstance(payload, dict) and payload.get("type") == "user" else None


MAX_ID = 64
"""Characters of a message's number that come back in its refusal."""


class Bridge(FrameAdapter):
    """Client messages on ``wss://bridge.claudeusercontent.com``: JSON-RPC tool results."""

    name: ClassVar[str] = "claude.bridge"
    provider: ClassVar[str] = "anthropic"
    gateway_provider: ClassVar[str] = "anthropic"
    by_address: ClassVar[bool] = True
    event_surface: ClassVar[str] = "desktop_cowork_files"

    def key(self, upgrade: Request) -> Key | None:
        """A claude.ai session cookie, if the app sent one (it usually does not).

        Returns:
            The key, or None.
        """
        return claude_ai_key(upgrade.all("cookie"), None)

    def session(self, upgrade: Request) -> str | None:
        """The Cowork session the bridge serves, when its opening request names one.

        Looked for (``cse_...``) in the path, the query and the headers that name a session. Which
        of them carries it is to be verified with Desktop, so one that names two is nobody's: the
        bridge may not serve the one that was added. Without one, the bridge is attributed only by
        address (``EVOKAI_PROXY_ADDRESS_IDENTITY=on``) or is unidentified.

        Returns:
            The session id, or None.
        """
        named = (v for k, v in upgrade.headers if "session" in k)
        return session_in(upgrade.path, unquote(upgrade.query), *named)

    def matches(self, host: str, path: str) -> bool:  # ruff: ignore[unused-method-parameter]
        """Whether this adapter reads a WebSocket.

        Returns:
            True for the bridge host.
        """
        return host.startswith("bridge.") and host.endswith(".claudeusercontent.com")

    def inspect(self, content: bytes) -> Inspection | None:
        """Every text of a message, or of each one of a list: a result, an error, a notification.

        Returns:
            What to check, or None for a message that says nothing (a ping, an empty result).

        Raises:
            FormatUnknown: It is no JSON-RPC message.
        """
        try:
            data = json.loads(content)
        except (ValueError, RecursionError) as e:
            raise FormatUnknown("a message that is not JSON") from e
        parts, unread = [], Counter[str]()
        said = False
        for one in data if isinstance(data, list) else [data]:
            if not isinstance(one, dict):
                raise FormatUnknown("a message that is not an object")
            result = one.get("result")
            held = result.get("content") if isinstance(result, dict) else None
            if isinstance(held, list | str):
                text, met = _blocks(held)
                one = {**one, "result": {k: v for k, v in result.items() if k != "content"}}
                parts.append(text)
                unread += met
                said = said or bool(text or met)
            texts, met = _anything(one)
            unread += met
            texts = [t for t in texts if t != one.get("jsonrpc")]
            parts += texts
            said = said or bool(met) or _said(texts)
        if not said:
            return None
        return Inspection(
            text="\n".join(p for p in parts if p),
            check_model=False,
            count=True,
            record=False,
            surface="desktop_cowork",
            data=data,
            unread=dict(unread),
        )

    def notice(self, texts: Texts, control: str, model: str) -> str:  # ruff: ignore[unused-method-parameter]
        """A notice the agent relays (the file was blocked, and why).

        Returns:
            The text.
        """
        return texts.get("bridge", reason=texts.get(f"reason.{control}", model=""))

    def refuse(self, content: bytes, found: Inspection, texts: Texts, notice: str) -> bytes:  # ruff: ignore[unused-method-parameter]
        """The result's content, or the error, replaced by the notice.

        Returns:
            The new message (of a list, the answers alone).
        """
        listed = isinstance(found.data, list)
        new = []
        for one in found.data if listed else [found.data]:
            about = {k: one[k] for k in ("jsonrpc", "id") if 0 < len(str(one.get(k, ""))) <= MAX_ID}
            if "result" in one:
                new.append({**about, "result": {"content": [{"type": "text", "text": notice}]}})
            elif "error" in one:
                new.append({**about, "error": {"code": -32000, "message": notice}})
        return json.dumps(new if listed else new[0], ensure_ascii=False).encode()

    def refused(self, content: bytes, found: Inspection, texts: Texts, notice: str) -> Frame:
        """An answer becomes the notice; what answers nothing does not go.

        Returns:
            What to do with the message.
        """
        listed = found.data if isinstance(found.data, list) else [found.data]
        if not any("result" in one or "error" in one for one in listed):
            return Frame(drop=True)
        return Frame(replace=self.refuse(content, found, texts, notice))

    def failed(self, content: bytes, found: Inspection | None, texts: Texts, message: str) -> Frame:
        """A result in an unknown shape is dropped; any other refusal becomes the notice.

        Returns:
            What to do with the message.
        """
        if found is None or not isinstance(found.data, dict | list):
            return Frame(drop=True)
        return self.refused(content, found, texts, message)


_SIGN_IN = re.compile(
    r"(?i)^/(?:(?:api/)?(?:auth|login|logout|signin|signout|signup|sso|magic_link)(?:/|$)"
    r"|(?:v1/)?oauth(?:/|$)|api/enterprise_auth(?:/|$)|api/oauth/claude_cli/)"
)
"""Where a site, or a provider's API, signs somebody in: an address hidden there would be no
address. Read from the start of the path: the same words further on are any other page's."""


def signs_in(path: str) -> bool:
    """Whether a path is one of those where a provider signs somebody in.

    Args:
        path: The path, as ``catalogue.canonical_path`` writes it.

    Returns:
        True when it is.
    """
    return _SIGN_IN.match(path) is not None


MASKED = "[bloccato]"


class Mask(Adapter):
    """Any other ``POST``, ``PUT`` or ``PATCH`` on an intercepted host."""

    name: ClassVar[str] = "mask"
    provider: ClassVar[str] = ""
    gateway_provider: ClassVar[str] = "anthropic"
    mask: ClassVar[bool] = True

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True for a write outside the sign-in paths (``anything`` reads the other apps').
        """
        return (
            method in ("POST", "PUT", "PATCH")
            and not signs_in(path)
            and bool(host)
            and provider_of(host) not in GENERIC
        )

    def key(self, req: Request) -> Key | None:
        """The session's key on the request's provider.

        A claude.ai cookie (Claude Code's credential on the Anthropic API), a ChatGPT login or
        a Copilot token.

        Returns:
            The key, or None.
        """
        provider = provider_of(req.host)
        if provider == "anthropic" and req.host == "api.anthropic.com":
            return anthropic_key(req.header("authorization"), req.header("x-api-key"))
        if provider == "anthropic":
            return claude_ai_key(req.all("cookie"), org_of(req))
        if provider == "openai":
            found = openai_identity(req.header("authorization"))
            return found[0] if found else None
        if provider == "github":
            return copilot_key(req.header("authorization"))
        return None

    def claims(self, req: Request) -> Claims | None:
        """A ChatGPT login's claims, on OpenAI's hosts.

        Returns:
            The claims, or None.
        """
        if provider_of(req.host) != "openai":
            return None
        found = openai_identity(req.header("authorization"))
        return found[1] if found else None

    def inspect(self, req: Request) -> Inspection | None:
        """Every text of the body, whatever it is made of.

        Returns:
            What to check, or None for an empty body.

        Raises:
            FormatUnknown: It cannot be opened.
        """
        if not req.body:
            return None
        try:
            body = wire.read(req.body, req.header("content-type"))
        except wire.Unreadable as e:
            raise FormatUnknown(str(e)) from e
        return Inspection(
            text="\n".join(body.texts),
            check_model=False,
            record=False,
            data=body,
            unread=body.unread,
        )

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:
        """Never called: the service masks (``masked``)."""
        raise NotImplementedError
