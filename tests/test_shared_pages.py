"""An agent's page that opens with a link: who may make it, who may use it, and within what."""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import sqlalchemy as sa

from evokai.api import shared_page_routes as routes
from evokai.core.errors import Unauthorized
from evokai.core.security import hash_secret
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.grants import grants_of
from evokai.identity.roles import required
from evokai.main import create_app
from evokai.shared_pages import policy
from tests.conftest import ORIGIN, Env
from tests.test_console_sso import CONSOLE, FakeIdp, _person, idp

__all__ = ["idp"]

PAGES = "/agent/v1/admin/shared-pages"
PERSON = "ada" + chr(64) + "inkwell-books.example"


@pytest.fixture(autouse=True)
def _one_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """The limits' hour and day do not turn during a test."""
    start = time.time()

    class Clock:
        time = staticmethod(lambda: start)

    monkeypatch.setattr(policy, "time", Clock)


def _admin(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


async def _grant(env: Env, on: bool = True) -> None:
    r = await env.client.patch(
        "/agent/v1/admin/grants",
        json={"changes": [{"kind": "channel", "name": "page", "value": on}]},
        headers=_admin(env),
    )
    assert r.status_code == 200, r.text


async def _share(env: Env, **body: Any) -> dict[str, Any]:
    await _grant(env)
    r = await env.client.post(PAGES, json={"agent": "helper", **body}, headers=_admin(env))
    assert r.status_code == 201, r.text
    return r.json()


def _link(page: dict[str, Any]) -> str:
    return page["url"].split("#")[1]


def _visitor(env: Env, address: str = "") -> httpx.AsyncClient:
    """A browser of its own: another cookie jar on the same service, from its own address."""
    transport = env.client._transport
    if address:
        assert isinstance(transport, httpx.ASGITransport)
        transport = httpx.ASGITransport(app=transport.app, client=(address, 1234))
    return httpx.AsyncClient(transport=transport, base_url="http://evokai")


async def _open(browser: httpx.AsyncClient, page: dict[str, Any], **body: Any) -> httpx.Response:
    return await browser.post("/agent/v1/pages/session", json={"link": _link(page), **body})


async def _token(browser: httpx.AsyncClient, page: dict[str, Any], **body: Any) -> dict[str, Any]:
    r = await _open(browser, page, **body)
    assert r.status_code == 200, r.text
    return r.json()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Origin": "http://evokai"}


async def _say(browser: httpx.AsyncClient, token: str, text: str = "Hi") -> httpx.Response:
    return await browser.post("/agent/v1/session/chat", json={"text": text}, headers=_bearer(token))


async def test_nothing_is_shared_until_it_is_granted_and_made(env: Env) -> None:
    r = await env.client.post(PAGES, json={"agent": "helper"}, headers=_admin(env))
    assert (r.status_code, r.json()["error"]) == (403, "channel_not_granted")
    r = await env.client.get(PAGES, headers=_admin(env))
    assert r.json() == {"items": [], "granted": False, "sso": False}


async def test_only_an_owner_shares_and_changes_a_page(env: Env) -> None:
    page = await _share(env)
    for method, path in (("POST", PAGES), ("PATCH", f"{PAGES}/{page['id']}"), ("GET", PAGES)):
        for key, status in (("x", 401), (env.server_key, 403)):
            r = await env.client.request(
                method, path, json={"agent": "helper"}, headers={"Authorization": f"Bearer {key}"}
            )
            assert r.status_code == status
    assert required("POST", "/v1/admin/shared-pages") == "owner"
    assert required("PATCH", "/v1/admin/shared-pages/{page_id}") == "owner"
    assert required("DELETE", "/v1/admin/shared-pages/{page_id}") == "operator"


async def test_the_link_is_said_once_and_only_its_hash_is_kept(env: Env) -> None:
    page = await _share(env, title="Ask the shop")
    link = _link(page)
    assert len(link) >= 43 and "/agent/p/#" in page["url"]
    r = await env.client.get(PAGES, headers=_admin(env))
    assert link not in r.text and r.json()["items"][0]["title"] == "Ask the shop"
    row = await env.svc.store.shared_pages.get(env.app_id, page["id"])
    assert row is not None and row.token_hash == hash_secret(link)
    entries = await env.svc.store.audit.query(env.app_id, action="page.create", limit=5)
    assert len(entries) == 1 and link not in str(entries[0].after)


async def test_a_visitor_talks_and_another_never_reaches_the_conversation(env: Env) -> None:
    page = await _share(env)
    second = await _share(env)
    env.script.add("function:primary", ["Hello."])
    async with _visitor(env) as one, _visitor(env) as two:
        mine = await _token(one, page)
        assert "Hello." in (await _say(one, mine["token"], "My order is 42")).text
        await env.settled(mine["conversationId"])
        cookie = next(iter(one.cookies.jar))
        assert cookie.has_nonstandard_attr("HttpOnly") and cookie.path == "/agent/v1/pages"

        # The same browser goes on with it, another one gets a conversation of its own.
        again = await _token(one, page, conversationId=mine["conversationId"])
        assert again["conversationId"] == mine["conversationId"] and not again["restarted"]
        other = await _token(two, page, conversationId=mine["conversationId"])
        assert other["restarted"] and other["conversationId"] != mine["conversationId"]
        r = await two.get("/agent/v1/session/conversation", headers=_bearer(other["token"]))
        assert r.json()["messages"] == []

        # The cookie of another page, or a changed one, is nobody's.
        name = f"evokai_page_{second['id'].replace('-', '')[:12]}"
        head, body, _ = (cookie.value or "").split(".")
        for value in (cookie.value or "", f"{head}.{body}.AAAA"):
            two.cookies.clear()
            two.cookies.set(name, value, path="/agent")
            r = await _token(two, second, conversationId=mine["conversationId"])
            assert r["restarted"]


@pytest.mark.parametrize("how", ["unknown", "revoked", "expired", "grant", "agent"])
async def test_a_link_that_opens_nothing_says_the_same_whatever_the_reason(
    env: Env, how: str
) -> None:
    page = await _share(env)
    link = _link(page)
    async with _visitor(env) as browser:
        mine = await _token(browser, page)
        if how == "unknown":
            link = "x" * 43
        elif how == "revoked":
            r = await env.client.delete(f"{PAGES}/{page['id']}", headers=_admin(env))
            assert r.status_code == 204
        elif how == "expired":
            past = {"expires_at": utcnow() - timedelta(seconds=1)}
            await env.svc.store.shared_pages.update(env.app_id, page["id"], past)
            await env.svc.auth.forget_pages()
        elif how == "grant":
            await _grant(env, on=False)
        else:
            await env.svc.store.shared_pages.update(env.app_id, page["id"], {"agent": "gone"})
        for path in ("view", "session", "sign-in", "sign-out"):
            r = await browser.post(f"/agent/v1/pages/{path}", json={"link": link})
            assert (r.status_code, r.json()["error"]) == (404, "page_closed")
        if how in {"revoked", "expired", "grant"}:
            # What was already open ends with the link.
            assert "no longer shared" in (await _say(browser, mine["token"])).text


async def test_a_page_session_reaches_only_the_pages_routes(env: Env) -> None:
    page = await _share(env)
    async with _visitor(env) as browser:
        token = (await _token(browser, page))["token"]
        for method, path in (
            ("POST", "/connections/github/start"),
            ("GET", "/memories"),
            ("POST", "/memory-consent"),
            ("POST", "/bug-reports"),
            ("POST", "/exit"),
            ("POST", "/agui"),
        ):
            r = await browser.request(
                method, f"/agent/v1/session{path}", json={}, headers=_bearer(token)
            )
            assert (r.status_code, r.json()["error"]) == (403, "page_route"), path
        # The chat asks which providers the person may connect: none, whatever is granted.
        r = await env.client.patch(
            "/agent/v1/admin/grants",
            json={"changes": [{"kind": "connection", "name": "github", "value": True}]},
            headers={"Authorization": f"Bearer {env.admin_key}"},
        )
        assert r.status_code == 200, r.text
        r = await browser.get("/agent/v1/session/connections", headers=_bearer(token))
        assert (r.status_code, r.json()) == (200, {"connections": []})
        info = (await browser.get("/agent/v1/session", headers=_bearer(token))).json()
        assert (info["memory"], info["attachments"], info["developer"]) == (None, None, False)


def test_every_route_of_a_page_exists(env: Env) -> None:
    paths = create_app(env.svc.settings, env.svc).openapi()["paths"]
    there = {(x.upper(), p.removeprefix("/agent")) for p, item in paths.items() for x in item}
    assert there >= policy.ROUTES


async def test_a_visitor_uses_nothing_that_acts_as_a_person(env: Env) -> None:
    page = await _share(env)
    app = await env.svc.store.applications.get(env.app_id)
    async with _visitor(env) as browser:
        token = (await _token(browser, page))["token"]
    claims = env.svc.keyring.verify(token)
    assert app is not None
    grants = await grants_of(env.svc.store, app)

    async def offered() -> set[str]:
        left = await policy.admit(env.svc.store, env.svc.shared, claims, grants)
        assert not left.connection("github") and not left.attachments()
        agent = await env.svc.agents.active(env.app_id, "helper")
        box = await env.svc.mcp.toolbox(env.app_id, agent, None, left, subject=claims.subject)
        return {t.name for t in box.tools}

    # The server takes the person's own credential: a visitor has none.
    assert await offered() == set()
    # With the application's own secret its tools are there, the ones that change data only where
    # the page allows them.
    async with env.svc.db.session() as s:
        for row in (await s.execute(sa.select(m.McpServerRecord))).scalars():
            row.auth, row.secret_encrypted = "secret", env.svc.keyring.encrypt("app-secret")
    env.svc.mcp.forget(env.app_id)
    reads = await offered()
    r = await env.client.patch(f"{PAGES}/{page['id']}", json={"changes": True}, headers=_admin(env))
    assert r.status_code == 200, r.text
    assert reads and reads < await offered()


async def test_the_limits_of_a_visitor_and_of_the_page(env: Env) -> None:
    page = await _share(env, messagesPerVisitor=1, messagesPerDay=2)
    env.script.add("function:primary", ["One."], ["Two."], ["Three."])

    async def say(browser: httpx.AsyncClient) -> str:
        return (await _say(browser, (await _token(browser, page))["token"])).text

    async with _visitor(env) as one, _visitor(env) as two, _visitor(env) as three:
        assert "One." in await say(one)
        assert "page_limit" in await say(one)
        # Who is over their own limit used nothing of the others'.
        assert "Two." in await say(two)
        assert "page_limit" in await say(three)


async def test_one_address_cannot_use_a_pages_whole_day(env: Env) -> None:
    page = await _share(env, messagesPerVisitor=5, messagesPerAddress=2, messagesPerDay=4)
    env.script.add("function:primary", *([["Hello."]] * 4))

    async def say(address: str) -> str:
        # A new browser each time: the cookie of the last one is thrown away.
        async with _visitor(env, address) as browser:
            return (await _say(browser, (await _token(browser, page))["token"])).text

    # Of an IPv6 network of a home or a server every address counts as one.
    assert "Hello." in await say("2001:db8:1:2::1")
    assert "Hello." in await say("2001:db8:1:2:aaaa::9")
    assert "page_limit" in await say("2001:db8:1:2:bbbb::7")
    # Nothing of the others' was used.
    assert "Hello." in await say("2001:db8:1:3::1")
    assert "Hello." in await say("198.51.100.7")
    assert "page_limit" in await say("198.51.100.8")


@pytest.mark.parametrize(
    ("address", "network"),
    [
        ("198.51.100.7", "198.51.100.7"),
        ("::ffff:198.51.100.7", "198.51.100.7"),
        ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::"),
        ("fe80::1%eth0", "fe80::"),
        ("testclient", "testclient"),
        (None, "?"),
    ],
)
def test_what_counts_as_one_address(address: str | None, network: str) -> None:
    assert policy.network(address) == network


async def test_new_visitors_and_requests_of_one_address_are_limited(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = await _share(env)
    monkeypatch.setattr(routes, "VISITORS_PER_HOUR", 1)
    monkeypatch.setattr(routes, "REQUESTS_PER_MINUTE", 3)
    async with _visitor(env) as one, _visitor(env) as two:
        assert (await _open(one, page)).status_code == 200
        r = await _open(two, page)
        assert (r.status_code, r.json()["error"]) == (429, "rate_limited")
        assert (await _open(one, page)).status_code == 200  # known already
        assert (await _open(one, page)).status_code == 429


async def test_another_sites_page_cannot_open_it(env: Env) -> None:
    page = await _share(env)
    r = await env.client.post(
        "/agent/v1/pages/session", json={"link": _link(page)}, headers={"Origin": ORIGIN}
    )
    assert (r.status_code, r.json()["error"]) == (403, "origin")


@pytest.mark.parametrize(
    "body",
    [
        {"look": {"brand": "red"}},
        {"look": {"logo": "https://example.org/logo.png"}},
        {"look": {"logo": "data:text/html;base64,PGI+"}},
        {"noticeUrl": "javascript:alert(1)"},
        {"messagesPerVisitor": 0},
        {"expiresAt": "2020-01-01T00:00:00Z"},
        {"signIn": True},  # no provider here
        {"unknown": 1},
    ],
)
async def test_a_page_refuses_what_it_cannot_be(env: Env, body: dict[str, Any]) -> None:
    await _grant(env)
    r = await env.client.post(PAGES, json={"agent": "helper", **body}, headers=_admin(env))
    assert r.status_code in {400, 422}, r.text


async def test_a_change_keeps_the_rest_and_the_link(env: Env) -> None:
    logo = "data:image/png;base64,aGVsbG8="
    page = await _share(env, title="Shop", look={"brand": "#0055aa", "logo": logo})
    r = await env.client.patch(
        f"{PAGES}/{page['id']}", json={"welcome": "Ask away."}, headers=_admin(env)
    )
    assert r.status_code == 200, r.text
    seen = (await env.client.post("/agent/v1/pages/view", json={"link": _link(page)})).json()
    assert (seen["title"], seen["welcome"], seen["signIn"]) == ("Shop", "Ask away.", None)
    assert seen["look"]["brand"] == "#0055aa" and seen["look"]["logo"] == logo
    assert "agent" not in seen
    entries = await env.svc.store.audit.query(env.app_id, action="page.update", limit=5)
    assert len(entries) == 1 and "aGVsbG8" not in str(entries[0].after)


async def test_the_page_is_not_indexed_and_loads_nothing_from_elsewhere(
    env: Env, tmp_path: Any
) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "page.html").write_text("<!doctype html><title>x</title>")
    (dist / "index.html").write_text("console")
    (dist / "assets" / "page.js").write_text("1")
    settings = env.svc.settings.model_copy(update={"admin_dist_dir": str(dist)})
    app = create_app(settings, env.svc)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://evokai"
    ) as c:
        assert (await c.get("/agent/p")).headers["location"] == "/agent/p/"
        for path in ("/agent/p/", "/agent/p/assets/page.js"):
            r = await c.get(path)
            assert r.status_code == 200
            assert "noindex" in r.headers["x-robots-tag"]
            assert r.headers["referrer-policy"] == "no-referrer"
            csp = r.headers["content-security-policy"]
            assert "unsafe" not in csp and "http" not in csp
        assert (await c.get("/agent/p/assets/..%2findex.html")).status_code == 404


async def test_the_page_follows_its_agents_new_name(env: Env) -> None:
    page = await _share(env)
    r = await env.client.patch(
        "/agent/v1/admin/agents/helper", json={"name": "guide"}, headers=_admin(env)
    )
    assert r.status_code == 200, r.text
    assert "shared pages: 1" in r.json()["references"]
    async with _visitor(env) as browser:
        assert (await _open(browser, page)).status_code == 200


# sign-in


async def _go(
    idp: FakeIdp, browser: httpx.AsyncClient, page: dict[str, Any], claims: dict[str, Any]
) -> str:
    """Sign in from the page; returns where the browser was sent back."""
    r = await browser.post("/agent/v1/pages/sign-in", json={"link": _link(page)})
    assert r.status_code == 200, r.text
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.json()["url"]).query).items()}
    idp.codes["c1"] = {
        "nonce": q["nonce"],
        "challenge": q["code_challenge"],
        "redirect_uri": q["redirect_uri"],
        "claims": claims,
    }
    r = await browser.get(
        "/agent/v1/console/sso/callback", params={"code": "c1", "state": q["state"]}
    )
    assert r.status_code == 302
    return r.headers["location"]


async def test_a_page_that_asks_to_sign_in(env: Env, idp: FakeIdp) -> None:
    page = await _share(env, signIn=True)
    async with _visitor(env) as browser:
        r = await browser.post("/agent/v1/pages/view", json={"link": _link(page)})
        assert r.json()["signIn"]["signedIn"] is False
        r = await _open(browser, page)
        assert (r.status_code, r.json()["error"]) == (401, "sign_in")

        # No console role is needed, and none is given.
        back = await _go(idp, browser, page, _person(PERSON, []))
        assert back == f"/agent/p/#{_link(page)}"
        assert (await browser.get("/agent/v1/console/me", headers=CONSOLE)).status_code == 401
        minted = await _token(browser, page)
        claims = env.svc.keyring.verify(minted["token"])
        assert claims.subject == f"page:{page['id']}:{PERSON}" and not claims.guest
        r = await browser.get("/agent/v1/session/connections", headers=_bearer(minted["token"]))
        assert r.status_code == 200

        # Signed out: a copy of the cookie is worth nothing.
        kept = {c.name: c.value or "" for c in browser.cookies.jar}
        r = await browser.post("/agent/v1/pages/sign-out", json={"link": _link(page)})
        assert r.status_code == 204 and kept
        for name, value in kept.items():
            browser.cookies.set(name, value, path="/agent")
        assert (await _open(browser, page)).status_code == 401


async def test_a_person_has_a_conversation_of_their_own_on_each_page(
    env: Env, idp: FakeIdp
) -> None:
    open_page = await _share(env, signIn=True, changes=True)
    other = await _share(env, signIn=True)
    env.script.add("function:primary", ["Noted."])
    async with _visitor(env) as browser:
        await _go(idp, browser, other, _person(PERSON, []))
        begun = await _token(browser, other)
        assert "Noted." in (await _say(browser, begun["token"], "My order is 42")).text
        await env.settled(begun["conversationId"])
        await _go(idp, browser, open_page, _person(PERSON, []))
        assert (await env.client.delete(f"{PAGES}/{other['id']}", headers=_admin(env))).status_code
        # The other page's conversation, closed or not, does not go on with this page's rights.
        here = await _token(browser, open_page, conversationId=begun["conversationId"])
        assert here["restarted"] and here["conversationId"] != begun["conversationId"]


async def test_a_token_of_a_page_for_somebody_elses_subject_is_refused(env: Env) -> None:
    page, second = await _share(env), await _share(env)
    async with _visitor(env) as browser:
        subject = env.svc.keyring.verify((await _token(browser, second))["token"]).subject
        for sub in (subject, "u1", f"page:{page['id']}"):
            claims = {"aud": env.app_id, "sub": sub, "agt": "helper", "cid": "c", "gst": True}
            token = env.svc.keyring.mint({**claims, "pge": page["id"]}, 60)[0]
            r = await browser.get("/agent/v1/session", headers=_bearer(token))
            assert (r.status_code, r.json()["error"]) == (401, "page"), sub


async def test_a_visitors_data_is_exported_and_erased_and_their_cookie_ends(env: Env) -> None:
    page = await _share(env)
    env.script.add("function:primary", ["Noted."])
    async with _visitor(env) as browser:
        mine = await _token(browser, page)
        assert "Noted." in (await _say(browser, mine["token"], "My order is 42")).text
        await env.settled(mine["conversationId"])
        body = {"subject": env.svc.keyring.verify(mine["token"]).subject}
        assert body["subject"].startswith(f"page:{page['id']}:visitor:")
        r = await env.client.post("/agent/v1/privacy/export", json=body, headers=_admin(env))
        assert r.status_code == 200 and "My order is 42" in r.text and "Noted." in r.text
        r = await env.client.post("/agent/v1/privacy/erase", json=body, headers=_admin(env))
        assert r.status_code == 200, r.text
        r = await env.client.post("/agent/v1/privacy/export", json=body, headers=_admin(env))
        assert "My order" not in r.text and "Noted." not in r.text
        assert (await _say(browser, mine["token"])).status_code == 401
        # The browser is a new visitor: nothing more is kept under the erased one.
        again = await _token(browser, page, conversationId=mine["conversationId"])
        assert again["restarted"]
        assert env.svc.keyring.verify(again["token"]).subject != body["subject"]


@pytest.mark.parametrize("mode", ["evokai", "external"])
async def test_a_visitors_conversation_follows_the_applications_retention(
    env: Env, mode: str
) -> None:
    async with env.svc.db.session() as s:
        app = await s.get(m.Application, env.app_id)
        assert app is not None
        app.conversation_ttl_days, app.storage_mode = 30, mode
    storage = {"kind": "storage", "name": "evokai", "value": True}
    r = await env.client.patch(
        "/agent/v1/admin/grants", json={"changes": [storage]}, headers=_admin(env)
    )
    assert r.status_code == 200, r.text
    page = await _share(env)
    env.script.add("function:primary", ["Noted."])
    async with _visitor(env) as browser:
        mine = await _token(browser, page)
        assert "Noted." in (await _say(browser, mine["token"], "My order is 42")).text
        await env.settled(mine["conversationId"])
        sessions = env.svc.store.sessions
        assert await sessions.purge_expired(utcnow() + timedelta(days=29)) == 0
        assert await sessions.purge_expired(utcnow() + timedelta(days=31)) == 1
        body = {"subject": env.svc.keyring.verify(mine["token"]).subject}
        r = await env.client.post("/agent/v1/privacy/export", json=body, headers=_admin(env))
        assert r.status_code == 200 and "42" not in str(r.json()["conversations"])


async def test_signing_a_person_out_everywhere_ends_their_page_too(env: Env, idp: FakeIdp) -> None:
    page = await _share(env, signIn=True)
    async with _visitor(env) as browser:
        await _go(idp, browser, page, _person(PERSON, []))
        subject = env.svc.keyring.verify((await _token(browser, page))["token"]).subject
        r = await env.client.post(
            "/agent/v1/privacy/revoke-sessions", json={"subject": subject}, headers=_admin(env)
        )
        assert r.status_code < 300, r.text
        assert (await _open(browser, page)).status_code == 401


async def test_a_refused_sign_in_goes_back_to_the_page(env: Env, idp: FakeIdp) -> None:
    page = await _share(env, signIn=True)
    stranger = "eve" + chr(64) + "elsewhere.example"
    async with _visitor(env) as browser:
        back = await _go(idp, browser, page, _person(stranger, []))
        assert back == f"/agent/p/?error=not_allowed#{_link(page)}"
        assert (await _open(browser, page)).status_code == 401


@pytest.mark.usefixtures("idp")
async def test_visitors_of_before_must_sign_in_too(env: Env) -> None:
    page = await _share(env)
    async with _visitor(env) as browser:
        token = (await _token(browser, page))["token"]
        r = await env.client.patch(
            f"{PAGES}/{page['id']}", json={"signIn": True}, headers=_admin(env)
        )
        assert r.status_code == 200, r.text
        assert "no longer shared" in (await _say(browser, token)).text
        assert (await _open(browser, page)).status_code == 401


async def test_a_token_that_says_nothing_of_the_visitor_is_a_guests(env: Env) -> None:
    ring = env.svc.keyring
    claims = {"aud": env.app_id, "sub": "s", "agt": "helper", "cid": "c", "pge": "gone"}
    token = ring.mint(claims, 60)[0]
    assert ring.verify(token).guest is True
    with pytest.raises(Unauthorized):
        await env.svc.auth.session(token)
