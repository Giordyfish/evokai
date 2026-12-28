"""Answers that survive their connection: the log of a running turn, and reading it from anywhere.

A turn's events reach the database when it ends. Until then they are in the process that runs it,
so a client whose connection broke can only find them there. With several instances its next request
may land on another one, so a turn whose client can come back (``resumable``) also writes its
events to the shared state as it goes: encrypted, for a few minutes, deleted when the turn is over
and its events are in the database. ``follow`` reads a conversation's events from wherever they
are (this process, the log, the database) until its turn ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from evokai.core.security import Keyring
    from evokai.core.shared import SharedState
    from evokai.services import Services

log = logging.getLogger("evokai.follow")

WRITE_EVERY = 0.1
"""Seconds a running turn's events are gathered before they are written to its log together."""
LOG_TTL = 300.0
"""Seconds a log outlives its last entry (a turn whose instance died never deletes it)."""
READ_EVERY = 0.2
PING_EVERY = 10.0
SIGN_EVERY = 3.0
"""Seconds between the signs a reader gives to the instance that runs the turn (and between its
looks at whether that instance is still there)."""


class TurnLog:
    """The log of a running turn in the shared state."""

    def __init__(self, shared: SharedState, keyring: Keyring, turn_id: str) -> None:
        """Open it (nothing is written until an event is added).

        Args:
            shared: The shared state.
            keyring: Encrypts the events.
            turn_id: The turn.
        """
        self.shared = shared
        self.keyring = keyring
        self.key = f"turn:log:{turn_id}"
        self._waiting: list[dict[str, Any]] = []
        self._writer: asyncio.Task[None] | None = None
        self._closed = False

    def add(self, event: dict[str, Any]) -> None:
        """Write an event soon."""
        if self._closed:
            return
        self._waiting.append(event)
        if self._writer is None or self._writer.done():
            self._writer = asyncio.create_task(self._write())

    async def _write(self) -> None:
        while self._waiting:
            await asyncio.sleep(WRITE_EVERY)
            events, self._waiting = self._waiting, []
            text = json.dumps(events, ensure_ascii=False)
            try:
                await self.shared.append(
                    self.key, events[-1]["seq"], self.keyring.encrypt(text), LOG_TTL
                )
            except Exception as e:
                log.warning("turn_log_not_written", extra={"error": type(e).__name__})

    async def read(self, after: int) -> list[dict[str, Any]]:
        """The events numbered after ``after``.

        Returns:
            The events, in order.
        """
        out: list[dict[str, Any]] = []
        for sealed in await self.shared.entries(self.key, after):
            text = self.keyring.decrypt(sealed)
            if text is not None:
                out += [e for e in json.loads(text) if e["seq"] > after]
        return out

    async def close(self) -> None:
        """Delete it: the turn is over and its events are in the database."""
        self._closed = True
        self._waiting = []
        if self._writer is not None and not self._writer.done():
            self._writer.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._writer
        await self.shared.delete(self.key)


async def whole_turn(svc: Services, session_id: str, turn_id: str) -> bool:
    """Whether a running turn's events can be read from its first one.

    Returns:
        True when it runs here, or keeps its log for the other instances.
    """
    if svc.turns.running(session_id):
        return True
    return bool(await TurnLog(svc.shared, svc.keyring, turn_id).read(0))


async def events_after(svc: Services, session_id: str, after: int, *, persist: bool) -> list[Any]:
    """A conversation's events after a number, also those of a turn running on another instance.

    Returns:
        The events, in order.
    """
    if svc.turns.running(session_id) or not persist:
        channel = await svc.hub.get(session_id, persist=persist)
        return await channel.replay(after)
    owner = await svc.turns.elsewhere(session_id)
    out = await svc.store.events.after(session_id, after)
    if owner is not None:
        last = out[-1]["seq"] if out else after
        out += await TurnLog(svc.shared, svc.keyring, owner.turn_id).read(last)
    return out


async def follow(
    svc: Services, session_id: str, after: int, *, persist: bool
) -> AsyncIterator[dict[str, Any] | None]:
    """A conversation's events after a number, then those of its running turn as they come.

    Ends with the turn (at once when none runs). ``None`` now and then: nothing new, still there.

    Yields:
        The events, in order.
    """
    here = svc.turns.running(session_id)
    if here is not None:
        async for e in _follow_here(svc, here, session_id, after, persist):
            if e is not None:
                after = e["seq"]
            yield e
    elif persist:
        async for e in _follow_elsewhere(svc, session_id, after):
            if e is not None:
                after = e["seq"]
            yield e
    if persist:
        # What the turn stored at its end, or everything when it was over already.
        for e in await svc.store.events.after(session_id, after):
            yield e


def _ends(event: dict[str, Any], turn_id: str) -> bool:
    return event["type"] == "done" and event.get("turnId") == turn_id


async def _follow_here(
    svc: Services, handle: Any, session_id: str, after: int, persist: bool
) -> AsyncIterator[dict[str, Any] | None]:
    channel = await svc.hub.get(session_id, persist=persist)
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    stop = channel.listen(queue.put_nowait)
    handle.readers += 1
    over = False
    try:
        for e in await channel.replay(after):
            after = e["seq"]
            yield e
            over = over or _ends(e, handle.turn_id)
        while not over and not (handle.finished.is_set() and queue.empty()):
            try:
                e = await asyncio.wait_for(queue.get(), timeout=PING_EVERY)
            except TimeoutError:
                yield None
                continue
            if e["seq"] <= after:
                continue
            after = e["seq"]
            yield e
            over = _ends(e, handle.turn_id)
        # What the turn still stores after ``done`` is read from the database by the caller.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(handle.finished.wait(), timeout=PING_EVERY)
    finally:
        handle.readers -= 1
        stop()


async def _follow_elsewhere(
    svc: Services, session_id: str, after: int
) -> AsyncIterator[dict[str, Any] | None]:
    owner = await svc.turns.elsewhere(session_id)
    if owner is None:
        return
    turn_log = TurnLog(svc.shared, svc.keyring, owner.turn_id)
    for e in await svc.store.events.after(session_id, after):
        after = e["seq"]
        yield e
    clock = asyncio.get_running_loop().time
    signed = quiet = -PING_EVERY
    missing_before = False
    while True:
        now = clock()
        missing = False
        if now - signed >= SIGN_EVERY:
            await svc.turns.present(owner.turn_id)
            gone = await svc.turns.gone(owner)
            missing, missing_before = gone and missing_before, gone  # twice in a row: it is dead
            signed = now
        # The owner is read before the log: when it is gone, the log was complete or deleted, and
        # what is missing is in the database (the caller reads it).
        still = await svc.turns.elsewhere(session_id)
        events = await turn_log.read(after)
        for e in events:
            after = e["seq"]
            yield e
        if missing or still is None or still.turn_id != owner.turn_id:
            return
        if events:
            quiet = now
        elif now - quiet >= PING_EVERY:
            quiet = now
            yield None
        await asyncio.sleep(READ_EVERY)
