"""Gateway masking: placeholders towards the provider, the real values back in the answer.

``gateway.action: mask`` turns the enforced ``input.secrets`` and ``pii.model`` from refusing into
masking the whole request deterministically, and restoring the values in the streamed answer
(text and tool call arguments), on the base URL door and on the proxy adapters that know their
format.
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from evokai.gateway import checks, marks, masking, scan
from evokai.gateway.proxy.adapters import Rewrite
from evokai.guard.config import resolve
from tests import proxy_fixtures as fx
from tests.conftest import Env
from tests.test_gateway import GW, OP, UPSTREAM_HEADERS, Gate, Upstream, _gateway, message
from tests.test_gateway_proxy import _gate as proxy_gate
from tests.test_gateway_proxy import cli_message, cookie, req

EMAIL = "bob@example.org"
IBAN = "IT60X0542811101000000123456"
SECRET = "AKIA" + "ABCDEFGHIJKLMNOP"
NOTICE = f"{marks.HEAD} · 1 value hidden  \n> 🔒 Ada → `NAME_0a1b2c3d`\n\n"
MASK = {
    "modes": {"pii.model": "enforce", "input.secrets": "enforce"},
    "gateway": {"action": "mask"},
}
TOKEN = re.compile(r"\[[A-Z][A-Z0-9_]{1,39}_[0-9a-f]{8}\]")


def streamed(*chunks: bytes) -> AsyncIterator[bytes]:
    async def gen() -> AsyncIterator[bytes]:
        for c in chunks:
            await asyncio.sleep(0)
            yield c

    return gen()


def plan(key: bytes = b"k" * 32, **kw: Any) -> masking.Plan:
    return masking.Plan(
        key, kw.pop("secrets", True), kw.pop("pii", frozenset({"email", "iban", "phone"})), **kw
    )


def sse(*events: dict[str, Any]) -> bytes:
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)


def text_delta(text: str, index: int = 0) -> dict[str, Any]:
    return {
        "type": "content_block_delta",
        "index": index,
        "delta": {"type": "text_delta", "text": text},
    }


def json_delta(part: str, index: int = 1) -> dict[str, Any]:
    return {
        "type": "content_block_delta",
        "index": index,
        "delta": {"type": "input_json_delta", "partial_json": part},
    }


def anthropic_answer(text: str, tool_input: str | None = None, cut: int = 7) -> list[bytes]:
    """An Anthropic stream that says ``text`` (and calls a tool), every piece split at ``cut``."""
    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": {"id": "msg_1", "usage": {"input_tokens": 3}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    ]
    events += [text_delta(text[i : i + cut]) for i in range(0, len(text), cut)]
    events.append({"type": "content_block_stop", "index": 0})
    if tool_input is not None:
        events.append({
            "type": "content_block_start",
            "index": 1,
            "content_block": {"type": "tool_use", "id": "t1", "name": "Write", "input": {}},
        })
        events += [json_delta(tool_input[i : i + cut]) for i in range(0, len(tool_input), cut)]
        events.append({"type": "content_block_stop", "index": 1})
    events += [
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
            "usage": {"output_tokens": 5},
        },
        {"type": "message_stop"},
    ]
    raw = sse(*events)
    # Byte chunks that cut events (and placeholders) anywhere.
    return [raw[i : i + 13] for i in range(0, len(raw), 13)]


def read_anthropic(raw: bytes) -> tuple[str, str]:
    """The text and the tool input JSON a client assembles from an Anthropic stream."""
    text, tool = "", ""
    for block in raw.split(b"\n\n"):
        data = [ln[5:].strip() for ln in block.splitlines() if ln.startswith(b"data:")]
        if not data:
            continue
        e = json.loads(b"".join(data))
        if e.get("type") == "content_block_delta":
            d = e["delta"]
            if d["type"] == "text_delta":
                text += d["text"]
            elif d["type"] == "input_json_delta":
                tool += d["partial_json"]
    return text, tool


# Determinism


def test_the_same_value_gets_the_same_placeholder_and_never_shows_it() -> None:
    a, b = masking.Masker(plan()), masking.Masker(plan())
    first = a.texts([f"write to {EMAIL} and pay {IBAN}"])[0]
    again = b.texts([f"later: {EMAIL}"])[0]
    tok = TOKEN.findall(first)
    assert len(tok) == 2 and tok[0] in again
    assert EMAIL not in first and IBAN not in first
    assert tok[0].startswith("[EMAIL_") and tok[1].startswith("[IBAN_")
    # Another person (another key) gets another placeholder for the same value.
    other = masking.Masker(plan(key=b"o" * 32)).texts([EMAIL])[0]
    assert other != tok[0]
    assert a.values[tok[0]] == EMAIL and sorted(a.kinds.values()) == ["email", "iban"]


def test_the_whole_history_is_masked_the_same_way_on_every_request() -> None:
    first = fx.messages_body(f"mail {EMAIL}, key {SECRET}")
    first["system"][0]["text"] += f" The repository's owner is {EMAIL}."
    later = copy.deepcopy(first)
    later["messages"] += [
        {"role": "assistant", "content": [{"type": "text", "text": f"Done, I wrote to {EMAIL}."}]},
        {"role": "user", "content": [{"type": "text", "text": "thanks"}]},
    ]
    one = masking.mask_request("anthropic", copy.deepcopy(first), plan())
    two = masking.mask_request("anthropic", copy.deepcopy(later), plan())
    again = masking.mask_request("anthropic", copy.deepcopy(first), plan())
    assert one.body is not None and two.body is not None
    assert one.body == again.body  # byte-identical for the same request
    a, b = json.loads(one.body), json.loads(two.body)
    assert a["system"] == b["system"]
    assert a["messages"] == b["messages"][: len(a["messages"])]  # the cached prefix is stable
    for raw in (one.body, two.body):
        assert EMAIL.encode() not in raw and SECRET.encode() not in raw
    assert {"email", "aws_access_key"} <= set(two.counts)


def test_a_request_without_values_is_not_rewritten() -> None:
    assert masking.mask_request("anthropic", fx.messages_body("plain"), plan()).body is None
    assert masking.mask_request("responses", fx.responses_body("plain"), plan()).body is None


def test_the_persons_own_email_is_never_masked() -> None:
    m = masking.Masker(plan(own=(EMAIL,)))
    assert m.texts([f"I am {EMAIL.upper()}"]) == [f"I am {EMAIL.upper()}"]


def test_a_match_across_two_texts_is_scanned_again_alone() -> None:
    open_key = "-----BEGIN RSA PRIVATE KEY-----\nMIIEfake"  # gitleaks:allow (no end line)
    texts = [open_key, f"then {SECRET} and {EMAIL}"]
    out = masking.Masker(plan()).texts(texts)
    assert out[0].startswith("[PRIVATE_KEY_") and SECRET not in out[1] and EMAIL not in out[1]


def test_thinking_is_never_masked_and_tool_inputs_are() -> None:
    body = fx.messages_body("go on")
    body["messages"][1]["content"] = [
        {"type": "thinking", "thinking": f"the user is {EMAIL}", "signature": "sig"},
        {"type": "tool_use", "id": "t1", "name": "Write", "input": {"text": f"to {EMAIL}"}},
    ]
    out = json.loads(masking.mask_request("anthropic", body, plan()).body or b"")
    content = out["messages"][1]["content"]
    assert content[0]["thinking"] == f"the user is {EMAIL}"
    assert EMAIL not in content[1]["input"]["text"]


def test_responses_arguments_and_outputs_are_masked() -> None:
    body = fx.responses_body(f"mail {EMAIL}")
    body["instructions"] = f"Owner {EMAIL}"
    body["input"] += [
        {
            "type": "function_call",
            "call_id": "c",
            "name": "f",
            "arguments": json.dumps({"to": EMAIL}),
        },
        {"type": "function_call_output", "call_id": "c", "output": f"sent to {EMAIL}"},
        {"type": "reasoning", "encrypted_content": "opaque", "summary": []},
    ]
    raw = masking.mask_request("responses", body, plan()).body or b""
    assert EMAIL.encode() not in raw
    args = json.loads(json.loads(raw)["input"][-3]["arguments"])
    assert TOKEN.fullmatch(args["to"])


def test_the_notice_is_taken_out_of_the_history() -> None:
    notice = NOTICE
    body = fx.messages_body("next")
    body["messages"][1]["content"][0]["text"] = notice + "earlier answer"
    out = json.loads(masking.mask_request("anthropic", body, plan()).body or b"")
    assert out["messages"][1]["content"][0]["text"] == "earlier answer"
    r = fx.responses_body("next")
    r["input"].insert(
        0,
        {"role": "assistant", "content": [{"type": "output_text", "text": notice + "answer"}]},
    )
    out = json.loads(masking.mask_request("responses", r, plan()).body or b"")
    assert out["input"][0]["content"][0]["text"] == "answer"


# Restore while streaming


def test_anthropic_text_and_tool_arguments_get_the_values_back_across_chunks() -> None:
    m = masking.Masker(plan())
    (masked,) = m.texts([f"{EMAIL} {SECRET}"])
    mail, key = TOKEN.findall(masked)
    m.values["[SECRET_00000000]"] = 'quote " and\nnew line'
    owed: list[str] = []
    r = masking.Restore(m.values, NOTICE, owed.append)
    t = masking.transform("anthropic", r, "text/event-stream", "")
    assert t is not None
    text = f"Sent to {mail}, key {key}. Odd [README and [SECRET_00000000]"
    tool = json.dumps({"file_path": "a.txt", "content": f"{mail} {key} [SECRET_00000000]"})
    out = b"".join(t.feed(c) for c in anthropic_answer(text, tool)) + t.finish()
    said, args = read_anthropic(out)
    assert said.startswith(NOTICE)
    assert said.endswith(f'Sent to {EMAIL}, key {SECRET}. Odd [README and quote " and\nnew line')
    assert json.loads(args)["content"] == f'{EMAIL} {SECRET} quote " and\nnew line'
    assert mail.encode() not in out and owed == []


def test_an_answer_without_text_owes_the_notice_to_the_next_one() -> None:
    owed: list[str] = []
    r = masking.Restore({}, NOTICE, owed.append)
    t = masking.transform("anthropic", r, "text/event-stream", "")
    assert t is not None
    tool_only = sse(
        {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use"}},
        json_delta('{"a": 1}', index=0),
        {"type": "content_block_stop", "index": 0},
    )
    t.feed(tool_only)
    t.finish()
    assert owed == [NOTICE]


def test_thinking_deltas_keep_the_models_placeholders() -> None:
    values = {"[EMAIL_0000abcd]": EMAIL}
    t = masking.transform("anthropic", masking.Restore(values), "text/event-stream", "")
    assert t is not None
    event = {
        "type": "content_block_delta",
        "index": 0,
        "delta": {"type": "thinking_delta", "thinking": "[EMAIL_0000abcd]"},
    }
    assert t.feed(sse(event)) == sse(event)


def test_a_json_answer_gets_the_values_back() -> None:
    values = {"[EMAIL_0000abcd]": EMAIL}
    r = masking.Restore(values, NOTICE)
    t = masking.transform("anthropic", r, "application/json", "")
    assert t is not None
    body = {
        "content": [
            {"type": "text", "text": "to [EMAIL_0000abcd]"},
            {"type": "tool_use", "input": {"to": "[EMAIL_0000abcd]"}},
        ]
    }
    out = t.feed(json.dumps(body).encode()) + t.finish()
    data = json.loads(out)
    assert data["content"][0]["text"] == f"{NOTICE}to {EMAIL}"
    assert data["content"][1]["input"] == {"to": EMAIL}


def responses_events(text: str, args: str, cut: int = 6) -> list[dict[str, Any]]:
    at = {"item_id": "m1", "output_index": 0, "content_index": 0}
    events: list[dict[str, Any]] = [{"type": "response.created", "response": {"output": []}}]
    events += [
        {"type": "response.output_text.delta", **at, "delta": text[i : i + cut]}
        for i in range(0, len(text), cut)
    ]
    events.append({"type": "response.output_text.done", **at, "text": text})
    item = {"id": "m1", "type": "message", "content": [{"type": "output_text", "text": text}]}
    events.append({"type": "response.output_item.done", "output_index": 0, "item": item})
    events += [
        {
            "type": "response.function_call_arguments.delta",
            "item_id": "f1",
            "delta": args[i : i + cut],
        }
        for i in range(0, len(args), cut)
    ]
    events.append({
        "type": "response.function_call_arguments.done",
        "item_id": "f1",
        "arguments": args,
    })
    call = {"id": "f1", "type": "function_call", "arguments": args}
    events.append({"type": "response.completed", "response": {"output": [item, call]}})
    return events


def test_responses_events_get_the_values_back_in_text_arguments_and_the_end() -> None:
    values = {"[EMAIL_0000abcd]": EMAIL, "[SECRET_0000abcd]": 'a"b'}
    r = masking.Restore(values, NOTICE)
    t = masking.transform("responses", r, "text/event-stream", "")
    assert t is not None
    text = "Mailed [EMAIL_0000abcd] with [SECRET_0000abcd]."
    args = json.dumps({"to": "[EMAIL_0000abcd]", "key": "[SECRET_0000abcd]"})
    raw = b"".join(
        f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode()
        for e in responses_events(text, args)
    )
    out = b"".join(t.feed(raw[i : i + 11]) for i in range(0, len(raw), 11)) + t.finish()
    events = [json.loads(b.split(b"data: ", 1)[1]) for b in out.split(b"\n\n") if b"data: " in b]
    said = "".join(e["delta"] for e in events if e["type"] == "response.output_text.delta")
    expected = f'{NOTICE}Mailed {EMAIL} with a"b.'
    assert said == expected
    done = next(e for e in events if e["type"] == "response.output_text.done")
    assert done["text"] == expected
    streamed = "".join(
        e["delta"] for e in events if e["type"] == "response.function_call_arguments.delta"
    )
    assert json.loads(streamed) == {"to": EMAIL, "key": 'a"b'}
    end = events[-1]["response"]["output"]
    assert end[0]["content"][0]["text"] == expected
    assert json.loads(end[1]["arguments"]) == {"to": EMAIL, "key": 'a"b'}
    assert b"[EMAIL_0000abcd]" not in out


def test_a_websocket_keeps_its_placeholders_and_drops_a_half_one() -> None:
    sock = masking.SocketRestore()
    sock.add({"[EMAIL_0000abcd]": EMAIL}, None)
    at = {"item_id": "m1", "output_index": 0, "content_index": 0}
    half = json.dumps({"type": "response.output_text.delta", **at, "delta": "to [EMAIL_"})
    out = sock.message(half.encode())
    assert out is not None and json.loads(out)["delta"] == "to "  # the half placeholder waits
    more = json.dumps({"type": "response.output_text.delta", **at, "delta": "00"})
    assert sock.message(more.encode()) is None  # nothing to show yet: the message is dropped
    rest = json.dumps({"type": "response.output_text.delta", **at, "delta": "00abcd]."})
    out = sock.message(rest.encode())
    assert out is not None and json.loads(out)["delta"] == f"{EMAIL}."
    plain = b'{"type":"response.in_progress"}'
    assert sock.message(plain) is plain


# The policy


def test_masking_is_off_by_default_and_needs_enforce() -> None:
    assert resolve(None).settings.gateway is not None
    assert not checks.masks(resolve(None))
    monitor = resolve({"gateway": {"action": "mask"}})
    assert checks.masks(monitor) and checks.mask_plan(monitor, key=b"k") is None
    enforced = resolve(MASK)
    p = checks.mask_plan(enforced, key=b"k", known=("x" * 20,))
    assert p is not None and p.secrets and "email" in p.pii_types and p.known == ("x" * 20,)
    only_pii = resolve({**MASK, "modes": {"pii.model": "enforce"}, "pii": {"types": ["iban"]}})
    p = checks.mask_plan(only_pii, key=b"k")
    assert p is not None and not p.secrets and p.pii_types == frozenset({"iban"})


def test_a_gateway_leaves_allowed_types_alone() -> None:
    allowed = resolve({**MASK, "pii": {"allow": ["email"]}})
    p = checks.mask_plan(allowed, key=b"k")
    assert p is not None and "email" not in p.pii_types and "iban" in p.pii_types
    refusing = resolve({"modes": {"pii.model": "enforce"}, "pii": {"allow": ["email"]}})
    assert checks.evaluate(refusing, f"mail {EMAIL}")["outcome"] == "allowed"


def test_policy_tests_see_masking_as_flagged() -> None:
    result = checks.evaluate(resolve(MASK), f"mail {EMAIL}")
    assert result == {"outcome": "flagged", "controls": {"pii.model": "flagged"}}
    refused = checks.evaluate(resolve({"modes": {"pii.model": "enforce"}}), f"mail {EMAIL}")
    assert refused["outcome"] == "blocked"


async def test_the_policy_setting_is_saved_and_rejects_other_values(gate: Gate) -> None:
    await gate.policy(MASK)
    r = await gate.env.client.patch(
        f"{GW}/{gate.id}", json={"security": {"gateway": {"action": "hide"}}}, headers=OP
    )
    assert r.status_code == 400


# The base URL door


@dataclass
class Echo(Upstream):
    """A provider that answers with the placeholders it received (as a model would)."""

    tokens: list[str] = field(default_factory=list)
    json_answer: bool = False

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        body = await request.aread()
        self.bodies.append(body)
        self.tokens = list(dict.fromkeys(TOKEN.findall(body.decode())))
        said = "Noted: " + " ".join(self.tokens)
        tool = json.dumps({"content": " ".join(self.tokens)})
        if self.json_answer:
            data = {
                "content": [
                    {"type": "text", "text": said},
                    {"type": "tool_use", "id": "t", "name": "Write", "input": json.loads(tool)},
                ]
            }
            return httpx.Response(
                200,
                headers={"content-type": "application/json", "content-length": "1"},
                content=streamed(json.dumps(data).encode()),
            )
        chunks = anthropic_answer(said, tool)

        async def stream() -> AsyncIterator[bytes]:
            for c in chunks:
                await asyncio.sleep(0)
                yield c

        return httpx.Response(200, headers=dict(UPSTREAM_HEADERS), content=stream())


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Echo())


async def test_the_door_masks_the_request_and_restores_the_answer(gate: Gate) -> None:
    await gate.policy(MASK)
    r = await gate.send(message(f"write to {EMAIL}, the key is {SECRET}"))
    assert r.status_code == 200
    sent = gate.up.bodies[0]
    assert EMAIL.encode() not in sent and SECRET.encode() not in sent
    assert gate.up.calls[0].headers["accept-encoding"] == "identity"
    said, tool = read_anthropic(r.content)
    block, answer = said.split("\n\n", 1)
    assert block == f"{marks.HEAD} · 2 values hidden: 🔒 {EMAIL}, 🔒 AKIA…NOP"
    # A key is shown by its ends only.
    assert SECRET not in block and SECRET in answer
    assert EMAIL in said and SECRET in said
    assert EMAIL in json.loads(tool)["content"] and SECRET in json.loads(tool)["content"]
    assert not TOKEN.search(r.content.decode())
    events = await gate.events()
    assert {(e.control, e.action, e.mode) for e in events} == {
        ("input.secrets", "tokenized", "enforce"),
        ("pii.model", "tokenized", "enforce"),
    }
    # Nothing keeps the values: not the events, not the usage row.
    stored = json.dumps([e.details for e in events]) + json.dumps(
        [vars(x) for x in await gate.env.svc.store.gateway.recent(gate.id)], default=str
    )
    assert EMAIL not in stored and SECRET not in stored
    (row,) = await gate.env.svc.store.gateway.recent(gate.id)
    assert row.outcome == "forwarded" and row.output_tokens == 5


async def test_the_short_mark_comes_once_for_each_message_of_the_person(gate: Gate) -> None:
    await gate.policy({**MASK, "gateway": {"action": "mask", "notice": "on"}})
    body = message(f"write to {EMAIL}")
    said, _ = read_anthropic((await gate.send(body)).content)
    assert said.startswith(marks.HEAD) and EMAIL in said
    # The tool's steps bring new values: still the same message of the person.
    for n in range(3):
        body["messages"] += [
            {"role": "assistant", "content": [{"type": "text", "text": said}]},
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "t", "content": f"n{n}@example.org"}
                ],
            },
        ]
        said, _ = read_anthropic((await gate.send(body)).content)
        assert "Evokai" not in said
        assert f"n{n}@example.org" not in gate.up.bodies[-1].decode()
        assert "🪄" not in json.dumps(json.loads(gate.up.bodies[-1]), ensure_ascii=False)
    body["messages"] += [
        {"role": "assistant", "content": [{"type": "text", "text": said}]},
        {"role": "user", "content": [{"type": "text", "text": "and to new@example.org"}]},
    ]
    said, _ = read_anthropic((await gate.send(body)).content)
    assert said.startswith(marks.HEAD)


@pytest.mark.parametrize("shape", ["messages", "input"])
def test_the_steps_of_a_tool_belong_to_the_persons_message(shape: str) -> None:
    asked = [{"role": "user", "content": "do it"}]
    step: list[dict[str, Any]] = (
        [{"role": "user", "content": [{"type": "tool_result", "content": "done"}]}]
        if shape == "messages"
        else [{"type": "function_call_output", "output": "done"}]
    )
    first = checks.turn_of({shape: asked})
    assert first and checks.turn_of({shape: asked + step}) == first
    assert checks.turn_of({shape: asked + step + asked}) != first  # the same words, later
    assert not checks.turn_of({shape: step}) and not checks.turn_of({})


@pytest.mark.parametrize("level", ["basic", "light", "strong"])
async def test_source_code_in_a_tool_result_hides_no_word_of_the_conversation(
    gate: Gate, level: str
) -> None:
    await gate.policy({**MASK, "pii": {"model": {"level": level}}})
    code = (
        "class Login:\n    password: string\n    address: str | None = None\n\n"
        "def connect(user: str, password: Optional[str] = None) -> bool:\n"
        "    if password is None:\n        password = get_password()\n"
        "    return login(user, password=self.password, debug=True) or ask(password=None)\n"
    )
    real = "marigold77"
    said = "It returns True, or None when the string is empty: a bool or a str, in evokai-desktop."
    use = {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "login.py"}}
    result = {"type": "tool_result", "tool_use_id": "t1", "content": code}
    history = [
        {"role": "user", "content": [{"type": "text", "text": "Read login.py"}]},
        {"role": "assistant", "content": [use]},
        {"role": "user", "content": [result]},
        {"role": "assistant", "content": [{"type": "text", "text": said}]},
    ]
    last = {
        "role": "user",
        "content": [{"type": "text", "text": f"The password is {real}. " + said}],
    }
    body = {**message(""), "messages": [*history, last]}
    assert (await gate.send(body)).status_code == 200
    sent = json.loads(gate.up.bodies[0])["messages"]
    assert sent[:4] == history
    new = sent[4]["content"][0]["text"]
    assert new.endswith(said)
    # The level finds a password in a sentence; with a sign of assignment every level does.
    assert (real in new) == (level == "basic")
    last["content"][0]["text"] = f"password={real}\n" + said
    assert (await gate.send(body)).status_code == 200
    sent = json.loads(gate.up.bodies[1])["messages"]
    assert sent[:4] == history and real not in json.dumps(sent)
    assert sent[4]["content"][0]["text"].endswith(said)


async def test_the_next_request_is_masked_identically_without_the_notice(gate: Gate) -> None:
    await gate.policy(MASK)
    first = message(f"write to {EMAIL}")
    r = await gate.send(first)
    said, _ = read_anthropic(r.content)
    later = copy.deepcopy(first)
    later["messages"] += [
        {"role": "assistant", "content": [{"type": "text", "text": said}]},
        {"role": "user", "content": [{"type": "text", "text": "and now?"}]},
    ]
    r2 = await gate.send(later)
    one, two = json.loads(gate.up.bodies[0]), json.loads(gate.up.bodies[1])
    assert two["messages"][0] == one["messages"][0]
    assert two["system"] == one["system"]
    assert "🪄" not in json.dumps(two, ensure_ascii=False)  # the notice never reaches the model
    assert EMAIL not in json.dumps(two)
    said2, _ = read_anthropic(r2.content)
    assert not said2.startswith(marks.HEAD)  # nothing new was masked: no notice
    assert EMAIL in said2


async def test_monitor_and_refuse_leave_the_request_as_it_came(gate: Gate) -> None:
    await gate.policy({"gateway": {"action": "mask"}})  # every control in monitor
    body = json.dumps(message(f"write to {EMAIL}")).encode()
    r = await gate.send(body)
    assert r.status_code == 200 and gate.up.bodies[-1] == body
    await gate.policy({"modes": {"pii.model": "enforce"}})  # enforce, refuse (the default)
    r = await gate.send(body)
    assert r.status_code == 451 and len(gate.up.bodies) == 1


async def test_a_json_answer_and_a_token_count_are_masked_too(env: Env) -> None:
    gate = await _gateway(env, Echo(json_answer=True))
    await gate.policy(MASK)
    r = await gate.send(message(f"to {EMAIL}", stream=False))
    data = r.json()
    assert EMAIL in data["content"][0]["text"]
    assert data["content"][1]["input"]["content"] == EMAIL
    r = await gate.env.client.post(
        "/agent/gw/anthropic/v1/messages/count_tokens",
        content=json.dumps(message(f"to {EMAIL}")).encode(),
        headers=gate.headers(),
    )
    assert EMAIL.encode() not in gate.up.bodies[-1]


async def test_the_codex_door_masks_and_restores_responses(env: Env) -> None:
    @dataclass
    class Codex(Upstream):
        async def handler(self, request: httpx.Request) -> httpx.Response:
            body = await request.aread()
            self.bodies.append(body)
            (tok,) = set(TOKEN.findall(body.decode()))
            raw = b"".join(
                f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode()
                for e in responses_events(f"to {tok}", json.dumps({"to": tok}))
            )
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, content=streamed(raw)
            )

    gate = await _gateway(env, Codex(), providers=["openai"])
    await gate.policy(MASK)
    r = await env.client.post(
        "/agent/gw/openai/v1/responses",
        json=fx.responses_body(f"mail {EMAIL}"),
        headers={"x-evokai-key": gate.key, "authorization": "Bearer sk-" + "a" * 40},
    )
    assert r.status_code == 200, r.text
    assert EMAIL.encode() not in gate.up.bodies[0]
    # The one placeholder in the answer is the mark's own, which says what the model read.
    assert f"to {EMAIL}" in r.text
    assert set(TOKEN.findall(r.text)) == set(TOKEN.findall(gate.up.bodies[0].decode()))
    assert not TOKEN.search(re.sub(r"→ `[^`]+`", "", r.text))
    told = json.loads(gate.up.bodies[0])["input"][0]
    assert told["role"] == "developer" and "Evokai hid it" in told["content"][0]["text"]


# The proxy


async def test_the_proxy_masks_claude_code_and_restores_its_answer(env: Env) -> None:
    gate = await proxy_gate(env)
    await gate.learn_cli()
    await gate.policy(MASK)
    d = await gate.send(cli_message(f"mail {EMAIL} key {SECRET}"))
    assert isinstance(d.verdict, Rewrite) and d.pending is not None
    assert EMAIL.encode() not in d.verdict.body and SECRET.encode() not in d.verdict.body
    assert d.verdict.headers == {"accept-encoding": "identity"}
    tokens = list(dict.fromkeys(TOKEN.findall(d.verdict.body.decode())))
    t = gate.proxy.transform(d.pending, 200, "text/event-stream", "")
    assert t is not None
    out = b"".join(t.feed(c) for c in anthropic_answer(" ".join(tokens))) + t.finish()
    said, _ = read_anthropic(out)
    assert EMAIL in said and SECRET in said and said.startswith(marks.HEAD)
    # An error answer passes as it came.
    assert gate.proxy.transform(d.pending, 400, "application/json", "") is None


async def test_an_adapter_that_cannot_mask_refuses_and_says_why(env: Env) -> None:
    gate = await proxy_gate(env)
    await gate.learn_desktop()
    await gate.policy(MASK)
    r = req(
        "POST",
        "claude.ai",
        f"/api/organizations/{fx.ORG}/chat_conversations/{fx.CONV}/completion",
        fx.chat_body(f"mail {EMAIL}"),
        cookie=cookie(),
        x_organization_uuid=fx.ORG,
        content_type="application/json",
    )
    d = await gate.send(r)
    assert isinstance(d.verdict, Rewrite)
    sent = json.loads(d.verdict.body)
    assert EMAIL not in json.dumps(sent)
    assert "cannot be masked" in sent["prompt"]


async def test_codex_frames_are_masked_and_the_socket_restores_answers(env: Env) -> None:
    gate = await proxy_gate(env, ("openai",))
    await gate.policy(MASK)
    upgrade = req(
        "GET",
        "chatgpt.com",
        "/backend-api/codex/responses",
        authorization=f"Bearer {fx.chatgpt_jwt()}",
        user_agent=fx.CODEX_UA,
    )
    adapter = gate.proxy.frame_adapter("chatgpt.com", "/backend-api/codex/responses")
    assert adapter is not None
    frame = await gate.proxy.frame(
        upgrade, adapter, json.dumps(fx.codex_create(f"mail {EMAIL}")).encode()
    )
    assert frame.replace is not None and EMAIL.encode() not in frame.replace
    assert frame.restore is not None and frame.pending is not None
    values, notice, watch, lock = frame.restore
    assert lock is False  # without tools it is not the conversation: a title, a summary
    assert watch is None  # no control of the answer is on
    assert notice is not None and notice.startswith(marks.HEAD)
    sock = masking.SocketRestore()
    sock.add(values, notice, None, True)
    (tok,) = values
    at = {"item_id": "m1", "output_index": 0, "content_index": 0}
    out = sock.message(
        json.dumps({"type": "response.output_text.delta", **at, "delta": f"to {tok}"}).encode()
    )
    assert out is not None and json.loads(out)["delta"] == f"{notice}to {marks.LOCK}{EMAIL}"


async def test_end_to_end_the_proxy_restores_a_streamed_answer(tmp_path: Any) -> None:
    from tests.test_gateway_proxy import stack

    async with stack(tmp_path) as s, s.client() as pc:
        await s.gate.policy(MASK)
        auth = {"authorization": f"Bearer {fx.ACCESS_TOKEN}"}
        await pc.get("https://api.anthropic.com/api/oauth/profile", headers=auth)

        def answer(body: bytes) -> list[bytes]:
            tokens = list(dict.fromkeys(TOKEN.findall(body.decode())))
            return anthropic_answer("Noted " + " ".join(tokens), json.dumps({"c": tokens[0]}))

        s.up.answer = answer
        r = await pc.post(
            "https://api.anthropic.com/v1/messages",
            json=fx.messages_body(f"mail {EMAIL}"),
            headers={"user-agent": fx.CLI_UA, **auth},
        )
        assert r.status_code == 200
        sent = next(x for x in s.up.seen if x.path == "/v1/messages")
        assert EMAIL.encode() not in sent.body
        assert sent.headers.get("accept-encoding") == "identity"
        said, tool = read_anthropic(r.content)
        assert said.startswith(marks.HEAD) and said.endswith(f"Noted {EMAIL}")
        assert json.loads(tool) == {"c": EMAIL}
        rows = await s.gate.records()
        assert [(x.outcome, x.output_tokens) for x in rows] == [("forwarded", 5)]


def test_answers_that_cannot_be_read_pass_unchanged() -> None:
    r = masking.Restore({"[EMAIL_0000abcd]": EMAIL})
    assert masking.transform("anthropic", r, "text/event-stream", "br") is None
    assert masking.transform("anthropic", r, "text/html", "") is None


async def test_end_to_end_codex_websocket_answers_get_the_values_back(tmp_path: Any) -> None:
    import websockets

    from tests.proxy_harness import client_ssl
    from tests.test_gateway_proxy import stack

    def answer(text: str) -> list[dict[str, Any]]:
        (tok,) = set(TOKEN.findall(text))
        at = {"item_id": "m1", "output_index": 0, "content_index": 0}
        part = {"type": "output_text", "text": f"to {tok}."}
        item = {"id": "m1", "type": "message", "content": [part]}
        usage = {"input_tokens": 10, "output_tokens": 2}
        return [
            {"type": "response.created", "response": {"output": []}},
            {"type": "response.output_text.delta", **at, "delta": "to " + tok[:5]},
            {"type": "response.output_text.delta", **at, "delta": tok[5:9]},
            {"type": "response.output_text.delta", **at, "delta": tok[9:] + "."},
            {"type": "response.output_text.done", **at, "text": f"to {tok}."},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": {"output": [item], "usage": usage}},
        ]

    async with stack(tmp_path, ("openai",)) as s:
        await s.gate.policy(MASK)
        s.up.codex_answer = answer
        headers = {"authorization": f"Bearer {fx.chatgpt_jwt()}", "user-agent": fx.CODEX_UA}
        async with websockets.connect(
            "wss://chatgpt.com/backend-api/codex/responses",
            proxy=s.url,
            ssl=client_ssl(s.ca.root),
            additional_headers=headers,
        ) as ws:
            await ws.send(json.dumps(fx.codex_create(f"mail {EMAIL}")))
            got: list[dict[str, Any]] = []
            while not got or got[-1]["type"] != "response.completed":
                got.append(json.loads(await asyncio.wait_for(ws.recv(), 5)))
        assert all(EMAIL not in f for f in s.up.frames)
        said = "".join(e["delta"] for e in got if e["type"] == "response.output_text.delta")
        assert said.startswith(marks.HEAD) and said.endswith(f"to {EMAIL}.")
        done = next(e for e in got if e["type"] == "response.output_text.done")
        assert done["text"] == said
        assert got[-1]["response"]["output"][0]["content"][0]["text"] == said
        rows = await s.gate.records()
        assert [(r.outcome, r.output_tokens) for r in rows] == [("forwarded", 2)]


# Every string of a request, whatever block or item holds it


def test_every_anthropic_block_with_text_is_masked_but_signed_ones_and_bytes() -> None:
    image = "iVBORw0KGgo" + "A" * 40
    body = fx.messages_body("look")
    body["messages"][0]["content"] = [
        {"type": "text", "text": "look"},
        {
            "type": "search_result",
            "source": f"https://crm.example/{EMAIL}",
            "title": f"Customer {EMAIL}",
            "content": [{"type": "text", "text": f"IBAN {IBAN}"}],
        },
        {
            "type": "document",
            "title": f"Contract of {EMAIL}",
            "source": {"type": "text", "media_type": "text/plain", "data": "terms"},
        },
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image}},
        {
            "type": "mcp_tool_result",
            "tool_use_id": "m1",
            "content": [{"type": "text", "text": SECRET}],
        },
        {"type": "some_future_block", "payload": {"note": f"write to {EMAIL}"}},
    ]
    body["messages"].insert(
        1,
        {
            "role": "assistant",
            "content": [
                {"type": "redacted_thinking", "data": f"opaque {EMAIL}"},
                {
                    "type": "mcp_tool_use",
                    "id": "m1",
                    "name": "crm",
                    "server_name": "crm",
                    "input": {EMAIL: 3331234567, "iban": IBAN},
                },
            ],
        },
    )
    body["messages"].append({"role": "user", "content": "thanks"})
    raw = masking.mask_request("anthropic", body, plan()).body or b""
    out = json.loads(raw)
    for value in (IBAN, SECRET, "3331234567"):
        assert value.encode() not in raw
    # The signed block and the image's bytes are left exactly as they were.
    assert out["messages"][1]["content"][0]["data"] == f"opaque {EMAIL}"
    assert out["messages"][0]["content"][3]["source"]["data"] == image
    assert raw.count(EMAIL.encode()) == 1
    # A value used as a key is renamed in place; ids and names are not touched.
    tool = out["messages"][1]["content"][1]
    assert [TOKEN.fullmatch(k) is not None for k in tool["input"]] == [True, False]
    assert (tool["id"], tool["name"]) == ("m1", "crm")


def test_every_responses_item_with_text_is_masked_but_reasoning() -> None:
    body = fx.responses_body("go on")
    body["input"] += [
        {"type": "shell_call", "call_id": "s", "action": {"commands": [f"mail {EMAIL}"]}},
        {"type": "shell_call_output", "call_id": "s", "output": [{"stdout": f"IBAN {IBAN}"}]},
        {
            "type": "apply_patch_call",
            "call_id": "p",
            "operation": {"type": "update_file", "path": "a.txt", "diff": f"+{SECRET}"},
        },
        {"type": "mcp_call", "id": "x", "arguments": json.dumps({"q": EMAIL}), "output": IBAN},
        {
            "type": "reasoning",
            "encrypted_content": "opaque",
            "summary": [{"type": "summary_text", "text": EMAIL}],
        },
    ]
    raw = masking.mask_request("responses", body, plan()).body or b""
    for value in (IBAN, SECRET):
        assert value.encode() not in raw
    assert raw.count(EMAIL.encode()) == 1  # only inside the signed reasoning item
    assert json.loads(raw)["input"][-1]["encrypted_content"] == "opaque"


def test_the_new_text_starts_from_the_last_user_turn() -> None:
    # A message the tool puts after the person's (a prefill) does not empty the new text.
    body = {
        "messages": [
            {"role": "user", "content": "old"},
            {"role": "assistant", "content": "answer"},
            {"role": "user", "content": [{"type": "text", "text": f"key {SECRET}"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "Sure, "}]},
        ]
    }
    assert checks.anthropic_new_text(body) == f"key {SECRET}\nSure, "
    responses = {
        "input": [
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "a"}]},
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "b"}],
            },
        ]
    }
    assert checks.openai_new_text(responses) == "a\nb"
    blocks = {
        "messages": [
            {
                "role": "user",
                "content": [{"type": "search_result", "source": "s", "title": "t", "content": []}],
            }
        ]
    }
    assert checks.anthropic_new_text(blocks) == "s\nt"


async def test_a_trailing_assistant_message_does_not_skip_the_checks(gate: Gate) -> None:
    await gate.policy({"modes": {"input.secrets": "enforce"}})
    body = message(f"my key is {SECRET}")
    body["messages"].append({"role": "assistant", "content": [{"type": "text", "text": "Ok"}]})
    r = await gate.send(body)
    assert r.status_code == 451
    assert gate.up.calls == []


async def test_content_the_gateway_cannot_read_is_recorded(gate: Gate) -> None:
    body = message("what is in this picture?")
    body["messages"][0]["content"].append({
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"},
    })
    r = await gate.send(body)
    assert r.status_code == 200
    (e,) = [e for e in await gate.events() if e.control == "input.unread"]
    assert (e.rule, e.action, e.details["kinds"]) == ("unread_content", "logged", {"image": 1})


@pytest.mark.parametrize("after", [" e poi", " and then we go", " cliente", ""])
def test_the_words_after_an_iban_are_not_part_of_it(after: str) -> None:
    text = f"paga {IBAN}{after}"
    [(start, end, kind)] = scan.spans(text.encode(), secrets=False, pii_types={"iban"})
    assert (text[start:end], kind) == (IBAN, "iban")
