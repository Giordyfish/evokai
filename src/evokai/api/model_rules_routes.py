"""The rules on models of a gateway (``/v1/admin/gateways/{gateway_id}/model-rules``).

Viewers read them, operators try them on a request that goes nowhere, owners change them. See
``docs/gateway.md``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit
from evokai.api.gateway_admin_routes import Access, Gw, Svc
from evokai.core.errors import BadRequest, NotFound
from evokai.core.security import GATEWAY_KIND
from evokai.db import models as m
from evokai.gateway import gemini, model_rules, targets
from evokai.gateway.service import format_of
from evokai.gateway.tools import ToolId, as_from
from evokai.identity.models import GatewayPerson
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/gateways/{gateway_id}/model-rules", tags=["gateways"])
Rules = Annotated[list[model_rules.ModelRule], Field(max_length=model_rules.MAX_RULES)]


def _view(svc: Services, gw: m.Application) -> dict[str, Any]:
    try:
        rules, readable = model_rules.of(gw.gateway), True
    except model_rules.Unreadable:
        rules, readable = [], False
    names = dict.fromkeys(name for r in rules for name in r.to)
    return {
        "items": [r.model_dump() for r in rules],
        "readable": readable,
        "models": {name: targets.states(svc, gw, name) for name in names},
        "data": list(model_rules.DATA),
    }


@router.get("")
async def read(svc: Svc, a: Gw) -> dict[str, Any]:
    """The rules, in order.

    Returns:
        items; readable (false: one was written by a newer version, and every request is refused);
        models (for each one named: format of the tools to what prevents it, null when it can
        answer); data (what a rule can look for).
    """
    return _view(svc, a.gateway)


class Change(BaseModel):
    """The rules, whole."""

    model_config = ConfigDict(extra="forbid")
    items: Rules


@router.put("")
async def replace(body: Change, svc: Svc, a: Gw, request: Request) -> dict[str, Any]:
    """Change the rules (owners).

    Returns:
        As ``GET``.

    Raises:
        BadRequest: A model this deployment does not allow.
    """
    for name in dict.fromkeys(n for r in body.items for n in r.to):
        if not svc.catalog.allowed(name):
            raise BadRequest(f"This deployment does not allow {name}.", code="model_not_allowed")
    gw = a.gateway
    settings = dict(gw.gateway or {})
    before = settings.get(model_rules.SETTING) or []
    settings[model_rules.SETTING] = [r.model_dump(exclude_defaults=True) for r in body.items]
    await svc.store.applications.update(gw.id, by=a.login.actor, gateway=settings)
    svc.gateway.forget(gw.id)
    await audit.record(
        request,
        a.login,
        "gateway.model_rules",
        application_id=gw.id,
        target=gw.slug,
        before={"items": before},
        after={"items": settings[model_rules.SETTING]},
    )
    fresh = await svc.store.applications.get(gw.id)
    return _view(svc, fresh or gw)


class Attempt(BaseModel):
    """A request to try: it is read here and goes nowhere, and nothing of it is kept."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=200_000)
    tool: ToolId = "claude_code"
    model: str = Field(default="", max_length=120)
    """The model the tool asks for."""
    person: str | None = Field(default=None, max_length=64)
    """Who sends it (the id of their key); null: somebody no rule names."""
    subscription: bool = False
    """The tool is signed in with a subscription instead of an API key."""
    items: Rules | None = None
    """Rules not saved yet, to try before saving them; null: the gateway's."""


@router.post("/try")
async def attempt(body: Attempt, svc: Svc, a: Gw) -> dict[str, Any]:
    """What would happen to a request, by the same controls a real one meets.

    Rates and token caps are not counted, no event is recorded and no model is called.

    Returns:
        outcome (``as_is``, ``sent`` or ``refused``), model (who would answer; null when refused),
        control and message (of the refusal), rule (the one that decided), found (what it was
        looking for, with how many), steps (the rules read: name, fits, missed), hides (the policy
        hides values before the request leaves), subscriptionKept (the rule would send it
        elsewhere, and lets a subscription go on).
    """
    person = await _person(svc, a, body.person)
    provider, surface, door = as_from(body.tool)
    kind = format_of(provider)
    gw: Any = a.gateway
    if body.items is not None:
        named = {c.key: getattr(gw, c.key) for c in m.Application.__table__.columns}
        own = {**(gw.gateway or {}), model_rules.SETTING: [r.model_dump() for r in body.items]}
        gw = SimpleNamespace(**{**named, "gateway": own})
    found = await svc.gateway._controls(
        gw,
        person,
        provider,
        body.model,
        _request(kind, body.text) if door else {},
        count=True,
        text=None if door else body.text,
        kind=kind if door else "",
        surface=surface,
        movable=door and not body.subscription,
    )
    decided = found.decided or model_rules.Decision()
    rule = decided.rule
    kept = found.block is None and found.route is None and rule is not None
    return {
        "outcome": "refused" if found.block else "sent" if found.route else "as_is",
        "model": None
        if found.block
        else svc.gateway.first_target(gw, found.route, kind)
        if found.route
        else body.model,
        "control": found.block.control if found.block else None,
        "message": found.block.message if found.block else None,
        "rule": rule.name if rule else None,
        "found": decided.found if rule else {},
        "steps": [{"name": s.name, "fits": s.fits, "missed": s.missed} for s in decided.steps],
        "hides": found.mask is not None,
        "subscriptionKept": bool(kept and rule and rule.then == "send"),
    }


async def _person(svc: Services, a: Access, key_id: str | None) -> GatewayPerson:
    if key_id is None:
        return GatewayPerson(a.gateway.id, "", "")
    keys = await svc.store.applications.keys(a.gateway.id)
    key = next((k for k in keys if k.id == key_id and k.kind == GATEWAY_KIND), None)
    if key is None:
        raise NotFound("Unknown person.", code="unknown_person")
    return GatewayPerson(a.gateway.id, key.id, key.label, key.email, key.rules)


def _request(kind: str, text: str) -> dict[str, Any]:
    if kind == gemini.GEMINI:
        return {"contents": [{"role": "user", "parts": [{"text": text}]}]}
    messages = [{"role": "user", "content": text}]
    return {"input": messages} if kind == "responses" else {"messages": messages}
