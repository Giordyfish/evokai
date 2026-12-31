"""The company's directory over SCIM: the requests Entra ID and Okta document, and what follows.

The shapes come from their public documentation; no real directory was asked.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy.exc import IntegrityError

from evokai.api import scim_routes
from evokai.data_door import pages
from evokai.db.repositories import Who
from evokai.gateway import ending
from evokai.identity import provisioning, scim, sso
from evokai.identity.directory_store import Moved
from tests.conftest import Env
from tests.some import some
from tests.test_console_sso import (
    AGENT,
    CONFIG,
    CONSOLE,
    ISSUER,
    FakeIdp,
    _person,
    _sign_in,
    idp,  # ruff: ignore[unused-import] (a fixture)
)
from tests.test_console_sso import OPERATOR_KEY as SSO_OPERATOR
from tests.test_gateway import OPERATOR_KEY, Gate, Upstream, _gateway, message

SCIM = "/agent/scim/v2"
DIRECTORY = "/agent/v1/console/directory"
GW = "/agent/v1/admin/gateways"
HOST = str(CONFIG["allowed_domains"][0])  # ty: ignore[not-subscriptable]
ADA = "ada" + "@" + HOST
BOB = "bob" + "@" + HOST
PATCH = "urn:ietf:params:scim:api:messages:2.0:PatchOp"


class Directory:
    """A directory connected to an Evokai."""

    def __init__(self, env: Env, key: str) -> None:
        self.env, self.c = env, env.client
        self.op = {"Authorization": f"Bearer {key}"}
        self.token = ""

    async def connect(self, **body: Any) -> Directory:
        r = await self.c.post(f"{DIRECTORY}/tokens", json=body, headers=self.op)
        assert r.status_code == 201, r.text
        self.token = r.json()["token"]
        return self

    async def ask(
        self, method: str, path: str, body: Any = None, status: int = 200, **params: Any
    ) -> Any:
        r = await self.c.request(
            method,
            SCIM + path,
            params=params or None,
            content=None if body is None else json.dumps(body),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/scim+json; charset=utf-8",
            },
        )
        assert r.status_code == status, r.text
        if status != 204:
            assert r.headers["content-type"].startswith("application/scim+json")
        return r.json() if r.content else None

    async def patch(self, path: str, *operations: dict[str, Any], status: int = 200) -> Any:
        body = {"schemas": [PATCH], "Operations": list(operations)}
        return await self.ask("PATCH", path, body, status)

    async def user(self, name: str, **more: Any) -> dict[str, Any]:
        return await self.ask("POST", "/Users", entra(name, **more), 201)

    async def group(self, name: str, *ids: str) -> dict[str, Any]:
        body = {
            "schemas": [
                scim.GROUP,
                "http://schemas.microsoft.com/2006/11/ResourceManagement/ADSCIM/2.0/Group",
            ],
            "externalId": f"ext-{name}",
            "displayName": name,
            "members": [{"value": i} for i in ids],
        }
        return await self.ask("POST", "/Groups", body, 201)

    async def off(self, user_id: str) -> None:
        """What Entra sends when somebody leaves."""
        await self.patch(f"/Users/{user_id}", {"op": "Replace", "path": "active", "value": "False"})

    async def actions(self) -> list[Any]:
        return await self.env.svc.store.audit.query(None, everything=True, limit=200)


def entra(name: str, **more: Any) -> dict[str, Any]:
    """The body of Entra ID's ``POST /Users``."""
    return {
        "schemas": [scim.USER, scim.ENTERPRISE],
        "externalId": f"ext-{name}",
        "userName": name,
        "active": True,
        "emails": [{"primary": True, "type": "work", "value": name}],
        "meta": {"resourceType": "User"},
        "name": {"formatted": "Ada Example", "familyName": "Example", "givenName": "Ada"},
        "roles": [],
        **more,
    }


@pytest.fixture
async def d(env: Env) -> Directory:
    env.svc.settings.operator_key = OPERATOR_KEY
    return await Directory(env, OPERATOR_KEY).connect()


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Upstream())


@pytest.fixture
async def sd(env: Env, idp: FakeIdp) -> Directory:  # ruff: ignore[redefined-while-unused]
    """A directory next to a sign-in provider."""
    assert not idp.token_requests
    return await Directory(env, SSO_OPERATOR).connect()


# The protocol


async def test_a_person_as_entra_provisions_them(d: Directory) -> None:
    assert (await d.ask("GET", "/Users", filter=f'userName eq "{ADA}"'))["totalResults"] == 0
    made = await d.user(ADA)
    assert made["userName"] == ADA and made["active"] is True
    assert made["externalId"] == f"ext-{ADA}"
    assert made["emails"] == [{"value": ADA, "type": "work", "primary": True}]
    assert made["name"]["givenName"] == "Ada" and made["name"]["familyName"] == "Example"
    assert made["meta"]["location"].endswith(f"/scim/v2/Users/{made['id']}")
    assert await d.ask("GET", f"/Users/{made['id']}") == made
    for said in (
        f'userName eq "{ADA.upper()}"',
        f'externalId eq "ext-{ADA}"',
        f'emails[type eq "work"].value eq "{ADA}"',
        f'userName eq "{ADA}" and active eq true',
    ):
        found = await d.ask("GET", "/Users", filter=said)
        assert [x["id"] for x in found["Resources"]] == [made["id"]], said
        assert found["schemas"] == [scim.LIST]
    # The external id compares with its case, the user name does not.
    assert (await d.ask("GET", "/Users", filter=f'externalId eq "EXT-{ADA}"'))["Resources"] == []
    twice = await d.ask("POST", "/Users", entra(ADA.upper(), externalId="other"), 409)
    assert twice["scimType"] == "uniqueness" and twice["status"] == "409"
    assert (await d.ask("POST", "/Users", entra(BOB, externalId=f"ext-{ADA}"), 409))["scimType"]
    changed = await d.patch(
        f"/Users/{made['id']}",
        {"op": "Replace", "path": 'emails[type eq "work"].value', "value": BOB},
        {"op": "Add", "path": "name.familyName", "value": "Updated"},
        {"op": "Add", "path": f"{scim.ENTERPRISE}:department", "value": "Design"},
        {"op": "Replace", "path": 'phoneNumbers[type eq "mobile"].value', "value": "1"},
        {"op": "Replace", "path": "userName", "value": "renamed"},
    )
    assert changed["emails"][0]["value"] == BOB and changed["name"]["familyName"] == "Updated"
    assert changed["userName"] == "renamed" and "phoneNumbers" not in changed
    await d.ask("DELETE", f"/Users/{made['id']}", status=204)
    assert (await d.ask("GET", f"/Users/{made['id']}", status=404))["schemas"] == [scim.ERROR]
    await d.ask("DELETE", f"/Users/{made['id']}", status=404)


@pytest.mark.parametrize(
    "operation",
    [
        {"op": "Replace", "path": "active", "value": "False"},
        {"op": "replace", "path": "active", "value": False},
        {"op": "Replace", "path": "active", "value": [{"$ref": None, "value": "False"}]},
        {"op": "replace", "value": {"active": False}},  # Okta
        {"op": "Add", "value": {"Active": "false", f"{scim.USER}:displayName": "Ada"}},
    ],
)
async def test_every_way_of_saying_somebody_left(d: Directory, operation: dict[str, Any]) -> None:
    made = await d.user(ADA)
    assert (await d.patch(f"/Users/{made['id']}", operation))["active"] is False
    again = await d.ask("GET", "/Users", filter="active eq false")
    assert [x["id"] for x in again["Resources"]] == [made["id"]]


async def test_a_person_as_okta_replaces_them(d: Directory) -> None:
    made = await d.user(ADA)
    body = {
        "schemas": [scim.USER],
        "id": made["id"],
        "userName": ADA,
        "name": {"givenName": "Ada", "familyName": "Other"},
        "emails": [{"primary": True, "value": ADA, "type": "work"}],
        "groups": [],
    }
    said = await d.ask("PUT", f"/Users/{made['id']}", body)
    assert said["name"]["familyName"] == "Other" and "formatted" not in said["name"]
    # Not said, so not changed: they were not activated, nor cut from who they are.
    assert said["externalId"] == f"ext-{ADA}" and said["active"] is True
    await d.off(made["id"])
    assert (await d.ask("PUT", f"/Users/{made['id']}", body))["active"] is False
    assert (await d.ask("PUT", f"/Users/{made['id']}", {**body, "active": True}))["active"] is True


async def test_groups_and_their_members(d: Directory) -> None:
    ada, bob = await d.user(ADA), await d.user(BOB)
    made = await d.group("Design", ada["id"])
    at = f"/Groups/{made['id']}"
    assert made["members"] == [{"value": ada["id"], "display": "Ada Example"}]
    assert (await d.ask("POST", "/Groups", {"displayName": "DESIGN"}, 409))["scimType"]

    async def members() -> set[str]:
        return {x["value"] for x in (await d.ask("GET", at))["members"]}

    one = {"$ref": None, "value": bob["id"]}
    await d.patch(at, {"op": "Add", "path": "members", "value": [one]}, status=204)
    assert await members() == {ada["id"], bob["id"]}
    await d.patch(at, {"op": "Remove", "path": "members", "value": [one]}, status=204)
    assert await members() == {ada["id"]}
    await d.patch(at, {"op": "replace", "path": "members", "value": [one]}, status=204)
    assert await members() == {bob["id"]}
    await d.patch(at, {"op": "remove", "path": f'members[value eq "{bob["id"]}"]'}, status=204)
    assert await members() == set()
    await d.patch(at, {"op": "add", "value": {"members": [one]}}, status=204)
    renamed = {"op": "replace", "value": {"id": made["id"], "displayName": "Studio"}}  # Okta
    await d.patch(at, renamed, status=204)
    found = await d.ask(
        "GET", "/Groups", excludedAttributes="members", filter='displayName eq "studio"'
    )
    assert [x["id"] for x in found["Resources"]] == [made["id"]]
    assert "members" not in found["Resources"][0]
    held = f'id eq "{made["id"]}" and members eq "{bob["id"]}"'
    assert (await d.ask("GET", "/Groups", filter=held))["totalResults"] == 1
    said = await d.ask("PUT", at, {"displayName": "Studio", "members": [{"value": ada["id"]}]})
    assert [x["value"] for x in said["members"]] == [ada["id"]]
    assert said["externalId"] == "ext-Design"
    # Somebody unknown is refused, and nothing else of that request is kept.
    await d.patch(at, {"op": "add", "path": "members", "value": [{"value": "x"}]}, status=400)
    await d.patch(at, {"op": "remove", "path": "members"}, status=204)
    assert await members() == set()
    await d.ask("DELETE", at, status=204)
    await d.ask("GET", at, status=404)


async def test_the_pages_of_a_list(d: Directory) -> None:
    ids = [(await d.user(f"p{i}"))["id"] for i in range(5)]
    seen = []
    for start in (1, 3, 5):
        said = await d.ask("GET", "/Users", startIndex=start, count=2)
        assert said["totalResults"] == 5 and said["startIndex"] == start
        assert said["itemsPerPage"] == len(said["Resources"])
        seen += [x["id"] for x in said["Resources"]]
    assert sorted(seen) == sorted(ids)
    none = await d.ask("GET", "/Users", count=0)
    assert none["totalResults"] == 5 and none["Resources"] == []
    assert (await d.ask("GET", "/Users", startIndex=99))["Resources"] == []
    await d.ask("GET", "/Users", status=400, count="many")
    said = await d.ask("GET", "/Users", attributes="userName", count=1)
    assert set(said["Resources"][0]) == {"schemas", "id", "userName"}


@pytest.mark.parametrize(
    "said",
    [
        'userName co "a"',
        'userName eq "a" or userName eq "b"',
        "userName",
        'userName eq "a" and',
        'title eq "x"',
        'not (userName eq "a")',
    ],
)
async def test_a_filter_it_cannot_answer_is_refused(d: Directory, said: str) -> None:
    await d.user(ADA)
    assert (await d.ask("GET", "/Users", filter=said, status=400))["scimType"] == "invalidFilter"


@pytest.mark.parametrize(
    "body",
    [
        [],
        {},
        {"userName": ""},
        {"userName": 7},
        {"userName": "a", "active": "maybe"},
        {"userName": "a" * 400},
        {"userName": "a", "emails": "x" * 400},
    ],
)
async def test_what_is_not_a_person(d: Directory, body: Any) -> None:
    await d.ask("POST", "/Users", body, 400)
    assert (await d.ask("GET", "/Users"))["totalResults"] == 0


async def test_what_the_server_says_of_itself(d: Directory) -> None:
    said = await d.ask("GET", "/ServiceProviderConfig")
    assert said["patch"] == {"supported": True} and said["bulk"]["supported"] is False
    assert {x["id"] for x in (await d.ask("GET", "/ResourceTypes"))["Resources"]} == {
        "User",
        "Group",
    }
    urns = [x["id"] for x in (await d.ask("GET", "/Schemas"))["Resources"]]
    assert urns == [scim.USER, scim.GROUP]
    assert (await d.ask("GET", f"/Schemas/{scim.USER}"))["id"] == scim.USER


# The token


async def test_only_its_token_opens_it_and_it_opens_nothing_else(env: Env) -> None:
    env.svc.settings.operator_key = OPERATOR_KEY
    d = Directory(env, OPERATOR_KEY)
    for token in ("", "evk_scim_abc_def", OPERATOR_KEY, env.admin_key):
        d.token = token
        assert (await d.ask("GET", "/Users", status=401))["status"] == "401"
    await d.connect()
    await d.ask("GET", "/Users")
    mine = {"Authorization": f"Bearer {d.token}"}
    for path in ("/agent/v1/console/users", DIRECTORY, GW, "/agent/v1/admin/agents"):
        assert (await env.client.get(path, headers=mine)).status_code == 401, path
    stored = json.dumps(await env.svc.store.console_settings.get(provisioning.SETTING))
    assert d.token.split("_", 3)[-1] not in stored
    assert d.token not in json.dumps((await env.client.get(DIRECTORY, headers=d.op)).json())
    rows = json.dumps([[x.target, x.after] for x in await d.actions()])
    assert "evk_scim_" in rows and d.token not in rows


async def test_a_token_is_replaced_and_ended(d: Directory) -> None:
    old = d.token
    await d.connect(keep_hours=24)
    new = d.token
    for token in (old, new):
        d.token = token
        await d.ask("GET", "/Users")
    said = (await d.c.get(DIRECTORY, headers=d.op)).json()
    assert len(said["tokens"]) == 2 and said["url"].endswith("/scim/v2")
    assert {bool(t["endsAt"]) for t in said["tokens"]} == {True, False}
    await d.connect()  # now, without a wait
    for token in (old, new):
        assert (await d.c.get(f"{SCIM}/Users", headers={"Authorization": f"Bearer {token}"})
                ).status_code == 401  # fmt: skip
    (left,) = (await d.c.get(DIRECTORY, headers=d.op)).json()["tokens"]
    assert (await d.c.delete(f"{DIRECTORY}/tokens/{left['id']}", headers=d.op)).status_code == 200
    await d.ask("GET", "/Users", status=401)


async def test_a_token_for_people_only(d: Directory) -> None:
    await d.connect(groups=False)
    await d.user(ADA)
    await d.ask("GET", "/Groups", status=403)
    await d.ask("POST", "/Groups", {"displayName": "x"}, 403)


async def test_too_many_requests_and_too_many_guesses(
    d: Directory, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    monkeypatch.setattr(d.env.svc.auth, "clock", lambda: now)
    monkeypatch.setattr(scim_routes, "PER_MINUTE", 2)
    await d.ask("GET", "/Users")
    await d.ask("GET", "/Users")
    r = await d.c.get(f"{SCIM}/Users", headers={"Authorization": f"Bearer {d.token}"})
    assert r.status_code == 429 and 1 <= int(r.headers["retry-after"]) <= 60
    monkeypatch.setattr(scim_routes, "PER_MINUTE", 100)
    good, d.token = d.token, "evk_scim_abc_def"
    for _ in range(scim_routes.MAX_FAILED):
        await d.ask("GET", "/Users", status=401)
    await d.ask("GET", "/Users", status=429)
    d.token = good  # behind the same address: a deactivation still arrives
    await d.ask("GET", "/Users")


async def test_only_deployment_owners_connect_a_directory(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    c = sd.c
    calls = (
        ("GET", "", None),
        ("POST", "/tokens", {}),
        ("PATCH", "", {"only": True}),
        ("GET", "/people", None),
        ("DELETE", "", None),
        ("DELETE", "/tokens/x", None),
    )
    await _sign_in(sd.env, idp, _person(ADA, ["test-ops"]))
    for method, path, body in calls:
        r = await c.request(method, DIRECTORY + path, json=body, headers=CONSOLE)
        assert r.status_code == 401, (method, path)
    c.cookies.clear()
    for method, path, body in calls:
        assert (await c.request(method, DIRECTORY + path, json=body)).status_code == 401
    # Without the console's header, a cookie alone does nothing.
    await _sign_in(sd.env, idp, _person(BOB, ["evokai-owners"]))
    assert (await c.post(f"{DIRECTORY}/tokens", json={})).status_code == 403


# The console


async def _me(d: Directory) -> int:
    return (await d.c.get("/agent/v1/console/me", headers=CONSOLE)).status_code


async def test_somebody_who_leaves_is_out_of_the_console_at_once(
    sd: Directory,
    idp: FakeIdp,  # ruff: ignore[redefined-while-unused]
) -> None:
    ada = _person(ADA, ["test-ops"])
    await _sign_in(sd.env, idp, ada)
    assert await _me(sd) == 200
    made = await sd.user(ADA)  # the same verified e-mail
    assert await _me(sd) == 200
    await sd.off(made["id"])
    assert await _me(sd) == 401
    # Signing in again does not undo it, with other groups or another e-mail neither.
    for claims in (ada, {**ada, "groups": ["evokai-owners"]}):
        assert "sso_error=left" in await _sign_in(sd.env, idp, claims)
        assert await _me(sd) == 401
    # Nor does an owner enabling them.
    (user,) = await sd.env.svc.store.console_users.all()
    r = await sd.c.patch(
        f"/agent/v1/console/users/{user.id}", json={"disabled": False}, headers=sd.op
    )
    assert r.status_code == 200 and not await sd.env.svc.auth.user_active(user.id)
    await sd.patch(f"/Users/{made['id']}", {"op": "Replace", "path": "active", "value": "True"})
    assert await _sign_in(sd.env, idp, ada) == "/apps"
    # The directory does not undo what an owner did.
    await sd.c.patch(f"/agent/v1/console/users/{user.id}", json={"disabled": True}, headers=sd.op)
    await sd.patch(f"/Users/{made['id']}", {"op": "Replace", "path": "active", "value": "True"})
    assert "sso_error=disabled" in await _sign_in(sd.env, idp, ada)


async def test_a_deleted_person_stays_out(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    made = await sd.user(ADA)
    await sd.ask("DELETE", f"/Users/{made['id']}", status=204)
    assert "sso_error=left" in await _sign_in(sd.env, idp, _person(ADA, ["test-ops"]))
    row = await sd.env.svc.store.directory.user(made["id"], deleted=True)
    row = some(row)
    assert row.user_key is None and row.email is None and ADA not in json.dumps(row.marks)
    # The directory brings them back: the same person, and in again.
    again = await sd.user(ADA)
    assert again["id"] == made["id"]
    assert await _sign_in(sd.env, idp, _person(ADA, ["test-ops"])) == "/apps"


async def test_an_unverified_email_is_nobody(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    # The deployment accepts e-mails its provider does not vouch for: the directory still does not.
    config = {**CONFIG, "unverified_email": True}
    r = await sd.c.put("/agent/v1/console/sso/config", json=config, headers=sd.op)
    assert r.status_code == 200
    claims = _person(ADA, ["test-ops"])
    del claims["email_verified"]
    await _sign_in(sd.env, idp, claims)
    made = await sd.user(ADA)
    await sd.off(made["id"])
    assert await _me(sd) == 200
    said = (await sd.c.get(DIRECTORY, headers=sd.op)).json()
    assert said["unlinked"] == 1  # and the console says so
    # Known by their id at the provider, they are.
    await sd.patch(
        f"/Users/{made['id']}", {"op": "Replace", "path": "externalId", "value": claims["sub"]}
    )
    assert await _me(sd) == 401


def test_the_object_id_counts_only_from_microsoft() -> None:
    claims = {"sub": "s", "oid": "o"}
    for issuer, ids in (
        ("https://login.microsoftonline.com/t/v2.0", ["s", "o"]),
        ("https://t.ciamlogin.com/t/v2.0", ["s", "o"]),
        ("https://login.microsoftonline.com.evil.example/v2.0", ["s"]),
        ("https://evil.example/login.microsoftonline.com", ["s"]),
        (ISSUER, ["s"]),
    ):
        assert provisioning.ids({**claims, "iss": issuer}) == ids, issuer
    assert provisioning.verified_email({"email": ADA, "email_verified": "true"}) is None


async def test_the_directory_gives_no_role(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    more = {"roles": [{"value": "owner"}], "groups": [{"value": "evokai-owners"}]}
    made = await sd.user(ADA, **more)
    await sd.group("evokai-owners", made["id"])
    assert "sso_error=no_role" in await _sign_in(sd.env, idp, _person(ADA, []))
    await _sign_in(sd.env, idp, _person(ADA, ["test-viewers"]))
    me = (await sd.c.get("/agent/v1/console/me", headers=CONSOLE)).json()
    assert me["roles"] == {"test": "viewer"} and me["deploymentOwner"] is False


async def test_the_last_owner_is_not_locked_out(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    svc = sd.env.svc
    await _sign_in(sd.env, idp, _person(ADA, ["evokai-owners"]))
    ada = await sd.user(ADA)
    svc.settings.operator_key = None
    await sd.off(ada["id"])
    assert await _me(sd) == 200
    said = (await sd.c.get(DIRECTORY, headers=CONSOLE)).json()
    assert [x["userName"] for x in said["kept"]] == [ADA]
    assert await _sign_in(sd.env, idp, _person(ADA, ["evokai-owners"])) == "/apps"
    note = next(x for x in await sd.actions() if x.action == "directory.user_deactivate")
    assert note.after["consoleKept"] is True and note.actor_kind == "directory"
    # Somebody else owns the deployment: now it ends.
    first = sd.c.cookies.get("evokai_console")
    assert await _sign_in(sd.env, idp, _person(BOB, ["evokai-owners"])) == "/apps"
    said = (await sd.c.get(DIRECTORY, headers=CONSOLE)).json()
    assert said["kept"] == []
    sd.c.cookies.clear()
    sd.c.cookies.set("evokai_console", some(first))
    assert await _me(sd) == 401
    assert "sso_error=left" in await _sign_in(sd.env, idp, _person(ADA, ["evokai-owners"]))


async def test_an_operator_key_is_another_way_in(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    await _sign_in(sd.env, idp, _person(ADA, ["evokai-owners"]))
    await sd.off((await sd.user(ADA))["id"])
    assert await _me(sd) == 401


async def test_only_people_of_the_directory(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    async def only(value: bool) -> httpx.Response:
        return await sd.c.patch(DIRECTORY, json={"only": value}, headers=sd.op)

    assert (await only(True)).status_code == 409  # nobody there yet: nobody could sign in
    await sd.user(ADA)
    assert await _sign_in(sd.env, idp, _person(BOB, ["test-ops"])) == "/apps"
    sd.c.cookies.clear()
    assert (await only(True)).json()["only"] is True
    assert await _sign_in(sd.env, idp, _person(ADA, ["test-ops"])) == "/apps"
    error = await _sign_in(sd.env, idp, _person(BOB, ["test-ops"]))
    assert "sso_error=not_in_directory" in error


async def test_what_runs_in_the_console_ends(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    env, svc = sd.env, sd.env.svc
    await _sign_in(env, idp, _person(ADA, ["test-ops"]))
    made = await sd.user(ADA)
    app = {**CONSOLE, "X-Evokai-Application": env.app_id}
    r = await sd.c.put(
        "/agent/v1/admin/agents/support", json={**AGENT, "name": "support"}, headers=app
    )
    assert r.status_code < 300, r.text
    body = {"subject": "playground:console", "agent": "support"}
    r = await sd.c.post("/agent/v1/session-tokens", json=body, headers=app)
    assert r.status_code == 200, r.text
    token, talk = r.json()["token"], r.json()["conversationId"]
    assert (await svc.auth.session(token)).claims.console_user
    (user,) = await svc.store.console_users.all()
    mine = f"console:{user.id}"
    own, *_ = await svc.store.sessions.create(Who(env.app_id, mine), "support", "1", "t", [])
    running = [
        await svc.turns.begin(f"t-{i}", sid, "x") for i, sid in enumerate((talk, own.id, "other"))
    ]
    for h in running:
        h.finished.set()  # nobody runs them here: only the request to stop counts
    svc.turns._by_session.update({h.session_id: h for h in running})
    stops: list[str] = []

    async def stop(ids: list[str], reason: str, timeout: float = 5.0) -> None:  # ruff: ignore[unused-async]
        del timeout
        assert reason == "revoked"
        stops.extend(ids)

    svc.turns.stop = stop  # ty: ignore[invalid-assignment]
    await sd.off(made["id"])
    assert set(stops) == {talk, own.id}
    r = await sd.c.get("/agent/v1/session", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code in {401, 404}
    with pytest.raises(Exception, match="revoked"):
        await svc.auth.session(token)


# The gateways


async def _known(gate: Gate, email: str) -> None:
    r = await gate.env.client.patch(
        f"{GW}/{gate.id}/people/{gate.key_id}",
        json={"email": email},
        headers={"Authorization": f"Bearer {OPERATOR_KEY}"},
    )
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("first", ["person", "directory"])
async def test_somebody_who_leaves_loses_their_gateway_key(gate: Gate, first: str) -> None:
    d = Directory(gate.env, OPERATOR_KEY)
    await d.connect()
    if first == "person":
        await _known(gate, ADA)
        made = await d.user(ADA)
    else:
        made = await d.user(ADA)
        await _known(gate, ADA)
    assert (await gate.send(message("hello"))).status_code == 200
    # Their e-mail changes at the gateway's: they are the same person.
    await d.patch(
        f"/Users/{made['id']}",
        {"op": "Replace", "path": 'emails[type eq "work"].value', "value": BOB},
        {"op": "Replace", "path": "userName", "value": BOB},
    )
    await d.off(made["id"])
    assert (await gate.send(message("hello"))).status_code == 401
    # Back in the directory: a revoked key stays revoked.
    await d.patch(f"/Users/{made['id']}", {"op": "Replace", "path": "active", "value": "True"})
    assert (await gate.send(message("hello"))).status_code == 401


async def test_no_key_for_somebody_who_left(gate: Gate) -> None:
    d = await Directory(gate.env, OPERATOR_KEY).connect()
    made = await d.user(ADA)
    await d.off(made["id"])
    people = f"{GW}/{gate.id}/people"
    r = await d.c.post(people, json={"label": "Ada", "email": ADA}, headers=d.op)
    assert r.status_code == 409 and r.json()["error"] == "left"
    r = await d.c.patch(f"{people}/{gate.key_id}", json={"email": ADA}, headers=d.op)
    assert r.status_code == 409
    await d.ask("DELETE", f"/Users/{made['id']}", status=204)
    r = await d.c.post(people, json={"label": "Ada", "email": ADA}, headers=d.op)
    assert r.status_code == 409  # deleted is not forgotten
    assert await gate.env.svc.auth.left(ADA)


async def test_an_answer_on_its_way_stops_with_the_key(gate: Gate) -> None:
    d = await Directory(gate.env, OPERATOR_KEY).connect()
    await _known(gate, ADA)
    made = await d.user(ADA)
    began, never = asyncio.Event(), asyncio.Event()

    async def handler(_request: httpx.Request) -> httpx.Response:  # ruff: ignore[unused-async]
        async def stream() -> AsyncIterator[bytes]:
            yield b"event: ping\ndata: {}\n\n"
            began.set()
            await never.wait()

        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream())

    gate.env.svc.gateway.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    asked = asyncio.create_task(gate.send(message("hello")))
    await asyncio.wait_for(began.wait(), 10)
    await d.off(made["id"])
    await asyncio.wait({asked}, timeout=10)
    assert asked.done()
    asked.exception()
    await gate.env.svc.gateway.idle()
    assert not gate.env.svc.gateway.running._held


async def test_a_revoked_key_ends_answers_on_every_instance() -> None:
    class Line:
        def __init__(self) -> None:
            self.ends: list[ending.Running] = []

        def on(self, topic: str, handler: Any) -> None:
            assert topic == ending.TOPIC
            self.handler = handler

        def tell(self, topic: str, **body: Any) -> None:
            assert topic == ending.TOPIC
            self.told = body

    here, there = Line(), Line()
    a, b = ending.Running(here), ending.Running(there)
    stopped: list[str] = []
    with b.hold("k", lambda: stopped.append("k")), b.hold("z", lambda: stopped.append("z")):
        a.end("k")
        await there.handler(here.told)
        assert stopped == ["k"]
    with b.hold("k", lambda: stopped.append("late")):  # accepted just before, begun just after
        assert stopped == ["k", "late"]


async def test_the_directorys_groups_give_the_profiles(gate: Gate) -> None:
    d = await Directory(gate.env, OPERATOR_KEY).connect()
    await _known(gate, ADA)
    ada = await d.user(ADA)

    async def names() -> list[str]:
        r = await d.c.get(f"{GW}/{gate.id}/people", headers=d.op)
        return next(p["profiles"] for p in r.json()["items"] if p["id"] == gate.key_id)

    items = [
        {"id": "design", "name": "Design", "groups": ["studio"]},
        {"id": "sales", "name": "Sales", "groups": ["ext-Sales"]},
    ]
    group = await d.group("Studio", ada["id"])
    # A profile that names a group they are in already.
    r = await d.c.put(f"{GW}/{gate.id}/profiles", json={"items": items}, headers=d.op)
    assert r.status_code == 200, r.text
    assert await names() == ["Design"]
    sales = await d.group("Sales", ada["id"])  # by its external id
    assert await names() == ["Design", "Sales"]
    member = {"op": "Remove", "path": "members", "value": [{"value": ada["id"]}]}
    await d.patch(f"/Groups/{sales['id']}", member, status=204)
    assert await names() == ["Design"]
    rename = {"op": "Replace", "path": "displayName", "value": "Other"}
    await d.patch(f"/Groups/{group['id']}", rename, status=204)
    assert await names() == []
    await d.patch(f"/Groups/{group['id']}", {**rename, "value": "Studio"}, status=204)
    assert await names() == ["Design"]
    await d.ask("DELETE", f"/Groups/{group['id']}", status=204)
    assert await names() == []


async def test_members_are_never_emptied_by_mistake(d: Directory) -> None:
    ada, bob = await d.user(ADA), await d.user(BOB)
    group = await d.group("Studio", ada["id"], bob["id"])
    where = f"/Groups/{group['id']}"

    async def members() -> set[str]:
        return {m["value"] for m in (await d.ask("GET", where)).get("members", [])}

    both = {ada["id"], bob["id"]}
    for path in ('members[display eq "Anna"]', 'members[value eq ""]'):
        said = await d.patch(where, {"op": "remove", "path": path}, status=400)
        assert said["scimType"] == "invalidFilter", path
        assert await members() == both
    await d.patch(where, {"op": "remove", "path": "members", "value": []}, status=204)
    assert await members() == both
    one = f'members[value eq "{bob["id"]}"]'
    await d.patch(where, {"op": "remove", "path": one}, status=204)
    assert await members() == {ada["id"]}
    await d.patch(where, {"op": "remove", "path": "members"}, status=204)
    assert await members() == set()


async def _profiles(d: Directory, gate: Gate, *groups: str) -> Any:
    """Profiles by group, and a way to read the ones the person has."""
    items = [{"id": f"p{i}", "name": g, "groups": [g]} for i, g in enumerate(groups)]
    r = await d.c.put(f"{GW}/{gate.id}/profiles", json={"items": items}, headers=d.op)
    assert r.status_code == 200, r.text

    async def names() -> list[str]:
        r = await d.c.get(f"{GW}/{gate.id}/people", headers=d.op)
        return next(p["profiles"] for p in r.json()["items"] if p["id"] == gate.key_id)

    return names


async def test_a_groups_name_is_not_another_groups_id(gate: Gate) -> None:
    d = await Directory(gate.env, OPERATOR_KEY).connect()
    await _known(gate, ADA)
    ada = await d.user(ADA)
    names = await _profiles(d, gate, "ext-Admins")
    await d.group("EXT-admins", ada["id"])
    assert await names() == ["ext-Admins"]  # nobody else's id: a name like any other
    admins = await d.group("Admins")
    assert await names() == []
    move = {"op": "Replace", "path": "externalId", "value": "other"}
    await d.patch(f"/Groups/{admins['id']}", move, status=204)
    assert await names() == ["ext-Admins"]
    await d.patch(f"/Groups/{admins['id']}", {**move, "value": "ext-Admins"}, status=204)
    assert await names() == []
    await d.ask("DELETE", f"/Groups/{admins['id']}", status=204)
    assert await names() == ["ext-Admins"]


async def test_two_changes_at_once_leave_no_old_group(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = await Directory(gate.env, OPERATOR_KEY).connect()
    await _known(gate, ADA)
    ada = await d.user(ADA)
    names = await _profiles(d, gate, "One", "Two")
    one = await d.group("One", ada["id"])
    apps = gate.env.svc.store.applications
    place, between = apps.place_key, [True]

    async def slow(key_id: str, said: Any) -> Any:
        if between and between.pop():  # the other change lands between the read and the write
            gone = {"op": "Remove", "path": "members", "value": [{"value": ada["id"]}]}
            await d.patch(f"/Groups/{one['id']}", gone, status=204)
        return await place(key_id, said)

    monkeypatch.setattr(apps, "place_key", slow)
    await d.group("Two", ada["id"])
    assert await names() == ["Two"]


async def test_the_keys_somebody_made_are_told_and_stay(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    apps = sd.env.svc.store.applications
    ada = await sd.user(ADA)
    await _sign_in(sd.env, idp, _person(ADA, ["evokai-owners"]))
    app = {**CONSOLE, "X-Evokai-Application": sd.env.app_id}
    r = await sd.c.post("/agent/v1/admin/keys", json={"kind": "adm", "label": "ci"}, headers=app)
    assert r.status_code == 200, r.text
    made = r.json()
    # What that key makes is theirs too, and stays theirs once the key itself is revoked.
    by_key = {"Authorization": f"Bearer {made['key']}"}
    r = await sd.c.post("/agent/v1/admin/keys", json={"kind": "srv", "label": "x"}, headers=by_key)
    assert r.status_code == 200, r.text
    second, second_id = r.json()["key"].split("_")[2], r.json()["id"]
    (user,) = await sd.env.svc.store.console_users.all()
    where = f"/agent/v1/console/users/{user.id}/keys"
    sd.c.cookies.clear()
    said = (await sd.c.get(where, headers=sd.op)).json()
    assert {k["label"] for k in said["items"]} == {"ci", "x"} and "secret" not in json.dumps(said)
    first = next(k for k in said["items"] if k["label"] == "ci")
    assert (await sd.c.delete(f"{where}/{first['id']}", headers=sd.op)).status_code == 200
    assert (await sd.c.get("/agent/v1/admin/keys", headers=by_key)).status_code == 401

    await sd.off(ada["id"])
    off = next(x for x in await sd.actions() if x.action == "directory.user_deactivate")
    assert off.after["keysMade"] == [f"evk_srv_{second}"] and off.after["keysMadeCount"] == 1
    assert some(await apps.key(second_id)).revoked_at is None  # an owner decides
    r = await sd.c.get("/agent/v1/console/keys-made", headers=sd.op)
    assert r.json()["users"] == {user.id: 1}
    (left,) = (await sd.c.get(where, headers=sd.op)).json()["items"]
    assert (await sd.c.delete(f"{where}/{left['id']}", headers=sd.op)).status_code == 200
    assert (await sd.c.delete(f"{where}/{left['id']}", headers=sd.op)).status_code == 404
    assert some(await apps.key(second_id)).revoked_at is not None
    assert "key.revoke" in {x.action for x in await sd.actions()}


async def test_only_a_deployment_owner_sees_who_made_keys(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    await _sign_in(sd.env, idp, _person(ADA, ["test-ops"]))
    (user,) = await sd.env.svc.store.console_users.all()
    adm = {"Authorization": f"Bearer {sd.env.admin_key}"}
    for method, path in (
        ("GET", "keys-made"),
        ("GET", f"users/{user.id}/keys"),
        ("DELETE", f"users/{user.id}/keys/x"),
    ):
        for headers in (CONSOLE, adm, {}):
            r = await sd.c.request(method, f"/agent/v1/console/{path}", headers=headers)
            assert r.status_code in {401, 403}, (method, path, headers)
    r = await sd.c.get("/agent/v1/console/users/nobody/keys", headers=sd.op)
    assert r.status_code == 404


async def test_a_label_that_is_an_address_counts_as_one(gate: Gate) -> None:
    d = await Directory(gate.env, OPERATOR_KEY).connect()
    ada = await d.user(ADA)
    await d.off(ada["id"])
    people = f"{GW}/{gate.id}/people"
    r = await d.c.post(people, json={"label": ADA.upper()}, headers=d.op)
    assert r.status_code >= 400
    r = await d.c.post(people, json={"label": "Somebody"}, headers=d.op)
    assert r.status_code == 201, r.text
    r = await d.c.patch(f"{people}/{r.json()['id']}", json={"label": ADA}, headers=d.op)
    assert r.status_code >= 400
    # One who may join is linked by their label, and stays so when it becomes a plain name.
    bob = await d.user(BOB)
    r = await d.c.post(people, json={"label": BOB}, headers=d.op)
    assert r.status_code == 201, r.text
    key_id = r.json()["id"]
    r = await d.c.patch(f"{people}/{key_id}", json={"label": "Bob"}, headers=d.op)
    assert r.status_code == 200, r.text
    assert some(await gate.env.svc.store.applications.key(key_id)).directory_id == bob["id"]
    await d.off(bob["id"])
    assert some(await gate.env.svc.store.applications.key(key_id)).revoked_at is not None


async def test_a_persons_export_has_what_the_directory_says(gate: Gate) -> None:
    d = await Directory(gate.env, OPERATOR_KEY).connect()
    await _known(gate, ADA)
    ada = await d.user(ADA)
    await d.group("Studio", ada["id"])
    where = f"{GW}/{gate.id}/privacy"
    r = await d.c.post(f"{where}/export", json={"key_id": gate.key_id}, headers=d.op)
    (said,) = r.json()["companyDirectory"]
    assert said["user_name"] == ADA and said["groups"] == ["Studio"]
    r = await d.c.post(f"{where}/erase", json={"key_id": gate.key_id}, headers=d.op)
    assert r.status_code == 200
    assert some(await gate.env.svc.store.applications.key(gate.key_id)).directory_id is None


async def test_what_the_audit_log_says(d: Directory) -> None:
    made = await d.user(ADA)
    await d.off(made["id"])
    await d.off(made["id"])  # again: nothing changed, nothing noted
    rows = [x for x in await d.actions() if x.actor_kind == "directory"]
    assert [x.action for x in rows] == ["directory.user_deactivate", "directory.user_create"]
    assert rows[0].target == f"user:{made['id']}"
    assert ADA not in json.dumps([[x.target, x.before, x.after, x.actor] for x in rows])


async def test_the_console_lists_them_and_forgets_the_directory(gate: Gate) -> None:
    d = await Directory(gate.env, OPERATOR_KEY).connect()
    await _known(gate, ADA)
    ada, bob = await d.user(ADA), await d.user(BOB)
    await d.group("Studio", ada["id"])
    await d.off(bob["id"])
    said = (await d.c.get(f"{DIRECTORY}/people", params={"q": "ADA"}, headers=d.op)).json()
    (one,) = said["items"]
    assert one["groups"] == ["Studio"] and one["gateways"] == 1 and one["active"] is True
    said = (await d.c.get(f"{DIRECTORY}/people", params={"inactive": True}, headers=d.op)).json()
    assert [x["id"] for x in said["items"]] == [bob["id"]]
    assert (await d.c.get(f"{DIRECTORY}/people", params={"q": "%"}, headers=d.op)).json()[
        "total"
    ] == 0
    said = (await d.c.get(DIRECTORY, headers=d.op)).json()
    assert (said["people"], said["inactive"], said["groups"]) == (2, 1, 1)
    assert (await d.c.delete(DIRECTORY, headers=d.op)).status_code == 409  # a token still works
    token = said["tokens"][0]["id"]
    await d.c.delete(f"{DIRECTORY}/tokens/{token}", headers=d.op)
    said = (await d.c.delete(DIRECTORY, headers=d.op)).json()
    assert (said["people"], said["groups"], said["tokens"]) == (0, 0, [])
    assert not await gate.env.svc.auth.left(BOB)


def test_the_refusals_have_their_words() -> None:
    assert {"error.left", "error.not_in_directory"} <= pages._REASONS
    assert sso.SsoError("left").code == "left"


# Requests that cross: a directory sends many at once


async def test_a_change_that_crosses_a_deactivation_does_not_undo_it(
    d: Directory, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await d.user(ADA)
    path = f"/Users/{user['id']}"
    store = d.env.svc.store.directory
    put, crossed = store.put, []

    async def slow(said: Any, was: Any = None) -> Any:
        """The new name was read before the deactivation, and is stored after it."""
        if not crossed:
            crossed.append(True)
            await d.off(user["id"])
        return await put(said, was)

    monkeypatch.setattr(store, "put", slow)
    said = await d.patch(path, {"op": "replace", "path": "displayName", "value": "Ada B"})
    assert crossed and said["displayName"] == "Ada B" and said["active"] is False
    row = await store.user(user["id"])
    assert row is not None and not row.active


async def test_a_person_who_never_stops_changing_is_a_retry_not_a_guess(
    d: Directory, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await d.user(ADA)
    path = f"/Users/{user['id']}"
    moved = AsyncMock(side_effect=Moved)
    monkeypatch.setattr(d.env.svc.store.directory, "put", moved)
    await d.patch(path, {"op": "replace", "path": "active", "value": False}, status=503)
    assert moved.await_count == scim_routes.TRIES


async def test_the_same_requests_at_once_never_fail_badly(d: Directory) -> None:
    ada, group = await d.user(ADA), await d.group("Studio")
    headers = {"Authorization": f"Bearer {d.token}"}
    add = {
        "schemas": [PATCH],
        "Operations": [{"op": "add", "path": "members", "value": [{"value": ada["id"]}]}],
    }
    said = await asyncio.gather(
        *(d.c.patch(f"{SCIM}/Groups/{group['id']}", json=add, headers=headers) for _ in range(6))
    )
    assert [r.status_code for r in said] == [204] * 6
    assert await d.env.svc.store.directory.members(group["id"]) == [ada["id"]]
    twins = [entra(f"leo{n}@{HOST}", externalId="ext-leo") for n in range(4)]
    said = await asyncio.gather(
        *(d.c.post(f"{SCIM}/Users", json=x, headers=headers) for x in twins)
    )
    assert sorted(r.status_code for r in said) == [201, 409, 409, 409]


async def test_a_member_two_requests_add_at_once_is_added_once(
    d: Directory, monkeypatch: pytest.MonkeyPatch
) -> None:
    ada, group = await d.user(ADA), await d.group("Studio")
    store = d.env.svc.store.directory
    change, calls = store._change_members, []

    async def crossing(*a: Any) -> None:
        calls.append(a)
        if len(calls) == 1:
            await change(*a)
            raise IntegrityError("insert", {}, Exception("unique"))
        await change(*a)

    monkeypatch.setattr(store, "_change_members", crossing)
    await store.change_members(group["id"], [ada["id"], ada["id"]], [])
    assert len(calls) == 2 and await store.members(group["id"]) == [ada["id"]]


async def test_a_key_given_while_the_person_leaves_is_revoked(
    d: Directory, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await d.user(ADA)
    r = await d.c.post(
        GW, json={"slug": "design", "name": "Design", "providers": ["openai"]}, headers=d.op
    )
    gid = r.json()["id"]
    apps = d.env.svc.store.applications
    add_key = apps.add_key

    async def crossing(*a: Any, **k: Any) -> str:
        await d.off(user["id"])  # after the check, before the key is there
        return await add_key(*a, **k)

    monkeypatch.setattr(apps, "add_key", crossing)
    body = {"label": "Ada", "email": ADA}
    r = await d.c.post(f"{GW}/{gid}/people", json=body, headers=d.op)
    assert r.status_code == 409 and r.json()["error"] == "left", r.text
    assert await apps.gateway_keys_by_email(ADA) == []


async def test_the_id_of_a_deleted_person_goes_to_who_has_it_now(d: Directory) -> None:
    old = await d.user(ADA)
    await d.ask("DELETE", f"/Users/{old['id']}", status=204)
    new = await d.user(BOB, externalId="ext-other")
    ext = old["externalId"]
    said = await d.patch(
        f"/Users/{new['id']}", {"op": "replace", "path": "externalId", "value": ext}
    )
    assert said["externalId"] == ext
    store, key = d.env.svc.store.directory, d.env.svc.keyring.hash_key
    assert some(await store.known([ext], None, key)).id == new["id"]
    assert some(await store.known([], ADA, key)).id == old["id"]  # still refused


def test_an_address_is_recognised_at_once_however_long_the_text() -> None:
    assert provisioning.address_of("Ada@Mail.Example.com ", None) == "ada@mail.example.com"
    for wrong in (
        "ada",
        "ada@example",
        "ada@example..com",
        "a b@example.com",
        "@b.com",
        "a@[EMAIL_f7fc2085]",
    ):
        assert provisioning.address_of(wrong, None) is None
    started = time.perf_counter()
    assert provisioning.address_of("a@" + "!." * 50_000 + " x", None) is None
    assert time.perf_counter() - started < 1  # over ten seconds when every dot was tried again
