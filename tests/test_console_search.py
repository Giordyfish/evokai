"""The console's search: things found by name, title or description, where the login may look."""

from __future__ import annotations

import time

from evokai.identity import console
from tests.conftest import Env

CONSOLE = {"X-Evokai-Console": "1"}
OPERATOR_KEY = "evk_op_search_tests_operator_key_0123456789"  # gitleaks:allow
OP = {"Authorization": f"Bearer {OPERATOR_KEY}"}
URL = "/agent/v1/console/search"


async def _login(env: Env, key: str) -> None:
    r = await env.client.post("/agent/v1/console/login", json={"key": key})
    assert r.status_code == 204, r.text


async def _sso(env: Env, roles: dict[str, str]) -> None:
    """Signs in as a single sign-on person whose identity provider gave these roles."""
    user = await env.svc.store.console_users.signed_in(
        "https://idp.example", "viv", "viv@example.com", "Viv", roles
    )
    who = console.ConsoleLogin(
        "sso", None, int(time.time()) + 600, user_id=user.id, email="viv@example.com", roles=roles
    )
    env.client.cookies.clear()
    env.client.cookies.set(console.COOKIE, console.issue(env.svc.keyring, who))


async def _search(env: Env, q: str) -> list[dict]:
    r = await env.client.get(URL, params={"q": q}, headers=CONSOLE)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def _found(items: list[dict]) -> set[tuple[str, str, str | None]]:
    return {
        (x["kind"], x["name"], (x.get("application") or x.get("gateway") or {}).get("slug"))
        for x in items
    }


async def _other_application(env: Env) -> None:
    other = await env.svc.store.applications.create("other", "Other")
    await env.svc.store.agents.put(
        other.id, "agostino", "v1", {"name": "agostino", "title": "Agostino, front desk"}
    )


async def test_finds_an_agent_by_name_or_title_with_its_kind_and_application(env: Env) -> None:
    await _login(env, env.admin_key)
    by_name = await _search(env, "help")
    assert ("agent", "helper", "test") in _found(by_name)
    hit = next(x for x in by_name if x["kind"] == "agent")
    assert hit["title"] == "Helper"
    assert hit["application"] == {"slug": "test", "name": "Test App"}
    # Case does not matter, and a word inside the description counts.
    assert ("agent", "helper", "test") in _found(await _search(env, "HELPER"))
    assert ("skill", "procedura", "test") in _found(await _search(env, "reso"))
    assert ("mcp", "app", "test") in _found(await _search(env, "app"))


async def test_the_best_match_comes_first(env: Env) -> None:
    await _login(env, env.admin_key)
    items = await _search(env, "procedura")
    assert items[0]["kind"] == "skill" and items[0]["name"] == "procedura"


async def test_an_admin_key_sees_only_its_application(env: Env) -> None:
    await _other_application(env)
    await _login(env, env.admin_key)
    assert await _search(env, "agostino") == []
    env.client.cookies.clear()
    env.svc.settings.operator_key = OPERATOR_KEY
    await _login(env, OPERATOR_KEY)
    assert ("agent", "agostino", "other") in _found(await _search(env, "agostino"))
    # Found by a word of its title too.
    assert ("agent", "agostino", "other") in _found(await _search(env, "front"))


async def test_single_sign_on_sees_the_applications_of_its_roles(env: Env) -> None:
    await _other_application(env)
    await _sso(env, {"test": "viewer"})
    assert await _search(env, "agostino") == []
    assert ("agent", "helper", "test") in _found(await _search(env, "helper"))
    await _sso(env, {"other": "viewer"})
    assert _found(await _search(env, "agostino")) == {("agent", "agostino", "other")}
    assert await _search(env, "helper") == []


async def test_keys_are_found_by_label_or_prefix_and_never_show_a_secret(env: Env) -> None:
    await _login(env, env.admin_key)
    keys = await env.svc.store.applications.keys(env.app_id)
    live = next(k for k in keys if k.revoked_at is None)
    items = [x for x in await _search(env, live.prefix[:10]) if x["kind"] == "key"]
    assert items and items[0]["prefix"] == live.prefix
    assert env.admin_key not in str(items) and env.server_key not in str(items)


async def test_gateways_people_and_proxy_sites_follow_their_own_rights(env: Env) -> None:
    env.svc.settings.operator_key = OPERATOR_KEY
    r = await env.client.post(
        "/agent/v1/admin/gateways",
        json={"slug": "dev", "name": "Development", "providers": ["anthropic"]},
        headers=OP,
    )
    assert r.status_code == 201, r.text
    gid = r.json()["id"]
    r = await env.client.post(
        f"/agent/v1/admin/gateways/{gid}/people",
        json={"label": "Ada Lovelace", "email": "ada@example.com"},
        headers=OP,
    )
    assert r.status_code == 201, r.text
    r = await env.client.put(
        "/agent/v1/admin/proxy/settings",
        json={"sites": [{"host": "chat.example.com", "action": "block"}]},
        headers=OP,
    )
    assert r.status_code == 200, r.text

    await _login(env, OPERATOR_KEY)
    assert ("gateway", "dev", "dev") in _found(await _search(env, "develop"))
    people = await _search(env, "ada@example")
    assert ("person", "Ada Lovelace", "dev") in _found(people)
    sites = await _search(env, "chat.example")
    assert ("site", "chat.example.com", None) in _found(sites)
    assert next(x for x in sites if x["kind"] == "site")["action"] == "block"

    # An application's admin key has no role on the gateway nor on the proxy.
    env.client.cookies.clear()
    await _login(env, env.admin_key)
    assert await _search(env, "develop") == []
    assert await _search(env, "chat.example") == []
    # A viewer of the gateway sees it, but not the proxy's sites (operators and owners of `*`).
    await _sso(env, {"dev": "viewer"})
    assert ("gateway", "dev", "dev") in _found(await _search(env, "develop"))
    assert await _search(env, "chat.example") == []


async def test_needs_a_console_login_and_a_query(env: Env) -> None:
    assert (await env.client.get(URL, params={"q": "x"}, headers=CONSOLE)).status_code == 401
    await _login(env, env.admin_key)
    assert (await env.client.get(URL, params={"q": "x"})).status_code == 403
    assert (await env.client.get(URL, params={"q": ""}, headers=CONSOLE)).status_code == 400
    assert await _search(env, "   ") == []
