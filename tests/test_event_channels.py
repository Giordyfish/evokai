"""The in-memory event channels of a process: idle ones are forgotten, and their number is capped.

A conversation the application keeps itself has its events only in memory (for a reconnect's
replay); without expiry every such conversation would hold up to 1,000 events until a restart.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from evokai.sessions import events
from evokai.sessions.events import ChannelHub


class _Store:
    """Only what a channel that keeps nothing uses (nothing)."""

    events: Any = None


async def test_a_channel_nobody_uses_is_forgotten_after_the_idle_time() -> None:
    hub = ChannelHub(_Store())  # ty: ignore[invalid-argument-type]
    ch = await hub.get("s1", persist=False)
    ch.publish({"type": "text", "delta": "hello"}, "t1")
    busy = await hub.get("s2", persist=False)
    stop = busy.listen(lambda _e: None)
    later = time.monotonic() + events.IDLE_SECONDS + 1
    assert hub.sweep(later) == 1
    # The one with a listener stays; the idle one starts over, as after a restart.
    assert await hub.get("s2", persist=False) is busy
    fresh = await hub.get("s1", persist=False)
    assert fresh is not ch and await fresh.replay(0) == []
    stop()


async def test_a_recent_event_keeps_a_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = ChannelHub(_Store())  # ty: ignore[invalid-argument-type]
    ch = await hub.get("s1", persist=False)
    monkeypatch.setattr(events.time, "monotonic", lambda: ch.used + events.IDLE_SECONDS - 1)
    ch.publish({"type": "status", "state": "thinking"}, "t1")
    assert hub.sweep(ch.used + events.IDLE_SECONDS - 1) == 0


async def test_past_the_cap_the_least_recently_used_idle_channels_go(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(events, "MAX_CHANNELS", 20)
    hub = ChannelHub(_Store())  # ty: ignore[invalid-argument-type]
    first = await hub.get("c0", persist=False)
    stop = first.listen(lambda _e: None)
    for i in range(1, 40):
        await hub.get(f"c{i}", persist=False)
    assert len(hub._channels) <= 20
    # The oldest channel stays while someone listens to it; the newest is never the one to go.
    assert "c0" in hub._channels and "c39" in hub._channels
    stop()


async def test_the_channel_of_a_silent_turn_in_progress_stays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A turn waiting on a slow tool, with nobody listening, would number its events again."""
    monkeypatch.setattr(events, "MAX_CHANNELS", 3)
    hub = ChannelHub(_Store())  # ty: ignore[invalid-argument-type]
    ch = await hub.get("s1", persist=False, turn_id="t1")
    later = time.monotonic() + events.IDLE_SECONDS + 1
    assert hub.sweep(later) == 0
    for i in range(8):
        await hub.get(f"c{i}", persist=False)
    assert await hub.get("s1", persist=False) is ch
    ch.turns.discard("t1")
    hub.sweep(later)
    assert "s1" not in hub._channels
