"""Notices that found no text to go with: the next answer of the same tool carries them.

An answer may be a tool call alone, or come in a shape Evokai does not know. The notice then waits
here for a while. When nobody asks anything in that time it is given up, and the log says so
(``gateway_notice_lost``): a notice days later, in another conversation, would only confuse.
"""

from __future__ import annotations

import logging
import time

log = logging.getLogger("evokai.gateway")

MAX_ITEMS = 10_000


class Owed:
    """The notices owed, one for each person and tool (the newest)."""

    def __init__(self, seconds: float) -> None:
        """Start with none.

        Args:
            seconds: How long one waits.
        """
        self.seconds = seconds
        self._items: dict[str, tuple[float, str]] = {}

    def set(self, key: str, notice: str, tool: str = "") -> None:
        """An answer could not carry a notice."""
        self._late()
        self._items.pop(key, None)
        self._items[key] = (time.monotonic() + self.seconds, notice)
        while len(self._items) > MAX_ITEMS:
            self._items.pop(next(iter(self._items)))
        log.info("gateway_notice_owed", extra={"tool": tool})

    def get(self, key: str) -> str | None:
        """The notice to add to an answer.

        Returns:
            It, or None.
        """
        self._late()
        found = self._items.get(key)
        return found[1] if found else None

    def pop(self, key: str) -> None:
        """It is carried now, or not wanted any more."""
        self._items.pop(key, None)

    def shown(self, key_id: str, notice: str) -> None:
        """An answer that came by another way carried it."""
        for key, (_, text) in list(self._items.items()):
            if text == notice and key.startswith(f"{key_id}:"):
                self._items.pop(key, None)

    def _late(self) -> None:
        now = time.monotonic()
        for key in [k for k, (until, _) in list(self._items.items()) if until < now]:
            self._items.pop(key, None)
            log.warning("gateway_notice_lost", extra={"tool": key.rpartition(":")[2]})
