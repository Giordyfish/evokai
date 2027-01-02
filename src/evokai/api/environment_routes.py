"""The environments of an agent (``evokai.environments``): what is in test, promote, roll back.

Reads need the viewer role, changes the operator role, as saving an agent. Promoting and rolling
back save the agent through the same path as the editor (``save_agent``): the same checks, the red
team gate included, and one entry in the audit log.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from evokai import audit
from evokai.agents.definitions import AgentDef
from evokai.api import owned
from evokai.api.admin_routes import save_agent
from evokai.api.deps import admin_app, services
from evokai.core.errors import BadRequest, Conflict, Forbidden, NotFound
from evokai.db import models as m
from evokai.environments import PRODUCTION, TEST
from evokai.evals import runner
from evokai.identity.models import AppPrincipal
from evokai.inheritance import defaults_of
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/agents/{agent}", tags=["environments"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]


async def _found(
    svc: Services, a: AppPrincipal, ref: str
) -> tuple[m.Application, m.AgentRecord, m.AgentEnvironment | None]:
    """The application, the agent's version in production and what its test points to.

    Returns:
        (application, active version, test or None).

    Raises:
        NotFound: No such agent in this application.
    """
    app = await svc.store.applications.get(a.application_id)
    name = await svc.store.agents.name_of(a.application_id, ref)
    live = await svc.store.agents.active(a.application_id, name) if name else None
    if app is None or live is None:
        raise NotFound("Unknown agent.", code="unknown_agent")
    return app, live, await svc.store.agents.environment(app.id, live.name, TEST)


async def _tested(svc: Services, app: m.Application, agent: str, version: str) -> dict[str, Any]:
    """How the agent's test cases went on a version, the last time they all ran on it.

    Returns:
        cases (enabled ones, at most what a run takes), passRate (None: they did not run to the
        end on this version, one was added or changed since, or one had no check that could be
        made), unjudged (how many of those the last run had, when no run counts), runId, against
        (the version it was compared with), at.
    """
    enabled = [c for c in await svc.store.evals.cases(app.id, agent) if c.enabled]
    cases = min(len(enabled), runner.MAX_CASES)
    changed = max((c.updated_at for c in enabled), default=None)
    out: dict[str, Any] = {"cases": cases, "passRate": None, "unjudged": 0}
    out |= {"runId": None, "against": None, "at": None}
    for run in await svc.store.evals.runs(app.id, agent, 50):
        done = runner.figures(run, version) if run.version == version else None
        if done is None or done["total"] < cases:
            continue
        if changed is not None and run.started_at < changed:
            continue
        if done["unjudged"]:  # counted as passed with nothing checked: it proves nothing
            out["unjudged"] = out["unjudged"] or done["unjudged"]
            continue
        return {
            "cases": cases,
            "passRate": done["passRate"],
            "unjudged": 0,
            "runId": run.id,
            "against": run.baseline,
            "at": run.started_at.isoformat(),
        }
    return out


def _least(app: m.Application) -> float | None:
    value = defaults_of(app).get("promote_min_pass_rate")
    return float(value) if value is not None else None


def _previous(live: m.AgentRecord, row: m.AgentEnvironment | None) -> str | None:
    """The version a rollback goes back to.

    Returns:
        It, or None when what was in use before the active version is not known.
    """
    return row.previous_version if row is not None and row.version == live.version else None


def _shared(definition: dict[str, Any]) -> dict[str, list[str]]:
    """What the version in test uses that production uses as it is: no environment isolates it.

    Returns:
        Names by kind (empty kinds left out).
    """
    agent = AgentDef.model_validate(definition)
    kinds = {
        "prompts": [agent.prompt.name] if agent.prompt else [],
        "modules": [x.name for x in agent.modules],
        "skills": agent.skills or [],
        "mcpServers": agent.mcp_servers,
        "knowledge": agent.knowledge.bases if agent.knowledge else [],
    }
    return {k: list(v) for k, v in kinds.items() if v}


@router.get("/environments")
async def get_environments(agent: str, svc: Svc, a: Admin) -> dict[str, Any]:
    """What answers in production and in test.

    Returns:
        production (version, previousVersion: where a rollback goes, updatedAt, updatedBy), test
        (None when it answers with production's version; else version, updatedAt, updatedBy,
        publishState, tests: how its test cases went, shared: what it shares with production),
        and minPassRate (the lowest pass rate to promote, None for no condition).
    """
    app, live, test = await _found(svc, a, agent)
    row = await svc.store.agents.environment(app.id, live.name, PRODUCTION)
    out: dict[str, Any] = {
        "production": {
            "version": live.version,
            "previousVersion": _previous(live, row),
            "updatedAt": (row.updated_at if row else live.created_at).isoformat(),
            "updatedBy": row.updated_by if row else live.created_by,
        },
        "test": None,
        "minPassRate": _least(app),
    }
    stored = await svc.store.agents.version(app.id, live.name, test.version) if test else None
    if test is not None and stored is not None:
        out["test"] = {
            "version": test.version,
            "updatedAt": test.updated_at.isoformat(),
            "updatedBy": test.updated_by,
            "publishState": stored.publish_state,
            "tests": await _tested(svc, app, live.name, test.version),
            "shared": _shared(stored.definition),
        }
    return out


class VersionBody(BaseModel):
    """A stored version of the agent."""

    version: str = Field(min_length=1, max_length=40)


@router.put("/environments/test")
async def set_test(
    agent: str, body: VersionBody, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Put a stored version in test. Conversations in test follow from their next message.

    Returns:
        version.

    Raises:
        BadRequest: Not a version of this agent (``unknown_version``).
        Forbidden: A version with another security policy than the one in production, by somebody
            who does not own the application: tools act for real in test too.
    """
    app, live, test = await _found(svc, a, agent)
    stored = await svc.store.agents.version(app.id, live.name, body.version)
    if stored is None:
        raise BadRequest(f"Unknown version {body.version}.", code="unknown_version")
    was, now = live.definition, stored.definition
    if not owned.owner(a) and (was.get("security") or None) != (now.get("security") or None):
        raise Forbidden("That version has another security policy: owners only.", code="role")
    owned.rules_stay(a, was, now.get("ask_rules") or [])
    await svc.store.agents.set_test(app.id, live.name, body.version, a.actor or a.key_id)
    svc.agents.invalidate(app.id, live.name)
    await audit.record(
        request,
        a,
        "agent.test",
        target=live.name,
        before={"version": test.version if test else None},
        after={"version": body.version},
    )
    return {"version": body.version}


@router.delete("/environments/test")
async def clear_test(agent: str, svc: Svc, a: Admin, request: Request) -> dict[str, bool]:
    """Empty test: it answers with production's version again.

    Returns:
        ok.
    """
    app, live, test = await _found(svc, a, agent)
    if test is not None:
        await svc.store.agents.set_test(app.id, live.name, None, a.actor or a.key_id)
        svc.agents.invalidate(app.id, live.name)
        await audit.record(
            request, a, "agent.test", target=live.name, before={"version": test.version}
        )
    return {"ok": True}


@router.post("/promote")
async def promote(
    agent: str, body: VersionBody, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Put the version in test in production, for everybody.

    ``version`` is the one the caller saw in test. With ``promote_min_pass_rate`` set, the agent's
    test cases must have run on it and passed that often. The red team gate holds as for any save.

    Returns:
        As saving an agent: version, created, published, publishState (``pending``: it waits for
        its red team run).

    Raises:
        Conflict: Nothing in test (``environment_empty``), test changed meanwhile
            (``environment_changed``), it is in production already (``same_version``), or its
            test cases did not pass (``evals_not_passed``).
    """
    app, live, test = await _found(svc, a, agent)
    stored = await svc.store.agents.version(app.id, live.name, test.version) if test else None
    if test is None or stored is None:
        raise Conflict("Nothing is in test.", code="environment_empty")
    if test.version != body.version:
        raise Conflict("Test has another version now: look again.", code="environment_changed")
    if test.version == live.version:
        raise Conflict("This version is in production already.", code="same_version")
    tested, least = await _tested(svc, app, live.name, test.version), _least(app)
    if least is not None and (
        not tested["cases"] or tested["passRate"] is None or tested["passRate"] < least
    ):
        raise Conflict(
            f"Its test cases must run on this version and pass {least:g}% of the time.",
            code="evals_not_passed",
        )
    out = await _into_production(
        svc, a, request, live, stored, compared=tested["against"] == live.version
    )
    if out["version"] != test.version:  # the agent was renamed: the same version, its new name
        await svc.store.agents.set_test(app.id, live.name, out["version"], a.actor or a.key_id)
        svc.agents.invalidate(app.id, live.name)
    await _note(request, a, "agent.promote", live, out, passRate=tested["passRate"])
    return out


class RollbackBody(BaseModel):
    """Which version to go back to."""

    version: str | None = Field(default=None, max_length=40)
    """One that was in production; omitted: the one in use before the present one."""


@router.post("/rollback")
async def rollback(
    agent: str, body: RollbackBody, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Go back to a version that was in production, at once.

    Returns:
        As saving an agent: version, created, published.

    Raises:
        BadRequest: Not a version of this agent (``unknown_version``).
        Conflict: No earlier version is known (``no_previous_version``), or the one asked for
            was never published (``never_published``).
    """
    app, live, _test = await _found(svc, a, agent)
    row = await svc.store.agents.environment(app.id, live.name, PRODUCTION)
    version = body.version or _previous(live, row)
    if version is None or version == live.version:
        raise Conflict("There is no version to go back to.", code="no_previous_version")
    stored = await svc.store.agents.version(app.id, live.name, version)
    if stored is None:
        raise BadRequest(f"Unknown version {version}.", code="unknown_version")
    if stored.publish_state is not None:
        raise Conflict("This version was never in production.", code="never_published")
    out = await _into_production(svc, a, request, live, stored, compared=True)
    await _note(request, a, "agent.rollback", live, out)
    return out


async def _into_production(
    svc: Services,
    a: AppPrincipal,
    request: Request,
    live: m.AgentRecord,
    stored: m.AgentRecord,
    *,
    compared: bool,
) -> dict[str, Any]:
    definition = AgentDef.model_validate({**stored.definition, "name": live.name})
    return await save_agent(
        live.name, definition, svc, a, request, compared=compared, audited=False
    )


async def _note(
    request: Request,
    a: AppPrincipal,
    action: str,
    live: m.AgentRecord,
    out: dict[str, Any],
    **more: Any,
) -> None:
    after = {"version": out["version"], "published": out["published"], **more}
    await audit.record(
        request, a, action, target=live.name, before={"version": live.version}, after=after
    )
