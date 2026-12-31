"""The keys console users made (deployment owners): they outlive who made them.

| Method | Path | Notes |
|---|---|---|
| GET | ``/v1/console/keys-made`` | how many each console user made that still work |
| GET | ``/v1/console/users/{id}/keys`` | those of one of them |
| DELETE | ``/v1/console/users/{id}/keys/{key_id}`` | revoke one |

Never a secret: a key's public prefix only.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from evokai import audit
from evokai.api.console_routes import deployment_actor
from evokai.api.deps import operator, services
from evokai.core.errors import NotFound
from evokai.identity import made_keys
from evokai.services import Services

router = APIRouter(prefix="/v1/console", tags=["console"], dependencies=[Depends(operator)])
Svc = Annotated[Services, Depends(services)]


async def _made(svc: Services, user_id: str) -> made_keys.Made:
    if await svc.store.console_users.get(user_id) is None:
        raise NotFound()
    return (await made_keys.of(svc.store, [user_id]))[user_id]


@router.get("/keys-made")
async def keys_made(svc: Svc) -> dict[str, Any]:
    """How many keys the console users made that still work.

    Returns:
        users (console user id to how many keys of applications, only who made some) and unknown
        (how many live keys nobody knows the author of).
    """
    users = [u.id for u in await svc.store.console_users.all()]
    made = await made_keys.of(svc.store, users)
    return {
        "users": {u: len(x.keys) for u, x in made.items() if x.keys},
        "unknown": await made_keys.unknown(svc.store),
    }


@router.get("/users/{user_id}/keys")
async def users_keys(user_id: str, svc: Svc) -> dict[str, Any]:
    """The keys of applications a console user made that still work.

    Returns:
        items (id, application, kind, prefix, label, description, createdAt, lastUsedAt) and
        gateway (how many people's personal gateway keys they made).
    """
    made = await _made(svc, user_id)
    names: dict[str, str] = {}
    for app_id in {k.application_id for k in made.keys}:
        app = await svc.store.applications.get(app_id)
        names[app_id] = app.name if app is not None else ""
    return {
        "items": [
            {
                "id": k.id,
                "application": names[k.application_id],
                "kind": k.kind,
                "prefix": k.prefix,
                "label": k.label,
                "description": k.description or "",
                "createdAt": k.created_at.isoformat(),
                "lastUsedAt": k.last_used_at.isoformat() if k.last_used_at else None,
            }
            for k in made.keys
        ],
        "gateway": made.gateway,
    }


@router.delete("/users/{user_id}/keys/{key_id}")
async def revoke_made_key(user_id: str, key_id: str, svc: Svc, request: Request) -> dict[str, bool]:
    """Revoke a key a console user made: what uses it is refused at once.

    Returns:
        ok.

    Raises:
        NotFound: No live key of an application they made.
    """
    made = await _made(svc, user_id)
    key = next((k for k in made.keys if k.id == key_id), None)
    if key is None or not await svc.store.applications.revoke_key(key.application_id, key.id):
        raise NotFound("Unknown key.", code="unknown_key")
    await svc.auth.forget_cached_keys()
    await audit.record(
        request,
        deployment_actor(request, svc),
        "key.revoke",
        application_id=key.application_id,
        target=key.prefix,
        after={"madeBy": user_id},
    )
    return {"ok": True}
