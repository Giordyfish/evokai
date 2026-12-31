"""Events of a session: numbered, persisted for replay, fanned out to the live connections.

Every event carries `turnId` and a per-session `seq`. Persistence is batched (text deltas are
frequent) and flushed on every non-text event and at the end of a turn, so a client that reconnects
can replay exactly what it missed. When the application keeps conversations itself, nothing is
persisted: replay comes from a short in-memory buffer instead, kept while the conversation is in
use: a channel nobody listens to for ``IDLE_SECONDS`` is forgotten, and past ``MAX_CHANNELS`` the
least recently used idle ones go first.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import IntegrityError

from evokai.db.repositories import Store

if TYPE_CHECKING:
    from evokai.sessions.follow import TurnLog

log = logging.getLogger("evokai.events")

Listener = Callable[[dict[str, Any]], None]

IDLE_SECONDS = 1_800.0
"""A channel with no listener, nothing to persist and no event for this long is forgotten (its
in-memory buffer with it; a later event numbers from 1 again, as after a restart)."""
MAX_CHANNELS = 5_000
"""Channels a process keeps at most: past this, idle ones go, least recently used first."""
SWEEP_SECONDS = 60.0
"""How often the hub looks for idle channels (on the next ``get``)."""


def without_link(event: dict[str, Any]) -> dict[str, Any]:
    """A ``file`` event as it is stored: without its signed link, a credential that expires.

    A client replaying it asks for a fresh link (``POST /v1/session/files/{id}/link``).

    Returns:
        The event to store.
    """
    made = event.get("file")
    if event.get("type") != "file" or not isinstance(made, dict):
        return event
    return {**event, "file": {k: v for k, v in made.items() if k not in LINK_KEYS}}


LINK_KEYS = frozenset({"path", "url", "expiresAt"})
"""What a stored ``file`` event leaves out."""


class SessionChannel:
    """One per active session in this process.

    Listeners are the SSE response or the voice socket.
    """

    def __init__(
        self, store: Store, session_id: str, last_seq: int, *, persist: bool = True
    ) -> None:
        """Open a channel.

        Args:
            store: Repositories.
            session_id: The session.
            last_seq: The last event number already sent.
            persist: Store events for replay (off when the application keeps conversations).
        """
        self.store = store
        self.persist = persist
        self._recent: deque[dict[str, Any]] = deque(maxlen=1_000)
        self.session_id = session_id
        self.seq = last_seq
        self._pending: list[dict[str, Any]] = []
        self._listeners: set[Listener] = set()
        self.turns: set[str] = set()
        """The turns that opened the channel and have not ended (``ChannelHub.drop_if_idle``)."""
        self._lock = asyncio.Lock()
        self.persist_filter: Callable[[dict[str, Any]], dict[str, Any]] | None = None
        """What the stored copy of an event becomes (the guard masks personal data in it)."""
        self.log: TurnLog | None = None
        """Where the events also go as they come, for a client that comes back on another
        instance (``evokai.sessions.follow``)."""
        self.used = time.monotonic()
        """When the channel was last opened or published to (``ChannelHub`` forgets idle ones)."""

    def idle(self) -> bool:
        """Whether nothing holds the channel: no listener, nothing left to persist.

        Returns:
            True when it may be forgotten.
        """
        # A flush in progress has already taken its events off ``_pending``: until they are stored,
        # a channel reopened from the database would number new events from a stale last number.
        return not self._listeners and not self._pending and not self._lock.locked()

    def has_listeners(self) -> bool:
        """Whether a client is connected to this session.

        Returns:
            True if at least one listener is registered.
        """
        return bool(self._listeners)

    def listen(self, fn: Listener) -> Callable[[], None]:
        """Add a listener.

        Returns:
            A function that removes it.
        """
        self._listeners.add(fn)
        return lambda: self._listeners.discard(fn)

    def publish(self, event: dict[str, Any], turn_id: str | None) -> dict[str, Any]:
        """Number, keep and fan out an event.

        Returns:
            The event as sent (with turnId and seq).
        """
        self.seq += 1
        self.used = time.monotonic()
        e = {**event, "turnId": turn_id, "seq": self.seq}
        self._recent.append(e)
        if self.persist:
            kept = without_link(e)
            if self.persist_filter:
                kept = self.persist_filter(kept)
            self._pending.append(kept)
            if self.log is not None:
                self.log.add(kept)
        for fn in list(self._listeners):
            try:
                fn(e)
            except Exception:
                log.exception("listener_failed")
        return e

    async def catch_up(self) -> None:
        """Go on from the conversation's last stored number.

        The conversation may have gone on in another process since this channel was opened: its
        next event must not take a number that is already taken.
        """
        if self.persist:
            self.seq = max(self.seq, await self.store.events.max_seq(self.session_id))

    async def flush(self) -> None:
        """Persist the events published so far.

        Raises:
            IntegrityError: The database refused them, and not for numbers already taken.
        """
        async with self._lock:
            rows, self._pending = self._pending, []
            if not rows:
                return
            try:
                await self.store.events.append(self.session_id, rows)
            except IntegrityError:
                # Another process stored events under these numbers a moment ago (its turn ended
                # while this one was opening): these go after them.
                shift = await self.store.events.max_seq(self.session_id) + 1 - rows[0]["seq"]
                if shift <= 0:
                    raise
                self.seq += shift
                for e in [*rows, *self._pending]:
                    e["seq"] += shift
                log.warning("events_renumbered", extra={"sessionId": self.session_id})
                await self.store.events.append(self.session_id, rows)

    async def replay(self, after: int) -> list[dict[str, Any]]:
        """Events after a number, persisted first.

        Returns:
            The events in order.
        """
        if not self.persist:
            return [e for e in self._recent if e["seq"] > after]
        await self.flush()
        return await self.store.events.after(self.session_id, after)


class ChannelHub:
    """The channels of the sessions active in this process."""

    def __init__(self, store: Store) -> None:
        """Create the hub.

        Args:
            store: Repositories.
        """
        self.store = store
        self._channels: dict[str, SessionChannel] = {}
        self._swept = time.monotonic()

    def sweep(self, now: float | None = None) -> int:
        """Forget idle channels: unused for ``IDLE_SECONDS``, then the oldest past ``MAX_CHANNELS``.

        One with a turn in progress stays, however silent: the turn publishes to it when it goes on.

        Returns:
            How many were forgotten.
        """
        now = time.monotonic() if now is None else now
        self._swept = now
        idle = [(sid, ch) for sid, ch in self._channels.items() if ch.idle() and not ch.turns]
        gone = [sid for sid, ch in idle if now - ch.used >= IDLE_SECONDS]
        over = len(self._channels) - len(gone) - MAX_CHANNELS
        if over > 0:
            left = sorted((ch.used, sid) for sid, ch in idle if now - ch.used < IDLE_SECONDS)
            # A tenth more than needed, so a full hub does not sort on every new conversation.
            gone += [sid for _, sid in left[: over + MAX_CHANNELS // 10]]
        for sid in gone:
            self._channels.pop(sid, None)
        if gone:
            log.info("event_channels_forgotten", extra={"count": len(gone)})
        return len(gone)

    async def get(
        self,
        session_id: str,
        *,
        persist: bool = True,
        last_seq: int = 0,
        turn_id: str | None = None,
    ) -> SessionChannel:
        """The channel of a session, opened on first use.

        Args:
            session_id: The session.
            persist: Whether its events are stored.
            last_seq: The conversation's last stored number, as its row just read says: a channel
                already open goes on from there when another process stored more.
            turn_id: The turn that will publish to it, which takes itself off ``turns`` at its end.

        Returns:
            The channel.
        """
        now = time.monotonic()
        if now - self._swept >= SWEEP_SECONDS or len(self._channels) >= MAX_CHANNELS:
            self.sweep(now)
        ch = self._channels.get(session_id)
        if ch is None:
            last = await self.store.events.max_seq(session_id) if persist else 0
            # Another caller may have opened it meanwhile: a conversation has one channel.
            ch = self._channels.setdefault(
                session_id, SessionChannel(self.store, session_id, last, persist=persist)
            )
            ch.persist = persist
        else:
            ch.persist = persist
            ch.used = now
            ch.seq = max(ch.seq, last_seq)
        if turn_id is not None:
            ch.turns.add(turn_id)
        return ch

    def release(self, session_id: str, turn_id: str) -> None:
        """Let go of a turn that will not publish: it could not be opened."""
        if ch := self._channels.get(session_id):
            ch.turns.discard(turn_id)

    def forget(self, session_id: str) -> None:
        """Drop a session's channel (a throw-away conversation, such as an eval case)."""
        self._channels.pop(session_id, None)

    def drop_if_idle(self, session_id: str) -> None:
        """Forget a channel nobody listens to and with nothing left to persist.

        Nor one a turn has just opened: the turn before it may be closing its stream right now, and
        the turn after it would number its events again from the last one stored.
        """
        ch = self._channels.get(session_id)
        if ch and ch.persist and not ch.turns and ch.idle():
            self._channels.pop(session_id, None)
