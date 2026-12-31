"""All the AI a company uses, on one page (``/v1/admin/ai-use``).

The people's tools (Claude Code, Codex, the chats), whichever way they go: the gateway's address,
its proxy, or Evokai Desktop on their computer; and the agents of the applications. Counts only:
no text, and never an amount spent.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query

from evokai.api.gateway_admin_routes import Login, Svc
from evokai.core import modules
from evokai.core.util import utcnow
from evokai.db.repositories import APPLICATION, GATEWAY
from evokai.gateway import mcp_servers
from evokai.gateway.tools import NAMES, tool_of
from evokai.identity.console import ConsoleLogin
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/ai-use", tags=["gateways"])


async def _seen(svc: Services, login: ConsoleLogin, kind: str) -> dict[str, Any]:
    """The rows of a kind the caller has a role on.

    Returns:
        By id.
    """
    return {
        a.id: a
        for a in await svc.store.applications.all(kind=kind)
        if login.role_for(a) is not None
    }


def _iso(at: datetime | None) -> str | None:
    if at is None:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).isoformat()


def _add(
    rows: dict[Any, dict[str, Any]], key: Any, start: dict[str, Any], r: dict[str, Any]
) -> None:
    row = rows.setdefault(key, {**start, "requests": 0, "tokens": 0, "blocked": 0, "hidden": 0})
    for k in ("requests", "tokens", "blocked"):
        row[k] += r[k]
    last = _iso(r["last"])
    if last and last > (row.get("last") or ""):
        row["last"] = last


@router.get("")
async def ai_use(
    svc: Svc, login: Login, days: Annotated[int, Query(ge=1, le=400)] = 30
) -> dict[str, Any]:
    """Who uses which AI, and what the rules hid or refused.

    Returns:
        days, tools, people and groups (requests, tokens, hidden, blocked, last of each), agents
        (requests, tokens, people, last), hidden (per type).
    """
    since = utcnow() - timedelta(days=days)
    on = await modules.enabled(svc)
    groups = await _seen(svc, login, GATEWAY) if modules.GATEWAY in on else {}
    apps = await _seen(svc, login, APPLICATION) if modules.APPLICATIONS in on else {}
    tools: dict[Any, dict[str, Any]] = {}
    people: dict[Any, dict[str, Any]] = {}
    by_group: dict[Any, dict[str, Any]] = {}
    for r in await svc.store.gateway.overview(list(groups), since):
        tool = tool_of(r["provider"], r["surface"])
        group = groups[r["gateway"]]
        _add(tools, tool, {"tool": tool, "name": NAMES.get(tool, tool)}, r)
        who = {"person": r["person"], "group": group.name, "slug": group.slug}
        _add(people, (group.id, r["person"]), who, r)
        people[group.id, r["person"]].setdefault("tools", set()).add(tool)
        _add(by_group, group.id, {"name": group.name, "slug": group.slug}, r)
    kinds: dict[str, int] = {}
    for gateway_id, person, details in await svc.store.gateway.hidden(list(groups), since):
        types = details.get("types")
        if not isinstance(types, dict):
            types = {"secret": int(details.get("count") or 1)}
        n = 0
        for kind, count in types.items():
            kinds[kind] = kinds.get(kind, 0) + int(count)
            n += int(count)
        tool = tool_of(str(details.get("provider") or ""), details.get("surface"))
        for rows, key in ((tools, tool), (people, (gateway_id, person)), (by_group, gateway_id)):
            if key in rows:
                rows[key]["hidden"] += n
    agents = [
        {
            "agent": a["agent"],
            "application": apps[a["application"]].name,
            "slug": apps[a["application"]].slug,
            "requests": a["requests"],
            "tokens": a["tokens"],
            "people": a["people"],
            "last": _iso(a["last"]),
        }
        for a in await svc.store.gateway.agents(list(apps), since)
    ]

    def most(rows: Any) -> list[dict[str, Any]]:
        return sorted(rows, key=lambda r: -r["requests"])

    return {
        "days": days,
        "tools": most(tools.values()),
        "people": [{**p, "tools": sorted(p["tools"])} for p in most(people.values())],
        "groups": most(by_group.values()),
        "agents": most(agents),
        "hidden": [
            {"type": k, "count": v} for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])
        ],
    }


@router.get("/mcp-servers")
async def mcp_in_use(svc: Svc, login: Login) -> dict[str, Any]:
    """The MCP servers of the AI tools on people's computers, and what each gateway decides.

    Returns:
        gateways (id, slug, name, mayDecide, inventory, new, computers) and servers (gateway, key,
        names, kind, target, tools, people, computers, blocked, cannot, first, last, decision, and
        decided: whether somebody chose it for this server).
    """
    on = await modules.enabled(svc)
    groups = await _seen(svc, login, GATEWAY) if modules.GATEWAY in on else {}
    decided = {i: mcp_servers.of(g.gateway) for i, g in groups.items()}
    listed = [i for i, d in decided.items() if d.inventory]
    return {
        "gateways": [
            {
                "id": i,
                "slug": g.slug,
                "name": g.name,
                "mayDecide": login.role_for(g) == "owner",
                "inventory": decided[i].inventory,
                "new": decided[i].new,
                "computers": sum(map(len, (await svc.store.desktops.of(i)).values())),
            }
            for i, g in groups.items()
        ],
        "servers": [
            {
                **row,
                "first": _iso(row["first"]),
                "last": _iso(row["last"]),
                "decision": decided[row["gateway"]].of(row["key"]),
                "decided": row["key"] in decided[row["gateway"]].rules,
            }
            for row in await svc.store.mcp_seen.listed(listed)
        ],
    }
