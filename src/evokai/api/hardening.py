"""HTTP hardening of every response: security headers, CORS for browser sessions, body limits.

One pure ASGI middleware (it never buffers a streamed answer):

- **headers** on every response: ``X-Content-Type-Options: nosniff``, a ``Referrer-Policy``, no
  framing (``X-Frame-Options: DENY`` and a CSP ``frame-ancestors 'none'``; API responses get
  ``default-src 'none'``, the console keeps its own policy), ``Strict-Transport-Security`` when the
  request came over HTTPS (directly or through a proxy saying so), ``Cache-Control: no-store`` on
  API answers that do not set one (tokens, conversations);
- **CORS** on the browser session API (``/v1/session/*``) only: the origins every application
  allows, never with cookies (no ``Access-Control-Allow-Credentials``: session tokens travel in
  ``Authorization``); each application's own origin list is still checked on every request
  (``api.deps.session``);
- **body size**: requests larger than the limit get 413 before the route reads them, from
  ``Content-Length`` and while a chunked body is read (the session API takes less than the server
  API, whose runs carry attachments). A chat message may carry the files a person attaches
  (``EVOKAI_ATTACHMENTS_REQUEST_MB``) only when its session token says so (the application is
  granted ``attachments`` and the agent has them on): that is resolved before the body is read, so
  any other session never gets more than the session limit parsed or decoded. A recording to
  transcribe takes ``EVOKAI_TRANSCRIBE_MAX_BYTES``; a text to speak and a client tool's result take
  a small JSON body.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from evokai.core.util import TtlCache
from evokai.gateway.tools import KEY_HEADER, TOOL_HEADER

API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
HSTS = "max-age=31536000; includeSubDomains"
SESSION_BODY_LIMIT = 2_000_000
"""Bytes: a chat message with its page context and an external history (at most 400,000 characters
are kept of it)."""
BODY_LIMIT = 8_000_000
"""Bytes: a server run with its attachments, an agent definition, a skill."""
CHAT_EXTRA = 2_000_000
"""Bytes a chat message may carry beside its attachments (text, page context, external history)."""
SMALL_BODY_LIMIT = 256_000
"""Bytes: a text to speak (at most 20,000 characters, each escaped in JSON at most 6 bytes) or a
client tool's result (at most 32 KB as JSON, with a reason of 2,000 characters)."""
SMALL_BODY_PATHS = ("/v1/session/speech", "/v1/session/tool-results")
DOOR_LIMIT = 1_000_000
"""Bytes: a call of a shared tool (its arguments take at most 100,000 characters)."""
GATEWAY_LIMIT = 32_000_000
"""Bytes: a request through a gateway (the Anthropic Messages API takes up to 32 MB)."""
UPLOAD_LIMIT = 200_000_000
"""Bytes: a knowledge document upload (the service applies ``EVOKAI_KNOWLEDGE_MAX_FILE_MB``)."""
CORS_HEADERS = "authorization, content-type, accept, last-event-id, x-correlation-id"
CORS_EXPOSE = "x-turn-id, x-correlation-id"
CORS_METHODS = "GET, POST, PATCH, DELETE, OPTIONS"

OriginsFn = Callable[[], Awaitable[set[str]]]
TakesFilesFn = Callable[[str | None], Awaitable[bool]]
"""Whether a chat request may carry attachments, from its ``Authorization`` header."""


class Hardening:
    """Security headers, CORS for the session API and body limits."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        base_path: str,
        origins: OriginsFn,
        attachments_mb: int = 0,
        takes_files: TakesFilesFn | None = None,
        transcribe_bytes: int = 0,
    ) -> None:
        """Wrap the application.

        Args:
            app: The wrapped ASGI app.
            base_path: Where the API is mounted (``/agent``).
            origins: The browser origins every application allows (cached by the caller).
            attachments_mb: The files one chat message may carry
                (``EVOKAI_ATTACHMENTS_REQUEST_MB``): the body limit of ``POST /v1/session/chat``
                grows by them, base64 included, when ``takes_files`` says the request may carry
                files.
            takes_files: Whether a chat request may carry attachments
                (``session_routes.takes_attachments``); without it a chat keeps the session limit.
            transcribe_bytes: The largest recording ``POST /v1/session/transcribe`` takes
                (``EVOKAI_TRANSCRIBE_MAX_BYTES``); the route checks it again as it reads.
        """
        self.app = app
        self.chat_limit = max(SESSION_BODY_LIMIT, attachments_mb * 1_000_000 * 4 // 3 + CHAT_EXTRA)
        self.base = base_path.rstrip("/")
        self.origins = origins
        self.takes_files = takes_files
        self.transcribe_limit = max(SESSION_BODY_LIMIT, transcribe_bytes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Handle a request."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        headers = {k.decode().lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        session_api = path == f"{self.base}/v1/session" or path.startswith(
            f"{self.base}/v1/session/"
        )
        console = path.startswith(f"{self.base}/admin")
        https = scope.get("scheme") == "https" or headers.get("x-forwarded-proto", "") == "https"
        origin = headers.get("origin")
        cors_origin = origin if session_api and origin and origin in await self.origins() else None

        if session_api and scope.get("method") == "OPTIONS":
            await self._preflight(send, cors_origin, https)
            return

        limit = SESSION_BODY_LIMIT if session_api else BODY_LIMIT
        length = headers.get("content-length")
        if path == f"{self.base}/v1/session/chat" and not (
            length and length.isdigit() and int(length) <= limit
        ):
            limit = await self._chat_limit(headers.get("authorization"))
        elif path == f"{self.base}/v1/session/transcribe":
            limit = self.transcribe_limit
        elif path in {f"{self.base}{p}" for p in SMALL_BODY_PATHS}:
            limit = SMALL_BODY_LIMIT
        if path.startswith(f"{self.base}/v1/admin/knowledge/") and path.endswith("/documents"):
            limit = UPLOAD_LIMIT
        elif path == f"{self.base}/mcp/data":
            limit = DOOR_LIMIT
        elif path.startswith((f"{self.base}/oauth/", f"{self.base}/data/")):
            limit = SMALL_BODY_LIMIT
        elif path.startswith(f"{self.base}/gw/"):
            limit = GATEWAY_LIMIT
        if length and length.isdigit() and int(length) > limit:
            await _too_large(send, https)
            return
        received = {"n": 0, "over": False, "answered": False}

        async def counted() -> Message:
            if received["over"]:
                return {"type": "http.request", "body": b"", "more_body": False}
            message = await receive()
            if message["type"] == "http.request":
                received["n"] += len(message.get("body", b""))
                if received["n"] > limit:
                    # End the body here: whatever the route answers, the client gets 413.
                    received["over"] = True
                    return {"type": "http.request", "body": b"", "more_body": False}
            return message

        async def send_hardened(message: Message) -> None:
            if received["over"]:
                if not received["answered"]:
                    received["answered"] = True
                    await _too_large(send, https)
                return
            if message["type"] == "http.response.start":
                h = list(message.get("headers", []))
                names = {k.lower() for k, _ in h}
                for k, v in _security_headers(console, https, cors_origin):
                    if k not in names:
                        h.append((k, v))
                if not console and b"cache-control" not in names:
                    h.append((b"cache-control", b"no-store"))
                message["headers"] = h
            await send(message)

        await self.app(scope, counted, send_hardened)

    async def _chat_limit(self, authorization: str | None) -> int:
        """The body limit of a chat message larger than the session limit, or of unknown length.

        Returns:
            The attachments limit when the request may carry files, else the session limit (also
            when the check itself fails).
        """
        if self.takes_files is None or self.chat_limit <= SESSION_BODY_LIMIT:
            return SESSION_BODY_LIMIT
        try:
            ok = await self.takes_files(authorization)
        except Exception:  # fail closed: the session limit
            ok = False
        return self.chat_limit if ok else SESSION_BODY_LIMIT

    async def _preflight(self, send: Send, origin: str | None, https: bool) -> None:
        headers = list(_security_headers(False, https, None))
        if origin:
            headers += [
                (b"access-control-allow-origin", origin.encode()),
                (b"access-control-allow-methods", CORS_METHODS.encode()),
                (b"access-control-allow-headers", CORS_HEADERS.encode()),
                (b"access-control-max-age", b"600"),
                (b"vary", b"Origin"),
            ]
        await send({
            "type": "http.response.start",
            "status": 204 if origin else 403,
            "headers": headers,
        })
        await send({"type": "http.response.body", "body": b""})


def _security_headers(
    console: bool, https: bool, cors_origin: str | None
) -> list[tuple[bytes, bytes]]:
    out = [
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"same-origin" if console else b"no-referrer"),
        (b"cross-origin-opener-policy", b"same-origin"),
    ]
    if not console:
        out.append((b"content-security-policy", API_CSP.encode()))
    if https:
        out.append((b"strict-transport-security", HSTS.encode()))
    if cors_origin:
        out += [
            (b"access-control-allow-origin", cors_origin.encode()),
            (b"access-control-expose-headers", CORS_EXPOSE.encode()),
            (b"vary", b"Origin"),
        ]
    return out


async def _too_large(send: Send, https: bool) -> None:
    body = json.dumps({"error": "too_large", "message": "Request too large."}).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
        *_security_headers(False, https, None),
    ]
    await send({"type": "http.response.start", "status": 413, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def origin_cache(store: Any) -> OriginsFn:
    """The browser origins of every application, read at most every 30 seconds.

    Returns:
        An async function returning the set of origins.
    """
    cache: TtlCache[str, set[str]] = TtlCache(1, 30)

    async def origins() -> set[str]:
        hit = cache.get("all")
        if hit is None:
            hit = {
                o.rstrip("/")
                for a in await store.applications.all()
                if a.status == "active"
                for o in a.allowed_origins or []
            }
            cache.set("all", hit)
        return hit

    return origins


class OwnHost:
    """Answer only requests addressed to this computer by name (Evokai Desktop).

    The service listens on the loopback address alone, but a web page can point its own domain
    there (DNS rebinding) and have the person's browser call it: such a request names that domain
    in ``Host``. It is refused whatever it asks.
    """

    def __init__(self, app: ASGIApp, *, port: int) -> None:
        """Wrap the application."""
        self.app = app
        self.hosts = {f"{h}:{port}".encode() for h in ("127.0.0.1", "localhost")}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass a request for this computer; refuse any other."""
        if scope["type"] in ("http", "websocket"):
            named = [v.lower() for k, v in scope.get("headers", []) if k == b"host"]
            if len(named) != 1 or named[0] not in self.hosts:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                headers = [(b"content-type", b"text/plain"), (b"cache-control", b"no-store")]
                await send({"type": "http.response.start", "status": 421, "headers": headers})
                await send({"type": "http.response.body", "body": b"Not this computer."})
                return
            # When a tool was last served: an update waits for a quiet moment.
            own = ("/v1/console", "/v1/desktop", "/admin")
            if "app" in scope and not any(p in scope["path"] for p in own):
                scope["app"].state.used_at = time.monotonic()
        await self.app(scope, receive, send)


class KeyInPath:
    """The gateway's address for a tool that cannot send a header (Evokai Desktop).

    ``{base}/gw/with/{key}/{tool}/...`` is read as ``{base}/gw/...`` with the key and the tool's
    name in their headers. It comes before everything that writes a path in a log, and exists only
    on a person's computer: on a server the address would pass through other people's logs.
    """

    def __init__(self, app: ASGIApp, *, base_path: str) -> None:
        """Wrap the application."""
        self.app = app
        self.prefix = f"{base_path}/gw/with/"
        self.gw = f"{base_path}/gw/"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Read the address of such a tool; pass anything else as it is."""
        path = scope.get("path", "")
        if scope["type"] == "http" and path.startswith(self.prefix):
            key, _, rest = path.removeprefix(self.prefix).partition("/")
            tool, _, rest = rest.partition("/")
            names = (KEY_HEADER.encode(), TOOL_HEADER.encode())
            headers = [(k, v) for k, v in scope["headers"] if k.lower() not in names]
            said = zip(names, (key.encode(), tool.encode()), strict=True)
            path = self.gw + rest
            scope = {**scope, "path": path, "raw_path": path.encode(), "headers": [*headers, *said]}
        await self.app(scope, receive, send)
