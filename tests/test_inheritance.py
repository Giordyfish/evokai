"""Settings that inherit: the registry, the levels and their locks, and what a turn really uses."""

from __future__ import annotations

from typing import Any

import pytest

from evokai import inheritance as inh
from evokai.agents.definitions import AgentDef
from evokai.api.admin_routes import AppPatch
from evokai.inheritance import EMPTY, Level, at_application, find, resolve_agent
from tests.conftest import Env

ADMIN = "/agent/v1/admin"
SETTINGS = f"{ADMIN}/settings"
SYSTEM = "/agent/v1/console/system-settings"
OPERATOR = "evk_op_inheritance_operator_key_0123456789"  # gitleaks:allow


def _agent(**fields: Any) -> AgentDef:
    return AgentDef.model_validate({
        "name": "books",
        "instructions": "Help.",
        "model": "test:own",
        **fields,
    })


def _lv(values: dict[str, Any] | None = None, *locked: str) -> Level:
    return inh.level({"values": values or {}, "locked": list(locked)})


# The registry


def test_the_registry_describes_real_fields_with_their_own_defaults() -> None:
    known = inh.settings()
    blank = inh.blank()
    for s in known.values():
        if s.scope == "agent" and s.group != "capabilities":
            inh.read(blank, s.path)  # raises for a path that does not exist
        if s.scope == "application":
            assert s.id in AppPatch.model_fields, s.id
        assert s.kind != "enum" or s.options, s.id
    assert known["attachments.max_files"].default == 5 and known["attachments.max_files"].max == 10
    assert known["prompt_cache"].options == ("off", "5m", "1h")
    assert known["client_tools.chart"].default is True


def test_what_is_an_agents_own_is_never_in_the_registry() -> None:
    never = {
        "name", "title", "instructions", "prompt", "modules", "suggestions", "mcp_servers",
        "skills", "knowledge.bases", "handoff_to", "subagents", "output_schema", "channels", "a2a",
        "confirm_labels", "security", "models",
    }  # fmt: skip
    assert not never & set(inh.settings())
    with pytest.raises(ValueError, match="not settings an agent can inherit"):
        _agent(inherit=["instructions"])


# Nothing changes when nothing is set


def test_a_definition_without_inherit_keeps_its_version_and_comes_back_as_it_is() -> None:
    agent = _agent(temperature=0.3)
    assert "inherit" not in agent.content()
    assert (
        agent.with_version().version == _agent(temperature=0.3, inherit=[]).with_version().version
    )
    assert resolve_agent(agent, EMPTY) is agent
    above = _lv({"temperature": 1.0, "model": "test:app"})
    assert resolve_agent(agent, above) is agent  # it follows nothing


def test_following_with_nothing_above_gives_evokais_values_and_its_own_model() -> None:
    out = resolve_agent(_agent(inherit=["*"], temperature=0.3, max_tool_calls_per_turn=9), EMPTY)
    assert (out.model, out.temperature, out.max_tool_calls_per_turn) == ("test:own", None, 6)
    assert out.knowledge is None and out.attachments is None and out.code is None


# Merges and locks


def test_a_named_setting_follows_and_the_others_do_not() -> None:
    above = _lv({"model": "test:app", "temperature": 1.0, "attachments.max_files": 2})
    out = resolve_agent(_agent(inherit=["model", "attachments.max_files"]), above)
    assert out.model == "test:app" and out.temperature is None
    assert out.attachments is not None and out.attachments.max_files == 2


def test_a_map_merges_and_the_agents_keys_win() -> None:
    above = _lv({"model_settings": {"seed": 1, "top_p": 0.5}})
    out = resolve_agent(_agent(inherit=["*"], model_settings={"seed": 7}), above)
    assert out.model_settings == {"seed": 7, "top_p": 0.5}
    locked = resolve_agent(
        _agent(model_settings={"seed": 7}), _lv({"model_settings": {"seed": 1}}, "model_settings")
    )
    assert locked.model_settings == {"seed": 1}


def test_a_fixed_lock_holds_also_an_agent_that_does_not_follow() -> None:
    out = resolve_agent(_agent(temperature=0.9), _lv({"temperature": 0.1}, "temperature"))
    assert out.temperature == pytest.approx(0.1)


@pytest.mark.parametrize(
    ("id_", "limit", "own", "applies"),
    [
        ("attachments.max_files", 3, 8, 3),
        ("attachments.max_files", 3, 2, 2),
        ("client_tools.chart", False, True, False),
        ("client_tools.chart", True, False, False),
        ("attachments.types", ["pdf", "png"], ["pdf", "csv"], ["pdf"]),
        ("attachments.types", ["pdf"], ["csv"], ["pdf"]),
        ("max_output_tokens", 1000, 4000, 1000),
        ("max_output_tokens", 1000, 500, 500),
    ],
)
def test_a_lower_lock_only_lets_an_agent_lower(
    id_: str, limit: Any, own: Any, applies: Any
) -> None:
    s = find(id_)
    raw: dict[str, Any] = {}
    node = raw
    for part in s.path[:-1]:
        node = node.setdefault(part, {})
    node[s.path[-1]] = own
    above = _lv({id_: limit}, id_)
    got = inh.for_agent(_agent(**raw), s, at_application(s, above))
    assert got.value == applies and got.locked_by == "application"
    effective = inh.own_of(resolve_agent(_agent(**raw), above), s)
    # The output cap's reader goes on to the application's when the agent has none.
    assert effective == applies or (s.by_itself and effective is None)


def test_the_systems_lock_binds_the_application() -> None:
    s = find("memory_mode")
    sys_level = _lv({"memory_mode": "ask"}, "memory_mode")
    loose = at_application(s, Level({"memory_mode": "on"}), system_level=sys_level)
    strict = at_application(s, Level({"memory_mode": "off"}), system_level=sys_level)
    assert (loose.value, loose.locked_by, strict.value) == ("ask", "system", "off")


def test_each_level_wins_over_the_one_above() -> None:
    s, sys_level = find("temperature"), _lv({"temperature": 0.1})
    app = _lv({"temperature": 0.5})
    assert inh.at_system(s, system_level=sys_level).source == "system"
    assert at_application(s, EMPTY, system_level=sys_level).value == pytest.approx(0.1)
    assert at_application(s, app, system_level=sys_level).value == pytest.approx(0.5)
    agent = _agent(temperature=0.9)
    assert inh.for_agent(
        agent, s, at_application(s, app, system_level=sys_level)
    ).value == pytest.approx(0.9)


# Through the API, and in a turn


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


def _op(env: Env) -> dict[str, str]:
    env.svc.settings.operator_key = OPERATOR
    return {"Authorization": f"Bearer {OPERATOR}"}


async def _put(env: Env, body: dict[str, Any], status: int = 200) -> dict[str, Any]:
    r = await env.client.put(SETTINGS, json=body, headers=_adm(env))
    assert r.status_code == status, r.text
    return r.json()


async def _put_system(env: Env, body: dict[str, Any], status: int = 200) -> dict[str, Any]:
    r = await env.client.put(SYSTEM, json=body, headers=_op(env))
    assert r.status_code == status, r.text
    return r.json()


def _item(view: dict[str, Any], id_: str) -> dict[str, Any]:
    return next(i for i in view["items"] if i["id"] == id_)


async def test_the_view_says_what_applies_and_where_it_comes_from(env: Env) -> None:
    await _put_system(env, {"values": {"timezone": "Europe/Rome", "temperature": 0.2}})
    view = await _put(env, {"values": {"temperature": 0.4}})
    t = _item(view, "temperature")
    assert (t["system"], t["application"], t["inherited"], t["effective"], t["source"]) == (
        0.2, 0.4, 0.2, 0.4, "application",
    )  # fmt: skip
    zone = _item(view, "timezone")
    assert (zone["application"], zone["effective"], zone["source"]) == (
        None, "Europe/Rome", "system",
    )  # fmt: skip
    view = await _put(env, {"values": {"temperature": None, "timezone": "Europe/Paris"}})
    assert _item(view, "temperature")["effective"] == pytest.approx(0.2)
    assert _item(view, "timezone")["source"] == "application"
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None and app.defaults["timezone"] == "Europe/Paris"
