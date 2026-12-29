"""Nothing goes around a lock: other fields that decide the same thing, permissions, tokens."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from evokai import inheritance as inh
from evokai.agents.definitions import AgentDef
from evokai.audio.speech.waiting import legacy_fillers
from evokai.core.caps import caps_of, currency_of, rate_of
from evokai.grants import Grants
from evokai.inheritance import EMPTY, Level, at_application, at_system, find, resolve_agent
from evokai.llm.policy import agent_settings, output_cap, request_settings
from evokai.settings_views import agent_value
from tests.conftest import Env
from tests.test_inheritance import SETTINGS, _adm, _agent, _item, _lv, _op, _put, _put_system

TOKENS = "/agent/v1/session-tokens"


@pytest.fixture(autouse=True)
def _no_system_left() -> Any:
    yield
    inh.set_system(None)


def _request(agent: AgentDef, app: Any = None) -> dict[str, Any]:
    """What a model call of an agent is sent with."""
    return request_settings(agent_settings(agent), output_cap(app, 4096, agent))


def _value(agent: AgentDef, id_: str, app: Level) -> dict[str, Any]:
    return agent_value(agent, find(id_), at_application(find(id_), app))


# model_settings


def test_max_tokens_in_the_model_settings_stays_under_a_locked_output_cap() -> None:
    above = _lv({"max_output_tokens": 1000}, "max_output_tokens")
    app = SimpleNamespace(defaults={"max_output_tokens": 1000}, settings=None)
    loose = _agent(model_settings={"max_tokens": 100_000, "seed": 1})
    assert _request(resolve_agent(loose, above), app)["max_tokens"] == 1000
    value = _value(loose, "max_output_tokens", above)
    assert (value["effective"], value["ignored"]) == (1000, True)
    assert value["held"] == ["model_settings.max_tokens"]
    lower = _agent(model_settings={"max_tokens": 200})
    assert _request(resolve_agent(lower, above), app)["max_tokens"] == 200
    assert "held" not in _value(lower, "max_output_tokens", above)
    # Without the lock it still wins, as it always did.
    unlocked = resolve_agent(loose, _lv({"max_output_tokens": 1000}))
    assert _request(unlocked, app)["max_tokens"] == 100_000


def test_provider_spellings_are_held_too() -> None:
    above = _lv({"max_output_tokens": 1000, "temperature": 0.1}, "max_output_tokens", "temperature")
    extra = {
        "max_tokens": 9000,
        "temperature": 1.5,
        "top_k": 5,
        "inferenceConfig": {"maxTokens": 9000, "maxOutputTokens": 100, "temperature": 1},
        "rows": [{"max_completion_tokens": 9000}],
    }
    out = resolve_agent(
        _agent(model_settings={"bedrock_additional_model_requests_fields": extra}), above
    )
    assert out.model_settings["bedrock_additional_model_requests_fields"] == {
        "max_tokens": 1000,
        "top_k": 5,
        "inferenceConfig": {"maxTokens": 1000, "maxOutputTokens": 100},
        "rows": [{"max_completion_tokens": 1000}],
    }


def test_a_locked_temperature_holds_the_one_in_the_model_settings() -> None:
    agent = _agent(model_settings={"temperature": 1.5})
    above = _lv({"temperature": 0.1}, "temperature")
    assert _request(resolve_agent(agent, above))["temperature"] == pytest.approx(0.1)
    assert _value(agent, "temperature", above)["held"] == ["model_settings.temperature"]
    # Locked with no value: the provider's own, so none is sent.
    assert "temperature" not in _request(resolve_agent(agent, _lv(None, "temperature")))


def test_the_applications_own_model_settings_are_held_by_the_systems_lock() -> None:
    sys_level = _lv(
        {"max_output_tokens": 1000, "temperature": 0.1}, "max_output_tokens", "temperature"
    )
    app = _lv({"model_settings": {"max_tokens": 50_000, "temperature": 1.2, "seed": 3}})
    s = find("model_settings")
    assert at_application(s, app, system_level=sys_level).value == {"max_tokens": 1000, "seed": 3}
    out = resolve_agent(_agent(inherit=["model_settings"]), app, system_level=sys_level)
    assert out.model_settings == {"max_tokens": 1000, "seed": 3}
    # An application's lock holds what comes from the system as well.
    out = resolve_agent(
        _agent(inherit=["*"]),
        _lv({"max_output_tokens": 500}, "max_output_tokens"),
        system_level=_lv({"model_settings": {"max_tokens": 9000}}),
    )
    assert out.model_settings == {"max_tokens": 500}


def test_a_temperature_in_locked_model_settings_holds_the_agents() -> None:
    agent = _agent(temperature=1.8)
    above = _lv({"model_settings": {"temperature": 0.2}}, "model_settings")
    assert _request(resolve_agent(agent, above))["temperature"] == pytest.approx(0.2)
    value = _value(agent, "temperature", above)
    assert (value["lockedBy"], value["ignored"]) == ("application", True)
    # Of the system's, against the application's own temperature too.
    app = _lv({"temperature": 1.1})
    out = resolve_agent(_agent(inherit=["*"]), app, system_level=above)
    assert _request(out)["temperature"] == pytest.approx(0.2)


def test_locked_batches_are_not_switched_off_in_the_model_settings() -> None:
    above = _lv({"batch_tool_calls": True}, "batch_tool_calls")
    agent = _agent(model_settings={"parallel_tool_calls": False})
    out = resolve_agent(agent, above)
    assert out.batch_tool_calls and "parallel_tool_calls" not in out.model_settings
    assert _value(agent, "batch_tool_calls", above)["held"] == [
        "model_settings.parallel_tool_calls"
    ]


# Permissions


@pytest.mark.parametrize("rule", ["order_form", "order_*"])
def test_the_systems_default_of_a_custom_client_tool_holds(rule: str) -> None:
    system = {("client", rule): False}
    free = Grants(system=system)
    assert not free.client_tool("order_form", static=True)
    assert free.value("client", "order_form") is False
    assert free.default("client", "order_form") is False
    assert free.client_tool("other", static=True)
    own = {("client", "order_form"): True}
    assert Grants(own, system=system).client_tool("order_form", static=True)
    locked = Grants(own, system=system, locked=frozenset(system))
    assert not locked.client_tool("order_form", static=True)
    assert locked.value("client", "order_form") is False
    pattern = Grants({("client", "*"): True}, system=system, locked=frozenset(system))
    assert not pattern.client_tool("order_form", static=True)
    # An application may still take away what the system gives.
    off = Grants(
        {("client", "order_*"): False}, system={("client", rule): True},
        locked=frozenset({("client", rule)}),
    )  # fmt: skip
    assert not off.client_tool("order_form", static=True)


def test_a_models_default_is_the_systems_pattern() -> None:
    grants = Grants(system={("model", "openai:*"): "fallback"})
    assert grants.default("model", "openai:gpt-x") == "fallback"
    assert grants.value("model", "openai:gpt-x") == "fallback"


@pytest.mark.parametrize(
    ("kind", "name"),
    [
        ("mcp", "shop"), ("tool", "shop/refund"), ("skill", "returns"), ("client", "chart"),
        ("client", "session"), ("client", "order_form"), ("voice", "server"),
        ("stt", "whisper"), ("tts", "server/anna"), ("storage", "external"),
        ("channel", "browser"), ("knowledge", "*"), ("workflow", "*"), ("code", "*"),
        ("attachments", "*"), ("openai", "confirm"), ("builtin", "web_search"),
        ("capability", "compaction"), ("connection", "github"), ("module", "tone"),
        ("model", "openai:gpt-x"),
    ],
)  # fmt: skip
def test_every_kind_of_permission_obeys_the_systems_lock(kind: str, name: str) -> None:
    from evokai.grants import KINDS

    assert kind in KINDS
    off, on = ("off", "any") if kind == "model" else (False, True)
    item = (kind, name)
    held = Grants({item: on}, system={item: off}, locked=frozenset({item}))
    assert held.value(kind, name) == off
    assert Grants({item: on}, system={item: off}).value(kind, name) == on
    assert Grants(system={item: on}).value(kind, name) == on


# The model


async def test_a_locked_model_leaves_no_choice_to_the_token(env: Env) -> None:
    async def token(**body: Any) -> Any:
        return await env.client.post(
            TOKENS,
            json={"subject": "u1", "agent": "helper", "forwardCredential": "t", **body},
            headers={"Authorization": f"Bearer {env.server_key}"},
        )

    early = (await token(model="function:other")).json()["token"]
    await env.chat(early, text="Hi")
    assert env.script.seen[-1][0] == "function:other"
    view = await _put(env, {"values": {"model": "function:primary"}, "locked": ["model"]})
    value = view["agents"][0]["items"]["model"]
    assert value["held"] == ["models"] and value["ignored"] is True
    agent = await env.svc.agents.active(env.app_id, "helper")
    assert agent.models == [] and agent.fallbacks == ["function:backup"]
    r = await token(model="function:other")
    assert (r.status_code, r.json()["error"]) == (403, "model_locked")
    assert (await token(model="function:primary")).status_code == 200
    # A token given before the lock goes on, with the locked model.
    await env.chat(early, text="And now?")
    assert env.script.seen[-1][0] == "function:primary"
    await _put(env, {"locked": []})
    assert (await token(model="function:other")).status_code == 200


# The voice


def test_locked_wait_phrases_leave_no_older_filler() -> None:
    agent = _agent(voice={"fillers": {"*": "One moment."}})
    assert legacy_fillers(agent)
    above = _lv({"voice.wait_phrases": {"enabled": False}}, "voice.wait_phrases")
    assert not legacy_fillers(resolve_agent(agent, above))
    assert _value(agent, "voice.wait_phrases", above)["held"] == ["voice.fillers"]
    assert legacy_fillers(resolve_agent(agent, _lv({"voice.wait_phrases": {"enabled": False}})))


async def test_a_locked_voice_is_not_the_tokens(env: Env) -> None:
    async def token(**body: Any) -> Any:
        return await env.client.post(
            TOKENS,
            json={"subject": "u1", "agent": "helper", "forwardCredential": "t", **body},
            headers={"Authorization": f"Bearer {env.server_key}"},
        )

    assert (await token(voice="bruno")).status_code == 200
    await _put(env, {"values": {"voice.voice_id": "anna"}, "locked": ["voice.voice_id"]})
    r = await token(voice="bruno")
    assert (r.status_code, r.json()["error"]) == (403, "voice_locked")
    assert (await token(voice="anna")).status_code == 200
    app = await env.svc.store.applications.get(env.app_id)
    agent = await env.svc.agents.active(env.app_id, "helper")
    assert inh.voice_of(app, agent, "bruno") == "anna"
    await _put(env, {"locked": []})
    app = await env.svc.store.applications.get(env.app_id)
    assert inh.voice_of(app, agent, "bruno") == "bruno"


# Locks with and without a value


def test_a_locked_currency_is_the_same_everywhere() -> None:
    app = SimpleNamespace(currency="EUR", exchange_rate=0.9, defaults={}, caps=None)
    inh.set_system({"locked": ["currency"]})
    assert (currency_of(app), rate_of(app)) == ("USD", 1.0)
    for id_, value in (("currency", "USD"), ("exchange_rate", 1.0)):
        r = at_application(find(id_), Level({id_: inh.own_value(app, find(id_))}))
        assert (r.value, r.locked_by) == (value, "system"), id_
    inh.set_system({"values": {"currency": "GBP", "exchange_rate": 0.8}, "locked": ["currency"]})
    assert (currency_of(app), rate_of(app)) == ("GBP", 0.8)
    rate = at_application(find("exchange_rate"), Level({"exchange_rate": 0.9}))
    assert rate.value == pytest.approx(0.8)
    assert find("exchange_rate").lock == "none"  # it goes with the currency's


async def test_a_lock_needs_something_to_hold(env: Env) -> None:
    for id_ in ("model", "caps"):
        refused = await _put_system(env, {"locked": [id_]}, 400)
        assert refused["error"] == "lock_without_value"


def test_markup_locked_with_no_value_is_no_markup() -> None:
    app = SimpleNamespace(defaults={"markup": {"cue": {"enabled": True}}}, settings=None)
    assert "markup" in inh.defaults_of(app)
    inh.set_system({"locked": ["markup"]})
    assert "markup" not in inh.defaults_of(app)
    assert at_application(find("markup"), inh.of_application(app)).value is None


def test_a_token_only_lowers_locked_caps() -> None:
    caps = {"subject": [{"period": "month", "amount": 5}]}
    app = SimpleNamespace(
        currency="USD", exchange_rate=None, defaults={}, caps=None, monthly_cap_usd=None,
        daily_cap_usd=None,
    )  # fmt: skip

    def month(token: dict[str, Any]) -> float:
        return next(c.usd for c in caps_of(app, token) if c.period == "month")

    raised = {"caps": [{"period": "month", "amount": 50}]}
    inh.set_system({"values": {"caps": caps}})
    assert month(raised) == 50
    inh.set_system({"values": {"caps": caps}, "locked": ["caps"]})
    assert month(raised) == 5 and month({"subject_monthly_usd": 50}) == 5
    assert month({"caps": [{"period": "month", "amount": 2}]}) == 2
    day = caps_of(app, {"caps": [{"period": "day", "amount": 1}]})
    assert [(c.period, c.source) for c in day] == [("month", "system"), ("day", "token")]


# Copies


async def test_copying_a_policy_to_the_system_keeps_values_and_locks_together(env: Env) -> None:
    ids = ["markup", "max_output_tokens", "voice.wait_phrases"]
    values = {
        "max_output_tokens": 1000,
        "markup": {"cue": {"enabled": True}},
        "voice.wait_phrases": {"enabled": False},
    }
    await _put_system(env, {"values": values, "locked": ids})
    await _put(env, {"values": {"temperature": 0.3}, "locked": ["temperature"]})
    r = await env.client.post(
        "/agent/v1/console/system-policy/copy", json={"application": "test"}, headers=_op(env)
    )
    assert r.status_code == 200, r.text
    assert set(inh.system().values) == {*ids, "temperature"}
    assert inh.system().locked == {*ids, "temperature"}


# One view for all


async def test_the_view_says_what_the_applications_own_settings_lose(env: Env) -> None:
    await _put(env, {"values": {"model_settings": {"max_tokens": 50_000, "seed": 3}}})
    await _put_system(env, {"values": {"max_output_tokens": 1000}, "locked": ["max_output_tokens"]})
    view = (await env.client.get(SETTINGS, headers=_adm(env))).json()
    assert _item(view, "max_output_tokens")["held"] == ["model_settings.max_tokens"]
    assert _item(view, "model_settings")["effective"] == {"max_tokens": 1000, "seed": 3}
    assert "held" not in _item(view, "temperature")


def test_a_capabilitys_schema_is_read_once() -> None:
    from evokai.capabilities.registry import schema

    assert schema("compaction") is schema("compaction")


def test_levels_without_locks_change_nothing_of_the_model_settings() -> None:
    agent = _agent(model_settings={"max_tokens": 100_000, "temperature": 1.5})
    assert resolve_agent(agent, _lv({"temperature": 0.1, "max_output_tokens": 10_00})) is agent
    s = find("model_settings")
    assert at_system(s, system_level=EMPTY).value == {}
