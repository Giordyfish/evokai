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


async def _helper(env: Env, **client_tools: Any) -> None:
    head = {"Authorization": f"Bearer {env.admin_key}"}
    r = await env.client.get("/agent/v1/admin/agents", headers=head)
    helper = next(a for a in r.json()["items"] if a["name"] == "helper")
    helper.pop("version", None)
    helper["client_tools"] = {**helper["client_tools"], **client_tools}
    r = await env.client.put("/agent/v1/admin/agents/helper", json=helper, headers=head)
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("on", [False, True])
async def test_an_answer_ending_on_its_ui_tools_ends_the_turn_only_when_the_agent_says_so(
    env: Env, on: bool
) -> None:
    if on:
        await _helper(env, end_turn_after_ui=True)
    env.script.add(
        "function:primary",
        ["Ti porto ai clienti.", Tool("ui_navigate", {"path": "/backend/clienti"}, "a")],
        ["Ecco la pagina dei clienti."],
    )
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Apri i clienti")
    shown = "".join(e["delta"] for e in ev if e["type"] == "text")
    assert next(e for e in ev if e["type"] == "navigate")["path"] == "/backend/clienti"
    assert ev[-1]["reason"] == "end_turn"
    calls = [name for name, _ in env.script.seen]
    if on:
        assert calls == ["function:primary"] and shown == "Ti porto ai clienti."
    else:
        assert len(calls) == 2 and shown.endswith("Ecco la pagina dei clienti.")
    # The next turn goes on from the stored conversation either way.
    env.script.add("function:primary", ["Prego."])
    nxt = await env.chat(tok["token"], text="Grazie")
    assert types(nxt)[-1] == "done" and "error" not in types(nxt)


async def test_a_step_without_text_or_with_other_tools_still_gets_its_model_call(
    env: Env,
) -> None:
    await _helper(env, end_turn_after_ui=True)
    env.script.add(
        "function:primary",
        [Tool("ui_navigate", {"path": "/backend/clienti"}, "a")],  # nothing written yet
        ["Ecco i clienti.", Tool("orders_month", {"period": "2026-11"}, "b")],
        ["Fatto."],
    )
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Apri i clienti")
    assert len(env.script.seen) == 3 and ev[-1]["reason"] == "end_turn"


async def _reuse(env: Env) -> None:
    head = {"Authorization": f"Bearer {env.admin_key}"}
    r = await env.client.get("/agent/v1/admin/agents", headers=head)
    helper = next(a for a in r.json()["items"] if a["name"] == "helper")
    helper.pop("version", None)
    helper["reuse_read_only_answers"] = True
    r = await env.client.put("/agent/v1/admin/agents/helper", json=helper, headers=head)
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("on", [False, True])
async def test_a_repeated_read_only_call_reuses_its_answer_only_when_the_agent_says_so(
    env: Env, on: bool
) -> None:
    if on:
        await _reuse(env)
    env.script.add(
        "function:primary",
        [Tool("orders_month", {"period": "2026-11"}, "a")],
        [Tool("orders_month", {"period": "2026-11"}, "b")],
        [Tool("orders_month", {"period": "2026-10"}, "c")],
        ["24 e 24."],
    )
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Ordini?")
    nov, oct_ = ("orders_month", {"period": "2026-11"}), ("orders_month", {"period": "2026-10"})
    assert env.mcp.calls == ([nov, oct_] if on else [nov, nov, oct_])
    cards = [e for e in ev if e["type"] == "tool" and e["status"] == "done"]
    assert [c.get("id") for c in cards] == ["a", "b", "c"]
    # The model read the same answer for the repeated call.
    assert "2026-11" in str(env.script.seen[2][1][-1])


async def test_another_tool_in_between_makes_the_repeated_call_go_to_the_server(
    env: Env,
) -> None:
    await _reuse(env)
    env.script.add(
        "function:primary",
        [Tool("orders_month", {"period": "2026-11"}, "a")],
        [Tool("ui_navigate", {"path": "/backend/ordini"}, "b")],
        [Tool("orders_month", {"period": "2026-11"}, "c")],
        ["24."],
    )
    tok = await env.token()
    await env.chat(tok["token"], text="Ordini?")
    assert len(env.mcp.calls) == 2


async def test_a_new_conversation_is_stored_as_the_orm_stored_it(env: Env) -> None:
    from evokai.db.repositories import Who

    who = Who(env.app_id, "u9")
    sess, thread = await env.svc.store.sessions.create(
        who, "helper", "v1", "", ["a"], consent=None, prompt_options=None, client_tools=None
    )
    async with env.svc.db.session() as s:
        ref = m.Session(
            id="ref-" + sess.id[:20],
            application_id=env.app_id,
            subject="u9",
            tags=["a"],
            agent_name="helper",
            agent_version="v1",
            title="Conversation",
            consent=None,
            exit_code_hash=None,
            voice_engine="browser",
            storage_mode=None,
            prompt_options=None,
            client_tools=None,
        )
        s.add_all([ref, m.Thread(id="ref-t-" + sess.id[:20], session_id=ref.id)])

    def raw(t: Any) -> list[Any]:
        return [sa.cast(c, sa.Text) if isinstance(c.type, sa.JSON) else c for c in t.c]

    skip = {"id", "session_id", "created_at", "updated_at"}
    async with env.svc.db.session() as s:
        st, tt = m.Session.__table__, m.Thread.__table__
        mine = (await s.execute(sa.select(*raw(st)).where(st.c.id == sess.id))).one()._asdict()
        theirs = (await s.execute(sa.select(*raw(st)).where(st.c.id == ref.id))).one()._asdict()
        threads = (await s.execute(sa.select(tt.c.session_id).where(tt.c.id == thread.id))).all()
    assert {k: v for k, v in mine.items() if k not in skip} == {
        k: v for k, v in theirs.items() if k not in skip
    }
    assert threads == [(sess.id,)]
    assert sess.created_at is not None and sess.status == "active" and sess.last_seq == 0


async def test_the_trace_holds_the_personal_data_events_stored_after_done(env: Env) -> None:
    head = {"Authorization": f"Bearer {env.admin_key}"}
    r = await env.client.put(
        "/agent/v1/admin/security", json={"modes": {"pii.model": "enforce"}}, headers=head
    )
    assert r.status_code == 200, r.text
    env.script.add("function:primary", ["Fatto."])
    tok = await env.token()
    events = await env.chat(tok["token"], text="Cerca il cliente RSSMRA85T10A562S")
    async with env.svc.db.session() as s:
        trace = await s.get(m.Trace, events[-1]["turnId"])
    assert trace is not None and trace.guard_events >= 1
    assert any(x.get("name") == "guard pii.model" for x in trace.spans)


async def test_writes_go_on_when_whoever_waits_for_them_is_cancelled() -> None:
    done: list[str] = []

    async def write(name: str) -> None:
        await asyncio.sleep(0.02)
        done.append(name)

    waiter = asyncio.ensure_future(all_of(write("usage"), write("message")))
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    await asyncio.sleep(0.05)
    assert sorted(done) == ["message", "usage"]
