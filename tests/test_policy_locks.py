"""Locked controls: agents may only make them stricter, and where each mode comes from."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from evokai.guard.config import BY_NAME, CONTROL_IDS, CONTROL_SETTINGS, SecurityPolicy, resolve
from tests.conftest import Env

ADMIN = "/agent/v1/admin"
SYS = "/agent/v1/console/system-policy"
OPERATOR = "evk_op_test_operator_key_0123456789"


def _settings(policy: Any) -> dict[str, Any]:
    return policy.settings.model_dump(exclude_none=True)


# Modes


def test_without_a_lock_the_agent_wins_also_when_it_is_looser() -> None:
    app = {"modes": {"input.injection": "enforce"}, "links": {"allow": ["help.example"]}}
    agent = {"modes": {"input.injection": "off"}, "links": {"allow": ["other.example"]}}
    eff = resolve(app, agent)
    assert eff.mode("input.injection") == "off" and eff.sources["input.injection"] == "agent"
    assert _settings(eff)["links"]["allow"] == ["other.example"]
    assert eff.locked == () and eff.ignored == ()


def test_a_locked_control_takes_the_stricter_mode() -> None:
    app = {"modes": {"input.injection": "monitor"}, "locked": ["input.injection"]}
    looser = resolve(app, {"mode": "off"})
    assert looser.mode("input.injection") == "monitor"
    assert looser.sources["input.injection"] == "application"
    assert looser.mode("output.secrets") == "off"  # not locked: the agent's choice
    assert looser.ignored == ("input.injection",)
    stricter = resolve(app, {"modes": {"input.injection": "enforce"}})
    assert stricter.mode("input.injection") == "enforce"
    assert stricter.sources["input.injection"] == "agent" and stricter.ignored == ()


def test_a_lock_holds_a_default_too() -> None:
    eff = resolve({"locked": ["output.secrets"]}, {"modes": {"output.secrets": "off"}})
    assert eff.mode("output.secrets") == "enforce" and eff.sources["output.secrets"] == "default"


def test_the_locks_of_the_system_policy_and_the_application_add_up() -> None:
    system = {"locked": ["scope"]}
    eff = resolve({"locked": ["pii.logs"], "mode": "enforce"}, {"mode": "off"}, system=system)
    assert set(eff.locked) == {"scope", "pii.logs"}
    assert eff.mode("scope") == eff.mode("pii.logs") == "enforce"
    # The system's lock binds agents, not the application.
    assert resolve({"modes": {"scope": "off"}}, system=system).mode("scope") == "off"


def test_a_star_locks_every_control() -> None:
    eff = resolve({"mode": "enforce", "locked": ["*"]}, {"mode": "off"})
    assert {eff.mode(c) for c in CONTROL_IDS - BY_NAME} == {"enforce"}
    assert {eff.mode(c) for c in BY_NAME} == {"off"} and set(eff.locked) == CONTROL_IDS
    assert eff.view()["locked"] == list(eff.locked)
    assert "locked" not in eff.view()["settings"]


def test_an_agents_own_lock_does_nothing() -> None:
    eff = resolve(None, {"locked": ["*"], "links": {"allow": ["a.example"]}})
    assert eff.locked == () and eff.ignored == ("settings.locked",)
    assert _settings(eff)["links"]["allow"] == ["a.example"]


def test_unknown_controls_cannot_be_locked() -> None:
    with pytest.raises(ValidationError, match="unknown security controls"):
        SecurityPolicy.model_validate({"locked": ["input.injection", "nope"]})
    assert SecurityPolicy.model_validate({"locked": ["*", "*"]}).locked == ["*"]


def test_sources_and_what_a_system_minimum_overrides() -> None:
    eff = resolve(
        {"modes": {"scope": "enforce"}},
        {"modes": {"input.injection": "off"}},
        system={"modes": {"input.injection": "enforce"}},
    )
    assert eff.sources["scope"] == "application" and eff.sources["pii.logs"] == "default"
    assert eff.sources["input.injection"] == "system" and eff.ignored == ("input.injection",)


def test_the_kill_switch_wins_over_locks() -> None:
    eff = resolve({"mode": "enforce", "locked": ["*"]}, {"mode": "enforce"}, disabled=True)
    assert set(eff.modes.values()) == {"off"} and eff.ignored == ()


# Settings


def test_every_control_says_which_settings_it_reads() -> None:
    assert set(CONTROL_SETTINGS) == CONTROL_IDS
    known = SecurityPolicy.model_json_schema()
    for path in {p for paths in CONTROL_SETTINGS.values() for p in paths}:
        group, _, name = path.partition(".")
        assert group in known["properties"], path
        if name:
            model = {"tools": "ToolSettings", "abuse": "AbuseSettings"}[group]
            assert name in known["$defs"][model]["properties"], path


@pytest.mark.parametrize("control", ["pii.model", "pii.history", "pii.logs", "pii.browser"])
def test_one_locked_pii_control_holds_every_pii_setting(control: str) -> None:
    app = {"locked": [control], "pii": {"types": ["iban", "email"]}}
    agent = {"pii": {"types": ["iban"], "allow": ["email"], "model_action": "mask"}}
    eff = resolve(app, agent)
    assert eff.settings.pii == resolve(app).settings.pii
    assert set(eff.ignored) == {
        "settings.pii.types",
        "settings.pii.allow",
        "settings.pii.model_action",
    }


def test_deny_and_confirm_lists_are_joined() -> None:
    app = {
        "locked": ["tools.policy", "scope"],
        "tools": {"deny": ["a"], "confirm": ["b"]},
        "scope": {"deny": ["sport"], "refusal": "No."},
    }
    agent = {
        "tools": {"deny": ["c", "a"], "confirm": ["d"]},
        "scope": {"deny": ["weather"], "refusal": "Maybe."},
    }
    eff = resolve(app, agent)
    tools, scope = eff.settings.tools, eff.settings.scope
    assert tools and tools.deny == ["a", "c"] and tools.confirm == ["b", "d"]
    assert scope and scope.deny == ["sport", "weather"] and scope.refusal == "No."
    assert eff.ignored == ("settings.scope.refusal",)


def test_locked_allow_lists_only_get_narrower() -> None:
    app = {
        "locked": ["tools.policy", "tools.egress", "output.links"],
        "tools": {"allow": ["crm_*", "stock_get"], "egress_allow": ["example.com"]},
        "links": {"allow": ["help.example"]},
    }
    agent = {
        "tools": {"allow": ["crm_read_*", "*", "stock_get"], "egress_allow": ["api.example.com"]},
        "links": {"allow": ["evil.example", "a.help.example"]},
    }
    eff = resolve(app, agent)
    tools, links = eff.settings.tools, eff.settings.links
    assert tools and tools.allow == ["crm_read_*", "stock_get"]
    assert tools.egress_allow == ["api.example.com"]
    assert links and links.allow == ["a.help.example"]
    assert set(eff.ignored) == {"settings.tools.allow", "settings.links.allow"}
    # With no list to narrow, the agent's own is a restriction: it stays.
    own = resolve({"locked": ["tools.policy"]}, {"tools": {"allow": ["crm_*"]}})
    assert own.settings.tools and own.settings.tools.allow == ["crm_*"] and own.ignored == ()


def test_locked_limits_only_get_lower() -> None:
    app = {
        "locked": ["abuse.rate", "turn.budget", "input.injection"],
        "abuse": {"requests_per_minute": 20},
        "injection": {"threshold": 3},
    }
    agent = {
        "abuse": {"requests_per_minute": 500, "runs_per_minute": 5, "concurrent_turns": 50},
        "injection": {"threshold": 20, "classifier": "none"},
        "tools": {"max_tokens_per_turn": 1000},
    }
    eff = resolve(app, agent)
    abuse, tools = eff.settings.abuse, eff.settings.tools
    assert abuse and abuse.requests_per_minute == 20 and abuse.runs_per_minute == 5
    assert abuse.concurrent_turns == 50  # abuse.concurrency is not locked
    assert eff.settings.injection and eff.settings.injection.threshold == 3
    assert tools and tools.max_tokens_per_turn == 1000
    assert set(eff.ignored) == {
        "settings.abuse.requests_per_minute",
        "settings.injection.threshold",
    }


def test_an_agent_cannot_swap_the_locked_checks_of_its_input() -> None:
    eff = resolve({"locked": ["input.injection"]}, {"untrusted": {"input": "untrusted"}})
    assert eff.settings.untrusted and eff.settings.untrusted.input == "auto"
    assert eff.ignored == ("settings.untrusted.input",)


# The API


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


async def test_the_security_view_shows_locks_sources_and_what_is_ignored(env: Env) -> None:
    headers = _adm(env)
    agent = (await env.client.get(f"{ADMIN}/agents", headers=headers)).json()["items"][0]
    name = agent["name"]
    own = {"modes": {"input.injection": "off", "scope": "enforce"}, "pii": {"allow": ["email"]}}
    body = {k: v for k, v in agent.items() if k != "version"} | {"security": own}
    r = await env.client.put(f"{ADMIN}/agents/{name}", json=body, headers=headers)
    assert r.status_code in {200, 201}, r.text
    policy = {"modes": {"input.injection": "enforce"}, "locked": ["input.injection", "pii.model"]}
    r = await env.client.put(f"{ADMIN}/security", json=policy, headers=headers)
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["policy"]["locked"] == ["input.injection", "pii.model"]
    assert view["effective"]["locked"] == ["input.injection", "pii.model"]
    assert view["effective"]["sources"]["input.injection"] == "application"
    assert view["effective"]["sources"]["scope"] == "default"
    row = next(a for a in view["agents"] if a["name"] == name)
    assert row["security"] == own  # what the agent asks stays as saved
    assert row["modes"]["input.injection"] == row["inherited"]["input.injection"] == "enforce"
    assert (row["modes"]["scope"], row["inherited"]["scope"]) == ("enforce", "monitor")
    assert (row["sources"]["input.injection"], row["sources"]["scope"]) == ("application", "agent")
    assert row["ignored"] == ["input.injection", "settings.pii.allow"]
    # A looser agent still saves.
    body["title"] = "Another title"
    r = await env.client.put(f"{ADMIN}/agents/{name}", json=body, headers=headers)
    assert r.status_code in {200, 201}, r.text
    # The lock is part of the policy's versions.
    diff = (await env.client.get(f"{ADMIN}/policy/versions", headers=headers)).json()
    number = diff["items"][0]["number"]
    version = await env.client.get(f"{ADMIN}/policy/versions/{number}", headers=headers)
    assert version.json()["content"]["security"]["locked"] == ["input.injection", "pii.model"]


async def test_an_unknown_lock_is_refused(env: Env) -> None:
    r = await env.client.put(f"{ADMIN}/security", json={"locked": ["nope"]}, headers=_adm(env))
    assert r.status_code in {400, 422}


async def test_the_system_policy_locks_every_applications_agents(env: Env) -> None:
    env.svc.settings.operator_key = OPERATOR
    op = {"Authorization": f"Bearer {OPERATOR}"}
    r = await env.client.put(SYS, json={"security": {"locked": ["scope"]}}, headers=op)
    assert r.status_code == 200, r.text
    assert r.json()["effective"]["locked"] == ["scope"]
    view = (await env.client.get(f"{ADMIN}/security", headers=_adm(env))).json()
    assert view["effective"]["locked"] == ["scope"] and "locked" not in (view["policy"] or {})


def test_a_lock_changes_nothing_where_there_is_no_agent() -> None:
    # A gateway, or a turn of an agent without its own policy.
    policy = {"modes": {"pii.model": "enforce"}, "gateway": {"action": "mask"}}
    plain, locked = resolve(policy), resolve({**policy, "locked": ["*"]})
    assert (locked.modes, locked.settings) == (plain.modes, plain.settings)
