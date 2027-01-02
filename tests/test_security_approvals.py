"""Who starts and decides a workflow from the console, and what they may read of it."""

from __future__ import annotations

from typing import Any

import pytest

from evokai.identity import provisioning
from evokai.workflows import engine
from tests.conftest import Env
from tests.test_security_console import CONSOLE, sign_in
from tests.test_workflows import MANAGER, _adm, _ask_rules, _mutating, _put, _run, _setup, _start

ASKS = {
    "name": "close",
    "steps": [
        {
            "id": "ok",
            "kind": "approval",
            "question": "Close the account of {{input.email}}?",
            "approvers": {"roles": ["owner"]},
        }
    ],
}
ADA = "ada.lovelace@example.com"


def here(env: Env) -> dict[str, str]:
    return {**CONSOLE, "X-Evokai-Application": env.app_id}


async def _waiting(env: Env) -> str:
    await _setup(env)
    await _put(env, ASKS)
    await _start(env, "close", input={"email": ADA})
    await env.svc.workflows.drain()
    (row,) = await env.svc.store.workflows.approvals(env.app_id, status="pending")
    return row.id


async def test_the_server_s_doors_decide_nothing_for_a_console_login(env: Env) -> None:
    approval = await _waiting(env)
    await sign_in(env, {"test": "operator"})
    r = await env.client.post(
        f"/agent/v1/workflows/approvals/{approval}",
        json={
            "decision": "approve",
            "by": {"id": "somebody", "name": "Bo", "email": "boss@example.com"},
        },
        headers=here(env),
    )
    assert (r.status_code, r.json()["error"]) == (403, "server_key"), r.text


@pytest.mark.parametrize("mode", ["none", "masked"])
async def test_who_may_not_decide_reads_what_the_application_shows(env: Env, mode: str) -> None:
    approval = await _waiting(env)
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None
    await env.svc.store.applications.update(
        env.app_id, defaults={**(app.defaults or {}), "tracing_content": mode}
    )
    doors = ("/agent/v1/admin/workflows/approvals", "/agent/v1/workflows/approvals")
    await sign_in(env, {"test": "operator"}, "olly")
    for door in doors:
        r = await env.client.get(door, headers=here(env))
        assert r.status_code == 200, r.text
        assert r.json()["items"] and ADA not in r.text, door
        r = await env.client.post(
            f"{door}/{approval}/preview", json={"values": None}, headers=here(env)
        )
        assert ADA not in r.text, door
    await sign_in(env, {"test": "owner"}, "olga")
    r = await env.client.get(doors[0], headers=here(env))
    assert ADA in r.text, "whoever decides reads what they decide"


async def test_a_console_person_who_starts_a_run_is_always_among_who_asked(env: Env) -> None:
    await _setup(env)
    await _ask_rules(env, MANAGER)
    await _put(env, _mutating())
    user = await sign_in(env, {"test": "operator"})
    r = await env.client.post(
        "/agent/v1/workflows/close/runs",
        json={"subject": "u7", "email": "someone.else@example.com"},
        headers=here(env),
    )
    assert r.status_code == 202, r.text
    run = await env.svc.store.workflows.run(env.app_id, r.json()["id"])
    assert run is not None and run.requester is not None
    them = await provisioning.console_ids(env.svc, user)
    assert them and them <= set(run.requester["ids"]) and run.requester["own"] is False


async def test_an_error_does_not_repeat_the_input(env: Env) -> None:
    await _setup(env)
    shape = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
    await _put(env, {**ASKS, "input_schema": shape})
    app = await env.svc.store.applications.get(env.app_id)
    run, _ = await env.svc.workflows.start_run(
        app, "close", input={"n": ADA}, trigger="email", strict=False
    )
    assert run.status == "failed" and run.error and "n: " in run.error
    assert ADA not in run.error and "type" in run.error


async def test_a_failed_step_s_error_is_masked_like_its_run(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _setup(env)
    r = await env.client.put(
        "/agent/v1/admin/security", json={"modes": {"pii.history": "enforce"}}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    await _put(env, {**_mutating(), "name": "close"})

    async def fails(*_a: Any, **_k: Any) -> Any:  # ruff: ignore[unused-async]
        raise engine.StepFailed(f"No customer {ADA} here.")

    monkeypatch.setattr(engine.WorkflowService, "_run_step", fails)
    run = await _start(env, "close", input={"email": ADA})
    await env.svc.workflows.drain()
    shown = str(await _run(env, run["id"]))
    assert "No customer" in shown and ADA not in shown
