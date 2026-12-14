"""The reasoning effort comparison: the efforts a model takes, the runs, the view (shares only)."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, datetime
from typing import Any

import pytest

from evokai.evals import efforts as ef
from evokai.evals.efforts import Facts, accepted, settings_for
from tests.conftest import Env

MONEY = re.compile(r"usd|eur|cost(?!Pct)|price|amount|spend|€|\$", re.IGNORECASE)

LUNA = {
    "supports_thinking": True,
    "thinking_always_enabled": False,
    "openai_supports_reasoning": True,
    "openai_supports_reasoning_effort_none": True,
    "openai_supports_minimal_reasoning_effort": False,
    "openai_reasoning_efforts": None,
}
ASTRA = {
    **LUNA,
    "thinking_always_enabled": True,
    "openai_supports_reasoning_effort_none": False,
    "openai_reasoning_efforts": frozenset({"low", "medium", "high", "xhigh", "max"}),
}


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


def _keys(value: object) -> list[str]:
    if isinstance(value, dict):
        return [*value, *(k for v in value.values() for k in _keys(v))]
    if isinstance(value, list):
        return [k for v in value for k in _keys(v)]
    return []


def test_the_efforts_a_model_takes() -> None:
    responses = Facts("azure:gpt-6-luna", "openai", "responses", LUNA)
    assert accepted(responses) == (
        ["none", "low", "medium", "high", "xhigh", "max"],
        {"minimal": "not_accepted"},
    )
    # Azure's Chat Completions refuses a GPT-6 model's reasoning together with tools.
    chat = Facts("azure:gpt-6-luna", "openai", "chat", LUNA)
    efforts, skipped = accepted(chat)
    assert efforts == ["none"]
    assert skipped["low"] == skipped["xhigh"] == "chat_tools"
    assert skipped["max"] == "not_accepted"  # Chat Completions takes no max
    assert accepted(Facts("azure:gpt-6-astra", "openai", "chat", ASTRA))[0] == []
    assert accepted(Facts("azure:gpt-6-astra", "openai", "responses", ASTRA))[0] == [
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ]
    # OpenAI's own Chat Completions takes no max; the pinned set of an o-series model decides.
    assert "max" not in accepted(Facts("openai:gpt-5.2", "openai", "chat", LUNA))[0]
    o4 = {**ASTRA, "openai_reasoning_efforts": frozenset({"low", "medium", "high"})}
    assert accepted(Facts("openai:o4-mini", "openai", "chat", o4))[0] == ["low", "medium", "high"]
    # A model that does not reason takes none.
    plain = {"supports_thinking": False, "openai_supports_reasoning": False}
    assert accepted(Facts("azure:gpt-4.1", "openai", "chat", plain)) == (
        [],
        dict.fromkeys(ef.EFFORTS, "no_reasoning"),
    )
    # Other providers go through the unified thinking setting.
    claude = {
        "supports_thinking": True,
        "anthropic_supports_effort": True,
        "anthropic_supports_xhigh_effort": True,
        "anthropic_supports_max_effort": True,
    }
    assert accepted(Facts("bedrock:eu.anthropic.claude-x", "other", None, claude))[0] == [
        "none",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ]
    thinker = {"supports_thinking": True, "thinking_always_enabled": True}
    assert accepted(Facts("google-gla:gemini-x", "other", None, thinker))[0] == [
        "low",
        "medium",
        "high",
    ]


def test_an_effort_replaces_the_agents_own_reasoning_settings() -> None:
    base = {"openai_reasoning_effort": "low", "thinking": True, "temperature": 0.2}
    openai = Facts("azure:gpt-6-luna", "openai", "responses", LUNA)
    assert settings_for(base, "high", openai) == {
        "openai_reasoning_effort": "high",
        "temperature": 0.2,
    }
    other = Facts("bedrock:eu.anthropic.claude-x", "other", None, {"supports_thinking": True})
    assert settings_for(base, "medium", other) == {"thinking": "medium", "temperature": 0.2}
    assert settings_for(base, "none", other) == {"thinking": False, "temperature": 0.2}
    shown = {"openai_reasoning_effort": "high", "openai_reasoning_summary": "auto"}
    assert settings_for(shown, "none", openai) == {"openai_reasoning_effort": "none"}


async def _wait(env: Env) -> dict[str, Any]:
    for _ in range(500):
        r = await env.client.get(
            "/agent/v1/admin/agents/helper/effort-recommendations", headers=_adm(env)
        )
        latest = r.json()["latest"]
        if latest and latest["status"] != "running":
            return r.json()
        await asyncio.sleep(0.02)
    raise AssertionError("the comparison did not end")


async def test_a_comparison_runs_the_cases_at_each_effort_on_the_agents_model(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def facts(name: str, _model: object, _api: str) -> Facts:
        profile = {**LUNA, "openai_responses_supports_max_reasoning_effort": True}
        return Facts(name, "openai", "responses", profile)

    monkeypatch.setattr(ef, "facts_of", facts)
    r = await env.client.post(
        "/agent/v1/admin/agents/helper/effort-recommendations", json={}, headers=_adm(env)
    )
    assert r.status_code == 400 and r.json()["error"] == "no_cases"
    await env.client.patch(
        "/agent/v1/admin/application",
        json={"eval_judge_model": "function:judge"},
        headers=_adm(env),
    )
    r = await env.client.put(
        "/agent/v1/admin/agents/helper/evals/cases/hello",
        json={
            "turns": [
                {"input": "Say hello", "checks": [{"type": "contains", "value": "hello"}]},
                {
                    "input": "Again",
                    "checks": [{"type": "rubric", "rubric": "Greets.", "scale": "0-2"}],
                },
            ]
        },
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    available = (
        await env.client.get(
            "/agent/v1/admin/agents/helper/effort-recommendations", headers=_adm(env)
        )
    ).json()
    assert available["latest"] is None and available["model"] == "function:primary"
    assert available["efforts"] == ["none", "low", "medium", "high", "xhigh", "max"]
    assert available["skipped"] == [{"effort": "minimal", "reason": "not_accepted"}]
    bad = await env.client.post(
        "/agent/v1/admin/agents/helper/effort-recommendations",
        json={"efforts": ["minimal"]},
        headers=_adm(env),
    )
    assert bad.status_code == 400 and bad.json()["error"] == "no_efforts"

    env.script.add("function:primary", ["hello"], ["hello again"], ["no"], ["no"])
    env.script.add(
        "function:judge",
        [json.dumps({"score": 2, "reason": "Greets."})],
        [json.dumps({"score": 0, "reason": "Does not greet."})],
    )
    r = await env.client.post(
        "/agent/v1/admin/agents/helper/effort-recommendations",
        json={"efforts": ["low", "high", "minimal"]},
        headers=_adm(env),
    )
    assert r.status_code == 202, r.text
    assert r.json()["efforts"] == ["low", "high"]
    assert r.json()["skipped"] == [{"effort": "minimal", "reason": "not_accepted"}]
    body = await _wait(env)
    latest = body["latest"]
    assert latest["status"] == "done" and latest["model"] == "function:primary"
    rows = {x["effort"]: x for x in latest["efforts"]}
    assert list(rows) == ["low", "high"]
    assert rows["low"]["passRate"] == pytest.approx(100) and rows["low"]["meanScore"] == 2
    assert rows["high"]["passRate"] == pytest.approx(0) and rows["high"]["meanScore"] == 0
    for row in rows.values():
        assert row["latencyMs"] is not None and row["latencyP90Ms"] >= row["latencyMs"]
        assert row["outputTokens"] > 0 and 0 < row["budgetPct"] <= 100
    assert latest["recommended"] == "low"
    assert not [k for k in _keys(body) if MONEY.search(k)], body
    # The effort reached the model, on the agent's own model only.
    efforts = [
        s.get("openai_reasoning_effort")
        for (name, _), s in zip(env.script.seen, env.script.settings_seen, strict=True)
        if name == "function:primary"
    ]
    assert efforts == ["low", "low", "high", "high"]
    # The judge never learns which effort produced the answer.
    judged = [m for name, m in env.script.seen if name == "function:judge"]
    for messages in judged:
        text = json.dumps([str(p) for msg in messages for p in getattr(msg, "parts", [])])
        assert not re.search(r"\b(low|high|effort|reasoning)\b", text, re.I), text
    # Its usage is eval usage tagged evokai:efforts.
    usage = await env.svc.store.usage.report(
        env.app_id,
        start=datetime(2000, 1, 1, tzinfo=UTC),
        end=datetime.now(UTC),
        group_by=["kind", "tags"],
    )
    assert any(x["kind"] == "eval" and "evokai:efforts" in x["tags"] for x in usage), usage
    busy = await env.client.get(
        "/agent/v1/admin/agents/nobody/effort-recommendations", headers=_adm(env)
    )
    assert busy.status_code == 404


async def test_a_model_on_chat_completions_with_tools_says_why_it_cannot_compare(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def facts(name: str, _model: object, _api: str) -> Facts:
        refuses = {**ASTRA, "openai_chat_function_tools_require_reasoning_off": True}
        return Facts(name, "openai", "chat", refuses)

    monkeypatch.setattr(ef, "facts_of", facts)
    await env.client.put(
        "/agent/v1/admin/agents/helper/evals/cases/hello",
        json={"input": "Say hello"},
        headers=_adm(env),
    )
    view = (
        await env.client.get(
            "/agent/v1/admin/agents/helper/effort-recommendations", headers=_adm(env)
        )
    ).json()
    reasons = {x["effort"]: x["reason"] for x in view["skipped"]}
    assert view["efforts"] == [] and reasons["none"] == "not_accepted"
    assert {reasons[e] for e in ("low", "medium", "high", "xhigh", "max")} == {"chat_tools"}
    r = await env.client.post(
        "/agent/v1/admin/agents/helper/effort-recommendations", json={}, headers=_adm(env)
    )
    assert r.status_code == 400 and r.json()["error"] == "no_efforts"
    assert "azure_api: responses" in r.json()["message"]


def test_openai_rules_the_azure_profile_does_not_carry() -> None:
    older = {**LUNA, "openai_supports_minimal_reasoning_effort": True}
    # GPT-5.1 to 5.5 refuse minimal everywhere, and take no max on the Responses API.
    efforts, skipped = accepted(Facts("azure:gpt-5.4", "openai", "responses", older))
    assert "minimal" not in efforts and "max" not in efforts
    assert skipped["max"] == skipped["minimal"] == "not_accepted"
    flagged = {**older, "openai_responses_supports_max_reasoning_effort": True}
    assert "max" in accepted(Facts("openai-responses:gpt-5.9", "openai", "responses", flagged))[0]
    assert "max" in accepted(Facts("azure:gpt-6-luna", "openai", "responses", LUNA))[0]
    assert "max" not in accepted(Facts("openai-responses:gpt-5.1", "openai", "responses", older))[0]
    assert "Responses API" in ef.SKIP_NOTES["chat_tools"]


async def test_a_model_that_cannot_be_used_says_so(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic_ai.exceptions import UserError

    def unconfigured(*_args: object, **_kw: object) -> object:
        raise UserError("no API key")

    monkeypatch.setattr(env.svc.catalog, "get", unconfigured)
    r = await env.client.get(
        "/agent/v1/admin/agents/helper/effort-recommendations", headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["efforts"] == [] and {x["reason"] for x in view["skipped"]} == {"unavailable"}
