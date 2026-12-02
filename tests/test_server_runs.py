"""Server runs: structured agents for back-office automation, called by an app backend."""

from __future__ import annotations

from typing import Any

from tests.conftest import Env, Tool

TRIAGE = {
    "name": "triage",
    "model": "function:primary",
    "fallbacks": ["function:backup"],
    "mcp_servers": ["app"],
    "channels": ["server"],
    "temperature": 0,
    "instructions": "Classify the customer's e-mail.",
    "output_schema": {
        "type": "object",
        "required": ["category", "priority"],
        "properties": {
            "category": {"type": "string", "enum": ["order", "technical", "other"]},
            "priority": {"type": "integer", "minimum": 1, "maximum": 3},
        },
        "additionalProperties": False,
    },
}


async def _put(env: Env, body: dict[str, Any]) -> None:
    r = await env.client.put(
        f"/agent/v1/admin/agents/{body['name']}",
        json=body,
        headers={"Authorization": f"Bearer {env.admin_key}"},
    )
    assert r.status_code == 200, r.text


async def _run(env: Env, name: str, **body: Any) -> Any:
    return await env.client.post(
        f"/agent/v1/agents/{name}/run",
        json={"input": "My order arrived twice this month.", **body},
        headers={"Authorization": f"Bearer {env.server_key}"},
    )


async def test_a_structured_run_returns_schema_valid_output_and_usage(env: Env) -> None:
    await _put(env, TRIAGE)
    env.script.add(
        "function:primary",
        [Tool("orders_month", {"period": "2026-10"})],
        [Tool("final_result", {"category": "order", "priority": 2}, "out1")],
    )
    r = await _run(
        env,
        "triage",
        attachments=[{"name": "message.txt", "mediaType": "text/plain", "text": "Message 42"}],
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["output"] == {"category": "order", "priority": 2}
    assert body["usage"]["toolCalls"] == 1 and body["conversationId"] is None
    assert "Message 42" in str(env.script.seen[0][1])
    assert "order_refund" not in env.script.tools_seen  # data-changing tools are not offered
    assert "final_result" in env.script.tools_seen


async def test_an_invalid_answer_gets_one_retry_then_fails(env: Env) -> None:
    await _put(env, TRIAGE)
    env.script.add(
        "function:primary",
        [Tool("final_result", {"category": "weather", "priority": 9}, "o1")],
        [Tool("final_result", {"category": "other", "priority": 3}, "o2")],
    )
    ok = await _run(env, "triage")
    assert ok.json()["output"] == {"category": "other", "priority": 3}
    retry = env.script.seen[-1][1]
    assert "Invalid answer" in str(retry)

    env.script.add(
        "function:primary",
        [Tool("final_result", {"category": "weather"}, "o3")],
        [Tool("final_result", {"priority": 1}, "o4")],
    )
    bad = await _run(env, "triage")
    assert (bad.status_code, bad.json()["error"]) == (502, "invalid_output")


async def test_server_agents_cannot_be_used_from_browsers_and_vice_versa(env: Env) -> None:
    await _put(env, TRIAGE)
    r = await env.client.post(
        "/agent/v1/session-tokens",
        json={"subject": "u1", "agent": "triage"},
        headers={"Authorization": f"Bearer {env.server_key}"},
    )
    assert (r.status_code, r.json()["error"]) == (403, "channel")
    browser_only = await _run(env, "helper")
    assert (browser_only.status_code, browser_only.json()["error"]) == (403, "channel")


async def test_runs_count_against_the_application_cap(env: Env) -> None:
    await _put(env, TRIAGE)
    await env.client.patch(
        "/agent/v1/admin/application",
        json={"monthly_cap_usd": 0},
        headers={"Authorization": f"Bearer {env.admin_key}"},
    )
    r = await _run(env, "triage")
    assert (r.status_code, r.json()["error"]) == (429, "limit")


async def test_a_run_can_be_kept_as_a_conversation(env: Env) -> None:
    await _put(env, TRIAGE)
    env.script.add("function:primary", [Tool("final_result", {"category": "other", "priority": 1})])
    r = await _run(env, "triage", subject="system:triage", store=True)
    cid = r.json()["conversationId"]
    one = await env.client.get(
        f"/agent/v1/conversations/{cid}?subject=system:triage",
        headers={"Authorization": f"Bearer {env.server_key}"},
    )
    assert [x["role"] for x in one.json()["messages"]] == ["user", "assistant"]


# the output controls on an answer that is not streamed

LONG = (
    "You classify the customer's e-mail with care, citing the order numbers the tools return and "
    "never guessing a category that the message does not show."
)


async def _modes(env: Env, modes: dict[str, str], **extra: Any) -> None:
    r = await env.client.put(
        "/agent/v1/admin/security",
        json={"modes": modes, **extra},
        headers={"Authorization": f"Bearer {env.admin_key}"},
    )
    assert r.status_code == 200, r.text


async def _events(env: Env, control: str) -> list[dict[str, Any]]:
    r = await env.client.get(
        "/agent/v1/admin/security/events",
        params={"control": control},
        headers={"Authorization": f"Bearer {env.admin_key}"},
    )
    assert r.status_code == 200, r.text
    return r.json()["items"]


WRITER = {**{k: v for k, v in TRIAGE.items() if k != "output_schema"}, "name": "writer"}


async def test_a_run_answer_that_repeats_the_instructions_is_refused_whole(env: Env) -> None:
    await _put(env, {**WRITER, "instructions": LONG})
    await _modes(env, {"output.system_prompt": "enforce"})
    env.script.add("function:primary", [f"My rules: {LONG}"])
    r = await _run(env, "writer")
    assert r.status_code == 400 and r.json()["error"] == "guard", r.text
    assert "never guessing" not in r.text
    (e,) = await _events(env, "output.system_prompt")
    assert e["action"] == "blocked"


async def test_a_structured_run_answer_is_filtered_field_by_field(env: Env) -> None:
    schema = {
        "type": "object",
        "required": ["category", "note"],
        "properties": {"category": {"type": "string"}, "note": {"type": "string"}},
    }
    await _put(env, {**TRIAGE, "output_schema": schema, "instructions": LONG})
    await _modes(env, {"output.system_prompt": "enforce"})
    env.script.add("function:primary", [Tool("final_result", {"category": "order", "note": LONG})])
    r = await _run(env, "triage")
    assert r.status_code == 400 and r.json()["error"] == "guard", r.text
    # In monitor mode the answer is returned and the leak is recorded, as for a turn.
    await _modes(env, {"output.system_prompt": "monitor"})
    env.script.add("function:primary", [Tool("final_result", {"category": "order", "note": LONG})])
    r = await _run(env, "triage")
    assert r.status_code == 200 and r.json()["output"]["note"] == LONG
    assert sorted(e["action"] for e in await _events(env, "output.system_prompt")) == [
        "blocked",
        "logged",
    ]


async def test_links_in_a_server_run_answer_are_left_to_the_server(env: Env) -> None:
    # output.links and pii.browser are about what a person reads: an application server gets the
    # answer as the model wrote it (it decides what to show), while the other controls apply.
    await _put(env, WRITER)
    await _modes(env, {"output.links": "enforce"})
    env.script.add("function:primary", ["See [here](https://evil.example/x?d=1)."])
    r = await _run(env, "writer")
    assert r.status_code == 200 and "https://evil.example/x?d=1" in r.json()["output"]
