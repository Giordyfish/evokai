"""Messages between the instances of the service, over the shared state (Redis or Valkey).

With one instance there is nobody to talk to and nothing is sent. With several, an instance can

- ``tell`` every other one that something changed (an agent was published, a policy saved), so
  their short caches are dropped at once instead of when they expire;
- ``ask`` one of them to do something only it can (stop a turn it runs, hand a client tool's
  result to it), and read the answer.

A message is encrypted with the deployment's key (it may carry a person's data, and who can write
to Redis must not be able to forge one) and is never kept: an instance that is not listening does
not get it later. So a message only ever makes something happen sooner; what must happen has its
own expiry or its own fallback.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any

from cryptography.fernet import InvalidToken

from evokai.core.security import Keyring
from evokai.core.shared import SharedState

log = logging.getLogger("evokai.bus")

EVERYONE = "bus:all"
MAX_AGE = 30.0
"""Seconds after which a message is ignored (one sent again by someone else)."""

Handler = Callable[[dict[str, Any]], Awaitable[Any]]
"""Handles a message's body; what it returns answers an ``ask``."""


class Bus:
    """One instance's end of the line."""

    def __init__(self, shared: SharedState, keyring: Keyring) -> None:
        """Create it; ``start`` begins to listen.

        Args:
            shared: The shared state.
            keyring: Encrypts the messages.
        """
        self.shared = shared
        self.keyring = keyring
        self.id = secrets.token_hex(8)
        """This instance, for as long as it runs."""
        self.ready = asyncio.Event()
        self._handlers: dict[str, list[Handler]] = {}
        self._answers: dict[str, asyncio.Future[Any]] = {}
        self._listener: asyncio.Task[None] | None = None
        self._work: set[asyncio.Task[Any]] = set()

    @property
    def active(self) -> bool:
        """Whether there may be other instances to talk to.

        Returns:
            True with a shared Redis and once started.
        """
        return self.shared.kind == "redis" and self._listener is not None

    def on(self, topic: str, handler: Handler) -> None:
        """Handle a topic (every handler of a topic runs; the last one's result is the answer)."""
        self._handlers.setdefault(topic, []).append(handler)

    def start(self) -> None:
        """Begin to listen (idempotent; nothing to do without a shared Redis)."""
        if self.shared.kind == "redis" and self._listener is None:
            self._listener = asyncio.create_task(
                self.shared.listen([EVERYONE, f"bus:{self.id}"], self._got, self.ready)
            )

    async def close(self) -> None:
        """Stop listening."""
        tasks = [t for t in (self._listener, *self._work) if t is not None]
        self._listener = None
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    def tell(self, topic: str, **body: Any) -> None:
        """Tell every other instance (not awaited: what is told is already true here)."""
        if self.active:
            self._spawn(self._send(EVERYONE, {"topic": topic, "body": body}))

    async def ask(
        self, instance: str, topic: str, body: dict[str, Any], timeout: float = 2.0
    ) -> Any:
        """Ask one instance and wait for its answer.

        Returns:
            What its handler returned; None when it is gone, failed, or took too long.
        """
        if not self.active:
            return None
        ref = secrets.token_hex(8)
        answer: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._answers[ref] = answer
        try:
            sent = await self._send(f"bus:{instance}", {"topic": topic, "body": body, "ref": ref})
            if not sent:
                return None  # nobody listens there any more
            return await asyncio.wait_for(answer, timeout)
        except TimeoutError:
            log.warning("bus_no_answer", extra={"topic": topic})
            return None
        finally:
            self._answers.pop(ref, None)

    async def listening(self, instance: str) -> bool:
        """Whether an instance is there.

        Returns:
            True when it listens.
        """
        return await self.shared.listeners(f"bus:{instance}") > 0

    async def instances(self) -> int:
        """How many instances are listening, this one included.

        Returns:
            At least 1.
        """
        return max(1, await self.shared.listeners(EVERYONE)) if self.active else 1

    def _spawn(self, aw: Any) -> None:
        task = asyncio.ensure_future(aw)
        self._work.add(task)
        task.add_done_callback(self._work.discard)

    async def _send(self, channel: str, message: dict[str, Any]) -> int:
        text = json.dumps({**message, "from": self.id, "at": time.time()}, default=str)
        return await self.shared.publish(channel, self.keyring.encrypt(text))

    def _got(self, sealed: str) -> None:
        try:
            message = json.loads(self.keyring.fernet.decrypt(sealed.encode()))
        except (InvalidToken, ValueError):
            log.warning("bus_message_refused")  # not written with this deployment's key
            return
        if message["from"] == self.id or abs(time.time() - message["at"]) > MAX_AGE:
            return
        if message["topic"] == "answer":
            waiting = self._answers.get(message["body"]["ref"])
            if waiting is not None and not waiting.done():
                waiting.set_result(message["body"]["value"])
            return
        self._spawn(self._handle(message))

    async def _handle(self, message: dict[str, Any]) -> None:
        value = None
        for handler in self._handlers.get(message["topic"], []):
            try:
                value = await handler(message["body"])
            except Exception as e:
                log.warning(
                    "bus_handler_failed",
                    extra={"topic": message["topic"], "error": type(e).__name__},
                )
        if ref := message.get("ref"):
            answer = {"topic": "answer", "body": {"ref": ref, "value": value}}
            await self._send(f"bus:{message['from']}", answer)
