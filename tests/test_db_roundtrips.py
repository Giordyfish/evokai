"""Database round trips per request stay within a budget (Postgres only).

With the database 25 ms away (Azure: the apps in one region, Postgres in another), the number of
round trips is a request's latency: a panel opening that waited for 40 of them took a second. Each
request a widget makes on opening, and one chat turn, has a budget here; going over it fails, so a
new query per request is a choice and not an accident.

``EVOKAI_ROUNDTRIPS_REPORT=1`` prints each request's count and the code that made its round trips
(``scripts/db-roundtrips.sh`` runs this file that way).
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import ORIGIN, Env, make_env, types
from tests.roundtrips import PREPARE, Trips, counting

pytestmark = pytest.mark.skipif(
    not os.environ.get("EVOKAI_TEST_DATABASE_URL"),
    reason="round trips are counted on Postgres (EVOKAI_TEST_DATABASE_URL)",
)

# An application shaped like a production one: caps in another currency, its own identifiers, a
# user's MCP server, skills, client tools, and an agent with Code Mode and compaction.
YAML = """
application:
  slug: test
  name: Test App
  allowed_origins: ["http://app.test"]
  locale: it
  timezone: Europe/Rome
  currency: EUR
  exchange_rate: 0.9
  caps:
    application: [{period: month, amount: 20}]
    subject: [{period: week, amount: 5, resets: saturday}]
  security:
    injection: {classifier: none}
  identifiers:
    - name: pod
      label: POD
      match:
        - pattern: 'IT\\d{3}E\\d{7,8}[A-Z0-9]?'
mcp_servers:
  - name: app
    url: "http://app.test/mcp"
    auth: forward_user
skills_dir: skills
grants:
  capabilities:
    compaction: true
    code_mode: true
    tool_output_limits: true
    repair_tool_arguments: true
    detect_loops: true
agents:
  - name: helper
    title: Helper
    model: "function:primary"
    models: ["function:primary"]
    mcp_servers: [app]
    skills: [procedura]
    suggestions: ["How did the last month go?"]
    max_tool_calls_per_turn: 6
    capabilities:
      compaction: {enabled: true}
      code_mode: {enabled: true}
      tool_output_limits: {enabled: true}
      repair_tool_arguments: {enabled: true}
      detect_loops: {enabled: true}
    client_tools:
      navigate:
        description: "Open a page of the app."
        path_pattern: '^/backend(/[a-z]+){0,3}$'
    instructions: "You are an assistant. Today is {{date}}."
"""

BUDGETS = {
    "POST /v1/session-tokens": 7,  # 37 on 0.9.0, 11 on 0.9.1
    "GET /v1/session": 7,  # 43, 6
    "GET /v1/session/conversation": 6,  # 31, 5
    "GET /v1/session/connections": 6,  # 36, 5
    "POST /v1/session/chat": 31,  # 174, 47
}
"""The most round trips each request may make, warm (after ``WARM_ROUNDS``)."""

WARM_ROUNDS = 3
"""How many times the requests run before they are counted: a pooled connection prepares each
statement the first time it runs it, and reads made together use more than one connection."""


@pytest.fixture
async def env(tmp_path: Path) -> AsyncGenerator[Env]:
    async with make_env(tmp_path, agents_yaml=YAML) as e:
        e.svc.settings.capabilities = ["*"]
        yield e


async def _requests(env: Env, trips: Trips) -> dict[str, int]:
    """The five requests of a panel opening and one message, each counted on its own."""
    counts: dict[str, int] = {}

    async def measure(name: str, call: Callable[[], Awaitable[Any]]) -> Any:
        trips.reset()
        trips.active = True
        try:
            out = await call()
        finally:
            trips.active = False
        counts[name] = trips.count
        if os.environ.get("EVOKAI_ROUNDTRIPS_REPORT"):
            print(f"\n== {name}: {trips.count} round trips")
            for n, where in trips.where(400):
                print(f"  {n:3d}  {where}")
        return out

    issued = await measure("POST /v1/session-tokens", env.token)
    tok, conversation = issued["token"], issued["conversationId"]
    headers = {"Authorization": f"Bearer {tok}", "Origin": ORIGIN}

    async def get(path: str) -> None:
        r = await env.client.get(f"/agent/v1{path}", headers=headers)
        assert r.status_code == 200, r.text

    await measure("GET /v1/session", lambda: get("/session"))
    await measure("GET /v1/session/conversation", lambda: get("/session/conversation"))
    await measure("GET /v1/session/connections", lambda: get("/session/connections"))

    async def chat() -> None:
        env.script.add("function:primary", ["Ciao, come posso aiutarti?"])
        events = await env.chat(tok, text="Ciao")
        assert "error" not in types(events) and types(events)[-1] == "done", events
        await env.settled(conversation)
        if env.svc.gateway is not None:
            await env.svc.gateway.idle(5)

    await measure("POST /v1/session/chat", chat)
    return counts


async def test_a_panel_opening_and_a_message_stay_within_their_round_trip_budget(
    env: Env,
) -> None:
    with counting() as trips:
        # Cold: the first times fill the per-process caches and prepare the statements on each
        # pooled connection (reads made together use more than one).
        for _warm in range(WARM_ROUNDS):
            await _requests(env, trips)
        counts = await _requests(env, trips)
    if os.environ.get("EVOKAI_ROUNDTRIPS_REPORT"):
        print("\n" + "\n".join(f"{k}: {v}" for k, v in counts.items()))
    over = {k: (v, BUDGETS[k]) for k, v in counts.items() if v > BUDGETS[k]}
    assert not over, f"round trips over budget (count, budget): {over}"


# The phases of a turn, as the person sees them: until the turn has started (the ``conversation``
# event), until its first text, until ``done``, and what is still written after ``done``.
PHASES = ("started", "first text", "done", "after done")

TURN_BUDGETS = {
    # 0.9.1: 8, 23, 36 and 7 after done (194, 562, 875 and 1042 ms at 23 ms a round trip).
    "a second message": {"started": 6, "first text": 17, "done": 20, "after done": 10},
    # 0.9.1: 14, 43, 56 and 7 after done (337, 1047, 1360 and 1529 ms).
    "a message with a tool call": {"started": 6, "first text": 21, "done": 24, "after done": 10},
}
"""The most round trips each phase of a warm turn may make (counted from the request)."""


async def _phased(env: Env, trips: Trips, tok: str, conversation: str, steps: list[Any], text: str):
    """One chat message, with the round trips (and the time) of each of its phases.

    Returns:
        Phase to (round trips, milliseconds), both counted from the request.
    """
    import time

    from evokai.sessions.events import SessionChannel

    marks: dict[str, tuple[int, float]] = {}
    original = SessionChannel.publish
    t0 = time.perf_counter()

    def mark(name: str) -> None:
        marks.setdefault(name, (trips.count, (time.perf_counter() - t0) * 1000))

    def publish(self: SessionChannel, event: dict[str, Any], turn_id: str | None) -> Any:
        kind = event.get("type")
        if kind == "conversation":
            mark("started")
        elif kind == "text":
            mark("first text")
        elif kind == "done":
            mark("done")
        return original(self, event, turn_id)

    env.script.add("function:primary", *steps)
    trips.reset()
    trips.active = True
    SessionChannel.publish = publish  # type: ignore[method-assign]
    try:
        events = await env.chat(tok, text=text)
        await env.settled(conversation)
        if env.svc.gateway is not None:
            await env.svc.gateway.idle(5)
        mark("after done")
    finally:
        SessionChannel.publish = original  # type: ignore[method-assign]
        trips.active = False
    assert "error" not in types(events) and types(events)[-1] == "done", events
    if os.environ.get("EVOKAI_ROUNDTRIPS_REPORT") == "calls":
        at = {n: p for p, (n, _ms) in marks.items()}
        print(f"\n== {text}")
        n = 0
        for sql, where in trips.calls:
            n += 0 if sql.startswith(PREPARE) else 1
            print(f"  {n:3d} {sql[:60]:60s} {where[:110]}")
            if n in at and not sql.startswith(PREPARE):
                print(f"  ---- {at.pop(n)}")
    out: dict[str, tuple[int, float]] = {}
    before = 0
    for phase in PHASES:
        n, ms = marks[phase]
        out[phase] = (n - before if phase == "after done" else n, ms)
        if phase == "done":
            before = n
    return out


async def test_a_warm_turn_stays_within_its_round_trip_budget_per_phase(env: Env) -> None:
    from tests.conftest import Tool

    latency = float(os.environ.get("EVOKAI_ROUNDTRIPS_LATENCY_MS") or 0) / 1000
    results: dict[str, dict[str, tuple[int, float]]] = {}
    prepared: dict[str, int] = {}
    with counting() as trips:
        trips.latency = latency
        rounds = int(os.environ.get("EVOKAI_ROUNDTRIPS_ROUNDS") or WARM_ROUNDS + 1)
        for _warm in range(rounds):  # the last conversation is the one counted
            issued = await env.token()
            tok, conversation = issued["token"], issued["conversationId"]
            await _phased(env, trips, tok, conversation, [["Ciao!"]], "Ciao")
            results["a second message"] = await _phased(
                env, trips, tok, conversation, [["Ciao di nuovo, dimmi."]], "Ciao di nuovo"
            )
            prepared["a second message"] = trips.prepares
            results["a message with a tool call"] = await _phased(
                env,
                trips,
                tok,
                conversation,
                [[Tool("orders_month", {"period": "2026-11"})], ["A novembre ", "24 ordini."]],
                "Quanti ordini a novembre?",
            )
            prepared["a message with a tool call"] = trips.prepares
    if os.environ.get("EVOKAI_ROUNDTRIPS_REPORT"):
        for name, phases in results.items():
            print(
                f"\n== {name} (latency {latency * 1000:.0f} ms per round trip, "
                f"{prepared[name]} statements prepared)"
            )
            for phase, (n, ms) in phases.items():
                print(f"  {phase:12s} {n:3d} round trips  {ms:7.0f} ms")
    over = {
        (name, phase): (n, TURN_BUDGETS[name][phase])
        for name, phases in results.items()
        for phase, (n, _ms) in phases.items()
        if n > TURN_BUDGETS[name][phase]
    }
    assert not over, f"round trips over budget (count, budget): {over}"
