"""Signing in to the console, and what ends with a login."""

from __future__ import annotations

import time
from typing import Any

import pytest

from evokai.identity import console, sso
from evokai.identity.console import ConsoleLogin
from tests.conftest import OPERATOR_KEY, ORIGIN, Env

IDP = "https://idp.example"
CONSOLE = {"X-Evokai-Console": "1"}
LOGIN = "/agent/v1/console/login"
ME = "/agent/v1/console/me"


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


async def sign_in(env: Env, roles: dict[str, str], sub: str = "ada", **more: Any) -> Any:
    """Sign this test's browser in as a person of the provider."""
    user = await env.person(IDP, sub, f"{sub}@example.com", sub, roles)
    login = ConsoleLogin(
        "sso",
        None,
        int(time.time()) + 3600,
        user_id=user.id,
        email=user.email,
        roles=roles,
        **more,
    )
    env.client.cookies.clear()
    env.client.cookies.set(console.COOKIE, console.issue(env.svc.keyring, login), path="/agent")
    return user


async def code_of(env: Env, key: str) -> str:
    r = await env.client.post("/agent/v1/console/login-code", headers=bearer(key))
    assert r.status_code == 200, r.text
    return r.json()["code"]


async def test_requests_without_a_key_use_up_nobody_s_attempts(env: Env) -> None:
    for _ in range(30):  # as any page of the same browser can send
        r = await env.client.post("/agent/v1/console/login-code")
        assert r.status_code == 401
    r = await env.client.post("/agent/v1/console/login-code", headers=bearer("evk_adm_x_wrong"))
    assert r.status_code == 401, "the attempts were counted"
    assert await code_of(env, env.admin_key)


async def test_a_link_of_somebody_else_does_not_change_the_session(env: Env) -> None:
    env.svc.settings.operator_key = OPERATOR_KEY
    assert (await env.client.post(LOGIN, json={"key": OPERATOR_KEY})).status_code == 204
    code = await code_of(env, env.admin_key)
    r = await env.client.post(LOGIN, json={"code": code}, headers=CONSOLE)
    assert (r.status_code, r.json()["error"]) == (409, "signed_in")
    assert (await env.client.get(ME, headers=CONSOLE)).json()["kind"] == "op"
    # The same login's own link works, and so does the other one after signing out.
    own = await code_of(env, OPERATOR_KEY)
    assert (await env.client.post(LOGIN, json={"code": own}, headers=CONSOLE)).status_code == 204
    await env.client.post("/agent/v1/console/logout", headers=CONSOLE)
    assert (await env.client.post(LOGIN, json={"code": code}, headers=CONSOLE)).status_code == 204


async def test_a_cookie_works_only_for_its_page_and_ends_with_the_sign_out(env: Env) -> None:
    page = {"X-Evokai-Console": "p" * 43}
    r = await env.client.post(LOGIN, json={"key": env.admin_key}, headers=page)
    assert r.status_code == 204
    held = env.client.cookies.get(console.COOKIE)
    assert held
    assert (await env.client.get(ME, headers=page)).status_code == 200
    door = "/agent/v1/admin/application"
    assert (await env.client.get(door, headers=page)).status_code == 200
    for other in (CONSOLE, {"X-Evokai-Console": "q" * 43}):
        assert (await env.client.get(door, headers=other)).status_code in {401, 403}
    await env.client.post("/agent/v1/console/logout", headers=page)
    env.client.cookies.set(console.COOKIE, held, path="/agent")  # a copy somebody kept
    assert (await env.client.get(door, headers=page)).status_code == 401


async def test_another_provider_ends_the_logins_of_the_first(env: Env) -> None:
    await sign_in(env, {"*": "owner"})
    here = {**CONSOLE, "X-Evokai-Application": env.app_id}
    assert (await env.client.get("/agent/v1/admin/agents", headers=here)).status_code == 200
    await env.svc.store.console_settings.put(
        sso.SETTING, {"issuer": "https://other.example", "client_id": "console"}, "test"
    )
    await env.svc.auth.forget_cached_keys()
    assert (await env.client.get("/agent/v1/admin/agents", headers=here)).status_code == 401
    await env.svc.store.console_settings.delete(sso.SETTING)
    await env.svc.auth.forget_cached_keys()
    assert (await env.client.get("/agent/v1/admin/agents", headers=here)).status_code == 401


async def test_the_provider_s_secret_goes_only_to_the_provider_it_was_given_for(env: Env) -> None:
    env.svc.settings.operator_key = OPERATOR_KEY
    door, key = "/agent/v1/console/sso/config", bearer(OPERATOR_KEY)
    body = {"issuer": IDP, "client_id": "console"}
    first = await env.client.put(door, json={**body, "client_secret": "s" * 24}, headers=key)
    assert first.status_code == 200, first.text
    for other in ({"issuer": "https://collector.example"}, {"client_id": "another"}):
        r = await env.client.put(door, json={**body, **other}, headers=key)
        assert (r.status_code, r.json()["error"]) == (400, "client_secret")
    same = await env.client.put(door, json={**body, "label": "Company"}, headers=key)
    assert same.status_code == 200 and same.json()["config"]["hasClientSecret"] is True


async def test_an_address_nobody_vouches_for_is_told_apart_in_the_log(env: Env) -> None:
    user = await sign_in(env, {"*": "owner"}, verified=False)
    held = env.client.cookies.get(console.COOKIE)
    assert held
    login = console.read(env.svc.keyring, held)
    assert login.verified is False and login.actor == f"sso:ada@example.com ({user.id[:8]})"
    assert ConsoleLogin("sso", None, 0, user_id=user.id, email="a@example.com").actor == (
        "sso:a@example.com"
    )


async def _playground(env: Env) -> dict[str, str]:
    r = await env.client.post(
        "/agent/v1/session-tokens",
        json={"subject": "tester", "agent": "helper"},
        headers={**CONSOLE, "X-Evokai-Application": env.app_id},
    )
    assert r.status_code == 200, r.text
    return {**bearer(r.json()["token"]), "Origin": ORIGIN}


async def test_a_session_opened_from_a_key_login_ends_with_the_key(env: Env) -> None:
    r = await env.client.post(
        "/agent/v1/admin/keys",
        json={"kind": "adm", "label": "second"},
        headers=bearer(env.admin_key),
    )
    assert r.status_code in {200, 201}, r.text
    second = r.json()
    assert (await env.client.post(LOGIN, json={"key": second["key"]})).status_code == 204
    session = await _playground(env)
    door = "/agent/v1/session"
    assert (await env.client.get(door, headers=session)).status_code == 200
    gone = await env.client.delete(
        f"/agent/v1/admin/keys/{second['id']}", headers=bearer(env.admin_key)
    )
    assert gone.status_code == 200, gone.text
    assert (await env.client.get(door, headers=session)).status_code == 401


async def test_a_session_opened_from_the_operator_key_ends_with_the_key(env: Env) -> None:
    env.svc.settings.operator_key = OPERATOR_KEY
    assert (await env.client.post(LOGIN, json={"key": OPERATOR_KEY})).status_code == 204
    session = await _playground(env)
    assert (await env.client.get("/agent/v1/session", headers=session)).status_code == 200
    env.svc.settings.operator_key = "another-operator-key-of-the-same-length"
    assert (await env.client.get("/agent/v1/session", headers=session)).status_code == 401


async def test_only_an_operator_s_check_calls_the_servers_and_one_at_a_time(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    async def asks(_svc: Any, server: Any) -> None:  # ruff: ignore[unused-async]
        asked.append(server.name)

    monkeypatch.setattr("evokai.api.console_routes._test_server", asks)
    r = await env.client.put(
        "/agent/v1/admin/mcp-servers/shelf",
        json={"url": "http://mcp.test/mcp", "auth": "none"},
        headers=bearer(env.admin_key),
    )
    assert r.status_code == 200, r.text
    door = "/agent/v1/console/health?check=true"
    await sign_in(env, {"test": "viewer"}, "vic")
    assert (await env.client.get(door, headers=CONSOLE)).status_code == 200
    assert asked == []
    await sign_in(env, {"test": "operator"}, "olly")
    for _ in range(2):  # the mark of a check goes when it ends
        assert (await env.client.get(door, headers=CONSOLE)).status_code == 200
    assert asked.count("shelf") == 2


async def test_one_check_of_a_log_at_a_time_and_a_wrong_head_is_read_once(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evokai import audit_chain

    door, key = "/agent/v1/admin/audit/verify", bearer(env.admin_key)
    going = f"audit:verify:{env.app_id}"
    assert await env.svc.shared.set_once(going, "1", 60)
    r = await env.client.get(door, headers=key)
    assert (r.status_code, r.json()["error"]) == (429, "checking")
    await env.svc.shared.take(going)
    assert (await env.client.get(door, headers=key)).json()["ok"] is True

    await env.client.put(
        "/agent/v1/admin/ask-rules", json={"rules": []}, headers=key
    )  # something to sign
    times = 0
    whole = audit_chain._verify

    async def counted(*args: Any) -> Any:
        nonlocal times
        times += 1
        return await whole(*args)

    monkeypatch.setattr(audit_chain, "_verify", counted)
    r = await env.client.get(door, params={"expect": "1:" + "0" * 64}, headers=key)
    assert r.status_code == 200 and r.json()["ok"] is False
    assert [p["kind"] for p in r.json()["problems"]] == ["not_the_noted_head"] and times == 1
