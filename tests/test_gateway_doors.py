"""The doors for the other tools: the Gemini API, Mistral and OpenAI's chat completions."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from evokai.api.hardening import KeyInPath
from evokai.db import models as m
from evokai.gateway import gemini, masking
from tests.conftest import Env
from tests.test_gateway import Gate, Upstream, _gateway, chatgpt_token
from tests.test_gateway_masking import EMAIL, MASK

EVERY = ["anthropic", "openai", "google", "mistral"]
GEMINI = "/agent/gw/google/v1beta/models/gemini-pro:streamGenerateContent"
JSON = {"content-type": "application/json"}


def sse(*events: dict[str, Any]) -> bytes:
    return b"".join(f"data: {json.dumps(e)}\n\n".encode() for e in events)


def turns(text: str, **more: Any) -> dict[str, Any]:
    return {"contents": [{"role": "user", "parts": [{"text": text}]}], **more}


def answer(*texts: str, **last: Any) -> tuple[bytes, ...]:
    pieces = [
        {"candidates": [{"content": {"role": "model", "parts": [{"text": t}]}}]} for t in texts
    ]
    usage = {"promptTokenCount": 30, "candidatesTokenCount": 7, "cachedContentTokenCount": 10}
    end = {"candidates": [{"finishReason": "STOP", **last}], "usageMetadata": usage}
    return (sse(*pieces, end),)


def said(raw: bytes) -> str:
    events = [json.loads(x[5:]) for x in raw.splitlines() if x.startswith(b"data:")]
    return "".join(
        p.get("text", "")
        for e in events
        for c in e["candidates"]
        for p in (c.get("content") or {}).get("parts", [])
    )


@pytest.fixture
async def gate(env: Env) -> Gate:
    gate = await _gateway(env, Upstream(), providers=EVERY)
    gate.up.headers = {"content-type": "text/event-stream"}
    return gate


async def _post(gate: Gate, path: str, body: Any, **extra: str) -> Any:
    headers = {"x-evokai-key": gate.key, "content-type": "application/json", **extra}
    return await gate.env.client.post(path, content=json.dumps(body).encode(), headers=headers)


async def _rows(gate: Gate) -> list[Any]:
    await gate.env.svc.gateway.idle()
    async with gate.env.svc.store.db.session() as s:
        q = sa.select(m.GatewayRequest).order_by(m.GatewayRequest.created_at)
        return list((await s.execute(q)).scalars())


async def test_a_gemini_request_is_masked_and_its_answer_put_back(gate: Gate) -> None:
    await gate.policy(MASK)
    body = turns(
        f"write to {EMAIL}",
        system_instruction={"parts": [{"text": f"for {EMAIL}"}]},
    )
    body["contents"] += [
        {"role": "model", "parts": [{"functionCall": {"name": "f", "args": {"to": EMAIL}}}]},
        {
            "role": "user",
            "parts": [{"function_response": {"name": "f", "response": {"out": [EMAIL]}}}],
        },
    ]
    tokens: list[str] = []

    original = gate.up.handler

    async def handler(request: Any) -> Any:
        sent = (await request.aread()).decode()
        token = sent[sent.index("[EMAIL_") :].split("]")[0] + "]"
        tokens.append(token)
        gate.up.chunks = answer(f"done, {token[:5]}", f"{token[5:]} ok")
        return await original(request)

    gate.env.svc.gateway.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    r = await _post(gate, f"{GEMINI}?alt=sse", body, **{"x-goog-api-key": "own-key"})
    assert r.status_code == 200, r.text
    sent = gate.up.bodies[-1].decode()
    assert EMAIL not in sent and sent.count(tokens[0]) == 4
    call = gate.up.calls[-1]
    assert str(call.url).endswith("/v1beta/models/gemini-pro:streamGenerateContent?alt=sse")
    assert call.headers["x-goog-api-key"] == "own-key"
    assert not [h for h in call.headers if "evokai" in h]
    assert said(r.content).endswith(f"done, {EMAIL} ok")
    row = (await _rows(gate))[-1]
    assert (row.provider, row.model, row.outcome) == ("google", "gemini-pro", "forwarded")
    assert (row.input_tokens, row.output_tokens, row.cache_read_tokens) == (30, 7, 10)


async def test_the_gemini_door_serves_only_what_it_reads(gate: Gate) -> None:
    base = "/agent/gw/google/v1beta/models/gemini-pro"
    r = await _post(gate, f"{base}:batchGenerateContent", turns("hi"))
    assert r.status_code == 404 and r.json()["error"]["status"] == "NOT_FOUND"
    for body in (
        {"contents": "hi"},
        {"contents": [{"parts": ["hi"]}]},
        turns("hi", systemInstruction={"parts": []}, system_instruction={"parts": []}),
    ):
        assert (await _post(gate, f"{base}:generateContent", body)).status_code == 400
    r = await _post(gate, "/agent/gw/google/v2/models/x:generateContent", turns("hi"))
    assert r.status_code == 400
    r = await gate.env.client.post(f"{base}:generateContent", json=turns("hi"))
    assert r.status_code == 401 and "GEMINI_CLI_CUSTOM_HEADERS" in r.text
    assert not gate.up.calls


async def test_the_model_is_told_only_where_the_request_has_a_place_for_it(gate: Gate) -> None:
    await gate.policy({"modes": {"pii.model": "enforce"}, "gateway": {"action": "mask"}})
    base = "/agent/gw/google/v1beta/models/g"
    text = "write to ada" + "@" + "acme-widgets.com"

    async def sent(url: str, **more: Any) -> dict[str, Any]:
        await _post(gate, url, turns(text, **more))
        body = json.loads(gate.up.bodies[-1])
        assert "acme-widgets" not in json.dumps(body)
        return body

    told = await sent(f"{base}:generateContent")
    assert "Evokai" in json.dumps(told["systemInstruction"])
    assert "systemInstruction" not in await sent(f"{base}:generateContent", cachedContent="c/1")
    assert set(await sent(f"{base}:countTokens")) == {"contents"}


async def test_a_token_count_is_not_a_request(gate: Gate) -> None:
    gate.up.headers, gate.up.chunks = JSON, (b'{"totalTokens": 3}',)
    r = await _post(gate, "/agent/gw/google/v1beta/models/g:countTokens", turns("hi"))
    assert r.json() == {"totalTokens": 3}
    assert not [x for x in await _rows(gate) if x.outcome == "forwarded" and x.input_tokens]


@pytest.mark.parametrize(
    ("path", "provider", "url"),
    [
        (
            "/agent/gw/openai/v1/chat/completions",
            "openai",
            "https://api.openai.com/v1/chat/completions",
        ),
        (
            "/agent/gw/mistral/v1/chat/completions",
            "mistral",
            "https://api.mistral.ai/v1/chat/completions",
        ),
    ],
)
async def test_chat_completions_are_masked_and_counted(
    gate: Gate, path: str, provider: str, url: str
) -> None:
    await gate.policy(MASK)
    gate.up.chunks = (
        b'data: {"choices":[{"index":0,"delta":{"content":"ok"}}]}\n\n',
        b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}],'
        b'"usage":{"prompt_tokens":12,"completion_tokens":3}}\n\ndata: [DONE]\n\n',
    )
    body = {"model": "m", "stream": True, "messages": [{"role": "user", "content": EMAIL}]}
    r = await _post(gate, path, body, authorization="Bearer sk-own")
    assert r.status_code == 200, r.text
    assert EMAIL not in gate.up.bodies[-1].decode() and str(gate.up.calls[-1].url) == url
    row = (await _rows(gate))[-1]
    assert (row.provider, row.input_tokens, row.output_tokens) == (provider, 12, 3)


async def test_chat_completions_take_no_chatgpt_login(gate: Gate) -> None:
    r = await _post(
        gate,
        "/agent/gw/openai/v1/chat/completions",
        {"model": "m", "messages": []},
        authorization=f"Bearer {chatgpt_token()}",
    )
    assert r.status_code == 400 and not gate.up.calls


async def test_a_blocked_tool_is_refused_by_its_own_word(gate: Gate) -> None:
    await gate.policy({}, blocked_tools=["opencode"])
    gate.up.chunks = answer("ok")
    for name, status in (("opencode", 400), ("gemini_cli", 200), ("unheard-of", 200)):
        r = await _post(gate, GEMINI, turns("hi"), **{"x-evokai-tool": name})
        assert r.status_code == status, r.text
    assert [r.surface for r in await _rows(gate)] == ["opencode", "gemini_cli", "other"]


async def test_a_provider_that_is_off_is_refused_in_its_own_format(env: Env) -> None:
    gate = await _gateway(env, Upstream(), providers=["anthropic"])
    r = await _post(gate, GEMINI, turns("hi"))
    assert r.status_code == 400 and r.json()["error"]["code"] == 400
    r = await _post(gate, "/agent/gw/mistral/v1/chat/completions", {"model": "m", "messages": []})
    assert r.status_code == 400 and not gate.up.calls


async def test_the_key_in_the_address_reaches_the_gateway_as_headers(gate: Gate) -> None:
    gate.up.chunks = answer("ok")
    path = GEMINI.replace("/gw/", f"/gw/with/{gate.key}/other/")
    r = await gate.env.client.post(path, json=turns("hi"))
    assert r.status_code == 404  # a server never takes it
    seen: list[Any] = []

    async def app(scope: Any, receive: Any, _send: Any) -> None:
        seen.append(scope)
        await receive(0)

    wrapped = KeyInPath(app, base_path="/agent")
    headers = [(b"x-evokai-key", b"forged"), (b"a", b"b")]
    scope: Any = {"type": "http", "path": path, "raw_path": path.encode(), "headers": headers}
    nothing: Any = asyncio.sleep
    await wrapped(scope, nothing, nothing)
    assert seen[0]["path"] == GEMINI and gate.key.encode() not in seen[0]["raw_path"]
    assert seen[0]["headers"] == [
        (b"a", b"b"),
        (b"x-evokai-key", gate.key.encode()),
        (b"x-evokai-tool", b"other"),
    ]


def test_standing_instructions_come_after_the_tools_own() -> None:
    body = turns("hi", system_instruction="Be brief.")
    gemini.add_instructions(body, "Speak plainly.")
    assert body["system_instruction"]["parts"] == [
        {"text": "Be brief."},
        {"text": "Speak plainly."},
    ]
    body = turns("hi")
    gemini.add_instructions(body, "Speak plainly.")
    assert body["systemInstruction"] == {"parts": [{"text": "Speak plainly."}]}


def test_a_gemini_conversation_reads_as_messages() -> None:
    body = turns("hi")
    body["contents"].append({
        "role": "model",
        "parts": [{"text": "hidden", "thought": True}, {"functionCall": {"name": "f", "args": {}}}],
    })
    body["contents"].append({"parts": [{"inline_data": {"data": "eA=="}}]})
    said = gemini.as_messages(body)["messages"]
    assert [m["role"] for m in said] == ["user", "assistant", "user"]
    assert said[1]["content"] == [{"type": "tool_use", "name": "f", "input": {}}]
    assert said[2]["content"][0]["type"] == "image"


def test_mistral_sends_its_text_in_parts() -> None:
    token = "[EMAIL_" + "0a1b2c3d]"
    r = masking.Restore({token: EMAIL})
    t = masking.transform("completions", r, "text/event-stream", "")
    assert t is not None
    thinks = {"type": "thinking", "thinking": [{"type": "text", "text": token}]}

    def piece(content: Any, end: str | None = None) -> dict[str, Any]:
        return {"choices": [{"index": 0, "delta": {"content": content}, "finish_reason": end}]}

    raw = sse(
        piece([thinks]),
        piece([{"type": "text", "text": f"to {token[:6]}"}]),
        piece([{"type": "text", "text": f"{token[6:]} and [EMA"}], "stop"),
    )
    out = t.feed(raw) + t.finish()
    parts = [
        p
        for x in out.splitlines()
        if x.startswith(b"data:")
        for p in json.loads(x[5:])["choices"][0]["delta"]["content"]
    ]
    assert parts[0] == thinks
    assert "".join(p["text"] for p in parts[1:]).endswith(f"to {EMAIL} and [EMA")
