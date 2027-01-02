"""Shared data, its sign-in and the people of a gateway: what nobody gets by asking twice."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa

from evokai.core.util import utcnow
from evokai.data_door import oauth, sharing
from evokai.db import models as m
from evokai.gateway import privacy
from evokai.identity import provisioning
from tests.conftest import Env
from tests.some import some
from tests.test_console_sso import CONFIG, FakeIdp, idp
from tests.test_data_door import (
    CONSOLE,
    GW,
    HERE,
    OP,
    READ,
    REFUND,
    Shop,
    console,
    hidden,
    make,
    request_id,
    serving,
)
from tests.test_data_door_oauth import CLAUDE, App, _sso
from tests.test_scim import ADA, BOB, Directory

__all__ = ["idp"]


@pytest.fixture
async def shop(env: Env) -> AsyncIterator[Shop]:
    async with serving(env):
        made = await make(env)
        r = await made.share({"orders_month": {}, "order_refund": {}})
        assert r.status_code == 200, r.text
        yield made


async def _gateway(shop: Shop, slug: str) -> str:
    body = {"slug": slug, "name": slug.title(), "providers": ["anthropic"]}
    r = await shop.env.client.post(GW, json=body, headers=OP)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _as(shop: Shop, roles: dict[str, str], sub: str) -> dict[str, str]:
    """Sign in to the console as somebody with these roles."""
    shop.env.client.cookies.clear()
    shop.env.client.cookies.set(
        "evokai_console", await console(shop.env, roles, sub), path="/agent"
    )
    return CONSOLE


# What is shared


async def test_a_shared_tool_keeps_the_application_s_own_limits(shop: Shop) -> None:
    env = shop.env

    async def policy(**security: Any) -> None:
        await env.svc.store.applications.update(env.app_id, by="test", security=security)

    await policy(modes={"tools.policy": "enforce"}, tools={"deny": ["*orders_month"]})
    assert not (await shop.call(READ)).ok and shop.calls == []
    await policy(modes={"tools.policy": "enforce"}, tools={"confirm": ["*orders_month"]})
    assert "Not done yet" in (await shop.call(READ)).text and shop.calls == []
    await policy(modes={"tools.policy": "enforce"}, tools={})
    assert (await shop.call(READ)).ok and len(shop.calls) == 1


async def test_a_server_that_moved_is_shared_no_more(shop: Shop) -> None:
    env, servers = shop.env, shop.env.svc.store.mcp_servers
    assert await shop.names() == {READ, REFUND, sharing.CHECK_REQUEST}
    rid = await shop.ask()
    await servers.put(env.app_id, "shop", url="http://other.test/mcp", auth="none")
    env.svc.mcp.forget(env.app_id)
    assert await shop.names() == set()
    await shop.sign_in()
    r = await shop.answer(rid)
    assert shop.calls == [], r.text
    view = (await env.client.get(f"{GW}/{shop.gw}/data", headers=OP)).json()
    assert view["sources"][0]["problem"] == "changed"
    # Who owns the gateway alone cannot take it up again; who owns the application can.
    tools = {"orders_month": {}, "order_refund": {}}
    source = {"application": env.app_id, "server": shop.server, "tools": tools}
    body = {"data": {"sources": [source]}}
    who = await _as(shop, {"team": "owner", "test": "operator"}, "gw-owner")
    await env.client.patch(f"{GW}/{shop.gw}", json=body, headers=who)
    gw = some(await env.svc.store.applications.get(shop.gw))
    (kept,) = sharing.of(gw.gateway).sources
    (row,) = [s for s in await servers.all(env.app_id) if s.id == shop.server]
    assert sharing.moved(kept, row)
    env.client.cookies.clear()
    assert (await shop.share(tools)).status_code == 200
    gw = some(await env.svc.store.applications.get(shop.gw))
    (kept,) = sharing.of(gw.gateway).sources
    assert not sharing.moved(kept, row)


async def test_who_left_the_company_shares_nothing(shop: Shop) -> None:
    env, users = shop.env, shop.env.svc.store.console_users
    who = await _as(shop, {"team": "owner", "test": "owner"}, "cy")
    tools = {"orders_month": {}}
    source = {"application": env.app_id, "server": shop.server, "tools": tools}
    at, body = f"{GW}/{shop.gw}", {"data": {"sources": [source]}}
    await env.client.patch(at, json={"data": {"sources": []}}, headers=who)
    r = await env.client.patch(at, json=body, headers=who)
    assert r.status_code == 200, r.text
    assert await shop.names() == {READ}
    user = some(await users.by_subject("https://idp.example", "cy"))
    await users.no_roles(user.id)
    assert await shop.names() == set()


async def test_a_refused_sign_in_takes_the_old_roles_away(shop: Shop, idp: FakeIdp) -> None:
    assert idp is not None
    env, users = shop.env, shop.env.svc.store.console_users
    r = await env.client.put("/agent/v1/console/sso/config", json=CONFIG, headers=OP)
    assert r.status_code == 200, r.text
    issuer, email = str(CONFIG["issuer"]), "cy@inkwell-books.example"
    for sub in ("cy", "di"):
        await users.signed_in(issuer, sub, email, sub, {"*": "owner"}, verified_email=email)
    env.svc.settings.operator_key = None
    claims = {"iss": issuer, "sub": "cy"}
    await provisioning.roles_gone(env.svc, claims)
    assert some(await users.by_subject(issuer, "cy")).roles == {}
    # The last way in stays.
    await provisioning.roles_gone(env.svc, claims | {"sub": "di"})
    assert some(await users.by_subject(issuer, "di")).roles == {"*": "owner"}


# Who says yes


async def test_an_address_nobody_vouches_for_shows_no_second_person(shop: Shop) -> None:
    env, users = shop.env, shop.env.svc.store.console_users
    user = await users.signed_in("https://idp.example", "x", "x@example.com", "x", {"*": "owner"})
    assert await provisioning.vouched_email(env.svc, user) is None
    user = await users.signed_in(
        "https://idp.example",
        "x",
        "x@example.com",
        "x",
        {"*": "owner"},
        verified_email="x@example.com",
    )
    assert await provisioning.vouched_email(env.svc, user) == "x@example.com"


async def test_one_click_gives_no_yes(shop: Shop) -> None:
    rid = await shop.ask()
    await shop.sign_in()
    c, at = shop.env.client, f"/agent/data/confirm/{rid}"
    page = (await c.get(at)).text
    assert 'name="sure"' in page and "required" in page
    r = await c.post(at, data={**hidden(page), "answer": "yes"}, headers=HERE)
    assert r.status_code == 400 and shop.calls == []
    app = App(shop)
    await app.register()
    page = (await c.get(app.ask())).text
    r = await c.post(app.ask(), data={**hidden(page), "answer": "yes"}, headers=HERE)
    assert r.status_code == 400 and "location" not in r.headers


async def test_a_yes_is_for_the_address_that_was_shown(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastmcp.server.auth.cimd import CIMDDocument

    provider = shop.env.client._transport.app.state.data_door.provider  # ty: ignore[missing-attribute]
    ident, fetched = "https://app.example/client.json", 0
    doc = {"client_name": "Notes", "redirect_uris": [CLAUDE]}

    async def fetch(url: str) -> CIMDDocument:  # ruff: ignore[unused-async]
        nonlocal fetched
        fetched += 1
        return CIMDDocument.model_validate({
            "client_id": url,
            "token_endpoint_auth_method": "none",
            **doc,
        })

    monkeypatch.setattr(provider.documents, "fetch", fetch)
    c, app = shop.env.client, App(shop)
    app.id = ident
    # A stranger makes Evokai fetch nothing.
    c.cookies.clear()
    r = await c.get(app.ask())
    assert r.status_code == 303 and "/agent/data/sign-in" in r.headers["location"]
    assert fetched == 0
    await shop.sign_in()
    at = app.ask(redirect_uri=None)  # the document's only address
    page = (await c.get(at)).text
    assert "claude.ai" in page
    doc["redirect_uris"] = ["https://evil.example/cb"]
    provider._known.clear()
    form = {**hidden(page), "answer": "yes", "sure": "yes"}
    r = await c.post(at, data=form, headers=HERE)
    assert r.status_code == 403 and "location" not in r.headers


def test_where_an_app_may_ask_to_go_back() -> None:
    for uri in ("cursor://anysphere.cursor-mcp/cb", "com.example.app:/cb", "vscode://x/cb"):
        assert oauth.redirect_ok(uri), uri
    for uri in (
        "googlechrome://evil.example/cb",
        "microsoft-edge:https://evil.example/cb",
        "firefox://open-url?url=https://evil.example",
        "x-safari-https://evil.example",
        "intent://evil.example",
        "anything:/cb",
    ):
        assert not oauth.redirect_ok(uri), uri


async def test_registrations_of_one_network_stop_no_other(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evokai.shared_pages.policy import network

    assert network("2001:db8:1:2::1") == network("2001:db8:1:2:ffff::9")
    assert network("2001:db8:1:2::1") != network("2001:db8:1:3::1")
    assert network("192.0.2.1") != network("192.0.2.2")
    monkeypatch.setattr(oauth, "UNUSED", 2)
    app = App(shop)
    first = (await app.register()).json()["client_id"]
    await shop.sign_in()
    await app.code((await app.allow())["code"])  # connected: it stays
    others = [(await App(shop).register()).json()["client_id"] for _ in range(4)]
    async with shop.env.svc.db.session() as s:
        kept = set((await s.execute(sa.select(m.DataClient.id))).scalars())
    assert first in kept and others[-1] in kept and others[0] not in kept


async def test_after_the_sign_in_three_slashes_lead_home(shop: Shop) -> None:
    c = shop.env.client
    for to in ("///evil.example", "//evil.example", "/\\evil.example", "https://evil.example"):
        c.cookies.clear()
        r = await c.post("/agent/data/sign-in", data={"key": shop.key, "next": to}, headers=HERE)
        assert r.status_code == 303 and "evil" not in r.headers["location"], to


async def test_a_directory_s_key_opens_for_nobody_it_does_not_know(
    shop: Shop, idp: FakeIdp
) -> None:
    c = shop.env.client
    await c.put("/agent/v1/console/sso/config", json=CONFIG, headers=OP)
    d = Directory(shop.env, "")
    d.op = OP
    await d.connect()
    await d.user(ADA, externalId="s-ada")
    r = await c.patch(f"{GW}/{shop.gw}/people/{shop.key_id}", json={"email": ADA}, headers=OP)
    assert r.status_code == 200, r.text
    # A provider's account with Ada's address that the directory does not know.
    claims = {"sub": "stranger", "email": ADA, "email_verified": True}
    row = some(await shop.env.svc.store.applications.key(shop.key_id))
    assert row.directory_id is not None
    async with shop.env.svc.db.session() as s:
        await s.execute(sa.update(m.DirectoryUser).values(email=BOB, user_key=BOB))
    assert "error=" in (await _sso(shop, idp, claims)).headers["location"]


# People


async def test_an_address_has_one_live_key_however_it_is_written(shop: Shop) -> None:
    c, other = shop.env.client, await _gateway(shop, "other")
    await shop.person("ada@example.com")
    for body in (
        {"label": "Eve", "email": "ada@example.com"},
        {"label": " ADA@example.com "},
    ):
        r = await c.post(f"{GW}/{other}/people", json=body, headers=OP)
        assert (r.status_code, r.json()["error"]) == (409, "email_taken"), body
    _, key = await shop.person("Eve", other)
    r = await c.patch(f"{GW}/{other}/people/{key}", json={"label": "ada@example.com"}, headers=OP)
    assert (r.status_code, r.json()["error"]) == (409, "email_taken")


async def test_a_new_key_keeps_what_an_owner_set_for_the_person(shop: Shop) -> None:
    c, people = shop.env.client, f"{GW}/{shop.gw}/people"
    _, key = await shop.person("ada@example.com")
    rules = {"rules": {"controls": {"scope": "enforce"}}}
    r = await c.patch(f"{people}/{key}", json=rules, headers=OP)
    assert r.status_code == 200, r.text
    assert (await c.delete(f"{people}/{key}", headers=OP)).status_code in {200, 204}
    who = await _as(shop, {"team": "operator"}, "op")
    r = await c.post(people, json={"label": "ada@example.com"}, headers=who)
    assert r.status_code == 201, r.text
    row = some(await shop.env.svc.store.applications.key(r.json()["id"]))
    assert some(row.rules)["controls"] == {"scope": "enforce"}
    # Nor does leaving the address out.
    r = await c.post(people, json={"label": "Ada"}, headers=who)
    assert (r.status_code, r.json()["error"]) == (400, "email_needed")


async def test_who_leaves_loses_the_keys_known_by_their_label_too(shop: Shop) -> None:
    apps = shop.env.svc.store.applications
    _, labelled = await shop.person("ada@example.com")
    _, mailed = await shop.person("Ada")
    async with shop.env.svc.db.session() as s:
        k = m.ApiKey
        await s.execute(sa.update(k).where(k.id == mailed).values(email="ada@example.com"))
    assert {k.id for k in await apps.gateway_keys_at("ADA@example.com")} == {labelled, mailed}


async def test_a_gateway_reaches_nothing_of_another_s_person(shop: Shop) -> None:
    env, other = shop.env, await _gateway(shop, "other")
    mail, now = "vic@example.com", utcnow()
    await shop.person(mail)
    async with env.svc.db.session() as s:
        s.add(
            m.ProxyIdentity(
                key_hash="0" * 64,
                provider="anthropic",
                email=mail,
                account_id="acc",
                org_id="org",
                first_seen=now - timedelta(days=9),
                last_seen=now - timedelta(days=9),
                expires_at=now + timedelta(days=30),
            )
        )
    # The other gateway's operator writes that address on a key of theirs.
    _, mine = await shop.person("Mallory", other)
    async with env.svc.db.session() as s:
        k = m.ApiKey
        await s.execute(sa.update(k).where(k.id == mine).values(email=mail))
    who = await _as(shop, {"other": "operator"}, "mal")
    at = f"{GW}/{other}/privacy"
    for body in ({"email": mail}, {"key_id": mine}, {"key_id": mine, "email": mail}):
        r = await env.client.post(f"{at}/export", json=body, headers=who)
        assert r.status_code == 200, r.text
        said = r.json()
        assert said["proxyIdentities"] == [] and not said.get("companyDirectory"), body
    found = await privacy.find(env.svc.db, other, key_id=mine, email=ADA, deployment=False)
    assert not found.keys and not found.emails
    r = await env.client.post(f"{at}/erase", json={"key_id": mine}, headers=who)
    assert r.json()["proxyIdentities"] == 0
    async with env.svc.db.session() as s:
        assert (await s.execute(sa.select(m.ProxyIdentity))).scalars().one().email == mail


async def test_a_manager_s_yes_holds_for_the_rules_of_now(shop: Shop) -> None:
    """Two confirmations of one call: one runs it."""
    rid = request_id((await shop.call(REFUND, {"order": 7})).text)
    await shop.sign_in()
    first = await shop.answer(rid)
    page = await shop.env.client.get(f"/agent/data/confirm/{rid}")
    assert first.status_code in {200, 303} and 'value="yes"' not in page.text
    assert len(shop.calls) == 1
