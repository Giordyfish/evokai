"""What a gateway shares with its people's AI apps, in the console (``evokai.data_door``).

The routes of one gateway, with its roles: everybody who sees the gateway reads; its operators
remove connections and decide the calls that wait for a manager; its owners choose what is shared,
from the applications they own (``PATCH /v1/admin/gateways/{id}`` with ``data``).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from evokai import audit
from evokai.api.gateway_admin_routes import Access, Gw, Svc
from evokai.core import modules
from evokai.core.errors import Conflict, Forbidden, NotFound
from evokai.data_door import apps, sharing
from evokai.data_door.calls import Human
from evokai.data_door.server import DataDoor
from evokai.data_door.shown import label, value
from evokai.data_door.store import PENDING, REFUSED
from evokai.db import models as m
from evokai.db.repositories import APPLICATION
from evokai.gateway.tools import NAMES
from evokai.guard.approvers import Decider
from evokai.identity import provisioning, sso
from evokai.identity.auth import bearer
from evokai.identity.roles import at_least
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/gateways/{gateway_id}/data", tags=["gateways"])
RECENT = 50


def _door(request: Request) -> DataDoor:
    return request.app.state.data_door


@router.get("")
async def data_view(svc: Svc, a: Gw, request: Request) -> dict[str, Any]:
    """What the gateway shares now, who connected which app, and the latest calls.

    Returns:
        on (``EVOKAI_DATA_DOOR``), address, signIn (``key``, ``sso``, or ``local`` in Evokai
        Desktop: keys only), limits, sources (each with its application's and its own name, the
        chosen tools, who shared it, whether the caller may change it, and ``problem`` when it
        gives nothing), tools (as the apps see them), connections, calls (never a text).
    """
    door = _door(request)
    shared = sharing.of(a.gateway.gateway)
    cfg, _ = await sso.configured(svc.store, svc.settings, svc.keyring)
    names = {k.id: k.label for k in await svc.store.applications.keys(a.gateway.id)}
    offers = await sharing.offers(svc, a.gateway)
    return {
        "on": svc.settings.data_door,
        "address": door.resource(request),
        "signIn": "local" if svc.settings.desktop else "sso" if cfg else "key",
        "limits": shared.limits.model_dump(),
        "sources": [
            await _source(svc, a, s, {(o.source.key) for o in offers}) for s in shared.sources
        ],
        "tools": [
            {
                "name": o.name,
                "title": o.title,
                "server": o.server,
                "source": o.source.server or o.source.knowledge,
                "changes": o.changes,
                "confirm": o.confirm,
            }
            for o in offers
        ],
        "connections": [
            {
                "id": c.id,
                "person": names.get(c.key_id, ""),
                "app": NAMES.get(apps.HOSTS.get(c.host, ""), label(c.name)),
                "known": c.host in apps.HOSTS,
                "host": label(c.host),
                "createdAt": c.created_at.isoformat(),
                "usedAt": c.used_at.isoformat() if c.used_at else None,
            }
            for c in await svc.store.door.connections(gateway_id=a.gateway.id)
        ],
        "calls": [
            {
                "at": r.created_at.isoformat(),
                "person": r.person,
                "app": NAMES.get(r.surface or "", ""),
                "tool": r.model,
                "outcome": r.outcome,
                "control": r.control,
                "requestBytes": r.request_bytes,
                "responseBytes": r.response_bytes,
                "durationMs": r.duration_ms,
            }
            for r in await svc.store.gateway.recent(a.gateway.id, RECENT, data=True)
        ],
    }


async def _source(
    svc: Services, a: Access, s: sharing.StoredSource, working: set[tuple[str, str]]
) -> dict[str, Any]:
    app = await svc.store.applications.one(s.application, APPLICATION)
    name, changed = "", False
    if app is not None and s.server:
        rows = await svc.store.mcp_servers.all(app.id)
        server = next((r for r in rows if r.id == s.server), None)
        name = server.name if server is not None else ""
        changed = server is not None and sharing.moved(s, server)
    elif app is not None and s.knowledge:
        kb = await svc.store.knowledge.base_by_id(s.knowledge)
        name = (kb.title or kb.name) if kb is not None and kb.application_id == app.id else ""
    problem = None
    if s.key not in working and (s.tools or s.knowledge):
        live = await sharing.application(svc, s.application)
        if live is None:
            problem = "application"
        elif not name:
            problem = "gone"
        elif not await sharing.still_owns(svc, s.by, live):
            problem = "owner"
        elif changed:
            problem = "changed"
        else:
            problem = "silent"
    return {
        "application": s.application,
        "applicationName": app.name if app is not None else "",
        "server": s.server,
        "knowledge": s.knowledge,
        "name": name,
        "tools": {k: v.model_dump() for k, v in s.tools.items()},
        "by": s.by.name,
        "mine": app is not None and a.login.role_for(app) == "owner",
        "problem": problem,
    }


@router.get("/sources")
async def data_sources(svc: Svc, a: Gw) -> dict[str, Any]:
    """What the caller could share: the servers and knowledge bases of the applications they own.

    Returns:
        applications (whether that module is on: without it there is nothing to share), items:
        application, name, servers (id, name, description, connector, ``never``: why it can
        not be shared), knowledge (id, name, title). Nothing for who does not own the gateway.
    """
    items = []
    if a.role == "owner":
        for app in await svc.store.applications.all():
            if a.login.role_for(app) != "owner" or await sharing.application(svc, app.id) is None:
                continue
            items.append({
                "application": app.id,
                "name": app.name,
                "servers": [
                    {
                        "id": s.id,
                        "name": s.name,
                        "description": s.description or "",
                        "connector": s.connector,
                        "never": sharing.why_not(s),
                    }
                    for s in await svc.store.mcp_servers.all(app.id)
                ],
                "knowledge": [
                    {"id": k.id, "name": k.name, "title": k.title or k.name}
                    for k in await svc.store.knowledge.bases(app.id)
                ],
            })
    on = await modules.is_enabled(svc, modules.APPLICATIONS)
    return {"applications": on, "items": items}


@router.get("/sources/{application_id}/{server_id}")
async def data_tools(application_id: str, server_id: str, svc: Svc, a: Gw) -> dict[str, Any]:
    """The tools of a server the caller could share, as it lists them now.

    Returns:
        items (name, description, readOnly, destructive, mutating), and whether it answered.

    Raises:
        NotFound: Not a server of an application the caller owns, or one that is never shared.
    """
    app = await sharing.application(svc, application_id)
    if app is None or a.role != "owner" or a.login.role_for(app) != "owner":
        raise NotFound("Unknown application.", code="data_application")
    rows = await svc.store.mcp_servers.all(app.id)
    server = next((s for s in rows if s.id == server_id), None)
    if server is None or sharing.why_not(server) is not None:
        raise NotFound("Unknown MCP server.", code="data_server")
    return await sharing.listed(svc, app, server)


@router.get("/requests")
async def data_requests(svc: Svc, a: Gw, request: Request) -> dict[str, Any]:
    """The calls that wait for a yes, and the latest ones decided.

    Operators see the values of the calls a manager decides; those a person decides show who and
    which tool alone. In Evokai Desktop the person decides both here.

    Returns:
        items: id, person, app, server, tool, confirm, state, createdAt, expiresAt, decidedBy, may
        (whether the caller decides it), about (what its server says of the tool),
        host (where the app signed in from; empty with the person's key), known (whether Evokai
        recognises the app; else its name is the one it gave itself), arguments (name, value: its
        parts, each a text or how many empty lines or spaces are not drawn, and size for a long
        one) or null.
    """
    calls = _door(request).calls
    hosts = {c.id: c.host for c in await svc.store.door.connections(gateway_id=a.gateway.id)}
    items = []
    for r in await svc.store.door.requests(gateway_id=a.gateway.id):
        call = calls.opened(r)
        may = call is not None and at_least(a.role, "operator") and _decides(svc, r)
        items.append({
            "id": r.id,
            "person": r.person,
            "app": label(r.app),
            "host": label(hosts.get(r.connection_id or "", "")),
            "known": hosts.get(r.connection_id or "", "") in apps.HOSTS,
            "server": label(r.server),
            "tool": label(r.tool),
            "confirm": r.confirm,
            "state": "expired" if r.state == PENDING and call is None else r.state,
            "createdAt": r.created_at.isoformat(),
            "expiresAt": r.expires_at.isoformat(),
            "decidedBy": r.decided_by,
            "may": may,
            "about": label(call.about) if may and call is not None else "",
            "arguments": [
                {"name": label(k), **value(v).stored()} for k, v in call.arguments.items()
            ]
            if may and call is not None
            else None,
        })
    return {"items": items}


def _decides(svc: Services, row: m.DataRequest) -> bool:
    return row.confirm == "manager" or svc.settings.desktop


async def _decide(svc: Services, a: Access, request: Request, wanted: str, *, yes: bool) -> str:
    # A person at the console, never a program: not with a key, not through the admin MCP server.
    if bearer(request.headers.get("authorization")):
        raise Forbidden("Decide this in the console.", code="console_only")
    row = await svc.store.door.request(wanted)
    if row is None or row.application_id != a.gateway.id or not _decides(svc, row):
        raise NotFound("Unknown request.", code="data_request")
    # On a computer of one person, who opens the console is that person.
    mine = row.key_id if svc.settings.desktop else None
    user = await svc.store.console_users.get(a.login.user_id) if a.login.user_id else None
    known = await provisioning.console_ids(svc, user) if user is not None else frozenset()
    human = Human(
        a.login.actor,
        key_id=mine,
        manages=a.gateway.id,
        decider=Decider(a.login.actor, "console", a.role, ids=known),
    )
    try:
        state = await _door(request).calls.decide(row.id, human, yes=yes)
    except Conflict as e:
        await audit.record(
            request,
            a.login,
            "data.confirm_failed",
            application_id=a.gateway.id,
            target=f"{row.server}/{row.tool}",
            after={"request": row.id, "reason": e.code},
        )
        raise
    await audit.record(
        request,
        a.login,
        "data.refuse" if state == REFUSED else "data.confirm",
        application_id=a.gateway.id,
        target=f"{row.server}/{row.tool}",
        after={"request": row.id, "person": f"person:{row.key_id[:8]}", "state": state},
    )
    return state


@router.post("/requests/{request_id}/confirm")
async def confirm_request(request_id: str, svc: Svc, a: Gw, request: Request) -> dict[str, str]:
    """Say yes to a call that waits: it runs now, once, exactly as it was asked (operators).

    Only with a console login: a key cannot confirm.

    Returns:
        state (``done`` or ``failed``); the result goes to the app that asked, not here.
    """
    return {"state": await _decide(svc, a, request, request_id, yes=True)}


@router.post("/requests/{request_id}/refuse")
async def refuse_request(request_id: str, svc: Svc, a: Gw, request: Request) -> dict[str, str]:
    """Say no to a call that waits (operators): nothing is done.

    Returns:
        state (``refused``).
    """
    return {"state": await _decide(svc, a, request, request_id, yes=False)}


@router.delete("/connections/{connection_id}")
async def remove_connection(
    connection_id: str, svc: Svc, a: Gw, request: Request
) -> dict[str, bool]:
    """Remove an app a person connected (operators): its tokens stop at once.

    Returns:
        ok.

    Raises:
        NotFound: Not a connection of this gateway.
    """
    c = await svc.store.door.connection(connection_id)
    if c is None or not await svc.store.door.remove(connection_id, gateway_id=a.gateway.id):
        raise NotFound("Unknown connection.", code="data_connection")
    await audit.record(
        request,
        a.login,
        "data.disconnect",
        application_id=a.gateway.id,
        target=f"{c.name[:100]} ({c.host})",
        before={"person": f"person:{c.key_id[:8]}"},
    )
    return {"ok": True}
