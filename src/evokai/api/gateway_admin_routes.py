"""Gateways for coding tools, managed apart from applications (``/v1/admin/gateways``).

Callers: the operator key, or a console login. A deployment owner creates gateways; on a gateway,
the roles are those of an application with the same slug: viewers read, operators manage people
(their personal keys), owners change the gateway and its policy.

A gateway's policy (security and data protection) is a policy like an application's, with
versions, tests and copies: the console edits it through the application routes
(``/v1/admin/security``, ``/v1/admin/policy/...``) with ``X-Evokai-Application`` naming the
gateway, which are the only application routes a gateway answers to; this API's ``PATCH`` saves it
too, through the same path. See ``docs/gateway.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Annotated, Any, Literal, get_args

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit, policies, privacy
from evokai.api.deps import console_login, services
from evokai.core.errors import BadRequest, Conflict, Forbidden, NotFound, Unauthorized
from evokai.core.security import GATEWAY_KIND, generate_gateway_key
from evokai.core.util import utcnow
from evokai.data_door import sharing
from evokai.db import models as m
from evokai.db.repositories import GATEWAY
from evokai.gateway import ai_services, desktops, ending, force, mcp_servers, profiles, rules
from evokai.gateway import privacy as gateway_privacy
from evokai.gateway import rules as rules_
from evokai.gateway.checks import ProviderId, initial_policy
from evokai.gateway.force import ControlId
from evokai.gateway.tools import TOOLS, ToolId, tool_of
from evokai.guard import SecurityPolicy
from evokai.identity import console, made_keys, provisioning
from evokai.identity.auth import bearer
from evokai.identity.models import GatewayPerson
from evokai.identity.roles import authorize
from evokai.naming import MAX_DESCRIPTION, check_name, clean_description
from evokai.protection import DataProtection
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/gateways", tags=["gateways"])
one = APIRouter(prefix="/v1/admin/gateways/{gateway_id}", tags=["gateways"])
"""The routes of one gateway (its id or slug in the path)."""
Svc = Annotated[Services, Depends(services)]
Provider = ProviderId


async def gateway_login(request: Request) -> console.ConsoleLogin:
    """The caller of a gateway route: the operator key, or a console login.

    Returns:
        The login (the operator key stands for a deployment owner).

    Raises:
        Unauthorized: Another key (an application's keys never manage gateways), or no login.
    """
    svc = services(request)
    token = bearer(request.headers.get("authorization"))
    if token:
        if console.is_operator_key(token, svc.settings.operator_key):
            return console.ConsoleLogin("op", None, 0)
        raise Unauthorized(
            "Gateways are managed with the operator key or a console login.", code="operator_key"
        )
    return await console_login(request)


Login = Annotated[console.ConsoleLogin, Depends(gateway_login)]


def deployment_owner(login: Login) -> console.ConsoleLogin:
    """A deployment owner (who creates gateways), checked before the body is read.

    Returns:
        The login.

    Raises:
        Forbidden: Another role.
    """
    if not login.deployment_owner:
        raise Forbidden("Only the deployment's owners create gateways.", code="role")
    return login


Owner = Annotated[console.ConsoleLogin, Depends(deployment_owner)]


@dataclass(frozen=True)
class Access:
    """A gateway and the caller's role on it."""

    gateway: m.Application
    login: console.ConsoleLogin
    role: str


async def gateway_access(gateway_id: str, request: Request, login: Login) -> Access:
    """The gateway a route names (by id or slug), if the caller has a role that allows the route.

    Returns:
        The access.

    Raises:
        NotFound: No such gateway, or one the caller may not see.
    """
    svc = services(request)
    gw = await svc.store.applications.one(gateway_id, GATEWAY)
    role = login.role_for(gw) if gw is not None else None
    if gw is None or role is None:
        raise NotFound("Unknown gateway.", code="unknown_gateway")
    authorize(request, role, svc.settings.base_path)
    return Access(gw, login, role)


Gw = Annotated[Access, Depends(gateway_access)]


def gateway_view(gw: m.Application, role: str | None = None, people: int | None = None) -> dict:
    """A gateway as the API shows it.

    Returns:
        id, slug, name, status, providers, blockedTools, allowedModels, tokensPerDay,
        tokensPerMonth, toolRules, desktop, mcpServers (whether computers say which ones their
        tools have), blockAis (the AI services blocked on the computers with Evokai Desktop),
        data (what it shares with people's AI apps), createdAt, and the caller's role and the
        count of active people when known.
    """
    g = gw.gateway or {}
    out: dict[str, Any] = {
        "id": gw.id,
        "slug": gw.slug,
        "name": gw.name,
        "description": gw.description or "",
        "status": gw.status,
        "providers": list(g.get("providers") or []),
        "blockedTools": list(g.get("blocked_tools") or []),
        "allowedModels": list(gw.allowed_models or []),
        "tokensPerDay": g.get("tokens_per_day"),
        "tokensPerMonth": g.get("tokens_per_month"),
        "toolRules": g.get("tool_rules") or {},
        "desktop": rules.of_desktops(g).model_dump(),
        "mcpServers": mcp_servers.of(g).inventory,
        "peopleDecide": list(force.allowed(g)),
        "blockAis": ai_services.of(g.get(ai_services.SETTING)).stored(),
        "data": g.get(rules.SHARED) or {},
        "createdAt": gw.created_at.isoformat(),
    }
    if role is not None:
        out["role"] = role
    if people is not None:
        out["people"] = people
    return out


async def _people(svc: Services, gateway_id: str) -> list[m.ApiKey]:
    return [k for k in await svc.store.applications.keys(gateway_id) if k.kind == GATEWAY_KIND]


@router.get("")
async def list_gateways(svc: Svc, login: Login) -> dict[str, Any]:
    """The gateways the caller can see.

    Returns:
        items (with the caller's role and the count of active people), whether the caller may
        create gateways (a deployment owner), and the providers a gateway may enable in this
        build.
    """
    items = []
    for gw in await svc.store.applications.all(kind=GATEWAY):
        role = login.role_for(gw)
        if role is None:
            continue
        people = sum(1 for k in await _people(svc, gw.id) if k.revoked_at is None)
        items.append(gateway_view(gw, role, people))
    return {
        "items": items,
        "canCreate": login.deployment_owner,
        "providers": list(get_args(Provider)),
    }


class NewGateway(BaseModel):
    """A new gateway."""

    model_config = ConfigDict(extra="forbid")
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,40}$")
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=MAX_DESCRIPTION + 200)
    """What the gateway is for (who uses it), plain text."""
    providers: list[Provider] = Field(min_length=1)
    """The providers its people may reach: ``anthropic`` (Claude Code), ``openai`` (Codex),
    ``github`` (GitHub Copilot, through the gateway proxy only)."""
    allowed_models: list[str] = Field(default_factory=list, max_length=50)
    """Model names or globs (``claude-*``); none: every model of the enabled providers."""


@router.post("", status_code=201)
async def create_gateway(
    body: NewGateway, svc: Svc, login: Owner, request: Request
) -> dict[str, Any]:
    """Create a gateway (deployment owners). It starts with a policy fit for coding tools.

    Returns:
        The gateway.

    Raises:
        Conflict: The slug is taken (by a gateway or an application).
    """
    if await svc.store.applications.by_slug(body.slug, kind=None):
        raise Conflict("A gateway or an application with this slug exists.", code="slug_taken")
    gw = await svc.store.applications.create(
        body.slug,
        body.name,
        by=login.actor,
        kind=GATEWAY,
        description=clean_description(body.description),
        gateway={"providers": sorted(set(body.providers))},
        allowed_models=body.allowed_models,
        security=initial_policy(),
    )
    await audit.record(
        request,
        login,
        "gateway.create",
        application_id=gw.id,
        target=gw.slug,
        after=body.model_dump(),
    )
    return gateway_view(gw, "owner", 0)


@one.get("")
async def get_gateway(svc: Svc, a: Gw) -> dict[str, Any]:
    """A gateway.

    Returns:
        The gateway, with its data protection profile.
    """
    people = sum(1 for k in await _people(svc, a.gateway.id) if k.revoked_at is None)
    return {
        **gateway_view(a.gateway, a.role, people),
        "rules": rules.full(svc.guard.policy(a.gateway)),
        "dataProtection": a.gateway.data_protection,
    }


class GatewayChange(BaseModel):
    """A change of a gateway (unset fields stay as they are)."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    """The gateway's name, as people read it; its slug stays (``gateway.rename`` in the audit
    log)."""
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION + 200)
    """What the gateway is for, plain text; "" removes it."""
    status: Literal["active", "disabled"] | None = None
    """``disabled``: every person's requests are refused (401) until it is active again."""
    providers: list[Provider] | None = Field(default=None, min_length=1)
    blocked_tools: list[ToolId] | None = None
    """Tools refused even though their provider is enabled (``chatgpt``, not ``codex``)."""
    allowed_models: list[str] | None = Field(default=None, max_length=50)
    tokens_per_day: int | None = Field(default=None, ge=0)
    """Input and output tokens per person per day (UTC); 0 removes the cap."""
    tokens_per_month: int | None = Field(default=None, ge=0)
    """Input and output tokens per person per calendar month (UTC); 0 removes the cap."""
    tool_rules: dict[ToolId, rules.Rules] | None = None
    """What holds for one tool, over the gateway's policy (``evokai.gateway.rules``)."""
    desktop: rules.DesktopRules | None = None
    """What the gateway decides for the computers with Evokai Desktop that join it."""
    people_decide: list[ControlId] | None = None
    """The controls whose stopped messages the person may send anyway, after they are asked
    (``evokai.gateway.force``). Each time is recorded, without the value."""
    block_ais: ai_services.AiBlocks | None = None
    """The AI services blocked on the computers with Evokai Desktop that join the gateway
    (``GET /v1/admin/ai-services`` lists them); those of its providers only by name."""
    data: sharing.Sharing | None = None
    """What the gateway shares with people's own AI apps, whole (``evokai.data_door``): only from
    applications the caller owns."""
    security: SecurityPolicy | None = None
    """A new security policy (a new version of the gateway's policy, after its tests)."""
    data_protection: dict[str, Any] | None = None
    """A new data protection profile (``{}`` removes it)."""
    note: str | None = Field(default=None, max_length=500)
    """Kept with the new policy version."""
    force: bool = False
    """Save the policy even when its tests fail."""


@one.patch("")
async def patch_gateway(body: GatewayChange, svc: Svc, a: Gw, request: Request) -> dict[str, Any]:
    """Change a gateway (owners): its settings, and its policy as a new version.

    Returns:
        The gateway.

    Raises:
        BadRequest: An invalid data protection profile.
    """
    gw = a.gateway
    before = gateway_view(gw)
    fields: dict[str, Any] = {}
    settings = dict(gw.gateway or {})
    if body.name is not None:
        fields["name"] = check_name("gateway", body.name)
    if body.description is not None:
        fields["description"] = clean_description(body.description)
    if body.status is not None:
        fields["status"] = body.status
    if body.allowed_models is not None:
        fields["allowed_models"] = body.allowed_models
    if body.providers is not None:
        settings["providers"] = sorted(set(body.providers))
    if body.blocked_tools is not None:
        settings["blocked_tools"] = sorted(set(body.blocked_tools))
    if body.tool_rules is not None:
        settings["tool_rules"] = {
            tool: kept for tool, r in sorted(body.tool_rules.items()) if (kept := r.stored())
        }
    if body.desktop is not None:
        settings["desktop"] = body.desktop.model_dump()
    if body.people_decide is not None:
        settings[force.SETTING] = [c for c in force.CONTROLS if c in body.people_decide]
    if body.block_ais is not None:
        settings[ai_services.SETTING] = ai_services.checked(body.block_ais)
    if body.data is not None:
        settings[rules.SHARED] = await sharing.saved(svc, a.login, settings, body.data)
    for name in ("tokens_per_day", "tokens_per_month"):
        value = getattr(body, name)
        if value is not None:
            settings[name] = value or None
    if settings != (gw.gateway or {}):
        fields["gateway"] = settings
    if fields:
        await svc.store.applications.update(gw.id, by=a.login.actor, **fields)
    parts = tuple(
        p
        for p, v in (("security", body.security), ("data_protection", body.data_protection))
        if v is not None
    )
    if parts:
        try:
            dp = (
                (DataProtection.from_stored(body.data_protection) if body.data_protection else None)
                if body.data_protection is not None
                else DataProtection.from_stored(gw.data_protection)
                if gw.data_protection
                else None
            )
        except ValueError as e:
            raise BadRequest(f"Invalid data protection profile: {e}", code="data_protection") from e
        content = policies.PolicyContent(
            security=body.security or (SecurityPolicy.model_validate(gw.security or {})),
            data_protection=dp,
        )
        await policies.save_application(
            svc, gw, content, by=a.login.actor, note=body.note, force=body.force, parts=parts
        )
    svc.gateway.forget(gw.id)
    request.app.state.data_door.changed()
    if body.status is not None and body.status != gw.status:
        await svc.auth.forget_cached_keys()
    fresh = await svc.store.applications.get(gw.id)
    after = gateway_view(fresh) if fresh else None
    if after is not None and after["name"] != before["name"]:
        await audit.record(
            request,
            a.login,
            "gateway.rename",
            application_id=gw.id,
            target=gw.slug,
            before={"name": before["name"]},
            after={"name": after["name"]},
        )
    await audit.record(
        request,
        a.login,
        "gateway.update",
        application_id=gw.id,
        target=gw.slug,
        before=before,
        after={**(after or {}), **({"policy": list(parts)} if parts else {})},
    )
    return {
        **gateway_view(fresh or gw, a.role),
        "rules": rules.full(svc.guard.policy(fresh or gw)),
    }


class McpChange(BaseModel):
    """A change of what the gateway decides about MCP servers (unset fields stay)."""

    model_config = ConfigDict(extra="forbid")
    inventory: bool | None = None
    """Whether joined computers say which MCP servers their AI tools have. Off, the list is
    deleted and every computer puts back what was blocked."""
    new: mcp_servers.Decision | None = None
    """What holds for a server nobody decided about."""
    rules: dict[mcp_servers.ServerKey, mcp_servers.Decision | None] = Field(
        default_factory=dict, max_length=mcp_servers.MAX_RULES
    )
    """Decisions to add or change; null: as for a new one."""


@one.patch("/mcp")
async def decide_mcp(body: McpChange, svc: Svc, a: Gw, request: Request) -> dict[str, Any]:
    """Decide about the MCP servers of the people's AI tools (owners).

    Returns:
        inventory, new, rules.

    Raises:
        BadRequest: Too many decisions.
    """
    settings = dict(a.gateway.gateway or {})
    before = mcp_servers.of(settings)
    decided = {k: v for k, v in {**before.rules, **body.rules}.items() if v is not None}
    if len(decided) > mcp_servers.MAX_RULES:
        raise BadRequest("Too many decisions.", code="too_many")
    after = mcp_servers.Decisions(
        inventory=before.inventory if body.inventory is None else body.inventory,
        new=body.new or before.new,
        rules=decided,
    )
    settings[mcp_servers.SETTING] = after.model_dump()
    await svc.store.applications.update(a.gateway.id, by=a.login.actor, gateway=settings)
    if not after.inventory:
        await svc.store.mcp_seen.clear(a.gateway.id)
    svc.gateway.forget(a.gateway.id)
    touched = {k: before.rules.get(k) for k in body.rules}
    await audit.record(
        request,
        a.login,
        "gateway.mcp",
        application_id=a.gateway.id,
        target=a.gateway.slug,
        before={"inventory": before.inventory, "new": before.new, "rules": touched},
        after={"inventory": after.inventory, "new": after.new, "rules": dict(body.rules)},
    )
    return after.model_dump()


@one.get("/people")
async def list_people(svc: Svc, a: Gw) -> dict[str, Any]:
    """The people of a gateway: one personal key each (never its secret).

    Returns:
        items: id, label, email, prefix, createdAt, lastUsedAt, revoked, rules (what holds for
        them alone), profiles (the names of those they have), hides (what their requests hide,
        tool by tool), computers (with Evokai Desktop; ``current``: whether each has the rules of
        now, None when it does not say).
    """
    computers = await svc.store.desktops.of(a.gateway.id)

    settings = a.gateway.gateway or {}

    def hides(person: GatewayPerson, tool: str) -> dict[str, Any]:
        said = rules.shown(rules.policy(svc.guard, a.gateway, person, tool))
        return {**said, "blocked": rules.blocked(settings, person, tool)}

    def of(k: m.ApiKey) -> list[dict[str, Any]]:
        mine = computers.get(k.id) if k.revoked_at is None else None
        if not mine:
            return []
        person = GatewayPerson.of(k)
        now = desktops.rules_for(svc, a.gateway, person)["revision"]
        # A version that does not say which rules it has: unknown, not late.
        return [
            {
                **{x: v for x, v in c.items() if x != "revision"},
                "current": c["revision"] == now if c["revision"] else None,
            }
            for c in mine
        ]

    return {
        "items": [
            {
                "id": k.id,
                "label": k.label,
                "email": k.email,
                "prefix": f"evk_gw_{k.prefix}",
                "createdAt": k.created_at.isoformat(),
                "lastUsedAt": k.last_used_at.isoformat() if k.last_used_at else None,
                "revoked": k.revoked_at is not None,
                "rules": rules.of_person(k.rules).stored(),
                "profiles": [p.name for p in profiles.mine(settings, GatewayPerson.of(k))],
                "hides": {tool: hides(GatewayPerson.of(k), tool) for tool in TOOLS},
                "computers": of(k),
            }
            for k in await _people(svc, a.gateway.id)
        ]
    }


class NewPerson(BaseModel):
    """A person of a gateway."""

    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=120)
    """Their name or e-mail, as usage and events show it."""
    email: str | None = Field(default=None, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    """Their work e-mail: the gateway proxy recognises the person's apps by it (one live key per
    e-mail across every gateway)."""


@one.post("/people", status_code=201)
async def add_person(body: NewPerson, svc: Svc, a: Gw, request: Request) -> dict[str, Any]:
    """Give a person their personal gateway key (operators). The key is shown only now.

    What an owner set for a person goes with them: a new key at the same address has the rules
    and the profiles of their last one. Where owners set rules for single people, a key without an
    address could be anybody's, so an owner makes it. An e-mail (or a label that is one) that has
    a live key already, on this gateway or another, is refused (409, ``email_taken``).

    Returns:
        id, label, email, key.

    Raises:
        BadRequest: An operator gives no address on a gateway with rules for single people.
    """
    email = body.email.strip().lower() if body.email else None
    address = provisioning.address_of(body.label, email)
    await provisioning.free(svc, address)
    await provisioning.may_join(svc, address)
    if address is None and a.role != "owner" and await _rules_people(svc, a.gateway):
        raise BadRequest(
            "This gateway has rules for single people: give this person's work e-mail.",
            code="email_needed",
        )
    last = await _last_key(svc, a.gateway.id, address) if address else None
    key = generate_gateway_key()
    key_id = await svc.store.applications.add_key(
        a.gateway.id,
        key.kind,
        key.prefix,
        key.secret_hash,
        body.label.strip(),
        email,
        author=made_keys.author_of(a.login),
    )
    await provisioning.still_free(svc, key_id, address)
    if last is not None:
        await _same_rules(svc, a, last, key_id)
    await audit.record(
        request,
        a.login,
        "gateway.key_create",
        application_id=a.gateway.id,
        target=f"evk_gw_{key.prefix}",
        after={"label": body.label.strip(), **({"email": email} if email else {})},
    )
    if address:
        await provisioning.joined(svc, key_id, address)
    return {"id": key_id, "label": body.label.strip(), "email": email, "key": key.value}


async def _rules_people(svc: Services, gw: m.Application) -> bool:
    """Whether owners set something for single people of a gateway.

    Returns:
        True with rules of a person's own, or a profile given by hand.
    """
    if any(p.people for p in profiles.of(gw.gateway)):
        return True
    return any(k.rules for k in await _people(svc, gw.id))


async def _last_key(svc: Services, gateway_id: str, address: str) -> m.ApiKey | None:
    """The key a person had here last.

    Returns:
        It, or None when they had none.
    """
    found = await svc.store.applications.gateway_keys_at(address, gateway_id=gateway_id, live=False)
    return found[-1] if found else None


async def _same_rules(svc: Services, a: Access, last: m.ApiKey, key_id: str) -> None:
    """Give a person's new key what an owner set for their last one."""
    if last.rules:
        await svc.store.applications.rule_key(key_id, last.rules)
    gw = await svc.store.applications.get(a.gateway.id) or a.gateway
    if any(last.id in p.people for p in profiles.of(gw.gateway)):
        settings = dict(gw.gateway or {})
        settings[profiles.SETTING] = [
            {**r, "people": [*r["people"], key_id]}
            if isinstance(r, dict) and last.id in (r.get("people") or [])
            else r
            for r in settings[profiles.SETTING]
        ]
        await svc.store.applications.update(gw.id, by=a.login.actor, gateway=settings)
        svc.gateway.forget(gw.id)
    await svc.auth.forget_cached_keys()


async def _other_profiles(svc: Services, gw: m.Application, key: m.ApiKey, address: str) -> bool:
    """Whether the company's directory would give a key other profiles at another address.

    Returns:
        True when it would.
    """
    row = await svc.store.directory.known((), address, svc.keyring.hash_key)
    if row is None or row.id == key.directory_id:
        return False
    who = GatewayPerson.of(key)
    groups = await provisioning.groups_for(svc, gw, row.id)
    now = [p.id for p in profiles.mine(gw.gateway, who)]
    return now != [p.id for p in profiles.mine(gw.gateway, replace(who, groups=tuple(groups)))]


class PersonChange(BaseModel):
    """A change of a person (unset fields stay as they are)."""

    model_config = ConfigDict(extra="forbid")
    label: str | None = Field(default=None, min_length=1, max_length=120)
    email: str | None = Field(
        default=None, max_length=254, pattern=r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )
    """Their work e-mail; an empty string removes it."""
    rules: rules_.PersonRules | None = None
    """What holds for them alone, whole (``{}``: nothing, the gateway's rules)."""


@one.patch("/people/{key_id}")
async def change_person(
    key_id: str, body: PersonChange, svc: Svc, a: Gw, request: Request
) -> dict[str, Any]:
    """Change a person's name, work e-mail or rules; their key stays the same.

    Operators change the name and the e-mail, owners the rules (a part of the policy), and an
    address that would give the key other profiles (``role``). Refused with 409: an e-mail (or a
    label that is one) with another live key, on this gateway or another (``email_taken``), and one
    the company's directory does not know on the key of somebody it knows (``other_person``).

    Returns:
        id, label, email, rules.

    Raises:
        NotFound: Unknown or revoked key.
        Forbidden: An operator changing the rules, or the profiles by the address.
    """
    if body.rules is not None and a.role != "owner":
        raise Forbidden("Only the gateway's owners change its rules.", code="role")
    row = await svc.store.applications.key(key_id)
    if (
        row is None
        or row.kind != GATEWAY_KIND
        or row.application_id != a.gateway.id
        or row.revoked_at is not None
    ):
        raise NotFound("Unknown key.", code="unknown_key")
    label = body.label.strip() if body.label is not None else row.label
    email = row.email
    if body.email is not None:
        email = body.email.strip().lower() or None
    address = provisioning.address_of(label, email)
    moved = address != provisioning.address_of(row.label, row.email)
    if moved:
        await provisioning.free(svc, address, row.id)
        await provisioning.may_join(svc, address)
        await provisioning.may_move(svc, row, address)
        if address and a.role != "owner" and await _other_profiles(svc, a.gateway, row, address):
            raise Forbidden(
                "With this e-mail the key would get other profiles: only the gateway's owners "
                "change them.",
                code="role",
            )
    await svc.store.applications.update_key(row.id, label=label, email=email)
    if moved and address:  # without an address they stay who they were: their leaving still counts
        await provisioning.joined(svc, row.id, address)
    before, after = rules.of_person(row.rules).stored(), None
    if body.rules is not None:
        after = body.rules.stored()
        await svc.store.applications.rule_key(row.id, after or None)
    await svc.auth.forget_cached_keys()
    await audit.record(
        request,
        a.login,
        "gateway.key_update",
        application_id=a.gateway.id,
        target=f"evk_gw_{row.prefix}",
        before={
            "label": row.label,
            "email": row.email,
            **({"rules": before} if after is not None else {}),
        },
        after={
            "label": label,
            "email": email,
            **({"rules": after} if after is not None else {}),
        },
    )
    return {
        "id": row.id,
        "label": label,
        "email": email,
        "rules": before if after is None else after,
    }


@one.delete("/people/{key_id}")
async def revoke_person(key_id: str, svc: Svc, a: Gw, request: Request) -> dict[str, bool]:
    """Revoke a person's gateway key (operators): their requests are refused at once.

    Returns:
        ok.

    Raises:
        NotFound: Unknown or already revoked.
    """
    row = await svc.store.applications.key(key_id)
    if row is None or row.kind != GATEWAY_KIND or row.application_id != a.gateway.id:
        raise NotFound("Unknown key.", code="unknown_key")
    if not await ending.revoke(svc, row):
        raise NotFound("Unknown key.", code="unknown_key")
    await audit.record(
        request,
        a.login,
        "gateway.key_revoke",
        application_id=a.gateway.id,
        target=f"evk_gw_{row.prefix}",
        before={"label": row.label},
    )
    return {"ok": True}


@one.get("/usage")
async def gateway_usage(
    svc: Svc, a: Gw, days: Annotated[int, Query(ge=1, le=400)] = 30
) -> dict[str, Any]:
    """Tokens through a gateway, per person and per model, and its latest requests.

    Never an amount: the traffic is people's own subscriptions. Requests hold no content.

    Returns:
        days, people, models, outcomes, recent (timings, sizes, outcome per request).
    """
    since = utcnow() - timedelta(days=days)
    usage = await svc.store.gateway.usage(a.gateway.id, since)
    recent = [
        {
            "at": r.created_at.isoformat(),
            "person": r.person,
            "provider": r.provider,
            "tool": tool_of(r.provider, r.surface),
            "model": r.model,
            "outcome": r.outcome,
            "control": r.control,
            "status": r.status,
            "inputTokens": r.input_tokens,
            "outputTokens": r.output_tokens,
            "requestBytes": r.request_bytes,
            "firstByteMs": r.first_byte_ms,
            "durationMs": r.duration_ms,
        }
        for r in await svc.store.gateway.recent(a.gateway.id)
    ]
    return {"days": days, **usage, "recent": recent}


class PersonRequest(BaseModel):
    """A data protection request about one person of a gateway: their key, their e-mail, or both.

    In the body, never in the address, so it stays out of access logs.
    """

    model_config = ConfigDict(extra="forbid")
    key_id: str | None = Field(default=None, min_length=1, max_length=36)
    """One of the person's keys on the gateway (revoked or not), as the People page lists it."""
    email: str | None = Field(default=None, min_length=3, max_length=254)
    """Their work e-mail: their keys on the gateway with that e-mail (or that label), requests and
    events of the account when the proxy let it through unidentified, and its proxy identity
    bindings."""


async def _person(svc: Services, a: Access, body: PersonRequest) -> gateway_privacy.Person:
    """The person a request names (400 ``person_missing``, 404 ``unknown_key``).

    Returns:
        The person.

    Raises:
        BadRequest: Neither key_id nor email.
        NotFound: An unknown key and no e-mail.
    """
    if not body.key_id and not body.email:
        raise BadRequest("Name the person by key_id or email.", code="person_missing")
    p = await gateway_privacy.find(
        svc.db,
        a.gateway.id,
        key_id=body.key_id,
        email=body.email,
        deployment=a.login.deployment_owner,
    )
    if not p.found:
        raise NotFound("Unknown key.", code="unknown_key")
    ids = svc.approvals.identities
    p.totals = {
        *(ids.of_person(None, k) for k in p.key_ids),
        *(ids.of_person(email, "") for email in (p.emails if p.whole else ())),
    }
    return p


def _person_target(svc: Services, a: Access, body: PersonRequest) -> str:
    """The person as the audit log names it: a keyed hash, never the key id or the e-mail.

    Returns:
        ``subject:<hash>``.
    """
    who = (body.email or "").strip().lower() or str(body.key_id)
    return f"subject:{privacy.subject_key(svc.keyring.hash_key, a.gateway.id, who)[:16]}"


@one.post("/privacy/export")
async def export_person(body: PersonRequest, svc: Svc, a: Gw, request: Request) -> dict[str, Any]:
    """Everything the gateway keeps about one person (right of access), as JSON (operators).

    Their keys (never the secret), request rows (no content), the gateway's security events that
    name them and the proxy's identity bindings of their e-mail (a deployment owner reaches those
    of any e-mail; a gateway's operators, those of their own people). Audited as
    ``privacy.export`` with a keyed hash of the person.

    Returns:
        gateway, people, requests, securityEvents, proxyIdentities.
    """
    p = await _person(svc, a, body)
    data = await gateway_privacy.export_person(svc.db, a.gateway, p)
    await audit.record(
        request,
        a.login,
        "privacy.export",
        application_id=a.gateway.id,
        target=_person_target(svc, a, body),
    )
    return data


@one.post("/privacy/erase")
async def erase_person(body: PersonRequest, svc: Svc, a: Gw, request: Request) -> dict[str, Any]:
    """Erase one person from the gateway (right to erasure, operators). Idempotent.

    Their keys on the gateway are revoked (their requests are refused at once) and lose their
    label and e-mail; their request rows keep tokens, model and outcome under a random
    ``erased:`` pseudonym; the gateway's security events lose the person; the proxy's identity
    bindings of their e-mail are deleted. Audited as ``privacy.erase`` with a keyed hash of the
    person and the counts.

    Returns:
        ok, and how many rows of each kind were revoked, de-identified or deleted.
    """
    p = await _person(svc, a, body)
    counts = await gateway_privacy.erase_person(svc.db, a.gateway, p)
    if counts["people"]:
        await svc.auth.forget_cached_keys()
    svc.gateway.forget(a.gateway.id)
    await audit.record(
        request,
        a.login,
        "privacy.erase",
        application_id=a.gateway.id,
        target=_person_target(svc, a, body),
        after=counts,
    )
    return {"ok": True, **counts}
