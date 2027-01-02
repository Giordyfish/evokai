"""A real server and a real computer: rules that arrive at once, and joining by signing in."""

from __future__ import annotations

import asyncio
import json
import plistlib
import re
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import sqlalchemy as sa

from evokai.core.changes import RULES, Bell
from evokai.core.security import generate_desktop_key, parse_desktop_key, parse_gateway_key
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.desktop import company, managed
from evokai.gateway import desktops
from evokai.guard import secrets
from tests.conftest import Env
from tests.test_console_sso import FakeIdp, idp
from tests.test_data_door import HERE, hidden
from tests.test_desktop_service import Desk, desk
from tests.test_gateway import GW, OP, Gate, Upstream, _gateway

__all__ = ["desk", "idp"]
SERVER = "https://evokai/agent"
PATH = "/agent/gw/desktop"


async def linked(env: Env, desk: Desk) -> Gate:
    """A gateway with one person, and the computer's way to reach it."""
    gate = await _gateway(env, Upstream())
    transport = env.client._transport
    desk.app.state.desktop.company.client = httpx.AsyncClient(transport=transport)
    return gate


async def call(desk: Desk, method: str, path: str, status: int = 200, **more: Any) -> Any:
    r = await desk.client.request(method, f"/agent/v1/desktop{path}", headers=desk.operator, **more)
    assert r.status_code == status, r.text
    return r.json()


async def until(what: Any, seconds: float = 8) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if (got := await what()) not in (None, False):
            return got
        await asyncio.sleep(0.05)
    raise AssertionError("it did not happen")


async def test_a_waiting_computer_is_answered_when_the_rules_change(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    key = {"x-evokai-key": gate.key}
    now = (await env.client.get(f"{PATH}/rules", headers=key)).json()
    assert now["wait"] == desktops.WAIT_SECONDS and len(now["revision"]) == 16
    ask = {"have": now["revision"], "wait": 0.2}
    r = await env.client.get(f"{PATH}/rules", params=ask, headers=key)
    assert r.json() == {"same": True}
    # Other rules than the ones it has: at once, without waiting.
    r = await env.client.get(f"{PATH}/rules", params={"have": "old", "wait": 20}, headers=key)
    assert r.json() == now

    waiting = asyncio.create_task(
        env.client.get(
            f"{PATH}/rules", params={"have": now["revision"], "wait": 20}, headers=key, timeout=30
        )
    )
    await asyncio.sleep(0.2)
    assert not waiting.done()
    t0 = time.monotonic()
    r = await env.client.patch(f"{GW}/{gate.id}", json={"blocked_tools": ["chatgpt"]}, headers=OP)
    assert r.status_code == 200, r.text
    said = (await waiting).json()
    assert time.monotonic() - t0 < 2
    assert said["settings"]["blocked_tools"] == ["chatgpt"]
    assert said["revision"] != now["revision"]


async def test_a_revoked_person_does_not_wait_any_more(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    key = {"x-evokai-key": gate.key}
    have = (await env.client.get(f"{PATH}/rules", headers=key)).json()["revision"]
    waiting = asyncio.create_task(
        env.client.get(f"{PATH}/rules", params={"have": have, "wait": 20}, headers=key, timeout=30)
    )
    await asyncio.sleep(0.2)
    r = await env.client.delete(f"{GW}/{gate.id}/people/{gate.key_id}", headers=OP)
    assert r.status_code == 200, r.text
    r = await asyncio.wait_for(waiting, 3)
    assert r.status_code == 401 and r.json()["error"] == "key"


async def test_the_change_of_another_instance_rings_here(env: Env) -> None:
    from evokai.core import changes

    for what, ids in (("gateway", {"gateway": "x"}), ("keys", {}), ("policy", {})):
        assert what in RULES
        event = env.svc.changed.next()
        await changes._apply_and_ring(env.svc, {"what": what, **ids})
        assert event.is_set()
    event = env.svc.changed.next()
    await changes._apply_and_ring(env.svc, {"what": "agents", "app": "x"})
    assert not event.is_set()


async def test_a_bell_wakes_who_waited_before_not_after() -> None:  # ruff: ignore[unused-async]
    bell = Bell()
    before = bell.next()
    bell.ring()
    assert before.is_set() and not bell.next().is_set()


async def test_a_change_on_the_server_holds_on_the_computer_at_once(env: Env, desk: Desk) -> None:
    gate = await linked(env, desk)
    view = await call(desk, "POST", "/company", json={"address": SERVER, "key": gate.key})
    assert view["company"]["live"] is True

    async def computers() -> list[dict[str, Any]]:
        people = (await env.client.get(f"{GW}/{gate.id}/people", headers=OP)).json()["items"]
        return people[0]["computers"]

    async def current() -> bool:
        return any(c["current"] for c in await computers())

    await until(current)
    asking = desk.app.state.desktop.company
    t0 = time.monotonic()
    r = await env.client.patch(f"{GW}/{gate.id}", json={"blocked_tools": ["codex"]}, headers=OP)
    assert r.status_code == 200
    assert not await current()  # the console says so until the computer answers

    async def holds() -> bool:  # ruff: ignore[unused-async]
        return asking.rules["settings"].get("blocked_tools") == ["codex"]

    await until(holds)
    await until(current)
    assert time.monotonic() - t0 < 8
    view = await call(desk, "GET", "/protection")
    assert view["company"]["refuses"]["codex"] == "tool"
    assert view["company"]["refuses"]["gemini_cli"] == "provider"  # this gateway has Anthropic only
    assert "claude_code" not in view["company"]["refuses"]
    await call(desk, "DELETE", "/company")
    assert await computers() == []


async def test_a_server_that_does_not_wait_is_asked_as_before(
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []
    slept: list[float] = []

    async def pulse(self: Any) -> None:  # ruff: ignore[unused-async, unused-function-parameter]
        asked.append("pulse")

    async def sleep(seconds: float) -> None:  # ruff: ignore[unused-async]
        slept.append(seconds)
        if len(slept) == 3:
            co.state = {}

    co = desk.app.state.desktop.company
    monkeypatch.setattr(company.Company, "pulse", pulse)
    monkeypatch.setattr(company.asyncio, "sleep", sleep)
    co.state = {"rules": {"every": 300}}
    await co._loop()
    assert asked == ["pulse"] * 3 and slept == [300, 300, 300]
    # A server that cannot be reached is asked less and less often.
    slept.clear()
    asked.clear()
    co.state, co.reached = {"rules": {"every": 300, "wait": 25}}, False
    await co._loop()
    assert [round(x / y, 0) for x, y in zip(slept, (5, 15, 60), strict=True)] == [1, 1, 1]
    co.reached = True


async def test_a_proxy_that_cuts_the_open_request_is_noticed(
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    co = desk.app.state.desktop.company
    did: list[str] = []

    async def pulse(self: Any) -> None:  # ruff: ignore[unused-async]
        did.append("pulse")
        self.reached = True

    async def wait(self: Any, seconds: float) -> None:  # ruff: ignore[unused-async, unused-function-parameter]
        did.append("wait")
        self.reached = False

    async def sleep(seconds: float) -> None:  # ruff: ignore[unused-async]
        if seconds == 300:  # now and then, like a server that does not wait
            co.state = {}

    monkeypatch.setattr(company.Company, "pulse", pulse)
    monkeypatch.setattr(company.Company, "wait", wait)
    monkeypatch.setattr(company.asyncio, "sleep", sleep)
    # A computer just turned on: its clock starts from zero, and the server is still asked first.
    monkeypatch.setattr(company, "time", SimpleNamespace(monotonic=lambda: 10.0))
    co.state = {"rules": {"every": 300, "wait": 25}}
    await co._loop()
    assert did == ["pulse", "wait"] * 3 + ["pulse"]


async def test_the_service_stops_without_waiting_for_the_computers(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    key = {"x-evokai-key": gate.key}
    have = (await env.client.get(f"{PATH}/rules", headers=key)).json()["revision"]
    ask = {"have": have, "wait": 20}
    waiting = asyncio.create_task(
        env.client.get(f"{PATH}/rules", params=ask, headers=key, timeout=30)
    )
    await asyncio.sleep(0.2)
    env.svc.changed.stop()
    assert (await asyncio.wait_for(waiting, 2)).json() == {"same": True}
    r = await asyncio.wait_for(env.client.get(f"{PATH}/rules", params=ask, headers=key), 2)
    assert r.json() == {"same": True}


async def test_a_new_computer_never_puts_out_one_in_use(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    d, verifier = env.svc.store.desktops, "v" * 43

    async def enter() -> httpx.Response:
        code = await d.code(env.svc.shared, gate.key_id, company.challenge(verifier))
        return await env.client.post(f"{PATH}/enter", json={"code": code, "verifier": verifier})

    first = (await enter()).json()["key"]
    await d.used(first)
    for _ in range(desktops.MAX_COMPUTERS - 1):
        assert (await enter()).status_code == 200
    r = await enter()
    assert r.status_code == 409 and r.json()["error"] == "computers"
    # The sign-ins nobody finished make room, not the computer in use.
    g = m.DesktopLogin
    async with env.svc.db.session() as s:
        old = utcnow() - 2 * desktops.UNUSED
        await s.execute(sa.update(g).values(created_at=old))
    assert (await enter()).status_code == 200
    async with env.svc.db.session() as s:
        assert (await s.execute(sa.select(sa.func.count()).select_from(g))).scalar_one() == 2
    r = await env.client.get(f"{PATH}/rules", headers={"x-evokai-key": first})
    assert r.status_code == 200


async def test_giving_up_while_joining_does_not_undo_it(
    env: Env,
    desk: Desk,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = await linked(env, desk)
    co, verifier = desk.app.state.desktop.company, "v" * 43
    code = await env.svc.store.desktops.code(
        env.svc.shared, gate.key_id, company.challenge(verifier)
    )
    co._signing = company.SignIn(SERVER, "s" * 43, verifier, time.monotonic() + 60)
    assert await co.returned("s" * 43, code)
    real = co.look

    async def look(url: str, key: str) -> Any:
        found = await real(url, key)
        await co.give_up()
        return found

    monkeypatch.setattr(co, "look", look)
    await call(desk, "POST", "/company", json={"signed": True})
    await co.pulse()
    assert co.rules is not None


async def test_a_key_revoked_during_the_sign_in_says_so(desk: Desk) -> None:
    co = desk.app.state.desktop.company
    for status, body, why in (
        (401, {"error": "key"}, "company_signin_failed"),
        (409, {"error": "computers"}, "company_computers"),
    ):
        reply = httpx.Response(status, json=body)
        co.client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _, r=reply: r))
        co._signing = company.SignIn(SERVER, "s" * 43, "v" * 43, time.monotonic() + 60)
        r = await desk.client.get(
            "/agent/v1/desktop/company/return", params={"state": "s" * 43, "code": "c" * 43}
        )
        assert r.status_code == 400
        said = await call(desk, "GET", "/company/sign-in")
        assert said == {"state": "failed", "look": None, "why": why}


async def browser(env: Env, url: str, key: str) -> httpx.Response:
    """A person's browser: sign in with the key, then say yes. The way back is returned."""
    c = env.client
    c.cookies.clear()
    at = url.removeprefix("https://evokai")
    r = await c.get(at)
    assert r.status_code == 303 and "/data/sign-in?next=" in r.headers["location"], r.text
    signin = r.headers["location"]
    page = await c.get(signin)
    assert page.status_code == 200 and "Evokai Desktop" in page.text
    goto = parse_qs(urlsplit(signin).query)["next"][0]
    r = await c.post("/agent/data/sign-in", data={"next": goto, "key": key}, headers=HERE)
    assert r.status_code == 303 and r.headers["location"] == goto, r.text
    page = await c.get(goto)
    assert page.status_code == 200 and "Connect this computer to" in page.text
    assert "form-action 'self' http://127.0.0.1:" in page.headers["content-security-policy"]
    return await c.post(goto, data=hidden(page.text), headers=HERE)


async def test_a_person_joins_by_signing_in(env: Env, desk: Desk) -> None:
    gate = await linked(env, desk)
    # Nothing is shared with people's AI apps: the sign-in for computers works all the same.
    assert (await env.client.get("/agent/data")).status_code == 404
    assert (await call(desk, "GET", "/company/sign-in"))["state"] == "none"
    url = (await call(desk, "POST", "/company/sign-in", json={"address": "https://evokai"}))["url"]
    assert url.startswith(f"{SERVER}/data/computer?port=")
    assert (await call(desk, "GET", "/company/sign-in"))["state"] == "waiting"

    r = await browser(env, url, gate.key)
    back = r.headers["location"]
    assert r.status_code == 303 and back.startswith("http://127.0.0.1:"), r.text
    q = {k: v[0] for k, v in parse_qs(urlsplit(back).query).items()}
    assert urlsplit(q["iss"]).hostname == "evokai"  # the computer gives the code to nobody else
    # Somebody else's page cannot finish a sign-in this computer did not start.
    bad = await desk.client.get(urlsplit(back).path, params={**q, "state": "x" * 43})
    assert bad.status_code == 400
    page = await desk.client.get(back)
    assert page.status_code == 200 and "Go back to Evokai" in page.text
    assert (await desk.client.get(back)).status_code == 400  # once

    said = await call(desk, "GET", "/company/sign-in")
    assert said["state"] == "ready" and said["look"]["person"] and "key" not in json.dumps(said)
    assert (await call(desk, "GET", "/protection"))["company"] is None  # nothing changed yet
    view = await call(desk, "POST", "/company", json={"signed": True})
    assert view["company"]["name"] == said["look"]["company"]
    key = company.profile.read(desk.home)["company"]["key"]
    assert parse_desktop_key(key) and parse_gateway_key(key) is None
    await until(lambda: _seen(env))

    # The computer's key opens the desktop's own routes and no other door.
    r = await env.client.post(
        "/agent/gw/anthropic/v1/messages", json={"model": "m"}, headers={"x-evokai-key": key}
    )
    assert r.status_code == 401
    await call(desk, "DELETE", "/company")
    r = await env.client.get(f"{PATH}/rules", headers={"x-evokai-key": key})
    assert r.status_code == 401 and r.json()["error"] == "key"
    r = await env.client.get(f"{PATH}/rules", headers={"x-evokai-key": gate.key})
    assert r.status_code == 200  # the person's own key stays


async def _seen(env: Env) -> bool:
    async with env.svc.db.session() as s:
        return bool((await s.execute(sa.select(m.DesktopComputer))).scalars().all())


async def test_a_revoked_person_loses_the_computers_key_too(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    d, verifier = env.svc.store.desktops, "v" * 43
    code = await d.code(env.svc.shared, gate.key_id, company.challenge(verifier))
    bad = {"code": code, "verifier": "w" * 43}
    assert (await env.client.post(f"{PATH}/enter", json=bad)).status_code == 401
    good = {"code": code, "verifier": verifier}
    assert (await env.client.post(f"{PATH}/enter", json=good)).status_code == 401  # one use
    code = await d.code(env.svc.shared, gate.key_id, company.challenge(verifier))
    r = await env.client.post(f"{PATH}/enter", json={"code": code, "verifier": verifier})
    key = {"x-evokai-key": r.json()["key"]}
    assert (await env.client.get(f"{PATH}/rules", headers=key)).status_code == 200
    await env.client.delete(f"{GW}/{gate.id}/people/{gate.key_id}", headers=OP)
    assert (await env.client.get(f"{PATH}/rules", headers=key)).status_code == 401


async def test_the_work_account_opens_the_page_of_the_computer(env: Env, idp: FakeIdp) -> None:
    gate = await _gateway(env, Upstream())
    mail = "ada" + "@inkwell-books.example"
    r = await env.client.patch(
        f"{GW}/{gate.id}/people/{gate.key_id}", json={"email": mail}, headers=OP
    )
    assert r.status_code == 200
    c = env.client
    c.cookies.clear()
    goto = f"/agent/data/computer?port=18787&state={'s' * 43}&challenge={'c' * 43}"
    page = await c.get("/agent/data/sign-in", params={"next": goto})
    assert "sign-in/sso?next=" in page.text
    r = await c.get("/agent/data/sign-in/sso", params={"next": goto})
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    idp.codes["c1"] = {
        "claims": {"sub": "u1", "amr": ["mfa"], "email": mail, "email_verified": True},
        "nonce": q["nonce"],
        "challenge": q["code_challenge"],
        "redirect_uri": q["redirect_uri"],
    }
    r = await c.get("/agent/v1/console/sso/callback", params={"code": "c1", "state": q["state"]})
    assert r.headers["location"] == goto
    assert (await c.get(goto)).status_code == 200


@pytest.mark.parametrize(
    "query",
    [
        "",
        "port=80&state=S&challenge=C",
        "port=99999&state=S&challenge=C",
        "port=0080801&state=S&challenge=C",
        "port=18787&state=S",
    ],
)
async def test_the_page_refuses_what_no_computer_asks(env: Env, query: str) -> None:
    await _gateway(env, Upstream())
    query = query.replace("S", "s" * 43).replace("C", "c" * 43)
    r = await env.client.get(f"/agent/data/computer?{query}")
    assert r.status_code == 400 and "location" not in r.headers


async def test_why_a_sign_in_does_not_start(desk: Desk) -> None:
    async def old(request: httpx.Request) -> httpx.Response:  # ruff: ignore[unused-async]
        return httpx.Response(405 if request.url.path == PATH else 404, json={})

    desk.app.state.desktop.company.client = httpx.AsyncClient(transport=httpx.MockTransport(old))
    for address, code in (
        ("https://old.example", "company_signin"),
        ("http://a.example", "company_address"),
    ):
        said = await call(desk, "POST", "/company/sign-in", 400, json={"address": address})
        assert said["error"] == code
    said = await call(desk, "POST", "/company", 400, json={"signed": True})
    assert said["error"] == "company_signin"


def test_what_the_administrator_wrote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    linux, mac = tmp_path / "desktop.json", tmp_path / "evokai.plist"
    monkeypatch.setattr(managed, "LINUX", linux)
    monkeypatch.setattr(managed, "MACOS", mac)
    monkeypatch.setattr(managed, "_registry", lambda: " https://evokai.acme.example ")
    assert managed.server("linux") == managed.server("darwin") == ""
    assert managed.server("win32") == "https://evokai.acme.example"
    linux.write_text('{"server": "https://evokai.acme.example"}')
    mac.write_bytes(plistlib.dumps({"Server": "https://evokai.acme.example"}))
    assert managed.server("linux") == managed.server("darwin") == "https://evokai.acme.example"
    for broken in ("[]", "{", '{"server": 3}'):
        linux.write_text(broken)
        assert managed.server("linux") == ""
    mac.write_text("<plist><dict>")
    assert managed.server("darwin") == ""


async def test_an_invited_computer_says_so(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(managed, "server", lambda: SERVER)
    assert (await call(desk, "GET", "/protection"))["company"] == {"invited": SERVER}


def test_a_computers_key_is_a_secret_like_the_others() -> None:
    key = generate_desktop_key().value
    assert re.fullmatch(r"evk_pc_[0-9a-f]{12}_.{43}", key)
    assert secrets.redact(key)[0] != key
