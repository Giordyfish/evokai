"""The profiles of a gateway and what applies to a person (``/v1/admin/gateways/{gateway_id}``).

Viewers read them, owners change them. See ``docs/gateway.md``.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit
from evokai.api.gateway_admin_routes import Gw, Svc
from evokai.core.errors import BadRequest, Conflict, NotFound
from evokai.core.security import GATEWAY_KIND
from evokai.db import models as m
from evokai.gateway import explain, model_rules, profiles
from evokai.gateway.tools import ToolId
from evokai.identity import provisioning
from evokai.identity.models import GatewayPerson
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/gateways/{gateway_id}", tags=["gateways"])


async def _people(svc: Services, gateway_id: str) -> list[m.ApiKey]:
    keys = await svc.store.applications.keys(gateway_id)
    return [k for k in keys if k.kind == GATEWAY_KIND and k.revoked_at is None]


async def _view(svc: Services, gw: m.Application) -> dict[str, Any]:
    people = await _people(svc, gw.id)
    live = {k.id for k in people}
    whose: dict[str, list[dict[str, Any]]] = {}
    for k in people:
        for p, group in profiles.given(gw.gateway, GatewayPerson.of(k)):
            whose.setdefault(p.id, []).append({"id": k.id, "label": k.label, "group": group})
    ok = profiles.readable(gw.gateway)
    return {
        "items": [
            {
                **p.model_dump(exclude={"rules"}),
                "people": [x for x in p.people if x in live],
                "rules": p.rules.stored(),
            }
            for p in (profiles.of(gw.gateway) if ok else [])
        ],
        "readable": ok,
        "given": whose,
    }


@router.get("/profiles")
async def read(svc: Svc, a: Gw) -> dict[str, Any]:
    """The profiles, in order: the first one wins.

    Returns:
        items; readable (false: one was written by a newer version, and the people who have it
        cannot use any tool); given (profile id to the people who have it: id, label, and the
        group that gives it, null when it was given by hand).
    """
    return await _view(svc, a.gateway)


class ProfilesChange(BaseModel):
    """The profiles, whole."""

    model_config = ConfigDict(extra="forbid")
    items: Annotated[list[profiles.GatewayProfile], Field(max_length=profiles.MAX_PROFILES)]


@router.put("/profiles")
async def replace(body: ProfilesChange, svc: Svc, a: Gw, request: Request) -> dict[str, Any]:
    """Change the profiles (owners). One that a rule on models names cannot go (409, ``in_use``).

    Returns:
        As ``GET``.

    Raises:
        BadRequest: The same id or name twice, or a person who is not of this gateway.
    """
    gw = a.gateway
    settings = dict(gw.gateway or {})
    ids = [p.id for p in body.items]
    names = [p.name.strip().casefold() for p in body.items]
    if len(set(ids)) != len(ids) or len(set(names)) != len(names):
        raise BadRequest("Two profiles have the same id or name.", code="profile_twice")
    live = {k.id for k in await _people(svc, gw.id)}
    if not live.issuperset(x for p in body.items for x in p.people):
        raise BadRequest("A profile names an unknown person.", code="unknown_person")
    _still_named(settings, set(ids))
    before = settings.get(profiles.SETTING) or []
    settings[profiles.SETTING] = [p.stored() for p in body.items]
    await svc.store.applications.update(gw.id, by=a.login.actor, gateway=settings)
    svc.gateway.forget(gw.id)
    await provisioning.share_groups(svc, gateway_id=gw.id)
    await audit.record(
        request,
        a.login,
        "gateway.profiles",
        application_id=gw.id,
        target=gw.slug,
        before={"items": before},
        after={"items": settings[profiles.SETTING]},
    )
    fresh = await svc.store.applications.get(gw.id)
    return await _view(svc, fresh or gw)


def _still_named(settings: dict[str, Any], left: set[str]) -> None:
    """Refuse to drop a profile a rule on models names: the rule would fit nobody, silently.

    Raises:
        Conflict: One of them does.
    """
    try:
        rules = model_rules.of(settings)
    except model_rules.Unreadable:
        return
    gone = {p.id for p in profiles.of(settings)} - left
    for r in rules:
        if gone.intersection(r.when.profiles):
            raise Conflict(f"The rule on models «{r.name}» names this profile.", code="in_use")


@router.get("/people/{key_id}/effective")
async def effective(
    key_id: str, request: Request, svc: Svc, a: Gw, tool: ToolId = "claude_code"
) -> dict[str, Any]:
    """What applies to a person with a tool, and where each thing comes from (audited).

    Returns:
        person (id, label), tool, and ``evokai.gateway.explain.of``.

    Raises:
        NotFound: Unknown or revoked key.
    """
    key = next((k for k in await _people(svc, a.gateway.id) if k.id == key_id), None)
    if key is None:
        raise NotFound("Unknown person.", code="unknown_person")
    said = explain.of(svc.guard, a.gateway, GatewayPerson.of(key), tool)
    await audit.record(
        request,
        a.login,
        "gateway.person_view",
        application_id=a.gateway.id,
        target=f"evk_gw_{key.prefix}",
        after={"tool": tool},
    )
    return {"person": {"id": key.id, "label": key.label}, "tool": tool, **said}
