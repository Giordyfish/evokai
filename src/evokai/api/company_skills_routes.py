"""The company's skills on a gateway (``/v1/admin/gateways/{gateway_id}/skills``).

Viewers read them; only owners publish, offer another version, choose who gets them or withdraw
them: a skill is instructions for an AI agent on people's computers. See ``docs/gateway.md``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit
from evokai.agents.skills import MAX_SKILL_FILES, SkillError
from evokai.api.gateway_admin_routes import Access, Gw, Svc, gateway_access
from evokai.core.errors import BadRequest, Conflict, NotFound
from evokai.core.security import GATEWAY_KIND
from evokai.db.engine import once_more_on_conflict
from evokai.gateway import rules, skills
from evokai.identity.models import GatewayPerson
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/gateways/{gateway_id}/skills", tags=["gateways"])


class SkillFiles(BaseModel):
    """A skill's files, ``SKILL.md`` among them."""

    model_config = ConfigDict(extra="forbid")
    files: list[skills.SkillFile] = Field(min_length=1, max_length=MAX_SKILL_FILES + 1)


class SkillPublish(SkillFiles):
    """A new version of a skill."""

    note: str = Field(default="", max_length=500)
    """What changed, for the other owners."""
    everyone: bool | None = None
    """Whether everyone gets it, else only who has it in their rules; null: as now (at first,
    only them)."""
    accept: bool = False
    """The owner looked at what the check found and publishes all the same (never a secret)."""


class SkillOffer(BaseModel):
    """A change of what is offered (unset fields stay)."""

    model_config = ConfigDict(extra="forbid")
    version: int | None = Field(default=None, ge=1)
    everyone: bool | None = None


class SkillInstall(BaseModel):
    """How the skills reach the computers."""

    model_config = ConfigDict(extra="forbid")
    install: skills.Install


def _checked(name: str, files: list[skills.SkillFile]) -> str:
    try:
        return skills.check(name, files)
    except SkillError as e:
        raise BadRequest(str(e), code="skill_limit") from None


async def _save(svc: Services, a: Access, catalogue: skills.Catalogue) -> None:
    settings = {**(a.gateway.gateway or {}), skills.SETTING: catalogue.model_dump()}
    await svc.store.applications.update(a.gateway.id, by=a.login.actor, gateway=settings)
    svc.gateway.forget(a.gateway.id)


def _offered(a: Access, name: str) -> tuple[skills.Catalogue, skills.Offered]:
    catalogue = skills.of(a.gateway.gateway)
    offered = catalogue.items.get(name)
    if offered is None:
        raise NotFound("Unknown skill.", code="unknown_skill")
    return catalogue, offered


@router.get("")
async def list_company_skills(svc: Svc, a: Gw) -> dict[str, Any]:
    """The company's skills.

    Returns:
        install (``ask`` or ``auto``) and items: name, description, version, sha256, everyone,
        people (whose rules name it), versions (version, sha256, note, findings, by, at).
    """
    catalogue = skills.of(a.gateway.gateway)
    versions = await svc.store.company_skills.versions(a.gateway.id)
    named: dict[str, list[str]] = {}
    for k in await svc.store.applications.keys(a.gateway.id):
        if k.kind == GATEWAY_KIND and k.revoked_at is None:
            for name in rules.own(a.gateway.gateway or {}, GatewayPerson.of(k)).skills or ():
                named.setdefault(name, []).append(k.label)
    return {
        "install": catalogue.install,
        "items": [
            {
                "name": name,
                **s.model_dump(),
                "people": sorted(named.get(name, [])),
                "versions": [{**v, "at": v["at"].isoformat()} for v in versions.get(name, [])],
            }
            for name, s in sorted(catalogue.items.items())
        ],
    }


@router.patch("")
async def install_company_skills(
    body: SkillInstall, svc: Svc, a: Gw, request: Request
) -> dict[str, str]:
    """Choose whether each person says yes or the computers install by themselves (owners).

    Returns:
        install.
    """
    catalogue = skills.of(a.gateway.gateway)
    before = catalogue.install
    await _save(svc, a, catalogue.model_copy(update={"install": body.install}))
    await audit.record(
        request,
        a.login,
        "gateway.skills_install",
        application_id=a.gateway.id,
        target=a.gateway.slug,
        before={"install": before},
        after={"install": body.install},
    )
    return {"install": body.install}


@router.post("/check", dependencies=[Depends(gateway_access)])
async def check_company_skill(body: SkillFiles) -> dict[str, Any]:
    """What the check finds in some files, before publishing them: nothing is kept.

    Returns:
        name, description, findings (path, kind, rules; never a secret's value), runs.
    """
    name = skills.name_of(body.files)
    return {
        "name": name,
        "description": _checked(name, body.files),
        "findings": skills.scan(body.files),
        "runs": skills.runs(body.files),
    }


@router.get("/{name}")
async def get_company_skill(
    name: str, svc: Svc, a: Gw, version: int | None = None
) -> dict[str, Any]:
    """The files of a version (the one offered now, when none is named).

    Returns:
        name, version, files, findings, runs.

    Raises:
        NotFound: Unknown skill or version.
    """
    _, offered = _offered(a, name)
    row = await svc.store.company_skills.one(a.gateway.id, name, version or offered.version)
    if row is None:
        raise NotFound("Unknown version.", code="unknown_version")
    files = [skills.SkillFile.model_validate(f) for f in row.files]
    return {
        "name": name,
        "version": row.version,
        "files": row.files,
        "findings": row.findings,
        "runs": skills.runs(files),
    }


@router.put("/{name}")
async def publish_company_skill(
    name: skills.SkillName, body: SkillPublish, svc: Svc, a: Gw, request: Request
) -> dict[str, Any]:
    """Publish a skill, or a new version of it (owners).

    Returns:
        name, version, sha256, changed (False when these files are offered already).

    Raises:
        BadRequest: It breaks a limit (``skill_limit``), holds a secret (``skill_secret``), or
            there are too many skills (``too_many``).
        Conflict: The check found something the owner has not accepted (``skill_findings``).
    """
    description = _checked(name, body.files)
    findings = skills.scan(body.files)
    if held := sorted({f["path"] for f in findings if f["kind"] == "secret"}):
        raise BadRequest(
            f"A password or an access key is in {', '.join(held)}.", code="skill_secret"
        )
    if findings and not body.accept:
        found = ", ".join(sorted({f["path"] for f in findings}))
        raise Conflict(f"To look at before publishing: {found}.", code="skill_findings")
    catalogue = skills.of(a.gateway.gateway)
    now = catalogue.items.get(name)
    if now is None and len(catalogue.items) >= skills.MAX_SKILLS:
        raise BadRequest("Too many skills.", code="too_many")
    everyone = body.everyone if body.everyone is not None else bool(now and now.everyone)
    sha = skills.digest(body.files)
    changed = now is None or now.sha256 != sha
    version = now.version if now else 0
    if changed:
        version = await once_more_on_conflict(  # two publish it at once: two versions
            lambda: svc.store.company_skills.add(
                a.gateway.id,
                name,
                body.files,
                by=a.login.actor,
                description=description,
                sha256=sha,
                note=body.note.strip(),
                findings=findings,
            )
        )
    after = skills.Offered(version=version, description=description, sha256=sha, everyone=everyone)
    await _save(svc, a, catalogue.model_copy(update={"items": {**catalogue.items, name: after}}))
    await audit.record(
        request,
        a.login,
        "gateway.skill_publish",
        application_id=a.gateway.id,
        target=name,
        before=now.model_dump() if now else None,
        after={**after.model_dump(), "findings": findings},
    )
    return {"name": name, "version": version, "sha256": sha, "changed": changed}


@router.patch("/{name}")
async def offer_company_skill(
    name: str, body: SkillOffer, svc: Svc, a: Gw, request: Request
) -> dict[str, Any]:
    """Offer another version of a skill, or to other people (owners).

    Returns:
        name, version, sha256, everyone.

    Raises:
        NotFound: Unknown skill or version.
    """
    catalogue, now = _offered(a, name)
    after = now
    if body.version is not None and body.version != now.version:
        row = await svc.store.company_skills.one(a.gateway.id, name, body.version)
        if row is None:
            raise NotFound("Unknown version.", code="unknown_version")
        after = now.model_copy(
            update={
                "version": row.version,
                "description": row.description,
                "sha256": row.sha256,
            }
        )
    if body.everyone is not None:
        after = after.model_copy(update={"everyone": body.everyone})
    await _save(svc, a, catalogue.model_copy(update={"items": {**catalogue.items, name: after}}))
    await audit.record(
        request,
        a.login,
        "gateway.skill_offer",
        application_id=a.gateway.id,
        target=name,
        before=now.model_dump(),
        after=after.model_dump(),
    )
    return {"name": name, **after.model_dump(exclude={"description"})}


@router.delete("/{name}")
async def withdraw_company_skill(name: str, svc: Svc, a: Gw, request: Request) -> dict[str, bool]:
    """Withdraw a skill and forget its versions (owners): the computers take it away.

    Returns:
        ok.
    """
    catalogue, now = _offered(a, name)
    left = {k: v for k, v in catalogue.items.items() if k != name}
    await _save(svc, a, catalogue.model_copy(update={"items": left}))
    await svc.store.company_skills.delete(a.gateway.id, name)
    await audit.record(
        request,
        a.login,
        "gateway.skill_withdraw",
        application_id=a.gateway.id,
        target=name,
        before=now.model_dump(),
    )
    return {"ok": True}
