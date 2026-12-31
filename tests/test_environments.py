"""Environments of an agent: who chooses, what answers, what is counted, promote and roll back."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import sqlalchemy as sa

from evokai import environments
from evokai.db import models as m
from evokai.evals import runner
from tests.conftest import ORIGIN, Env, system_text
from tests.test_workflows import _run, _start, _steps

HELPER = "/agent/v1/admin/agents/helper"
NEW = "You are the version being tried."


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


def _srv(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.server_key}"}


async def _definition(env: Env, agent: str = "helper") -> dict[str, Any]:
    row = await env.svc.store.agents.active(env.app_id, agent)
    assert row is not None
    return dict(row.definition)


async def _in_test(env: Env, agent: str = "helper", **change: Any) -> str:
    """Save a change of the agent to test.

    Returns:
        Its version.
    """
    body = {**await _definition(env, agent), "instructions": NEW, **change}
    url = f"/agent/v1/admin/agents/{agent}?environment=test"
    r = await env.client.put(url, json=body, headers=_adm(env))
    assert r.status_code == 200, r.text
    assert (r.json()["published"], r.json()["environment"]) == (False, "test")
    return r.json()["version"]


async def _view(env: Env, agent: str = "helper") -> dict[str, Any]:
    r = await env.client.get(f"/agent/v1/admin/agents/{agent}/environments", headers=_adm(env))
    assert r.status_code == 200, r.text
    return r.json()


async def _post(env: Env, path: str, **body: Any) -> httpx.Response:
    return await env.client.post(f"{HELPER}/{path}", json=body, headers=_adm(env))


def _tried(env: Env, at: int = -1) -> bool:
    """Whether the model answered as the version in test."""
    return NEW in system_text(env.script.seen[at][1])


async def _bot(env: Env, **more: Any) -> str:
    body = {
        "name": "bot",
        "model": "function:primary",
        "channels": ["server"],
        "instructions": "Answer about the data.",
        **more,
    }
    r = await env.client.put("/agent/v1/admin/agents/bot", json=body, headers=_adm(env))
    assert r.status_code == 200, r.text
    return await _in_test(env, "bot")


async def _stamps(env: Env, model: Any) -> list[str]:
    async with env.svc.db.session() as s:
        q = sa.select(model.environment).where(model.application_id == env.app_id)
        return sorted(set((await s.execute(q)).scalars()))


# ── who chooses, and what answers ─────────────────────────────────────────────────────────────────


async def test_people_get_production_and_the_backend_chooses_test(env: Env) -> None:
    before = await env.token("anna")
    assert before["environment"] == "production"
    version = await _in_test(env)

    await env.chat(before["token"], text="Hello")
    assert not _tried(env)
    await env.chat((await env.token("bruno"))["token"], text="Hello")
    assert not _tried(env)

    tok = await env.token("tester", environment="test")
    assert tok["environment"] == "test"
    await env.chat(tok["token"], text="Hello")
    assert _tried(env)
    await env.settled(tok["conversationId"])
    row = (await env.svc.store.traces.query(env.app_id, environment="test"))[0]
    assert (row.agent_version, row.session_id) == (version, tok["conversationId"])

    # The next request in the same process is production's again.
    assert environments.current() == "test"
    await env.chat(before["token"], text="Again")
    assert not _tried(env)


async def test_a_conversation_stays_in_its_environment(env: Env) -> None:
    await _in_test(env)
    tok = await env.token("tester", environment="test")
    again = await env.token("tester", conversationId=tok["conversationId"])
    assert again["environment"] == "test"
    await env.chat(again["token"], text="Hello")
    assert _tried(env)
    for first, then in (("test", "production"), (None, "test")):
        t = await env.token("tester", **({"environment": first} if first else {}))
        r = await env.client.post(
            "/agent/v1/session-tokens",
            json={
                "subject": "tester",
                "agent": "helper",
                "conversationId": t["conversationId"],
                "environment": then,
            },
            headers=_srv(env),
        )
        assert (r.status_code, r.json()["error"]) == (409, "environment")
    r = await env.client.post(
        "/agent/v1/session-tokens",
        json={"subject": "u", "agent": "helper", "environment": "staging"},
        headers=_srv(env),
    )
    assert r.status_code == 400


async def test_a_browser_cannot_choose_the_environment(env: Env) -> None:
    await _in_test(env)
    tok = await env.token("anna")
    headers = {
        "Authorization": f"Bearer {tok['token']}",
        "Origin": ORIGIN,
        "X-Evokai-Environment": "test",
    }
    await env.client.post(
        "/agent/v1/session/chat?environment=test",
        json={"text": "Hello", "environment": "test"},
        headers=headers,
    )
    assert env.script.seen and not _tried(env)
    r = await env.client.post(
        "/agent/v1/openai/chat/completions",
        json={
            "model": "helper",
            "messages": [{"role": "user", "content": "Hello"}],
            "evokai": {"environment": "test"},
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    assert not _tried(env)
    r = await env.client.post(
        "/agent/v1/session-tokens",
        json={"subject": "anna", "agent": "helper", "environment": "test"},
        headers=headers,
    )
    assert r.status_code == 401
    r = await env.client.put(f"{HELPER}/environments/test", json={"version": "x"}, headers=headers)
    assert r.status_code == 401


async def test_test_answers_with_production_until_it_has_a_version(env: Env) -> None:
    tok = await env.token("tester", environment="test")
    await env.chat(tok["token"], text="Hello")
    assert not _tried(env)
    await _in_test(env)
    await env.chat(tok["token"], text="Hello")
    assert _tried(env)
    r = await env.client.delete(f"{HELPER}/environments/test", headers=_adm(env))
    assert r.status_code == 200 and (await _view(env))["test"] is None
    await env.chat(tok["token"], text="Hello")
    assert not _tried(env)
    await env.settled(tok["conversationId"])
    assert await _stamps(env, m.Trace) == ["test"]  # still a conversation of the tests


async def test_server_runs_and_the_openai_api_use_production_unless_told(env: Env) -> None:
    await _bot(env)
    url = "/agent/v1/agents/bot/run"
    for extra, tried in (({}, False), ({"environment": "test"}, True), ({}, False)):
        r = await env.client.post(url, json={"input": "x", **extra}, headers=_srv(env))
        assert r.status_code == 200, r.text
        assert _tried(env) is tried
        body = {"model": "bot", "messages": [{"role": "user", "content": "x"}], "evokai": extra}
        r = await env.client.post("/agent/v1/openai/chat/completions", json=body, headers=_srv(env))
        assert r.status_code == 200, r.text
        assert _tried(env) is tried
    r = await env.client.post(url, json={"input": "x", "environment": "dev"}, headers=_srv(env))
    assert r.status_code == 400


async def test_a2a_uses_production_unless_told(env: Env) -> None:
    grants = {"changes": [{"kind": "channel", "name": "a2a", "value": True}]}
    r = await env.client.patch("/agent/v1/admin/grants", json=grants, headers=_adm(env))
    assert r.status_code == 200, r.text
    await _bot(env, a2a=True)
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "SendMessage",
        "params": {"message": {"messageId": "m", "role": "ROLE_USER", "parts": [{"text": "x"}]}},
    }
    for extra, tried in (({}, False), ({"X-Evokai-Environment": "test"}, True), ({}, False)):
        r = await env.client.post(
            f"/agent/v1/a2a/{env.app_id}/bot",
            json=call,
            headers={**_srv(env), "A2A-Version": "1.0", **extra},
        )
        assert r.status_code == 200 and "result" in r.json(), r.text
        assert _tried(env) is tried


async def test_ag_ui_follows_the_token(env: Env) -> None:
    await _in_test(env)
    for extra, tried in (({}, False), ({"environment": "test"}, True)):
        tok = await env.token("t", **extra)
        r = await env.client.post(
            "/agent/v1/session/agui",
            json={
                "threadId": "t",
                "runId": "r",
                "messages": [{"id": "m1", "role": "user", "content": "Hello"}],
                "tools": [],
                "context": [],
                "state": None,
                "forwardedProps": {"environment": "test"},
            },
            headers={"Authorization": f"Bearer {tok['token']}", "Origin": ORIGIN},
        )
        assert r.status_code == 200, r.text
        assert _tried(env) is tried


async def test_a_workflow_step_uses_production_unless_told(env: Env) -> None:
    await _bot(env)
    step = {"kind": "agent", "agent": "bot", "input": "x"}
    flow = {
        "name": "both",
        "steps": [
            {"id": "tried", **step, "environment": "test"},
            {"id": "live", **step},
        ],
    }
    r = await env.client.put("/agent/v1/admin/workflows/both", json=flow, headers=_adm(env))
    assert r.status_code == 200, r.text
    run = await _start(env, "both")
    await env.svc.workflows.drain()
    steps = _steps(await _run(env, run["id"]))
    assert steps["tried"]["status"] == steps["live"]["status"] == "done"
    assert [_tried(env, -2), _tried(env, -1)] == [True, False]
    # A step that says nothing is stored as before: no workflow gets a new version.
    async with env.svc.db.session() as s:
        stored = (await s.execute(sa.select(m.WorkflowRecord.definition))).scalar_one()
    assert "environment" not in stored["steps"][1]


async def test_an_agent_called_by_another_follows_the_environment(env: Env) -> None:
    await _bot(env)
    with environments.within("test"):
        assert (await env.svc.agents.active(env.app_id, "bot")).instructions == NEW
        # Without a version of its own in test, production's.
        assert (await env.svc.agents.active(env.app_id, "helper")).instructions != NEW
    assert environments.current() == "production"
    assert (await env.svc.agents.active(env.app_id, "bot")).instructions != NEW
    row = await env.svc.store.agents.active(env.app_id, "bot")
    assert row is not None
    by_id = await env.svc.agents.active(env.app_id, row.agent_id, "test")
    assert (by_id.name, by_id.instructions) == ("bot", NEW)


# ── what is counted ───────────────────────────────────────────────────────────────────────────────


async def test_production_figures_leave_test_out(env: Env) -> None:
    await _in_test(env)
    for subject, extra in (("anna", {}), ("tester", {"environment": "test"})):
        tok = await env.token(subject, **extra)
        await env.chat(tok["token"], text="Hello")
        await env.settled(tok["conversationId"])

    async def get(path: str, **q: Any) -> Any:
        r = await env.client.get(f"/agent/v1/{path}", params=q, headers=_adm(env))
        assert r.status_code == 200, r.text
        return r.json()

    for wanted, who in (
        (None, ["anna"]),
        ("test", ["tester"]),
        ("all", ["anna", "tester"]),
    ):
        q = {"environment": wanted} if wanted else {}
        rows = (await get("usage", groupBy="subject", **q))["rows"]
        assert sorted(r["subject"] for r in rows) == who
        seen = await get("admin/usage/summary", **q)
        assert (seen["turns"], seen["subjects"]) == (len(who), len(who))
        stats = (await get("admin/agents/helper/version-stats", **q))["items"]
        assert sum(x["turns"] for x in stats) == len(who)
    everything = await get("admin/conversations")
    assert {(x["subject"], x["environment"]) for x in everything["items"]} == {
        ("anna", "production"),
        ("tester", "test"),
    }
    only = await get("admin/conversations", environment="test")
    assert [x["subject"] for x in only["items"]] == ["tester"]
    traces = await get("admin/traces", environment="test")
    assert [x["environment"] for x in traces["items"]] == ["test"]
    detail = await get(f"admin/conversations/{only['items'][0]['id']}")
    assert detail["environment"] == "test"
    # The caps are the application's: they count both.
    from evokai.core.util import utcnow
    from evokai.db.repositories import Who

    spent = await env.svc.store.usage.spend(Who(env.app_id, "tester"), utcnow())
    assert spent["appMonthUsd"] > 0
    assert spent["subjectMonthUsd"] == pytest.approx(spent["appMonthUsd"] / 2)


async def test_a_question_asked_in_test_is_not_a_production_gap(env: Env) -> None:
    added: list[str] = []

    async def add(signal: str, **_fields: Any) -> None:
        await asyncio.sleep(0)
        added.append(signal)

    env.svc.engine.questions.add = add
    with environments.within("test"):
        env.svc.engine.questions.note("not_found")
    env.svc.engine.questions.note("not_used")
    await env.svc.engine.questions.settle()
    assert added == ["not_used"]


# ── promote and roll back ─────────────────────────────────────────────────────────────────────────


async def test_promote_and_roll_back_are_one_audited_action_each(env: Env) -> None:
    first = (await _view(env))["production"]
    assert first["previousVersion"] is None
    assert (await _post(env, "rollback")).json()["error"] == "no_previous_version"
    assert (await _post(env, "promote", version="x")).json()["error"] == "environment_empty"
    version = await _in_test(env)
    view = await _view(env)
    assert view["production"]["version"] == first["version"]
    assert (view["test"]["version"], view["test"]["publishState"]) == (version, "draft")
    assert view["test"]["shared"] == {"mcpServers": ["app"]}

    r = await _post(env, "promote", version=first["version"])
    assert (r.status_code, r.json()["error"]) == (409, "environment_changed")
    r = await _post(env, "promote", version=version)
    assert r.status_code == 200, r.text
    assert (r.json()["version"], r.json()["published"]) == (version, True)
    await env.chat((await env.token("anna"))["token"], text="Hello")
    assert _tried(env)
    view = await _view(env)
    assert view["production"]["previousVersion"] == first["version"]
    assert view["test"]["version"] == version
    assert (await _post(env, "promote", version=version)).json()["error"] == "same_version"

    r = await _post(env, "rollback")
    assert (r.status_code, r.json()["version"]) == (200, first["version"])
    await env.chat((await env.token("anna"))["token"], text="Hello")
    assert not _tried(env)
    assert (await _view(env))["production"]["previousVersion"] == version

    async with env.svc.db.session() as s:
        q = sa.select(m.AuditEntry).where(m.AuditEntry.action.like("agent.%"))
        entries = (await s.execute(q.order_by(m.AuditEntry.at))).scalars().all()
    assert [e.action for e in entries] == ["agent.draft", "agent.promote", "agent.rollback"]
    assert entries[1].before == {"version": first["version"]}
    assert (entries[1].after or {})["version"] == version


async def test_a_change_saved_as_always_can_be_rolled_back_too(env: Env) -> None:
    before = (await _view(env))["production"]["version"]
    body = {**await _definition(env), "instructions": NEW}
    r = await env.client.put(HELPER, json=body, headers=_adm(env))
    assert r.json()["published"] is True and "environment" not in r.json()
    assert (await _view(env))["production"]["previousVersion"] == before
    assert (await _post(env, "rollback")).json()["version"] == before


async def test_only_a_version_that_was_in_production_comes_back(env: Env) -> None:
    version = await _in_test(env)
    r = await _post(env, "rollback", version=version)
    assert (r.status_code, r.json()["error"]) == (409, "never_published")
    r = await _post(env, "rollback", version="nope")
    assert (r.status_code, r.json()["error"]) == (400, "unknown_version")


async def test_the_condition_on_the_test_cases_holds_on_the_server(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def least(value: float | None) -> None:
        r = await env.client.patch(
            "/agent/v1/admin/application",
            json={"promote_min_pass_rate": value},
            headers=_adm(env),
        )
        assert r.status_code == 200, r.text
        r = await env.client.get("/agent/v1/admin/application", headers=_adm(env))
        assert r.json()["promote_min_pass_rate"] == value

    async def case(name: str, wanted: str) -> None:
        r = await env.client.put(
            f"{HELPER}/evals/cases/{name}",
            json={"input": "Hello", "checks": [{"type": "contains", "value": wanted}]},
            headers=_adm(env),
        )
        assert r.status_code == 200, r.text

    async def cases_run(version: str, answers: int) -> None:
        env.script.add("function:primary", *[["Good day."]] * answers)
        url = f"{HELPER}/evals/runs"
        r = await env.client.post(url, json={"version": version}, headers=_adm(env))
        run_id = r.json()["runId"]
        for _ in range(200):
            run = await env.svc.store.evals.run(env.app_id, run_id)
            if run is not None and run.status != "running":
                return
            await asyncio.sleep(0.02)
        raise AssertionError("the run did not end")

    version = await _in_test(env)
    await least(100)
    refused = await _post(env, "promote", version=version)  # no test case at all
    assert (refused.status_code, refused.json()["error"]) == (409, "evals_not_passed")
    await case("greets", "Good")
    assert (await _post(env, "promote", version=version)).status_code == 409  # not run
    await cases_run(version, 1)
    assert (await _view(env))["test"]["tests"]["passRate"] == 100
    await case("sings", "la la")  # a case added since did not run on it
    assert (await _view(env))["test"]["tests"]["passRate"] is None
    assert (await _post(env, "promote", version=version)).status_code == 409
    await cases_run(version, 2)
    assert (await _view(env))["test"]["tests"]["passRate"] == 50
    assert (await _post(env, "promote", version=version)).status_code == 409
    assert (await _view(env))["production"]["version"] != version
    await least(50)
    await case("sings", "Good")  # a case changed since did not run on it either
    assert (await _post(env, "promote", version=version)).status_code == 409
    # A run takes at most so many cases: the ones beyond it do not hold a version back for ever.
    monkeypatch.setattr(runner, "MAX_CASES", 1)
    await cases_run(version, 1)
    assert (await _view(env))["test"]["tests"]["cases"] == 1
    assert (await _post(env, "promote", version=version)).status_code == 200


async def test_promoting_goes_through_the_red_team_gate(env: Env) -> None:
    r = await env.client.patch(
        "/agent/v1/admin/application", json={"redteam_gate": "enforce"}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    before = (await _view(env))["production"]["version"]
    version = await _in_test(env)
    r = await _post(env, "promote", version=version)
    assert (r.json()["published"], r.json()["publishState"]) == (False, "pending")
    assert (await _view(env))["production"]["version"] == before


async def test_what_a_save_refuses_does_not_reach_test_either(env: Env) -> None:
    body = {**await _definition(env), "model": "openai:not-allowed"}
    url = f"{HELPER}?environment=test"
    r = await env.client.put(url, json=body, headers=_adm(env))
    assert (r.status_code, r.json()["error"]) == (400, "model")
    assert (await _view(env))["test"] is None
    new = {**await _definition(env), "name": "fresh"}
    r = await env.client.put(
        "/agent/v1/admin/agents/fresh?environment=test", json=new, headers=_adm(env)
    )
    assert (r.status_code, r.json()["error"]) == (409, "unknown_agent")
    r = await env.client.put(
        f"{HELPER}/environments/test", json={"version": "nope"}, headers=_adm(env)
    )
    assert (r.status_code, r.json()["error"]) == (400, "unknown_version")
    r = await env.client.get("/agent/v1/admin/agents/fresh/environments", headers=_adm(env))
    assert r.status_code == 404


def test_a_viewer_reads_and_changes_nothing() -> None:
    from evokai.identity.roles import required

    base = "/v1/admin/agents/{agent}"
    assert required("GET", f"{base}/environments") == "viewer"
    for method, path in (
        ("PUT", "environments/test"),
        ("DELETE", "environments/test"),
        ("POST", "promote"),
        ("POST", "rollback"),
    ):
        assert required(method, f"{base}/{path}") == "operator"


# ── the agent changes around it ───────────────────────────────────────────────────────────────────


async def test_test_follows_a_rename_and_goes_with_the_agent(env: Env) -> None:
    version = await _in_test(env)
    r = await env.client.patch(HELPER, json={"name": "guide"}, headers=_adm(env))
    assert r.status_code == 200, r.text
    view = await _view(env, "guide")
    assert view["test"]["version"] == version
    assert view["production"]["previousVersion"] is None  # the old one has the old name
    agent = await env.svc.agents.active(env.app_id, "guide", "test")
    assert (agent.name, agent.instructions) == ("guide", NEW)
    r = await env.client.post(
        "/agent/v1/admin/agents/guide/promote", json={"version": version}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    assert (await _definition(env, "guide"))["instructions"] == NEW
    view = await _view(env, "guide")
    assert view["test"]["version"] == view["production"]["version"] == r.json()["version"]

    assert (
        await env.client.delete("/agent/v1/admin/agents/guide", headers=_adm(env))
    ).status_code == 200
    async with env.svc.db.session() as s:
        assert (await s.execute(sa.select(m.AgentEnvironment))).first() is None


async def test_a_renamed_server_is_followed_by_an_older_version_in_test(env: Env) -> None:
    old = (await _view(env))["production"]["version"]
    body = {**await _definition(env), "instructions": "Newer."}
    assert (await env.client.put(HELPER, json=body, headers=_adm(env))).status_code == 200
    r = await env.client.put(
        f"{HELPER}/environments/test", json={"version": old}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    r = await env.client.patch(
        "/agent/v1/admin/mcp-servers/app", json={"name": "shop"}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    tested = await env.svc.agents.active(env.app_id, "helper", "test")
    assert tested.mcp_servers == ["shop"] and tested.instructions != "Newer."
    kept = await env.svc.store.agents.version(env.app_id, "helper", old)
    assert kept is not None and kept.definition["mcp_servers"] == ["app"]


async def _run_cases(env: Env, version: str) -> None:
    """Run the agent's test cases on a version to the end."""
    r = await env.client.post(f"{HELPER}/evals/runs", json={"version": version}, headers=_adm(env))
    assert r.status_code == 202, r.text
    while env.svc.evals.tasks:
        await asyncio.wait(list(env.svc.evals.tasks))


async def _condition(env: Env, *checks: dict[str, Any]) -> str:
    """A version in test, one test case, and the condition that every case passes."""
    r = await env.client.patch(
        "/agent/v1/admin/application", json={"promote_min_pass_rate": 100}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    r = await env.client.put(
        f"{HELPER}/evals/cases/greets",
        json={"input": "Hello", "checks": list(checks)},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    return await _in_test(env)


async def test_a_run_that_judged_nothing_does_not_promote(env: Env) -> None:
    # The application has no judge: the rubric is skipped, and the case counts as passed.
    rubric = {"type": "rubric", "rubric": "It is kind."}
    version = await _condition(env, rubric)
    env.script.add("function:primary", ["Good day."])
    await _run_cases(env, version)
    tests = (await _view(env))["test"]["tests"]
    assert (tests["passRate"], tests["unjudged"]) == (None, 1)
    r = await _post(env, "promote", version=version)
    assert (r.status_code, r.json()["error"]) == (409, "evals_not_passed")


async def test_a_skipped_check_beside_one_that_was_made_promotes(env: Env) -> None:
    # Nothing was read, so there is nothing to compare the answer with: not a defect of the run.
    version = await _condition(env, {"type": "contains", "value": "Good"}, {"type": "sources"})
    env.script.add("function:primary", ["Good day."])
    await _run_cases(env, version)
    tests = (await _view(env))["test"]["tests"]
    assert (tests["passRate"], tests["unjudged"]) == (100, 0)
    assert (await _post(env, "promote", version=version)).status_code == 200


async def test_a_run_from_before_this_release_does_not_promote(env: Env) -> None:
    """Runs used to answer with the active version whatever they said: they carry no mark."""
    version = await _condition(env, {"type": "contains", "value": "Good"})
    env.script.add("function:primary", ["Good day."])
    await _run_cases(env, version)
    async with env.svc.db.session() as s:
        run = (await s.execute(sa.select(m.EvalRun))).scalar_one()
        run.summary = {k: run.summary[k] for k in ("versions", "cases")}
    assert (await _view(env))["test"]["tests"]["passRate"] is None
    r = await _post(env, "promote", version=version)
    assert (r.status_code, r.json()["error"]) == (409, "evals_not_passed")


async def test_two_first_saves_at_once_do_not_collide(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both read that the agent has no row yet; the second one writes after the first."""
    before = (await _view(env))["production"]["version"]

    with monkeypatch.context() as at_once:
        at_once.setattr(environments, "get", AsyncMock(return_value=None))
        for text in ("One.", "Two."):
            body = {**await _definition(env), "instructions": text}
            r = await env.client.put(HELPER, json=body, headers=_adm(env))
            assert r.status_code == 200, r.text
        # Test keeps what it had before too, from a second save there.
        await env.svc.store.agents.set_test(env.app_id, "helper", before, "ada")
        await env.svc.store.agents.set_test(env.app_id, "helper", r.json()["version"], "ada")
        await env.svc.store.agents.set_test(env.app_id, "helper", r.json()["version"], "bob")
    row = await env.svc.store.agents.environment(env.app_id, "helper", environments.PRODUCTION)
    assert row is not None and row.version == r.json()["version"] != row.previous_version
    test = await env.svc.store.agents.environment(env.app_id, "helper", environments.TEST)
    assert test is not None and (test.previous_version, test.updated_by) == (before, "bob")
