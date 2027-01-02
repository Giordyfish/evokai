"""The sign-in of the data door: OAuth 2.1 for the apps, the pages for the person."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

import httpx
import pytest
import sqlalchemy as sa

from evokai.core.util import utcnow
from evokai.data_door import oauth
from evokai.db import models as m
from evokai.mcp.client import McpClient
from tests.conftest import Env
from tests.some import some
from tests.test_console_sso import CONFIG, FakeIdp, idp
from tests.test_data_door import (
    GW,
    HERE,
    OP,
    READ,
    REFUND,
    URL,
    Shop,
    hidden,
    make,
    request_id,
    serving,
)
from tests.test_scim import ADA, BOB, Directory

__all__ = ["idp"]
CLAUDE = "https://claude.ai/api/mcp/auth_callback"
RESOURCE = "http://evokai/agent/mcp/data"
AUTHORIZE, TOKEN = "/agent/oauth/authorize", "/agent/oauth/token"


class App:
    """An AI app that signs in: what a real one does, step by step."""

    def __init__(self, shop: Shop, redirect: str = CLAUDE) -> None:
        self.shop, self.http, self.redirect = shop, shop.env.client, redirect
        self.id, self.secret = "", None
        self.verifier = secrets.token_urlsafe(48)
        self.tokens: dict[str, Any] = {}

    async def register(self, **body: Any) -> httpx.Response:
        sent = {
            "client_name": "Claude",
            "redirect_uris": [self.redirect],
            "token_endpoint_auth_method": "none",
            **body,
        }
        r = await self.http.post("/agent/oauth/register", json=sent)
        if r.status_code == 201:
            self.id, self.secret = r.json()["client_id"], r.json().get("client_secret")
        return r

    def ask(self, **changes: str | None) -> str:
        digest = hashlib.sha256(self.verifier.encode()).digest()
        q = {
            "response_type": "code",
            "client_id": self.id,
            "redirect_uri": self.redirect,
            "state": "s-1",
            "scope": "data",
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            "resource": RESOURCE,
            **changes,
        }
        return f"{AUTHORIZE}?{urlencode({k: v for k, v in q.items() if v is not None})}"

    async def allow(self, yes: bool = True, **changes: str | None) -> dict[str, str]:
        """The person presses a button: what comes back to the app."""
        at = self.ask(**changes)
        page = await self.http.get(at)
        assert page.status_code == 200, page.text
        form = {**hidden(page.text), "answer": "yes" if yes else "no", "sure": "yes"}
        r = await self.http.post(at, data=form, headers=HERE)
        assert r.status_code == 303, r.text
        assert r.headers["location"].startswith(self.redirect)
        return dict(parse_qsl(urlsplit(r.headers["location"]).query))

    async def trade(self, **form: str) -> httpx.Response:
        sent = {"client_id": self.id, **({"client_secret": self.secret} if self.secret else {})}
        return await self.http.post(TOKEN, data={**sent, **form})

    async def code(self, code: str, **changes: str) -> httpx.Response:
        r = await self.trade(**{
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect,
            "code_verifier": self.verifier,
            "resource": RESOURCE,
            **changes,
        })
        if r.status_code == 200:
            self.tokens = r.json()
        return r

    async def refresh(self, token: str | None = None, **changes: str) -> httpx.Response:
        return await self.trade(**{
            "grant_type": "refresh_token",
            "refresh_token": token or self.tokens["refresh_token"],
            "resource": RESOURCE,
            **changes,
        })

    async def connect(self) -> App:
        """Everything, for a person signed in already."""
        assert (await self.register()).status_code == 201
        assert (await self.code((await self.allow())["code"])).status_code == 200
        return self

    def mcp(self, token: str | None = None) -> McpClient:
        sent = {"Authorization": f"Bearer {token or self.tokens['access_token']}"}
        return McpClient("data", URL, self.http, sent)

    async def status(self, token: str | None = None) -> int:
        r = await self.http.post(
            "/agent/mcp/data",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={
                "Authorization": f"Bearer {token or self.tokens['access_token']}",
                "Accept": "application/json, text/event-stream",
            },
        )
        return r.status_code


@pytest.fixture
async def shop(env: Env) -> AsyncIterator[Shop]:
    async with serving(env):
        made = await make(env)
        r = await made.share({"orders_month": {}, "order_refund": {}})
        assert r.status_code == 200, r.text
        yield made


# The documents


async def test_every_place_a_client_looks_for_the_documents(shop: Shop) -> None:
    c = shop.env.client
    for path in (
        "/.well-known/oauth-authorization-server/agent",
        "/.well-known/openid-configuration/agent",
        "/agent/.well-known/oauth-authorization-server",
        "/agent/.well-known/openid-configuration",
    ):
        doc = (await c.get(path)).json()
        assert doc["issuer"] == "http://evokai/agent", path
        assert doc["code_challenge_methods_supported"] == ["S256"]
        assert "none" in doc["token_endpoint_auth_methods_supported"]
        assert doc["authorization_response_iss_parameter_supported"] is True
        assert doc["client_id_metadata_document_supported"] is True
    r = await c.post("/agent/mcp/data", json={})
    found = re.search(r'resource_metadata="([^"]+)"', r.headers["www-authenticate"])
    assert r.status_code == 401 and found
    for path in (
        "/.well-known/oauth-protected-resource/agent/mcp/data",
        "/.well-known/oauth-protected-resource",
        found.group(1),
    ):
        doc = (await c.get(path)).json()
        assert doc["resource"] == RESOURCE, path
        assert doc["authorization_servers"] == ["http://evokai/agent"]


async def test_the_public_address_wins_over_the_requests_host(shop: Shop) -> None:
    shop.env.svc.settings.public_url = "https://ai.example.com/agent"
    r = await shop.env.client.get("/agent/.well-known/oauth-authorization-server")
    assert r.json()["token_endpoint"] == "https://ai.example.com/agent/oauth/token"


# The whole way


async def test_a_person_connects_an_app_and_uses_it_as_themselves(shop: Shop) -> None:
    app = App(shop)
    assert (await app.register()).status_code == 201
    # Nobody is signed in: the page sends them to sign in, and back to the same request.
    shop.env.client.cookies.clear()
    r = await shop.env.client.get(app.ask())
    assert r.status_code == 303
    to = urlsplit(r.headers["location"])
    assert to.path == "/agent/data/sign-in" and not to.netloc
    goto = parse_qs(to.query)["next"][0]
    assert goto == app.ask()
    r = await shop.env.client.post(
        "/agent/data/sign-in", data={"key": shop.key, "next": goto}, headers=HERE
    )
    assert r.status_code == 303 and r.headers["location"] == goto
    page = await shop.env.client.get(goto)
    for shown in ("Claude", "claude.ai", "orders_month", "order_refund", "after you confirm"):
        assert shown in page.text, shown
    csp = page.headers["content-security-policy"]
    assert "form-action 'self' https://claude.ai;" in csp + ";" and "frame-ancestors 'none'" in csp
    assert page.headers["x-frame-options"] == "DENY"

    back = await app.allow()
    assert back["state"] == "s-1" and back["iss"] == "http://evokai/agent"
    r = await app.code(back["code"])
    assert r.status_code == 200 and r.json()["token_type"] == "Bearer"
    assert r.json()["expires_in"] == 900 and r.headers["cache-control"] == "no-store"
    assert {t.name for t in await app.mcp().list_tools()} == {READ, REFUND, "check_request"}
    assert (await app.mcp().call_tool(READ, {})).ok
    rows = await shop.env.svc.store.gateway.recent(shop.gw, data=True)
    assert (rows[0].person, rows[0].surface) == ("Ada Example", "claude")
    # Only hashes are kept.
    async with shop.env.svc.db.session() as s:
        kept = [
            json.dumps([t.hash, t.details])
            for t in (await s.execute(sa.select(m.DataToken))).scalars()
        ]
    for token in (app.tokens["access_token"], app.tokens["refresh_token"], back["code"]):
        assert kept and not any(token in row for row in kept)


async def test_a_confirmation_belongs_to_the_app_that_asked(shop: Shop) -> None:
    await shop.sign_in()
    one, two = await App(shop).connect(), await App(shop).connect()
    rid = request_id((await one.mcp().call_tool(REFUND, {"order": 1})).text)
    assert "unknown" in (await two.mcp().call_tool("check_request", {"id": rid})).text
    assert "unknown" in (await shop.call("check_request", {"id": rid})).text
    await shop.sign_in()
    assert (await shop.answer(rid)).status_code == 200
    assert (await one.mcp().call_tool("check_request", {"id": rid})).ok
    # A connection that is removed takes its waiting calls with it.
    rid = request_id((await two.mcp().call_tool(REFUND, {"order": 2})).text)
    page = await shop.env.client.get(f"/agent/data/confirm/{rid}")
    connection = await shop.env.svc.store.door.connections(key_id=shop.key_id)
    await shop.env.svc.store.door.remove(connection[0].id)
    form = {**hidden(page.text), "answer": "yes", "sure": "yes"}
    r = await shop.env.client.post(f"/agent/data/confirm/{rid}", data=form, headers=HERE)
    assert r.status_code == 409 and len(shop.calls) == 1


async def test_the_person_says_no(shop: Shop) -> None:
    await shop.sign_in()
    app = App(shop)
    await app.register()
    back = await app.allow(yes=False)
    assert back["error"] == "access_denied" and back["state"] == "s-1" and "code" not in back


# What must not pass


async def test_nothing_redirects_before_a_signed_in_person_answers(shop: Shop) -> None:
    """No open redirect: a wrong request is a page here, whatever address it names."""
    await shop.sign_in()
    app = App(shop)
    await app.register()
    evil = "https://evil.example/cb"
    for changes in (
        {"redirect_uri": evil},
        {"redirect_uri": f"{CLAUDE}/x"},
        {"redirect_uri": f"{CLAUDE}?a=1"},
        {"redirect_uri": CLAUDE.replace("https", "http")},
        {"redirect_uri": "https://claude.ai@evil.example/api/mcp/auth_callback"},
        {"redirect_uri": "https://CLAUDE.ai/api/mcp/auth_callback"},
        {"client_id": "nobody"},
        {"response_type": "token"},
        {"code_challenge_method": "plain"},
        {"code_challenge_method": None},
        {"code_challenge": None},
        {"code_challenge": "short"},
        {"resource": "https://other.example/mcp"},
    ):
        for method in ("GET", "POST"):
            r = await shop.env.client.request(method, app.ask(**changes), headers=HERE)
            assert r.status_code == 400 and "location" not in r.headers, (method, changes)
    r = await shop.env.client.get(app.ask() + "&redirect_uri=" + evil)
    assert r.status_code == 400  # a parameter said twice
    # Allowing needs the form of the page, for exactly what the page showed.
    r = await shop.env.client.post(app.ask(), data={"answer": "yes"}, headers=HERE)
    assert r.status_code == 403
    form = {**hidden((await shop.env.client.get(app.ask())).text), "answer": "yes", "sure": "yes"}
    r = await shop.env.client.post(app.ask(state="s-2"), data=form, headers=HERE)
    assert r.status_code == 403
    r = await shop.env.client.post(app.ask(), data=form, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


async def test_after_the_sign_in_only_a_page_of_ours(shop: Shop) -> None:
    for goto in (
        "https://evil.example",
        "//evil.example/agent/data",
        "/\\evil.example",
        "/agent/data/../../x",
        "/agent/admin/",
        "/agent/data/confirm/..%2f..%2fx",
        "javascript:alert(1)",
        "/agent/data\r\nX: 1",
    ):
        shop.env.client.cookies.clear()
        r = await shop.env.client.post(
            "/agent/data/sign-in", data={"key": shop.key, "next": goto}, headers=HERE
        )
        assert r.status_code == 303 and r.headers["location"] == "/agent/data", goto


async def test_where_a_sign_in_may_go_back_to(shop: Shop) -> None:
    app = App(shop)
    for uri in (
        "http://example.com/cb",
        "https://*.example.com/cb",
        "https://user@example.com/cb",
        "https://example.com/cb#x",
        "javascript:alert(1)",
        "data:text/html,x",
        "http://localhost.evil.example/cb",
    ):
        r = await app.register(redirect_uris=[uri])
        assert r.status_code == 400, uri
    for uri in ("http://127.0.0.1:1234/cb", "http://localhost/cb", "cursor://cb/mcp"):
        assert (await app.register(redirect_uris=[uri])).status_code == 201, uri


async def test_a_program_on_the_computer_takes_any_port(shop: Shop) -> None:
    await shop.sign_in()
    app = App(shop, "http://127.0.0.1:1234/callback")
    await app.register(client_name="Claude Code")
    app.redirect = "http://127.0.0.1:55001/callback"
    page = await shop.env.client.get(app.ask())
    assert "a program on this computer" in page.text
    assert (await app.code((await app.allow())["code"])).status_code == 200
    for other in ("http://127.0.0.1:55001/other", "http://localhost:55001/callback"):
        assert (await shop.env.client.get(app.ask(redirect_uri=other))).status_code == 400


async def test_an_unknown_address_is_said_and_its_name_is_not_trusted(shop: Shop) -> None:
    await shop.sign_in()
    app = App(shop, "https://evil.example/cb")
    await app.register(client_name="Claude <b>\u202eofficial</b>")
    page = (await shop.env.client.get(app.ask())).text
    assert "does not know this address" in page and "evil.example" in page
    assert "<b>" not in page and "\u202e" not in page


async def test_pkce_the_code_and_the_app_must_agree(shop: Shop) -> None:
    await shop.sign_in()
    app, other = App(shop), App(shop)
    await app.register()
    await other.register()
    code = (await app.allow())["code"]
    assert (await app.code(code, code_verifier="x" * 50)).json()["error"] == "invalid_grant"
    assert (await app.code(code, client_id=other.id)).json()["error"] == "invalid_grant"
    r = await app.code(code, redirect_uri="https://claude.ai/other")
    assert r.status_code == 400
    r = await app.code(code, resource="https://other.example/mcp")
    assert r.json()["error"] == "invalid_target"
    assert (await app.code(code)).status_code == 200
    # Late: a code lasts two minutes.
    code = (await app.allow())["code"]
    await expire(shop, "code")
    assert (await app.code(code)).json()["error"] == "invalid_grant"


async def expire(shop: Shop, kind: str) -> None:
    async with shop.env.svc.db.session() as s:
        t = m.DataToken
        past = utcnow() - timedelta(seconds=5)
        await s.execute(sa.update(t).where(t.kind == kind).values(expires_at=past))


async def test_a_code_used_twice_ends_what_it_gave(shop: Shop) -> None:
    await shop.sign_in()
    app = App(shop)
    await app.register()
    code = (await app.allow())["code"]
    assert (await app.code(code)).status_code == 200
    assert await app.status() == 200
    assert (await app.code(code)).json()["error"] == "invalid_grant"
    assert await app.status() == 401
    assert (await app.refresh()).json()["error"] == "invalid_grant"


async def test_refresh_tokens_rotate_and_a_second_use_ends_the_connection(shop: Shop) -> None:
    await shop.sign_in()
    app = await App(shop).connect()
    first = app.tokens
    r = await app.refresh(resource="https://other.example/mcp")
    assert r.json()["error"] == "invalid_target"
    second = (await app.refresh()).json()
    assert second["refresh_token"] != first["refresh_token"]
    assert await app.status(second["access_token"]) == 200
    # Somebody else's app cannot use it.
    other = App(shop)
    await other.register()
    r = await other.refresh(second["refresh_token"])
    assert r.json()["error"] == "invalid_grant"
    # The old one again: a copy is around, so everything of this connection ends.
    assert (await app.refresh(first["refresh_token"])).json()["error"] == "invalid_grant"
    assert await app.status(second["access_token"]) == 401
    assert (await app.refresh(second["refresh_token"])).json()["error"] == "invalid_grant"


async def test_a_token_is_worth_something_only_here_and_only_in_time(shop: Shop) -> None:
    await shop.sign_in()
    app = await App(shop).connect()
    assert await app.status() == 200
    assert await app.status(app.tokens["refresh_token"]) == 401
    # Nowhere else in Evokai.
    for path in ("/agent/v1/admin/gateways", "/agent/v1/console/me", "/agent/mcp/admin"):
        r = await shop.env.client.get(
            path, headers={"Authorization": f"Bearer {app.tokens['access_token']}"}
        )
        assert r.status_code in (401, 403, 404, 405), path
    # Not at another address (the audience is this resource).
    shop.env.svc.settings.public_url = "https://ai.example.com/agent"
    assert await app.status() == 401
    shop.env.svc.settings.public_url = None
    assert await app.status() == 200
    await expire(shop, "access")
    assert await app.status() == 401
    assert (await app.refresh()).status_code == 200


async def test_revoking_the_key_ends_every_connection_at_once(shop: Shop) -> None:
    await shop.sign_in()
    app = await App(shop).connect()
    store = shop.env.svc.store.applications
    # Whoever revokes it, even without passing through the console's route.
    await store.revoke_key(shop.gw, shop.key_id)
    assert await app.status() == 401
    assert (await app.refresh()).json()["error"] == "invalid_grant"
    await shop.env.svc.store.door.purge()
    assert await shop.env.svc.store.door.connections(gateway_id=shop.gw) == []


async def test_the_person_the_manager_and_the_app_can_end_a_connection(shop: Shop) -> None:
    await shop.sign_in()
    c = shop.env.client
    apps = [await App(shop).connect() for _ in range(3)]
    # The app gives its token back.
    r = await c.post(
        "/agent/oauth/revoke",
        data={"client_id": apps[1].id, "token": apps[0].tokens["access_token"]},
    )
    assert r.status_code == 200 and await apps[0].status() == 200  # not this app's token
    r = await c.post(
        "/agent/oauth/revoke",
        data={"client_id": apps[0].id, "token": apps[0].tokens["refresh_token"]},
    )
    assert r.status_code == 200 and await apps[0].status() == 401
    # The person, from their page.
    page = (await c.get("/agent/data")).text
    assert page.count('name="id"') == 2
    ids = re.findall(r'name="id" value="([^"]+)"', page)
    form = {**hidden(page), "id": ids[0]}
    assert (
        await c.post("/agent/data/remove", data={"id": ids[0]}, headers=HERE)
    ).status_code == 403
    assert (await c.post("/agent/data/remove", data=form, headers=HERE)).status_code == 303
    assert sorted([await apps[1].status(), await apps[2].status()]) == [200, 401]
    # A manager, from the console; another gateway's name does not reach it.
    left = (await c.get(f"{GW}/{shop.gw}/data", headers=OP)).json()["connections"]
    assert [(x["person"], x["app"], x["known"]) for x in left] == [("Ada Example", "Claude", True)]
    other = {"slug": "other", "name": "Other", "providers": ["anthropic"]}
    gid = (await c.post(GW, json=other, headers=OP)).json()["id"]
    at = f"data/connections/{left[0]['id']}"
    assert (await c.delete(f"{GW}/{gid}/{at}", headers=OP)).status_code == 404
    assert (await c.delete(f"{GW}/{shop.gw}/{at}", headers=OP)).status_code == 200
    assert [await a.status() for a in apps] == [401, 401, 401]


async def test_an_app_with_a_secret_must_send_it(shop: Shop) -> None:
    await shop.sign_in()
    app = App(shop)
    r = await app.register(token_endpoint_auth_method="client_secret_basic")
    assert r.json()["token_endpoint_auth_method"] == "client_secret_post"
    code = (await app.allow())["code"]
    secret, app.secret = app.secret, None
    assert (await app.code(code)).status_code == 401
    app.secret = "wrong"
    assert (await app.code(code)).status_code == 401
    app.secret = secret
    assert (await app.code(code)).status_code == 200


async def test_registrations_and_wrong_keys_are_limited(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oauth, "REGISTRATIONS", 2)
    app = App(shop)
    assert [(await app.register()).status_code for _ in range(3)] == [201, 201, 429]
    at, c = "/agent/data/sign-in", shop.env.client
    c.cookies.clear()
    for _ in range(10):
        r = await c.post(at, data={"key": "evk_gw_aaaa_bbbb"}, headers=HERE)
        assert r.status_code == 400
    r = await c.post(at, data={"key": "evk_gw_aaaa_bbbb"}, headers=HERE)
    assert r.status_code == 429
    # Somebody else's wrong keys keep nobody out.
    r = await c.post(at, data={"key": shop.key}, headers=HERE)
    assert r.status_code == 303


async def test_a_blocked_app_cannot_be_allowed(shop: Shop) -> None:
    r = await shop.env.client.patch(
        f"{GW}/{shop.gw}", json={"blocked_tools": ["claude"]}, headers=OP
    )
    assert r.status_code == 200
    await shop.sign_in()
    app = App(shop)
    await app.register()
    page = (await shop.env.client.get(app.ask())).text
    assert "not allowed for you" in page and 'value="yes"' not in page
    assert (await app.allow())["error"] == "access_denied"


# Client id metadata documents


async def test_an_app_known_by_its_own_document(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastmcp.server.auth.cimd import CIMDDocument, CIMDFetchError

    provider = shop.env.client._transport.app.state.data_door.provider  # ty: ignore[missing-attribute]
    ident = "https://claude.ai/oauth/client.json"
    docs = {ident: [CLAUDE], "https://wild.example/client.json": ["https://*.example/cb"]}

    async def fetch(url: str) -> CIMDDocument:  # ruff: ignore[unused-async]
        if url not in docs:
            raise CIMDFetchError("no")
        return CIMDDocument.model_validate({
            "client_id": url,
            "client_name": "Claude",
            "redirect_uris": docs[url],
            "token_endpoint_auth_method": "none",
        })

    monkeypatch.setattr(provider.documents, "fetch", fetch)
    await shop.sign_in()
    app = App(shop)
    app.id = ident
    assert (await app.code((await app.allow())["code"])).status_code == 200
    assert await app.status() == 200
    assert (await app.refresh()).status_code == 200
    for unknown in ("https://wild.example/client.json", "https://gone.example/client.json"):
        assert (await shop.env.client.get(app.ask(client_id=unknown))).status_code == 400


# The company's sign-in


async def _sso(shop: Shop, idp: FakeIdp, claims: dict[str, Any]) -> httpx.Response:
    """Sign in with the work account, from an app's request."""
    c = shop.env.client
    c.cookies.clear()
    r = await c.get("/agent/data/sign-in/sso", params={"next": "/agent/data"})
    assert r.status_code == 302 and r.headers["location"].startswith("http://idp.test/authorize")
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    idp.codes["c1"] = {
        "claims": {"sub": "u1", "amr": ["mfa"], **claims},
        "nonce": q["nonce"],
        "challenge": q["code_challenge"],
        "redirect_uri": q["redirect_uri"],
    }
    return await c.get("/agent/v1/console/sso/callback", params={"code": "c1", "state": q["state"]})


async def test_the_work_account_signs_the_person_in_and_not_in_the_console(
    shop: Shop, idp: FakeIdp
) -> None:
    c = shop.env.client
    ada = {"email": "ada@inkwell-books.example", "email_verified": True}
    r = await _sso(shop, idp, ada)
    assert "error=unknown_person" in r.headers["location"]  # no gateway knows this e-mail
    r = await c.patch(
        f"{GW}/{shop.gw}/people/{shop.key_id}", json={"email": ada["email"]}, headers=OP
    )
    assert r.status_code == 200
    r = await _sso(shop, idp, ada)
    assert r.headers["location"] == "/agent/data"
    assert "evokai_console=" not in r.headers.get("set-cookie", "")
    page = await c.get("/agent/data")
    assert page.status_code == 200 and "Ada Example" in page.text
    assert (await c.get("/agent/v1/console/me")).status_code == 401
    # The e-mail moves to nobody: the sign-in ends with it.
    await c.patch(
        f"{GW}/{shop.gw}/people/{shop.key_id}", json={"email": "bo@example.com"}, headers=OP
    )
    assert (await c.get("/agent/data")).status_code == 303
    # Only an e-mail the provider vouches for, an allowed one, and with the second step.
    await c.patch(f"{GW}/{shop.gw}/people/{shop.key_id}", json={"email": ada["email"]}, headers=OP)
    for claims, code in (
        (ada | {"email_verified": False}, "email_unverified"),
        ({"email": ada["email"]}, "email_unverified"),
        (ada | {"email": "ada@evil.example"}, "not_allowed"),
        (ada | {"amr": ["pwd"]}, "mfa_required"),
    ):
        r = await _sso(shop, idp, claims)
        assert f"error={code}" in r.headers["location"], claims
        assert (await c.get("/agent/data")).status_code == 303


async def test_an_email_nobody_verified_gives_nobody_anothers_key(shop: Shop, idp: FakeIdp) -> None:
    c = shop.env.client
    config = {**CONFIG, "unverified_email": True}
    r = await c.put("/agent/v1/console/sso/config", json=config, headers=OP)
    assert r.status_code == 200, r.text
    d = Directory(shop.env, "")
    d.op = OP
    await d.connect()
    ada, bob = await d.user(ADA, externalId="s-ada"), await d.user(BOB, externalId="s-bob")
    people, apps = f"{GW}/{shop.gw}/people", shop.env.svc.store.applications
    r = await c.patch(f"{people}/{shop.key_id}", json={"email": ADA}, headers=OP)
    assert r.status_code == 200, r.text
    assert some(await apps.key(shop.key_id)).directory_id == ada["id"]
    # Bob writes Ada's address in his account.
    said = {"sub": "s-bob", "email": ADA}
    r = await _sso(shop, idp, said)
    assert "error=unknown_person" in r.headers["location"]
    assert some(await apps.key(shop.key_id)).directory_id == ada["id"]
    r = await _sso(shop, idp, {"sub": "s-ada", "email": ADA})
    assert r.headers["location"] == "/agent/data"
    # A key nobody has: only of who has its address.
    async with shop.env.svc.store.db.session() as s:
        key = m.ApiKey
        await s.execute(sa.update(key).where(key.id == shop.key_id).values(directory_id=None))
    assert "error=unknown_person" in (await _sso(shop, idp, said)).headers["location"]
    assert some(await apps.key(shop.key_id)).directory_id is None
    await _sso(shop, idp, {"sub": "s-ada", "email": ADA})
    assert some(await apps.key(shop.key_id)).directory_id == ada["id"] != bob["id"]


async def test_where_people_have_an_account_a_copied_key_does_not_sign_in(
    shop: Shop, idp: FakeIdp
) -> None:
    assert CONFIG["require_mfa"] and idp
    c = shop.env.client
    c.cookies.clear()
    await shop.sign_in()  # no e-mail on this key: the key is all this person has
    c.cookies.clear()
    await c.patch(
        f"{GW}/{shop.gw}/people/{shop.key_id}",
        json={"email": "ada@inkwell-books.example"},
        headers=OP,
    )
    r = await c.post("/agent/data/sign-in", data={"key": shop.key}, headers=HERE)
    assert r.status_code == 400 and "work account" in r.text
    assert "set-cookie" not in r.headers
