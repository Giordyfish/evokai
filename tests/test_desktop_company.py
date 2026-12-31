"""A computer that joins a company: its rules hold, its server gets counts, and it can leave."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from evokai import policies
from evokai.desktop import company, profile
from evokai.desktop.company import CannotJoin, address, checked, join_code, read_code
from evokai.gateway.desktops import Delivery, State, rules_for
from evokai.identity.models import GatewayPerson
from tests.conftest import Env
from tests.test_desktop_service import MAIL, Desk, desk  # ruff: ignore[unused-import] (a fixture)
from tests.test_gateway import Gate, Upstream, _gateway

URL = "https://ai.acme.example/agent"
KEY = "evk_gw_0123456789ab_acme"  # gitleaks:allow (a fake key of the tests)
SECRET = "AKIA" + "IOSFODNN7EXAMPLE"


def rules(**more: Any) -> dict[str, Any]:
    """What a company's server answers: secrets refused, names left alone."""
    said = {
        "company": "Acme",
        "group": "Studio",
        "person": "Ada",
        "contact": "IT",
        "locale": "en",
        "every": 300,
        "desktop": {"company": "Acme", "pause": False, "chats": "choice", "version": "hold"},
        "system": {"security": None, "data_protection": None},
        "gateway": {
            "security": {
                "modes": {
                    "input.secrets": "enforce",
                    "pii.model": "off",
                    "tools.policy": "enforce",
                },
                "gateway": {"action": "refuse", "instructions": "Answer briefly."},
                "tools": {"commands": ["*.env"]},
            },
            "data_protection": None,
        },
        "settings": {"providers": ["anthropic", "openai"]},
        "models": [],
        "own": {},
    }
    return {**said, **more}


@dataclass
class Server:
    """A company's server."""

    said: dict[str, Any] = field(default_factory=rules)
    got: list[dict[str, Any]] = field(default_factory=list)
    status: int = 200
    left: int = 0

    async def answer(self, request: httpx.Request) -> httpx.Response:
        if self.status == 0:
            raise httpx.ConnectError("no network")
        if request.headers["x-evokai-key"] != KEY or self.status == 401:
            return httpx.Response(401, json={"error": "key", "message": "Invalid gateway key."})
        if request.url.path == "/agent/gw/desktop/rules":
            return httpx.Response(200, json=self.said)
        if request.url.path == "/agent/gw/desktop/activity":
            body = json.loads(await request.aread())
            Delivery.model_validate(body)
            self.got.append(body)
            return httpx.Response(200, json={"new": len(body["rows"])})
        if request.method == "DELETE":
            self.left += 1
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"error": "not_found", "message": "Not found"})


@pytest.fixture
def acme(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> Server:  # ruff: ignore[redefined-while-unused] (the fixture)
    server = Server()
    monkeypatch.setattr(company.Company, "_follow", lambda _: None)  # pulses when a test says
    desk.app.state.desktop.company.client = httpx.AsyncClient(
        transport=httpx.MockTransport(server.answer)
    )
    return server


async def post(desk: Desk, path: str, body: dict[str, Any], status: int = 200) -> dict[str, Any]:  # ruff: ignore[redefined-while-unused]
    r = await desk.client.post(f"/agent/v1/desktop{path}", headers=desk.operator, json=body)
    assert r.status_code == status, r.text
    return r.json()


async def leave(desk: Desk) -> dict[str, Any]:  # ruff: ignore[redefined-while-unused]
    r = await desk.client.delete("/agent/v1/desktop/company", headers=desk.operator)
    assert r.status_code == 200, r.text
    return r.json()


async def pulse(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.app.state.desktop.company.pulse()


async def test_the_companys_rules_hold_and_the_persons_come_back(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put("/tools/codex", {"choice": "pass"})
    await desk.ask(f"write to {MAIL}")
    assert MAIL.encode() not in desk.sent[-1].content
    code = join_code(URL, KEY)
    seen = await post(desk, "/company/look", {"code": code})
    assert (seen["company"], seen["group"], seen["server"]) == ("Acme", "Studio", "ai.acme.example")
    assert (await desk.get("/protection"))["company"] is None

    view = await post(desk, "/company", {"code": code})
    assert view["company"]["name"] == "Acme"
    assert view["company"]["hides"]["claude_code"] == {
        "level": "off",
        "secrets": True,
        "action": "refuse",
        "controls": {
            "input.unread": "monitor",
            "input.size": "monitor",
            "abuse.rate": "monitor",
            "tools.policy": "enforce",
        },
        "supervisor": None,
    }
    assert view["rules"]["all"]["instructions"] == "Answer briefly."
    # What the person let through is protected: here they may not pause.
    assert desk.tool(view, "codex")["choice"] == "protect"
    await desk.ask(f"write to {MAIL}")
    assert MAIL.encode() in desk.sent[-1].content
    refused = await desk.ask(f"the key is {SECRET}")
    assert refused.status_code == 451
    assert "administrator" in refused.text or "IT" in refused.text or "gateway" in refused.text
    for path, body in (
        ("/pause", {"paused": True}),
        ("/tools/codex", {"choice": "pass"}),
        ("/hide", {"level": "off", "secrets": False}),
        ("/rules/all", {"instructions": "x"}),
        ("/rules/codex", {}),
    ):
        assert (await desk.put(path, body, 409))["error"] == "company_decides"

    view = await leave(desk)
    assert acme.left == 1
    assert view["company"] is None
    assert desk.tool(view, "codex")["choice"] == "pass"
    assert view["hide"]["level"] == "light"
    await desk.ask(f"write to {MAIL}")
    assert MAIL.encode() not in desk.sent[-1].content
    assert profile.read(desk.home)["company"] is None


async def test_only_what_happened_after_joining_is_sent_and_never_a_text(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,
) -> None:
    await desk.ask("before joining")
    await desk.app.state.services.gateway.idle()
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    acme.got.clear()
    await desk.ask(f"the key is {SECRET}")
    await desk.ask("something private")
    await pulse(desk)
    (first,) = acme.got
    assert [r["outcome"] for r in first["rows"]] == ["blocked", "forwarded"]
    assert first["events"][0]["control"] == "input.secrets"
    assert first["state"]["tools"] == ["claude_code", "codex"]
    said = json.dumps(acme.got)
    assert "private" not in said and SECRET not in said
    await pulse(desk)
    # The last one goes again (the server keeps it once), nothing before it.
    assert [r["id"] for r in acme.got[-1]["rows"]] == [first["rows"][-1]["id"]]


async def test_a_change_there_holds_here_and_no_answer_changes_nothing(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,
) -> None:
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    acme.said = rules(own={"level": "basic"}, settings={"providers": ["anthropic"]})
    acme.said["gateway"]["security"]["gateway"]["action"] = "mask"
    await pulse(desk)
    await desk.ask(f"write to {MAIL}")
    assert MAIL.encode() not in desk.sent[-1].content
    acme.status = 0
    await pulse(desk)
    view = await desk.get("/protection")
    assert view["company"]["reached"] is False
    await desk.ask(f"write to {MAIL}")
    assert MAIL.encode() not in desk.sent[-1].content
    acme.status, acme.said = 200, {"company": "Acme", "rules": "of another version"}
    await pulse(desk)
    assert (await desk.get("/protection"))["company"]["hides"]["claude_code"]["level"] == "basic"


async def test_a_revoked_key_gives_the_computer_back(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    acme.status = 401
    await pulse(desk)
    view = await desk.get("/protection")
    assert view["company"] == {"ended": "Acme"}
    assert view["hide"]["level"] == "light"
    assert (await leave(desk))["company"] is None


async def test_the_companys_minimums_are_its_system_policy(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    acme.said = rules(
        system={"security": {"modes": {"pii.model": "enforce"}}, "data_protection": None}
    )
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    assert policies.system().security is not None
    refused = await desk.ask(f"write to {MAIL}")
    assert refused.status_code == 451
    await leave(desk)
    assert policies.system().security is None


async def test_strong_waits_for_the_model(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    acme.said = rules(own={"level": "strong"})
    view = await post(desk, "/company", {"code": join_code(URL, KEY)})
    assert view["company"]["hides"]["claude_code"]["level"] == "strong"
    gw = await desk.app.state.desktop._gateway()
    row = await desk.app.state.services.store.applications.key(
        await desk.app.state.desktop._key_id()
    )
    assert row.rules == {"level": "light"}
    assert gw.gateway["personal"] is False


@pytest.mark.usefixtures("acme")
@pytest.mark.parametrize(
    ("body", "why"),
    [
        ({"code": "hello"}, "company_code"),
        ({"address": "http://ai.acme.example", "key": KEY}, "company_address"),
        ({"address": "https://user:pw@ai.acme.example", "key": KEY}, "company_address"),
        ({"address": URL, "key": "evk_gw_other"}, "company_key"),
        ({"address": "https://ai.acme.example/other", "key": KEY}, "company_answer"),
    ],
)
async def test_why_a_computer_cannot_join(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    body: dict[str, str],
    why: str,
) -> None:
    assert (await post(desk, "/company", body, 400))["error"] == why
    assert (await desk.get("/protection"))["company"] is None


@pytest.mark.usefixtures("acme")
async def test_a_person_may_type_the_address_without_its_path(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    view = await post(desk, "/company", {"address": "ai.acme.example", "key": KEY})
    assert view["company"]["server"] == "ai.acme.example"
    assert profile.read(desk.home)["company"]["url"] == URL


def test_the_code_and_the_address() -> None:
    assert read_code(join_code(URL, KEY)) == (URL, KEY)
    assert address("http://127.0.0.1:8787/agent/") == "http://127.0.0.1:8787/agent"
    with pytest.raises(CannotJoin):
        address("https://")


async def test_a_real_servers_rules_are_understood(env: Env) -> None:
    gate: Gate = await _gateway(env, Upstream())
    gw = await env.svc.store.applications.get(gate.id)
    assert gw is not None
    said = rules_for(env.svc, gw, GatewayPerson(gate.id, gate.key_id, "Ada"))
    assert checked(json.loads(json.dumps(said)))["group"] == "Development"
    assert company.lowered(said) == said


async def test_the_last_counts_leave_before_the_computer(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    acme.got.clear()
    await desk.ask(f"the key is {SECRET}")
    await leave(desk)
    assert [r["outcome"] for r in acme.got[-1]["rows"]] == ["blocked"]
    sent = len(acme.got)
    await desk.ask("after leaving")
    await pulse(desk)
    assert len(acme.got) == sent


async def test_a_sample_follows_the_tools_rules(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    acme.said["settings"]["tool_rules"] = {"codex": {"level": "basic"}}
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    text = {"text": f"write to {MAIL}"}
    assert (await post(desk, "/sample", {**text, "tool": "claude_code"}))["text"] == text["text"]
    assert await post(desk, "/sample", {**text, "tool": "codex"}) == {
        "text": "",
        "counts": {"email": 1},
        "stopped": True,
    }


@pytest.mark.parametrize(
    "broken",
    [{"contact": None}, {"settings": []}, {"models": "all"}, {"company": ""}, {"desktop": 1}],
)
async def test_an_answer_that_is_not_whole_changes_nothing(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,
    broken: dict[str, Any],
) -> None:
    whole = acme.said
    acme.said = {k: v for k, v in {**whole, **broken}.items() if v is not None}
    refused = await post(desk, "/company", {"code": join_code(URL, KEY)}, 400)
    assert refused["error"] == "company_answer"
    follows = desk.app.state.desktop.company
    assert follows.rules is None
    acme.said = whole
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    acme.said = {**whole, **broken, "contact": broken.get("contact", "IT")}
    await pulse(desk)  # the last rules hold
    assert follows.rules == whole and follows.reached is False


async def test_two_clicks_join_once_and_keep_the_persons_choices(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put("/hide", {"level": "basic", "secrets": True})
    await desk.put("/words", {"hide": [], "never": ["Mario"]})
    asked = 0

    async def slow(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += request.url.path.endswith("/rules")
        await asyncio.sleep(0.3 if asked == 2 else 0)
        return await acme.answer(request)

    desk.app.state.desktop.company.client = httpx.AsyncClient(transport=httpx.MockTransport(slow))
    body = {"code": join_code(URL, KEY)}
    both = await asyncio.gather(
        *(
            desk.client.post("/agent/v1/desktop/company", headers=desk.operator, json=body)
            for _ in range(2)
        )
    )
    assert sorted(r.status_code for r in both) == [200, 409]
    left = await leave(desk)
    assert (left["hide"]["level"], left["words"]["never"]) == ("basic", ["Mario"])


@pytest.mark.parametrize("kind", ["odd", "slow", "huge"])
async def test_no_server_can_keep_a_person(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,  # ruff: ignore[unused-function-parameter] (its answers let the computer join)
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    follows = desk.app.state.desktop.company
    monkeypatch.setattr(company, "ANSWER_SECONDS", 0.2)
    monkeypatch.setattr(company, "ANSWER_BYTES", 1000)

    async def hostile(_: httpx.Request) -> httpx.Response:
        if kind == "slow":
            await asyncio.sleep(30)
        return (
            httpx.Response(401, json=[]) if kind == "odd" else httpx.Response(200, text="x" * 5000)
        )

    follows.client = httpx.AsyncClient(transport=httpx.MockTransport(hostile))
    await pulse(desk)
    assert follows.rules is not None and follows.reached is False
    assert (await leave(desk))["company"] is None and follows.rules is None


def test_a_computer_names_only_tools_there_are() -> None:
    said = State(computer="a" * 32, tools=["codex", "mine", "codex", "claude"])
    assert said.tools == ["codex", "claude"]
    with pytest.raises(ValueError):
        State(computer="a" * 32, tools=["x" * 1000])


async def test_the_companys_supervisor_is_asked_there_and_a_local_one_here(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,
    env: Env,
) -> None:
    gate: Gate = await _gateway(env, Upstream())
    sup = {"mode": "enforce", "model": "test:canned", "rules": "Never deploy."}
    await gate.policy({"gateway": {"supervisor": sup}})
    asked: list[tuple[str, ...]] = []

    async def judge(*said: str) -> str:
        await asyncio.sleep(0)
        asked.append(said)
        return '{"stop": true, "reason": "No."}'

    env.svc.gateway.judge = judge
    auth = {"x-evokai-key": gate.key}

    async def question(tool: str = "claude_code") -> httpx.Response:
        body = {"tool": tool, "text": '{"tool": "Bash"}'}
        return await env.client.post("/agent/gw/desktop/judge", json=body, headers=auth)

    r = await question()
    assert r.status_code == 200 and "No." in r.json()["answer"]
    tool, model, prompt, text = asked[0]
    # The words of the rules are the server's own: a computer cannot send others.
    assert (tool, model, text) == ("claude_code", "test:canned", '{"tool": "Bash"}')
    assert "Never deploy." in prompt
    env.svc.gateway.judge = None
    await gate.policy({"gateway": {"supervisor": {**sup, "model": "nowhere:x"}}})
    assert (await question()).status_code == 503
    await gate.policy({})
    assert (await question()).status_code == 409

    # The computer: the company's model is asked through the server, a local one is not.
    said = rules()
    said["gateway"]["security"]["gateway"]["supervisor"] = sup
    acme.said = said
    await post(desk, "/company", {"address": URL, "key": KEY})
    boss = desk.app.state.desktop.judge
    seen: list[tuple[str, str]] = []

    async def there(tool: str, text: str) -> str:
        await asyncio.sleep(0)
        seen.append((tool, text))
        return "{}"

    desk.app.state.desktop.company.judge = there
    boss.client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"choices": [{"message": {"content": "here"}}]})
        )
    )
    assert await boss.ask("codex", "test:canned", "p", "t") == "{}"
    assert await boss.ask("codex", "ollama:small", "p", "t") == "here"
    assert seen == [("codex", "t")]
    view = await desk.get("/protection")
    assert view["company"]["hides"]["codex"]["supervisor"] == "enforce"


async def test_the_program_learns_who_decides_its_version(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    told: list[dict[str, Any]] = []
    window = desk.app.state.desktop.window
    monkeypatch.setattr(window, "say", lambda event, **v: told.append({"event": event, **v}))
    here = {"company": "Acme", "pause": True, "chats": "choice", "version": "latest"}
    acme.said = rules(desktop=here, updates="person")
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    decided = [x for x in told if x["event"] == "policy"]
    assert decided[-1] == {"event": "policy", "company": None, "version": None}
    # The company chooses; a server up to 0.22 does not say who, and its word holds.
    for said in (rules(desktop=here, updates="company"), rules(desktop=here)):
        told.clear()
        acme.said = said
        await pulse(desk)
        decided = [x for x in told if x["event"] == "policy"]
        assert decided[-1] == {"event": "policy", "company": "Acme", "version": "latest"}


async def test_the_companys_rules_on_models_stop_a_request_here(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    rule = {"name": "Sensitive stays in", "when": {"data": ["email"]}, "then": "refuse"}
    acme.said = rules(model_rules=[rule])
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    sent = len(desk.sent)
    refused = await desk.ask(f"write to {MAIL}")
    assert (refused.status_code, "Sensitive stays in" in refused.text) == (451, True)
    assert len(desk.sent) == sent
    assert (await desk.ask("hello")).status_code == 200
    await leave(desk)
    await desk.ask(f"write to {MAIL}")
    assert len(desk.sent) == sent + 2
