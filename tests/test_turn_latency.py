"""What makes a turn answer sooner keeps what it does: the same tools for the same caller, every
row stored, in order, and the same failures."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import sqlalchemy as sa

from evokai.core.aio import all_of, together
from evokai.db import models as m
from evokai.mcp.client import McpClient
from tests.conftest import Env, Tool, types


def _lists(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """Every ``tools/list`` an MCP client sends, with the credential it is sent with."""
    seen: list[dict[str, str]] = []
    original = McpClient.list_tools

    async def counted(self: McpClient) -> Any:
        seen.append(dict(self.headers))
        return await original(self)

    monkeypatch.setattr(McpClient, "list_tools", counted)
    return seen


async def _ask(env: Env, token: str, *steps: Any) -> list[dict[str, Any]]:
    env.script.add("function:primary", *steps)
    events = await env.chat(token, text="Quanti ordini?")
    assert types(events)[-1] == "done", events
    return events


async def test_a_tool_list_is_reused_only_for_the_same_server_and_credential(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    lists = _lists(monkeypatch)
    first = await env.token()
    await _ask(env, first["token"], ["Ciao."])
    # Another conversation of the same person, with the same credential: the list is reused.
    again = await env.token()
    await _ask(env, again["token"], ["Ciao."])
    assert lists == [{"Authorization": "Bearer user-token"}]
    # Another credential (another person, or the same one signed in again): its own list.
    other = await env.token("u2", forwardCredential="other-token")
    await _ask(env, other["token"], ["Ciao."])
    assert lists[-1] == {"Authorization": "Bearer other-token"} and len(lists) == 2
    # A change to the application's servers: the next turn lists again.
    env.svc.mcp.forget(env.app_id)
    await _ask(env, again["token"], ["Ciao."])
    assert len(lists) == 3


async def test_a_failed_tool_call_forgets_the_list_it_came_from(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    lists = _lists(monkeypatch)
    tok = await env.token()
    await _ask(env, tok["token"], ["Ciao."])
    assert len(lists) == 1

    def down_for_calls(_messages: Any) -> list[Any]:
        env.mcp.down = True  # the server stops answering after it listed its tools
        return [Tool("orders_month", {"period": "2026-11"})]

    events = await _ask(env, tok["token"], down_for_calls, ["Non risponde."])
    env.mcp.down = False
    assert any(e["type"] == "tool" and e["status"] == "error" for e in events)
    await _ask(env, tok["token"], ["Ciao."])
    assert len(lists) == 2


async def test_a_turn_stores_its_messages_in_order_and_its_records_before_the_response_ends(
    env: Env,
) -> None:
    tok = await env.token()
    events = await _ask(
        env,
        tok["token"],
        [Tool("orders_month", {"period": "2026-11"}, call_id="a")],
        [Tool("stock_report", {}, call_id="b")],
        ["A novembre 24 ordini."],
    )
    turn = events[-1]["turnId"]
    async with env.svc.db.session() as s:
        rows = (
            await s.execute(
                sa
                .select(m.Message.role, m.Message.position, m.Message.text)
                .where(m.Message.session_id == tok["conversationId"])
                .order_by(m.Message.position)
            )
        ).all()
        usage = (
            await s.execute(sa.select(sa.func.count()).where(m.UsageRecord.turn_id == turn))
        ).scalar_one()
        trace = await s.get(m.Trace, turn)
        row = await s.get(m.Turn, turn)
    assert [(r.role, r.position) for r in rows] == [
        ("user", 1),
        ("assistant", 2),
        ("user", 3),
        ("assistant", 4),
        ("user", 5),
        ("assistant", 6),
    ]
    assert rows[-1].text == "A novembre 24 ordini."
    assert usage == 3  # one record per model call
    assert trace is not None and row is not None and row.status == "done"


async def test_together_keeps_the_order_and_raises_the_failure_itself() -> None:
    async def value(v: int, wait: float = 0) -> int:
        await asyncio.sleep(wait)
        return v

    assert await together(value(1, 0.02), value(2)) == (1, 2)
    stopped = asyncio.Event()

    async def slow() -> None:
        try:
            await asyncio.sleep(5)
        finally:
            stopped.set()

    async def fails() -> None:
        await asyncio.sleep(0)
        raise LookupError("no row")

    with pytest.raises(LookupError):
        await together(slow(), fails())
    assert stopped.is_set()  # the other one was cancelled, not left running


async def test_all_of_lets_every_write_end_before_it_raises() -> None:
    done: list[str] = []

    async def write(name: str, wait: float) -> None:
        await asyncio.sleep(wait)
        done.append(name)

    async def fails() -> None:
        await asyncio.sleep(0)
        raise LookupError("lost")

    with pytest.raises(LookupError):
        await all_of(fails(), write("trace", 0.02), write("events", 0))
    assert sorted(done) == ["events", "trace"]
