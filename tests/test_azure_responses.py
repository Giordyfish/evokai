"""Azure OpenAI over the Responses API (an agent's ``azure_api: responses``).

No Azure account is used: the deployment is a mock transport that answers like the Azure OpenAI
Responses API (events shaped from a real ``/openai/responses`` stream of a GPT-6 model with
function tools and encrypted reasoning).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel

from evokai.agents.definitions import AgentDef
from evokai.core.errors import ConfigError
from evokai.llm import catalog
from evokai.llm import providers as pc
from evokai.llm.catalog import ModelCatalog
from evokai.llm.prices import call_cost_micro_usd
from tests.conftest import AGENTS_YAML, make_env

REGION = "eu-north-1"
ENDPOINT = "https://res.openai.azure.com"


def _yaml(**agent: str) -> str:
    out = AGENTS_YAML.replace('model: "function:primary"', f'model: "{agent["model"]}"')
    out = out.replace('models: ["function:other"]', "models: []")
    out = out.replace('fallbacks: ["function:backup"]', f"fallbacks: {agent['fallbacks']}")
    return out.replace(
        "    max_tool_calls_per_turn: 4\n",
        "    max_tool_calls_per_turn: 4\n"
        f"    azure_api: {agent.get('api', 'responses')}\n"
        f"    model_settings: {agent.get('settings', '{openai_reasoning_effort: low}')}\n",
    )


def _response(rid: str, model: str, status: str = "in_progress", **more: Any) -> dict[str, Any]:
    return {
        "id": rid,
        "object": "response",
        "created_at": 1,
        "status": status,
        "model": model,
        "output": [],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        **more,
    }


def _usage(inp: int, out: int, reasoning: int, cached: int = 0) -> dict[str, Any]:
    return {
        "input_tokens": inp,
        "input_tokens_details": {"cached_tokens": cached},
        "output_tokens": out,
        "output_tokens_details": {"reasoning_tokens": reasoning},
        "total_tokens": inp + out,
    }


def _sse(events: list[dict[str, Any]]) -> bytes:
    return b"".join(
        f"event: {e['type']}\ndata: {json.dumps({**e, 'sequence_number': i})}\n\n".encode()
        for i, e in enumerate(events)
    )


def _tool_step(rid: str, model: str, encrypted: str, args: str) -> list[dict[str, Any]]:
    """A step that reasons, then calls ``orders_month``."""
    reasoning = {
        "id": f"rs_{rid}",
        "type": "reasoning",
        "summary": [],
        "content": [],
        "encrypted_content": encrypted,
    }
    call = {
        "id": f"fc_{rid}",
        "type": "function_call",
        "call_id": f"call_{rid}",
        "name": "orders_month",
        "arguments": args,
        "status": "completed",
    }
    return [
        {"type": "response.created", "response": _response(rid, model)},
        {"type": "response.output_item.added", "output_index": 0, "item": reasoning},
        {"type": "response.output_item.done", "output_index": 0, "item": reasoning},
        {
            "type": "response.output_item.added",
            "output_index": 1,
            "item": {**call, "arguments": "", "status": "in_progress"},
        },
        {
            "type": "response.function_call_arguments.delta",
            "item_id": call["id"],
            "output_index": 1,
            "delta": args,
        },
        {
            "type": "response.function_call_arguments.done",
            "item_id": call["id"],
            "output_index": 1,
            "arguments": args,
        },
        {"type": "response.output_item.done", "output_index": 1, "item": call},
        {
            "type": "response.completed",
            "response": _response(
                rid, model, "completed", output=[reasoning, call], usage=_usage(900, 120, 100)
            ),
        },
    ]


def _text_step(rid: str, model: str, words: list[str]) -> list[dict[str, Any]]:
    """A step that answers with text, streamed word by word."""
    text = "".join(words)
    item = {"id": f"msg_{rid}", "type": "message", "role": "assistant", "status": "completed"}
    part = {"type": "output_text", "text": text, "annotations": []}
    at = {"item_id": item["id"], "output_index": 0, "content_index": 0}
    done = {**item, "content": [part]}
    return [
        {"type": "response.created", "response": _response(rid, model)},
        {"type": "response.output_item.added", "output_index": 0, "item": {**item, "content": []}},
        {"type": "response.content_part.added", **at, "part": {**part, "text": ""}},
        *({"type": "response.output_text.delta", **at, "delta": w} for w in words),
        {"type": "response.output_text.done", **at, "text": text},
        {"type": "response.content_part.done", **at, "part": part},
        {"type": "response.output_item.done", "output_index": 0, "item": done},
        {
            "type": "response.completed",
            "response": _response(
                rid, model, "completed", output=[done], usage=_usage(1100, 40, 30, cached=1024)
            ),
        },
    ]


class FakeAzure:
    """The Azure OpenAI deployments: each request takes the next scripted answer of its model."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.bodies: list[dict[str, Any]] = []
        self.answers: dict[str, list[Any]] = {}

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        body = json.loads(request.content)
        self.bodies.append(body)
        answer = self.answers[body["model"]].pop(0)
        if isinstance(answer, int):
            return httpx2.Response(
                answer,
                json={"error": {"code": "429", "message": "Rate limit is exceeded."}},
                headers={"retry-after-ms": "1"},
            )
        if not body.get("stream"):
            return httpx2.Response(200, json=answer[-1]["response"])
        return httpx2.Response(
            200, content=_sse(answer), headers={"content-type": "text/event-stream"}
        )


@pytest.fixture
def azure_env(monkeypatch: pytest.MonkeyPatch) -> FakeAzure:
    fake = FakeAzure()
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", ENDPOINT)
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_VERSION", "2025-04-01-preview")
    monkeypatch.setattr(
        catalog, "_model_http", httpx2.AsyncClient(transport=httpx2.MockTransport(fake.handler))
    )
    return fake


def _cat(tmp_path: Path, extra: str | None = None) -> ModelCatalog:
    providers = None
    if extra is not None:
        f = tmp_path / "providers.yaml"
        f.write_text(extra, encoding="utf-8")
        providers = pc.ProviderCatalog.load(f, REGION)
    return ModelCatalog(["azure:*", "bedrock:*"], REGION, providers=providers)


def test_the_catalog_builds_azure_models_on_either_api(
    tmp_path: Path, azure_env: FakeAzure
) -> None:
    del azure_env
    cat = _cat(tmp_path)
    responses = cat.get("azure:gpt-6-luna", "responses")
    assert isinstance(responses, OpenAIResponsesModel)
    assert cat.get("azure:gpt-6-luna", "responses") is responses
    # Chat Completions stays the default, a model of its own.
    assert isinstance(cat.get("azure:gpt-6-luna"), OpenAIChatModel)
    # Other providers ignore the option.
    bedrock = cat.get("bedrock:eu.anthropic.claude-haiku-4-5-20251001-v1:0", "responses")
    assert bedrock is cat.get("bedrock:eu.anthropic.claude-haiku-4-5-20251001-v1:0")


def test_a_declared_endpoint_connects_the_responses_api_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AZURE_OPENAI_ENDPOINT", raising=False)
    monkeypatch.setenv("OUR_AZURE_KEY", "k")
    cat = _cat(
        tmp_path,
        """
providers:
  - id: azure
    title: Azure OpenAI
    endpoints:
      - id: ours
        like: azure-datazone-eu
        models: ["azure:*"]
        api: azure
        api_key_env: OUR_AZURE_KEY
        base_url: https://ours.openai.azure.com/openai/v1
        declared_by: operator
""",
    )
    model = cat.get("azure:gpt-6-luna", "responses")
    assert isinstance(model, OpenAIResponsesModel)
    assert model.base_url == "https://ours.openai.azure.com/openai/v1/"


def test_without_an_endpoint_the_error_says_what_to_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AZURE_OPENAI_ENDPOINT", raising=False)
    with pytest.raises(ConfigError, match="AZURE_OPENAI_ENDPOINT"):
        _cat(tmp_path).get("azure:gpt-6-luna", "responses")


def test_an_endpoint_of_another_api_is_never_bypassed(tmp_path: Path, azure_env: FakeAzure) -> None:
    del azure_env
    cat = _cat(
        tmp_path,
        """
providers:
  - id: azure
    title: Azure OpenAI
    endpoints:
      - id: elsewhere
        models: ["azure:*"]
        api: openai-compatible
        base_url: https://elsewhere.example/v1
        declared_by: operator
""",
    )
    with pytest.raises(ConfigError, match="openai-compatible"):
        cat.get("azure:gpt-6-luna", "responses")


def test_a_v1_endpoint_ignores_the_api_version_variable(
    tmp_path: Path, azure_env: FakeAzure, monkeypatch: pytest.MonkeyPatch
) -> None:
    del azure_env
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", f"{ENDPOINT}/openai/v1")
    model = _cat(tmp_path).get("azure:gpt-6-luna", "responses")
    assert model.base_url == f"{ENDPOINT}/openai/v1/"


def test_a_deployment_named_apart_from_its_model_is_logged(
    tmp_path: Path, azure_env: FakeAzure, caplog: pytest.LogCaptureFixture
) -> None:
    del azure_env
    cat = _cat(tmp_path)
    cat.get("azure:gpt-6-luna", "responses")
    assert "azure_responses_unknown_reasoning" not in caplog.text
    cat.get("azure:luna-prod", "responses")
    assert "azure_responses_unknown_reasoning" in caplog.text


def test_the_option_keeps_older_agents_on_their_version() -> None:
    base = {"name": "a", "instructions": "x", "model": "azure:gpt-6-luna"}
    plain = AgentDef.model_validate(base)
    assert plain.azure_api == "chat"
    assert "azure_api" not in plain.content()
    chat = AgentDef.model_validate({**base, "azure_api": "chat"})
    assert chat.content() == plain.content()
    assert AgentDef.model_validate({**base, "azure_api": "responses"}).content() != plain.content()
    with pytest.raises(ValueError):
        AgentDef.model_validate({**base, "azure_api": "assistants"})


def _items(body: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [i for i in body["input"] if isinstance(i, dict) and i.get("type") == kind]


async def test_a_tool_turn_with_reasoning_over_several_steps(
    tmp_path: Path, azure_env: FakeAzure
) -> None:
    fake = azure_env
    fake.answers["gpt-6-luna"] = [
        _tool_step("one", "gpt-6-luna", "enc-one", '{"period": "2026-10"}'),
        _tool_step("two", "gpt-6-luna", "enc-two", '{"period": "2026-11"}'),
        _text_step("three", "gpt-6-luna", ["Ventiquattro ", "ordini ", "al mese."]),
    ]
    yaml = _yaml(model="azure:gpt-6-luna", fallbacks='["azure:gpt-5.4-mini"]')
    async with make_env(tmp_path, agents_yaml=yaml, models=None) as env:
        env.svc.catalog.allow.append("azure:*")
        recorded: list[tuple[str, Any, int]] = []
        original = env.svc.engine.record_call

        async def spy(scope: Any, **kw: Any) -> int:
            cost = await original(scope, **kw)
            recorded.append((kw["model"], kw["response"], cost))
            return cost

        env.svc.engine.record_call = spy
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Ordini di ottobre e novembre?")

    # Three model calls, two tools, the answer streamed delta by delta.
    assert [c[0] for c in env.mcp.calls if c[0] == "orders_month"] == ["orders_month"] * 2
    deltas = [e["delta"] for e in ev if e["type"] == "text"]
    assert "".join(deltas) == "Ventiquattro ordini al mese."
    assert len(deltas) >= 3
    assert ev[-1]["type"] == "done"

    assert len(fake.bodies) == 3
    for request, body in zip(fake.requests, fake.bodies, strict=True):
        # The Responses API of the dated endpoint, with the resource's key.
        assert request.url.path == "/openai/responses"
        assert request.url.params["api-version"] == "2025-04-01-preview"
        assert request.headers["api-key"] == "test-key"
        assert body["stream"] is True
        # Nothing stored, nothing chained: the whole history every time.
        assert body["store"] is False
        assert "previous_response_id" not in body and "conversation" not in body
        assert "reasoning.encrypted_content" in body["include"]
        assert body["reasoning"]["effort"] == "low"
        assert {t["name"] for t in body["tools"]} >= {"orders_month"}

    # The reasoning of every step that called tools goes back, encrypted, with its call.
    first, second, third = fake.bodies
    assert not _items(first, "reasoning")
    assert [r["encrypted_content"] for r in _items(second, "reasoning")] == ["enc-one"]
    assert [r["encrypted_content"] for r in _items(third, "reasoning")] == ["enc-one", "enc-two"]
    assert [o["call_id"] for o in _items(third, "function_call_output")] == [
        "call_one",
        "call_two",
    ]
    # Each reasoning item is followed by the call it led to (Azure accepts the call without its
    # fc_ id when nothing is stored: measured live on a GPT-6 deployment).
    items = [i for i in third["input"] if isinstance(i, dict)]
    for at, item in enumerate(items):
        if item.get("type") == "reasoning":
            assert items[at + 1]["type"] == "function_call"
            assert items[at + 1]["call_id"] == f"call_{item['id'].removeprefix('rs_')}"
    assert any(m.get("role") == "user" for m in third["input"] if isinstance(m, dict))

    # Usage and cost: reasoning tokens are output tokens, cached tokens are read from the usage.
    assert [r[0] for r in recorded] == ["azure:gpt-6-luna"] * 3
    tool_usage = recorded[0][1].usage
    assert tool_usage.output_tokens == 120
    assert tool_usage.details.get("reasoning_tokens") == 100
    assert recorded[2][1].usage.cache_read_tokens == 1024
    for model, response, cost in recorded:
        assert cost == call_cost_micro_usd(model, response.usage) > 0
    without_reasoning = recorded[0][1].usage.__class__(input_tokens=900, output_tokens=20)
    assert recorded[0][2] > call_cost_micro_usd("azure:gpt-6-luna", without_reasoning)


async def test_the_next_turn_sends_no_reasoning_of_the_turn_before(
    tmp_path: Path, azure_env: FakeAzure
) -> None:
    fake = azure_env
    fake.answers["gpt-6-luna"] = [
        _tool_step("one", "gpt-6-luna", "enc-one", '{"period": "2026-11"}'),
        _text_step("two", "gpt-6-luna", ["Ventiquattro."]),
        _text_step("three", "gpt-6-luna", ["Prego."]),
    ]
    yaml = _yaml(model="azure:gpt-6-luna", fallbacks="[]")
    async with make_env(tmp_path, agents_yaml=yaml, models=None) as env:
        env.svc.catalog.allow.append("azure:*")
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Ordini di novembre?")
        conversation = next(e for e in ev if e.get("conversationId"))["conversationId"]
        await env.settled(conversation)
        ev2 = await env.chat(tok["token"], text="Grazie", conversationId=conversation)
    assert "".join(e["delta"] for e in ev2 if e["type"] == "text") == "Prego."
    last = fake.bodies[-1]
    assert last["store"] is False
    # A finished step's reasoning stays out of the history (stored blocks only).
    assert not _items(last, "reasoning")
    assert [o["call_id"] for o in _items(last, "function_call_output")] == ["call_one"]


async def test_a_rate_limited_model_falls_back_on_the_same_api(
    tmp_path: Path, azure_env: FakeAzure
) -> None:
    fake = azure_env
    fake.answers["gpt-6-luna"] = [429, 429, 429]
    fake.answers["gpt-5.4-mini"] = [_text_step("one", "gpt-5.4-mini", ["Eccomi."])]
    yaml = _yaml(model="azure:gpt-6-luna", fallbacks='["azure:gpt-5.4-mini"]')
    async with make_env(tmp_path, agents_yaml=yaml, models=None) as env:
        env.svc.catalog.allow.append("azure:*")
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Ciao")
    assert "".join(e["delta"] for e in ev if e["type"] == "text") == "Eccomi."
    assert fake.answers["gpt-6-luna"] == []
    last = fake.bodies[-1]
    assert last["model"] == "gpt-5.4-mini"
    assert fake.requests[-1].url.path == "/openai/responses"
    assert last["store"] is False and last["reasoning"]["effort"] == "low"


async def test_an_agent_on_chat_completions_is_unchanged(
    tmp_path: Path, azure_env: FakeAzure, monkeypatch: pytest.MonkeyPatch
) -> None:
    del azure_env  # the variables; the transport is replaced by a Chat Completions one
    # Without a key, Evokai builds the chat model itself (Entra ID path): it reaches the mock.
    monkeypatch.delenv("AZURE_OPENAI_API_KEY")
    from evokai.core import azure

    class Cred:
        async def get_token(self, *_scopes: str, **_: Any) -> Any:
            from azure.core.credentials import AccessToken

            return AccessToken("tok", 2_000_000_000)

        async def close(self) -> None:
            return None

    azure.set_credential(Cred())
    seen: list[httpx2.Request] = []

    def chat(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200,
            content=(
                b'data: {"id":"c","object":"chat.completion.chunk","created":1,'
                b'"model":"gpt-6-luna","choices":[{"index":0,"delta":{"role":"assistant","content":"Ciao."},'
                b'"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":1,'
                b'"total_tokens":4}}\n\ndata: [DONE]\n\n'
            ),
            headers={"content-type": "text/event-stream"},
        )

    monkeypatch.setattr(
        catalog, "_model_http", httpx2.AsyncClient(transport=httpx2.MockTransport(chat))
    )
    yaml = _yaml(
        model="azure:gpt-6-luna",
        fallbacks="[]",
        api="chat",
        settings="{openai_reasoning_effort: none}",
    )
    try:
        async with make_env(tmp_path, agents_yaml=yaml, models=None) as env:
            env.svc.catalog.allow.append("azure:*")
            tok = await env.token()
            ev = await env.chat(tok["token"], text="Ciao")
    finally:
        azure.set_credential(None)
    assert "".join(e["delta"] for e in ev if e["type"] == "text") == "Ciao."
    assert seen and seen[0].url.path.endswith("/chat/completions")
    body = json.loads(seen[0].content)
    assert body["reasoning_effort"] == "none" and body["store"] is False


async def test_the_last_call_at_the_tool_cap_calls_no_tool(
    tmp_path: Path, azure_env: FakeAzure
) -> None:
    fake = azure_env
    fake.answers["gpt-6-luna"] = [
        *(
            _tool_step(f"s{i}", "gpt-6-luna", f"enc-{i}", f'{{"period": "2026-0{i + 1}"}}')
            for i in range(4)
        ),
        _text_step("end", "gpt-6-luna", ["Basta così."]),
    ]
    yaml = _yaml(model="azure:gpt-6-luna", fallbacks="[]")
    async with make_env(tmp_path, agents_yaml=yaml, models=None) as env:
        env.svc.catalog.allow.append("azure:*")
        tok = await env.token()
        ev = await env.chat(tok["token"], text="Tutti i mesi")
    assert "".join(e["delta"] for e in ev if e["type"] == "text") == "Basta così."
    assert len(fake.bodies) == 5
    assert all(b.get("tool_choice") != "none" for b in fake.bodies[:4])
    last = fake.bodies[-1]
    assert last["tool_choice"] == "none" and last["tools"]
    assert len(_items(last, "reasoning")) == 4


async def test_a_server_run_uses_the_agents_api(tmp_path: Path, azure_env: FakeAzure) -> None:
    fake = azure_env
    fake.answers["gpt-6-luna"] = [
        _tool_step("one", "gpt-6-luna", "enc-one", '{"period": "2026-11"}'),
        _text_step("two", "gpt-6-luna", ["Ventiquattro."]),
    ]
    async with make_env(tmp_path, models=None) as env:
        env.svc.catalog.allow.append("azure:*")
        r = await env.client.put(
            "/agent/v1/admin/agents/runner",
            json={
                "name": "runner",
                "model": "azure:gpt-6-luna",
                "mcp_servers": ["app"],
                "channels": ["server"],
                "azure_api": "responses",
                "model_settings": {"openai_reasoning_effort": "medium"},
                "instructions": "Answer.",
            },
            headers={"Authorization": f"Bearer {env.admin_key}"},
        )
        assert r.status_code == 200, r.text
        r = await env.client.post(
            "/agent/v1/agents/runner/run",
            json={"input": "Ordini di novembre?"},
            headers={"Authorization": f"Bearer {env.server_key}"},
        )
    assert r.status_code == 200, r.text
    assert r.json()["output"] == "Ventiquattro."
    assert [q.url.path for q in fake.requests] == ["/openai/responses"] * 2
    assert all(b["store"] is False and b["reasoning"]["effort"] == "medium" for b in fake.bodies)
    assert [i["encrypted_content"] for i in _items(fake.bodies[1], "reasoning")] == ["enc-one"]
