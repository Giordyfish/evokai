"""The console's search (``GET /v1/console/search``): things found by name, title or description.

The console's «Go to» lists pages and settings itself; this route adds what lives in the database:
the agents, MCP servers, skills, prompts, knowledge bases, workflows, channels, eval cases and keys
of the applications the login sees, the deployment's voices, the gateways and their people the
login sees, and the proxy's other sites for a login that reads the proxy. Each result says its
kind and its application (or gateway); the console builds the page to open from them.

Scoping follows the routes each result opens: an application's things for a role on it (the
assistant's application only while the assistant is on), a gateway's for a role on it, the proxy's
sites for an operator or owner of the whole deployment. A module that is off adds nothing (its rows
are left out by the store). Nothing secret is searched or returned: a key is its label and prefix.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query

from evokai.api.console_routes import _assistant_off, visible_applications
from evokai.api.deps import console_login, services
from evokai.api.proxy_admin_routes import deployment_role
from evokai.core import modules
from evokai.core.security import GATEWAY_KIND
from evokai.db import models as m
from evokai.db.kinds import GATEWAY
from evokai.gateway.proxy import sites
from evokai.gateway.proxy.service import SETTING as PROXY_SETTING
from evokai.identity import console
from evokai.identity.roles import at_least
from evokai.services import Services

router = APIRouter(tags=["console"])
Svc = Annotated[Services, Depends(services)]
ConsoleUser = Annotated[console.ConsoleLogin, Depends(console_login)]

MAX_RESULTS = 50
"""The most results one search returns (the best first)."""


@dataclass(order=True)
class Hit:
    """A result, ordered by how well it matched, then by name."""

    rank: int
    name: str
    kind: str = field(compare=False)
    title: str = field(default="", compare=False)
    app: m.Application | None = field(default=None, compare=False)
    extra: dict[str, Any] = field(default_factory=dict, compare=False)

    def view(self) -> dict[str, Any]:
        """The result as the API shows it.

        Returns:
            kind, name, title, application ({slug, name}) or gateway ({slug, name}), and the
            kind's own fields (an eval case's agent, a channel's kind, a key's prefix...).
        """
        where = {"slug": self.app.slug, "name": self.app.name} if self.app is not None else None
        out: dict[str, Any] = {"kind": self.kind, "name": self.name, "title": self.title}
        out["gateway" if self.kind in ("gateway", "person") else "application"] = where
        out.update(self.extra)
        return out


def _rank(q: str, *texts: str | None) -> int | None:
    """How well a query matches a thing's texts (name first): lower is better.

    Returns:
        0 the name is the query, 1 the name starts with it, 2 a word of the name or title
        starts with it, 3 it is inside any text, None no match.
    """
    name = (texts[0] or "").casefold() if texts else ""
    if name == q:
        return 0
    if name.startswith(q):
        return 1
    words = " ".join((t or "").casefold() for t in texts[:2]).replace("-", " ").replace("_", " ")
    if any(w.startswith(q) for w in words.split()):
        return 2
    if any(q in (t or "").casefold() for t in texts):
        return 3
    return None


def _hits(q: str, rows: Iterable[tuple[str, str, Any, dict[str, Any], tuple[str | None, ...]]]):
    """The rows that match, as hits.

    Args:
        q: The query, folded.
        rows: (kind, name, application, extra fields, texts to match: name, title, description).

    Yields:
        Hits.
    """
    for kind, name, app, extra, texts in rows:
        rank = _rank(q, *texts)
        if rank is not None:
            yield Hit(rank, name, kind, texts[1] or "", app, extra)


async def _application_rows(svc: Services, apps: list[m.Application]) -> list[tuple]:
    """Everything searchable of the given applications.

    Returns:
        Rows for ``_hits``.
    """
    by_id = {a.id: a for a in apps}
    ids = list(by_id)
    rows: list[tuple] = []
    if not ids:
        return rows
    async with svc.db.session() as s:

        async def all_of(stmt: Any) -> list[Any]:
            return list((await s.execute(stmt)).scalars().all())

        for a in await all_of(
            sa.select(m.AgentRecord).where(
                m.AgentRecord.application_id.in_(ids), m.AgentRecord.active.is_(True)
            )
        ):
            d = a.definition or {}
            rows.append((
                "agent",
                a.name,
                by_id[a.application_id],
                {},
                (a.name, d.get("title"), d.get("description")),
            ))
        rows.extend(
            ("mcp", x.name, by_id[x.application_id], {}, (x.name, None, None))
            for x in await all_of(
                sa.select(m.McpServerRecord).where(m.McpServerRecord.application_id.in_(ids))
            )
        )
        rows.extend(
            (
                "skill",
                x.name,
                by_id[x.application_id],
                {},
                (x.name, None, x.description),
            )
            for x in await all_of(
                sa.select(m.SkillRecord).where(m.SkillRecord.application_id.in_(ids))
            )
        )
        # A prompt is the newest version of its name.
        newest: dict[tuple[str, str], m.PromptRecord] = {}
        for x in await all_of(
            sa.select(m.PromptRecord).where(m.PromptRecord.application_id.in_(ids))
        ):
            k = (x.application_id, x.name)
            if k not in newest or x.version > newest[k].version:
                newest[k] = x
        rows.extend(
            (
                "prompt",
                x.name,
                by_id[x.application_id],
                {"module": x.parameters is not None},
                (x.name, None, x.description),
            )
            for x in newest.values()
        )
        rows.extend(
            (
                "knowledge",
                x.name,
                by_id[x.application_id],
                {},
                (x.name, x.title, x.description),
            )
            for x in await all_of(
                sa.select(m.KnowledgeBase).where(m.KnowledgeBase.application_id.in_(ids))
            )
        )
        for x in await all_of(
            sa.select(m.WorkflowRecord).where(
                m.WorkflowRecord.application_id.in_(ids), m.WorkflowRecord.active.is_(True)
            )
        ):
            d = x.definition or {}
            rows.append((
                "workflow",
                x.name,
                by_id[x.application_id],
                {},
                (x.name, d.get("title"), d.get("description")),
            ))
        rows.extend(
            (
                "channel",
                x.name,
                by_id[x.application_id],
                {"channel": x.kind, "agent": x.agent},
                (x.name, None, None),
            )
            for x in await all_of(
                sa.select(m.ChannelRecord).where(m.ChannelRecord.application_id.in_(ids))
            )
        )
        rows.extend(
            (
                "eval",
                x.name,
                by_id[x.application_id],
                {"agent": x.agent_name},
                (x.name, None, x.input),
            )
            for x in await all_of(sa.select(m.EvalCase).where(m.EvalCase.application_id.in_(ids)))
        )
        for x in await all_of(
            sa.select(m.ApiKey).where(
                m.ApiKey.application_id.in_(ids),
                m.ApiKey.revoked_at.is_(None),
                m.ApiKey.kind != GATEWAY_KIND,
            )
        ):
            label = x.label or x.prefix
            rows.append((
                "key",
                label,
                by_id[x.application_id],
                {"prefix": x.prefix, "keyKind": x.kind},
                (label, None, x.prefix),
            ))
    return rows


async def _voice_rows(svc: Services) -> list[tuple]:
    async with svc.db.session() as s:
        voices = (await s.execute(sa.select(m.VoiceRecord))).scalars().all()
    return [
        (
            "voice",
            v.name,
            None,
            {"provider": v.provider, "voiceId": v.voice_id, "language": v.language},
            (v.name, v.voice_id, v.language),
        )
        for v in voices
    ]


async def _gateway_rows(svc: Services, login: console.ConsoleLogin) -> list[tuple]:
    rows: list[tuple] = []
    for gw in await svc.store.applications.all(kind=GATEWAY):
        if login.role_for(gw) is None:
            continue
        rows.append(("gateway", gw.slug, gw, {}, (gw.slug, gw.name, None)))
        for k in await svc.store.applications.keys(gw.id):
            if k.kind != GATEWAY_KIND or k.revoked_at is not None:
                continue
            rows.append(("person", k.label or k.prefix, gw, {}, (k.label, k.email, k.prefix)))
    return rows


async def _site_rows(svc: Services) -> list[tuple]:
    stored = await svc.store.console_settings.get(PROXY_SETTING)
    return [
        ("site", x.entry, None, {"action": x.action}, (x.entry, None, None))
        for x in sites.effective(svc.settings, stored)
    ]


@router.get("/v1/console/search")
async def console_search(
    svc: Svc,
    login: ConsoleUser,
    q: Annotated[str, Query(min_length=1, max_length=120)],
    limit: Annotated[int, Query(ge=1, le=MAX_RESULTS)] = 20,
) -> dict[str, Any]:
    """What the login may open whose name, title or description holds the query.

    Returns:
        items: the best matches first (``kind``: agent, mcp, skill, prompt, knowledge, workflow,
        channel, eval, key, voice, gateway, person, site), each with its application or gateway
        ({slug, name}) and the fields the console needs to open it.
    """
    query = q.strip().casefold()
    if not query:
        return {"items": []}
    apps = [a for a in await visible_applications(svc, login) if not _assistant_off(a)]
    rows = await _application_rows(svc, apps)
    if apps:
        rows += await _voice_rows(svc)
    if await modules.is_enabled(svc, modules.GATEWAY):
        rows += await _gateway_rows(svc, login)
        if at_least(deployment_role(login), "operator"):
            rows += await _site_rows(svc)
    found = sorted(_hits(query, rows))
    return {"items": [h.view() for h in found[:limit]]}
