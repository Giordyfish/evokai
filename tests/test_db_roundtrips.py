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
from tests.roundtrips import Trips, counting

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
    "POST /v1/session-tokens": 12,  # 37 on 0.9.0
    "GET /v1/session": 7,  # 43
    "GET /v1/session/conversation": 6,  # 31
    "GET /v1/session/connections": 6,  # 36
    "POST /v1/session/chat": 52,  # 174
}
"""The most round trips each request may make, warm (its second time)."""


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
        await _requests(env, trips)  # cold: the first time fills the per-process caches
        counts = await _requests(env, trips)
    if os.environ.get("EVOKAI_ROUNDTRIPS_REPORT"):
        print("\n" + "\n".join(f"{k}: {v}" for k, v in counts.items()))
    over = {k: (v, BUDGETS[k]) for k, v in counts.items() if v > BUDGETS[k]}
    assert not over, f"round trips over budget (count, budget): {over}"
