"""Adapters: one per surface, each knowing a request's shape and how to refuse there.

An adapter matches a request (host, method, path), reads what is new in it (the newest user turn
and the tool results since the previous assistant message, as the base URL door does) and the
model, names the key of its session, and builds the refusal its app shows as an answer: a
synthetic answer, or the request rewritten so the real model says the refusal. The checks are the
gateway's: an adapter never decides.

A request on a known sensitive path whose body does not parse, or lacks the expected field, is a
``FormatUnknown``: its texts are looked for all the same (``adapters.anything``), and what cannot be
read at all is treated as ``input.unread`` says.

Adapters see neutral values (``Request``), never the network engine's objects, so another engine
plugs in unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from evokai.gateway.proxy.identity import Claims, Key
from evokai.gateway.proxy.texts import Texts


class FormatUnknown(Exception):
    """The request's shape is not the one the adapter knows."""

    def __init__(self, why: str) -> None:
        """Say what was missing (never a value of the request)."""
        super().__init__(why)
        self.why = why


@dataclass
class Request:
    """A request as adapters see it: decoded body, headers as sent (names lower case)."""

    method: str
    host: str
    path: str
    """Without the query."""
    headers: list[tuple[str, str]]
    body: bytes = b""
    query: str = ""
    client: str = ""
    """The PC's address."""
    sent: bytes = b""
    """The body as it came, when it could not be opened (``body`` is then empty)."""
    _json: Any = field(default=None, repr=False)
    _parsed: bool = field(default=False, repr=False)

    def header(self, name: str) -> str:
        """A header's first value.

        Returns:
            The value, or an empty string.
        """
        name = name.lower()
        return next((v for k, v in self.headers if k == name), "")

    def all(self, name: str) -> list[str]:
        """Every value of a header.

        Returns:
            The values, in order.
        """
        name = name.lower()
        return [v for k, v in self.headers if k == name]

    def json(self) -> Any:
        """The body as JSON.

        Returns:
            The value.

        Raises:
            FormatUnknown: It is not JSON.
        """
        if not self._parsed:
            try:
                self._json = json.loads(self.body)
            except (ValueError, UnicodeDecodeError) as e:
                raise FormatUnknown("the body is not JSON") from e
            self._parsed = True
        return self._json


@dataclass
class Inspection:
    """What an adapter read from a request."""

    text: str
    """The new text the checks look at."""
    model: str = ""
    check_model: bool = True
    """False when the surface names no model in its requests. True without a ``model``: it could
    have named one, and is refused where only some are allowed."""
    count: bool = False
    """A token count: not a model call (no rate, no record)."""
    record: bool = True
    """One usage row for the request."""
    usage: bool = False
    """The answer carries token counts in the Anthropic or OpenAI format."""
    surface: str = ""
    data: Any = None
    """The parsed body, for the refusal."""
    parts: list[str] | None = None
    """The text of each unit a refusal may rewrite alone (Cowork's user events)."""
    offending: set[int] | None = None
    """Set by the service: the parts that break the policy (None: all)."""
    fingerprint: str = ""
    """What repeats of the same finding share (events are written once per fingerprint every few
    minutes); empty: a digest of ``text``."""
    write: Callable[[dict[str, Any]], bytes] | None = None
    """The request's bytes once ``data`` changed (a generic format, ``{"texts": [...]}``)."""
    unread: dict[str, int] = field(default_factory=dict)
    """Pictures and files the reader met and could not read, by kind."""
    models: tuple[str, ...] = ()
    """Every model a request that is a batch names: each must be allowed."""
    blind: bool = False
    """Nothing of it was read: it goes on because the policy lets it."""
    quiet: bool = False
    """Nobody is asked about it: what follows on the same connection would wait with it."""
    capped: bool = False
    """Held to its person's token caps, though it is not counted (``count``)."""


@dataclass
class Answer:
    """A response the proxy gives itself (the request is not forwarded)."""

    status: int
    headers: dict[str, str]
    body: bytes


@dataclass
class Rewrite:
    """The request forwarded with another body (the model says the refusal, or it is masked)."""

    body: bytes
    headers: dict[str, str] = field(default_factory=dict)
    """Request headers to set as well (a masked request asks for an answer it can read)."""


Verdict = Answer | Rewrite


@dataclass
class Frame:
    """What to do with a WebSocket message from the app: pass it, replace it, or drop it."""

    replace: bytes | None = None
    drop: bool = False
    reply: list[bytes] = field(default_factory=list)
    """Messages sent back to the app (a refusal in the server's own event format)."""
    pending: Any = None
    """A model request to record when the server says its answer ended (``ProxyService``)."""
    restore: Any = None
    """A message whose answers are changed: (placeholder values, notice, what reads the actions),
    for this WebSocket (``masking.SocketRestore``)."""


def json_answer(status: int, data: Any, **headers: str) -> Answer:
    """A JSON answer.

    Returns:
        The answer.
    """
    return Answer(
        status, {"content-type": "application/json", **headers}, json.dumps(data).encode()
    )


def error_answer(status: int, message: str) -> Answer:
    """An error in the Anthropic shape (claude.ai and the API both show its message).

    Returns:
        The answer.
    """
    return json_answer(
        status, {"type": "error", "error": {"type": "permission_error", "message": message}}
    )


class Adapter:
    """A surface's HTTP requests."""

    name: ClassVar[str] = ""
    provider: ClassVar[str] = ""
    """The catalogue provider (``evokai.gateway.proxy.catalogue``)."""
    gateway_provider: ClassVar[str] = ""
    """The gateway provider whose switch and checks apply (``anthropic``, ``openai``)."""
    surface: ClassVar[str] = ""
    """The surface of a request this adapter could not read (``Inspection.surface`` otherwise)."""
    mask: ClassVar[bool] = False
    """Matched values are masked instead of the request being refused."""
    masks: ClassVar[str] = ""
    """The request format ``gateway.action: mask`` can mask and restore (``anthropic``,
    ``responses``); empty: this surface refuses instead."""
    hides: ClassVar[str] = ""
    """The format a proxy that keeps the values between requests can mask as well (Evokai
    Desktop, ``evokai.gateway.chat_formats``)."""

    def watches(self, req: Request) -> str:  # ruff: ignore[unused-method-parameter] (most surfaces have one format)
        """The format whose actions and answers can be read where nothing is masked.

        Returns:
            The format (``masking.FORMATS``), or an empty text.
        """
        return self.masks

    streams: ClassVar[bool] = False
    """Its apps send gRPC or Connect streams: their messages are read as they pass. Any other
    request that says it is one is read whole, as the rest."""
    by_address: ClassVar[bool] = False
    """The app names nobody: with ``EVOKAI_PROXY_ADDRESS_IDENTITY=on``, the identity seen last from
    the same PC."""

    def hides_as(self, req: Request) -> str:  # ruff: ignore[unused-method-parameter] (most surfaces have one format)
        """``hides`` for this request.

        Returns:
            The format, or an empty text.
        """
        return self.hides

    def matches(self, method: str, host: str, path: str) -> bool:
        """Whether this adapter handles a request.

        Returns:
            True when it does.
        """
        raise NotImplementedError

    def key(self, req: Request) -> Key | None:
        """The key that names the request's session (``evokai.gateway.proxy.identity``).

        Returns:
            The key, or None when the request carries none.
        """
        raise NotImplementedError

    def claims(self, req: Request) -> Claims | None:  # ruff: ignore[unused-method-parameter] (most surfaces state none)
        """The account a request states itself (a ChatGPT JWT).

        Read, never verified: it stands for the request until the upstream accepts the key, and
        is bound to the key only then.

        Returns:
            The claims, or None.
        """
        return None

    def account_hint(self, req: Request) -> str | None:  # ruff: ignore[unused-method-parameter] (most surfaces state none)
        """An account id the request's body states (Claude Code's ``metadata.user_id``).

        Never a key: a request whose hint is not its key's account is unidentified.

        Returns:
            The account id, or None.
        """
        return None

    def inspect(self, req: Request) -> Inspection | None:
        """Read the request.

        Returns:
            What to check, or None when there is nothing to check (it is forwarded unchanged).

        Raises:
            FormatUnknown: The shape is not the known one.
        """
        raise NotImplementedError

    def refuse(self, req: Request, found: Inspection, texts: Texts, refusal: str) -> Verdict:
        """The refusal as this surface's app shows it.

        Args:
            req: The request.
            found: What ``inspect`` read.
            texts: The gateway's texts.
            refusal: What the person reads.

        Returns:
            An answer, or the rewritten request.
        """
        raise NotImplementedError

    def failed(self, req: Request, message: str) -> Answer:  # ruff: ignore[unused-method-parameter] (the default ignores the request)
        """A refusal before any inspection (format, account, organisation, size).

        Returns:
            The answer.
        """
        return error_answer(403, message)


class FrameAdapter:
    """A surface's WebSocket messages (from the app to the server, and the server's ends)."""

    name: ClassVar[str] = ""
    provider: ClassVar[str] = ""
    gateway_provider: ClassVar[str] = ""
    by_address: ClassVar[bool] = False
    """The WebSocket carries no credential of its own: the person of the Cowork session it names
    (``session``), else, only with ``EVOKAI_PROXY_ADDRESS_IDENTITY=on``, the identity seen last
    from the same PC."""
    event_surface: ClassVar[str] = ""
    """The surface named in the security events (empty: the inspection's)."""
    masks: ClassVar[str] = ""
    """The message format ``gateway.action: mask`` can mask and restore; empty: refuse."""
    hides: ClassVar[str] = ""
    """The format a proxy that keeps the values between requests can mask as well."""
    asks: ClassVar[bool] = False
    """What the app sends here asks a model something, also in a shape this adapter does not
    know."""

    def provider_on(self, host: str) -> str:  # ruff: ignore[unused-method-parameter] (most surfaces have one provider)
        """The gateway provider of a WebSocket on a host.

        Returns:
            Its id.
        """
        return self.gateway_provider

    def read(self, upgrade: Request, content: bytes) -> Inspection | None:  # ruff: ignore[unused-method-parameter] (most surfaces know their format)
        """:meth:`inspect`, for a surface that depends on where the WebSocket goes.

        Returns:
            What to check, or None.
        """
        return self.inspect(content)

    def matches(self, host: str, path: str) -> bool:
        """Whether this adapter reads a WebSocket.

        Returns:
            True when it does.
        """
        raise NotImplementedError

    def key(self, upgrade: Request) -> Key | None:
        """The key of the request that opened the WebSocket.

        Returns:
            The key, or None.
        """
        raise NotImplementedError

    def session(self, upgrade: Request) -> str | None:  # ruff: ignore[unused-method-parameter] (most surfaces name none)
        """The Cowork session the opening request names (``by_address`` adapters).

        Returns:
            The session id, or None.
        """
        return None

    def claims(self, upgrade: Request) -> Claims | None:  # ruff: ignore[unused-method-parameter] (most surfaces state none)
        """The account the opening request states itself.

        Returns:
            The claims, or None.
        """
        return None

    def inspect(self, content: bytes) -> Inspection | None:
        """Read a message from the app.

        Returns:
            What to check, or None when the message carries nothing to check.

        Raises:
            FormatUnknown: It looks like what this adapter reads, in another shape.
        """
        raise NotImplementedError

    def notice(self, texts: Texts, control: str, model: str) -> str:
        """What the person (or the agent) reads when a check refuses a message.

        Returns:
            The text.
        """
        return texts.refusal(control, model)

    def refuse(self, content: bytes, found: Inspection, texts: Texts, notice: str) -> bytes:
        """The message with what it carried replaced (the notice, or the instruction to say it).

        Returns:
            The new message.
        """
        raise NotImplementedError

    def refused(self, content: bytes, found: Inspection, texts: Texts, notice: str) -> Frame:
        """What to do with a message a check refuses.

        Returns:
            The message replaced (``refuse``).
        """
        return Frame(replace=self.refuse(content, found, texts, notice))

    def failed(self, content: bytes, found: Inspection | None, texts: Texts, message: str) -> Frame:  # ruff: ignore[unused-method-parameter] (the default drops the message)
        """A refusal before the checks (format, account, organisation).

        Args:
            content: The message.
            found: What ``inspect`` read (None: the format is not known).
            texts: The gateway's texts.
            message: What the person reads.

        Returns:
            What to do with the message (by default: dropped).
        """
        return Frame(drop=True)

    def proves(self, upgrade: Request, content: bytes) -> bool:  # ruff: ignore[unused-method-parameter] (most surfaces cannot say)
        """Whether a message from the server could come only to the login the WebSocket names.

        An open WebSocket proves nothing by itself: some servers look at the login later, or take
        another one.

        Args:
            upgrade: The request that opened the WebSocket.
            content: The server's message.

        Returns:
            True when it is an answer to that login: its account is then bound to it.
        """
        return False

    def alive(self, content: bytes) -> bool:  # ruff: ignore[unused-method-parameter] (most surfaces send none)
        """Whether a message only keeps the connection open: it is never read nor held.

        Returns:
            True for one that says nothing else.
        """
        return False

    def typed(self, content: bytes) -> bool:  # ruff: ignore[unused-method-parameter] (most do not say)
        """Whether the person surely wrote what is in a message: they may be asked about it.

        Returns:
            True when it says so.
        """
        return False

    def ends(self, content: bytes) -> str | None:  # ruff: ignore[unused-method-parameter] (most surfaces record nothing)
        """Whether a message from the server ends a model answer (it is then recorded).

        Returns:
            The record's outcome (``forwarded``, ``upstream_error``), or None.
        """
        return None


def registry() -> tuple[list[Adapter], list[FrameAdapter]]:
    """Every adapter of this build, the most specific first (``mask`` last).

    Returns:
        (HTTP adapters, WebSocket adapters).
    """
    from evokai.gateway.proxy.adapters import (
        anthropic,
        anything,
        claude,
        copilot,
        models,
        openai,
    )

    return (
        [
            anthropic.Messages(),
            anthropic.CountTokens(),
            claude.Chat(),
            claude.Rpc(),
            claude.Cowork(),
            openai.Responses(),
            openai.ChatGPT(),
            openai.ChatGPTGuest(),
            copilot.Chat(),
            copilot.Completions(),
            anything.Gemini(),
            anything.Anything(),
            models.Model(),
            claude.Mask(),
        ],
        [claude.Bridge(), openai.CodexSocket(), openai.ChatGPTSocket(), anything.AnySocket()],
    )


def providers_with_adapters() -> set[str]:
    """The catalogue providers at least one adapter handles.

    Returns:
        The providers.
    """
    from evokai.gateway.proxy.catalogue import GENERIC

    http, ws = registry()
    return ({a.provider for a in http if not a.mask} | {a.provider for a in ws} | GENERIC) - {""}
