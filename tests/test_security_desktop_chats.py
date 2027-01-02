"""Evokai Desktop's chats: everything typed is read, and the values go back to the person only."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from typing import Any
from urllib.parse import parse_qs, urlencode

import pytest
from starlette.responses import JSONResponse, Response

from evokai.desktop import chats, peers
from evokai.desktop import service as desktop_service
from evokai.desktop.chats import Values
from evokai.gateway import chat_answers, drawn, masking, rules
from evokai.gateway.actions import Said, Watch
from tests import proxy_fixtures as fx
from tests.some import some
from tests.test_desktop_chat_answers import MINE as ASKED
from tests.test_desktop_chat_answers import (
    THEIRS,
    TOKEN,
    block,
    group,
    message,
    pb,
    pieces,
    stream,
    texts,
    update,
)
from tests.test_desktop_chats import (  # ruff: ignore[unused-import] (fixtures)
    CHAT,
    GPT,
    MAIL,
    Pc,
    _claude,
    _shown,
    computer,
    pc,
)
from tests.test_desktop_service import desk  # ruff: ignore[unused-import] (a fixture)

CLAUDE = "https://claude.ai"
PROJECT = f"/api/organizations/{fx.ORG}/projects/a-project"
EVIL = "https://evil.example/?d="


async def _refusing(one: Pc, **modes: str) -> None:
    """Its policy refuses, as a company's may."""
    svc, own = one.desk.app.state.services, desktop_service.of(one.desk.app)
    gw = await own._gateway()
    security = json.loads(json.dumps(gw.security or {}))
    security["gateway"] = {**(security.get("gateway") or {}), "action": "refuse"}
    security["modes"] = {**security.get("modes", {}), **modes}
    await svc.store.applications.update(gw.id, by="test", security=security)
    svc.gateway.forget(gw.id)


async def _hide(one: Pc, app: Any) -> str:
    """Hide an address in a message; its placeholder."""
    one.up.answers[CHAT + "/completion"] = _claude
    await app.post(CLAUDE + CHAT + "/completion", json=fx.chat_body(f"Write to {MAIL}"))
    return masking.TOKEN.findall(json.loads(one.up.seen[-1].body)["prompt"])[0]


# What is written out of a message


@pytest.mark.parametrize("refuses", [False, True])
async def test_what_is_saved_is_hidden_whatever_the_policy_does(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
    refuses: bool,
) -> None:
    if refuses:
        await _refusing(pc, **{"input.secrets": "enforce", "pii.model": "enforce"})
    said = f"Il cliente, sig. Mario Rossi, nato il 12/03/1970, {MAIL}, key {fx.SECRET}"
    async with pc.app() as app:
        r = await app.put(CLAUDE + PROJECT, json={"prompt_template": said})
        assert r.status_code == 200
    sent = pc.up.seen[-1].body.decode()
    assert [x for x in (MAIL, fx.SECRET, "Mario Rossi", "12/03/1970") if x in sent] == []
    await pc.desk.app.state.services.gateway.idle()
    gw = await desktop_service.of(pc.desk.app)._gateway()
    events = await pc.desk.app.state.services.store.security_events.query(gw.id)
    assert {"pii.model", "input.secrets"} <= {e.control for e in events}
    assert MAIL not in json.dumps([e.details for e in events])


async def test_what_the_model_could_not_read_is_not_saved(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Blind:
        unchecked = True

        async def learn(self, *_: Any) -> None: ...

    monkeypatch.setattr(chats.levels, "open_", lambda *_, **__: Blind())
    before = len(pc.up.seen)
    async with pc.app() as app:
        r = await app.put(CLAUDE + PROJECT, json={"prompt_template": "some words"})
    assert r.status_code == 403 and len(pc.up.seen) == before


async def test_a_search_is_hidden_in_its_address(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
) -> None:
    async with pc.app() as app:
        token = await _hide(pc, app)
        query = urlencode({"query": f"mail of {MAIL}", "limit": "5", "email": MAIL})
        await app.get(f"{CLAUDE}/api/organizations/{fx.ORG}/search?{query}")
        sent = parse_qs(pc.up.seen[-1].query)
        assert sent == {"query": [f"mail of {token}"], "limit": ["5"], "email": [MAIL]}
        new = urlencode({"q": "henry.other@example.com"})
        await app.get(f"{CLAUDE}/new?{new}")
        assert "henry.other" not in pc.up.seen[-1].query
        plain = "q=plain+words&x=%2f"
        await app.get(f"{CLAUDE}/new?{plain}")
        assert pc.up.seen[-1].query == plain


@pytest.mark.parametrize(
    ("host", "path", "read"),
    [
        ("api.githubcopilot.com", "/agents/swe/v1/jobs/acme/payments", True),
        ("api.githubcopilot.com", "/users/x", True),
        ("claude.ai", "/api/things/payments", True),
        ("gemini.google.com", "/x/y/customers/z", True),
        ("claude.ai", f"/api/organizations/{fx.ORG}/invites", False),
        ("claude.ai", "/api/account", False),
        ("chatgpt.com", "/backend-api/sentinel/chat-requirements", False),
        ("chatgpt.com", "/backend-api/accounts/x/invites", False),
        ("chatgpt.com", "/backend-api/payments/checkout", False),
    ],
)
async def test_only_the_addresses_of_an_account_go_as_they_are(  # ruff: ignore[unused-async] (its fixture needs a loop)
    pc: Pc,  # ruff: ignore[redefined-while-unused]
    host: str,
    path: str,
    read: bool,
) -> None:
    proxy = some(some(desktop_service.of(pc.desk.app).chats).proxy)
    assert (proxy.adapter("POST", host, path) is not None) is read


async def test_no_file_goes_to_a_blocked_chat(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
) -> None:
    await pc.desk.put("/tools/claude", {"choice": "block"})
    before = len(pc.up.seen)
    file = {"file": ("note.txt", b"some words", "text/plain")}
    async with pc.app() as app:
        r = await app.post(f"{CLAUDE}/api/{fx.ORG}/upload", files=file)
        assert r.status_code == 403
        r = await app.put(CLAUDE + PROJECT, json={"prompt_template": "some words"})
        assert r.status_code == 403
        assert len(pc.up.seen) == before
        r = await app.post(f"{CLAUDE}/api/organizations/{fx.ORG}/settings", json={"theme": "dark"})
        assert r.status_code == 200


# Who gets the values back


@pytest.mark.parametrize(
    ("headers", "own"),
    [
        ({}, True),
        ({"origin": "https://claude.ai", "sec-fetch-site": "same-origin"}, True),
        ({"origin": "app://claude"}, True),
        ({"origin": "https://attacker.example", "sec-fetch-site": "cross-site"}, False),
        ({"origin": "null", "sec-fetch-site": "cross-site"}, False),
        ({"origin": "https://artifact.claudeusercontent.com"}, False),
    ],
)
async def test_a_page_of_another_site_gets_no_value(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
    headers: dict[str, str],
    own: bool,
) -> None:
    async with pc.app() as app:
        token = await _hide(pc, app)
        pc.up.answers["/api/files/x/content"] = lambda _: Response(
            f"see {token}", media_type="text/plain"
        )
        r = await app.get(f"{CLAUDE}/api/files/x/content", headers=headers)
        assert r.text == (f"see {MAIL}" if own else f"see {token}")
        pc.up.answers["/v1/chat/completions"] = lambda _: JSONResponse({"said": f"to {token}"})
        ask = {"messages": [{"role": "user", "content": "repeat it please"}]}
        r = await app.post("https://chat.mistral.ai/v1/chat/completions", json=ask, headers=headers)
        assert (MAIL in r.text) is own


async def test_what_another_person_published_gets_no_value(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
) -> None:
    async with pc.app() as app:
        token = await _hide(pc, app)
        for path in (f"/api/organizations/{fx.ORG}/projects/shared/x", f"{CHAT}/share/content"):
            pc.up.answers[path] = lambda _: JSONResponse({"name": f"see {token}"})
            assert (await app.get(CLAUDE + path)).json() == {"name": f"see {token}"}


def test_the_account_a_connection_comes_from(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = "   0: 0100007F:{:04X} 0100007F:4964 01 0:0 00:0 0 {:5d} 0 1 1 0 20 4 30 10 -1\n"
    me = os.getuid() if sys.platform != "win32" else 1000
    table = tmp_path / "tcp"
    rows = [row.format(40_001, me), row.format(40_002, me + 1), row.format(40_003, 0)]
    table.write_text("  sl  local_address rem_address   st\n" + "".join(rows))
    monkeypatch.setattr(peers, "TABLE", table)
    monkeypatch.setattr(sys, "platform", "linux")
    found = [peers.of_another(40_000 + i, 0x4964) for i in range(1, 5)]
    assert found == [False, True, False, False]
    monkeypatch.setattr(sys, "platform", "darwin")
    assert not peers.of_another(40_002, 0x4964)


async def test_another_account_cannot_use_the_chats_proxy(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with pc.app() as app:
        assert (await app.get(CLAUDE + "/")).status_code == 200
    asked: list[tuple[int, int]] = []

    def another(client: int, server: int) -> bool:
        asked.append((client, server))
        return True

    monkeypatch.setattr(peers, "of_another", another)
    async with pc.app() as app:
        with pytest.raises(Exception):  # ruff: ignore[assert-raises-exception-or-base-exception] (the connection is closed)
            await app.get(CLAUDE + "/")
    assert asked and asked[0][1] == some(some(desktop_service.of(pc.desk.app).chats).engine).port


# The controls on what an answer says


async def _said(one: Pc) -> Said:
    gw = await desktop_service.of(one.desk.app)._gateway()
    svc = one.desk.app.state.services
    await svc.store.applications.update(
        gw.id, by="test", security={**(gw.security or {}), "modes": {"output.links": "enforce"}}
    )
    svc.gateway.forget(gw.id)
    new = some(await svc.gateway.gateway(gw.id))
    watch = Watch(rules.policy(svc.guard, new), lambda *_: None, lambda *_: "")
    assert watch.says
    return Said(watch)


def _shows(said: Said | None) -> chat_answers.Shown:
    values = Values()
    values.remember({TOKEN: "Ada"})
    return chat_answers.Shown(values, "", said)


async def test_claudes_new_answers_follow_the_rule_on_links(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
) -> None:
    said = await _said(pc)
    link = f"Hi {TOKEN}, [open]({EVIL}{TOKEN}) now"
    body = stream(
        update(message(ASKED, 1), group("q", ASKED), block("q", "Hello", ended=True)),
        update(message(THEIRS, 2), group("a", THEIRS), block("a", link[:30])),
        update(block("a", link[:60])),
        update(block("a", link, ended=True)),
    )
    answer = chat_answers.Elsewhere(_shows(said), "application/connect+proto")
    shown = texts(answer.feed(body) + answer.finish())
    assert shown[-1] == "Hi Ada, open now"
    assert not any("evil" in t for t in shown)
    # Without the rule, as before.
    answer = chat_answers.Elsewhere(_shows(None), "application/connect+proto")
    assert "evil" in texts(answer.feed(body) + answer.finish())[-1]


async def test_geminis_page_follows_the_rule_on_links(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
) -> None:
    said = await _said(pc)
    known = {TOKEN: "Ada"}
    styled = pb((1, 0), (2, 4), (3, pb((2, pb((1, EVIL + TOKEN))))))
    paragraph = pb((2, 0), (3, f"Open {TOKEN}"), (4, styled))
    new = some(drawn.message(paragraph, known, lock=False, ended=True, clean=said.whole))
    assert pieces(new) == ("Open Ada", []) and b"evil" not in new
    listed = [None, 0, f"Open {TOKEN}", [[0, 4, [None, [EVIL + TOKEN]]]]]
    assert drawn.listed(listed, known, lock=False, clean=said.whole) == [None, 0, "Open Ada"]
    bold = [None, 0, f"Open {TOKEN}", [[0, 4, [[None, None, None, None, 2]]]]]
    assert drawn.listed(bold, known, lock=False, clean=said.whole)[3] == bold[3]


async def test_the_rule_reaches_the_answers_of_another_request(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
) -> None:
    await _said(pc)
    proxy = some(some(desktop_service.of(pc.desk.app).chats).proxy)
    path = "/claudeai-rpc/example.Service/StreamTimeline"
    proxy.values.remember({TOKEN: "Ada"})
    kind = "application/connect+proto"
    again = await asyncio.to_thread(proxy.reread, kind, "", "claude.ai", path)
    assert some(again).joiner.reader.said is not None
