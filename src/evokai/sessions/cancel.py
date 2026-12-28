"""Running turns.

Each turn has its own cancellation; cancelling one stops its model stream, tools and speech, and
nothing else. A new turn in the same session supersedes the running one.

A turn runs in one process. With several instances sharing a Redis, each running turn is also
written down there (which instance runs it, never whose it is), so a request that lands on another
instance finds it: a stop, a client tool's result, the next question or an erasure reach the
instance that runs the turn over ``evokai.core.bus``. Without a shared Redis only the turns of this
process are known.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from evokai.core.bus import Bus

OWNER_TTL = 45.0
"""Seconds a running turn stays written down without a beat: an instance that died stops owning."""
BEAT_EVERY = 15.0
STOP_WAIT = 5.0
"""How long a superseded turn may take to stop."""
FOLLOW_TTL = 10.0
"""Seconds a reader on another instance counts as present after its last sign."""


@dataclass
class TurnHandle:
    """A running turn's identity and cancellation."""

    turn_id: str
    session_id: str
    user_id: str
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    finished: asyncio.Event = field(default_factory=asyncio.Event)
    reason: str = ""
    answered: bool = False
    """The turn sent ``done``: its messages are stored and only its last events and its row are
    still being persisted (it is ``finished`` a moment later)."""
    took_over: bool = False
    """It superseded a turn of another instance: that one's events are in the database only."""
    readers: int = 0
    """Clients of this process reading the turn (its own stream, or following it)."""

    def cancel(self, reason: str = "cancelled") -> None:
        """Ask the turn to stop (idempotent)."""
        if not self.cancelled.is_set():
            self.reason = reason
            self.cancelled.set()


@dataclass(frozen=True)
class Owner:
    """Where a session's running turn runs, when it is another instance."""

    instance: str
    turn_id: str


class TurnRegistry:
    """Running turns of this process, by turn and by session, and where the others' run."""

    def __init__(self, bus: Bus | None = None) -> None:
        """Create an empty registry.

        Args:
            bus: The line to the other instances (none: this process only).
        """
        self._by_turn: dict[str, TurnHandle] = {}
        self._by_session: dict[str, TurnHandle] = {}
        self._bus = bus
        self._beat: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        if bus is not None:
            bus.on("turn.cancel", self._asked_cancel)
            bus.on("turn.stop", self._asked_stop)

    async def begin(self, turn_id: str, session_id: str, user_id: str) -> TurnHandle:
        """Register a turn, superseding the session's running one (waits for it to stop).

        Returns:
            The new turn's handle.
        """
        # Checked again after every wait: another turn of the session may have registered
        # meanwhile (two requests that superseded the same turn), and it is superseded in turn.
        while (previous := self._by_session.get(session_id)) and not previous.finished.is_set():
            previous.cancel("superseded")
            try:
                await asyncio.wait_for(previous.finished.wait(), timeout=STOP_WAIT)
            except TimeoutError:
                break
        h = TurnHandle(turn_id=turn_id, session_id=session_id, user_id=user_id)
        self._by_turn[turn_id] = h
        self._by_session[session_id] = h
        if self._bus is not None and self._bus.active:
            try:
                h.took_over = await self._own(h)
            except BaseException:
                self.end(h)
                raise
        return h

    def end(self, h: TurnHandle) -> None:
        """Mark a turn finished."""
        h.finished.set()
        self._by_turn.pop(h.turn_id, None)
        if self._by_session.get(h.session_id) is h:
            self._by_session.pop(h.session_id, None)

    async def leave(self, h: TurnHandle) -> None:
        """Let the other instances know the turn no longer runs here (just before ``end``)."""
        if self._bus is None or not self._bus.active:
            return
        owner = await self._read(h.session_id)
        if owner is None or owner.turn_id == h.turn_id:
            await self._bus.shared.delete(self._key(h.session_id))

    def cancel(
        self,
        turn_id: str,
        user_id: str,
        reason: str = "cancelled",
        *,
        session_id: str | None = None,
    ) -> bool:
        """Cancel a running turn of this subject (and of this conversation, when given).

        Returns:
            Whether a running turn was cancelled.
        """
        h = self._by_turn.get(turn_id)
        if not h or h.user_id != user_id or (session_id is not None and h.session_id != session_id):
            return False
        h.cancel(reason)
        return True

    async def cancel_anywhere(
        self, turn_id: str, user_id: str, session_id: str, reason: str = "cancelled"
    ) -> bool:
        """``cancel``, also when the turn runs on another instance.

        Returns:
            Whether a running turn was cancelled.
        """
        if self.cancel(turn_id, user_id, reason, session_id=session_id):
            return True
        owner = await self.elsewhere(session_id)
        if owner is None or owner.turn_id != turn_id or self._bus is None:
            return False
        asked = {"turn": turn_id, "user": user_id, "session": session_id, "reason": reason}
        return bool(await self._bus.ask(owner.instance, "turn.cancel", asked))

    async def drain(self, timeout: float = 10.0) -> None:
        """Cancel every running turn and wait for them to finish (shutdown)."""
        handles = list(self._by_turn.values())
        for h in handles:
            h.cancel("shutdown")
        if handles:
            waits = [asyncio.create_task(h.finished.wait()) for h in handles]
            _, pending = await asyncio.wait(waits, timeout=timeout)
            for w in pending:
                w.cancel()
        for t in (self._beat, *self._tasks):
            if t is not None:
                t.cancel()

    async def stop(self, session_ids: list[str], reason: str, timeout: float = 5.0) -> None:
        """Cancel the running turns of these sessions, on any instance, and wait for their end."""
        handles = [h for sid in session_ids if (h := self.running(sid))]
        for h in handles:
            h.cancel(reason)
        waits: list[asyncio.Task[Any]] = [asyncio.create_task(h.finished.wait()) for h in handles]
        if self._bus is not None and self._bus.active:
            mine = {h.session_id for h in handles}
            waits += [
                asyncio.create_task(self._stop_elsewhere(sid, reason, timeout))
                for sid in session_ids
                if sid not in mine
            ]
        if waits:
            _, pending = await asyncio.wait(waits, timeout=timeout)
            for w in pending:
                w.cancel()

    def running(self, session_id: str) -> TurnHandle | None:
        """The session's running turn (one that already sent ``done`` included, until finished).

        Returns:
            Its handle, or None.
        """
        h = self._by_session.get(session_id)
        return h if h and not h.finished.is_set() else None

    def answering(self, session_id: str) -> TurnHandle | None:
        """The session's turn that has not sent ``done`` yet.

        That is what a reader of the conversation calls running: a turn past its ``done`` has
        stored its messages.

        Returns:
            Its handle, or None.
        """
        h = self.running(session_id)
        return h if h and not h.answered else None

    async def elsewhere(self, session_id: str) -> Owner | None:
        """The session's running turn on another instance.

        Returns:
            Where it runs, or None (no shared Redis, no turn, or this process runs it).
        """
        if self._bus is None or not self._bus.active or self.running(session_id):
            return None
        owner = await self._read(session_id)
        return owner if owner is not None and owner.instance != self._bus.id else None

    async def gone(self, owner: Owner) -> bool:
        """Whether the instance that runs a turn is no longer there.

        Returns:
            True when it does not listen: it died, or lost Redis.
        """
        return self._bus is not None and not await self._bus.listening(owner.instance)

    async def answering_id(self, session_id: str) -> str | None:
        """The id of the session's turn that has not answered yet, on any instance.

        Returns:
            The turn's id, or None.
        """
        if self.running(session_id):
            h = self.answering(session_id)
            return h.turn_id if h else None
        owner = await self.elsewhere(session_id)
        return owner.turn_id if owner and not await self.gone(owner) else None

    # A turn whose client went away

    def keep(self, h: TurnHandle, seconds: float) -> None:
        """Let a turn go on without its client, and stop it when nobody reads it for ``seconds``."""
        self._spawn(self._watch(h, seconds))

    async def present(self, turn_id: str) -> None:
        """A reader on this instance follows a turn that runs on another one."""
        if self._bus is not None:
            await self._bus.shared.set(f"turn:read:{turn_id}", "1", FOLLOW_TTL)

    def hold(self, task: asyncio.Task[Any], then: Callable[[], None]) -> None:
        """Keep a turn's task alive after its request ended; ``then`` runs when it is over."""
        self._tasks.add(task)

        def over(t: asyncio.Task[Any]) -> None:
            self._tasks.discard(t)
            if not t.cancelled():
                t.exception()  # read, so it is not logged as never retrieved
            then()

        task.add_done_callback(over)

    async def _watch(self, h: TurnHandle, seconds: float) -> None:
        alone_since = time.monotonic()
        while not h.finished.is_set():
            left = alone_since + seconds - time.monotonic()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(h.finished.wait(), timeout=max(0.05, min(left, 5.0)))
                return
            read = h.readers > 0 or (
                self._bus is not None
                and self._bus.active
                and await self._bus.shared.get(f"turn:read:{h.turn_id}") is not None
            )
            if read:
                alone_since = time.monotonic()
            elif time.monotonic() - alone_since >= seconds:
                h.cancel("disconnected")
                return

    # The other instances

    @property
    def _line(self) -> Bus:
        """The bus, where it is known to be active.

        Raises:
            RuntimeError: There is none.
        """
        if self._bus is None:
            raise RuntimeError("no other instances")
        return self._bus

    @staticmethod
    def _key(session_id: str) -> str:
        return f"turn:{session_id}"

    def _entry(self, h: TurnHandle) -> str:
        return json.dumps({"i": self._line.id, "t": h.turn_id})

    async def _read(self, session_id: str) -> Owner | None:
        raw = await self._line.shared.get(self._key(session_id))
        if raw is None:
            return None
        entry = json.loads(raw)
        return Owner(str(entry["i"]), str(entry["t"]))

    async def _own(self, h: TurnHandle) -> bool:
        """Write the turn down, once the one another instance runs for the session has stopped.

        Returns:
            Whether another instance's turn was superseded.
        """
        shared, key = self._line.shared, self._key(h.session_id)
        self._start_beat()
        took_over = False
        until = time.monotonic() + STOP_WAIT
        while not await shared.set_once(key, self._entry(h), OWNER_TTL):
            owner = await self._read(h.session_id)
            if owner is None and time.monotonic() < until:
                continue  # it ended just now
            if owner is None:
                break
            stopped = owner.instance != self._line.id and await self._stop_elsewhere(
                h.session_id, "superseded", STOP_WAIT
            )
            took_over = took_over or owner.instance != self._line.id
            if not stopped or time.monotonic() > until:
                # Left by an instance that is gone, or one that does not answer.
                await shared.set(key, self._entry(h), OWNER_TTL)
                break
        return took_over

    async def _stop_elsewhere(self, session_id: str, reason: str, timeout: float) -> bool:
        owner = await self._read(session_id)
        if owner is None or owner.instance == self._line.id:
            return True
        return bool(
            await self._line.ask(
                owner.instance, "turn.stop", {"session": session_id, "reason": reason}, timeout
            )
        )

    async def _asked_cancel(self, body: dict[str, Any]) -> bool:
        return self.cancel(body["turn"], body["user"], body["reason"], session_id=body["session"])

    async def _asked_stop(self, body: dict[str, Any]) -> bool:
        h = self.running(body["session"])
        if h is not None:
            h.cancel(body["reason"])
            await h.finished.wait()
        return True

    def _start_beat(self) -> None:
        if self._beat is None or self._beat.done():
            self._beat = asyncio.create_task(self._beats())

    async def _beats(self) -> None:
        """Keep the turns of this process written down while they run."""
        while True:
            await asyncio.sleep(BEAT_EVERY)
            for h in list(self._by_session.values()):
                owner = await self._read(h.session_id)
                if not h.finished.is_set() and (owner is None or owner.turn_id == h.turn_id):
                    await self._line.shared.set(self._key(h.session_id), self._entry(h), OWNER_TTL)

    def _spawn(self, aw: Any) -> None:
        task = asyncio.ensure_future(aw)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
