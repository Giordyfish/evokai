"""What an owner decided, where somebody else's change would get around it.

An operator changes agents, MCP servers, prompts and skills; the policy, the rules and the gates on
them are the owner's. Most of those go by a name, and an operator gives the names: these checks
say when a change takes something out of an owner's rule, and leave every other one alone.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any
from urllib.parse import urlsplit

from evokai.core.errors import Forbidden
from evokai.db import models as m
from evokai.evals.redteam.service import gate_of
from evokai.grants import keeps_its_lock
from evokai.guard.ask import AskRule
from evokai.identity.models import AppPrincipal

SEEN = "mcp_places"
"""In an application's defaults: the names and prefixes the tools of an address have had."""
MAX_SEEN = 200
STRICT = frozenset({"manager", "refuse"})
"""Effects of the rules that limit whoever uses an agent, operators too."""


def owner(a: AppPrincipal) -> bool:
    """Whether a person who owns the application makes this change, not the assistant for them.

    Returns:
        True when they do.
    """
    return a.role == "owner" and not a.via


async def last_definition(svc: Any, application_id: str, name: str) -> dict[str, Any] | None:
    """An agent's active definition, or the last one of an agent that was retired.

    Returns:
        It, or None when no agent ever had the name.
    """
    current = await svc.store.agents.active(application_id, name)
    if current is not None:
        return current.definition
    versions = await svc.store.agents.versions(application_id, name)
    return versions[0].definition if versions else None


def rules_stay(a: AppPrincipal, before: dict[str, Any] | None, after: list[Any]) -> None:
    """Refuse an operator a definition without the limits an owner may have set on the agent.

    Args:
        a: Who saves it.
        before: The agent's last definition.
        after: The ask rules it would have.

    Raises:
        Forbidden: A rule that refuses a call, or sends it to a manager, is gone or changed.
    """
    if owner(a) or before is None:
        return

    def strict(rules: Any) -> list[str]:
        rows = [AskRule.model_validate(r) if isinstance(r, dict) else r for r in rules or []]
        return [r.model_dump_json() for r in rows if r.effect in STRICT]

    now = strict(after)
    if any(r not in now for r in strict(before.get("ask_rules"))):
        raise Forbidden(
            "A rule that refuses a call or sends it to a manager is changed or removed by an "
            "owner only.",
            code="role",
        )


def _place(url: str | None, connector: str | None, config: Any) -> str:
    """What a server's tools come from, as far as another name does not change it.

    Returns:
        A digest.
    """
    if connector:
        seen = ["connector", connector, config or {}]
    else:
        parts = urlsplit(url or "")
        seen = ["url", (parts.netloc or "").lower(), parts.path.rstrip("/")]
    return hashlib.sha256(json.dumps(seen, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _named(tools: dict[str, Any] | None, rules: list[Any]) -> bool:
    """Whether a policy or a rule goes by the names of some tools, prefix included.

    Returns:
        True when one does.
    """
    tools = tools or {}
    names = [*(tools.get("deny") or []), *(tools.get("confirm") or [])]
    names += [*(tools.get("rate_per_minute") or {}), *(tools.get("egress_tools") or [])]
    for r in rules:
        r = r if isinstance(r, dict) else r.model_dump()
        if r.get("effect") != "default":
            names += [x.strip() for x in str(r.get("action") or "").split(",")]
    return any(n and not n.startswith("*") for n in names)


async def remember_place(svc: Any, app: m.Application, server: m.McpServerRecord, by: str) -> None:
    """Keep the name and the prefix a server had, before it goes."""
    defaults = dict(app.defaults or {})
    seen = dict(defaults.get(SEEN) or {})
    place = _place(server.url, server.connector, server.config)
    was = [x for x in seen.pop(place, []) if x != [server.name, server.tool_prefix or ""]]
    seen[place] = [*was, [server.name, server.tool_prefix or ""]][-10:]
    defaults[SEEN] = dict(list(seen.items())[-MAX_SEEN:])
    await svc.store.applications.update(app.id, by=by, defaults=defaults)


async def same_tools(
    svc: Any,
    a: AppPrincipal,
    name: str,
    *,
    url: str | None,
    connector: str | None,
    config: Any,
    prefix: str,
) -> None:
    """Refuse a server that gives tools other names than those a rule or a lock knows.

    Args:
        svc: Services.
        a: Who registers it.
        name: The server's name.
        url: Its address.
        connector: Or its connector.
        config: The connector's configuration.
        prefix: What its tools' names begin with.

    The system's permission on the same tools under another name of the server refuses it too
    (409 ``system_permission``).

    Raises:
        Forbidden: Another prefix, for somebody who is not the application's owner, while the
            policy or a rule names tools.
    """
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        return
    place = _place(url, connector, config)
    had = [list(x) for x in ((app.defaults or {}).get(SEEN) or {}).get(place, [])]
    agents = [r.definition for r in await svc.store.agents.active_all(app.id)]
    servers = await svc.store.mcp_servers.all(app.id)
    had += [
        [s.name, s.tool_prefix or ""]
        for s in servers
        if s.name == name or _place(s.url, s.connector, s.config) == place
    ]
    for before, _ in had:
        if before != name:
            keeps_its_lock("mcp", before)
    if owner(a) or not any(old != prefix for _, old in had) or any(old == prefix for _, old in had):
        return
    policies = [svc.guard.policy(app).settings.tools]
    rules = [*(svc.settings.ask_rules or []), *(app.ask_rules or [])]
    for d in agents:
        rules += d.get("ask_rules") or []
        policies.append(((d.get("security") or {}) or {}).get("tools"))
    shown = [p if p is None or isinstance(p, dict) else p.model_dump() for p in policies]
    if any(_named(p, []) for p in shown) or _named(None, rules):
        raise Forbidden(
            "The security policy or a confirmation rule names tools: only an owner gives this "
            "server's tools another prefix.",
            code="role",
        )


async def gate_holds(svc: Any, a: AppPrincipal, kind: str, name: str) -> None:
    """Refuse an operator a shared text that would reach people without the red team's gate.

    Args:
        svc: Services.
        a: Who saves it.
        kind: ``prompt`` or ``skill``.
        name: Its name.

    Raises:
        Forbidden: The gate is enforced, and an active agent follows the latest version.
    """
    if owner(a):
        return
    app = await svc.store.applications.get(a.application_id)
    if app is None or gate_of(app)[0] != "enforce":
        return
    for row in await svc.store.agents.active_all(a.application_id):
        d = row.definition
        if kind == "skill":
            used = name in {*(d.get("skills") or []), *(d.get("preload_skills") or [])}
        else:
            refs = [d.get("prompt"), *(d.get("modules") or [])]
            used = any(
                isinstance(r, dict) and r.get("name") == name and not r.get("version") for r in refs
            )
        if used:
            raise Forbidden(
                f"The agent {row.name} uses this at once, and the red team gate is enforced: an "
                "owner saves it, or the agent names a version.",
                code="role",
            )
