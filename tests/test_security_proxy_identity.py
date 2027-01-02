"""Who a request is from: known only from what the provider answered to the login it carries."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import websockets
from starlette.responses import JSONResponse

from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.gateway.proxy import identity
from evokai.gateway.proxy.adapters import Answer
from evokai.gateway.proxy.identity import IdentityBook, Key
from tests import proxy_fixtures as fx
from tests.conftest import Env
from tests.proxy_harness import client_ssl
from tests.test_gateway_proxy import GW, OP, Gate, _gate, cli_message, req, stack
from tests.test_gateway_proxy_openai import (
    bearer,
    codex_http,
    codex_upgrade,
    copilot_chat,
    frame,
    learn_github,
)

CODEX = "https://chatgpt.com/backend-api/codex/responses"


async def _stored(gate: Gate, token: str) -> Any:
    key, _ = identity.openai_identity(bearer(token)) or (None, None)
    assert key is not None
    await gate.env.svc.gateway.idle()
    return await IdentityBook(gate.env.svc.db).lookup(key)


async def _person(env: Env, gate: Gate, label: str) -> None:
    r = await env.client.post(f"{GW}/{gate.id}/people", json={"label": label}, headers=OP)
    assert r.status_code == 201, r.text


# Only an answer of the provider's own binds


async def test_the_proxys_own_answer_says_nothing_of_a_login(tmp_path: Path) -> None:
    async with stack(tmp_path, ("openai",)) as s, s.client() as pc:
        await s.gate.policy({"modes": {"input.secrets": "enforce"}})
        forged = fx.chatgpt_jwt(user="user-mallory")
        auth = {"authorization": bearer(forged)}
        r = await pc.post(CODEX, json=fx.responses_body(f"key {fx.SECRET}"), headers=auth)
        assert r.status_code == 200 and b"a secret or credential" in r.content and not s.up.seen
        await asyncio.sleep(0.2)
        assert await _stored(s.gate, forged) is None
        # Nor do the paths that visitors use, or an answer that names somebody else.
        r = await pc.get("https://chatgpt.com/backend-anon/conversations", headers=auth)
        assert r.status_code == 200
        s.up.answers["/backend-api/me"] = lambda _: JSONResponse({"email": "mallory@example.org"})
        assert (await pc.get("https://chatgpt.com/backend-api/me", headers=auth)).status_code == 200
        await asyncio.sleep(0.2)
        assert await _stored(s.gate, forged) is None
        # The provider's own answer on a path that needs the login does.
        r = await pc.post(CODEX, json=fx.responses_body("hello"), headers=auth)
        assert r.status_code == 200
        for _ in range(100):
            if (b := await _stored(s.gate, forged)) is not None:
                break
            await asyncio.sleep(0.05)
        assert b is not None and b.email == fx.EMAIL
        # And that request is then the person's own.
        rows = await s.gate.records()
        assert sorted((r.outcome, r.person) for r in rows) == [
            ("blocked", "Ada (unconfirmed)"),
            ("forwarded", "Ada"),
        ]


async def test_a_websocket_proves_a_login_when_it_answers_not_by_being_open(tmp_path: Path) -> None:
    async with stack(tmp_path, ("openai",)) as s:
        token = fx.chatgpt_jwt(user="user-mallory")
        async with websockets.connect(
            "wss://chatgpt.com/backend-api/codex/responses",
            proxy=s.url,
            ssl=client_ssl(s.ca.root),
            additional_headers={"authorization": bearer(token)},
        ) as ws:
            await asyncio.sleep(0.2)
            assert await _stored(s.gate, token) is None
            await ws.send(json.dumps(fx.codex_create("hello")))
            while json.loads(await asyncio.wait_for(ws.recv(), 5))["type"] != "response.completed":
                pass
        assert (await _stored(s.gate, token)).email == fx.EMAIL  # it answered that login
        assert [r.person for r in await s.gate.records()] == ["Ada"]


@pytest.mark.parametrize(
    ("host", "path", "stands", "proof"),
    [
        ("chatgpt.com", "/backend-api/codex/responses", True, True),
        ("chatgpt.com", "/backend-api/f/conversation", True, True),
        ("chatgpt.com", "/backend-api/other", True, False),
        ("chatgpt.com", "/backend-anon/f/conversation", False, False),
        ("chatgpt.com", "/unauth-mweb/conversation/updates", False, False),
        ("api.openai.com", "/v1/responses", True, True),
        ("substrate.office.com", "/m365Copilot/Chathub/x", True, True),
        ("m365.cloud.microsoft", "/chat", True, False),
        ("copilot.microsoft.com", "/c/api/chat", False, False),
    ],
)
def test_where_a_login_counts(host: str, path: str, stands: bool, proof: bool) -> None:
    assert identity.needs_login(host, path) is stands
    assert identity.needs_login(host, path, proof=True) is proof


async def test_a_visitors_path_takes_nobodys_word(env: Env) -> None:
    gate = await _gate(env, ("openai",))
    body = fx.chatgpt_conversation("hello")
    for path, known in (
        ("/backend-api/f/conversation", True),
        ("/backend-anon/f/conversation", False),
    ):
        d = await gate.send(
            req("POST", "chatgpt.com", path, body, authorization=bearer(fx.chatgpt_jwt()))
        )
        assert (d.pending is not None) is known


async def test_what_an_unconfirmed_login_does_is_not_counted_for_the_person(env: Env) -> None:
    gate = await _gate(env, ("openai",))
    await gate.policy({
        "modes": {"abuse.rate": "enforce", "input.secrets": "enforce"},
        "abuse": {"requests_per_minute": 2},
    })
    forged = fx.chatgpt_jwt(user="user-mallory")
    for _ in range(4):
        d = await gate.send(codex_http(f"key {fx.SECRET}", token=forged))
        assert d.verdict is not None
    events = await gate.events()
    assert events and {e.subject for e in events} == {"Ada (unconfirmed)"}
    # Her own requests go on.
    token = fx.chatgpt_jwt()
    await gate.proxy.confirm(codex_http("hello", token=token))
    d = await gate.send(codex_http("hello", token=token))
    assert d.verdict is None and d.pending.person.counted == d.pending.person.key_id


# Accounts


async def test_an_organisation_left_is_forgotten(env: Env) -> None:
    gate = await _gate(env, ("github",), proxy_allowed_orgs={"github": ["example-org"]})
    await learn_github(gate, "/copilot_internal/user", fx.copilot_user())
    await learn_github(gate, "/copilot_internal/v2/token", fx.copilot_token_answer())
    assert (await gate.send(copilot_chat("hello"))).verdict is None
    await learn_github(gate, "/user", fx.github_user())  # says nothing of organisations
    await learn_github(gate, "/copilot_internal/v2/token", fx.copilot_token_answer())
    assert (await gate.send(copilot_chat("hello"))).verdict is None
    await learn_github(gate, "/copilot_internal/user", fx.copilot_user(orgs=()))
    await learn_github(gate, "/copilot_internal/v2/token", fx.copilot_token_answer())
    d = await gate.send(copilot_chat("hello"))
    assert d.verdict is not None and b"Account outside the company" in d.verdict.body


def test_an_answer_without_organisations_is_not_one_that_lists_none() -> None:
    account = fx.claude_account()
    assert identity.from_claude_account(account)[2] == fx.ORG
    assert identity.from_claude_account({**account, "memberships": []})[2] == ""
    assert identity.from_claude_account({"email_address": fx.EMAIL})[2] is None
    profile = fx.oauth_profile()
    assert identity.from_oauth_profile({**profile, "organization": None})[2] == ""
    assert identity.from_oauth_profile({"account": profile["account"]})[2] is None


async def test_an_account_keeps_its_limits_with_a_new_token(env: Env) -> None:
    gate = await _gate(env, proxy_default_gateway="dev", proxy_unidentified="record")
    await gate.proxy.refresh()
    ids = set()
    for token in ("one", "two"):
        await gate.learn_cli(email="stranger@example.com", token=token)
        d = await gate.send(cli_message("hello", token=token))
        ids.add(d.pending.person.key_id)
    await gate.learn_cli(email="other@example.com", token="three", account=fx.ACCOUNT[:-1] + "9")
    d = await gate.send(cli_message("hello", token="three", account=fx.ACCOUNT[:-1] + "9"))
    assert len(ids) == 1 and d.pending.person.key_id not in ids


async def test_a_github_login_is_nobodys_name(env: Env) -> None:
    gate = await _gate(env, ("github",), proxy_default_gateway="dev")
    await _person(env, gate, fx.GITHUB_LOGIN)
    await learn_github(gate, "/user", fx.github_user(email=None))
    await learn_github(gate, "/copilot_internal/v2/token", fx.copilot_token_answer())
    d = await gate.send(copilot_chat("hello"))
    assert isinstance(d.verdict, Answer) and d.pending is None
    (event,) = [e for e in await gate.events() if e.control == "proxy.unidentified"]
    assert event.details["account"] == "github:1"  # what an administrator labels them with


async def test_another_account_in_the_body_is_refused_whatever_the_settings(env: Env) -> None:
    gate = await _gate(env, proxy_default_gateway="dev", proxy_unidentified="record")
    await gate.proxy.refresh()
    await gate.learn_cli()
    d = await gate.send(cli_message("hello", account=fx.ACCOUNT[:-1] + "9"))
    assert isinstance(d.verdict, Answer) and d.pending is None
    assert [(e.control, e.rule) for e in await gate.events()] == [
        ("proxy.unidentified", "account_mismatch")
    ]


async def test_a_websocket_binds_when_its_server_answers(env: Env) -> None:
    gate = await _gate(env, ("openai",))
    adapter = gate.proxy.frame_adapter("chatgpt.com", "/backend-api/codex/responses")
    assert adapter is not None
    up = codex_upgrade()
    sent = await gate.proxy.frame(up, adapter, frame(fx.codex_create("hello")))
    assert sent.pending is not None and sent.pending.person.unproved
    assert await _stored(gate, fx.chatgpt_jwt()) is None
    await gate.proxy.proved(up, adapter)
    assert (await _stored(gate, fx.chatgpt_jwt())).email == fx.EMAIL
    sent = await gate.proxy.frame(up, adapter, frame(fx.codex_create("hello again")))
    assert sent.pending is not None and not sent.pending.person.unproved


def test_two_logins_in_one_request() -> None:
    def asks(query: str = "", *tokens: str) -> Any:
        r = req("GET", "substrate.office.com", "/m365Copilot/x")
        r.headers, r.query = [("authorization", t) for t in tokens], query
        return r

    assert not identity.two_logins(asks())
    assert not identity.two_logins(asks("access_token=a", "Bearer a"))
    assert identity.two_logins(asks("access_token=a", "Bearer b"))
    assert identity.two_logins(asks("access_token=a&access_token=b"))
    assert identity.two_logins(asks("", "Bearer a", "Bearer b"))


async def test_a_binding_of_nothing_new_keeps_what_was_known(env: Env) -> None:
    book = IdentityBook(env.svc.db)
    key = Key("github", "token", "x")
    await book.bind(key, None, "1", "a")
    assert (await book.bind(key, fx.EMAIL, None, None)).org_id == "a"
    assert (await book.bind(key, None, None, "")).org_id == ""


async def test_an_organisation_counts_only_while_the_provider_names_it(env: Env) -> None:
    key = Key("github", "token", "x")
    await IdentityBook(env.svc.db).bind(key, fx.EMAIL, "1", "a")
    async with env.svc.db.session() as s:
        row = await s.get(m.ProxyIdentity, key.digest)
        assert row is not None
        row.org_at = utcnow() - timedelta(days=identity.ORG_DAYS + 1)
    book = IdentityBook(env.svc.db)
    found = await book.lookup(key)
    assert found is not None and (found.email, found.org_id) == (fx.EMAIL, None)
    # An answer that says nothing of organisations does not make it younger; one that names it does.
    assert (await book.bind(key, fx.EMAIL, None, None)).org_id is None
    assert (await book.bind(key, fx.EMAIL, None, "a")).org_id == "a"
    found = await IdentityBook(env.svc.db).lookup(key)
    assert found is not None and found.org_id == "a"
