"""A request that goes the whole way of a real one and ends at a provider made of code.

``evokai desktop check`` sends invented data through the doors the tools use: the same address,
the same key, the same controls, the same masking and the same restoring of the values. Inside
:func:`rehearse` the gateway's client to the providers is replaced by one with no network at all,
which keeps what reached it and repeats it in the provider's format. Nothing is recorded, no limit
of the person is used up, and nobody is asked anything.

It holds for the requests made inside the block only (a context variable): the tools' real requests
go on meanwhile as always.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import httpx

from evokai.gateway import force

USAGE = {"input_tokens": 0, "output_tokens": 0}


@dataclass
class Rehearsal:
    """The provider made of code, and what reached it."""

    client: httpx.AsyncClient = field(init=False)
    received: list[httpx.Request] = field(default_factory=list)

    def __post_init__(self) -> None:
        """A client whose only transport is :meth:`_answer`."""
        self.client = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.received.append(request)
        said = json.dumps(repeated(request.url.path, json.loads(request.content))).encode()

        async def body() -> AsyncIterator[bytes]:  # ruff: ignore[unused-async]
            yield said  # as from a network: the answer is read as it arrives

        return httpx.Response(200, headers={"content-type": "application/json"}, content=body())


_now: ContextVar[Rehearsal | None] = ContextVar("evokai_rehearsal", default=None)


def client() -> httpx.AsyncClient | None:
    """The client of the rehearsal under way.

    Returns:
        It, or None for a real request.
    """
    now = _now.get()
    return None if now is None else now.client


def on() -> bool:
    """Whether this request is a rehearsal.

    Returns:
        True when it is: nothing of it is recorded or counted.
    """
    return _now.get() is not None


@contextlib.asynccontextmanager
async def rehearse() -> AsyncGenerator[Rehearsal]:
    """Send every gateway request made inside the block to a provider made of code.

    Yields:
        The rehearsal: what reached the provider is in ``received``.
    """
    now = Rehearsal()
    here, wait = _now.set(now), force.can_wait.set(False)
    try:
        yield now
    finally:
        _now.reset(here)
        force.can_wait.reset(wait)
        await now.client.aclose()


def message(path: str, model: str, text: str) -> dict[str, Any]:
    """The smallest request with a message of the person, in the format of a provider's path.

    Args:
        path: The provider's path (``/v1/messages``, ``.../responses``, ``.../chat/completions``
            or Gemini's ``...:generateContent``).
        model: The model.
        text: What the person writes.

    Returns:
        The request's body.
    """
    if path.endswith("/messages"):
        said = [{"role": "user", "content": text}]
        return {"model": model, "max_tokens": 1024, "messages": said}
    if path.endswith("/responses"):
        content = [{"type": "input_text", "text": text}]
        return {"model": model, "input": [{"type": "message", "role": "user", "content": content}]}
    if path.endswith("/chat/completions"):
        return {"model": model, "messages": [{"role": "user", "content": text}]}
    return {"contents": [{"role": "user", "parts": [{"text": text}]}]}


def read(body: Any) -> str:
    """The text of a message or of an answer made here, in any of the formats.

    Returns:
        Every ``text``, or a ``content`` that is a text, in order.
    """
    if isinstance(body, list):
        return "".join(read(x) for x in body)
    if not isinstance(body, dict):
        return ""
    return "".join(
        v if k in ("text", "content") and isinstance(v, str) else read(v) for k, v in body.items()
    )


def asked(body: dict[str, Any]) -> str:
    """What the person's messages say, without the instructions a request carries beside them.

    Returns:
        Their text, in order.
    """
    said = next((body[k] for k in ("messages", "input", "contents") if body.get(k)), None)
    if not isinstance(said, list):
        return said if isinstance(said, str) else ""
    return read([m for m in said if isinstance(m, dict) and m.get("role") == "user"])


def repeated(path: str, body: dict[str, Any]) -> dict[str, Any]:
    """The answer of a provider that says again what it was told.

    Returns:
        The answer, in the format of the path.
    """
    said, model = asked(body), body.get("model")
    if path.endswith("/messages"):
        return {
            "id": "msg_check",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": said}],
            "stop_reason": "end_turn",
            "usage": USAGE,
        }
    if path.endswith("/responses"):
        content = [{"type": "output_text", "text": said, "annotations": []}]
        item = {"id": "msg_check", "type": "message", "role": "assistant", "content": content}
        return {"id": "resp_check", "object": "response", "status": "completed", "output": [item]}
    if path.endswith("/chat/completions"):
        answer = {"role": "assistant", "content": said}
        choice = {"index": 0, "message": answer, "finish_reason": "stop"}
        return {"id": "check", "object": "chat.completion", "model": model, "choices": [choice]}
    content = {"role": "model", "parts": [{"text": said}]}
    return {"candidates": [{"index": 0, "content": content, "finishReason": "STOP"}]}
