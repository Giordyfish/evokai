"""What a person has, computed: nobody signs in as them, and every look is written down."""

from __future__ import annotations

from typing import Any

import pytest

from evokai.core import security
from evokai.db.repositories import Who
from tests.conftest import Env
from tests.test_console_sso import (
    CONSOLE,
    FakeIdp,
    _person,
    _sign_in,
    idp,  # ruff: ignore[unused-import] (a fixture)
)
from tests.test_console_sso import OPERATOR_KEY as SSO_OPERATOR
from tests.test_gateway import OPERATOR_KEY, Gate
from tests.test_scim import ADA, BOB, Directory, gate, sd  # ruff: ignore[unused-import] (fixtures)

VIEW = "/agent/v1/admin/person-view"
USERS = "/agent/v1/console/users"


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


async def _ok(env: Env, method: str, path: str, body: Any) -> Any:
    r = await env.client.request(method, f"/agent/v1/admin/{path}", json=body, headers=_adm(env))
    assert r.status_code < 300, r.text
    return r.json()


async def _listed(env: Env) -> None:
    """The server's tools as its last test listed them."""
    await _ok(env, "POST", "mcp-servers/app/test", {"credential": "x"})


async def _view(env: Env, **body: Any) -> dict[str, Any]:
    r = await env.client.post(VIEW, json={"subject": "u1", **body}, headers=_adm(env))
    assert r.status_code == 200, r.text
    return r.json()


async def _tools(env: Env, **body: Any) -> dict[str, tuple[str, str, str]]:
    (agent,) = (await _view(env, **body))["agents"]
    return {
        t["name"]: (t["state"], t["why"]["rule"], t["why"]["from"])
        for s in agent["servers"]
        for t in s["tools"]
    }


async def _look(env: Env, action: str) -> list[Any]:
    return await env.svc.store.audit.query(None, everything=True, action=action, limit=50)


# A person of an application


async def test_what_a_person_has_without_a_session_of_theirs(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _listed(env)
    calls = len(env.mcp.auth)

    monkeypatch.delattr(security.Keyring, "mint")  # no token can be made
    said = await _view(env, subject="somebody-new")
    assert said["known"] is False and said["tags"] == []
    (agent,) = said["agents"]
    assert agent["name"] == "helper" and agent["reachable"] is True
    assert agent["models"][0]["on"] is True
    assert await _tools(env) == {
        "orders_month": ("on", "grant", "default"),
        "stock_report": ("on", "grant", "default"),
        "order_refund": ("asks", "writes", "default"),
    }
    assert len(env.mcp.auth) == calls  # no MCP server was asked
    who = Who(env.app_id, "somebody-new")
    assert await env.svc.store.sessions.last_tags(who) is None  # and none was opened


async def test_each_reason_is_the_one_a_turn_would_meet(env: Env) -> None:
    await _listed(env)
    await _ok(env, "PATCH", "grants", {"changes": [
        {"kind": "tool", "name": "app/stock_report", "value": False},
        {"kind": "client", "name": "confirm", "value": False},
    ]})  # fmt: skip
    assert await _tools(env) == {
        "orders_month": ("on", "grant", "default"),
        "stock_report": ("off", "grant", "application"),
        "order_refund": ("off", "confirm", "application"),
    }
    await _ok(env, "PATCH", "grants", {"changes": [{"kind": "mcp", "name": "app", "value": False}]})
    assert set((await _tools(env)).values()) == {("off", "server", "application")}
    await _ok(env, "PATCH", "grants", {"changes": [
        {"kind": "channel", "name": "browser", "value": False},
        {"kind": "model", "name": "function:primary", "value": "off"},
    ]})  # fmt: skip
    (agent,) = (await _view(env))["agents"]
    assert agent["reachable"] is False
    assert agent["models"][0]["on"] is False and agent["models"][0]["why"]["from"] == "application"


async def test_the_tool_policy_decides_as_in_a_turn(env: Env) -> None:
    await _listed(env)
    policy = {
        "modes": {"tools.policy": "enforce"},
        "tools": {"deny": ["stock_*"], "confirm": ["orders_*"]},
    }
    await _ok(env, "PUT", "security", policy)
    assert await _tools(env) == {
        "orders_month": ("asks", "policy", "application"),
        "stock_report": ("off", "policy", "application"),
        "order_refund": ("asks", "writes", "default"),
    }


async def test_a_rule_for_some_people_follows_their_tags(env: Env) -> None:
    await _listed(env)
    rule = {"id": "ops", "action": "stock_*", "effect": "ask", "tags": ["team:ops"]}
    await _ok(env, "PUT", "ask-rules", {"rules": [rule]})
    assert (await _tools(env))["stock_report"][0] == "on"
    await env.token("u1", tags=["team:ops"])  # their own session, as the application opens it
    said = await _view(env)
    assert said["known"] is True and said["tags"] == ["team:ops"]
    assert (await _tools(env))["stock_report"] == ("asks", "ask", "application")
    assert (await _tools(env, tags=[]))["stock_report"][0] == "on"


async def test_a_tool_nobody_could_be_asked_about_is_off(env: Env) -> None:
    await _listed(env)
    rule = {"id": "all", "action": "stock_*", "effect": "ask"}
    await _ok(env, "PUT", "ask-rules", {"rules": [rule]})
    assert (await _tools(env))["stock_report"] == ("asks", "ask", "application")
    change = {"kind": "client", "name": "confirm", "value": False}
    await _ok(env, "PATCH", "grants", {"changes": [change]})
    assert (await _tools(env))["stock_report"] == ("off", "confirm", "application")


async def test_limits_are_shares_and_never_amounts(env: Env) -> None:
    await _ok(
        env, "PATCH", "application", {"caps": {"subject": [{"period": "month", "amount": 7}]}}
    )
    limits = {x["limit"]: x for x in (await _view(env))["limits"]}
    cap = limits["subject_month"]
    assert cap["scope"] == "subject" and cap["usedPct"] == 0 and cap["from"] == "application"
    assert not {"amount", "usd", "currency"} & set(cap)


async def test_only_an_owner_looks_and_every_look_is_written_down(
    env: Env,
    idp: FakeIdp,  # ruff: ignore[redefined-while-unused]
) -> None:
    await _view(env, subject="person-7", groups=["secret-group"])
    (entry,) = await _look(env, "person.view")
    assert entry.application_id == env.app_id
    assert entry.target.startswith("subject:")
    assert "person-7" not in f"{entry.target}{entry.after}" and "secret" not in f"{entry.after}"
    server = {"Authorization": f"Bearer {env.server_key}"}
    for headers in ({}, server):
        r = await env.client.post(VIEW, json={"subject": "u1"}, headers=headers)
        assert r.status_code in {401, 403}
    await _sign_in(env, idp, _person(ADA, ["test-ops"]))
    app = {**CONSOLE, "X-Evokai-Application": env.app_id}
    r = await env.client.post(VIEW, json={"subject": "u1"}, headers=app)
    assert (r.status_code, r.json()["error"]) == (403, "role")
    assert len(await _look(env, "person.view")) == 1  # the refused ones saw nothing
    for bad in ({}, {"subject": " "}, {"subject": "u1", "tags": ["x"] * 21}):
        assert (await env.client.post(VIEW, json=bad, headers=_adm(env))).status_code in {400, 422}


async def test_a_gateway_has_no_people_of_an_application(gate: Gate) -> None:  # ruff: ignore[redefined-while-unused]
    r = await gate.env.client.post("/agent/v1/console/login", json={"key": OPERATOR_KEY})
    assert r.status_code == 204, r.text
    headers = {**CONSOLE, "X-Evokai-Application": gate.id}
    r = await gate.env.client.post(VIEW, json={"subject": "u1"}, headers=headers)
    assert r.status_code in {400, 403, 404}, r.text
    assert not await _look(gate.env, "person.view")
    path = f"/agent/v1/admin/gateways/{gate.id}/people/{gate.key_id}/effective"
    r = await gate.env.client.get(path, headers=headers)
    assert r.status_code == 200, r.text
    (entry,) = await _look(gate.env, "gateway.person_view")
    assert entry.application_id == gate.id and entry.target.startswith("evk_gw_")


# A person of the console


async def test_what_a_console_user_may_do_and_who_may_look(
    sd: Directory,  # ruff: ignore[redefined-while-unused]
    idp: FakeIdp,  # ruff: ignore[redefined-while-unused]
) -> None:
    env = sd.env
    await _sign_in(env, idp, _person(ADA, ["test-ops"]))
    (ada,) = await env.svc.store.console_users.all()
    r = await env.client.post(f"{USERS}/{ada.id}/view", headers=CONSOLE)
    assert r.status_code == 401  # an operator, even of themselves
    said = (await env.client.post(f"{USERS}/{ada.id}/view", headers=sd.op)).json()
    assert said["entry"] == "open" and said["deploymentOwner"] is False
    assert [(x["slug"], x["role"], x["from"]) for x in said["items"]] == [
        ("test", "operator", "test")
    ]
    assert not {"token", "cookie", "session"} & set(said)
    (entry,) = await _look(env, "console_user.view")
    assert entry.target == ADA and entry.after == {"user": ada.id}
    assert (await env.client.post(f"{USERS}/nobody/view", headers=sd.op)).status_code == 404
    made = await sd.user(ADA)
    await sd.off(made["id"])
    said = (await env.client.post(f"{USERS}/{ada.id}/view", headers=sd.op)).json()
    assert said["entry"] == "left"


async def test_a_console_user_reads_who_looked(sd: Directory, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    from evokai.api import assistant_routes
    from evokai.identity.console import ConsoleLogin

    env = sd.env
    assert SSO_OPERATOR
    for who in (ADA, BOB):
        await _sign_in(env, idp, _person(who, ["test-ops"], sub=f"sub-{who}"))
    ada, bob = sorted(await env.svc.store.console_users.all(), key=lambda u: u.email)
    await env.client.post(f"{USERS}/{ada.id}/view", headers=sd.op)

    def login(u: Any) -> ConsoleLogin:
        return ConsoleLogin("sso", None, 0, user_id=u.id, email=u.email, roles=u.roles)

    (seen,) = await assistant_routes._looks(env.svc, login(ada))
    assert seen.actor and seen.actor != login(ada).actor
    assert await assistant_routes._looks(env.svc, login(bob)) == []
