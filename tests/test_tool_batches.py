"""Several tool calls in one model step (an agent's ``batch_tool_calls``).

Off by default, and then nothing changes. On: the model is told it may ask for calls that do not
depend on each other together; the read-only calls of one MCP server run at the same time, each
with the same checks as alone, in a fixed order; everything else runs one at a time, as before.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from pydantic_ai.messages import ModelRequest, ToolReturnPart

from evokai.agents.definitions import AgentDef
from evokai.db import models as m
from evokai.engine.batches import BATCH_RULE
from tests.conftest import Env, FakeMcp, Tool, make_env, system_text, types


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


async def _helper(env: Env, **update: Any) -> None:
    cur = (await env.client.get("/agent/v1/admin/agents", headers=_adm(env))).json()["items"]
    helper = next(a for a in cur if a["name"] == "helper")
    helper.pop("version")
    for key, value in update.items():
        if isinstance(value, dict) and isinstance(helper.get(key), dict):
            helper[key] = {**helper[key], **value}
        else:
            helper[key] = value
    r = await env.client.put("/agent/v1/admin/agents/helper", json=helper, headers=_adm(env))
    assert r.status_code == 200, r.text


async def _batches(env: Env, **update: Any) -> None:
    await _helper(env, batch_tool_calls=True, **update)


class SlowMcp:
    """The fake MCP server, with a delay per tool and a record of the calls in flight."""

    def __init__(self, mcp: FakeMcp, delays: dict[str, float] | None = None) -> None:
        self.mcp = mcp
        self.delays = delays or {}
        self.inflight = 0
        self.peak = 0
        self.log: list[tuple[str, str]] = []
        self.initialize = 0
        self.down: set[str] = set()
        """Tools whose calls the server answers with HTTP 503."""
        self.unannotated: set[str] = set()
        """Tools the server lists without annotations (they may write)."""

    async def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body.get("method") == "initialize":
            self.initialize += 1
        if body.get("method") == "tools/list" and self.unannotated:
            res = self.mcp.handler(request)
            payload = res.json()
            for t in payload["result"]["tools"]:
                if t["name"] in self.unannotated:
                    t.pop("annotations", None)
            return httpx.Response(200, json=payload)
        if body.get("method") != "tools/call":
            return self.mcp.handler(request)
        params = body["params"]
        name = params["name"]
        if name in self.down:
            await asyncio.sleep(0.01)
            return httpx.Response(503)
        tag = f"{name}:{json.dumps(params.get('arguments', {}), sort_keys=True)}"
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        self.log.append(("start", tag))
        try:
            await asyncio.sleep(self.delays.get(name, 0.05))
        finally:
            self.inflight -= 1
            self.log.append(("end", tag))
        return self.mcp.handler(request)


@contextlib.asynccontextmanager
async def _slow_env(
    tmp_path: Path, delays: dict[str, float] | None = None
) -> AsyncGenerator[tuple[Env, SlowMcp]]:
    mcp = FakeMcp()
    slow = SlowMcp(mcp, delays)
    http = httpx.AsyncClient(transport=httpx.MockTransport(slow.handler))
    async with make_env(tmp_path, http=http) as env:
        env.mcp = mcp
        yield env, slow


def _tools(events: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    return [(e["status"], e.get("id")) for e in events if e["type"] == "tool"]


async def _stored(env: Env, conversation: str) -> list[tuple[str, Any]]:
    async with env.svc.db.session() as s:
        rows = (
            await s.execute(
                sa
                .select(m.Message.role, m.Message.content)
                .where(m.Message.session_id == conversation)
                .order_by(m.Message.position)
            )
        ).all()
    return [(r.role, r.content) for r in rows]


async def _spans(env: Env, turn_id: str) -> list[dict[str, Any]]:
    r = await env.client.get(f"/agent/v1/admin/traces/{turn_id}", headers=_adm(env))
    assert r.status_code == 200, r.text
    return r.json()["spans"]


def _returns(messages: list[Any]) -> dict[str, str]:
    return {
        p.tool_call_id: str(p.content)
        for x in messages
        if isinstance(x, ModelRequest)
        for p in x.parts
        if isinstance(p, ToolReturnPart)
    }


TWO_READS = [
    Tool("orders_month", {"period": "2026-11"}, "a"),
    Tool("stock_report", {}, "b"),
]


# off by default


async def test_off_by_default_the_calls_of_one_step_run_one_after_the_other(
    tmp_path: Path,
) -> None:
    async with _slow_env(tmp_path) as (env, slow):
        env.script.add("function:primary", TWO_READS, ["24 ordini."])
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Ordini e magazzino?")
        assert types(ev)[-1] == "done"
        assert slow.peak == 1
        assert _tools(ev) == [("start", "a"), ("done", "a"), ("start", "b"), ("done", "b")]
        assert BATCH_RULE not in system_text(env.script.seen[0][1])
        assert AgentDef(name="x", model="m", instructions="x").batch_tool_calls is False


# on


async def test_the_model_is_told_it_may_ask_for_calls_together(env: Env) -> None:
    await _batches(env)
    env.script.add("function:primary", ["Ciao."])
    tok = await env.token()
    await env.chat(tok["token"], text="Ciao")
    assert BATCH_RULE in system_text(env.script.seen[0][1])


async def test_reads_of_one_step_run_together_and_end_in_the_order_asked(
    tmp_path: Path,
) -> None:
    # The second call answers first: what the person and the model see keeps the model's order.
    async with _slow_env(tmp_path, {"orders_month": 0.25, "stock_report": 0.02}) as (env, slow):
        await _batches(env)
        env.script.add("function:primary", TWO_READS, ["24 ordini."])
        tok = await env.token()
        started = time.perf_counter()
        ev = await env.chat(tok["token"], text="Ordini e magazzino?")
        elapsed = time.perf_counter() - started
        assert types(ev)[-1] == "done" and ev[-1]["reason"] == "end_turn"
        assert slow.peak == 2
        # Every call went out as the person.
        assert set(env.mcp.auth) == {"Bearer user-token"}
        assert elapsed < 0.25 + 0.02 + 0.2  # together, not one after the other
        assert _tools(ev) == [("start", "a"), ("start", "b"), ("done", "a"), ("done", "b")]
        # The model reads the results in its own order.
        _, second = env.script.seen[-1]
        assert list(_returns(second)) == ["a", "b"]
        stored = await _stored(env, tok["conversationId"])
        assert [r for r, _ in stored] == ["user", "assistant", "user", "assistant"]
        assert [b["toolUse"]["id"] for b in stored[1][1]] == ["a", "b"]
        assert [b["toolResult"]["id"] for b in stored[2][1]] == ["a", "b"]
        # The trace: both calls under the turn, opened and closed in the model's order.
        spans = await _spans(env, ev[-1]["turnId"])
        root = next(s for s in spans if s["kind"] == "turn")
        tools = [s for s in spans if s["kind"] == "tool"]
        assert [s["attrs"]["callId"] for s in tools] == ["a", "b"]
        assert all(s["parent"] == root["id"] for s in tools)
        assert tools[0]["start"] <= tools[1]["start"]
        # Opened together: the first one stays open until the slower call answered.
        assert tools[0]["ms"] >= 200 and tools[0]["start"] + tools[0]["ms"] <= (
            tools[1]["start"] + tools[1]["ms"] + 1
        )
        assert all(s["attrs"]["outcome"] == "ok" for s in tools)


async def test_the_order_is_the_same_whatever_answers_first(tmp_path: Path) -> None:
    seen: list[Any] = []
    for delays in ({"orders_month": 0.2, "stock_report": 0.01}, {"orders_month": 0.01}):
        async with _slow_env(tmp_path / str(len(seen)), delays) as (env, _slow):
            await _batches(env)
            third = Tool("orders_month", {"period": "x"}, "c")
            env.script.add("function:primary", [*TWO_READS, third], ["Ok."])
            tok = await env.token()
            ev = await env.chat(tok["token"], text="Tutto?")
            stored = await _stored(env, tok["conversationId"])
            seen.append((_tools(ev), [b["toolResult"]["id"] for b in stored[2][1]]))
    assert seen[0] == seen[1]
    assert seen[0][0] == [
        ("start", "a"),
        ("start", "b"),
        ("start", "c"),
        ("done", "a"),
        ("done", "b"),
        ("done", "c"),
    ]


async def test_a_server_gets_at_most_its_share_of_calls_at_once(tmp_path: Path) -> None:
    async with _slow_env(tmp_path) as (env, slow):
        env.svc.settings.mcp_calls_at_once = 2
        await _batches(env)
        env.script.add(
            "function:primary",
            [Tool("orders_month", {"period": str(i)}, f"c{i}") for i in range(4)],
            ["Ok."],
        )
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Quattro mesi?")
        assert types(ev)[-1] == "done"
        assert slow.peak == 2 and len(env.mcp.calls) == 4


async def test_a_new_client_says_hello_once_when_two_calls_start_together(
    tmp_path: Path,
) -> None:
    async with _slow_env(tmp_path) as (env, slow):
        await _batches(env)
        env.script.add("function:primary", ["Ciao."])
        tok = await env.token()
        await env.chat(tok["token"], text="Ciao")  # lists the tools: one hello
        # The client is forgotten, the list is not: the next calls start on a new client.
        env.svc.mcp._clients.clear()
        before = slow.initialize
        env.script.add("function:primary", TWO_READS, ["Ok."])
        await env.chat(tok["token"], text="Ordini e magazzino?")
        assert slow.initialize - before == 1 and slow.peak == 2


async def test_a_call_that_changes_data_in_a_step_waits_for_the_person_as_before(
    tmp_path: Path,
) -> None:
    outcomes = []
    for on in (False, True):
        async with _slow_env(tmp_path / str(on)) as (env, _slow):
            if on:
                await _batches(env)
            env.script.add(
                "function:primary",
                [
                    Tool("orders_month", {"period": "2026-10"}, "a"),
                    Tool("order_refund", {"period": "2026-10"}, "b"),
                    Tool("stock_report", {}, "c"),
                ],
            )
            tok = await env.token()
            ev = await env.chat(tok["token"], text="Rimborsa ottobre")
            confirm = next(e for e in ev if e["type"] == "confirm")
            outcomes.append((
                _tools(ev),
                [c[0] for c in env.mcp.calls],
                confirm["items"],
                ev[-1]["reason"],
            ))
            # Confirmed: the refund runs, alone, after the person's yes.
            env.script.add("function:primary", ["Rimborsato."])
            ev2 = await env.chat(
                tok["token"], confirm={"actionId": confirm["actionId"], "approve": True}
            )
            assert types(ev2)[-1] == "done"
            assert [c[0] for c in env.mcp.calls][-1] == "order_refund"
    assert outcomes[0] == outcomes[1]
    assert outcomes[1][1] == ["orders_month", "stock_report"]
    assert outcomes[1][3] == "confirm"


async def test_every_call_of_a_step_passes_the_same_checks(tmp_path: Path) -> None:
    # A rate of one call a minute: the second call of the step is refused, always the second.
    async with _slow_env(tmp_path) as (env, _slow):
        await _batches(env)
        r = await env.client.put(
            "/agent/v1/admin/security",
            json={
                "modes": {"tools.rate": "enforce"},
                "tools": {"rate_per_minute": {"orders_month": 1}},
            },
            headers=_adm(env),
        )
        assert r.status_code == 200, r.text
        env.script.add(
            "function:primary",
            [
                Tool("orders_month", {"period": "2026-10"}, "a"),
                Tool("orders_month", {"period": "2026-11"}, "b"),
            ],
            ["Ok."],
        )
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Due mesi")
        assert types(ev)[-1] == "done"
        assert env.mcp.calls == [("orders_month", {"period": "2026-10"})]
        returns = _returns(env.script.seen[-1][1])
        assert "Blocked by the security policy" in returns["b"]
        assert "Blocked" not in returns["a"]


async def test_a_chart_in_the_step_that_reads_its_data_is_not_shown(env: Env) -> None:
    await _batches(env, client_tools={"chart_from_tools": True})

    def kpi(value: float, cid: str) -> Tool:
        return Tool(
            "ui_chart",
            {"type": "kpi", "title": "Ottobre", "items": [{"label": "Ordini", "value": value}]},
            cid,
        )

    env.script.add(
        "function:primary",
        # The model wrote the chart before it could read the data it shows.
        [Tool("orders_month", {"period": "2026-10"}, "a"), kpi(24, "b")],
        [kpi(24, "c")],
        ["Ecco."],
    )
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Quanti ordini?")
    charts = [e for e in ev if e["type"] == "chart"]
    assert len(charts) == 1 and charts[0]["chart"]["items"][0]["value"] == 24
    returns = _returns(env.script.seen[-1][1])
    assert "same step" in returns["b"] and "Not shown" in returns["b"]


async def test_without_batches_a_chart_in_the_same_step_is_checked_as_before(env: Env) -> None:
    await _helper(env, client_tools={"chart_from_tools": True})
    env.script.add(
        "function:primary",
        [
            Tool("orders_month", {"period": "2026-10"}, "a"),
            Tool(
                "ui_chart",
                {"type": "kpi", "title": "Ottobre", "items": [{"label": "Ordini", "value": 24}]},
                "b",
            ),
        ],
        ["Ecco."],
    )
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Quanti ordini?")
    assert [e["chart"]["items"][0]["value"] for e in ev if e["type"] == "chart"] == [24]


async def test_data_and_its_page_in_one_step_save_a_model_call(tmp_path: Path) -> None:
    # The same question, answered by a model that asks one call per step and by one that asks
    # for the data and the page together: one model call less, and the same tools, rows and
    # result for the person.
    seen = []
    for together in (False, True):
        async with _slow_env(tmp_path / str(together)) as (env, _slow):
            await _batches(env)
            data = Tool("orders_month", {"period": "2026-11"}, "a")
            page = Tool("ui_navigate", {"path": "/backend/ordini?month=2026-11"}, "b")
            steps = [[data, page]] if together else [[data], [page]]
            env.script.add("function:primary", *steps, ["A novembre 24 ordini."])
            tok = await env.token()
            ev = await env.chat(tok["token"], text="Ordini di novembre?")
            async with env.svc.db.session() as s:
                usage = (
                    await s.execute(
                        sa.select(sa.func.count()).where(m.UsageRecord.turn_id == ev[-1]["turnId"])
                    )
                ).scalar_one()
            seen.append((
                len(env.script.seen),
                usage,
                env.mcp.calls,
                [e["path"] for e in ev if e["type"] == "navigate"],
                "".join(e["delta"] for e in ev if e["type"] == "text"),
            ))
    (calls_apart, usage_apart, *rest_apart), (calls_together, usage_together, *rest_together) = seen
    assert (calls_apart, calls_together) == (3, 2)
    assert (usage_apart, usage_together) == (3, 2)
    assert rest_apart == rest_together


async def test_code_mode_programs_are_unchanged_with_batches(env: Env) -> None:
    env.svc.settings.capabilities = ["*"]
    r = await env.client.patch(
        "/agent/v1/admin/grants",
        json={"changes": [{"kind": "capability", "name": "code_mode", "value": True}]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    await _helper(env, capabilities={"code_mode": {"enabled": True, "config": {}}})
    program = "a = orders_month(period='2026-09')\nb = orders_month(period='2026-10')\n[a, b]"
    described = []
    for on in (False, True):
        if on:
            await _batches(env)
        env.script.add("function:primary", [Tool("run_code", {"code": program})], ["Due mesi."])
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Settembre e ottobre?")
        assert ev[-1]["reason"] == "end_turn" and "error" not in types(ev)
        described.append(env.script.tool_defs["run_code"].description)
    assert described[0] == described[1]
    months = [c[1]["period"] for c in env.mcp.calls if c[0] == "orders_month"]
    assert months == ["2026-09", "2026-10", "2026-09", "2026-10"]


async def test_an_agent_cannot_both_batch_and_forbid_parallel_calls(env: Env) -> None:
    with pytest.raises(ValueError, match="parallel_tool_calls"):
        AgentDef(
            name="x",
            model="m",
            instructions="x",
            batch_tool_calls=True,
            model_settings={"parallel_tool_calls": False},
        )
    # Turning it on keeps the agent's other settings and gives it a new version.
    head = _adm(env)
    before = next(
        a
        for a in (await env.client.get("/agent/v1/admin/agents", headers=head)).json()["items"]
        if a["name"] == "helper"
    )["version"]
    await _batches(env)
    after = next(
        a
        for a in (await env.client.get("/agent/v1/admin/agents", headers=head)).json()["items"]
        if a["name"] == "helper"
    )
    assert after["batch_tool_calls"] is True and after["version"] != before


def test_an_agent_that_does_not_batch_keeps_its_version() -> None:
    a = AgentDef(name="x", model="m", instructions="x")
    assert "batch_tool_calls" not in a.content()
    same = AgentDef(name="x", model="m", instructions="x", batch_tool_calls=False)
    assert a.with_version().version == same.with_version().version


async def test_a_call_that_fails_in_a_step_fails_alone(tmp_path: Path) -> None:
    async with _slow_env(tmp_path) as (env, slow):
        await _batches(env)
        slow.down = {"stock_report"}
        env.script.add("function:primary", TWO_READS, ["Solo gli ordini."])
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Ordini e magazzino?")
        assert types(ev)[-1] == "done" and ev[-1]["reason"] == "end_turn"
        assert _tools(ev) == [("start", "a"), ("start", "b"), ("done", "a"), ("error", "b")]
        returns = _returns(env.script.seen[-1][1])
        assert "orders" in returns["a"] and "did not answer" in returns["b"]


async def test_a_step_cancelled_while_its_calls_wait_ends_the_turn(tmp_path: Path) -> None:
    async with _slow_env(tmp_path, {"orders_month": 5, "stock_report": 5}) as (env, slow):
        await _batches(env)
        env.script.add("function:primary", TWO_READS, ["Mai."])
        tok = await env.token()
        headers = {"Authorization": f"Bearer {tok['token']}", "Origin": "http://app.test"}

        async def start() -> list[dict[str, Any]]:
            r = await env.client.post(
                "/agent/v1/session/chat", json={"text": "Ordini?"}, headers=headers
            )
            from tests.conftest import parse_sse

            return parse_sse(r.text)

        task = asyncio.create_task(start())
        for _ in range(500):
            if slow.inflight == 2:
                break
            await asyncio.sleep(0.01)
        assert slow.inflight == 2
        running = env.svc.turns.running(tok["conversationId"])
        assert running is not None
        r = await env.client.post(
            f"/agent/v1/session/turns/{running.turn_id}/cancel", headers=headers
        )
        assert r.json()["cancelled"] is True
        ev = await asyncio.wait_for(task, 5)
        assert ev[-1]["type"] == "done" and ev[-1]["reason"] == "cancelled"
        assert slow.inflight == 0
        # The next message works as usual.
        env.script.add("function:primary", ["Ciao."])
        nxt = await env.chat(tok["token"], text="Ciao")
        assert types(nxt)[-1] == "done" and "error" not in types(nxt)


async def test_a_program_in_a_step_runs_alone_between_the_reads(tmp_path: Path) -> None:
    async with _slow_env(tmp_path) as (env, slow):
        env.svc.settings.capabilities = ["*"]
        r = await env.client.patch(
            "/agent/v1/admin/grants",
            json={"changes": [{"kind": "capability", "name": "code_mode", "value": True}]},
            headers=_adm(env),
        )
        assert r.status_code == 200, r.text
        await _batches(env, capabilities={"code_mode": {"enabled": True, "config": {}}})
        program = "a = orders_month(period='2026-09')\nb = orders_month(period='2026-10')\n[a, b]"
        env.script.add(
            "function:primary",
            [
                Tool("orders_month", {"period": "2026-11"}, "a"),
                Tool("run_code", {"code": program}, "b"),
                Tool("stock_report", {}, "c"),
            ],
            ["Fatto."],
        )
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Tre mesi e il magazzino?")
        assert ev[-1]["reason"] == "end_turn" and "error" not in types(ev)
        # The program runs alone, after the read before it and before the one after it; its own
        # calls one after the other.
        assert slow.peak == 1
        assert [t for _, t in slow.log[::2]] == [
            'orders_month:{"period": "2026-11"}',
            'orders_month:{"period": "2026-09"}',
            'orders_month:{"period": "2026-10"}',
            "stock_report:{}",
        ]
        assert list(_returns(env.script.seen[-1][1])) == ["a", "b", "c"]


async def test_a_tool_its_server_does_not_mark_read_only_waits_for_the_person(
    tmp_path: Path,
) -> None:
    # MCP annotations are optional: a tool with none may write, so it asks before it runs.
    async with _slow_env(tmp_path) as (env, slow):
        slow.unannotated = {"stock_report"}
        await _batches(env)
        env.script.add(
            "function:primary",
            [*TWO_READS, Tool("stock_report", {"x": 1}, "c")],
            ["Ok."],
        )
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Ordini e magazzino?")
        assert ev[-1]["reason"] == "confirm"
        confirm = next(e for e in ev if e["type"] == "confirm")
        assert "stock_report" not in [c[0] for c in env.mcp.calls]
        env.script.add("function:primary", ["Ok."])
        ev2 = await env.chat(
            tok["token"], confirm={"actionId": confirm["actionId"], "approve": True}
        )
        assert types(ev2)[-1] == "done"
        assert [c[0] for c in env.mcp.calls][-1] == "stock_report"


async def test_a_refused_first_call_does_not_hold_the_others(tmp_path: Path) -> None:
    async with _slow_env(tmp_path) as (env, _slow):
        await _batches(env)
        r = await env.client.put(
            "/agent/v1/admin/security",
            json={"modes": {"tools.args": "enforce"}},
            headers=_adm(env),
        )
        assert r.status_code == 200, r.text
        env.script.add(
            "function:primary",
            [Tool("orders_month", {"period": 7}, "a"), Tool("stock_report", {}, "b")],
            ["Ok."],
        )
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Ordini?")
        assert types(ev)[-1] == "done"
        assert env.mcp.calls == [("stock_report", {})]
        assert _tools(ev) == [("start", "b"), ("done", "b")]
        returns = _returns(env.script.seen[-1][1])
        assert "Blocked by the security policy" in returns["a"]


@pytest.mark.parametrize("on", [False, True])
async def test_in_voice_the_reads_that_wait_together_get_one_filler(
    tmp_path: Path, on: bool
) -> None:
    async with _slow_env(tmp_path, {"orders_month": 0.2, "stock_report": 0.2}) as (env, _slow):
        if on:
            await _batches(env)
        env.script.add("function:primary", TWO_READS, ["Ventiquattro."])
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Ordini e magazzino?", mode="voice")
        fillers = [e for e in ev if e["type"] == "say" and e.get("filler")]
        assert [f["text"] for f in fillers] == ["One moment."] * (1 if on else 2)
