"""A confirmed change runs once.

The decision closes the confirmation atomically before the change runs: a second Confirm that read
it open (a retry, a second tab, another replica) finds it taken and runs nothing.
"""

from __future__ import annotations

import asyncio
from typing import Any

from evokai.sessions.cancel import TurnRegistry
from tests.conftest import Env, Tool


async def _ask_refund(env: Env) -> tuple[dict[str, Any], dict[str, Any]]:
    env.script.add("function:primary", [Tool("order_refund", {}, "r1")])
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Rimborsa ottobre")
    confirm = next(e for e in ev if e["type"] == "confirm")
    await env.settled(tok["conversationId"])
    return tok, confirm


def _refunds(env: Env) -> int:
    return sum(1 for name, _ in env.mcp.calls if name == "order_refund")


async def test_a_confirm_that_read_the_action_open_runs_nothing_once_it_was_taken(
    env: Env,
) -> None:
    tok, confirm = await _ask_refund(env)
    store = env.svc.store
    real_open = store.pending.open
    seen: list[Any] = []

    async def stale_open(who: Any, session_id: str) -> Any:
        # What a replica that read the confirmation before the other one closed it holds.
        if not seen:
            seen.append(await real_open(who, session_id))
        return seen[0]

    store.pending.open = stale_open  # ty: ignore[invalid-assignment]
    decision = {"actionId": confirm["actionId"], "approve": True}
    env.script.add("function:primary", ["Rimborsato."])
    first = await env.chat(tok["token"], confirm=decision)
    await env.settled(tok["conversationId"])
    second = await env.chat(tok["token"], confirm=decision)

    assert first[-1]["type"] == "done"
    assert _refunds(env) == 1
    assert any(e["type"] == "error" and e["code"] == "expired" for e in second)


async def test_two_confirms_at_once_never_run_the_change_twice(env: Env) -> None:
    tok, confirm = await _ask_refund(env)
    decision = {"actionId": confirm["actionId"], "approve": True}
    env.script.add("function:primary", ["Rimborsato."])
    env.script.add("function:primary", ["Rimborsato."])

    results = await asyncio.gather(
        env.chat(tok["token"], confirm=decision), env.chat(tok["token"], confirm=decision)
    )

    # The later request supersedes the earlier turn, and only one of them holds the decision.
    assert _refunds(env) <= 1
    assert any(any(e["type"] == "error" for e in ev) for ev in results)


async def test_two_turns_that_supersede_the_same_one_do_not_both_go_on() -> None:
    reg = TurnRegistry()
    first = await reg.begin("t0", "s", "u")
    a = asyncio.create_task(reg.begin("ta", "s", "u"))
    b = asyncio.create_task(reg.begin("tb", "s", "u"))
    await asyncio.sleep(0)
    assert first.cancelled.is_set()
    reg.end(first)
    # The turn registered first is superseded by the other one, which then runs alone.
    done, _ = await asyncio.wait({a, b}, timeout=0.5, return_when=asyncio.FIRST_COMPLETED)
    early = done.pop().result()
    assert early.turn_id in {"ta", "tb"}
    await asyncio.sleep(0)
    assert early.cancelled.is_set()
    reg.end(early)
    later = await asyncio.wait_for(b if early.turn_id == "ta" else a, 1)
    assert not later.cancelled.is_set()
    assert reg.running("s") is later
