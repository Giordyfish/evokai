"""Pass-through to the provider: headers in and out, the body and the stream byte for byte.

What is dropped on the way up: the hop-by-hop headers (``connection``, ``keep-alive``,
``transfer-encoding``, ``te``, ``trailer``, ``upgrade``, ``proxy-*``), ``host`` and
``content-length`` (recomputed for the same bytes), and ``x-evokai-key``. Everything else goes as it
came, ``authorization`` (the person's own login) and every ``anthropic-*`` header included.

On the way down: the provider's status, headers (but the hop-by-hop ones, and ``date`` and
``server``, which this server sets itself) and body, streamed as each chunk arrives, without
decoding it (``content-encoding`` stays as the provider sent it). The tokens are read from a copy of
the stream as it passes: nothing is buffered before the person's tool gets it.

A person's tool that goes away cancels the request to the provider at once.

A masked request (``evokai.gateway.masking``) is the one exception on the way down: its answer goes
through a transform that puts the real values back in place of the placeholders, so it loses its
``content-length`` (and its ``content-encoding`` when the transform decompressed it).
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import logging
import re
import time
import zlib
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from typing import Any

import anyio
import httpx
from starlette.responses import JSONResponse, Response
from starlette.types import Receive, Scope, Send

from evokai.gateway.tools import KEY_HEADER, TOOL_HEADER

log = logging.getLogger("evokai.gateway")

HOP_BY_HOP = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "proxy-connection",
    "te",
    "trailer",
    "trailers",
    "transfer-encoding",
    "upgrade",
})
DESKTOP_HEADER = "x-evokai-desktop"
"""How Evokai Desktop knows its own lines in a tool's settings; it never reaches the provider."""
REQUEST_DROP = HOP_BY_HOP | {"host", "content-length", KEY_HEADER, DESKTOP_HEADER, TOOL_HEADER}
_OURS = re.compile(
    r"x-forwarded-.*|forwarded|via|x-real-ip|x-original-.*|(?:x-|true-|x-true-|x-cluster-)?client-ip"
    r"|x-correlation-id|x-amzn-trace-id|x-azure-(?:clientip|fdid|ref|requestchain|socketip)"
    r"|x-envoy-.*|x-auth-request-.*|x-ms-(?:client-principal.*|token-aad-.*)|cookie"
    r"|cf-(?:connecting-ip.*|ray|ipcountry|visitor|access-(?:jwt|authenticated).*)"
)
"""What a proxy in front of the gateway adds: who asks and from where is not for a provider, and no
tool of the gateway has cookies."""
_READABLE = ("gzip", "x-gzip", "deflate", "identity")
"""The encodings of an answer whose tokens are counted."""
RESPONSE_DROP = HOP_BY_HOP | {"date", "server"}
_HTTPX_DEFAULTS = ("accept", "accept-encoding", "user-agent")
"""Headers httpx adds on its own: removed again when the tool did not send them."""
_TELLS = (b'"usage"', b"message_stop", b"[DONE]", b'"usageMetadata"', b'"finishReason"')
CHARS_PER_TOKEN = 4
MAX_ESTIMATE = 200_000
"""The most tokens a request is taken for when nobody says how many (a picture is long, and few)."""
EVENT_BYTES = 120
"""Bytes of a streamed answer for each of its tokens, about: an event is mostly its envelope."""
_ENDS = ("response.completed", "response.incomplete", "response.failed")
"""The events that end a Responses stream, each with what it took."""
MAX_JSON_USAGE = 4_000_000
"""Bytes of an answer, or of an event of a stream, parsed for its usage."""
TAIL = 256_000
"""The last bytes of a longer one, where providers write the usage."""
MOST_GUESSED = 64_000
"""Output tokens recorded at most for an answer that does not say how many it took."""
_COUNTS = re.compile(rb'(?<!\\)"(usage|usageMetadata)"\s*:\s*(?=\{)')


def upstream_headers(raw: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """The request headers that go to the provider, in their order, duplicates kept.

    Of the encodings the tool takes, only those the gateway can read for the tokens are asked for.

    Returns:
        (name, value) pairs.
    """
    out = []
    for k, v in raw:
        name = k.decode("latin-1").lower()
        if name in REQUEST_DROP or _OURS.fullmatch(name):
            continue
        out.append((k, _encodings(v) if name == "accept-encoding" else v))
    return out


def _encodings(asked: bytes) -> bytes:
    """The encodings a tool takes, without the ones in which the tokens could not be counted.

    Returns:
        The header's value.
    """
    known = [x.strip() for x in asked.decode("latin-1").split(",")]
    known = [x for x in known if x.partition(";")[0].strip().lower() in _READABLE]
    return ", ".join(known).encode("latin-1") or b"identity"


def downstream_headers(raw: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    """The provider's response headers that go back to the tool.

    Returns:
        (name, value) pairs (names lower-case, as ASGI wants them).
    """
    out = []
    for k, v in raw:
        name = k.decode("latin-1").lower()
        if name not in RESPONSE_DROP:
            out.append((name.encode("latin-1"), v))
    return out


def build_request(
    client: httpx.AsyncClient,
    url: str,
    raw: list[tuple[bytes, bytes]],
    body: bytes,
    method: str = "POST",
) -> httpx.Request:
    """The request to the provider: the tool's headers (but the dropped ones) and its bytes.

    Returns:
        The request.
    """
    content = body if method == "POST" else None
    req = client.build_request(method, url, headers=upstream_headers(raw), content=content)
    sent = {k.decode("latin-1").lower() for k, _ in raw}
    for name in _HTTPX_DEFAULTS:
        if name not in sent and name in req.headers:
            del req.headers[name]
    return req


# Usage, read from the answer as it passes


class Usage:
    """Tokens read from an answer: the SSE events or the JSON body, never kept otherwise."""

    def __init__(self, provider: str, content_type: str, encoding: str = "") -> None:
        """Start reading.

        Args:
            provider: ``anthropic``, ``openai`` or ``github`` (which events carry the usage;
                OpenAI's and Copilot's are the Responses or the chat completions usage).
            content_type: The answer's content type (none: told from its first bytes, as
                ChatGPT's Codex backend streams without one).
            encoding: Its ``content-encoding``: a copy of a ``gzip`` or ``deflate`` answer is
                decompressed to read it (the tool still gets the provider's bytes); the usage of
                another encoding is not read.
        """
        self.provider = provider
        self.sse = content_type.startswith("text/event-stream")
        self.json = content_type.startswith("application/json")
        encoding = encoding.strip().lower()
        self._inflate: Any = None
        if encoding in ("gzip", "x-gzip"):
            self._inflate = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            self._inflate = zlib.decompressobj()
        self._sniff = not content_type.strip()
        self.off = (encoding not in ("", "identity") and self._inflate is None) or not (
            self.sse or self.json or self._sniff
        )
        self._buf = b""
        self._long = False
        """What is in the buffer is the end of something longer than ``MAX_JSON_USAGE``."""
        self._unread = self.off and (self.sse or self.json or self._sniff)
        self._events = 0
        self._seen = False
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read = 0
        self.cache_write = 0
        self.bytes = 0
        self.complete = False
        """The answer's last event passed (``message_stop``, ``response.completed``): a tool
        that hangs up after it got a whole answer."""

    def feed(self, chunk: bytes) -> None:
        """Read a chunk."""
        self.bytes += len(chunk)
        if self.off:
            return
        if self._inflate is None:
            self._read(chunk)
            return
        while chunk and not self.off:
            try:
                out = self._inflate.decompress(chunk, MAX_JSON_USAGE)
            except zlib.error:
                self.off = self._unread = True
                return
            chunk = self._inflate.unconsumed_tail
            if not out:
                break
            self._read(out)

    def _read(self, chunk: bytes) -> None:
        if self._sniff:
            head = (self._buf + chunk).lstrip()
            if not head:
                self._buf += chunk
                return
            self._sniff = False
            self.sse = head.startswith((b"event:", b"data:", b":", b"id:", b"retry:"))
            self.json = head.startswith(b"{")
            self.off = not (self.sse or self.json)
            chunk, self._buf = self._buf + chunk, b""
            if self.off:
                return
        if self.json:
            self._buf += chunk
            self._shorten()
            return
        self._buf += chunk
        while True:
            cut = _event_end(self._buf)
            if cut is None:
                break
            event, self._buf = self._buf[: cut[0]], self._buf[cut[1] :]
            long, self._long = self._long, False
            self._events += 1
            if long:
                self._tail(event)
            elif any(mark in event for mark in _TELLS):
                self._event(event)
        self._shorten()

    def _shorten(self) -> None:
        """Keep only the end of what is too long to parse: a last event has the whole answer."""
        if len(self._buf) > (2 * TAIL if self._long else MAX_JSON_USAGE):
            self._buf, self._long = self._buf[-TAIL:], True

    def _tail(self, data: bytes) -> None:
        """Take the counts at the end of something too long to parse."""
        for m in reversed(list(_COUNTS.finditer(data))):
            text = data[m.end() : m.end() + 20_000].decode("utf-8", "replace")
            try:
                found = json.JSONDecoder().raw_decode(text)[0]
            except (ValueError, RecursionError):
                continue
            if m[1] == b"usage":
                self._usage(found)
            else:
                self._gemini({"usageMetadata": found})
            if self._seen:
                return

    def settle(self, sent: int) -> None:
        """Count what the answer did not say: a cap is the sum of what is recorded.

        A tool may not ask for the usage, or hang up before the event that has it: the tokens are
        then estimated from the sizes.

        Args:
            sent: The request's bytes.
        """
        if not self.input_tokens:
            self.input_tokens = min(sent // CHARS_PER_TOKEN, MAX_ESTIMATE)
        if not self.output_tokens or (self.sse and not self.complete):
            each = EVENT_BYTES if self.sse else CHARS_PER_TOKEN
            self.output_tokens = max(self.output_tokens, min(self.bytes // each, MAX_ESTIMATE))

    def finish(self) -> None:
        """The answer ended: read a JSON body, or the last SSE event without its blank line.

        One that does not say what it took counts for about what it is long, not for nothing.
        """
        self._last()
        self._buf = b""
        if self._seen:
            return
        if self.sse and not self.off:  # an event has about one token
            self.output_tokens = min(self._events, MOST_GUESSED)
        elif self._unread:
            self.output_tokens = min(self.bytes // 4, MOST_GUESSED)

    def _last(self) -> None:
        if self.off:
            return
        if self._long:
            self._tail(self._buf)
            self._unread = True
        elif self.json and self._buf:
            try:
                data = json.loads(self._buf)
            except (ValueError, RecursionError):
                self._unread = True
                return
            for piece in data if isinstance(data, list) else ():
                self._gemini(piece)
            if isinstance(data, dict):
                self._gemini(data)
                self._usage(data.get("usage"))
                if isinstance(data.get("response"), dict):
                    self._usage(data["response"].get("usage"))
        elif self._buf and any(mark in self._buf for mark in _TELLS):
            self._event(self._buf)

    def _event(self, event: bytes) -> None:
        data = b"\n".join(
            line[5:].lstrip() for line in event.splitlines() if line.startswith(b"data:")
        )
        if data.strip() == b"[DONE]":  # the end of a chat completions stream
            self.complete = True
            return
        try:
            payload = json.loads(data)
        except (ValueError, RecursionError):
            return
        if not isinstance(payload, dict):
            return
        if self._gemini(payload):
            return
        kind = payload.get("type")
        if kind is None and "choices" in payload:
            self._usage(payload.get("usage"))
            return
        if kind == "message_start" and isinstance(payload.get("message"), dict):
            self._usage(payload["message"].get("usage"))
        elif kind == "message_delta":
            self._usage(payload.get("usage"))
        elif kind == "message_stop":
            self.complete = True
        elif kind in _ENDS and isinstance(payload.get("response"), dict):
            self._usage(payload["response"].get("usage"))
            self.complete = True

    def _gemini(self, piece: Any) -> bool:
        """Take the counts of a Gemini answer, or of a piece of it.

        Returns:
            Whether it was one.
        """
        if self.provider != "google" or not isinstance(piece, dict):
            return False
        u = piece.get("usageMetadata")
        if isinstance(u, dict):
            self._seen = True

            def num(*names: str) -> int:
                found = [u.get(n) for n in names]
                return sum(int(v) for v in found if isinstance(v, int) and v > 0)

            self.input_tokens = num("promptTokenCount", "toolUsePromptTokenCount")
            self.output_tokens = num("candidatesTokenCount", "thoughtsTokenCount")
            self.cache_read = num("cachedContentTokenCount")
        self.complete = self.complete or any(
            isinstance(c, dict) and c.get("finishReason") for c in piece.get("candidates") or []
        )
        return True

    def _usage(self, u: Any) -> None:
        """Take the counts a usage object states (later events state the running totals)."""
        if not isinstance(u, dict):
            return
        self._seen = True

        def num(v: Any) -> int | None:
            return int(v) if isinstance(v, int | float) and not isinstance(v, bool) else None

        anthropic_shape = "cache_read_input_tokens" in u or "cache_creation_input_tokens" in u
        if self.provider in ("openai", "github", "mistral") and not anthropic_shape:
            # Responses (input_tokens) or chat completions (prompt_tokens) usage.
            details = u.get("input_tokens_details") or u.get("prompt_tokens_details")
            cached = num(details.get("cached_tokens")) if isinstance(details, dict) else None
            tokens_in = num(u.get("input_tokens"))
            tokens_in = tokens_in if tokens_in is not None else num(u.get("prompt_tokens"))
            tokens_out = num(u.get("output_tokens"))
            tokens_out = tokens_out if tokens_out is not None else num(u.get("completion_tokens"))
            if tokens_in is not None:
                self.input_tokens = tokens_in
            if tokens_out is not None:
                self.output_tokens = tokens_out
            if cached is not None:
                self.cache_read = cached
            return
        # Anthropic: input_tokens excludes the cache; the record counts every input token.
        plain = num(u.get("input_tokens"))
        read = num(u.get("cache_read_input_tokens"))
        write = num(u.get("cache_creation_input_tokens"))
        if read is not None:
            self.cache_read = read
        if write is not None:
            self.cache_write = write
        if plain is not None:
            self.input_tokens = plain + self.cache_read + self.cache_write
        elif read is not None or write is not None:
            self.input_tokens = max(self.input_tokens, self.cache_read + self.cache_write)
        if (v := num(u.get("output_tokens"))) is not None:
            self.output_tokens = v


def _event_end(buf: bytes) -> tuple[int, int] | None:
    """Where the first SSE event of a buffer ends (a blank line), and where the next starts.

    Returns:
        (end of the event, start of the next), or None when no event is complete.
    """
    at = [(i, n) for i, n in ((buf.find(b"\n\n"), 2), (buf.find(b"\r\n\r\n"), 4)) if i >= 0]
    if not at:
        return None
    i, n = min(at)
    return i, i + n


# The answer


class Relay(Response):
    """Streams the provider's answer to the tool as it arrives, and cancels it if the tool goes."""

    def __init__(
        self,
        upstream: httpx.Response,
        usage: Usage,
        done: Callable[[str], Awaitable[None]],
        transform: Any = None,
        hold: Callable[[Callable[[], None]], AbstractContextManager[None]] | None = None,
    ) -> None:
        """Hold the provider's answer.

        Args:
            upstream: The provider's streamed answer (its headers already read).
            usage: Reads the tokens from a copy of each chunk.
            done: Called once with the outcome (``forwarded``, ``upstream_error``, ``failed``,
                ``cancelled``) when the answer has ended, whatever happened.
            transform: Changes the answer's bytes on the way (``masking.Transform``: ``feed``
                and ``finish``), or None to pass them as they came.
            hold: What may end the answer before its end while it is streamed
                (``ending.Running``: the person's key was revoked).
        """
        self.hold = hold or (lambda _: contextlib.nullcontext())
        self.upstream = upstream
        self.usage = usage
        self.done = done
        self.transform = transform
        self.status_code = upstream.status_code
        self.background = None
        self.raw_headers = downstream_headers(upstream.headers.raw)
        if transform is not None:
            drop = {b"content-length"}
            if transform.decompresses:
                drop.add(b"content-encoding")
            self.raw_headers = [(k, v) for k, v in self.raw_headers if k not in drop]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:  # ruff: ignore[unused-method-parameter]
        """Stream the answer."""
        outcome = "cancelled"
        try:
            async with anyio.create_task_group() as tg:

                async def watch() -> None:
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            tg.cancel_scope.cancel()
                            return

                tg.start_soon(watch)
                with self.hold(tg.cancel_scope.cancel):
                    outcome = await self._stream(send)
                tg.cancel_scope.cancel()
        finally:
            with anyio.CancelScope(shield=True):
                await self.upstream.aclose()
                self.usage.finish()
                if outcome == "cancelled" and self.usage.complete:
                    outcome = "forwarded"  # the tool hung up after the answer's last event
                try:
                    await self.done(outcome)
                except Exception as e:
                    log.warning("gateway_not_recorded", extra={"error_type": type(e).__name__})

    async def _stream(self, send: Send) -> str:
        """Send the provider's answer as it arrives.

        Returns:
            ``forwarded`` or ``upstream_error`` once it ended cleanly; ``failed`` when the
            provider's stream broke and ``cancelled`` when the tool went away: the tool's
            connection then ends without a clean end, so it knows the answer is incomplete.
        """
        try:
            await send({
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers,
            })
            async for chunk in self.upstream.aiter_raw():
                self.usage.feed(chunk)
                out = self.transform.feed(chunk) if self.transform is not None else chunk
                if out:
                    await send({"type": "http.response.body", "body": out, "more_body": True})
                if self.transform is not None and (out := await self.transform.judged()):
                    await send({"type": "http.response.body", "body": out, "more_body": True})
            tail = b""
            if self.transform is not None:
                tail = self.transform.finish() + await self.transform.judged()
            await send({"type": "http.response.body", "body": tail, "more_body": False})
        except (httpx.HTTPError, OSError) as e:
            log.info("gateway_stream_ended", extra={"error_type": type(e).__name__})
            return "failed" if isinstance(e, httpx.HTTPError) else "cancelled"
        return "forwarded" if self.status_code < 400 else "upstream_error"


def anthropic_error(status: int, kind: str, message: str, **headers: str) -> JSONResponse:
    """An error in Anthropic's shape, which Claude Code shows the person.

    Returns:
        The response.
    """
    return JSONResponse(
        {"type": "error", "error": {"type": f"{kind}_error", "message": message}},
        status_code=status,
        headers=headers or None,
    )


def openai_error(
    status: int, kind: str, message: str, code: str | None = None, **headers: str
) -> JSONResponse:
    """An error in OpenAI's shape, which Codex shows the person.

    Returns:
        The response.
    """
    return JSONResponse(
        {"error": {"message": message, "type": f"{kind}_error", "code": code, "param": None}},
        status_code=status,
        headers=headers or None,
    )


_GOOGLE_STATUS = {
    400: "INVALID_ARGUMENT",
    401: "UNAUTHENTICATED",
    403: "PERMISSION_DENIED",
    404: "NOT_FOUND",
    429: "RESOURCE_EXHAUSTED",
}


def gemini_error(status: int, kind: str, message: str, **headers: str) -> JSONResponse:  # ruff: ignore[unused-function-parameter]
    """An error in Google's shape, which Gemini's tools show the person.

    Returns:
        The response.
    """
    name = _GOOGLE_STATUS.get(status, "UNAVAILABLE")
    return JSONResponse(
        {"error": {"code": status, "message": message, "status": name}},
        status_code=status,
        headers=headers or None,
    )


CHATGPT = "chatgpt"
"""The upstream of a Codex request made with a ChatGPT login (provider ``openai``)."""
CHATGPT_CLAIM = "https://api.openai.com/auth"
"""The claim a ChatGPT login's token carries (with ``chatgpt_account_id``)."""


def openai_login(authorization: str) -> str | None:
    """Which login a Codex request carries, from its ``Authorization`` header.

    Returns:
        ``chatgpt`` (a ChatGPT login's token), ``openai`` (an API key), or None.
    """
    token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    if token.startswith("sk-"):
        return "openai"
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, binascii.Error):
        return None
    return CHATGPT if isinstance(claims, dict) and CHATGPT_CLAIM in claims else None


def elapsed_ms(t0: float) -> int:
    """Milliseconds since a ``perf_counter`` reading.

    Returns:
        The time.
    """
    return int((time.perf_counter() - t0) * 1000)
