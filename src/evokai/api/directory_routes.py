"""The company's directory in the console: its tokens and the people it provisions (owners).

The directory itself speaks to ``evokai.api.scim_routes``. See ``docs/configuration.md``.
"""

from __future__ import annotations

import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit
from evokai.api.console_routes import deployment_actor
from evokai.api.deps import operator, services
from evokai.api.scim_routes import base_url, seen_key
from evokai.core.errors import Conflict, NotFound
from evokai.core.security import generate_scim_token
from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.identity import provisioning
from evokai.identity.directory_store import user_of
from evokai.services import Services

router = APIRouter(
    prefix="/v1/console/directory", tags=["console"], dependencies=[Depends(operator)]
)
Svc = Annotated[Services, Depends(services)]
MAX_TOKENS = 5
PAGE = 50


async def _save(request: Request, svc: Services, new: provisioning.Setup) -> None:
    by = deployment_actor(request, svc).actor
    await svc.store.console_settings.put(provisioning.SETTING, new.model_dump(mode="json"), by)


def _live(setup: provisioning.Setup) -> list[provisioning.Token]:
    return [t for t in setup.tokens if t.ends_at is None or t.ends_at > time.time()]


@router.get("")
async def read(request: Request, svc: Svc) -> dict[str, Any]:
    """How the company's directory is connected.

    Returns:
        url (what the directory is given), tokens (never a secret: id, prefix, groups, by,
        createdAt, endsAt, lastUsedAt), only (only its people may sign in), people, inactive and
        groups (how many), kept (who was deactivated but is the last way into the console), and
        unlinked (console users of single sign-on the directory does not know).
    """
    setup = await provisioning.setup(svc.store)
    tokens = []
    for t in _live(setup):
        used = await svc.shared.get(seen_key(t.id))
        tokens.append({
            "id": t.id,
            "prefix": f"evk_scim_{t.prefix}",
            "groups": t.groups,
            "by": t.by,
            "createdAt": t.created_at,
            "endsAt": t.ends_at,
            "lastUsedAt": int(used) if used else None,
        })
    users = await svc.store.console_users.all()
    return {
        "url": base_url(request, svc),
        "tokens": tokens,
        "only": setup.only,
        **await svc.store.directory.counts(),
        "kept": [_named(r) for r in await svc.store.directory.kept()],
        "unlinked": sum(1 for u in users if u.directory_id is None and not u.disabled),
    }


def _named(row: m.DirectoryUser) -> dict[str, Any]:
    if row.deleted_at is not None:
        return {"id": row.id, "name": "", "userName": ""}
    return {"id": row.id, "name": user_of(row).name(), "userName": user_of(row).user_name}


class DirectoryToken(BaseModel):
    """A token for the directory."""

    model_config = ConfigDict(extra="forbid")
    groups: bool = True
    """It provisions groups too, not only people."""
    keep_hours: int = Field(default=0, ge=0, le=72)
    """How long the tokens of now go on working (0: they end at once)."""


@router.post("/tokens", status_code=201)
async def create_token(body: DirectoryToken, request: Request, svc: Svc) -> dict[str, Any]:
    """Make a token, or replace the one there is. It is shown only now.

    Returns:
        token, and ``read`` as ``GET``.

    Raises:
        Conflict: Too many are still working.
    """
    setup = await provisioning.setup(svc.store)
    until = time.time() + body.keep_hours * 3600
    kept = _live(setup) if body.keep_hours else []
    if len(kept) >= MAX_TOKENS:
        raise Conflict("Too many tokens are still working: end one first.", code="too_many")
    for t in kept:
        t.ends_at = min(t.ends_at or until, until)
    key = generate_scim_token()
    new = provisioning.Token(
        id=new_id(),
        prefix=key.prefix,
        hash=key.secret_hash,
        groups=body.groups,
        by=deployment_actor(request, svc).actor,
        created_at=utcnow().isoformat(),
    )
    await _save(request, svc, setup.model_copy(update={"tokens": [*kept, new]}))
    await audit.record(
        request,
        deployment_actor(request, svc),
        "directory.token_create",
        target=f"evk_scim_{key.prefix}",
        after={"groups": body.groups, "keepHours": body.keep_hours},
    )
    return {"token": key.value, "read": await read(request, svc)}


@router.delete("/tokens/{token_id}")
async def end_token(token_id: str, request: Request, svc: Svc) -> dict[str, Any]:
    """End a token at once. The people it provisioned stay as they are.

    Returns:
        As ``GET``.

    Raises:
        NotFound: Unknown token.
    """
    setup = await provisioning.setup(svc.store)
    gone = next((t for t in setup.tokens if t.id == token_id), None)
    if gone is None:
        raise NotFound("Unknown token.", code="unknown_token")
    left = [t for t in _live(setup) if t.id != token_id]
    await _save(request, svc, setup.model_copy(update={"tokens": left}))
    await audit.record(
        request,
        deployment_actor(request, svc),
        "directory.token_end",
        target=f"evk_scim_{gone.prefix}",
    )
    return await read(request, svc)


class DirectoryChange(BaseModel):
    """Who may sign in."""

    model_config = ConfigDict(extra="forbid")
    only: bool
    """Only people of the directory may sign in with single sign-on."""


@router.patch("")
async def change(body: DirectoryChange, request: Request, svc: Svc) -> dict[str, Any]:
    """Let only the directory's people sign in, or everybody the sign-in provider lets in.

    It holds from the next sign-in. The last deployment owner of a deployment without an operator
    key gets in either way.

    Returns:
        As ``GET``.

    Raises:
        Conflict: The directory has nobody yet: nobody could sign in.
    """
    setup = await provisioning.setup(svc.store)
    if body.only and not (await svc.store.directory.counts())["people"]:
        raise Conflict("The directory has not provisioned anybody yet.", code="nobody")
    await _save(request, svc, setup.model_copy(update={"only": body.only}))
    await audit.record(
        request,
        deployment_actor(request, svc),
        "directory.only",
        before={"only": setup.only},
        after={"only": body.only},
    )
    return await read(request, svc)


@router.get("/people")
async def people(
    svc: Svc,
    q: Annotated[str, Query(max_length=200)] = "",
    inactive: bool = False,
    start: Annotated[int, Query(ge=1)] = 1,
) -> dict[str, Any]:
    """The people the directory provisioned, fifty at a time.

    Returns:
        items (id, name, userName, email, active, kept, groups, console: whether they are a known
        console user, gateways: how many gateway keys they have) and total.
    """
    rows, total = await svc.store.directory.search(q, inactive=inactive, first=start, count=PAGE)
    console = {u.directory_id for u in await svc.store.console_users.all()}
    items = []
    for r in rows:
        u = user_of(r)
        items.append({
            "id": r.id,
            "name": u.name(),
            "userName": u.user_name,
            "email": u.email,
            "active": r.active,
            "kept": r.console_kept and not r.active,
            "groups": [g.name for g in await svc.store.directory.groups_of(r.id)],
            "console": r.id in console,
            "gateways": len(await svc.store.directory.keys_of(r.id)),
        })
    return {"items": items, "total": total}


@router.delete("")
async def forget(request: Request, svc: Svc) -> dict[str, Any]:
    """Forget the directory: its people and groups, and the refusals that come from it.

    Who it deactivated may sign in again, if the sign-in provider lets them; revoked gateway keys
    stay revoked. The tokens must be ended first, or it would come back.

    Returns:
        As ``GET``.

    Raises:
        Conflict: A token still works.
    """
    setup = await provisioning.setup(svc.store)
    if _live(setup):
        raise Conflict("End the directory's tokens first.", code="tokens")
    before = await svc.store.directory.counts()
    await svc.store.directory.forget()
    await _save(request, svc, provisioning.Setup())
    await svc.auth.forget_cached_keys()
    await audit.record(request, deployment_actor(request, svc), "directory.forget", before=before)
    return await read(request, svc)
