"""The component tools of one turn: what the conversation opened, and running the two tools."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from evokai.i18n import locale_of, message
from evokai.inheritance import defaults_of
from evokai.mcp.client import ToolResult
from evokai.tools.components import service
from evokai.tools.components.compute import Now
from evokai.tools.components.service import OPEN, SHOW
from evokai.tools.components.text import Words

if TYPE_CHECKING:
    from evokai.db.repositories import Store
    from evokai.engine.state import RunState
    from evokai.sessions.turns import TurnRun

__all__ = ["OPEN", "SHOW", "ComponentTools"]


class ComponentTools:
    """The components of a turn's agent."""

    def __init__(
        self, store: Store, run: TurnRun, rs: RunState, now: datetime, *, uploads: bool
    ) -> None:
        """Prepare a turn.

        Args:
            store: Where the opened groups are kept.
            run: The turn.
            rs: Its state (events, figures the tools returned, guard).
            now: The time.
            uploads: The person may attach files to this agent.
        """
        self.store, self.run_, self.rs, self.uploads = store, run, rs, uploads
        self.agent = run.agent
        self.opened: list[str] = list(run.session.components or [])
        self.failures: dict[str, int] = {}
        zone = ZoneInfo(str(defaults_of(run.app).get("timezone") or "UTC"))
        self.now = Now(now.astimezone(zone).date())

    @property
    def instructions(self) -> str:
        """The always open groups, for the agent's instructions (empty without any)."""
        return service.instructions(self.agent, uploads=self.uploads)

    def recall(self, messages: Any) -> Any:
        """The history, with what the open groups say when it no longer holds it.

        Returns:
            The messages (``service.recall``).
        """
        return service.recall(messages, self.agent, self.opened, self.uploads)

    async def run(self, name: str, args: dict[str, Any], call_id: str) -> ToolResult:
        """Run ``ui_components`` or ``ui_show``.

        Returns:
            What the model is told.
        """
        return await self._open(args) if name == OPEN else self._show(args, call_id)

    async def _open(self, args: dict[str, Any]) -> ToolResult:
        group = str(args.get("group") or "").strip()
        groups = service.allowed(self.agent)
        if group not in groups:
            return ToolResult(False, f"No such group. Groups: {', '.join(groups)}.")
        if group not in self.opened:
            self.opened.append(group)
            await self.store.sessions.open_components(self.run_.session.id, group)
        return ToolResult(True, service.describe_group(self.agent, group, uploads=self.uploads))

    def _show(self, args: dict[str, Any], call_id: str) -> ToolResult:
        rs, app, session = self.rs, self.run_.app, self.run_.session
        figures = None
        if self.agent.client_tools.chart_from_tools:
            # As for charts: with calls of one step run together, only what was already read.
            figures = rs.extra.get("figuresRead", rs.extra.get("toolFigures", set()))
        checks = service.checks_for(
            rs.guard,
            self.now,
            others=message(app, "chart.other"),
            uploads=self.uploads,
            figures=figures,
        )
        shown = service.show(
            self.agent, args, call_id, checks, Words(locale_of(app, session)), self.failures
        )
        if checks.dropped and rs.guard.policy.enforced("output.links"):
            rs.guard.record(
                "output.links",
                "disallowed_target",
                "blocked",
                details={"links": checks.dropped[:10], "in": "component"},
                direction="output",
            )
        if shown.event is not None:
            rs.show(shown.event)
        return ToolResult(shown.ok, shown.text)
