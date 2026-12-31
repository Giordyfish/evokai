"""The tool that fills in the page's form, in a turn (``evokai.tools.page_form`` has the rules)."""

from __future__ import annotations

import time
from typing import Any

from pydantic_ai.exceptions import CallDeferred

from evokai.engine.state import RunState
from evokai.engine.tools import ToolSpec
from evokai.mcp.client import ToolResult
from evokai.tools.page_form import FORM, TOOL, OpenForm, Rejected

NO_FORM = "No form is open on the page now: tell the person what to write, or ask them to open it."
SENT = (
    "The values were sent to the page: the form shows them, except where the person was writing. "
    "They check them and submit the form."
)


def form_tool(rs: RunState, *, wait: bool) -> ToolSpec:
    """``ui_form`` for a turn.

    It is offered with or without a form on the page, so the cached tools do not change as the
    person moves around the application.

    Args:
        rs: The turn's state (``form``: the open form, when the message brought one).
        wait: The client can answer: the turn waits for what the form holds after the write.

    Returns:
        The tool.
    """
    form: OpenForm | None = rs.extra.get("form")

    async def run(  # ruff: ignore[unused-async] (a handler is awaited)
        args: dict[str, Any], cid: str, span: Any
    ) -> ToolResult:
        def done(ok: bool, text: str) -> ToolResult:
            if span is not None:
                span.set(outcome="ok" if ok else "error", type="client")
            return ToolResult(ok, text)

        if form is None:
            return done(False, NO_FORM)
        try:
            values = form.check(args.get("values"), rs.guard.hide_secrets)
        except Rejected as e:
            return done(False, f"Nothing was written. {e}")
        event = {
            "type": "client_tool",
            "callId": cid,
            "name": FORM,
            "args": {"form": form.form.id, "values": values},
            "wait": wait,
        }
        assert rs.emit is not None  # ruff: ignore[assert] (a turn always emits)
        if not wait:
            if values:
                rs.emit(event)
            return done(True, SENT if values else "The form is as you read it.")
        rs.extra.setdefault("clientAnnounce", {})[cid] = event
        rs.extra.setdefault("clientWaits", {})[cid] = time.perf_counter()
        rs.extra.setdefault("clientNames", {})[cid] = FORM
        if span is not None:
            span.set(outcome="waiting", type="client", fields=len(values))
        raise CallDeferred()

    waits = wait and form is not None
    return ToolSpec(
        name=FORM,
        description=TOOL["description"],
        schema=TOOL["schema"],
        run=run,
        kind="client",
        metadata={"evokai_client_wait": waits},
    )
