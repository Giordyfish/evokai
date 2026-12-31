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
from typing import Any, ClassVar

from evokai.gateway import chat_answers, chat_formats, checks, wire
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
_SESSION_PATH = re.compile(r"^/v1/code/sessions/([A-Za-z0-9_-]{4,120})(?:/|$)")
_ORG_IN_PATH = re.compile(r"^/api/organizations/([0-9a-fA-F-]{36})(?:/|$)")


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

    Both are checked: a header naming an allowed organisation cannot stand in for another one
    in the path (the one claude.ai serves the request for), nor the other way round.

    Returns:
        The one in the path and ``x-organization-uuid``, without repeats (maybe none).
    """
    found = _ORG_IN_PATH.match(req.path)
    named = (found.group(1) if found else "", req.header("x-organization-uuid").strip())
    return tuple(dict.fromkeys(o for o in named if o))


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


def _blocks_text(content: Any) -> str:
    """The text of a message's content (a string, or blocks with tool results).

    Returns:
        The text.
    """
    return checks.anthropic_new_text({"messages": [{"role": "user", "content": content}]})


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
        """The prompt and the attachments' extracted text.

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
            text = a.get("extracted_content")
            if text is None:
                text = json.dumps(a, ensure_ascii=False)
            parts.append(str(text))
        model = body.get("model")
        params = body.get("create_conversation_params")
        if not model and isinstance(params, dict):
            model = params.get("model")
        return Inspection(
            text="\n".join(parts),
            model=str(model or ""),
            check_model=bool(model),
            surface=surface(req, "chat"),
            data=body,
        )

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:  # ruff: ignore[unused-method-parameter]
        """The prompt becomes the instruction to repeat the refusal; attachments are dropped.

        Returns:
            The rewritten request.
        """
        body = dict(found.data)
        body["prompt"] = texts.instruction(refusal)
        body["attachments"] = []
        body["files"] = []
        if "sync_sources" in body:
            body["sync_sources"] = []
        return Rewrite(json.dumps(body, ensure_ascii=False).encode())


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
        return Inspection(
            text="\n".join([*([said.prompt] if said.prompt else []), *said.rest]),
            check_model=False,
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

        Returns:
            The rewritten request (an error for anything but a message).
        """
        if chat_answers.claude_message(req.body)[0].prompt is None:
            return self.failed(req, refusal)
        return Rewrite(chat_answers.claude_refusal(req.body, texts.instruction(refusal)))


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
            payload = ev.get("payload") if isinstance(ev, dict) else None
            if not isinstance(payload, dict) or payload.get("type") != "user":
                continue
            msg = payload.get("message")
            if not isinstance(msg, dict) or not isinstance(msg.get("content"), str | list):
                raise FormatUnknown("a user event without message content")
            out.append(payload)
        return out

    def inspect(self, req: Request) -> Inspection | None:
        """Every user event's content (an events request without one passes unchecked).

        Returns:
            What to check, or None.
        """
        body = req.json()
        users = self.user_events(body)
        if not users:
            return None
        parts = [_blocks_text(p["message"]["content"]) for p in users]
        return Inspection(
            text="\n".join(parts),
            parts=parts,
            check_model=False,
            surface="desktop_cowork",
            data=body,
        )

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:  # ruff: ignore[unused-method-parameter]
        """Rewrite the user events that break the policy (``found.offending``; None: every one).

        Returns:
            The rewritten request.
        """
        body = json.loads(json.dumps(found.data))
        replacement = texts.get("marker") + "\n\n" + texts.instruction(refusal)
        for n, payload in enumerate(self.user_events(body)):
            if found.offending is None or n in found.offending:
                payload["message"]["content"] = replacement
        return Rewrite(json.dumps(body, ensure_ascii=False).encode())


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

        Looked for (``cse_...``) in the path, the query and the headers. Which of them carries it
        is to be verified with Desktop; without one, the bridge is attributed only by address
        (``EVOKAI_PROXY_ADDRESS_IDENTITY=on``) or is unidentified.

        Returns:
            The session id, or None.
        """
        return session_in(upgrade.path, upgrade.query, *(v for _, v in upgrade.headers))

    def matches(self, host: str, path: str) -> bool:  # ruff: ignore[unused-method-parameter]
        """Whether this adapter reads a WebSocket.

        Returns:
            True for the bridge host.
        """
        return host.startswith("bridge.") and host.endswith(".claudeusercontent.com")

    def inspect(self, content: bytes) -> Inspection | None:
        """A result's content (and structured content), as the agent would read it.

        Returns:
            What to check, or None for any other message.

        Raises:
            FormatUnknown: A result in an unknown shape.
        """
        if b'"result"' not in content:
            return None
        try:
            data = json.loads(content)
        except (ValueError, UnicodeDecodeError) as e:
            raise FormatUnknown("a result that is not JSON") from e
        if not isinstance(data, dict) or "result" not in data:
            return None
        result = data["result"]
        if not isinstance(result, dict):
            return None
        content_blocks = result.get("content")
        if content_blocks is not None and not isinstance(content_blocks, list | str):
            raise FormatUnknown("a result whose content is not a list")
        parts = [_blocks_text(content_blocks)] if content_blocks is not None else []
        if result.get("structuredContent") is not None:
            parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
        if not parts:
            return None
        return Inspection(
            text="\n".join(parts),
            check_model=False,
            count=True,
            record=False,
            surface="desktop_cowork",
            data=data,
        )

    def notice(self, texts: Texts, control: str, model: str) -> str:  # ruff: ignore[unused-method-parameter]
        """A notice the agent relays (the file was blocked, and why).

        Returns:
            The text.
        """
        return texts.get("bridge", reason=texts.get(f"reason.{control}", model=""))

    def refuse(self, content: bytes, found: Inspection, texts: Texts, notice: str) -> bytes:  # ruff: ignore[unused-method-parameter]
        """The result's content replaced by the notice.

        Returns:
            The new message.
        """
        data = dict(found.data)
        data["result"] = {"content": [{"type": "text", "text": notice}]}
        return json.dumps(data, ensure_ascii=False).encode()

    def failed(self, content: bytes, found: Inspection | None, texts: Texts, message: str) -> Frame:
        """A result in an unknown shape is dropped; any other refusal becomes the notice.

        Returns:
            What to do with the message.
        """
        if found is None:
            return Frame(drop=True)
        return Frame(replace=self.refuse(content, found, texts, message))


_AUTH_PATH = re.compile(
    r"(?i)/(?:oauth|auth|login|logout|signin|signup|sso|magic_link|token)(?:/|$|_)"
)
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
            and not _AUTH_PATH.search(path)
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
