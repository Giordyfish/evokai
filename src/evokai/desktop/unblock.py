"""Asks about a tool its person blocked, when they write in it anyway.

It is asked once: a tool that tries again, or works by itself, finds the answer already given. On a
computer that joined a company nobody is asked.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from evokai.core.util import TtlCache
from evokai.gateway import force

if TYPE_CHECKING:
    from evokai.desktop.service import Desktop


class Unblocking:
    """The questions about the blocked tools of this computer."""

    def __init__(self, desk: Desktop) -> None:
        """Hold the service.

        Args:
            desk: It knows who blocked a tool, and can let it work again.
        """
        self.desk = desk
        self._left: TtlCache[str, bool] = TtlCache(1000, force.ONCE_SECONDS)

    async def ask(self, tool: str, message: str, by: float) -> bool:
        """Ask whether a blocked tool may work again, and do it.

        Args:
            tool: The tool.
            message: What tells the person's message from their next one.
            by: Until when it can wait (``time.monotonic``).

        Returns:
            True when it works again.
        """
        same = f"{tool}:{message}"
        if self._left.get(tool) or self._left.get(same):
            return False
        if not await self.desk.blocked_here(tool):
            return False
        name = force.name_of(force.TOOL, tool)
        reply = await self.desk.asking.ask(
            force.Question(force.TOOL, tool, (name,), message=message, by=by)
        )
        if reply.do != "send":
            if reply.given:
                self._left.set(tool, True)  # left blocked on purpose: not asked for a while
            elif reply.seen:
                self._left.set(same, True)
            return False
        if await self.desk.blocked_here(tool):
            await self.desk.choose(tool, "protect")
        return not await self.desk.blocked(tool)
