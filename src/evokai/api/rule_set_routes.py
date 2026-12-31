"""Ready-made rules (``evokai.guard.rule_sets``): the list, what one would change, and applying it.

Applying saves the policy and the ask rules in one step, as a new version of the policy, after the
application's policy tests, with the same audit entries as a change by hand.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from evokai import audit, policies
from evokai.api.ask_routes import known_tools, validated
from evokai.api.deps import admin_app, services
from evokai.core.errors import BadRequest, Conflict, NotFound
from evokai.db import models as m
from evokai.db.kinds import GATEWAY
from evokai.guard import rule_sets
from evokai.guard.config import RANK, parse, resolve
from evokai.identity.models import AppPrincipal
from evokai.protection import DataProtection
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/rule-sets", tags=["security"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]
Text = Annotated[str, Field(max_length=1_000)]


class Preview(BaseModel):
    """The fields filled in (the set's own values for those left out)."""

    values: dict[str, Text] = Field(default_factory=dict, max_length=30)


class Apply(Preview):
    """What was previewed, to be applied."""

    base: str = Field(min_length=1, max_length=64)
    """The preview's ``base``."""
    force: bool = False
    """Apply although a policy test fails."""


async def _app(svc: Services, a: AppPrincipal) -> m.Application:
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    if app.kind == GATEWAY:
        raise BadRequest("Ready-made rules are for applications.", code="applications_only")
    return app


async def _planned(
    svc: Services, app: m.Application, set_id: str, given: dict[str, str]
) -> tuple[rule_sets.Plan, dict[str, str], list[dict[str, Any]]]:
    chosen = rule_sets.BY_ID.get(set_id)
    if chosen is None:
        raise NotFound()
    tools = await known_tools(svc, app.id)
    try:
        values = rule_sets.filled(chosen, given)
    except ValueError as e:
        raise BadRequest(str(e), code="rule_set") from e
    rules = validated(rule_sets.rules_of(chosen, values), tools)
    plan = rule_sets.plan(chosen, rules, app.security, app.ask_rules, svc.guard.policy(app))
    return plan, values, tools


@router.get("")
async def list_rule_sets(svc: Svc, a: Admin) -> dict[str, Any]:
    """The ready-made sets and what each one needs filled in.

    Returns:
        items (id, fields).
    """
    await _app(svc, a)
    return {
        "items": [
            {
                "id": s.id,
                "fields": [{"id": f.id, "kind": f.kind, "default": f.default} for f in s.fields],
            }
            for s in rule_sets.SETS
        ]
    }


@router.post("/{set_id}/preview")
async def preview_rule_set(set_id: str, body: Preview, svc: Svc, a: Admin) -> dict[str, Any]:
    """What a set would change. Nothing is saved.

    Returns:
        base (to apply exactly this), modes and settings (``from``, ``to``), rules (each with the
        application's ``tools`` it is about), kept (ids already there), agents (those whose own
        policy is looser than the set, with the controls) and changes (whether anything would).
    """
    app = await _app(svc, a)
    plan, values, tools = await _planned(svc, app, set_id, body.values)
    wanted = rule_sets.BY_ID[set_id].modes
    agents = []
    for row in await svc.store.agents.active_all(app.id):
        theirs = resolve(
            plan.security, row.definition.get("security"), system=policies.system_security()
        )
        looser = [c for c, mode in wanted.items() if RANK[theirs.mode(c)] < RANK[mode]]
        if looser:
            agents.append({"name": row.name, "controls": looser})
    return {
        "id": set_id,
        "base": rule_sets.base_of(set_id, values, app.security, app.ask_rules),
        "values": values,
        "changes": bool(plan.modes or plan.settings or plan.rules),
        "modes": plan.modes,
        "settings": plan.settings,
        "rules": [{"rule": r, "tools": rule_sets.matching(r, tools)} for r in plan.rules],
        "kept": plan.kept,
        "agents": agents,
    }


@router.post("/{set_id}/apply")
async def apply_rule_set(
    set_id: str, body: Apply, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Apply a set as it was previewed: a new version of the policy, and the rules after the others.

    Returns:
        applied (whether anything changed), modes, settings and rules (how many of each).

    Raises:
        Conflict: The policy, the rules or the values are not those of the preview (409
            ``changed``); a policy test fails (409 ``policy_tests_failed``) without ``force``.
        BadRequest: The application would have too many rules.
    """
    app = await _app(svc, a)
    plan, values, tools = await _planned(svc, app, set_id, body.values)
    if body.base != rule_sets.base_of(set_id, values, app.security, app.ask_rules):
        raise Conflict("Something changed since the preview: look at it again.", code="changed")
    counts = {"modes": len(plan.modes), "settings": len(plan.settings), "rules": len(plan.rules)}
    if not any(counts.values()):
        return {"applied": False, **counts}
    rules = validated([*(app.ask_rules or []), *plan.rules], tools) if plan.rules else None
    if rules and len(rules) > 200:
        raise BadRequest("An application has at most 200 ask rules.", code="ask_rules")
    security = parse(plan.security)
    own = app.data_protection
    content = policies.PolicyContent(
        security=security, data_protection=DataProtection.from_stored(own) if own else None
    )
    await policies.save_application(
        svc,
        app,
        content,
        by=audit.actor_of(a)[0],
        note=f"rule set: {set_id}",
        force=body.force,
        parts=("security",),
        also={"ask_rules": rules} if rules else None,
    )
    if plan.modes or plan.settings:
        after = security.stored()
        await audit.record(
            request, a, "security.policy", target=set_id, before=app.security, after=after
        )
    if rules:
        await audit.record(
            request, a, "ask_rules.put", target=set_id, before=app.ask_rules, after=rules
        )
    return {"applied": True, **counts}
