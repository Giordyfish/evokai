"""Settings that inherit: the registry, the levels and their locks, and what a turn really uses."""

from __future__ import annotations

from typing import Any

import pytest

from evokai import inheritance as inh
from evokai.agents.definitions import AgentDef
from evokai.api.admin_routes import AppPatch
from evokai.inheritance import EMPTY, Level, at_application, find, resolve_agent, without
from evokai.settings_views import followed
from tests.conftest import Env, types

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


async def _follow(env: Env, *ids: str) -> dict[str, Any]:
    body = {"agents": ["helper"], "ids": list(ids) or "*"}
    r = await env.client.post(f"{SETTINGS}/follow", json=body, headers=_adm(env))
    assert r.status_code == 200, r.text
    return r.json()["items"][0]


async def test_a_turn_uses_what_the_agent_follows_from_the_next_one(env: Env) -> None:
    token = (await env.token())["token"]
    events = await env.chat(token, text="Hi")
    conversation = next(e for e in events if e["type"] == "conversation")["id"]
    assert env.script.seen[-1][0] == "function:primary"
    before = await env.svc.agents.active(env.app_id, "helper")
    saved = await _follow(env, "model", "model_settings")
    await _put(env, {"values": {"model": "function:other", "model_settings": {"seed": 5}}})
    # An open conversation goes on with the active version, as after any other change of the agent.
    await env.chat(token, text="And?", conversationId=conversation)
    assert env.script.seen[-1][0] == "function:other"
    fresh = (await env.token())["token"]
    events = await env.chat(fresh, text="Hi")
    assert types(events)[-1] == "done"
    assert env.script.seen[-1][0] == "function:other" and env.script.settings_seen[-1]["seed"] == 5
    conversation = next(e for e in events if e["type"] == "conversation")["id"]
    # Same version, another value above: it holds in the same conversation too.
    await _put_system(env, {"values": {"model_settings": {"top_p": 0.5}}})
    await _put(env, {"values": {"model": "function:backup"}})
    await env.chat(fresh, text="And now?", conversationId=conversation)
    assert env.script.seen[-1][0] == "function:backup"
    assert env.script.settings_seen[-1]["top_p"] == pytest.approx(0.5)
    now = await env.svc.agents.active(env.app_id, "helper")
    assert now.version == saved["version"] != before.version


async def test_a_server_run_uses_it_too(env: Env) -> None:
    await _follow(env, "max_tool_calls_per_turn")
    await _put(env, {"values": {"max_tool_calls_per_turn": 1}, "locked": ["model"]}, 400)
    await _put(env, {"values": {"max_tool_calls_per_turn": 1}})
    assert (await env.svc.agents.active(env.app_id, "helper")).max_tool_calls_per_turn == 1


async def test_a_model_that_cannot_be_called_is_refused_when_it_is_saved(env: Env) -> None:
    await _follow(env, "model")
    refused = await _put(env, {"values": {"model": "openai:gpt-x"}}, 400)
    assert refused["error"] == "inherited_not_allowed"
    assert "helper: openai:gpt-x" in refused["problems"][0]
    r = await env.client.patch(
        f"{ADMIN}/grants",
        json={"changes": [{"kind": "model", "name": "function:other", "value": "off"}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    refused = await _put(env, {"values": {"model": "function:other"}}, 400)
    assert "is not granted" in refused["message"]
    refused = await _put_system(env, {"values": {"model": "function:other"}}, 400)
    assert refused["error"] == "inherited_not_allowed"
    assert (await env.svc.agents.active(env.app_id, "helper")).model == "function:primary"
    # The same when an agent starts to follow a model its application may not use.
    r = await env.client.get(f"{ADMIN}/agents", headers=_adm(env))
    agent = {**r.json()["items"][0], "inherit": [], "models": []}
    for key in ("version", "id", "description", "createdBy"):
        agent.pop(key)
    r = await env.client.put(f"{ADMIN}/agents/helper", json=agent, headers=_adm(env))
    assert r.status_code == 200, r.text
    await _put(env, {"values": {"model": "function:other"}})
    r = await env.client.put(
        f"{ADMIN}/agents/helper", json={**agent, "inherit": ["*"]}, headers=_adm(env)
    )
    assert r.status_code == 400 and r.json()["error"] == "inherited_not_allowed"


async def test_an_inherited_value_never_gives_a_permission(env: Env) -> None:
    from evokai.grants import grants_of

    await _put(env, {"values": {"attachments.enabled": True, "code.enabled": True}})
    await _follow(env)
    agent = await env.svc.agents.active(env.app_id, "helper")
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None and agent.attachments is not None and agent.attachments.enabled
    allowed = (await grants_of(env.svc.store, app)).restrict(agent)
    assert allowed.attachments is not None and not allowed.attachments.enabled
    assert allowed.code is not None and not allowed.code.enabled


async def test_preview_says_what_would_change_and_writes_nothing(env: Env) -> None:
    await _follow(env, "client_tools.chart")
    body = {
        "values": {"client_tools.chart": False, "timezone": "Europe/Rome"},
        "locked": ["max_tool_calls_per_turn"],
        "security": {"modes": {"input.injection": "enforce"}},
    }
    r = await env.client.post(f"{SETTINGS}/preview", json=body, headers=_adm(env))
    assert r.status_code == 200, r.text
    rows = {(x["scope"], x["id"]): (x["before"], x["after"]) for x in r.json()["changes"]}
    assert rows["agent", "client_tools.chart"] == (True, False)
    assert rows["application", "timezone"] == ("UTC", "Europe/Rome")
    assert rows["agent", "security.input.injection"] == ("monitor", "enforce")
    assert ("agent", "max_tool_calls_per_turn") not in rows  # 4 is already under Evokai's 6
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None and app.settings is None and "timezone" not in app.defaults
    r = await env.client.post(
        f"{SYSTEM}/preview",
        json={"values": {"grants.code:*": True, "locale": "it"}},
        headers=_op(env),
    )
    rows = {(x["application"], x["id"]): (x["before"], x["after"]) for x in r.json()["changes"]}
    assert rows["test", "grants.code:*"] == (False, True) and rows["test", "locale"] == ("en", "it")


async def test_a_lock_is_reported_with_the_value_it_ignores(env: Env) -> None:
    view = await _put(
        env, {"values": {"max_tool_calls_per_turn": 2}, "locked": ["max_tool_calls_per_turn"]}
    )
    value = view["agents"][0]["items"]["max_tool_calls_per_turn"]
    assert value == {
        "own": 4, "inherits": False, "inherited": 2, "effective": 2, "source": "application",
        "lockedBy": "application", "ignored": True,
    }  # fmt: skip
    assert view["locked"] == ["max_tool_calls_per_turn"]
    view = await _put(env, {"locked": []})
    assert view["agents"][0]["items"]["max_tool_calls_per_turn"]["effective"] == 4


async def test_it_is_a_part_of_the_versioned_policy(env: Env) -> None:
    first = (await _put(env, {"values": {"temperature": 0.1}, "note": "calmer"}))["version"]
    second = (await _put(env, {"values": {"temperature": 0.9}}))["version"]
    assert second == first + 1
    assert (await _put(env, {"values": {"temperature": 0.9}}))["version"] == second  # unchanged
    r = await env.client.get(
        f"{ADMIN}/policy/diff", params={"from": first, "to": second}, headers=_adm(env)
    )
    assert r.json()["changes"][0]["path"] == ["settings", "values", "temperature"]
    r = await env.client.post(
        f"{ADMIN}/policy/versions/{first}/restore", json={}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    view = (await env.client.get(SETTINGS, headers=_adm(env))).json()
    assert _item(view, "temperature")["application"] == pytest.approx(0.1)
    # Saving the security part leaves the settings, and the other way round.
    r = await env.client.put(f"{ADMIN}/security", json={"mode": "enforce"}, headers=_adm(env))
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None and app.settings == {"values": {"temperature": 0.1}}
    assert app.security == {"mode": "enforce"}


async def test_the_systems_policy_keeps_its_settings_when_its_security_is_saved(env: Env) -> None:
    await _put_system(env, {"values": {"locale": "it"}, "locked": ["locale"]})
    r = await env.client.put(
        "/agent/v1/console/system-policy",
        json={"security": {"mode": "monitor"}},
        headers=_op(env),
    )
    assert r.status_code == 200, r.text
    assert r.json()["content"]["settings"] == {"values": {"locale": "it"}, "locked": ["locale"]}
    assert inh.system().values == {"locale": "it"}


async def test_an_applications_own_settings_follow_the_system(env: Env) -> None:
    from evokai.core.caps import caps_of, currency_of
    from evokai.grants import grants_of
    from evokai.i18n import locale_of
    from evokai.memory.service import memory_mode

    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None
    await _put_system(
        env,
        {
            "values": {
                "locale": "it",
                "memory_mode": "off",
                "currency": "EUR",
                "exchange_rate": 0.9,
                "grants.code:*": True,
                "grants.channel:browser": False,
            },
            "locked": ["grants.channel:browser"],
        },
    )
    assert (locale_of(app), memory_mode(app), currency_of(app)) == ("it", "off", "EUR")
    assert caps_of(app)[0].amount == 5  # it chose its own cap
    grants = await grants_of(env.svc.store, app)
    assert grants.code() and not grants.channel("browser")
    await env.svc.store.grants.replace(env.app_id, {("channel", "browser"): True}, "test")
    assert not (await grants_of(env.svc.store, app)).channel("browser")  # locked
    await _put_system(env, {"values": {"currency": "EUR", "exchange_rate": None}}, 400)


async def test_caps_apply_where_an_application_chose_none(env: Env) -> None:
    from evokai.core.caps import DEFAULT_MONTHLY_USD, caps_of

    caps = {"application": [{"period": "day", "amount": 3}]}
    await env.svc.store.applications.update(env.app_id, monthly_cap_usd=DEFAULT_MONTHLY_USD)
    app = await env.svc.store.applications.get(env.app_id)
    assert [c.period for c in caps_of(app)] == ["month"]
    await _put_system(env, {"values": {"caps": caps}})
    assert [(c.period, c.amount, c.source) for c in caps_of(app)] == [("day", 3, "system")]


async def test_the_systems_time_to_live_reaches_what_is_kept(env: Env) -> None:
    from datetime import timedelta

    from evokai.core.util import utcnow

    token = (await env.token())["token"]
    events = await env.chat(token, text="Hi")
    conversation = next(e for e in events if e["type"] == "conversation")["id"]
    await env.settled(conversation)
    later = utcnow() + timedelta(days=8)
    assert await env.svc.store.sessions.purge_expired(now=later) == 0
    await _put_system(env, {"values": {"conversation_ttl_days": 7}})
    assert await env.svc.store.sessions.purge_expired(now=later) == 1


async def test_choosing_a_model_stops_following_it(env: Env) -> None:
    await _follow(env)
    r = await env.client.post(
        f"{ADMIN}/agents/helper/switch-model", json={"model": "function:other"}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    agent = await env.svc.agents.active(env.app_id, "helper")
    assert agent.model == "function:other"
    assert agent.inherit == ["*", "!fallbacks", "!model"]


async def test_a_refused_change_writes_nothing(env: Env) -> None:
    for body, code in (
        ({"values": {"nope": 1}}, "unknown_setting"),
        ({"values": {"temperature": 9}}, "invalid_setting"),
        ({"values": {"attachments.max_files": True}}, "invalid_setting"),
        ({"values": {"timezone": "Mars/Base"}}, "invalid_setting"),
        ({"values": {"grants.code:*": True}}, "invalid_setting"),
        ({"locked": ["timezone"]}, "not_lockable"),
    ):
        assert (await _put(env, body, 400))["error"] == code, body
    view = (await env.client.get(SETTINGS, headers=_adm(env))).json()
    assert view["locked"] == [] and all(
        i["application"] is None for i in view["items"] if i["scope"] == "agent"
    )


async def test_the_config_file_sets_the_system_and_the_application(tmp_path: Any) -> None:
    from evokai.agents.bootstrap import ConfigError, bootstrap
    from tests.conftest import AGENTS_YAML, make_env

    text = AGENTS_YAML.replace(
        "mcp_servers:\n  - name: app",
        "system:\n  settings:\n    values: {timezone: Europe/Rome}\n    locked: [timezone]\n"
        "mcp_servers:\n  - name: app",
    ).replace(
        "  monthly_cap_usd: 5\n",
        "  monthly_cap_usd: 5\n  settings: {values: {temperature: 0.2}, locked: [temperature]}\n",
    )
    async with make_env(tmp_path, agents_yaml=text) as env:
        view = (await env.client.get(SETTINGS, headers=_adm(env))).json()
        assert _item(view, "timezone")["lockedBy"] == "system"
        assert _item(view, "temperature")["application"] == pytest.approx(0.2)
        assert (await env.svc.agents.active(env.app_id, "helper")).temperature == pytest.approx(0.2)
        versions = len(await env.svc.store.policies.versions("system"))
        path = tmp_path / "agents.yaml"
        await bootstrap(env.svc.store, env.svc.keyring, path, {})
        assert len(await env.svc.store.policies.versions("system")) == versions
        path.write_text(text.replace("{temperature: 0.2}", "{timezone: UTC}"), encoding="utf-8")
        with pytest.raises(ConfigError, match="timezone go in the application section"):
            await bootstrap(env.svc.store, env.svc.keyring, path, {})


# The documentation


def test_the_reference_lists_every_setting() -> None:
    from scripts import inheritance_docs

    assert inheritance_docs.current(), "run: python scripts/inheritance_docs.py"


def test_the_console_has_words_for_every_setting():
    """Every setting has a name and a help in both languages (without, its id would show)."""
    from pathlib import Path

    from evokai.inheritance import _DECLARED

    root = Path(__file__).parents[1] / "admin/src/i18n"
    for lang in ("en", "it"):
        text = (root / f"settings.{lang}.ts").read_text(encoding="utf-8")
        wanted = [k for s in _DECLARED for k in (f"set.{s.id}", f"set.{s.id}.help")]
        assert [k for k in wanted if f'"{k}":' not in text] == [], lang


def test_everything_but_one_setting_keeps_following_what_comes_later() -> None:
    agent = _agent(inherit=["*"], temperature=0.3, max_tool_calls_per_turn=9)
    chosen = agent.model_copy(update={"inherit": without(agent.inherit, "temperature")})
    assert chosen.inherit == ["*", "!temperature"]
    out = resolve_agent(chosen, EMPTY)
    assert (out.temperature, out.max_tool_calls_per_turn) == (0.3, 6)
    assert followed(chosen, ["temperature"]).inherit == ["*"]
    assert followed(chosen, ["model"]).inherit == ["*", "!temperature"]
    with pytest.raises(ValueError, match="not settings"):
        _agent(inherit=["*", "!instructions"])
    with pytest.raises(ValueError, match="needs"):
        _agent(inherit=["!model"])
