"""No request makes the gateway fall over: a field of any kind where another one is expected."""

from __future__ import annotations

import copy
import json
import traceback
from collections.abc import Iterator
from typing import Any

import pytest

from evokai.gateway import checks, gemini
from tests.conftest import Env
from tests.test_gateway import GW, OP, Gate, Upstream, _gateway, message
from tests.test_gateway_pictures import ENFORCE, OF, block
from tests.test_pictures import Fake

ODD: tuple[Any, ...] = ({"type": "string"}, [{"a": 1}], None, 7, "x")
SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": ["a"]},
        "source": {"type": "string"},
        "image_url": {"type": "object"},
        "role": {"type": "string"},
        "name": {"type": "string"},
        "content": {"type": "array"},
    },
}
CALL = {"type": {"kind": "bug"}, "name": ["x"], "command": "ls", "content": {"role": {}}}
BODIES: dict[str, dict[str, Any]] = {
    "anthropic": {
        "model": "claude-sonnet-4-5",
        "system": [{"type": "text", "text": "Be brief."}],
        "metadata": {"user_id": '{"session_id": "s1"}'},
        "tools": [{"name": "issue", "description": "File one", "input_schema": SCHEMA}],
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "to ada@example.org"}]},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "so", "signature": "s"},
                    {"type": "tool_use", "id": "t1", "name": "issue", "input": CALL},
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "t1",
                        "content": [{"type": "text", "text": "done"}, block("aGk=")],
                    },
                    {"type": "document", "source": {"type": "text", "data": "x"}},
                    {"type": "text", "text": "and now to bob@example.org?"},
                ],
            },
        ],
    },
    "responses": {
        "model": "gpt-6",
        "instructions": "Be brief.",
        "client_metadata": {"x-codex-turn-metadata": '{"session_id": "s1"}'},
        "tools": [{"type": "function", "name": "issue", "parameters": SCHEMA}],
        "input": [
            {"type": "message", "role": "developer", "content": "x"},
            {
                "type": "message",
                "role": "user",
                "content": [
                    {"type": "input_text", "text": "to ada@example.org"},
                    {"type": "input_image", "image_url": "data:image/png;base64,aGk="},
                ],
            },
            {"type": "reasoning", "summary": [], "encrypted_content": "x"},
            {
                "type": "function_call",
                "call_id": "c",
                "name": "issue",
                "arguments": json.dumps(CALL),
            },
            {"type": "function_call_output", "call_id": "c", "output": "done"},
            {"type": "message", "role": "user", "content": "to bob@example.org"},
        ],
    },
    "completions": {
        "model": "mistral-large",
        "tools": [{"type": "function", "function": {"name": "issue", "parameters": SCHEMA}}],
        "messages": [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": [{"type": "text", "text": "to ada@example.org"}]},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "c",
                        "type": "function",
                        "function": {"name": "issue", "arguments": json.dumps(CALL)},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c", "content": "done"},
            {"role": "user", "content": "to bob@example.org"},
        ],
    },
    "gemini": {
        "systemInstruction": {"parts": [{"text": "Be brief."}]},
        "tools": [{"functionDeclarations": [{"name": "issue", "parameters": SCHEMA}]}],
        "contents": [
            {"role": "user", "parts": [{"text": "to ada@example.org"}]},
            {"role": "model", "parts": [{"functionCall": {"name": "issue", "args": CALL}}]},
            {
                "role": "user",
                "parts": [
                    {"functionResponse": {"name": "issue", "response": {"type": {}, "ok": 1}}},
                    {"inlineData": {"mimeType": "image/png", "data": "aGk="}},
                    {"text": "to bob@example.org"},
                ],
            },
        ],
    },
}


def _places(value: Any, at: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    if at:
        yield at
    pairs = (
        value.items()
        if isinstance(value, dict)
        else enumerate(value)
        if isinstance(value, list)
        else ()
    )
    for k, v in pairs:
        yield from _places(v, (*at, k))


def _with(body: dict[str, Any], at: tuple[Any, ...], odd: Any) -> dict[str, Any]:
    out = copy.deepcopy(body)
    inner: Any = out
    for k in at[:-1]:
        inner = inner[k]
    inner[at[-1]] = copy.deepcopy(odd)
    return out


@pytest.fixture
async def gate(env: Env) -> Gate:
    gate = await _gateway(env, Upstream())
    gate.env.svc.guard.pictures.use(Fake)
    await gate.policy({
        "modes": ENFORCE["modes"],
        "pii": {"model": {"pictures": True}},
        "gateway": {"action": "mask"},
    })
    r = await env.client.patch(
        f"{GW}/{gate.id}", json={"providers": ["anthropic", "openai", "google"]}, headers=OP
    )
    assert r.status_code == 200, r.text
    return gate


async def test_a_parameter_called_type(gate: Gate) -> None:
    """A tool with a parameter named «type» made every message of Claude Code fail."""
    body = message("hello", tools=[{"name": "issue", "input_schema": SCHEMA}])
    r = await gate.send(body)
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("kind", BODIES)
async def test_any_field_may_be_anything(gate: Gate, kind: str) -> None:
    svc = gate.env.svc
    person = await svc.auth.gateway(gate.key)
    gw = await svc.gateway.gateway(person.application_id)
    fell: dict[str, str] = {}
    for at in _places(BODIES[kind]):
        for odd in ODD:
            body = _with(BODIES[kind], at, odd)
            if kind == gemini.GEMINI and not gemini.readable(body):
                continue  # refused before it is read
            try:
                out = await svc.gateway._controls(
                    gw, person, OF[kind], "a-model", body, kind=kind, count=False
                )
                if out.block is None:
                    await svc.gateway.masked(kind, body, out)
            except Exception as e:
                last = traceback.extract_tb(e.__traceback__)[-1]
                fell.setdefault(
                    f"{last.filename.rpartition('/')[2]}:{last.lineno} {e!r}", str((at, odd))
                )
    assert not fell, "\n".join(f"{k}  <- {v}" for k, v in fell.items())


def test_the_formats_are_the_ones_of_the_door() -> None:
    assert set(OF.values()) <= set(checks.PROVIDERS)


async def test_a_defect_stops_the_message_and_says_so(
    gate: Gate, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_: Any, **__: Any) -> Any:
        raise TypeError("ada@example.org")

    monkeypatch.setattr(checks, "turn_of", broken)
    before = len(gate.up.calls)
    r = await gate.send(message("hello"))
    assert r.status_code == 451 and r.headers["x-should-retry"] == "false"
    assert "could not read this message" in r.json()["error"]["message"]
    (said,) = [x for x in caplog.records if x.message == "gateway_request_unread"]
    assert "service.py" in vars(said)["where"] and "ada" not in str(vars(said))
    assert "ada" not in r.text and len(gate.up.calls) == before
