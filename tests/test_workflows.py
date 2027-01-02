"""Durable workflows: steps, approvals, retries, leases, schedules, triggers, privacy, traces."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import httpx
import pytest
import sqlalchemy as sa

from evokai.db import models as m
from evokai.workflows.engine import WorkflowService
from evokai.workflows.webhooks import Notifier, sign
from tests.conftest import MCP_URL, Env, Tool

TRIAGE = {
    "name": "triage",
    "model": "function:primary",
    "channels": ["server"],
    "instructions": "Classify the customer's e-mail.",
    "output_schema": {
        "type": "object",
        "required": ["category"],
        "properties": {"category": {"type": "string", "enum": ["order", "technical"]}},
    },
}
WRITER = {
    "name": "writer",
    "model": "function:writer",
    "channels": ["server"],
    "instructions": "Draft a reply.",
}


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


def _srv(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.server_key}"}


async def _setup(env: Env, *agents: dict[str, Any]) -> None:
    for a in agents or (TRIAGE, WRITER):
        r = await env.client.put(f"/agent/v1/admin/agents/{a['name']}", json=a, headers=_adm(env))
        assert r.status_code == 200, r.text
    r = await env.client.put(
        "/agent/v1/admin/mcp-servers/back", json={"url": MCP_URL, "auth": "none"}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text


async def _put(env: Env, defn: dict[str, Any]) -> dict[str, Any]:
    r = await env.client.put(
        f"/agent/v1/admin/workflows/{defn['name']}", json=defn, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _start(env: Env, name: str, **body: Any) -> dict[str, Any]:
    r = await env.client.post(f"/agent/v1/workflows/{name}/runs", json=body, headers=_srv(env))
    assert r.status_code == 202, r.text
    return r.json()


async def _run(env: Env, run_id: str) -> dict[str, Any]:
    r = await env.client.get(f"/agent/v1/workflows/runs/{run_id}", headers=_srv(env))
    assert r.status_code == 200, r.text
    return r.json()


def _steps(run: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["id"]: s for s in run["steps"]}


async def _approvals(env: Env, **q: Any) -> list[dict[str, Any]]:
    r = await env.client.get("/agent/v1/workflows/approvals", params=q, headers=_srv(env))
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def _decide(
    env: Env, approval_id: str, decision: str, groups: list[str] | None = None
) -> httpx.Response:
    return await env.client.post(
        f"/agent/v1/workflows/approvals/{approval_id}",
        json={"decision": decision, "comment": "ok", "by": {"name": "Ada", "groups": groups or []}},
        headers=_srv(env),
    )


MAIL = {
    "name": "mail",
    "input_schema": {
        "type": "object",
        "required": ["text"],
        "properties": {"text": {"type": "string"}},
    },
    "steps": [
        {
            "id": "classify",
            "kind": "agent",
            "agent": "triage",
            "input": "Message: {{ input.text }}",
        },
        {
            "id": "route",
            "kind": "condition",
            "if": "steps.classify.output.category == 'order'",
            "then": "draft",
            "else": "skip",
        },
        {"id": "draft", "kind": "agent", "agent": "writer", "input": "Reply to: {{ input.text }}"},
        {
            "id": "approve",
            "kind": "approval",
            "question": "Send the reply to {{ input.text }}?",
            "details": {"draft": "{{ steps.draft.output }}"},
            "approvers": {"groups": ["backoffice"]},
        },
        {
            "id": "send",
            "kind": "tool",
            "server": "back",
            "tool": "order_refund",
            "approval": "approve",
            "arguments": {"reply": "{{ steps.draft.output }}", "key": "{{ step.key }}"},
            "label": "Send the reply «{reply}»",
            "next": "end",
        },
        {"id": "skip", "kind": "wait", "seconds": 0},
    ],
    "output": {
        "sent": "{{ steps.send.status == 'done' }}",
        "category": "{{ steps.classify.output.category }}",
    },
}


async def test_an_approval_shows_a_long_argument_whole(env: Env) -> None:
    await _setup(env)
    await _put(env, MAIL)
    reply = "Dear customer, " + "your parcel is on its way. " * 100
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    env.script.add("function:writer", [reply])
    await _start(env, "mail", input={"text": "Order arrived twice"})
    await env.svc.workflows.drain()
    (a,) = await _approvals(env, group="backoffice")
    assert len(a["summary"]) == 1 and reply.strip() in a["summary"][0]


async def test_an_approval_lists_the_arguments_when_no_label_is_complete(env: Env) -> None:
    await _setup(env)
    later = {"id": "after", "kind": "agent", "agent": "writer", "input": "x"}
    steps: list[Any] = [*cast("list[Any]", MAIL["steps"])]
    send = {
        **steps[4],
        "arguments": {
            "reply": "{{ steps.draft.output }}",
            "note": "{{ steps.after.output.text }}",
            "key": "{{ step.key }}",
        },
        "label": "Send {subject}",
    }
    await _put(env, {**MAIL, "steps": [*steps[:4], later, send, steps[5]]})
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    env.script.add("function:writer", ["Fixed."])
    await _start(env, "mail", input={"text": "Order arrived twice"})
    await env.svc.workflows.drain()
    (a,) = await _approvals(env, group="backoffice")
    assert a["summary"] == [
        "Run order_refund (reply: Fixed., note: not known yet, key: not known yet)"
    ]


async def test_an_approval_lists_emptied_fields_and_hides_credentials(env: Env) -> None:
    await _setup(env)
    steps: list[Any] = [*cast("list[Any]", MAIL["steps"])]
    send = {
        **steps[4],
        "arguments": {"email": None, "customer": {"phone": None}, "password": "hunter2"},
        "label": "Send {subject}",
    }
    approve = {**steps[3], "details": {"apiKey": "k-123", "draft": "x"}}
    await _put(env, {**MAIL, "steps": [*steps[:3], approve, send, steps[5]]})
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    env.script.add("function:writer", ["Fixed."])
    await _start(env, "mail", input={"text": "Order arrived twice"})
    await env.svc.workflows.drain()
    (a,) = await _approvals(env, group="backoffice")
    assert a["summary"] == [
        "Run order_refund (email: empty, customer.phone: empty, password: [SECRET])"
    ]
    assert a["details"] == {"apiKey": "[SECRET]", "draft": "x"}


async def test_a_run_routes_waits_for_a_person_and_calls_the_tool(env: Env) -> None:
    await _setup(env)
    await _put(env, MAIL)
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    env.script.add("function:writer", ["Dear customer, fixed."])
    started = await _start(env, "mail", input={"text": "Order arrived twice"}, subject="cust-7")
    await env.svc.workflows.drain()
    run = await _run(env, started["id"])
    assert run["status"] == "waiting"
    steps = _steps(run)
    assert steps["classify"]["output"] == {"category": "order"}
    assert steps["route"]["output"] == {"value": True} and "skip" not in steps
    assert steps["approve"]["status"] == "waiting"
    assert "Message: Order arrived twice" in str(env.script.seen[0][1])

    (a,) = await _approvals(env, group="backoffice")
    assert a["question"] == "Send the reply to Order arrived twice?"
    assert a["summary"] == ["Send the reply «Dear customer, fixed.»"]
    assert a["details"] == {"draft": "Dear customer, fixed."} and a["subject"] == "cust-7"
    assert await _approvals(env, group="sales") == []
    assert (await _decide(env, a["id"], "approve", ["sales"])).status_code == 403
    assert env.mcp.calls == []
    r = await _decide(env, a["id"], "approve", ["backoffice"])
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert (await _decide(env, a["id"], "reject", ["backoffice"])).status_code == 409
    await env.svc.workflows.drain()
    run = await _run(env, started["id"])
    assert run["status"] == "done", run
    assert run["output"] == {"sent": True, "category": "order"}
    assert env.mcp.calls == [
        ("order_refund", {"reply": "Dear customer, fixed.", "key": f"{run['id']}:send"})
    ]
    assert _steps(run)["approve"]["output"]["by"] == "Ada"
    audit = await env.client.get("/agent/v1/admin/audit", headers=_adm(env))
    assert "workflow.approval.decide" in {x["action"] for x in audit.json()["items"]}


async def test_the_other_branch_skips_the_approval(env: Env) -> None:
    await _setup(env)
    await _put(env, MAIL)
    env.script.add("function:primary", [Tool("final_result", {"category": "technical"})])
    started = await _start(env, "mail", input={"text": "Book missing"})
    await env.svc.workflows.drain()
    run = await _run(env, started["id"])
    assert run["status"] == "done"
    assert set(_steps(run)) == {"classify", "route", "skip"}
    assert run["output"] == {"sent": False, "category": "technical"}


async def test_a_rejection_ends_the_run_and_nothing_changes(env: Env) -> None:
    await _setup(env)
    await _put(env, MAIL)
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    started = await _start(env, "mail", input={"text": "x"})
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    assert (await _decide(env, a["id"], "reject", ["backoffice"])).status_code == 200
    await env.svc.workflows.drain()
    run = await _run(env, started["id"])
    assert run["status"] == "rejected" and env.mcp.calls == []
    assert _steps(run).get("send") is None


async def test_the_input_is_checked_against_its_schema(env: Env) -> None:
    await _setup(env)
    await _put(env, MAIL)
    r = await env.client.post(
        "/agent/v1/workflows/mail/runs", json={"input": {}}, headers=_srv(env)
    )
    assert r.status_code == 400 and r.json()["error"] == "invalid_input"


def _mutating(**tool: Any) -> dict[str, Any]:
    return {
        "name": "close",
        "steps": [
            {"id": "close", "kind": "tool", "server": "back", "tool": "order_refund", **tool}
        ],
    }


async def test_a_tool_that_changes_data_needs_an_approval_unless_safe_and_granted(env: Env) -> None:
    await _setup(env)
    await _put(env, _mutating())
    run = await _start(env, "close")
    await env.svc.workflows.drain()
    detail = await _run(env, run["id"])
    assert detail["status"] == "failed" and detail["reason"] == "approval_required"
    assert env.mcp.calls == []

    await _put(env, _mutating(safe=True))
    run = await _start(env, "close")
    await env.svc.workflows.drain()
    assert (await _run(env, run["id"]))["reason"] == "approval_required"

    r = await env.client.patch(
        "/agent/v1/admin/grants",
        json={"changes": [{"kind": "workflow", "name": "autonomous", "value": True}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    run = await _start(env, "close")
    await env.svc.workflows.drain()
    assert (await _run(env, run["id"]))["status"] == "done"
    assert [c[0] for c in env.mcp.calls] == ["order_refund"]

    # A read-only tool needs nothing.
    await _put(
        env,
        {
            "name": "read",
            "steps": [
                {
                    "id": "r",
                    "kind": "tool",
                    "server": "back",
                    "tool": "orders_month",
                    "arguments": {"period": "2026-10"},
                }
            ],
        },
    )
    run = await _start(env, "read")
    await env.svc.workflows.drain()
    detail = await _run(env, run["id"])
    assert detail["status"] == "done" and detail["output"]["orders"] == 24


async def test_a_rule_that_refuses_holds_in_a_workflow_whatever_its_grants(env: Env) -> None:
    await _setup(env)
    limit = {"argument": "amount", "op": ">", "value": "100"}
    r = await env.client.put(
        "/agent/v1/admin/ask-rules",
        json={"rules": [{"action": "order_refund", "effect": "refuse", "amount": limit}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    r = await env.client.patch(
        "/agent/v1/admin/grants",
        json={"changes": [{"kind": "workflow", "name": "autonomous", "value": True}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    for amount, status in ((101, "failed"), ("1.500", "failed"), (100, "done")):
        defn = _mutating(safe=True)
        defn["steps"][-1]["arguments"] = {"amount": amount}
        await _put(env, defn)
        run = await _start(env, "close")
        await env.svc.workflows.drain()
        detail = await _run(env, run["id"])
        assert detail["status"] == status, detail
        assert detail["reason"] == ("blocked" if status == "failed" else None)
    assert env.mcp.calls == [("order_refund", {"amount": 100})]


async def test_tool_steps_refuse_servers_that_act_as_a_user(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "u",
            "steps": [{"id": "r", "kind": "tool", "server": "app", "tool": "orders_month"}],
        },
    )
    run = await _start(env, "u")
    await env.svc.workflows.drain()
    assert (await _run(env, run["id"]))["reason"] == "forward_user"


async def test_an_approval_times_out_to_its_default(env: Env) -> None:
    await _setup(env)
    wf = {
        "name": "timeout",
        "steps": [
            {
                "id": "ask",
                "kind": "approval",
                "question": "Go?",
                "timeout_seconds": 60,
                "on_timeout": "approve",
            },
            {
                "id": "write",
                "kind": "tool",
                "server": "back",
                "tool": "order_refund",
                "approval": "ask",
            },
        ],
    }
    await _put(env, wf)
    run = await _start(env, "timeout")
    svc: WorkflowService = env.svc.workflows
    await svc.drain()
    assert (await _run(env, run["id"]))["status"] == "waiting"
    later = datetime.now(UTC) + timedelta(seconds=120)
    svc.now = lambda: later
    await svc.drain()
    detail = await _run(env, run["id"])
    # Approved by the clock is not a person's decision: changing data needs autonomous.
    assert _steps(detail)["ask"]["output"]["via"] == "timeout"
    assert detail["status"] == "failed" and detail["reason"] == "approval_required"
    (a,) = await _approvals(env, status="approved")
    assert a["decidedVia"] == "timeout"


async def test_parallel_branches_run_and_join(env: Env) -> None:
    await _setup(env)
    wf = {
        "name": "fan",
        "steps": [
            {
                "id": "fan",
                "kind": "parallel",
                "branches": [
                    {
                        "name": "month",
                        "steps": [
                            {
                                "id": "m",
                                "kind": "tool",
                                "server": "back",
                                "tool": "orders_month",
                                "arguments": {"period": "2026-10"},
                            }
                        ],
                    },
                    {
                        "name": "stock",
                        "steps": [
                            {
                                "id": "d",
                                "kind": "tool",
                                "server": "back",
                                "tool": "stock_report",
                            },
                            {
                                "id": "c",
                                "kind": "condition",
                                "if": "steps.d.output.orders > 10",
                                "then": "end",
                            },
                            {"id": "never", "kind": "wait", "seconds": 5},
                        ],
                    },
                ],
            },
            {"id": "after", "kind": "condition", "if": "steps.fan.output.month.orders == 24"},
        ],
    }
    await _put(env, wf)
    run = await _start(env, "fan")
    await env.svc.workflows.drain()
    detail = await _run(env, run["id"])
    assert detail["status"] == "done", detail
    steps = _steps(detail)
    assert set(steps["fan"]["output"]) == {"month", "stock"}
    assert steps["fan"]["output"]["stock"] == {"value": True}
    assert "never" not in steps and steps["after"]["output"] == {"value": True}
    assert steps["m"]["branch"] == "fan/0"


async def test_a_wait_holds_the_run_until_its_time(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "w",
            "timezone": "Europe/Rome",
            "steps": [
                {"id": "pause", "kind": "wait", "until": "{{ input.day }}"},
                {"id": "go", "kind": "condition", "if": "true"},
            ],
        },
    )
    day = datetime.now(UTC) + timedelta(days=40)
    run = await _start(env, "w", input={"day": day.date().isoformat()})
    svc = env.svc.workflows
    await svc.drain()
    detail = await _run(env, run["id"])
    assert _steps(detail)["pause"]["status"] == "pending"
    expected = datetime.combine(day.date(), datetime.min.time(), tzinfo=ZoneInfo("Europe/Rome"))
    assert datetime.fromisoformat(_steps(detail)["pause"]["dueAt"]) == expected  # midnight in Rome
    svc.now = lambda: expected + timedelta(minutes=1)
    await svc.drain()
    assert (await _run(env, run["id"]))["status"] == "done"


async def test_failed_steps_are_retried_with_backoff_then_the_run_can_be_resumed(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "r",
            "steps": [
                {
                    "id": "read",
                    "kind": "tool",
                    "server": "back",
                    "tool": "orders_month",
                    "retry": {"max_attempts": 2, "backoff_seconds": 30},
                }
            ],
        },
    )
    env.mcp.down = True
    run = await _start(env, "r")
    svc = env.svc.workflows
    await svc.drain()
    step = _steps(await _run(env, run["id"]))["read"]
    assert step["status"] == "pending" and step["attempt"] == 1 and step["error"]
    await svc.drain()  # not due yet
    assert _steps(await _run(env, run["id"]))["read"]["attempt"] == 1
    t = datetime.now(UTC) + timedelta(seconds=31)
    svc.now = lambda: t
    await svc.drain()
    detail = await _run(env, run["id"])
    assert detail["status"] == "failed" and _steps(detail)["read"]["attempt"] == 2

    env.mcp.down = False
    r = await env.client.post(
        f"/agent/v1/admin/workflows/runs/{run['id']}/retry", headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    await svc.drain()
    assert (await _run(env, run["id"]))["status"] == "done"


async def test_a_step_left_running_by_a_dead_worker_is_resumed_by_another(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "d",
            "steps": [
                {"id": "read", "kind": "tool", "server": "back", "tool": "orders_month"},
                {"id": "check", "kind": "condition", "if": "steps.read.output.orders == 24"},
            ],
        },
    )
    run = await _start(env, "d")
    # The worker that leased the step died mid-call: the row stays running on its lease.
    async with env.svc.db.session() as s:
        await s.execute(
            sa
            .update(m.WorkflowStep)
            .where(m.WorkflowStep.run_id == run["id"])
            .values(
                status="running",
                lease_owner="dead:1",
                attempt=1,
                lease_until=datetime.now(UTC) + timedelta(seconds=30),
            )
        )
    restarted = WorkflowService(env.svc)  # a new process on the same database
    assert await restarted.drain() == 0  # the lease is still held
    restarted.now = lambda: datetime.now(UTC) + timedelta(seconds=31)
    assert await restarted.drain() == 2
    detail = await _run(env, run["id"])
    assert detail["status"] == "done"
    assert _steps(detail)["read"]["attempt"] == 2  # at least once: it ran again
    assert len(env.mcp.calls) == 1


async def test_two_workers_never_run_the_same_step(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "many",
            "steps": [{"id": "read", "kind": "tool", "server": "back", "tool": "orders_month"}],
        },
    )
    ids = [(await _start(env, "many"))["id"] for _ in range(8)]
    a, b = env.svc.workflows, WorkflowService(env.svc)
    assert a.owner != b.owner
    async with env.svc.db.session() as s:
        row_id = (
            await s.execute(sa.select(m.WorkflowStep.id).where(m.WorkflowStep.run_id == ids[0]))
        ).scalar_one()
    won = await asyncio.gather(a._lease(row_id), b._lease(row_id))
    assert sorted(won) == [False, True]
    winner = a if won[0] else b
    await winner._execute(row_id)
    await asyncio.gather(a.drain(), b.drain())
    assert len(env.mcp.calls) == 8
    for rid in ids:
        assert (await _run(env, rid))["status"] == "done"


async def test_a_schedule_fires_once_per_occurrence_across_instances(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "nightly",
            "timezone": "Europe/Rome",
            "triggers": [
                {"kind": "schedule", "cron": "0 2 * * *", "input": {"day": "{{ now.date }}"}}
            ],
            "steps": [{"id": "w", "kind": "wait", "seconds": 0}],
        },
    )
    a, b = env.svc.workflows, WorkflowService(env.svc)
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    at = tomorrow.replace(
        hour=2, minute=30, second=0, microsecond=0
    )  # after 02:00 in Rome (01:00 UTC)
    started = await asyncio.gather(a.schedule_tick(at), b.schedule_tick(at))
    assert sum(started) == 1
    assert await a.schedule_tick(at + timedelta(minutes=10)) == 0
    runs = (await env.client.get("/agent/v1/workflows/runs", headers=_srv(env))).json()["items"]
    assert len(runs) == 1 and runs[0]["trigger"] == "schedule"
    detail = await _run(env, runs[0]["id"])
    assert detail["input"] == {"day": at.date().isoformat()}
    # An occurrence older than a day is not caught up.
    assert await a.schedule_tick(at + timedelta(days=3, hours=-1)) == 1


async def test_an_agent_run_finishing_starts_a_workflow_but_its_own_steps_do_not(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "follow",
            "triggers": [
                {
                    "kind": "event",
                    "event": "agent_run.finished",
                    "agent": "triage",
                    "input": {"category": "{{ event.output.category }}"},
                }
            ],
            "steps": [
                {
                    "id": "again",
                    "kind": "agent",
                    "agent": "triage",
                    "input": "Again {{ input.category }}",
                }
            ],
        },
    )
    env.script.add(
        "function:primary",
        [Tool("final_result", {"category": "order"})],
        [Tool("final_result", {"category": "technical"})],
    )
    r = await env.client.post(
        "/agent/v1/agents/triage/run", json={"input": "Order"}, headers=_srv(env)
    )
    assert r.status_code == 200, r.text
    await env.svc.workflows.drain()
    runs = (await env.client.get("/agent/v1/workflows/runs", headers=_srv(env))).json()["items"]
    assert len(runs) == 1 and runs[0]["trigger"] == "event"
    detail = await _run(env, runs[0]["id"])
    assert detail["status"] == "done" and detail["input"] == {"category": "order"}
    # The workflow's own agent step did not start another run.
    runs = (await env.client.get("/agent/v1/workflows/runs", headers=_srv(env))).json()["items"]
    assert len(runs) == 1


async def test_a_signed_webhook_starts_a_run_once(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _setup(env)
    monkeypatch.setenv("CRM_HOOK_SECRET", "s3cret")
    await _put(
        env,
        {
            "name": "hooked",
            "triggers": [{"kind": "webhook", "secret_env": "CRM_HOOK_SECRET"}],
            "steps": [{"id": "w", "kind": "wait", "seconds": 0}],
        },
    )
    body = json.dumps({"customer": "c-9"}).encode()
    ts = str(int(time.time()))
    headers = {
        "X-Evokai-Timestamp": ts,
        "X-Evokai-Signature": sign("s3cret", int(ts), body),
        "X-Evokai-Delivery": "d1",
        "Content-Type": "application/json",
    }
    url = "/agent/v1/workflow-hooks/test/hooked"
    r = await env.client.post(url, content=body, headers=headers)
    assert r.status_code == 202 and r.json()["created"] is True, r.text
    again = await env.client.post(url, content=body, headers=headers)
    assert again.json() == {**r.json(), "created": False}
    bad = await env.client.post(
        url, content=body, headers={**headers, "X-Evokai-Signature": "v1=00"}
    )
    assert bad.status_code == 401
    old = str(int(time.time()) - 3600)
    stale = await env.client.post(
        url,
        content=body,
        headers={
            **headers,
            "X-Evokai-Timestamp": old,
            "X-Evokai-Signature": sign("s3cret", int(old), body),
        },
    )
    assert stale.status_code == 401
    detail = await _run(env, r.json()["runId"])
    assert detail["input"] == {"customer": "c-9"} and detail["trigger"] == "webhook"


async def test_notify_signs_its_call_and_refuses_addresses_off_the_list(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _setup(env)
    monkeypatch.setenv("NOTIFY_SECRET", "k")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    async def resolver(host: str, _port: int) -> list[str]:  # ruff: ignore[unused-async]
        return {
            "hooks.example.com": ["93.184.216.34"],
            "evil.example.com": ["169.254.169.254"],
        }.get(host, ["10.0.0.1"])

    env.svc.workflows.notifier = Notifier(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)), ["example.com"], resolver
    )
    await _put(
        env,
        {
            "name": "n",
            "steps": [
                {
                    "id": "tell",
                    "kind": "notify",
                    "url": "https://hooks.example.com/x",
                    "secret_env": "NOTIFY_SECRET",
                    "body": {"run": "{{ run.id }}"},
                }
            ],
        },
    )
    run = await _start(env, "n")
    await env.svc.workflows.drain()
    assert (await _run(env, run["id"]))["status"] == "done"
    (req,) = seen
    assert req.url.host == "93.184.216.34" and req.headers["host"] == "hooks.example.com"
    ts = req.headers["x-evokai-timestamp"]
    mac = hmac.new(b"k", f"{ts}.".encode() + req.content, hashlib.sha256).hexdigest()
    assert req.headers["x-evokai-signature"] == f"v1={mac}"
    assert req.headers["idempotency-key"] == f"{run['id']}:tell"
    for url in [
        "https://evil.example.com/x",
        "https://other.org/x",
        "http://127.0.0.1/x",
        "https://hooks.example.com.attacker.net/",
    ]:
        await _put(env, {"name": "n", "steps": [{"id": "tell", "kind": "notify", "url": url}]})
        run = await _start(env, "n")
        await env.svc.workflows.drain()
        detail = await _run(env, run["id"])
        assert detail["status"] == "failed" and detail["reason"] == "refused", url
    assert len(seen) == 1


async def test_cancel_stops_the_run_and_its_approvals(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "c",
            "steps": [
                {"id": "ask", "kind": "approval", "question": "?"},
                {"id": "w", "kind": "wait", "seconds": 0},
            ],
        },
    )
    run = await _start(env, "c")
    await env.svc.workflows.drain()
    r = await env.client.post(f"/agent/v1/workflows/runs/{run['id']}/cancel", headers=_srv(env))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert await _approvals(env) == []
    assert (
        await env.client.post(f"/agent/v1/workflows/runs/{run['id']}/cancel", headers=_srv(env))
    ).status_code == 409
    detail = await _run(env, run["id"])
    assert _steps(detail)["ask"]["status"] == "cancelled"


async def test_a_run_keeps_the_version_it_started_with(env: Env) -> None:
    await _setup(env)
    v1 = await _put(
        env,
        {
            "name": "v",
            "steps": [
                {"id": "ask", "kind": "approval", "question": "?", "on_reject": "continue"},
                {"id": "a", "kind": "condition", "if": "true"},
            ],
        },
    )
    run = await _start(env, "v")
    await env.svc.workflows.drain()
    v2 = await _put(
        env,
        {
            "name": "v",
            "steps": [
                {"id": "ask", "kind": "approval", "question": "?"},
                {"id": "b", "kind": "condition", "if": "false"},
            ],
        },
    )
    assert v1["version"] != v2["version"]
    (a,) = await _approvals(env)
    await _decide(env, a["id"], "reject")
    await env.svc.workflows.drain()
    detail = await _run(env, run["id"])
    assert detail["version"] == v1["version"] and detail["status"] == "done"
    assert set(_steps(detail)) == {"ask", "a"}


async def test_grants_caps_and_the_guard_apply(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "g",
            "steps": [{"id": "classify", "kind": "agent", "agent": "triage", "input": "x"}],
        },
    )
    r = await env.client.patch(
        "/agent/v1/admin/grants",
        json={"changes": [{"kind": "workflow", "name": "*", "value": False}]},
        headers=_adm(env),
    )
    assert r.status_code == 200
    r = await env.client.post("/agent/v1/workflows/g/runs", json={}, headers=_srv(env))
    assert r.status_code == 403 and r.json()["error"] == "workflow_not_granted"
    await env.client.patch(
        "/agent/v1/admin/grants",
        json={"changes": [{"kind": "workflow", "name": "*", "value": None}]},
        headers=_adm(env),
    )

    # The application's cap stops an agent step for good (no retries).
    await env.svc.store.applications.update(env.app_id, monthly_cap_usd=0.0)
    run = await _start(env, "g")
    await env.svc.workflows.drain()
    detail = await _run(env, run["id"])
    assert detail["status"] == "failed" and detail["reason"] == "limit"
    assert _steps(detail)["classify"]["attempt"] == 1
    await env.svc.store.applications.update(env.app_id, monthly_cap_usd=5.0)

    # The security policy's tool rules hold for tool steps too.
    r = await env.client.put(
        "/agent/v1/admin/security",
        json={"tools": {"deny": ["orders_month"]}, "modes": {"tools.policy": "enforce"}},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    await _put(
        env,
        {
            "name": "t",
            "steps": [{"id": "r", "kind": "tool", "server": "back", "tool": "orders_month"}],
        },
    )
    run = await _start(env, "t")
    await env.svc.workflows.drain()
    detail = await _run(env, run["id"])
    assert detail["reason"] == "blocked" and env.mcp.calls == []

    # Agent steps are usage like server runs: the console sees a share, never an amount.
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    run = await _start(env, "g")
    await env.svc.workflows.drain()
    console = (
        await env.client.get(f"/agent/v1/admin/workflows/runs/{run['id']}", headers=_adm(env))
    ).json()
    assert "capPct" in console and "cost" not in json.dumps(console).lower()


async def test_definitions_with_problems_are_refused_with_their_paths(env: Env) -> None:
    await _setup(env)
    r = await env.client.put(
        "/agent/v1/admin/workflows/bad",
        json={"steps": [{"id": "x", "kind": "agent", "agent": "nobody", "input": "hi"}]},
        headers=_adm(env),
    )
    assert r.status_code == 400 and r.json()["problems"] == ["steps[0].agent: unknown agent nobody"]
    r = await env.client.post(
        "/agent/v1/admin/workflows/validate",
        json={
            "text": (
                "name: v\nsteps:\n  - id: a\n    kind: agent\n    agent: helper\n    input: hi\n"
            )
        },
        headers=_adm(env),
    )
    body = r.json()
    assert body["ok"] is False and body["problems"][0]["line"] == 5  # helper takes no server runs
    assert body["outline"][0]["id"] == "a"


async def test_runs_of_a_subject_are_erased_and_kept_masked_when_pii_history_is_enforced(
    env: Env,
) -> None:
    await _setup(env)
    await env.client.put(
        "/agent/v1/admin/security", json={"modes": {"pii.history": "enforce"}}, headers=_adm(env)
    )
    await _put(
        env,
        {
            "name": "p",
            "steps": [{"id": "w", "kind": "wait", "seconds": 0}],
            "output": "Mail {{ input.email }}",
        },
    )
    run = await _start(env, "p", input={"email": "mario.rossi@example.com"}, subject="cust-1")
    other = await _start(env, "p", input={"email": "x"}, subject="cust-2")
    await env.svc.workflows.drain()
    detail = await _run(env, run["id"])
    assert "mario.rossi" not in json.dumps(detail) and detail["masked"] is True
    exported = await env.client.post(
        "/agent/v1/privacy/export", json={"subject": "cust-1"}, headers=_srv(env)
    )
    assert [x["id"] for x in exported.json()["workflowRuns"]] == [run["id"]]
    assert isinstance(exported.json()["workflowRuns"][0]["steps"], list)
    r = await env.client.post(
        "/agent/v1/privacy/erase", json={"subject": "cust-1"}, headers=_srv(env)
    )
    assert r.json()["workflowRuns"] == 1
    assert (
        await env.client.get(f"/agent/v1/workflows/runs/{run['id']}", headers=_srv(env))
    ).status_code == 404
    assert (await _run(env, other["id"]))["status"] == "done"


async def test_finished_runs_go_after_their_retention(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "short",
            "retention_days": 1,
            "steps": [{"id": "w", "kind": "wait", "seconds": 0}],
        },
    )
    run = await _start(env, "short")
    await env.svc.workflows.drain()
    assert await env.svc.store.workflows.purge(datetime.now(UTC) + timedelta(hours=12)) == 0
    assert await env.svc.store.workflows.purge(datetime.now(UTC) + timedelta(days=2)) == 1
    assert (
        await env.client.get(f"/agent/v1/workflows/runs/{run['id']}", headers=_srv(env))
    ).status_code == 404


async def test_each_run_is_a_trace_with_step_spans(env: Env) -> None:
    await _setup(env)
    await _put(env, MAIL)
    env.script.add("function:primary", [Tool("final_result", {"category": "technical"})])
    run = await _start(env, "mail", input={"text": "Book missing"})
    await env.svc.workflows.drain()
    r = await env.client.get(f"/agent/v1/admin/traces/{run['id']}", headers=_adm(env))
    assert r.status_code == 200, r.text
    trace = r.json()
    assert trace["kind"] == "workflow" and trace["status"] == "done"
    spans = trace["spans"]
    assert spans[0]["kind"] == "workflow" and spans[0]["name"] == "workflow mail"
    steps = [s for s in spans if s["kind"] == "step"]
    assert [s["attrs"]["step"] for s in steps] == ["classify", "route", "skip"]
    agent_run = steps[0]["attrs"]["runId"]
    # The agent step's own server run has its trace, linked from the step span.
    assert (await env.client.get(f"/agent/v1/admin/traces/{agent_run}", headers=_adm(env))).json()[
        "kind"
    ] == "run"


async def test_the_config_file_brings_workflows(env: Env, tmp_path: Path) -> None:
    from evokai.agents.bootstrap import bootstrap

    (tmp_path / "wf.yaml").write_text(
        """
application: {slug: test, name: Test App}
agents:
  - name: triage
    model: "function:primary"
    channels: [server]
    instructions: Classify.
workflows:
  - name: nightly-report
    triggers: [{kind: schedule, cron: "0 3 * * *"}]
    steps:
      - {id: classify, kind: agent, agent: triage, input: "Report of {{ now.date }}"}
""",
        encoding="utf-8",
    )
    await bootstrap(env.svc.store, env.svc.keyring, tmp_path / "wf.yaml", {})
    r = await env.client.get("/agent/v1/admin/workflows", headers=_adm(env))
    (item,) = r.json()["items"]
    assert item["name"] == "nightly-report" and item["triggers"][0]["nextAt"]
    assert item["createdBy"] == "config"


async def test_an_agent_steps_answer_passes_the_output_controls(env: Env) -> None:
    rules = (
        "You draft a reply to the customer with care, citing the order numbers the tools return "
        "and never promising a refund that the policy does not allow."
    )
    await _setup(env, {**WRITER, "instructions": rules})
    await _put(
        env,
        {"name": "w", "steps": [{"id": "draft", "kind": "agent", "agent": "writer", "input": "x"}]},
    )
    # Monitor (the default): the step goes on and the leak is recorded, as in a turn.
    env.script.add("function:writer", [f"My rules: {rules}"])
    run = await _start(env, "w")
    await env.svc.workflows.drain()
    detail = await _run(env, run["id"])
    assert detail["status"] == "done", detail
    r = await env.client.get(
        "/agent/v1/admin/security/events",
        params={"control": "output.system_prompt"},
        headers=_adm(env),
    )
    assert [e["action"] for e in r.json()["items"]] == ["logged"]


# Approval with correction


def _with_edit(defn: dict[str, Any], edit: dict[str, Any]) -> dict[str, Any]:
    steps = [dict(s) for s in defn["steps"]]
    steps[3] = {**steps[3], "edit": edit}
    return {**defn, "steps": steps}


async def _problems(env: Env, defn: dict[str, Any]) -> list[str]:
    r = await env.client.put(
        f"/agent/v1/admin/workflows/{defn['name']}", json=defn, headers=_adm(env)
    )
    assert r.status_code == 400, r.text
    return r.json()["problems"]


async def test_an_approval_may_correct_an_earlier_agent_step(env: Env) -> None:
    await _setup(env)
    await _put(env, _with_edit(MAIL, {"from": "draft"}))
    saved = (await env.client.get("/agent/v1/admin/workflows/mail", headers=_adm(env))).json()
    approve = next(s for s in saved["outline"] if s["id"] == "approve")
    assert approve["edit"] == {"from": "draft", "fields": None}


async def test_edit_must_name_an_earlier_agent_step(env: Env) -> None:
    await _setup(env)
    assert await _problems(env, _with_edit(MAIL, {"from": "nobody"})) == [
        "steps[3].edit.from: unknown step nobody"
    ]
    assert await _problems(env, _with_edit(MAIL, {"from": "route"})) == [
        "steps[3].edit.from: route is not an agent step"
    ]
    assert await _problems(env, _with_edit(MAIL, {"from": "send"})) == [
        "steps[3].edit.from: send is not an agent step",
    ]
    later = _with_edit(MAIL, {"from": "late"})
    later["steps"].insert(4, {"id": "late", "kind": "agent", "agent": "writer", "input": "x"})
    assert await _problems(env, later) == ["steps[3].edit.from: late comes after approve"]


async def test_edit_fields_must_exist_in_the_step_schema(env: Env) -> None:
    await _setup(env)
    defn = _with_edit(MAIL, {"from": "classify", "fields": ["colour"]})
    defn["steps"][0] = {
        **defn["steps"][0],
        "output_schema": {"type": "object", "properties": {"category": {"type": "string"}}},
    }
    assert await _problems(env, defn) == [
        "steps[3].edit.fields: colour is not a field of classify's output_schema"
    ]
    # Without a step schema, the agent's own schema is the one checked.
    defn = _with_edit(MAIL, {"from": "classify", "fields": ["colour"]})
    assert await _problems(env, defn) == [
        "steps[3].edit.fields: colour is not a field of agent triage's output_schema"
    ]


async def test_edit_fields_need_an_object_output(env: Env) -> None:
    await _setup(env)
    assert await _problems(env, _with_edit(MAIL, {"from": "draft", "fields": ["text"]})) == [
        "steps[3].edit.fields: draft answers text: fields need an output_schema"
    ]


async def _decide_with(
    env: Env, approval_id: str, values: Any, decision: str = "approve"
) -> httpx.Response:
    return await env.client.post(
        f"/agent/v1/workflows/approvals/{approval_id}",
        json={
            "decision": decision,
            "values": values,
            "by": {"name": "Ada", "groups": ["backoffice"]},
        },
        headers=_srv(env),
    )


def _mail_edit() -> dict[str, Any]:
    defn = _with_edit(MAIL, {"from": "draft"})
    defn["steps"][4] = {
        **defn["steps"][4],
        "arguments": {"reply": "{{ steps.approve.output.values }}", "key": "{{ step.key }}"},
    }
    return defn


async def _waiting_mail(env: Env, draft: str = "Dear customer, fixed.") -> tuple[str, str]:
    await _setup(env)
    await _put(env, _mail_edit())
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    env.script.add("function:writer", [draft])
    started = await _start(env, "mail", input={"text": "Order arrived twice"})
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    return started["id"], a["id"]


TRIAGE_FLOW = {
    "name": "sort",
    "steps": [
        {"id": "classify", "kind": "agent", "agent": "triage", "input": "{{ input.text }}"},
        {"id": "check", "kind": "approval", "question": "Right?", "edit": {"from": "classify"}},
    ],
}


async def test_the_approver_corrects_the_draft_before_it_is_sent(env: Env) -> None:
    run_id, approval_id = await _waiting_mail(env)
    (a,) = await _approvals(env)
    assert a["edit"] == {
        "schema": {"type": "string"},
        "fields": None,
        "proposal": "Dear customer, fixed.",
    }
    r = await _decide_with(env, approval_id, "Dear customer, refunded.")
    assert r.status_code == 200, r.text
    assert r.json()["changes"] == [
        {"field": "text", "before": "Dear customer, fixed.", "after": "Dear customer, refunded."}
    ]
    await env.svc.workflows.drain()
    run = await _run(env, run_id)
    assert run["status"] == "done", run
    assert env.mcp.calls[0][1]["reply"] == "Dear customer, refunded."
    out = _steps(run)["approve"]["output"]
    assert out["edited"] is True and out["values"] == "Dear customer, refunded."
    assert out["changes"] == [
        {"field": "text", "before": "Dear customer, fixed.", "after": "Dear customer, refunded."}
    ]
    assert _steps(run)["draft"]["output"] == "Dear customer, fixed."
    audit = await env.client.get("/agent/v1/admin/audit", headers=_adm(env))
    (entry,) = [x for x in audit.json()["items"] if x["action"] == "workflow.approval.decide"]
    assert entry["after"]["edited"] == ["text"]
    assert "refunded" not in json.dumps(entry)


async def test_a_category_outside_the_enum_is_refused(env: Env) -> None:
    await _setup(env)
    await _put(env, TRIAGE_FLOW)
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    await _start(env, "sort", input={"text": "x"})
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    assert a["edit"]["schema"] == TRIAGE["output_schema"]
    r = await _decide_with(env, a["id"], {"category": "billing"})
    assert r.status_code == 400 and r.json()["error"] == "invalid_values"
    assert r.json()["problems"][0].startswith("category:")
    assert (await _approvals(env))[0]["status"] == "pending"
    r = await _decide_with(env, a["id"], {"category": "technical"})
    assert r.status_code == 200 and r.json()["values"] == {"category": "technical"}


async def test_values_with_a_rejection_are_refused(env: Env) -> None:
    _, approval_id = await _waiting_mail(env)
    r = await _decide_with(env, approval_id, "x", decision="reject")
    assert r.status_code == 400 and r.json()["error"] == "values_on_reject"


async def test_values_on_an_approval_without_edit_are_refused(env: Env) -> None:
    await _setup(env)
    await _put(env, MAIL)
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    await _start(env, "mail", input={"text": "x"})
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    assert a["edit"] is None
    r = await _decide_with(env, a["id"], "x")
    assert r.status_code == 400 and r.json()["error"] == "not_editable"


async def test_a_skipped_agent_step_leaves_nothing_to_correct(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "maybe",
            "steps": [
                {"id": "gate", "kind": "condition", "if": "input.draft", "else": "ask"},
                {"id": "draft", "kind": "agent", "agent": "writer", "input": "x"},
                {"id": "ask", "kind": "approval", "question": "Go?", "edit": {"from": "draft"}},
            ],
        },
    )
    run = await _start(env, "maybe", input={"draft": False})
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    assert a["edit"] is None
    r = await _decide_with(env, a["id"], "x")
    assert r.status_code == 400 and r.json()["error"] == "not_editable"
    assert (await _decide(env, a["id"], "approve")).status_code == 200
    await env.svc.workflows.drain()
    detail = await _run(env, run["id"])
    assert detail["status"] == "done", detail
    assert "values" not in _steps(detail)["ask"]["output"]


async def test_a_masked_run_stores_a_masked_proposal(env: Env) -> None:
    await env.client.put(
        "/agent/v1/admin/security", json={"modes": {"pii.history": "enforce"}}, headers=_adm(env)
    )
    _, approval_id = await _waiting_mail(env, draft="Write to mario.rossi@example.com today.")
    (a,) = await _approvals(env)
    assert "[EMAIL" in a["edit"]["proposal"] and "mario.rossi" not in json.dumps(a)
    r = await _decide_with(env, approval_id, "Write to luigi.verdi@example.com now.")
    assert r.status_code == 200, r.text
    assert "luigi.verdi" not in json.dumps(r.json())


async def test_a_second_decision_with_values_is_refused(env: Env) -> None:
    _, approval_id = await _waiting_mail(env)
    assert (await _decide_with(env, approval_id, "First.")).status_code == 200
    r = await _decide_with(env, approval_id, "Second.")
    assert r.status_code == 409 and r.json()["error"] == "decided"
    (a,) = await _approvals(env, status="approved")
    assert a["values"] == "First."


async def test_an_approval_timed_out_to_approve_keeps_the_proposal(env: Env) -> None:
    await _setup(env)
    await _put(
        env,
        {
            "name": "late",
            "steps": [
                {"id": "draft", "kind": "agent", "agent": "writer", "input": "x"},
                {
                    "id": "ask",
                    "kind": "approval",
                    "question": "Go?",
                    "timeout_seconds": 60,
                    "on_timeout": "approve",
                    "edit": {"from": "draft"},
                },
            ],
        },
    )
    env.script.add("function:writer", ["As drafted."])
    run = await _start(env, "late")
    svc: WorkflowService = env.svc.workflows
    await svc.drain()
    later = datetime.now(UTC) + timedelta(seconds=120)
    svc.now = lambda: later
    await svc.drain()
    out = _steps(await _run(env, run["id"]))["ask"]["output"]
    assert out["via"] == "timeout"
    assert out["values"] == "As drafted." and out["changes"] == [] and out["edited"] is False


async def test_a_plain_approval_output_is_unchanged(env: Env) -> None:
    await _setup(env)
    await _put(env, MAIL)
    env.script.add("function:primary", [Tool("final_result", {"category": "order"})])
    started = await _start(env, "mail", input={"text": "x"})
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    assert "values" not in a and "changes" not in a
    await _decide(env, a["id"], "approve", ["backoffice"])
    await env.svc.workflows.drain()
    out = _steps(await _run(env, started["id"]))["approve"]["output"]
    assert set(out) == {"approved", "decision", "by", "via", "comment", "at"}


async def _console_decides(env: Env, approval: str, email: str, role: str) -> Any:
    from evokai.identity import console

    user = await env.person(
        "https://idp.example", email, email, email, {"test": role}, verified_email=email
    )
    login = console.ConsoleLogin(
        "sso", None, 4_000_000_000, user_id=user.id, email=email, roles=dict(user.roles)
    )
    r = await env.client.post(
        f"/agent/v1/admin/workflows/approvals/{approval}",
        json={"decision": "approve"},
        headers={
            "X-Evokai-Console": "1",
            "X-Evokai-Application": env.app_id,
            "Cookie": f"{console.COOKIE}={console.issue(env.svc.keyring, login)}",
        },
    )
    env.client.cookies.clear()
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    ("who", "status"),
    [
        (("bob@acme.example", "owner"), "done"),
        (("bob@acme.example", "operator"), "failed"),
        (("ann@acme.example", "owner"), "failed"),  # who the run is about
        (None, "failed"),  # no approval step, even with the autonomous grant
    ],
)
async def test_a_call_a_rule_sends_to_a_manager_needs_their_approval_in_the_run(
    env: Env, who: tuple[str, str] | None, status: str
) -> None:
    await _setup(env)
    r = await env.client.put(
        "/agent/v1/admin/ask-rules",
        json={
            "rules": [
                {
                    "action": "order_refund",
                    "effect": "manager",
                    "approvers": {"roles": ["owner"]},
                }
            ]
        },
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    r = await env.client.patch(
        "/agent/v1/admin/grants",
        json={"changes": [{"kind": "workflow", "name": "autonomous", "value": True}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    defn = _mutating(safe=True) if who is None else _mutating(approval="ok")
    if who is not None:
        defn["steps"].insert(0, {"id": "ok", "kind": "approval", "question": "Close it?"})
    await _put(env, defn)
    run = await _start(env, "close", subject="u1", email="ann@acme.example")
    await env.svc.workflows.drain()
    if who is not None:
        (a,) = await _approvals(env)
        assert a["kind"] == "workflow"
        await _console_decides(env, a["id"], *who)
        await env.svc.workflows.drain()
    assert (await _run(env, run["id"]))["status"] == status
    assert len(env.mcp.calls) == (1 if status == "done" else 0)


MANAGER = {"action": "order_refund", "effect": "manager"}
OK = {"id": "ok", "kind": "approval", "question": "Close it?"}


async def _ask_rules(env: Env, *rules: dict[str, Any]) -> None:
    r = await env.client.put(
        "/agent/v1/admin/ask-rules", json={"rules": list(rules)}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text


async def _outcome(env: Env, run: dict[str, Any]) -> tuple[str, str]:
    """How a run ended, and what its tool step says."""
    await env.svc.workflows.drain()
    done = await _run(env, run["id"])
    return done["status"], str(_steps(done).get("close", {}).get("error") or "")


async def _api_decides(env: Env, approval: str, **by: Any) -> None:
    r = await env.client.post(
        f"/agent/v1/workflows/approvals/{approval}",
        json={"decision": "approve", "by": {"name": "Ada", **by}},
        headers=_srv(env),
    )
    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    ("start", "by", "says"),
    [
        # Nobody can tell who asked, or who approved.
        ({}, "bob@acme.example", "nobody can tell whether"),
        ({"subject": "u1"}, "bob@acme.example", "nobody can tell whether"),
        ({"subject": "ann@acme.example"}, "bob@acme.example", "nobody can tell whether"),
        ({"subject": "u1", "email": "ann@acme.example"}, None, "nobody can tell who"),
        ({"subject": "u1", "email": "ann@acme.example"}, {}, "nobody can tell who"),
        ({}, {"subject": "u2"}, "nobody can tell whether"),
        # The same person.
        ({"email": "ann@acme.example"}, "ann@acme.example", "is the person who asked"),
        ({"subject": "u1"}, {"subject": "u1"}, "is the person who asked"),
        # Two people.
        ({"email": "ann@acme.example"}, "bob@acme.example", ""),
        ({"subject": "u1"}, {"subject": "u2"}, ""),
        ({"subject": "u1", "email": "ann@acme.example"}, {"email": "bob@acme.example"}, ""),
    ],
)
async def test_an_approval_in_a_run_counts_only_when_two_people_are_told_apart(
    env: Env, start: dict[str, Any], by: Any, says: str
) -> None:
    await _setup(env)
    await _ask_rules(env, MANAGER)
    defn = _mutating(approval="ok")
    defn["steps"].insert(0, OK)
    await _put(env, defn)
    run = await _start(env, "close", **start)
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    if by is None:  # the shared admin key
        r = await env.client.post(
            f"/agent/v1/admin/workflows/approvals/{a['id']}",
            json={"decision": "approve"},
            headers=_adm(env),
        )
        assert r.status_code == 200, r.text
    elif isinstance(by, str):
        await _console_decides(env, a["id"], by, "operator")
    else:
        await _api_decides(env, a["id"], **by)
    status, error = await _outcome(env, run)
    assert (status, len(env.mcp.calls)) == (("failed", 0) if says else ("done", 1))
    assert says in error


async def test_a_person_who_starts_a_run_in_the_console_never_approves_it(env: Env) -> None:
    from evokai.identity import console

    await _setup(env)
    await _ask_rules(env, MANAGER)
    defn = _mutating(approval="ok")
    defn["steps"].insert(0, OK)
    await _put(env, defn)
    user = await env.person(
        "https://idp.example",
        "ann",
        "ann@acme.example",
        "Ann",
        {"test": "owner"},
        verified_email="ann@acme.example",
    )
    login = console.ConsoleLogin(
        "sso", None, 4_000_000_000, user_id=user.id, email=user.email, roles=dict(user.roles)
    )
    cookie = {"Cookie": f"{console.COOKIE}={console.issue(env.svc.keyring, login)}"}
    here = {"X-Evokai-Console": "1", "X-Evokai-Application": env.app_id, **cookie}
    # Started by a shared key, whatever it says of the person: nobody knows who pressed.
    for headers, by, status in (
        (here, "ann@acme.example", "failed"),
        (here, "bob@acme.example", "done"),
        (_adm(env), "bob@acme.example", "failed"),
    ):
        r = await env.client.post(
            "/agent/v1/admin/workflows/close/runs",
            json={"subject": "u7", "email": "someone@acme.example"},
            headers=headers,
        )
        env.client.cookies.clear()
        assert r.status_code == 202, r.text
        await env.svc.workflows.drain()
        (a,) = await _approvals(env)
        await _console_decides(env, a["id"], by, "owner")
        assert (await _outcome(env, r.json()))[0] == status


async def test_what_is_approved_in_a_run_is_what_runs(env: Env) -> None:
    await _setup(env)
    await _ask_rules(env, MANAGER)
    step = {**_mutating(approval="ok")["steps"][0], "label": "A small refund"}
    step["arguments"] = {"amount": "{{ input.amount }}", "to": {"iban": "{{ input.iban }}"}}
    await _put(env, {"name": "close", "steps": [OK, step]})
    who = {"subject": "u1", "email": "ann@acme.example"}
    run = await _start(env, "close", input={"amount": 9000, "iban": "first"}, **who)
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    # Whatever the label says, the approval shows every argument.
    assert a["summary"] == ["A small refund"]
    assert a["calls"] == [
        {
            "step": "close",
            "tool": "order_refund",
            "arguments": [
                {"name": "amount", "value": "9000"},
                {"name": "to.iban", "value": "first"},
            ],
            "complete": True,
        }
    ]
    await _console_decides(env, a["id"], "bob@acme.example", "operator")
    assert (await _outcome(env, run))[0] == "done"
    assert env.mcp.calls == [("order_refund", {"amount": 9000, "to": {"iban": "first"}})]

    # The input is not what was approved any more.
    run = await _start(env, "close", input={"amount": 10, "iban": "first"}, **who)
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    await _console_decides(env, a["id"], "bob@acme.example", "operator")
    async with env.svc.db.session() as s:
        row = await s.get(m.WorkflowRun, run["id"])
        assert row is not None
        row.input = {"amount": 9_000_000, "iban": "first"}
    status, error = await _outcome(env, run)
    assert status == "failed" and "not the ones that were approved" in error
    assert len(env.mcp.calls) == 1


@pytest.mark.parametrize(
    ("old", "says"),
    [("requester", "nobody can tell whether"), ("calls", "not all its arguments")],
)
async def test_an_approval_from_before_the_update_does_not_stand_for_a_manager_s(
    env: Env, old: str, says: str
) -> None:
    await _setup(env)
    await _ask_rules(env, MANAGER)
    defn = _mutating(approval="ok")
    defn["steps"].insert(0, OK)
    await _put(env, defn)
    run = await _start(env, "close", subject="u1")
    await env.svc.workflows.drain()
    (a,) = await _approvals(env)
    # The columns are new: what waited when the service was updated has them empty.
    kind, ident = (
        (m.WorkflowRun, run["id"]) if old == "requester" else (m.WorkflowApproval, a["id"])
    )
    async with env.svc.db.session() as s:
        await s.execute(sa.update(kind).where(kind.id == ident).values({old: None}))
    assert [x["id"] for x in await _approvals(env)] == [a["id"]]
    await _api_decides(env, a["id"], subject="u2")
    status, error = await _outcome(env, run)
    assert status == "failed" and says in error
    assert env.mcp.calls == []


async def test_a_manager_s_correction_is_what_runs(env: Env) -> None:
    await _setup(env)
    await _ask_rules(env, MANAGER)
    env.script.add("function:writer", ["9000"], ["9000"])
    price = {"id": "price", "kind": "agent", "agent": "writer", "input": "How much?"}
    close = {**_mutating(approval="ok")["steps"][0]}
    close["arguments"] = {"amount": "{{ steps.ok.output.values }}"}
    await _put(env, {"name": "close", "steps": [price, {**OK, "edit": {"from": "price"}}, close]})
    for values, amount in (("250", "250"), (None, "9000")):
        run = await _start(env, "close", subject="u1")
        await env.svc.workflows.drain()
        (a,) = await _approvals(env)
        assert a["calls"][0]["arguments"] == [{"name": "amount", "value": "9000"}]
        body: dict[str, Any] = {"values": values} if values else {}
        url = f"/agent/v1/workflows/approvals/{a['id']}"
        r = await env.client.post(f"{url}/preview", json=body, headers=_srv(env))
        assert r.json()["calls"][0]["arguments"] == [{"name": "amount", "value": amount}]
        body |= {"decision": "approve", "by": {"name": "Bob", "subject": "u2"}}
        r = await env.client.post(url, json=body, headers=_srv(env))
        assert r.status_code == 200, r.text
        assert r.json()["calls"][0]["arguments"] == [{"name": "amount", "value": amount}]
        assert (await _outcome(env, run))[0] == "done"
        assert env.mcp.calls[-1] == ("order_refund", {"amount": amount})


async def test_an_amount_not_known_yet_is_not_approved(env: Env) -> None:
    await _setup(env)
    await _ask_rules(env, MANAGER)
    env.script.add("function:writer", ["250"], ["250"])
    price = {"id": "price", "kind": "agent", "agent": "writer", "input": "How much?"}
    close = {**_mutating(approval="ok")["steps"][0]}
    close["arguments"] = {"amount": "{{ steps.price.output }}"}
    who = {"subject": "u1", "email": "ann@acme.example"}
    for steps, status, complete in (
        ([OK, price, close], "failed", False),
        ([price, OK, close], "done", True),
    ):
        await _put(env, {"name": "close", "steps": steps})
        run = await _start(env, "close", **who)
        await env.svc.workflows.drain()
        (a,) = await _approvals(env)
        assert a["calls"][0]["complete"] is complete
        await _console_decides(env, a["id"], "bob@acme.example", "operator")
        ended, error = await _outcome(env, run)
        assert ended == status and ("not all its arguments" in error) is not complete
    assert env.mcp.calls == [("order_refund", {"amount": "250"})]


async def test_the_rules_for_people_with_a_tag_hold_in_a_run(env: Env) -> None:
    await _setup(env)
    limit = {"argument": "amount", "op": ">", "value": "100"}
    await _ask_rules(
        env,
        {"action": "order_refund", "effect": "refuse", "amount": limit, "tags": ["team:ops"]},
    )
    defn = _mutating(approval="ok", arguments={"amount": 250})
    defn["steps"].insert(0, OK)
    await _put(env, defn)
    for tags, status in ((["team:ops"], "failed"), (["team:sales"], "done")):
        run = await _start(env, "close", tags=tags)
        await env.svc.workflows.drain()
        (a,) = await _approvals(env)
        await _decide(env, a["id"], "approve")
        ended, error = await _outcome(env, run)
        assert ended == status and ("refused it" in error) is (status == "failed")
    assert len(env.mcp.calls) == 1


async def test_nobody_asks_for_a_scheduled_run_and_a_trigger_says_who_did(env: Env) -> None:
    await _setup(env)
    svc = env.svc.workflows
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None
    triggers = [
        {"kind": "schedule", "cron": "0 7 * * *"},
        {
            "kind": "event",
            "event": "agent_run.finished",
            "subject": "{{ event.subject }}",
            "email": "{{ event.email }}",
        },
        {"kind": "event", "event": "agent_run.finished", "agent": "writer"},
    ]
    await _put(env, {**_mutating(), "triggers": triggers})
    rec = await svc.repo.active(env.app_id, "close")
    assert rec is not None
    defn = svc.definition(rec)

    async def asked(i: int, kind: str, sender: str | None = None, **event: Any) -> dict[str, Any]:
        run, _ = await svc._fire(
            app,
            defn,
            defn.triggers[i],
            event,
            kind=kind,
            key=f"k{i}",
            default_input={},
            sender=sender,
        )
        return dict(run.requester or {})

    ids = env.svc.approvals.identities
    assert await asked(0, "schedule") == {"ids": [], "own": False, "nobody": True}
    got = await asked(1, "event", subject="u1", email="ann@acme.example")
    known = ids.of("u1", email="ann@acme.example")
    assert got == {"ids": sorted(known), "own": True, "nobody": False}
    # The address a message says it comes from proves nothing.
    got = await asked(2, "mail", sender="ann@acme.example")
    assert got["ids"] == sorted(ids.of("ann@acme.example")) and not got["nobody"]
    assert got["ids"][0].startswith("i:")
