"""What a person of an application has: their agents, tools, permissions, rules and limits, and why.

Computed with the code a real turn uses (``evokai.grants``, the guard's policy, ``ask``, the caps),
from what is stored. Nobody signs in as the person: no session, no token, no call to an MCP server,
and nothing they wrote or that is remembered about them is read. The tools are those each server
listed last.
"""

from __future__ import annotations

from typing import Any, Literal

from evokai import grants as g
from evokai.agents.definitions import AgentDef
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.db.repositories import Who
from evokai.grants import Grants
from evokai.guard import tools as tp
from evokai.guard.ask import AskRules
from evokai.guard.config import Effective
from evokai.knowledge.search import matches
from evokai.services import Services
from evokai.sessions.limits import cap_state

State = Literal["on", "asks", "off"]
"""``asks``: some or every call waits for the person's yes."""


def _why(rule: str, where: str, name: str = "") -> dict[str, str]:
    """A reason.

    Args:
        rule: ``grant`` (the item's permission), ``server`` (its server's), ``confirm`` (changes
            need the person's yes, which is not granted), ``connection``, ``policy`` (the tool
            policy), ``writes`` (it changes data), ``ask`` (an ask rule), ``agent`` (the agent's
            definition), ``models`` (the deployment, the application or the data residency leave
            the model out), ``fallback`` (granted as a fallback only) or ``unlisted``.
        where: ``default``, ``system``, ``application``, ``agent`` or ``deployment``.
        name: The rule's or the permission's name.

    Returns:
        rule, from and name.
    """
    return {"rule": rule, "from": where, "name": name}


def _set_by(grants: Grants, kind: str, name: str) -> str:
    """Who decided a permission.

    Returns:
        ``application``, ``system`` or ``default``.
    """
    own = grants.override(kind, name)
    above = (kind, name) in grants.system
    if own is not None and not (above and grants.value(kind, name) != own):
        return "application"
    return "system" if above else "default"


class _Reader:
    """What one application's agents are read with, for one person."""

    def __init__(
        self,
        svc: Services,
        app: m.Application,
        grants: Grants,
        servers: dict[str, m.McpServerRecord],
        skills: list[str],
        bases: dict[str, m.KnowledgeBase],
        tags: list[str],
        groups: list[str],
    ) -> None:
        self.svc, self.app, self.grants = svc, app, grants
        self.servers, self.skills, self.bases = servers, skills, bases
        self.tags, self.groups = tags, groups

    def agent(self, agent: AgentDef) -> dict[str, Any]:
        """One agent.

        Returns:
            name, title, reachable (from a browser session), channels, models, servers, skills,
            knowledge, client (the client tools), controls (those that do something).
        """
        policy = self.svc.guard.policy(self.app, agent)
        rules = AskRules.build(
            deployment=getattr(self.svc.settings, "ask_rules", None),
            application=self.app.ask_rules,
            agent=agent.ask_rules,
            tags=self.tags,
        )
        channels = [
            {
                "name": c,
                "on": c in agent.channels and self.grants.channel(c),
                "why": _why("agent", "agent")
                if c not in agent.channels
                else _why("grant", _set_by(self.grants, g.CHANNEL, c), c),
            }
            for c in dict.fromkeys(["browser", *agent.channels])
        ]
        return {
            "name": agent.name,
            "title": agent.title,
            "reachable": channels[0]["on"],
            "channels": channels,
            "models": self._models(agent),
            "servers": [self._server(n, policy, rules) for n in agent.mcp_servers],
            "skills": [
                self._item(g.SKILL, n)
                for n in self.skills
                if agent.skills is None or n in agent.skills
            ],
            "knowledge": self._knowledge(agent),
            "client": self._client(agent),
            "controls": [
                {
                    "control": c,
                    "mode": mode,
                    "from": policy.sources.get(c, "default"),
                    "locked": c in policy.locked,
                }
                for c, mode in policy.modes.items()
                if mode != "off"
            ],
        }

    def _item(self, kind: str, name: str) -> dict[str, Any]:
        return {
            "name": name,
            "on": bool(self.grants.value(kind, name)),
            "why": _why("grant", _set_by(self.grants, kind, name), name),
        }

    def _models(self, agent: AgentDef) -> list[dict[str, Any]]:
        """The models that answer, in order, and those left out.

        Returns:
            name, on and why of each.
        """
        turns = self.svc.engine
        chain = turns._candidates(agent, self.app, None, self.grants)
        out = []
        for name in dict.fromkeys([agent.model, *agent.fallbacks]):
            if not turns._allowed(self.app, name):
                why = _why("models", "deployment")
            else:
                rule = "fallback" if self.grants.model(name) == "fallback" else "grant"
                why = _why(rule, _set_by(self.grants, g.MODEL, g.normalize_name(g.MODEL, name)))
            out.append({"name": name, "on": name in chain, "why": why})
        return out

    def _server(self, name: str, policy: Effective, rules: AskRules) -> dict[str, Any]:
        """A server's tools.

        Returns:
            name, on, why, listedAt, perPerson (it answers with the person's own credential, so
            its list may differ for them) and tools.
        """
        row = self.servers.get(name)
        on = row is not None and self.grants.mcp(name)
        return {
            "name": name,
            "on": on,
            "why": _why("server", _set_by(self.grants, g.MCP, name), name)
            if row is not None
            else _why("unlisted", "application", name),
            "listedAt": row.checked_at.isoformat() if row is not None and row.checked_at else None,
            "perPerson": row is not None and row.auth == "forward_user",
            "tools": [
                {"name": t["name"], **self._tool(row, t, policy, rules)} for t in row.tools or []
            ]
            if row is not None
            else [],
        }

    def _tool(
        self,
        server: m.McpServerRecord,
        tool: dict[str, Any],
        policy: Effective,
        rules: AskRules,
    ) -> dict[str, Any]:
        """Whether the agent gets a tool, in the order a turn decides it.

        Returns:
            state and why.
        """
        grants, own = self.grants, tool["name"]
        name, writes = f"{server.tool_prefix}{own}", bool(tool.get("mutating"))
        settings = policy.settings.tools if policy.enforced("tools.policy") else None

        def said(state: State, why: dict[str, str]) -> dict[str, Any]:
            return {"state": state, "why": why}

        if not grants.mcp(server.name):
            return said("off", _why("server", _set_by(grants, g.MCP, server.name), server.name))
        item = f"{server.name}/{own}"
        if not grants.tool(server.name, own):
            return said("off", _why("grant", _set_by(grants, g.TOOL, item), item))
        if writes and not grants.client("confirm"):
            return said("off", _why("confirm", _set_by(grants, g.CLIENT, "confirm")))
        needs = self.svc.mcp.connection_of(server, own)
        if needs is not None and not grants.connection(*needs):
            whole = needs[0] if not grants.connection(needs[0]) else "/".join(needs)
            return said("off", _why("connection", _set_by(grants, g.CONNECTION, whole), whole))
        by = policy.sources.get("tools.policy", "default")
        if settings is not None and not tp.offered(name, settings):
            return said("off", _why("policy", by))
        if writes:
            return said("asks", _why("writes", "default"))
        asking = rules.asking(name)
        if asking and not grants.client("confirm"):  # nobody could be asked: a turn leaves it out
            return said("off", _why("confirm", _set_by(grants, g.CLIENT, "confirm")))
        if settings is not None and tp.needs_confirmation(name, settings):
            return said("asks", _why("policy", by))
        if asking:
            return said("asks", _why("ask", asking[0].level, asking[0].id))
        return said("on", _why("grant", _set_by(grants, g.TOOL, item), item))

    def _knowledge(self, agent: AgentDef) -> list[dict[str, Any]]:
        """The knowledge bases the agent searches.

        Returns:
            name, on and why of each: a base for groups the person is not in is off
            (``rule: groups``).
        """
        out = []
        for name in agent.knowledge.bases if agent.knowledge else []:
            item = self._item(g.KNOWLEDGE, name)
            item["on"] = self.grants.knowledge(name)
            base = self.bases.get(name)
            if base is None:
                item |= {"on": False, "why": _why("unlisted", "application", name)}
            elif item["on"] and not matches(base.access, set(self.groups)):
                item |= {"on": False, "why": _why("groups", "application", ", ".join(base.access))}
            elif not self.grants.knowledge():
                item["why"] = _why("grant", _set_by(self.grants, g.KNOWLEDGE, "*"), "*")
            out.append(item)
        return out

    def _client(self, agent: AgentDef) -> list[dict[str, Any]]:
        ct = agent.client_tools
        asked = {
            "navigate": ct.navigate.enabled,
            "chart": ct.chart,
            "diagram": ct.diagram,
            "ask": ct.ask,
            "memory": ct.memory,
        }
        out = [self._item(g.CLIENT, n) for n, on in asked.items() if on]
        for t in ct.custom:
            on = self.grants.client_tool(t.name, static=True)
            out.append({**self._item(g.CLIENT, t.name), "on": on})
        return out


async def of(
    svc: Services,
    app: m.Application,
    subject: str,
    tags: list[str] | None = None,
    groups: list[str] | None = None,
) -> dict[str, Any]:
    """What a person of an application has.

    Args:
        svc: Services.
        app: The application.
        subject: The person, as the application names them.
        tags: Their tags; None takes those of their last conversation.
        groups: Their groups: the application says them at each session and Evokai does not keep
            them.

    Returns:
        subject, known (they have talked to an agent), tags, groups, agents (``_Reader.agent``) and
        limits (the caps as shares, never an amount, and from: who set each).
    """
    who = Who(app.id, subject)
    store = svc.store
    last = await store.sessions.last_tags(who)
    worn = list(tags if tags is not None else last or [])
    reader = _Reader(
        svc,
        app,
        await g.grants_of(store, app),
        {s.name: s for s in await store.mcp_servers.all(app.id)},
        sorted(s.name for s in await store.skills.all(app.id)),
        {b.name: b for b in await store.knowledge.bases(app.id)},
        worn,
        list(groups or []),
    )
    agents = [
        reader.agent(await svc.agents.effective(app.id, row))
        for row in await store.agents.active_all(app.id)
    ]
    caps = await cap_state(store, app, who, utcnow())
    return {
        "subject": subject,
        "known": last is not None,
        "tags": worn,
        "groups": reader.groups,
        "agents": agents,
        "limits": [
            {**u.share(), "from": "system" if u.cap.source == "system" else "application"}
            for u in caps.uses
        ],
    }
