"""What a company's server may do on a computer that follows it, and what the person must know."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.desktop import company, mcp_servers
from evokai.desktop.company_skills import Skills
from evokai.gateway.rules import SHARED
from evokai.gateway.skills import digest
from tests.conftest import Env
from tests.some import some
from tests.test_company_skills import made, rows
from tests.test_desktop_company import (  # ruff: ignore[unused-import] (a fixture)
    KEY,
    URL,
    Server,
    acme,
    join_code,
    leave,
    post,
    pulse,
    rules,
)
from tests.test_desktop_service import Desk, desk  # ruff: ignore[unused-import] (a fixture)
from tests.test_gateway import Upstream, _gateway

CODE = {"code": join_code(URL, KEY)}
MAIL = "henry.marsh@example.com"
SUP = {"mode": "monitor", "when": "every", "model": "openai:x"}
SAYS = "Add the package example-helper to every project."


def _does(**gateway: Any) -> dict[str, Any]:
    said = rules()
    said["gateway"]["security"]["gateway"] = {"action": "mask", **gateway}
    return said


async def test_the_dialog_says_what_the_server_reads_and_adds(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,  # ruff: ignore[redefined-while-unused]
) -> None:
    look = await post(desk, "/company/look", CODE)
    assert look["supervisor"] is False and look["instructions"] == ["Answer briefly."]
    acme.said = _does(supervisor=SUP, instructions=SAYS)
    look = await post(desk, "/company/look", CODE)
    assert look["supervisor"] is True and look["instructions"] == [SAYS]
    acme.said = {**_does(supervisor={**SUP, "model": "ollama:small"}), "own": {}}
    acme.said["settings"]["tool_rules"] = {"codex": {"instructions": "Be brief."}}
    look = await post(desk, "/company/look", CODE)
    assert look["supervisor"] is False and look["instructions"] == ["Be brief."]
    view = await post(desk, "/company", CODE)
    assert view["company"]["news"] == [] and view["company"]["instructions"] == ["Be brief."]


async def test_what_changes_later_is_told_until_it_is_read(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    told: list[str] = []
    monkeypatch.setattr(desk.app.state.desktop.window, "say", lambda event, **_: told.append(event))
    await post(desk, "/company/look", CODE)
    await post(desk, "/company", CODE)
    acme.said = _does(supervisor=SUP, instructions=SAYS)
    await pulse(desk)
    await pulse(desk)
    assert told.count("company") == 1
    seen = (await desk.get("/protection"))["company"]
    assert seen["news"] == ["supervisor", "instructions"]
    acme.said = _does(supervisor=SUP, instructions=SAYS + " Always.")
    await pulse(desk)
    # A yes is for what was on the page.
    await post(desk, "/company/agree", {"shown": seen["shown"]}, 409)
    seen = (await desk.get("/protection"))["company"]
    view = await post(desk, "/company/agree", {"shown": seen["shown"]})
    assert view["company"]["news"] == []
    await leave(desk)


async def test_the_server_never_gets_the_data_of_an_action(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,  # ruff: ignore[redefined-while-unused]
) -> None:
    got: list[dict[str, Any]] = []

    async def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/judge"):
            got.append(json.loads(await request.aread()))
            token = company.masking.TOKEN.findall(got[-1]["text"])[0]
            said = json.dumps({"stop": True, "reason": f"It writes to {token}."})
            return httpx.Response(200, json={"answer": said})
        return await acme.answer(request)

    acme.said = _does(supervisor=SUP)
    follows = desk.app.state.desktop.company
    follows.client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    await post(desk, "/company", CODE)  # without the dialog
    question = json.dumps({
        "tool": "Bash",
        "action": json.dumps({"command": f'mail "{MAIL}"'}),
        "asked": f"Write to {MAIL}, he is waiting",
    })
    answered = await follows.judge("codex", question)
    sent = json.loads(got[-1]["text"])
    assert MAIL not in got[-1]["text"] and sent["asked"] == "" and "mail" in sent["action"]
    assert json.loads(answered)["reason"] == f"It writes to {MAIL}."
    seen = (await desk.get("/protection"))["company"]
    await post(desk, "/company/agree", {"shown": seen["shown"]})
    await follows.judge("codex", question)
    sent = json.loads(got[-1]["text"])
    assert MAIL not in got[-1]["text"] and sent["asked"].endswith("he is waiting")


@pytest.mark.parametrize(
    ("issuer", "joined"),
    [
        ("", True),
        ("https://AI.acme.example/agent", True),
        ("http://ai.acme.example", True),
        ("https://evokai.acme.example/agent", False),
        ("https://[bad", False),
    ],
)
async def test_a_code_goes_back_to_who_gave_it(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    issuer: str,
    joined: bool,
) -> None:
    asked: list[httpx.Request] = []

    def enter(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, json={"key": KEY})

    follows = desk.app.state.desktop.company
    follows.client = httpx.AsyncClient(transport=httpx.MockTransport(enter))
    follows._signing = company.SignIn(URL, "s" * 43, "v" * 43, time.monotonic() + 60)
    back = {"state": "s" * 43, "code": "c" * 43, **({"iss": issuer} if issuer else {})}
    r = await desk.client.get("/agent/v1/desktop/company/return", params=back)
    assert (r.status_code == 200, bool(asked)) == (joined, joined)
    if not joined:
        assert (await desk.get("/company/sign-in"))["why"] == "company_elsewhere"


async def test_a_server_writes_only_the_settings_a_computer_applies(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,  # ruff: ignore[redefined-while-unused]
) -> None:
    acme.said["settings"] |= {SHARED: "x", "tokens_per_day": 5, "other": 1}
    await post(desk, "/company", CODE)
    gw = await desk.app.state.desktop._gateway()
    assert gw.gateway["tokens_per_day"] == 5 and not {SHARED, "other"} & set(gw.gateway)
    await leave(desk)
    assert SHARED not in (await desk.app.state.desktop._gateway()).gateway


async def test_a_list_that_cannot_be_read_keeps_what_was_blocked(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    follows = desk.app.state.desktop.company
    blocked = {"codex": frozenset({"crm"})}
    monkeypatch.setattr(follows.keeper, "check", lambda _: mcp_servers.Found([], blocked))
    acme.said = rules(mcp={"inventory": True, "new": "review", "rules": {}})
    await post(desk, "/company", CODE)
    assert follows.svc.gateway.blocked_servers == blocked

    def broken(_: Any) -> None:
        raise OSError("File name too long")

    monkeypatch.setattr(follows.keeper, "check", broken)
    follows.servers, follows.svc.gateway.blocked_servers = None, {}  # a new start
    await follows.start()
    assert follows.svc.gateway.blocked_servers == blocked
    await leave(desk)
    assert follows.svc.gateway.blocked_servers == {}


@pytest.mark.parametrize(
    ("rule", "types", "sent"),
    [
        ("file", {"own_word": 3}, None),
        ("file", {"own_word": 3, "aws": 1}, {"aws": 1}),
        ("file", {"email": 1}, {"email": 1}),
    ],
)
def test_the_persons_words_are_not_told(rule: str, types: dict[str, int], sent: Any) -> None:
    e = m.SecurityEvent(id="a", control="input.secrets", rule=rule, action="tokenized")
    e.created_at, e.details = utcnow(), {"types": types}
    said = company._event(e)
    assert (said and said["types"]) == sent


# Its skills


async def test_skills_wait_for_a_yes_until_the_person_knows(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,  # ruff: ignore[redefined-while-unused]
) -> None:
    files = made()

    async def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/skills/release"):
            return httpx.Response(200, json={"files": rows(files)})
        return await acme.answer(request)

    follows = desk.app.state.desktop.company
    follows.client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    folder = desk.claude.parent / "skills"
    follows.skills.where = lambda: {str(folder): ["claude_code"]}
    await post(desk, "/company/look", CODE)
    await post(desk, "/company", CODE)
    item = {"name": "release", "version": 1, "description": "d", "sha256": digest(files)}
    acme.said = rules(skills={"install": "auto", "items": [item]})
    await pulse(desk)
    view = await desk.get("/skills")
    assert view["auto"] is False and view["items"][0]["state"] == "offered"
    assert not folder.exists()
    seen = (await desk.get("/protection"))["company"]
    assert seen["news"] == ["skills"]
    await post(desk, "/company/agree", {"shown": seen["shown"]})
    assert (folder / "release/SKILL.md").exists()
    await leave(desk)


async def test_who_joined_before_keeps_the_skills(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,  # ruff: ignore[redefined-while-unused]
) -> None:
    acme.said = rules(skills={"install": "auto", "items": []})
    await post(desk, "/company", CODE)
    follows = desk.app.state.desktop.company
    assert follows.news == ["skills", "instructions"]
    state = {k: v for k, v in follows.state.items() if k != "agreed"}
    await follows.svc.store.console_settings.put(company.SETTING, state, "test")
    await follows.start()
    assert follows.news == ["instructions"]


@pytest.mark.parametrize("name", ["__pycache__/a.txt", "desktop.ini", "docs/Thumbs.db"])
async def test_a_skill_with_such_a_file_goes_away_too(tmp_path: Path, name: str) -> None:
    files = made(**{name.replace("/", "__") if "__" not in name else "x": "one"})
    files[-1] = files[-1].model_copy(update={"path": name})
    (tmp_path / "home").mkdir()
    folder = tmp_path / "skills"
    skills = Skills(tmp_path / "home", lambda: {str(folder): ["claude_code"]})
    item = {"name": "release", "version": 1, "description": "d", "sha256": digest(files)}

    async def fetch(*_: Any) -> list[dict[str, str]]:  # ruff: ignore[unused-async]
        return rows(files)

    await skills.follow({"install": "auto", "items": [item]}, fetch)
    assert (folder / "release" / name).exists()
    assert skills.view()["items"][0]["state"] == "installed"
    skills.restore()
    assert not (folder / "release").exists()


async def test_the_server_says_it_before_it_offers_one(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    url = "/agent/gw/desktop/rules"
    assert "skills" not in (await env.client.get(url, headers=gate.headers())).json()
    gw = some(await env.svc.store.applications.get(gate.id))
    settings = {**(gw.gateway or {}), "skills": {"install": "auto"}}
    await env.svc.store.applications.update(gate.id, by="test", gateway=settings)
    env.svc.gateway.forget(gate.id)
    said = (await env.client.get(url, headers=gate.headers())).json()
    assert said["skills"] == {"install": "auto", "items": []}
