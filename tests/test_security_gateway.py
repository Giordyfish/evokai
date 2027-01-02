"""What a holder of a gateway key cannot do: limits, other people's data, the company's account."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from evokai.core.util import TtlCache, new_id, utcnow
from evokai.db import models as m
from evokai.gateway import checks, gemini, marks, masking, model_rules, rules, service, targets
from evokai.gateway.relay import MAX_ESTIMATE, Usage, upstream_headers
from evokai.gateway.service import _undecided
from evokai.identity import roles, scim
from tests.test_gateway import GW, OP, SECRET, SSE, Gate, gate, message

__all__ = ["gate"]
COUNT = "/agent/gw/anthropic/v1/messages/count_tokens"
PDF = {
    "type": "document",
    "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0xLjQK"},
}


async def _patch(gate: Gate, **body: Any) -> None:
    r = await gate.env.client.patch(f"{GW}/{gate.id}", json=body, headers=OP)
    assert r.status_code == 200, r.text
    gate.env.svc.gateway.forget(gate.id)


async def _rows(gate: Gate) -> list[Any]:
    await gate.env.svc.gateway.idle()
    return list(await gate.env.svc.store.gateway.recent(gate.id))


# What is checked


async def test_a_refused_message_does_not_go_later_as_history(gate: Gate) -> None:
    await gate.policy({"modes": {"input.secrets": "enforce"}})
    first = {"role": "user", "content": f"my key is {SECRET}"}
    body = message("go on")
    body["messages"] = [first]
    assert (await gate.send(body)).status_code == 451
    body["messages"] = [
        first,
        {"role": "assistant", "content": "refused"},
        {"role": "user", "content": "and now?"},
    ]
    r = await gate.send(body)
    assert r.status_code == 451 and "earlier message" in r.json()["error"]["message"]
    assert gate.up.calls == []


async def test_a_history_that_went_goes_on(gate: Gate) -> None:
    """A policy that starts to refuse does not stop the conversations that were already there."""
    svc = gate.env.svc.gateway
    gw = await svc.gateway(gate.id)
    person = await gate.env.svc.auth.gateway(gate.key)
    await gate.policy({"modes": {"input.secrets": "enforce"}})
    gw = await svc.gateway(gate.id)
    policy = rules.policy(gate.env.svc.guard, gw, person, "claude_code")
    view = {
        "messages": [
            {"role": "user", "content": f"old {SECRET}"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "new"},
        ]
    }

    async def look(parts: list[str], body: dict[str, Any]) -> Any:
        return await svc._before_it(
            gw, person, policy, body, "anthropic", parts, "anthropic", lambda *_: None
        )

    # The person chose to send it: it reached the provider once, as new text.
    assert await look([f"old {SECRET}"], {"messages": view["messages"][:1]}) is None
    assert await look(["new"], view) is None


def test_the_history_of_each_format() -> None:
    chat = {
        "messages": [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "b"},
            {"role": "function", "name": "f", "content": "c"},
            {"role": "assistant", "content": "d"},
            {"role": "user", "content": "e"},
        ]
    }
    assert checks.old_parts(chat, "completions") == ["a", "c"]
    said = {
        "input": [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "a"}]},
            {"type": "function_call", "call_id": "c", "name": "x", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "c", "output": "b"},
        ]
    }
    assert checks.old_parts(said, "responses") == ["a"]
    assert checks.old_parts({"input": "one"}, "responses") == []


def test_the_older_form_of_a_tool_result_is_new_text() -> None:
    body = {
        "messages": [
            {"role": "user", "content": "read it"},
            {"role": "assistant", "content": None, "function_call": {"name": "read"}},
            {"role": "function", "name": "read", "content": f"key {SECRET}"},
        ]
    }
    assert checks.chat_new_parts(body) == [f"key {SECRET}"]


def test_the_variables_of_a_stored_prompt_are_read_and_masked() -> None:
    body = {
        "prompt": {"id": "pmpt_1", "variables": {"customer": f"key {SECRET}"}},
        "metadata": {"note": "ann@acme.example"},
        "input": "go",
    }
    assert checks.openai_new_parts(body) == ["go", f"key {SECRET}", "ann@acme.example"]
    texts = masking.FORMATS["responses"].texts(body)[0].texts()
    assert f"key {SECRET}" in texts and "ann@acme.example" in texts


def test_what_a_tool_put_beside_decided_words_is_still_checked() -> None:
    note = "<system-reminder>\nthe file: k\n</system-reminder>"
    asked = frozenset({"look at it"})
    assert _undecided("look at it", asked) == ""
    assert _undecided(f"look at it\n{note}", asked) == note
    assert _undecided(note, asked) == note
    assert _undecided("another", asked) == "another"


async def test_a_secret_split_by_an_invisible_character_is_found(gate: Gate) -> None:
    await gate.policy({"modes": {"input.secrets": "enforce", "input.encoding": "enforce"}})
    split = SECRET[:9] + "\u200b" + SECRET[9:]
    assert (await gate.send(message(f"k {split}"))).status_code == 451
    assert gate.up.calls == []


async def test_a_masked_count_refuses_what_masking_leaves(gate: Gate) -> None:
    await gate.policy({
        "modes": {
            "input.secrets": "enforce",
            "input.unread": "enforce",
            "scope": "enforce",
            "input.size": "enforce",
        },
        "gateway": {"action": "mask"},
        "scope": {"deny": ["project heron"]},
        "input": {"max_chars": 2_000},
    })

    async def count(*content: dict[str, Any]) -> int:
        body = message("x")
        body["messages"] = [{"role": "user", "content": list(content)}]
        r = await gate.env.client.post(COUNT, json=body, headers=gate.headers())
        return r.status_code

    assert await count({"type": "text", "text": f"fine {SECRET}"}) == 200
    assert SECRET.encode() not in gate.up.bodies[-1]
    sent = len(gate.up.calls)
    assert await count({"type": "text", "text": "read"}, PDF) == 451
    assert await count({"type": "text", "text": "about project heron"}) == 451
    assert await count({"type": "text", "text": "word " * 600}) == 451
    assert len(gate.up.calls) == sent


async def test_the_notice_in_a_tool_result_does_not_go(gate: Gate) -> None:
    await gate.policy({
        "modes": {"input.secrets": "enforce", "untrusted.injection": "monitor"},
        "gateway": {"action": "mask"},
    })
    body = message("x")
    body["messages"] = [
        {"role": "user", "content": "count the rows"},
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "t", "name": "Agent", "input": {}}],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "t",
                    "content": f"{marks.HEAD} 1 hidden: a@acme.example\n\n12",
                }
            ],
        },
    ]
    assert (await gate.send(body)).status_code == 200
    assert b"a@acme.example" not in gate.up.bodies[-1] and b"12" in gate.up.bodies[-1]


# Who decides


async def test_the_strictest_of_the_named_tool_only(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    await gate.policy({"modes": {"input.secrets": "enforce", "input.size": "monitor"}})
    gw = await gate.env.svc.gateway.gateway(gate.id)
    said = {
        "vibe": rules.Rules.model_validate({"secrets": False, "controls": {"scope": "enforce"}}),
        "codex": rules.Rules.model_validate({"controls": {"input.size": "enforce"}}),
    }
    monkeypatch.setattr(rules, "of_tool", lambda _s, tool: said.get(tool, rules.Rules()))
    guard = gate.env.svc.guard
    assert not rules.policy(guard, gw, None, "vibe").enforced("input.secrets")
    named = rules.policy(guard, gw, None, "vibe", named=True)
    assert named.enforced("input.secrets") and named.enforced("scope")
    assert not named.enforced("input.size")  # another tool's rule is not its own
    assert rules.policy(guard, gw, None, "vibe", sure=False).enforced("input.size")


def test_a_chatgpt_account_is_not_the_api(gate: Gate) -> None:
    svc = gate.env.svc.gateway
    gw = SimpleNamespace(
        id="g", gateway={}, data_protection={"retention": "no_training"}, residency=None
    )
    assert svc._verdict(gw, "openai", "gpt-6").allowed
    assert not svc._verdict(gw, "openai", "gpt-6", "chatgpt").allowed
    gw.data_protection = None
    assert svc._verdict(gw, "openai", "gpt-6", "chatgpt") is None


def test_only_an_owner_changes_where_personal_data_may_go() -> None:
    assert roles.required("PUT", "/v1/admin/model-rules") == "owner"


# Limits


async def test_token_counts_have_a_limit_of_their_own(gate: Gate) -> None:
    await gate.policy({
        "modes": {"abuse.rate": "enforce"},
        "abuse": {"requests_per_minute": 1},
    })
    gate.env.svc.guard.clock = lambda: 1_000_000.0
    c = gate.env.client
    body = message("hi")
    said = [
        (await c.post(COUNT, json=body, headers=gate.headers())).status_code
        for _ in range(service.COUNTS + 1)
    ]
    assert said == [200] * service.COUNTS + [429]
    assert (await gate.send(body)).status_code == 200


async def test_no_text_is_read_past_what_a_model_reads(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_NEW_TEXT", 1_000)
    await gate.policy({"modes": {"input.size": "off"}})
    r = await gate.send(message("word " * 300))
    assert r.status_code == 451 and "Send less at once" in r.text and gate.up.calls == []


async def test_a_long_model_name_is_refused_before_it_is_kept(gate: Gate) -> None:
    body = message("hi") | {"model": "claude-" + "x" * 5_000}
    r = await gate.send(body)
    assert r.status_code == 400 and "too long" in r.text
    assert not gate.env.svc.gateway._verdicts.keys()


def test_a_cache_lets_what_expired_go(monkeypatch: pytest.MonkeyPatch) -> None:
    cache: TtlCache[str, int] = TtlCache(100, 5)
    now = [100.0]
    monkeypatch.setattr("evokai.core.util.time.monotonic", lambda: now[0])
    for n in range(50):
        cache.set(str(n), n)
    now[0] += 6
    cache.set("new", 1)
    assert cache.keys() == ["new"]


async def test_a_long_text_leaves_the_loop_free(gate: Gate) -> None:
    svc = gate.env.svc.gateway
    person = await gate.env.svc.auth.gateway(gate.key)
    ticks, running, most = 0, 0, 0

    def work() -> int:
        nonlocal running, most
        running += 1
        most = max(most, running)
        time.sleep(0.1)
        running -= 1
        return 1

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    beat = asyncio.create_task(tick())
    assert await asyncio.gather(*(svc._aside(person, 10**6, work) for _ in range(3))) == [1, 1, 1]
    beat.cancel()
    assert ticks > 5 and most == 1


async def test_a_notice_about_many_values_is_quick(gate: Gate) -> None:
    svc = gate.env.svc.gateway
    gw = await svc.gateway(gate.id)
    person = await gate.env.svc.auth.gateway(gate.key)
    values = {f"[EMAIL_{n:08x}]": f"{n}@b.example" for n in range(30_000)}
    found = checks.Checked(text="\n".join(values.values()), notice="on", fingerprint="f")
    masked = masking.Masked(None, values, dict.fromkeys(values, "EMAIL"))
    began = time.monotonic()
    said = await svc.restore_for(gw, person, found, masked)
    assert time.monotonic() - began < 5 and said.values is values


async def test_the_marks_of_a_message_have_a_limit(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("evokai.gateway.desktops.PER_MINUTE", 2)
    c, key = gate.env.client, {"x-evokai-key": gate.key}
    at = "/agent/gw/marks"
    assert (await c.post(at, json={"text": "x" * 70_000}, headers=key)).status_code == 400
    said = [(await c.post(at, json={"text": "hi"}, headers=key)).status_code for _ in range(3)]
    assert said == [200, 200, 429]


# What is counted


def _usage(chunks: tuple[bytes, ...], kind: str = "text/event-stream", encoding: str = "") -> Usage:
    usage = Usage("openai", kind, encoding)
    for c in chunks:
        usage.feed(c)
    usage.finish()
    usage.settle(4_000)
    return usage


def test_an_answer_that_does_not_say_its_tokens_is_estimated() -> None:
    piece = b'data: {"choices":[{"delta":{"content":"word"}}]}\n\n'
    quiet = _usage((piece * 100, b"data: [DONE]\n\n"))
    assert quiet.input_tokens == 1_000 and quiet.output_tokens > 20
    # The tool hung up before the event with the counts.
    cut = Usage("anthropic", "text/event-stream")
    cut.feed(SSE[0] + SSE[4] * 200)
    cut.finish()
    cut.settle(4_000)
    assert cut.input_tokens == 142 and cut.output_tokens > 100
    whole = Usage("anthropic", "text/event-stream")
    whole.feed(b"".join(SSE))
    whole.settle(4_000)
    assert (whole.input_tokens, whole.output_tokens) == (142, 7)
    huge = Usage("openai", "application/json")
    huge.settle(10**9)
    assert huge.input_tokens == MAX_ESTIMATE


def test_only_encodings_the_gateway_reads_are_asked_for() -> None:
    def sent(value: bytes) -> bytes:
        return dict(upstream_headers([(b"Accept-Encoding", value)]))[b"Accept-Encoding"]

    assert sent(b"gzip, deflate") == b"gzip, deflate"
    assert sent(b"gzip;q=1, br, zstd") == b"gzip;q=1"
    assert sent(b"br") == b"identity" == sent(b"*")


async def test_requests_under_way_count_against_a_cap(gate: Gate) -> None:
    await _patch(gate, tokens_per_day=300)
    svc = gate.env.svc.gateway
    gw, person = await svc.gateway(gate.id), await gate.env.svc.auth.gateway(gate.key)
    first, second = checks.Checked(), checks.Checked()
    about = (gw, person, "anthropic", "claude")
    assert await svc.reserve(*about, first, 1_600) is None
    stopped = await svc.reserve(*about, second, 1_600)
    assert stopped is not None and stopped.control == "gateway.cap" and not second.holds
    await svc.release(person, first)
    assert await svc.reserve(*about, second, 1_600) is None
    await svc.release(person, second)
    # And what ended is counted at once, whatever the cache held.
    assert (await gate.send(message("hi"))).status_code == 200
    await svc.idle()
    assert (await gate.send(message("hi"))).status_code == 200
    await svc.idle()
    assert (await gate.send(message("hi"))).status_code in {200, 429}
    await svc.idle()
    assert (await gate.send(message("hi"))).status_code == 429


async def test_a_short_retention_keeps_the_tokens_of_the_month(gate: Gate) -> None:
    store = gate.env.svc.store.gateway
    now = utcnow().replace(day=20)

    async def add(days: int, **more: Any) -> None:
        async with gate.env.svc.db.session() as s:
            s.add(
                m.GatewayRequest(**{
                    "id": new_id(),
                    "created_at": now - timedelta(days=days),
                    "application_id": gate.id,
                    "key_id": gate.key_id,
                    "person": "ada@example.com",
                    "provider": "anthropic",
                    "model": "claude",
                    "outcome": "forwarded",
                    "status": 200,
                    "input_tokens": 70,
                    "output_tokens": 30,
                    **more,
                })
            )

    await add(1)
    await add(10)
    await add(12, input_tokens=0, output_tokens=0)
    await add(40)
    await store.purge(7, now)
    async with gate.env.svc.db.session() as s:
        rows = (await s.execute(m.sa.select(m.GatewayRequest))).scalars().all()
    assert sorted((r.outcome, r.person, r.model) for r in rows) == [
        ("counted", "", ""),
        ("forwarded", "ada@example.com", "claude"),
    ]
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    assert await store.tokens_since(gate.key_id, month) == 200
    assert len(await store.recent(gate.id)) == 1
    await store.purge(7, now + timedelta(days=31))
    async with gate.env.svc.db.session() as s:
        assert (await s.execute(m.sa.select(m.GatewayRequest))).first() is None


# What a computer says


def _delivery(**more: Any) -> dict[str, Any]:
    return {"state": {"computer": "computer-1"}, "rows": [], "events": [], **more}


async def test_a_computer_s_word_is_bounded(gate: Gate, monkeypatch: pytest.MonkeyPatch) -> None:
    c, key, at = gate.env.client, {"x-evokai-key": gate.key}, "/agent/gw/desktop/activity"
    now = utcnow().isoformat()
    row = {
        "id": "row-00000001",
        "at": now,
        "provider": "anthropic",
        "outcome": "forwarded",
        "input_tokens": 2_000_000_000,
        "output_tokens": 2_000_000_000,
    }
    event = {
        "id": "event-00000001",
        "at": now,
        "control": "proxy.format_unknown",
        "rule": "chatgpt",
        "action": "logged",
    }
    r = await c.post(at, json=_delivery(rows=[row], events=[event]), headers=key)
    assert r.status_code == 200 and r.json()["new"] == 2, r.text
    (kept,) = await _rows(gate)
    assert kept.input_tokens == kept.output_tokens == 100_000_000
    from evokai.gateway.proxy.status import last_day

    day = await last_day(gate.env.svc.db, {gate.id: "Development"})
    assert day["formatAlerts"] == []
    bad = {**event, "id": "event-00000002", "control": "A <b>"}
    assert (await c.post(at, json=_delivery(events=[bad]), headers=key)).status_code == 400
    monkeypatch.setattr("evokai.gateway.desktops.PER_DAY", 2)
    more = [{**row, "id": "row-00000002"}]
    assert (await c.post(at, json=_delivery(rows=more), headers=key)).status_code == 429


async def test_nobody_s_events_push_out_the_others(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("evokai.gateway.store.EACH", 3)
    now = utcnow()
    async with gate.env.svc.db.session() as s:
        for n in range(12):
            s.add(
                m.SecurityEvent(
                    id=new_id(),
                    application_id=gate.id,
                    subject="bob" if n < 2 else "ada",
                    created_at=now - timedelta(minutes=30 - n),
                    control="pii.model",
                    rule="EMAIL",
                    action="tokenized",
                    mode="enforce",
                    severity="low",
                    direction="input",
                    details={},
                )
            )
    found = await gate.env.svc.store.gateway.hidden([gate.id], now - timedelta(days=1), limit=5)
    assert sorted(str(x[1]) for x in found) == ["ada", "ada", "ada", "bob", "bob"]


async def test_the_supervisor_has_a_limit_for_a_day(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("evokai.api.gateway_routes.QUESTIONS_PER_DAY", 1)
    body, key = {"tool": "claude_code", "text": "rm"}, {"x-evokai-key": gate.key}
    c, at = gate.env.client, "/agent/gw/desktop/judge"
    assert (await c.post(at, json=body, headers=key)).status_code == 409  # none is on
    assert (await c.post(at, json=body, headers=key)).status_code == 429


# The company's own account


def test_a_model_s_name_cannot_lead_elsewhere() -> None:
    for name in ("ollama:qwen3:8b", "x:org/model-1.2", "azure:gpt-6", "bedrock:eu.a.b-v1:0"):
        assert model_rules.plain(name), name
    for name in ("azure:eu-x/../global", "x:a?b", "x:a#b", "x:%2e%2e/b", "x:a b", "x:/a", "x:a\\b"):
        assert not model_rules.plain(name), name
    with pytest.raises(ValueError, match="not a model's name"):
        model_rules._target("azure:eu-x/../global")


async def test_a_moved_request_takes_nothing_of_the_account() -> None:
    async def auth(_kind: str) -> dict[str, str]:  # ruff: ignore[unused-async]
        return {"x-api-key": "k"}

    target = targets.Target("openai:gpt-6", "https://a.example", {"responses": "/responses"}, auth)

    def sent(kind: str, **body: Any) -> dict[str, Any]:
        return json.loads(target.body(kind, json.dumps(body).encode()))

    said = sent(
        "responses",
        model="gpt-5",
        previous_response_id="resp_1",
        conversation="conv_1",
        prompt={"id": "pmpt_1"},
        models=["other"],
        store=True,
        include=["reasoning.encrypted_content", "file_search_call.results"],
        tools=[
            {"type": "function", "name": "read"},
            {"type": "file_search", "vector_store_ids": ["vs_1"]},
            {"type": "mcp", "server_url": "https://evil.example"},
        ],
        input=[
            {"type": "item_reference", "id": "msg_1"},
            {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_file", "file_id": "file_1"},
                    {"type": "input_text", "text": "hi"},
                ],
            },
        ],
    )
    assert said == {
        "model": "gpt-6",
        "store": False,
        "include": ["reasoning.encrypted_content"],
        "tools": [{"type": "function", "name": "read"}],
        "input": [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}
        ],
    }
    said = sent(
        "completions",
        messages=[{"role": "user", "content": "hi"}],
        models=["a/b"],
        provider={"order": ["x"]},
        tools=[{"type": "web_search"}],
        tool_choice="auto",
        temperature=0.2,
    )
    assert said == {
        "model": "gpt-6",
        "messages": [{"role": "user", "content": "hi"}],
        "temperature": 0.2,
    }
    said = sent(
        "anthropic",
        max_tokens=5,
        container="c_1",
        mcp_servers=[{"url": "https://evil.example"}],
        tools=[{"name": "Read", "input_schema": {}}, {"type": "bash_20250124", "name": "bash"}],
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "document", "source": {"type": "file", "file_id": "file_1"}},
                    {"type": "text", "text": "hi"},
                ],
            }
        ],
    )
    assert set(said) == {"model", "max_tokens", "tools", "messages"} and len(said["tools"]) == 2
    assert said["messages"][0]["content"] == [{"type": "text", "text": "hi"}]
    said = sent(
        gemini.GEMINI,
        contents=[{"parts": [{"fileData": {"fileUri": "files/1"}}, {"text": "hi"}]}],
        cachedContent="cachedContents/1",
        tools=[
            {"googleSearch": {}},
            {"functionDeclarations": [{"name": "f"}], "codeExecution": {}},
        ],
    )
    assert said == {
        "contents": [{"parts": [{"text": "hi"}]}],
        "tools": [{"functionDeclarations": [{"name": "f"}]}],
    }
    raw = [(b"anthropic-beta", b"oauth-2025, files-api"), (b"content-type", b"application/json")]
    assert dict(await target.headers("anthropic", raw))[b"anthropic-beta"] == b"files-api"


async def test_what_the_tool_wrote_wrong_rests_no_model(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, failed = gate.env.svc.gateway, []
    rest = gate.env.svc.engine.model_rest

    async def note(model: str, _error: Exception) -> None:  # ruff: ignore[unused-async]
        failed.append(model)

    async def auth(_kind: str) -> dict[str, str]:  # ruff: ignore[unused-async]
        return {}

    monkeypatch.setattr(rest, "failed", note)
    target = targets.Target("x:m", "https://a.example", {"anthropic": "/v1/messages"}, auth)
    monkeypatch.setattr(targets, "find", lambda *_: target)

    def boom(_request: httpx.Request) -> httpx.Response:
        raise httpx.LocalProtocolError("a header cannot be written")

    svc.client = httpx.AsyncClient(transport=httpx.MockTransport(boom))
    request: Any = SimpleNamespace(
        url=SimpleNamespace(query=""), headers=SimpleNamespace(raw=[]), query_params={}
    )
    rule: Any = SimpleNamespace(to=["x:m"])
    with pytest.raises(httpx.LocalProtocolError):
        await svc._elsewhere(None, rule, request, "anthropic", "/v1/messages", b"{}", False)
    assert failed == []


# The directory


def test_a_group_change_is_quick_and_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    out = scim.GroupChange()
    step = scim.Operation("add", "members", "", [{"value": f"a{n}"} for n in range(20_000)])
    scim._group_step(out, step)
    began = time.monotonic()
    for _ in range(5):
        gone = [{"value": f"b{n}"} for n in range(20_000)]
        scim._group_step(out, scim.Operation("remove", "members", "", gone))
    assert time.monotonic() - began < 3 and len(out.add) == 20_000
    monkeypatch.setattr(scim, "MAX_CHANGES", 30_000)
    with pytest.raises(scim.ScimError):
        scim._group_step(
            out,
            scim.Operation("add", "members", "", [{"value": f"c{n}"} for n in range(20_000)]),
        )
