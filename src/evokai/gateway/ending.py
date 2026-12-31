"""Ending a person's access to a gateway: their key, what hangs from it, and what runs with it.

``revoke`` is what "Revoke" on the People page and the company's directory
(``evokai.identity.provisioning``) both do. ``Running`` knows the answers that are being streamed
with each person's key, so that they end too, on every instance.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Generator
from typing import Any

from evokai.core.util import TtlCache
from evokai.db import models as m

TOPIC = "gateway.cut"
REMEMBERED = 900
"""Seconds a revoked key is remembered: a request accepted just before may start its answer
after."""


class Running:
    """The answers being streamed now, by gateway key, on this instance."""

    def __init__(self, bus: Any = None) -> None:
        """Start empty.

        Args:
            bus: The line to the other instances (none: this process only).
        """
        self._held: dict[str, set[Callable[[], None]]] = {}
        self._cut: TtlCache[str, bool] = TtlCache(max_items=10_000, ttl_seconds=REMEMBERED)
        self._bus = bus
        if bus is not None:
            bus.on(TOPIC, self._asked)

    def add(self, key_id: str, stop: Callable[[], None]) -> None:
        """An answer begins: revoking the key calls ``stop``, at once if it was just revoked."""
        self._held.setdefault(key_id, set()).add(stop)
        if self._cut.get(key_id):
            stop()

    def remove(self, key_id: str, stop: Callable[[], None]) -> None:
        """An answer ended by itself."""
        mine = self._held.get(key_id)
        if mine is not None:
            mine.discard(stop)
            if not mine:
                del self._held[key_id]

    @contextlib.contextmanager
    def hold(self, key_id: str, stop: Callable[[], None]) -> Generator[None]:
        """``add`` and ``remove`` around an answer."""
        self.add(key_id, stop)
        try:
            yield
        finally:
            self.remove(key_id, stop)

    def end(self, key_id: str) -> None:
        """End the answers of a revoked key, on every instance."""
        self._end(key_id)
        if self._bus is not None:
            self._bus.tell(TOPIC, key=key_id)

    def _end(self, key_id: str) -> None:
        self._cut.set(key_id, True)
        for stop in tuple(self._held.get(key_id) or ()):
            stop()

    async def _asked(self, body: dict[str, Any]) -> None:
        self._end(str(body.get("key") or ""))


async def revoke(svc: Any, key: m.ApiKey) -> bool:
    """End a person's access for good: a new key is the only way back.

    Their requests are refused at once, their computers and their apps are disconnected, and the
    answers being streamed to them stop.

    Args:
        svc: Services.
        key: Their gateway key.

    Returns:
        Whether it was live.
    """
    if not await svc.store.applications.revoke_key(key.application_id, key.id):
        return False
    await svc.store.door.remove(gateway_id=key.application_id, key_id=key.id)
    await svc.gateway.choices.forget(key.id)
    await svc.gateway.unsent.forget(key.id)
    await svc.auth.forget_cached_keys()
    svc.gateway.running.end(key.id)
    return True
