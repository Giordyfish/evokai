"""Rules for one tool and one person of a gateway, and the computers that follow them."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from evokai.core.util import utcnow
from evokai.gateway import desktops, rules
from evokai.guard import SecurityPolicy
from evokai.guard.config import Effective, resolve
from evokai.identity.models import GatewayPerson
from tests.conftest import Env
from tests.test_gateway import GW, OP, Gate, Upstream, _gateway, message

DESK = "/agent/gw/desktop"


class Guard:
    """The guard's policy, with a system policy."""

    def __init__(self, system: dict[str, Any] | None = None) -> None:
        self.system = system

    def policy(self, app: Any, agent: Any = None) -> Effective:
        return resolve(app.security, agent.security if agent else None, system=self.system)


def gw(security: dict[str, Any] | None = None, **settings: Any) -> Any:
    return SimpleNamespace(security=security or {}, gateway=settings)


def who(**own: Any) -> Any:
    return SimpleNamespace(rules=own)


def test_the_nearest_rule_wins() -> None:
    g = gw(
        {"modes": {"pii.model": "enforce", "input.secrets": "enforce"}},
        tool_rules={"codex": {"level": "strong"}, "chatgpt": {"secrets": False}},
    )
    guard = Guard()
    assert rules.shown(rules.policy(guard, g))["level"] == "basic"
    assert rules.shown(rules.policy(guard, g, None, "codex"))["level"] == "strong"
    assert not rules.shown(rules.policy(guard, g, None, "chatgpt"))["secrets"]
    mine = who(level="light")
    assert rules.shown(rules.policy(guard, g, mine, "codex"))["level"] == "light"
    assert rules.shown(rules.policy(guard, g, who(level="off"), "codex"))["level"] == "off"


def test_what_the_company_locks_holds_for_everyone() -> None:
    system = {"modes": {"pii.model": "enforce"}, "locked": ["input.secrets"]}
    g = gw({"modes": {"input.secrets": "enforce"}}, tool_rules={"codex": {"level": "off"}})
    p = rules.policy(Guard(system), g, who(secrets=False, level="off"), "codex")
    assert p.enforced("pii.model")
    assert p.enforced("input.secrets")


def test_blocked_tools_and_caps_of_one_person() -> None:
    settings = {"blocked_tools": ["chatgpt"], "tokens_per_day": 100}
    assert rules.blocked(settings, who(), "chatgpt")
    assert not rules.blocked(settings, who(tools={"chatgpt": "allow"}), "chatgpt")
    assert rules.blocked(settings, who(tools={"codex": "block"}), "codex")
    assert rules.cap(settings, who(), "tokens_per_day") == 100
    assert rules.cap(settings, who(tokens_per_day=0), "tokens_per_day") == 0
    assert rules.cap(settings, who(tokens_per_month=5), "tokens_per_month") == 5


def test_rules_a_newer_version_wrote_do_not_break_this_one() -> None:
    assert rules.of_person({"level": "extreme"}).stored() == {}
    assert rules.of_desktops({"desktop": {"later": 1}}) == rules.DesktopRules()


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Upstream())


async def people(gate: Gate) -> dict[str, Any]:
    r = await gate.env.client.get(f"{GW}/{gate.id}/people", headers=OP)
    return r.json()["items"][0]


async def test_a_person_and_a_tool_change_what_is_refused(gate: Gate) -> None:
    http = gate.env.client
    r = await http.patch(
        f"{GW}/{gate.id}",
        headers=OP,
        json={"tool_rules": {"claude_code": {"secrets": True}}, "desktop": {"company": "Acme"}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["toolRules"] == {"claude_code": {"secrets": True}}
    assert r.json()["desktop"]["company"] == "Acme"
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    assert (await gate.send(message(f"use {secret}"))).status_code == 451

    async def rule(rules: dict[str, Any]) -> None:
        r = await http.patch(
            f"{GW}/{gate.id}/people/{gate.key_id}", headers=OP, json={"rules": rules}
        )
        assert r.json()["rules"] == rules, r.text

    await rule({"secrets": False})
    assert (await gate.send(message(f"use {secret} again"))).status_code == 200
    await rule({"tools": {"claude_code": "block"}})
    assert (await gate.send(message("hello"))).status_code == 451
    row = await people(gate)
    assert row["hides"]["claude_code"]["blocked"]
    assert row["rules"] == {"tools": {"claude_code": "block"}}


def delivery(**more: Any) -> dict[str, Any]:
    at = utcnow().isoformat()
    row = {"id": "row-00000001", "at": at, "provider": "anthropic", "outcome": "forwarded"}
    event = {
        "id": "event-00000001",
        "at": at,
        "control": "pii.model",
        "provider": "anthropic",
        "rule": "email",
        "action": "tokenized",
        "types": {"email": 2},
        "text": "never kept",
    }
    return {
        "state": {"computer": "computer-0001", "version": "0.21.0", "system": "linux"},
        "rows": [{**row, "input_tokens": 7}],
        "events": [event],
        **more,
    }


async def test_a_computer_follows_the_rules_and_sends_counts_once(gate: Gate) -> None:
    http, head = gate.env.client, {"x-evokai-key": gate.key}
    said = (await http.get(f"{DESK}/rules", headers=head)).json()
    assert said["group"] == "Development"
    assert said["desktop"]["pause"] is True
    assert said["settings"]["providers"] == ["anthropic"]
    for new in (2, 0):
        r = await http.post(f"{DESK}/activity", headers=head, json=delivery())
        assert r.json() == {"new": new}
    old = (utcnow() - timedelta(days=200)).isoformat()
    ancient = delivery()["rows"][0] | {"id": "row-00000002", "at": old}
    r = await http.post(f"{DESK}/activity", headers=head, json=delivery(rows=[ancient]))
    assert r.json() == {"new": 0}
    assert (await people(gate))["computers"][0]["version"] == "0.21.0"
    use = (await http.get(f"{GW}/{gate.id}/usage", headers=OP)).json()
    assert use["people"][0]["inputTokens"] == 7
    (event,) = await gate.events()
    assert event.details["types"] == {"email": 2}
    assert "never kept" not in str(event.details)
    r = await http.delete(DESK, headers=head, params={"computer": "computer-0001"})
    assert r.json() == {"ok": True}
    assert (await people(gate))["computers"] == []


async def test_one_view_of_all_the_ai_in_use(gate: Gate) -> None:
    http = gate.env.client
    await gate.send(message("hello"))
    await http.post(f"{DESK}/activity", headers={"x-evokai-key": gate.key}, json=delivery())
    await gate.env.svc.gateway.idle()
    r = await http.get("/agent/v1/admin/ai-use", headers=OP)
    assert r.status_code == 200, r.text
    said = r.json()
    (tool,) = said["tools"]
    assert (tool["name"], tool["requests"], tool["hidden"]) == ("Claude Code", 2, 2)
    assert said["people"][0]["person"] == "ada@example.com"
    assert said["people"][0]["tools"] == ["claude_code"]
    assert said["hidden"] == [{"type": "email", "count": 2}]
    assert said["groups"][0]["slug"] == "development"


async def test_a_computer_without_a_live_key_is_told(gate: Gate) -> None:
    r = await gate.env.client.get(f"{DESK}/rules", headers={"x-evokai-key": "evk_gw_no"})
    assert r.status_code == 401
    assert r.json()["error"] == "key"


async def test_a_person_keeps_a_bounded_number_of_computers(gate: Gate) -> None:
    store = gate.env.svc.store.desktops
    person = GatewayPerson(gate.id, "k", "Ada")
    for i in range(desktops.MAX_COMPUTERS + 3):
        await store.seen(person, desktops.State(computer=f"computer-{i:04}"))
    assert len((await store.of(gate.id))["k"]) == desktops.MAX_COMPUTERS


async def test_a_computer_may_send_twice_at_the_same_moment(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = gate.env.svc.store.desktops
    when = utcnow().isoformat()
    row = {"id": "a" * 32, "at": when, "provider": "anthropic", "outcome": "forwarded"}
    body = {"state": {"computer": "computer-0001"}, "rows": [row]}
    real = {name: getattr(store, name) for name in ("seen", "take")}

    def late(name: str) -> Any:
        async def write(person: GatewayPerson, sent: Any) -> Any:
            monkeypatch.setattr(store, name, real[name])
            await real[name](person, sent)  # the other delivery, between this one's read and write
            raise IntegrityError("insert", None, Exception("duplicate key"))

        return write

    for name in real:
        monkeypatch.setattr(store, name, late(name))
    r = await gate.env.client.post(
        f"{DESK}/activity", headers={"x-evokai-key": gate.key}, json=body
    )
    assert (r.status_code, r.json()) == (200, {"new": 0}), r.text
    (computers,) = (await store.of(gate.id)).values()
    assert len(computers) == 1


def test_a_rule_is_a_policy() -> None:
    said = rules.Rules(level="light", secrets=True).security()
    stored = SecurityPolicy.model_validate(said).stored()
    assert stored is not None and stored["modes"] == said["modes"]
    assert stored["pii"] == said["pii"]


def test_a_rule_can_set_every_other_control() -> None:
    rule = rules.Rules.model_validate({
        "controls": {"tools.egress": "enforce"},
        "hosts": ["github.com"],
        "max_chars": 10,
        "requests_per_minute": 5,
        "links": ["a.test"],
    })
    p = resolve({"tools": {"commands": ["*.env"]}}, rule.security())
    told = rules.full(p)
    assert told["controls"]["tools.egress"] == "enforce"
    assert told["controls"]["tools.policy"] == "off"
    assert (told["hosts"], told["commands"]) == (["github.com"], ["*.env"])
    assert (told["max_chars"], told["requests_per_minute"]) == (10, 5)
    assert rules.shown(p)["controls"]["tools.egress"] == "enforce"
    assert rules.Rules(controls={}).stored() == {}


def test_a_locked_control_may_only_get_stricter() -> None:
    gateway = {
        "modes": {"tools.policy": "enforce"},
        "locked": ["tools.policy"],
        "tools": {"commands": ["*.env"]},
    }
    rule = rules.Rules.model_validate({"controls": {"tools.policy": "off"}, "commands": ["rm *"]})
    told = rules.full(resolve(gateway, rule.security()))
    assert told["controls"]["tools.policy"] == "enforce"
    assert told["commands"] == ["*.env", "rm *"]


async def test_the_person_decides_the_version_unless_the_company_does(gate: Gate) -> None:
    http, head = gate.env.client, {"x-evokai-key": gate.key}

    async def said() -> tuple[str, str]:
        now = (await http.get(f"{DESK}/rules", headers=head)).json()
        return now["updates"], now["desktop"]["version"]

    # «latest» is what a computer up to 0.22 can read; the newer ones look at who decides.
    assert await said() == ("person", "latest")
    for version in ("latest", "hold", "0.22.0"):
        r = await http.patch(f"{GW}/{gate.id}", headers=OP, json={"desktop": {"version": version}})
        assert r.status_code == 200, r.text
        assert await said() == ("company", version)
    r = await http.patch(f"{GW}/{gate.id}", headers=OP, json={"desktop": {"version": "person"}})
    assert r.json()["desktop"]["version"] == "person"
    assert await said() == ("person", "latest")
