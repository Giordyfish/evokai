"""SCIM 2.0: a company's directory provisions its people and groups (``/scim/v2``).

| Method | Path | Notes |
|---|---|---|
| GET, POST | ``/Users`` | filter, ``startIndex``, ``count``; create |
| GET, PUT, PATCH, DELETE | ``/Users/{id}`` | ``active: false`` and DELETE end every access |
| GET, POST | ``/Groups`` | filter, ``startIndex``, ``count``, ``excludedAttributes``; create |
| GET, PUT, PATCH, DELETE | ``/Groups/{id}`` | members added, removed, replaced |
| GET | ``/ServiceProviderConfig``, ``/ResourceTypes``, ``/Schemas`` | what is supported |

One token opens them (``evk_scim_...``), and nothing else: it is made in the console by a deployment
owner (``evokai.api.directory_routes``). Without one every call is refused. What a person or a group
is here is in ``evokai.identity.scim``; what follows from it in ``evokai.identity.provisioning``.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from evokai import audit
from evokai.api.deps import services
from evokai.core.security import parse_scim_token, secret_matches
from evokai.db import models as m
from evokai.identity import provisioning, scim
from evokai.identity.auth import bearer
from evokai.identity.directory_store import Moved, user_of
from evokai.identity.models import Directory
from evokai.identity.scim import ScimError
from evokai.services import Services

log = logging.getLogger("evokai.scim")

PATH = "/scim/v2"
PER_MINUTE = 3_000
"""Requests a token may make in a minute: a directory sends about 25 a second at its busiest."""
MAX_FAILED = 30
"""Wrong tokens an address may send in a minute."""
SEEN_SECONDS = 86_400 * 90
TRIES = 5
"""Times a change is made again when the person changed at the same moment."""

router = APIRouter(prefix=PATH, include_in_schema=False)
Answer = Callable[[Request, Services, Directory], Awaitable[Response] | Response]


def seen_key(token_id: str) -> str:
    """Where a token's last use is kept.

    Returns:
        The key in the shared state.
    """
    return f"scim:seen:{token_id}"


def route(method: str, path: str) -> Callable[[Answer], Answer]:
    """Serve a path: the token checked first, every refusal in SCIM's shape.

    Returns:
        The decorator.
    """

    def wrap(answer: Answer) -> Answer:
        async def handle(request: Request) -> Response:
            svc = services(request)
            try:
                said = answer(request, svc, await _caller(request, svc))
                return said if isinstance(said, Response) else await said
            except ScimError as e:
                return e.response()

        router.add_api_route(path, handle, methods=[method], name=getattr(answer, "__name__", path))
        return answer

    return wrap


def _busy() -> ScimError:
    wait = str(60 - int(time.time()) % 60)
    return ScimError(429, "Too many requests.", headers={"Retry-After": wait})


async def _caller(request: Request, svc: Services) -> Directory:
    """The directory behind a request.

    Returns:
        It.

    Raises:
        ScimError: No valid token.
        _busy: Too many requests, or too many wrong tokens from this address.
    """
    host = request.client.host if request.client else "?"
    failures = f"scim:failures:{hashlib.sha256(host.encode()).hexdigest()[:40]}"
    parsed = parse_scim_token(bearer(request.headers.get("authorization")) or "")
    if parsed is not None:
        prefix, secret = parsed
        for t in (await provisioning.setup(svc.store)).tokens:
            live = t.ends_at is None or t.ends_at > time.time()
            if t.prefix == prefix and secret_matches(secret, t.hash) and live:
                if not await svc.auth.count(f"scim:{t.id}", PER_MINUTE, 60):
                    raise _busy()
                await svc.shared.set(seen_key(t.id), str(int(time.time())), SEEN_SECONDS)
                return Directory(t.id, t.prefix, t.groups)
    # Only now: others behind the same address must not stop the directory with wrong tokens.
    if await svc.shared.count(failures) >= MAX_FAILED:
        raise _busy()
    await svc.shared.incr(failures, 60)
    raise ScimError(401, "A valid token is required.", headers={"WWW-Authenticate": "Bearer"})


async def _body(request: Request) -> Any:
    """The JSON of a request, whatever its content type says.

    Returns:
        It.

    Raises:
        ScimError: It is not JSON.
    """
    try:
        return json.loads(await request.body())
    except ValueError:
        raise ScimError(400, "The body must be JSON.", "invalidSyntax") from None


def _json(body: Any, status: int = 200, headers: dict[str, str] | None = None) -> Response:
    return JSONResponse(body, status, headers=headers, media_type=scim.MEDIA)


def base_url(request: Request, svc: Services) -> str:
    """The address a directory is given.

    Returns:
        ``https://.../scim/v2``.
    """
    if svc.settings.public_url:
        return svc.settings.public_url.rstrip("/") + PATH
    here = svc.settings.base_path.rstrip("/")
    return f"{request.url.scheme}://{request.url.netloc}{here}{PATH}"


def _utc(at: datetime) -> str:
    """A time with its offset, which SCIM asks for (SQLite returns naive times).

    Returns:
        It, in ISO form.
    """
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).isoformat()


def _meta(row: Any, kind: str, base: str) -> dict[str, Any]:
    return {
        "resourceType": kind,
        "created": _utc(row.created_at),
        "lastModified": _utc(row.updated_at),
        "location": f"{base}/{kind}s/{row.id}",
    }


def _shown(request: Request, resource: dict[str, Any]) -> dict[str, Any]:
    q = request.query_params
    return scim.shown(resource, q.get("attributes"), q.get("excludedAttributes"))


# People


def _person(row: m.DirectoryUser, base: str) -> dict[str, Any]:
    u = user_of(row)
    names = {"givenName": u.given_name, "familyName": u.family_name, "formatted": u.formatted}
    out: dict[str, Any] = {
        "schemas": [scim.USER],
        "id": row.id,
        "userName": u.user_name,
        "active": row.active,
        "meta": _meta(row, "User", base),
    }
    if u.external_id:
        out["externalId"] = u.external_id
    if u.display_name:
        out["displayName"] = u.display_name
    if any(names.values()):
        out["name"] = {k: v for k, v in names.items() if v}
    if u.email:
        out["emails"] = [{"value": u.email, "type": "work", "primary": True}]
    return out


async def _find(request: Request, svc: Services) -> m.DirectoryUser:
    row = await svc.store.directory.user(request.path_params["id"])
    if row is None:
        raise scim.not_found("User")
    return row


async def _note(request: Request, who: Directory, action: str, target: str, **after: Any) -> None:
    """Write what a directory did: which person or group by id, never a name or an e-mail."""
    await audit.record(request, who, f"directory.{action}", target=target, after=after)


async def _store(
    request: Request, svc: Services, who: Directory, said: scim.User, row: m.DirectoryUser | None
) -> m.DirectoryUser:
    """Keep a person, and make what they can do here follow.

    Returns:
        Them.
    """
    was = asdict(user_of(row)) if row is not None else {}
    now = await svc.store.directory.put(said, row)
    did = await provisioning.follow(svc, now)
    changed = sorted(k for k, v in asdict(said).items() if v != was.get(k))
    if row is None or changed or did.get("keysRevoked"):
        action = "user_create" if row is None else "user_update"
        if was.get("active") and not said.active:
            action = "user_deactivate"
        elif row is not None and not was["active"] and said.active:
            action = "user_activate"
        said_ = {"active": said.active, **({"fields": changed} if row is not None else {})}
        await _note(request, who, action, f"user:{now.id}", **said_, **did)
    return now


async def _again[T](do: Callable[[], Awaitable[T]]) -> T:
    """Do something to a person, and again from their state of now while others change them too.

    Returns:
        What it returned.

    Raises:
        ScimError: They go on changing: the directory tries again later.
    """
    for _ in range(TRIES):
        with contextlib.suppress(Moved):
            return await do()
    raise ScimError(503, "This person is being changed.", headers={"Retry-After": "1"})


async def _change(
    request: Request, svc: Services, who: Directory, make: Callable[[scim.User], scim.User]
) -> Response:
    """Change a person from what they are now.

    Returns:
        Them.
    """

    async def once() -> m.DirectoryUser:
        row = await _find(request, svc)
        return await _store(request, svc, who, make(user_of(row)), row)

    return _json(_person(await _again(once), base_url(request, svc)))


@route("GET", "/Users")
async def list_users(request: Request, svc: Services, _who: Directory) -> Response:
    """People, by a filter or all of them.

    Returns:
        A page.
    """
    q = request.query_params
    first, count = scim.page(q.get("startIndex"), q.get("count"))
    conditions = scim.parse(q["filter"]) if q.get("filter") else []
    rows, total = await svc.store.directory.users(conditions, first, count)
    base = base_url(request, svc)
    return _json(scim.listed([_shown(request, _person(r, base)) for r in rows], total, first))


@route("POST", "/Users")
async def create_user(request: Request, svc: Services, who: Directory) -> Response:
    """Somebody new.

    Returns:
        Them, with their id.
    """
    new = scim.user_of(await _body(request))
    row = await _again(lambda: _store(request, svc, who, new, None))
    said = _person(row, base_url(request, svc))
    return _json(said, 201, {"Location": said["meta"]["location"]})


@route("GET", "/Users/{id}")
async def read_user(request: Request, svc: Services, _who: Directory) -> Response:
    """A person.

    Returns:
        Them.
    """
    return _json(_shown(request, _person(await _find(request, svc), base_url(request, svc))))


@route("PUT", "/Users/{id}")
async def replace_user(request: Request, svc: Services, who: Directory) -> Response:
    """A person, whole.

    Returns:
        Them.
    """
    body = await _body(request)
    return await _change(request, svc, who, lambda was: scim.user_of(body, was))


@route("PATCH", "/Users/{id}")
async def patch_user(request: Request, svc: Services, who: Directory) -> Response:
    """Some attributes of a person.

    Returns:
        Them.
    """
    steps = scim.operations(await _body(request))
    return await _change(request, svc, who, lambda was: scim.patched(was, steps))


@route("DELETE", "/Users/{id}")
async def delete_user(request: Request, svc: Services, who: Directory) -> Response:
    """Delete a person: every access ends, and their names and e-mails are forgotten.

    Returns:
        Nothing (204).
    """

    async def once() -> tuple[str, dict[str, Any]]:
        row = await _find(request, svc)
        gone = await svc.store.directory.put(replace(user_of(row), active=False), row)
        did = await provisioning.follow(svc, gone)
        await svc.store.directory.bury(row.id, svc.keyring.hash_key)
        return row.id, did

    user_id, did = await _again(once)
    await _note(request, who, "user_delete", f"user:{user_id}", **did)
    return Response(status_code=204)


# Groups


def _may_group(who: Directory) -> None:
    if not who.groups:
        raise ScimError(403, "This token provisions people only, not groups.")


async def _group(
    request: Request, svc: Services, row: m.DirectoryGroup, *, whole: bool = True
) -> dict[str, Any]:
    """A group.

    Args:
        request: The request, which may leave the members out.
        svc: Services.
        row: The group.
        whole: Whatever the request asks for.

    Returns:
        The resource.
    """
    out: dict[str, Any] = {
        "schemas": [scim.GROUP],
        "id": row.id,
        "displayName": row.name,
        "meta": _meta(row, "Group", base_url(request, svc)),
    }
    if row.external_id:
        out["externalId"] = row.external_id
    out["members"] = []
    if not whole:
        out = _shown(request, out)
    if "members" in out:
        ids = await svc.store.directory.members(row.id)
        names = await svc.store.directory.names(ids)
        out["members"] = [{"value": i, "display": names[i]} for i in ids if i in names]
    return out


async def _find_group(request: Request, svc: Services) -> m.DirectoryGroup:
    row = await svc.store.directory.group(request.path_params["id"])
    if row is None:
        raise scim.not_found("Group")
    return row


async def _known(svc: Services, ids: list[str]) -> None:
    """Refuse a member the directory never provisioned.

    A group quietly short of somebody would leave them without the rules it brings.

    Raises:
        ScimError: There is one.
    """
    if len(await svc.store.directory.names(ids)) != len(ids):
        raise ScimError(400, "A member is not a person of this directory.", "invalidValue")


@route("GET", "/Groups")
async def list_groups(request: Request, svc: Services, who: Directory) -> Response:
    """Groups, by a filter or all of them.

    Returns:
        A page.
    """
    _may_group(who)
    q = request.query_params
    first, count = scim.page(q.get("startIndex"), q.get("count"))
    conditions = scim.parse(q["filter"]) if q.get("filter") else []
    rows, total = await svc.store.directory.groups(conditions, first, count)
    shown = [await _group(request, svc, r, whole=False) for r in rows]
    return _json(scim.listed(shown, total, first))


@route("POST", "/Groups")
async def create_group(request: Request, svc: Services, who: Directory) -> Response:
    """A new group, with or without its members.

    Returns:
        It, with its id.
    """
    _may_group(who)
    name, external, ids = _whole_group(await _body(request))
    await _known(svc, ids)
    row = await svc.store.directory.put_group(None, name=name, external_id=external)
    await svc.store.directory.change_members(row.id, ids, [])
    await provisioning.share_groups(svc)  # the first group makes the directory's the ones to count
    await _note(request, who, "group_create", f"group:{row.id}", name=name, added=len(ids))
    said = await _group(request, svc, row)
    return _json(said, 201, {"Location": said["meta"]["location"]})


def _whole_group(body: Any) -> tuple[str, str | None, list[str]]:
    """What a whole group says: its name, its external id (None: not said) and its members.

    Returns:
        The three.

    Raises:
        ScimError: It is not a group.
    """
    if not isinstance(body, dict):
        raise ScimError(400, "The body must be a SCIM resource.", "invalidSyntax")
    said = {str(k).lower(): v for k, v in body.items()}
    external = scim.text(said["externalid"], "externalId") if "externalid" in said else None
    return scim.group_name(said.get("displayname")), external, scim.member_ids(said.get("members"))


@route("GET", "/Groups/{id}")
async def read_group(request: Request, svc: Services, who: Directory) -> Response:
    """A group.

    Returns:
        It.
    """
    _may_group(who)
    return _json(await _group(request, svc, await _find_group(request, svc), whole=False))


async def _change_group(
    request: Request, svc: Services, who: Directory, change: scim.GroupChange
) -> m.DirectoryGroup:
    """Change a group, and give its people what follows.

    Returns:
        It.
    """
    row = await _find_group(request, svc)
    before = await svc.store.directory.members(row.id)
    there = set(before)
    add = [i for i in change.add if i not in there]
    await _known(svc, add)
    remove = [i for i in before if i in change.remove]
    if change.replaced:
        keep = set(change.add)
        remove = [i for i in before if i not in keep]
    renamed = change.name is not None and change.name != row.name
    moved = change.external_id is not None and (change.external_id or None) != row.external_id
    before_id = row.external_id
    if renamed or moved:
        row = await svc.store.directory.put_group(
            row.id, name=change.name, external_id=change.external_id
        )
    if add or remove:
        await svc.store.directory.change_members(row.id, add, remove)
    touched = [*before, *add] if renamed or moved else [*add, *remove]
    if moved:  # a group called like the old id, or like the new one, counts again or no longer
        touched += await svc.store.directory.called([before_id or "", row.external_id or ""])
    if touched:
        await provisioning.share_groups(svc, user_ids=touched)
    if add or remove or renamed or moved:
        said = {"name": row.name, "added": len(add), "removed": len(remove)}
        await _note(request, who, "group_update", f"group:{row.id}", **said)
    return row


@route("PUT", "/Groups/{id}")
async def replace_group(request: Request, svc: Services, who: Directory) -> Response:
    """A group, whole.

    Returns:
        It.
    """
    _may_group(who)
    name, external, ids = _whole_group(await _body(request))
    change = scim.GroupChange(name=name, external_id=external, replaced=True, add=ids)
    return _json(await _group(request, svc, await _change_group(request, svc, who, change)))


@route("PATCH", "/Groups/{id}")
async def patch_group(request: Request, svc: Services, who: Directory) -> Response:
    """A group's name, or some of its members.

    Returns:
        Nothing (204): the group may be long.
    """
    _may_group(who)
    steps = scim.operations(await _body(request))
    await _change_group(request, svc, who, scim.group_change(steps))
    return Response(status_code=204)


@route("DELETE", "/Groups/{id}")
async def delete_group(request: Request, svc: Services, who: Directory) -> Response:
    """Delete a group; its people stay.

    Returns:
        Nothing (204).
    """
    _may_group(who)
    row = await _find_group(request, svc)
    ids = await svc.store.directory.members(row.id)
    await svc.store.directory.drop_group(row.id)
    # A group called like this one's id may count now.
    alike = await svc.store.directory.called([row.external_id or ""])
    await provisioning.share_groups(svc, user_ids=[*ids, *alike])
    await _note(request, who, "group_delete", f"group:{row.id}", name=row.name, removed=len(ids))
    return Response(status_code=204)


# What is supported


@route("GET", "/ServiceProviderConfig")
def provider_config(_request: Request, _svc: Services, _who: Directory) -> Response:
    """What this server can do.

    Returns:
        It.
    """
    return _json(scim.config())


@route("GET", "/ResourceTypes")
def resource_types(_request: Request, _svc: Services, _who: Directory) -> Response:
    """Users and groups.

    Returns:
        The list.
    """
    rows = scim.resource_types()
    return _json(scim.listed(rows, len(rows), 1))


@route("GET", "/Schemas")
def schemas(_request: Request, _svc: Services, _who: Directory) -> Response:
    """The attributes that are kept.

    Returns:
        The list.
    """
    rows = scim.schemas()
    return _json(scim.listed(rows, len(rows), 1))


@route("GET", "/Schemas/{id}")
def schema(request: Request, _svc: Services, _who: Directory) -> Response:
    """One schema, by its URN.

    Returns:
        It.

    Raises:
        not_found: There is no such schema.
    """
    wanted = request.path_params["id"]
    for row in scim.schemas():
        if row["id"] == wanted:
            return _json(row)
    raise scim.not_found("Schema")
