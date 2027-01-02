"""Tool calls that wait for a manager, in the approvals queue of the console and the server API.

They share the routes of the workflows' approvals (``evokai.api.workflow_routes``): this module says
who decides and what they see.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request

from evokai.core.errors import Forbidden
from evokai.db import models as m
from evokai.guard.approvers import Decider, meets
from evokai.identity import provisioning
from evokai.identity.models import AppPrincipal
from evokai.mcp_admin.via import via_mcp
from evokai.services import Services
from evokai.sessions.approvals import TOOL, check_decider, state_of, view

SSO = "sso:"


async def console_ids(svc: Services, a: AppPrincipal) -> tuple[str, frozenset[str]]:
    """Who a console principal is, as far as Evokai knows.

    Returns:
        Their name for the record and their identities, hashed; none for a shared key.
    """
    name = a.actor or f"key:{a.key_id[:8]}"
    if not (a.console and not a.via and a.key_id.startswith(SSO)):
        return name, frozenset()
    user = await svc.store.console_users.get(a.key_id.removeprefix(SSO))
    if user is None or user.disabled:
        return name, frozenset()
    return user.name or name, await provisioning.console_ids(svc, user)


async def by_console(svc: Services, a: AppPrincipal, request: Request) -> Decider:
    """Whoever decides a tool call in the console.

    Returns:
        The decider.

    Raises:
        Forbidden: Not a person: a key, the operator's shared key, the assistant or a program
            through the admin MCP server.
    """
    name, ids = await console_ids(svc, a)
    if not ids or via_mcp(request.headers):
        raise Forbidden(
            "Only a person signed in with single sign-on approves a tool call: a shared key, the "
            "console assistant or a program cannot show that they are not the person who asked.",
            code="person_required",
        )
    return Decider(name, "console", a.role, ids=ids)


def by_api(
    svc: Services, name: str, groups: list[str], subject: str | None, email: str | None
) -> Decider:
    """Whoever decides a tool call through the server API, as the application vouches for them.

    Returns:
        The decider.
    """
    ids = svc.approvals.identities.of(check_decider(subject), email=email)
    return Decider(name, "api", groups=tuple(groups), ids=ids)


def call_view(
    svc: Services, row: m.WorkflowApproval, *, role: str | None, console: bool
) -> dict[str, Any]:
    """What a tool call's approval adds to the queue's view.

    The call's values are whole for whoever may decide it, else as the queue keeps them
    (``pii.history``).

    Args:
        svc: Services.
        row: The approval.
        role: The console role of whoever reads.
        console: Whether they read from the console.

    Returns:
        kind, agent, tool, state, conversationId, runUntil, the summary and, in calls, every
        argument; only the kind for a workflow's approval.
    """
    if row.kind != TOOL:
        return {"kind": row.kind or "workflow"}
    needed = (row.approvers or {}).get("all") or []
    may = not console or meets(needed, Decider("", "console", role))
    shown = view(row, svc.approvals.now(), svc.approvals.card(row) if may else None)
    return {
        "kind": TOOL,
        "agent": row.workflow_name,
        "tool": row.tool,
        "state": state_of(row, svc.approvals.now()),
        "conversationId": row.session_id,
        "runUntil": shown["expiresAt"] if shown["status"] == "approved" else None,
        "summary": [shown["item"]],
        "details": {},
        "calls": [
            {
                "step": "",
                "tool": row.tool,
                "arguments": shown.get("details") or [],
                "complete": True,
            }
        ],
        "why": (row.details or {}).get("why"),
        "approvers": {k: v for k, v in (row.approvers or {}).items() if k != "all"},
    }
