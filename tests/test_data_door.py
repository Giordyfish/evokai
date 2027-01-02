"""The data door: what a gateway shares, who gets it, and the calls that wait for a yes."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from evokai.core.util import utcnow
from evokai.data_door.store import PENDING
from evokai.db import models as m
from evokai.gateway import privacy
from evokai.mcp.client import McpClient, ToolResult
from tests.conftest import Env

OPERATOR_KEY = "evk-operator-key-for-tests-0123456789"  # gitleaks:allow
OP = {"Authorization": f"Bearer {OPERATOR_KEY}"}
CONSOLE = {"X-Evokai-Console": "1"}
GW = "/agent/v1/admin/gateways"
URL = "http://evokai/agent/mcp/data"
HERE = {"Origin": "http://evokai", "Sec-Fetch-Site": "same-origin"}
READ, REFUND = "shop_orders_month", "shop_order_refund"


@contextlib.asynccontextmanager
async def serving(env: Env) -> AsyncGenerator[None]:
    """The data door's lifespan, in a task of its own (see ``test_admin_mcp.serving``)."""
    app = env.client._transport.app  # ty: ignore[missing-attribute]
    started, stop = asyncio.Event(), asyncio.Event()

    async def run() -> None:
        async with app.state.data_door.lifespan():
            started.set()
            await stop.wait()

    task = asyncio.create_task(run())
    await started.wait()
    try:
        yield
    finally:
        stop.set()
        await task


@dataclass
class Shop:
    """A gateway with a person, and an application with a server that can be shared."""

    env: Env
    gw: str
    key: str
    key_id: str
    server: str
    extra: dict[str, str] = field(default_factory=dict)

    def mcp(self, key: str | None = None, **headers: str) -> McpClient:
        sent = {"x-evokai-key": key or self.key, "user-agent": "claude-code/2.1", **headers}
        return McpClient("data", URL, self.env.client, sent)

    async def call(self, name: str, args: dict[str, Any] | None = None) -> ToolResult:
        return await self.mcp().call_tool(name, args or {})

    async def names(self, key: str | None = None) -> set[str]:
        return {t.name for t in await self.mcp(key).list_tools()}

    async def share(self, tools: dict[str, Any] | None, **limits: int) -> httpx.Response:
        source = {"application": self.env.app_id, "server": self.server, "tools": tools or {}}
        data = {"sources": [] if tools is None else [source], "limits": limits}
        return await self.env.client.patch(f"{GW}/{self.gw}", json={"data": data}, headers=OP)

    async def person(self, label: str, gw: str | None = None) -> tuple[str, str]:
        r = await self.env.client.post(
            f"{GW}/{gw or self.gw}/people", json={"label": label}, headers=OP
        )
        assert r.status_code == 201, r.text
        return r.json()["key"], r.json()["id"]

    async def ask(self, args: dict[str, Any] | None = None) -> str:
        """Ask for the refund and return the request's id."""
        said = await self.call(REFUND, args or {"order": 7})
        assert "Not done yet" in said.text, said.text
        return request_id(said.text)

    async def sign_in(self, key: str | None = None) -> httpx.Response:
        self.env.client.cookies.clear()
        r = await self.env.client.post(
            "/agent/data/sign-in", data={"key": key or self.key}, headers=HERE
        )
        assert r.status_code == 303, r.text
        return r

    async def answer(self, request: str, yes: bool = True, **headers: str) -> httpx.Response:
        page = await self.env.client.get(f"/agent/data/confirm/{request}")
        assert page.status_code == 200, page.text
        form = {**hidden(page.text), "answer": "yes" if yes else "no", "sure": "yes"}
        return await self.env.client.post(
            f"/agent/data/confirm/{request}", data=form, headers=HERE | headers
        )

    @property
    def calls(self) -> list[tuple[str, dict[str, Any]]]:
        return self.env.mcp.calls


def request_id(text: str) -> str:
    found = re.search(r"Request id: (\S+)", text)
    assert found, text
    return found.group(1)


def hidden(page: str) -> dict[str, str]:
    """The first signed form of a page."""
    form = page[page.index('name="until"') - 60 :]
    return dict(re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', form)[:2])


async def make(env: Env) -> Shop:
    env.svc.settings.operator_key = OPERATOR_KEY
    await env.svc.store.mcp_servers.put(env.app_id, "shop", url="http://app.test/mcp", auth="none")
    env.svc.mcp.forget(env.app_id)
    rows = await env.svc.store.mcp_servers.all(env.app_id)
    server = next(s.id for s in rows if s.name == "shop")
    body = {"slug": "team", "name": "Team", "providers": ["anthropic", "openai"]}
    r = await env.client.post(GW, json=body, headers=OP)
    assert r.status_code == 201, r.text
    shop = Shop(env, r.json()["id"], "", "", server)
    shop.key, shop.key_id = await shop.person("Ada Example")
    return shop


@pytest.fixture
async def shop(env: Env) -> AsyncIterator[Shop]:
    async with serving(env):
        yield await make(env)


@pytest.fixture
async def shared(shop: Shop) -> Shop:
    r = await shop.share({"orders_month": {}, "order_refund": {}})
    assert r.status_code == 200, r.text
    return shop


# What is shared


async def test_nothing_is_served_until_a_gateway_shares_something(shop: Shop) -> None:
    c = shop.env.client
    paths = ("/agent/mcp/data", "/agent/data", "/.well-known/oauth-authorization-server/agent")
    for path in paths:
        assert (await c.get(path)).status_code == 404, path
    assert (await shop.share({"orders_month": {}})).status_code == 200
    assert await shop.names() == {READ}
    for path in paths[2:]:
        assert (await c.get(path)).status_code == 200, path
    # Off for the whole deployment, or with the gateway module.
    shop.env.svc.settings.data_door = False
    for path in paths:
        assert (await c.get(path)).status_code == 404, path


async def test_only_the_chosen_tools_and_only_while_they_exist(shared: Shop) -> None:
    # ``stock_report`` is on the server and was not chosen: it is neither listed nor callable.
    assert await shared.names() == {READ, REFUND, "check_request"}
    said = await shared.call("shop_stock_report")
    assert not said.ok and "not shared" in said.text
    assert shared.calls == []
    # An application that is disabled takes its tools away at once.
    store = shared.env.svc.store.applications
    await store.update(shared.env.app_id, by="test", status="disabled")
    assert await shared.names() == set()
    assert not (await shared.call(READ)).ok
    assert shared.calls == []


async def test_a_reading_tool_runs_at_once_and_is_recorded_without_its_texts(shared: Shop) -> None:
    said = await shared.call(READ, {"period": "2026-11"})
    assert said.ok and '"orders": 24' in said.text
    assert re.search(
        r"<<untrusted:(\w+) source=tool:shop/orders_month>>.*<<end:\1>>", said.text, re.S
    )
    assert shared.calls == [("orders_month", {"period": "2026-11"})]
    rows = await shared.env.svc.store.gateway.recent(shared.gw, data=True)
    assert [(r.model, r.person, r.surface, r.outcome) for r in rows] == [
        (READ, "Ada Example", "claude_code", "forwarded")
    ]
    # A call of a tool is no request of an AI tool: the usage of the gateway does not count it.
    assert await shared.env.svc.store.gateway.recent(shared.gw) == []
    r = await shared.env.client.get(f"{GW}/{shared.gw}/data", headers=OP)
    assert r.json()["calls"][0]["tool"] == READ and "2026-11" not in r.text


async def test_arguments_are_checked_before_anything_runs(shared: Shop) -> None:
    said = await shared.call(READ, {"period": 7})
    assert not said.ok and "invalid arguments" in said.text
    said = await shared.call(READ, {"period": "[EMAIL_1a2b3c4d]"})
    assert not said.ok and "placeholder" in said.text
    said = await shared.call(READ, {"period": "x" * 200_000})
    assert not said.ok and "too long" in said.text
    assert shared.calls == []


async def test_only_who_owns_the_application_shares_its_data(shop: Shop) -> None:
    env = shop.env
    users = env.svc.store.console_users
    # Owner of the gateway, viewer of the application.
    login = await console(env, {"team": "owner", "test": "viewer"}, "bo")
    source = {"application": env.app_id, "server": shop.server, "tools": {"orders_month": {}}}
    body = {"data": {"sources": [source], "limits": {}}}
    env.client.cookies.set("evokai_console", login, path="/agent")
    r = await env.client.patch(f"{GW}/{shop.gw}", json=body, headers=CONSOLE)
    assert r.status_code == 403 and r.json()["error"] == "data_owner"
    r = await env.client.get(f"{GW}/{shop.gw}/data/sources", headers=CONSOLE)
    assert r.json() == {"applications": True, "items": []}
    # Owner of both: shared, until they lose the application or are disabled.
    both = {"team": "owner", "test": "owner"}
    env.client.cookies.set("evokai_console", await console(env, both, "cy"), path="/agent")
    r = await env.client.patch(f"{GW}/{shop.gw}", json=body, headers=CONSOLE)
    assert r.status_code == 200, r.text
    assert await shop.names() == {READ}
    await users.signed_in("https://idp.example", "cy", "cy@example.com", "cy", {"team": "owner"})
    assert await shop.names() == set()
    view = (await env.client.get(f"{GW}/{shop.gw}/data", headers=CONSOLE)).json()
    assert view["sources"][0]["problem"] == "owner"
    user = await users.signed_in("https://idp.example", "cy", "cy@example.com", "cy", both)
    assert await shop.names() == {READ}
    await users.set_disabled(user.id, True)
    assert await shop.names() == set()


async def test_what_can_never_be_shared(shop: Shop) -> None:
    env = shop.env
    put = env.svc.store.mcp_servers.put
    await put(env.app_id, "sandbox", url="http://w.test/mcp", auth="secret", worker=True)
    await put(env.app_id, "mine", url="http://app.test/mcp", auth="forward_user")
    rows = {s.name: s.id for s in await env.svc.store.mcp_servers.all(env.app_id)}
    for name in ("sandbox", "mine"):
        source = {"application": env.app_id, "server": rows[name], "tools": {"x": {}}}
        r = await env.client.patch(
            f"{GW}/{shop.gw}", json={"data": {"sources": [source]}}, headers=OP
        )
        assert r.status_code == 400 and r.json()["error"] == "data_not_shareable", r.text
    # A server that was shared and then asks for people's own credentials gives nothing.
    assert (await shop.share({"orders_month": {}})).status_code == 200
    await put(env.app_id, "shop", url="http://app.test/mcp", auth="forward_user")
    env.svc.mcp.forget(env.app_id)
    assert await shop.names() == set()


async def console(env: Env, roles: dict[str, str], sub: str) -> str:
    """The cookie of a console user."""
    import time

    from evokai.identity.console import ConsoleLogin, issue

    user = await env.svc.store.console_users.signed_in(
        "https://idp.example",
        sub,
        f"{sub}@example.com",
        sub,
        roles,
        verified_email=f"{sub}@example.com",
    )
    return issue(
        env.svc.keyring,
        ConsoleLogin(
            "sso", None, int(time.time()) + 600, user_id=user.id, email=user.email, roles=roles
        ),
    )


async def test_a_knowledge_base_is_shared_as_a_search(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = shop.env
    kb = await env.svc.store.knowledge.put_base(
        env.app_id, "handbook", title="Handbook", embedding_model="fake:e", dimensions=8
    )
    asked: list[Any] = []

    async def search(app: Any, kbs: Any, query: str, **kwargs: Any) -> list[Any]:  # ruff: ignore[unused-async]
        asked.append((app.id, [k.id for k in kbs], query, kwargs["groups"]))
        return []

    if env.svc.knowledge is None:
        pytest.skip("no knowledge service in this environment")
    monkeypatch.setattr(env.svc.knowledge, "search", search)
    source = {"application": env.app_id, "knowledge": kb.id}
    r = await env.client.patch(f"{GW}/{shop.gw}", json={"data": {"sources": [source]}}, headers=OP)
    assert r.status_code == 200, r.text
    assert await shop.names() == {"search_handbook"}
    said = await shop.call("search_handbook", {"query": "holidays"})
    assert said.ok and "Nothing found" in said.text
    # No groups: what is reserved to a group of the application is not searched.
    assert asked == [(env.app_id, [kb.id], "holidays", set())]


# Who asks


async def test_a_revoked_key_and_another_gateway_get_nothing(shared: Shop) -> None:
    c = shared.env.client
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"x-evokai-key": "evk_gw_nope_nope"}, {"Authorization": "Bearer x"}, OP):
        r = await c.post("/agent/mcp/data", json=body, headers=headers)
        assert r.status_code == 401, headers
        assert (
            'resource_metadata="http://evokai/agent/mcp/data/.well-known/oauth-protected-resource"'
            in r.headers["www-authenticate"]
        )
    # An application's own keys are nobody here.
    r = await c.post(
        "/agent/mcp/data", json=body, headers={"Authorization": f"Bearer {shared.env.server_key}"}
    )
    assert r.status_code == 401
    # Another gateway's person sees nothing of this one.
    other = {"slug": "other", "name": "Other", "providers": ["anthropic"]}
    gid = (await c.post(GW, json=other, headers=OP)).json()["id"]
    stranger, _ = await shared.person("Bo Example", gid)
    assert await shared.names(stranger) == set()
    said = await shared.mcp(stranger).call_tool(READ, {})
    assert not said.ok and shared.calls == []
    # The key as a bearer works too, until it is revoked.
    sent = {"Authorization": f"Bearer {shared.key}"}
    tools = await McpClient("data", URL, c, sent).list_tools()
    assert {t.name for t in tools} >= {READ}
    r = await c.delete(f"{GW}/{shared.gw}/people/{shared.key_id}", headers=OP)
    assert r.status_code == 200
    r = await c.post("/agent/mcp/data", json=body, headers=sent)
    assert r.status_code == 401


async def test_a_page_of_another_site_cannot_speak_to_the_door(shared: Shop) -> None:
    r = await shared.env.client.post(
        "/agent/mcp/data",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"x-evokai-key": shared.key, "Origin": "https://evil.example"},
    )
    assert r.status_code == 403


async def test_a_blocked_tool_gets_nothing(shared: Shop) -> None:
    c = shared.env.client
    r = await c.patch(f"{GW}/{shared.gw}", json={"blocked_tools": ["claude_code"]}, headers=OP)
    assert r.status_code == 200
    assert await shared.names() == set()
    said = await shared.call(READ)
    assert not said.ok and "not allowed" in said.text and shared.calls == []


# The gateway's rules on what comes back


async def rule(shop: Shop, **security: Any) -> None:
    r = await shop.env.client.patch(
        f"{GW}/{shop.gw}", json={"security": security, "force": True}, headers=OP
    )
    assert r.status_code == 200, r.text


AWS = "AKIA" + "IOSFODNN7EXAMPLQ"


async def test_secrets_and_personal_data_do_not_reach_the_ai(shared: Shop) -> None:
    shared.env.mcp.extra = {"contact": "grace.hopper@example.org", "key": AWS}
    modes = {"input.secrets": "enforce", "pii.model": "enforce"}
    policy = {"modes": modes, "pii": {"types": ["email"]}}
    await rule(shared, **policy, gateway={"action": "mask"})
    said = await shared.call(READ)
    assert said.ok, said.text
    assert AWS not in said.text and "grace.hopper" not in said.text
    assert '"orders": 24' in said.text and "placeholders" in said.text
    await rule(shared, **policy, gateway={"action": "refuse"})
    said = await shared.call(READ)
    assert not said.ok and "withheld" in said.text
    assert AWS not in said.text and "24" not in said.text
    rows = await shared.env.svc.store.gateway.recent(shared.gw, data=True)
    assert rows[0].outcome == "blocked" and rows[0].control == "input.secrets"
    async with shared.env.svc.db.session() as s:
        events = list((await s.execute(sa.select(m.SecurityEvent))).scalars())
    assert events and AWS not in json.dumps([e.details for e in events])


async def test_an_app_that_only_says_its_name_cannot_loosen_the_rules(shared: Shop) -> None:
    """A tool's own rules can hide less than the gateway's: a User-Agent must not reach them."""
    from evokai.gateway import rules

    shared.env.mcp.extra = {"key": AWS}
    modes = {"input.secrets": "enforce", "pii.model": "enforce"}
    await rule(shared, modes=modes, gateway={"action": "mask"})
    c = shared.env.client
    r = await c.patch(
        f"{GW}/{shared.gw}",
        json={"tool_rules": {"claude_code": {"secrets": False, "level": "off"}}},
        headers=OP,
    )
    assert r.status_code == 200, r.text
    gw = await shared.env.svc.store.applications.get(shared.gw)
    guard = shared.env.svc.guard
    sure = rules.shown(rules.policy(guard, gw, None, "claude_code"))
    said = rules.shown(rules.policy(guard, gw, None, "claude_code", sure=False))
    assert sure["secrets"] is False and said == rules.shown(rules.policy(guard, gw))
    assert AWS not in (await shared.call(READ)).text


async def test_the_limits(shop: Shop) -> None:
    tools = {"orders_month": {}, "order_refund": {}}
    await shop.share(tools, calls_per_minute=3, result_chars=500, pending=1)
    shop.env.mcp.extra = {"note": "word " * 400}
    said = await shop.call(READ)
    assert said.ok and "cut by Evokai" in said.text and len(said.text) < 1_500
    await shop.ask({"order": 1})
    said = await shop.call(REFUND, {"order": 2})
    assert not said.ok and "already wait" in said.text
    said = await shop.call(READ)
    assert not said.ok and "Too many calls" in said.text
    # A limit is one person's: another one still works.
    key, _ = await shop.person("Bo Example")
    assert (await shop.mcp(key).call_tool(READ, {})).ok


async def test_a_tool_that_does_not_answer_in_time(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evokai.data_door.sharing import Offer

    await shop.share({"orders_month": {}}, timeout_seconds=1)

    async def slow(*_: Any) -> ToolResult:
        await asyncio.sleep(30)
        raise AssertionError

    monkeypatch.setattr(Offer, "call", slow)
    said = await shop.call(READ)
    assert not said.ok and "did not answer in 1 seconds" in said.text


# The calls that wait for a yes


async def test_a_change_waits_and_runs_once_as_it_was_asked(shared: Shop) -> None:
    said = await shared.call(REFUND, {"order": 7, "note": "<b>late</b>\u202e"})
    rid = request_id(said.text)
    assert f"http://evokai/agent/data/confirm/{rid}" in said.text
    assert shared.calls == []  # nothing ran
    # The same call asked again waits as the same request.
    again = await shared.call(REFUND, {"note": "<b>late</b>\u202e", "order": 7})
    assert request_id(again.text) == rid
    assert "Still waiting" in (await shared.call("check_request", {"id": rid})).text
    # Encrypted while it waits.
    row = await shared.env.svc.store.door.request(rid)
    assert row is not None and "late" not in (row.arguments_encrypted or "")

    await shared.sign_in()
    page = (await shared.env.client.get(f"/agent/data/confirm/{rid}")).text
    for shown in ("order_refund", "shop", "Claude Code", "&lt;b&gt;late&lt;/b&gt;\\u202e", "7"):
        assert shown in page, shown
    assert "in the words of its server" in page
    assert "<script" not in page and shared.calls == []
    r = await shared.answer(rid)
    assert r.status_code == 200 and "Done" in r.text
    assert shared.calls == [("order_refund", {"order": 7, "note": "<b>late</b>\u202e"})]
    # The result goes to the app that asked, once; the arguments are gone.
    said = await shared.call("check_request", {"id": rid})
    assert said.ok and '"tool": "order_refund"' in said.text
    assert "handed over already" in (await shared.call("check_request", {"id": rid})).text
    row = await shared.env.svc.store.door.request(rid)
    assert row is not None and row.arguments_encrypted is None and row.state == "done"
    # Its page has nothing left to confirm.
    r = await shared.env.client.get(f"/agent/data/confirm/{rid}")
    assert "Done" in r.text and 'name="answer"' not in r.text
    assert len(shared.calls) == 1
    entries = await shared.env.svc.store.audit.query(shared.gw, action="data.confirm")
    assert entries[0].actor == f"person:{shared.key_id[:8]}"
    assert "late" not in json.dumps([entries[0].after, entries[0].target])


async def test_two_yeses_at_once_run_the_call_once(shared: Shop) -> None:
    rid = await shared.ask()
    await shared.sign_in()
    page = await shared.env.client.get(f"/agent/data/confirm/{rid}")
    form = {**hidden(page.text), "answer": "yes", "sure": "yes"}
    answers = await asyncio.gather(
        *(
            shared.env.client.post(f"/agent/data/confirm/{rid}", data=form, headers=HERE)
            for _ in range(5)
        )
    )
    assert sorted(r.status_code for r in answers) == [200, 409, 409, 409, 409]
    assert len(shared.calls) == 1


async def test_the_app_cannot_confirm_by_itself(shared: Shop) -> None:
    """The address and the key an app has are not enough: no session, no form, no other site."""
    rid = await shared.ask()
    c = shared.env.client
    c.cookies.clear()
    at = f"/agent/data/confirm/{rid}"
    for headers in (HERE, HERE | {"x-evokai-key": shared.key}, HERE | bearer(shared.key)):
        r = await c.post(at, data={"answer": "yes"}, headers=headers)
        assert r.status_code == 303 and "/data/sign-in" in r.headers["location"]
    # Nor through the console's routes, with the person's key or with the operator's.
    for path in ("confirm", "refuse"):
        r = await c.post(f"{GW}/{shared.gw}/data/requests/{rid}/{path}", headers=bearer(shared.key))
        assert r.status_code == 401
        r = await c.post(f"{GW}/{shared.gw}/data/requests/{rid}/{path}", headers=OP)
        assert r.status_code == 403 and r.json()["error"] == "console_only"
    await shared.sign_in()
    page = await c.get(at)
    form = {**hidden(page.text), "answer": "yes", "sure": "yes"}
    wrong = [
        ({"answer": "yes"}, HERE),  # no signature
        (form | {"sign": "0" * 64}, HERE),
        (form | {"until": str(int(form["until"]) + 1)}, HERE),
        (form, {"Origin": "https://evil.example"}),
        (form, HERE | {"Sec-Fetch-Site": "cross-site"}),
        (form, {"Origin": "null"}),
        (form, {}),
    ]
    for body, headers in wrong:
        assert (await c.post(at, data=body, headers=headers)).status_code == 403, headers
    # A form of one sign-in is worth nothing in another.
    await shared.sign_in()
    assert (await c.post(at, data=form, headers=HERE)).status_code == 403
    assert shared.calls == []
    # Framing and scripts are refused by the browser.
    csp = page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp and "script-src" not in csp
    assert "default-src 'none'" in csp


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


async def test_nobody_else_sees_or_decides_a_call(shared: Shop) -> None:
    rid = await shared.ask()
    key, _ = await shared.person("Bo Example")
    said = await shared.mcp(key).call_tool("check_request", {"id": rid})
    assert not said.ok and "unknown" in said.text
    await shared.sign_in(key)
    c = shared.env.client
    assert (await c.get(f"/agent/data/confirm/{rid}")).status_code == 404
    r = await c.post(f"/agent/data/confirm/{rid}", data={"answer": "yes"}, headers=HERE)
    assert r.status_code == 404
    # A manager sees that it waits, not its values, and does not decide it.
    c.cookies.set(
        "evokai_console", await console(shared.env, {"team": "owner"}, "cy"), path="/agent"
    )
    item = (await c.get(f"{GW}/{shared.gw}/data/requests", headers=CONSOLE)).json()["items"][0]
    assert item["state"] == PENDING and item["may"] is False and item["arguments"] is None
    r = await c.post(f"{GW}/{shared.gw}/data/requests/{rid}/confirm", headers=CONSOLE)
    assert r.status_code == 404
    assert shared.calls == []


async def test_a_manager_confirms_in_the_console(shop: Shop) -> None:
    await shop.share({"order_refund": {"confirm": "manager"}})
    rid = await shop.ask({"order": 9})
    c = shop.env.client
    # The person who asked cannot.
    await shop.sign_in()
    assert (await c.get(f"/agent/data/confirm/{rid}")).status_code == 404
    at = f"{GW}/{shop.gw}/data/requests"
    c.cookies.clear()
    c.cookies.set(
        "evokai_console", await console(shop.env, {"team": "viewer"}, "vi"), path="/agent"
    )
    item = (await c.get(at, headers=CONSOLE)).json()["items"][0]
    assert item["may"] is False and item["arguments"] is None
    assert (await c.post(f"{at}/{rid}/confirm", headers=CONSOLE)).status_code == 403
    c.cookies.set(
        "evokai_console", await console(shop.env, {"team": "operator"}, "op"), path="/agent"
    )
    item = (await c.get(at, headers=CONSOLE)).json()["items"][0]
    assert item["may"] is True and item["arguments"] == [
        {"name": "order", "value": [{"text": "9"}], "size": None}
    ]
    assert (await c.post(f"{at}/{rid}/confirm")).status_code == 403  # without the console header
    assert shop.calls == []
    r = await c.post(f"{at}/{rid}/confirm", headers=CONSOLE)
    assert r.json() == {"state": "done"} and shop.calls == [("order_refund", {"order": 9})]
    r = await c.post(f"{at}/{rid}/confirm", headers=CONSOLE)
    assert r.status_code == 409 and len(shop.calls) == 1


async def test_a_refusal_and_an_expired_call_do_nothing(shared: Shop) -> None:
    rid = await shared.ask()
    await shared.sign_in()
    r = await shared.answer(rid, yes=False)
    assert "Refused" in r.text
    assert "Refused" in (await shared.call("check_request", {"id": rid})).text
    rid = await shared.ask({"order": 8})
    page = await shared.env.client.get(f"/agent/data/confirm/{rid}")
    form = {**hidden(page.text), "answer": "yes", "sure": "yes"}
    async with shared.env.svc.db.session() as s:
        past = utcnow() - timedelta(seconds=1)
        r_ = m.DataRequest
        await s.execute(sa.update(r_).where(r_.id == rid).values(expires_at=past))
    r = await shared.env.client.post(f"/agent/data/confirm/{rid}", data=form, headers=HERE)
    assert r.status_code == 409
    assert "Expired" in (await shared.call("check_request", {"id": rid})).text
    await shared.env.svc.store.door.purge()
    row = await shared.env.svc.store.door.request(rid)
    assert row is not None and row.state == "expired" and row.arguments_encrypted is None
    assert shared.calls == []


async def test_a_yes_does_not_outlive_what_was_shared(shared: Shop) -> None:
    c = shared.env.client
    await shared.sign_in()
    # The tool now needs a manager: the person's yes is not enough any more.
    rid = await shared.ask({"order": 1})
    await shared.share({"order_refund": {"confirm": "manager"}})
    assert (await shared.answer(rid)).status_code == 409
    # The tool is not shared any more.
    await shared.share({"order_refund": {}, "orders_month": {}})
    rid = await shared.ask({"order": 2})
    await shared.share({"orders_month": {}})
    assert (await shared.answer(rid)).status_code == 409
    # The person's key is revoked: they are signed out, and nothing of theirs runs.
    await shared.share({"order_refund": {}, "orders_month": {}})
    rid = await shared.ask({"order": 3})
    page = await c.get(f"/agent/data/confirm/{rid}")
    await c.delete(f"{GW}/{shared.gw}/people/{shared.key_id}", headers=OP)
    form = {**hidden(page.text), "answer": "yes", "sure": "yes"}
    r = await c.post(f"/agent/data/confirm/{rid}", data=form, headers=HERE)
    assert r.status_code == 303 and "/data/sign-in" in r.headers["location"]
    assert shared.calls == []


async def test_the_stored_call_cannot_be_swapped(shared: Shop) -> None:
    """A row whose ciphertext belongs to another request is not run."""
    one, two = await shared.ask({"order": 1}), await shared.ask({"order": 2})
    async with shared.env.svc.db.session() as s:
        other = await s.get(m.DataRequest, two)
        assert other is not None
        r_ = m.DataRequest
        await s.execute(
            sa.update(r_).where(r_.id == one).values(arguments_encrypted=other.arguments_encrypted)
        )
    await shared.sign_in()
    assert (await shared.env.client.get(f"/agent/data/confirm/{one}")).status_code == 409


async def test_who_must_confirm(shop: Shop) -> None:
    async def asks(tools: dict[str, Any]) -> dict[str, Any]:
        r = await shop.share(tools)
        assert r.status_code == 200, r.text
        view = (await shop.env.client.get(f"{GW}/{shop.gw}/data", headers=OP)).json()
        return {t["title"]: (t["changes"], t["confirm"]) for t in view["tools"]}

    # What the server says is a hint: reading runs, changing waits, and an owner can say more.
    assert await asks({"orders_month": {}, "order_refund": {}}) == {
        "orders_month": (False, None),
        "order_refund": (True, "person"),
    }
    assert await asks({"orders_month": {"changes": True}}) == {"orders_month": (True, "person")}
    # Nobody only when an owner writes it.
    assert await asks({"order_refund": {"confirm": "none"}}) == {"order_refund": (True, None)}
    assert (await shop.call(REFUND, {"order": 5})).ok
    assert shop.calls == [("order_refund", {"order": 5})]


# Privacy and settings


async def test_a_persons_data_is_exported_and_erased(shared: Shop) -> None:
    await shared.ask()
    svc = shared.env.svc
    gw = await svc.store.applications.get(shared.gw)
    assert gw is not None
    p = await privacy.find(svc.db, shared.gw, key_id=shared.key_id, email=None, deployment=True)
    data = await privacy.export_person(svc.db, gw, p)
    assert data["dataRequests"][0]["tool"] == "order_refund"
    assert "arguments" not in json.dumps(data["dataRequests"])
    await privacy.erase_person(svc.db, gw, p)
    data = await privacy.export_person(svc.db, gw, p)
    assert data["dataRequests"] == [] and data["dataConnections"] == []


async def test_the_pages_speak_the_browsers_language(shared: Shop) -> None:
    c = shared.env.client
    r = await c.get("/agent/data/sign-in", headers={"accept-language": "it-IT,it;q=0.9"})
    assert '<html lang="it">' in r.text and "La tua chiave Evokai" in r.text
    r = await c.get("/agent/data/sign-in", headers={"accept-language": "fr"})
    assert '<html lang="en">' in r.text


def test_the_texts_say_the_same_things_in_both_languages() -> None:
    from evokai.data_door.texts import EN, IT

    def holes(text: str) -> set[str]:
        return set(re.findall(r"{(\w+)}", text))

    assert EN.keys() == IT.keys()
    assert all(holes(EN[k]) == holes(IT[k]) for k in EN)


SECRET = "AKIA" + "ABCDEFGHIJKLMNOP"


async def _stopped(shop: Shop, *controls: str) -> tuple[str, str]:
    """A request the policy stopped, with its link: (what the tool reads, the link's path)."""
    env = shop.env
    env.svc.settings.public_url = "https://evokai.test/agent"
    policy = {"modes": {"input.secrets": "enforce"}}
    change = {"security": policy, "people_decide": list(controls), "providers": ["anthropic"]}
    r = await env.client.patch(f"{GW}/{shop.gw}", json=change, headers=OP)
    assert r.status_code == 200, r.text
    body = {
        "model": "claude-sonnet-4-5",
        "max_tokens": 9,
        "messages": [{"role": "user", "content": f"the key is {SECRET}"}],
    }
    r = await env.client.post(
        "/agent/gw/anthropic/v1/messages", json=body, headers={"x-evokai-key": shop.key}
    )
    found = re.search(r"https://evokai\.test(/agent/data/send/[0-9a-f]{32})", r.text)
    return r.text, found.group(1) if found else ""


async def test_a_stopped_message_is_sent_after_the_persons_yes(shop: Shop) -> None:
    c = shop.env.client
    assert not (await _stopped(shop))[1]  # the group lets nobody decide
    text, at = await _stopped(shop, "input.secrets")
    assert at and SECRET not in text
    assert (await _stopped(shop, "input.secrets"))[1] == at  # the tool's other tries: one link
    # The person signs in first, and comes back here.
    c.cookies.clear()
    r = await c.get(at)
    assert r.status_code == 303 and at.replace("/", "%2F") in r.headers["location"]
    # Somebody else's link opens nothing.
    other, _ = await shop.person("Somebody")
    await shop.sign_in(other)
    assert (await c.get(at)).status_code == 409
    await shop.sign_in()
    page = await c.get(at)
    assert page.status_code == 200 and SECRET not in page.text and "…" in page.text
    # Only the page's own form answers.
    assert (await c.post(at, data={"answer": "send"}, headers=HERE)).status_code == 403
    form = {**hidden(page.text), "answer": "hide"}
    r = await c.post(at, data=form, headers=HERE)
    assert r.status_code == 200, r.text
    assert (await c.get(at)).status_code == 409  # answered: the link is over
    chosen = await shop.env.svc.gateway.choices.every(shop.key_id)
    assert [x["do"] for x in chosen.values()] == ["hide"]
    assert not (await _stopped(shop, "input.secrets"))[1]  # it goes, with the value hidden


async def test_a_lasting_choice_can_be_taken_back(shop: Shop) -> None:
    c = shop.env.client
    _, at = await _stopped(shop, "input.secrets")
    await shop.sign_in()
    form = {**hidden((await c.get(at)).text), "answer": "send", "always": "yes"}
    r = await c.post(at, data=form, headers=HERE)
    assert r.status_code == 200 and "/agent/data/sent" in r.text
    page = await c.get("/agent/data/sent")
    assert "AWS_ACCESS_KEY_" in page.text and SECRET not in page.text
    name = re.findall(r'name="name" value="([^"]+)"', page.text)[0]
    r = await c.post("/agent/data/sent", data={**hidden(page.text), "name": name}, headers=HERE)
    assert r.status_code == 303
    assert "Evokai asks you every time" in (await c.get("/agent/data/sent")).text
    assert not await shop.env.svc.gateway.choices.every(shop.key_id)


async def test_a_link_is_worth_nothing_once_the_group_decides_again(shop: Shop) -> None:
    c = shop.env.client
    _, at = await _stopped(shop, "input.secrets")
    await shop.sign_in()
    form = {**hidden((await c.get(at)).text), "answer": "send"}
    await c.patch(f"{GW}/{shop.gw}", json={"people_decide": []}, headers=OP)
    assert (await c.post(at, data=form, headers=HERE)).status_code == 409
    assert not await shop.env.svc.gateway.choices.every(shop.key_id)


# The application's own limits


async def _limit(shop: Shop, *rules: dict[str, Any]) -> None:
    env = shop.env
    r = await env.client.put(
        "/agent/v1/admin/ask-rules",
        json={"rules": list(rules)},
        headers={"Authorization": f"Bearer {env.admin_key}"},
    )
    assert r.status_code == 200, r.text


async def test_the_applications_amount_limits_hold_for_a_shared_tool(shared: Shop) -> None:
    over = {"argument": "amount", "op": ">", "value": "100"}
    await _limit(
        shared,
        {"action": "orders_month", "effect": "refuse", "amount": over},
        {"action": "orders_month", "effect": "ask", "amount": {**over, "value": "50"}},
        {"action": "stock_*"},
    )
    said = await shared.call(READ, {"amount": 101})
    assert not said.ok and "Do not retry it" in said.text
    assert not (await shared.call(READ, {"amount": "1.500"})).ok
    assert shared.calls == []
    # Over the lower limit it waits for the person, though a tool that reads runs at once.
    assert "Not done yet" in (await shared.call(READ, {"amount": 60})).text
    assert (await shared.call(READ, {"amount": 50})).ok
    assert shared.calls == [("orders_month", {"amount": 50})]


async def test_a_yes_does_not_outlive_a_limit_and_a_total_counts_each_person(shared: Shop) -> None:
    limit = {"argument": "amount", "op": ">", "value": "100", "per": "day"}
    first = await shared.ask({"amount": 70})
    second = await shared.ask({"amount": 60})
    await _limit(shared, {"action": "order_refund", "effect": "refuse", "amount": limit})
    await shared.sign_in()
    await shared.answer(first)
    await shared.answer(second)
    assert shared.calls == [("order_refund", {"amount": 70})]
    assert "Do not retry it" in (await shared.mcp().call_tool("check_request", {"id": second})).text


async def test_a_limit_for_people_with_a_tag_holds_where_nobody_says_the_tags(shared: Shop) -> None:
    over = {"argument": "amount", "op": ">", "value": "100"}
    team = {"action": "orders_month", "tags": ["team:ops"]}
    await _limit(shared, {**team, "effect": "refuse", "amount": over})
    assert not (await shared.call(READ, {"amount": 101})).ok and shared.calls == []
    assert (await shared.call(READ, {"amount": 100})).ok
    await _limit(shared, {**team, "effect": "refuse"})
    assert not (await shared.call(READ, {"amount": 1})).ok and len(shared.calls) == 1


async def test_a_new_key_does_not_start_a_person_s_total_again(shared: Shop) -> None:
    limit = {"argument": "amount", "op": ">", "value": "100", "per": "day"}
    await _limit(shared, {"action": "orders_month", "effect": "refuse", "amount": limit})

    async def key(label: str, email: str | None = None) -> tuple[str, str]:
        body = {"label": label, **({"email": email} if email else {})}
        r = await shared.env.client.post(f"{GW}/{shared.gw}/people", json=body, headers=OP)
        assert r.status_code == 201, r.text
        return r.json()["key"], r.json()["id"]

    async def spend(key: str, amount: int) -> bool:
        return (await shared.mcp(key).call_tool(READ, {"amount": amount})).ok

    old, ident = await key("laptop", "mia@acme.example")
    assert await spend(old, 60)
    r = await shared.env.client.delete(f"{GW}/{shared.gw}/people/{ident}", headers=OP)
    assert r.status_code == 200, r.text
    new, _ = await key("new laptop", "Mia@acme.example")
    assert not await spend(new, 60)
    # Asked for by their address, all of it is in their export and goes with them.
    who = {"email": "mia@acme.example"}
    c = shared.env.client
    r = await c.post(f"{GW}/{shared.gw}/privacy/export", json=who, headers=OP)
    assert [(x["value"], x["tool"]) for x in r.json()["limitedCalls"]] == [("60", "orders_month")]
    r = await c.post(f"{GW}/{shared.gw}/privacy/erase", json=who, headers=OP)
    assert r.status_code == 200, r.text
    async with shared.env.svc.db.read() as s:
        assert (await s.execute(sa.select(m.CallAmount.id))).first() is None
    # Without an address nobody knows that two keys are one person's: each has its own total.
    for one in (shared.key, (await key("somebody"))[0]):
        assert await spend(one, 60) and not await spend(one, 60)
    async with shared.env.svc.db.read() as s:
        rows = (await s.execute(sa.select(m.CallAmount.subject))).scalars().all()
    assert set(rows) == {f"gateway:{shared.key_id}", *(x for x in rows if "e:" not in x)}
    assert len(set(rows)) == 2


async def test_a_rule_that_needs_a_manager_holds_for_a_shared_tool(shared: Shop) -> None:
    await _limit(
        shared,
        {"action": "orders_month", "effect": "manager", "approvers": {"roles": ["owner"]}},
    )
    said = await shared.call(READ, {"order": 1})
    assert "a manager" in said.text and shared.calls == []
    rid = request_id(said.text)
    c = shared.env.client
    at = f"{GW}/{shared.gw}/data/requests/{rid}/confirm"

    async def press(role: str, name: str) -> httpx.Response:
        c.cookies.clear()
        c.cookies.set(
            "evokai_console", await console(shared.env, {"team": role}, name), path="/agent"
        )
        return await c.post(at, headers=CONSOLE)

    r = await press("operator", "op")
    assert (r.status_code, r.json()["error"]) == (403, "not_approver")
    # Nothing says who the key's person is: nobody can tell that it is not them.
    r = await press("owner", "boss")
    assert (r.status_code, r.json()["error"]) == (403, "requester_unknown")

    async def is_(email: str) -> None:
        async with shared.env.svc.db.session() as s:
            await s.execute(
                sa.update(m.ApiKey).where(m.ApiKey.id == shared.key_id).values(email=email)
            )
        await shared.env.svc.auth.forget_cached_keys()

    user = (await shared.env.svc.store.console_users.all())[0]
    await is_(user.email)
    r = await press("owner", "boss")
    assert (r.status_code, r.json()["error"]) == (403, "own_request")
    # Another address on the key while the call waits makes nobody a second person.
    await is_("ann@acme.example")
    r = await press("owner", "boss")
    assert (r.status_code, r.json()["error"]) == (403, "requester_unknown")
    rid = request_id((await shared.call(READ, {"order": 1})).text)
    at = f"{GW}/{shared.gw}/data/requests/{rid}/confirm"
    r = await press("owner", "boss")
    assert r.json() == {"state": "done"} and len(shared.calls) == 1
    assert (await press("owner", "boss")).status_code == 409 and len(shared.calls) == 1
