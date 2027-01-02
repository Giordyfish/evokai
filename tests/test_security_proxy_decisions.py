"""What the proxy decides: nothing goes round whose it is, the limits or the controls."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest

from evokai.gateway.proxy import sites, writes
from evokai.gateway.proxy.adapters import Answer, FormatUnknown, Inspection, Rewrite
from evokai.gateway.proxy.adapters import models as a_models
from evokai.guard.words import Words
from tests import proxy_fixtures as fx
from tests.conftest import Env
from tests.test_gateway_proxy import Gate, _gate, cookie, req
from tests.test_gateway_proxy_openai import (
    bearer,
    codex_upgrade,
    copilot_chat,
    frame,
    learn_github,
)

MAIL = "someone" + "@" + "example.org"
OPENAI, ANTHROPIC = "api.openai.com", "api.anthropic.com"


def _write(body: Any, **more: str) -> Any:
    """A write on claude.ai that is no model request."""
    return req(
        "PUT",
        "claude.ai",
        f"/api/organizations/{fx.ORG}/projects/x",
        body,
        content_type="application/json",
        cookie=cookie(),
        **more,
    )


async def _copilot(gate: Gate) -> None:
    await learn_github(gate, "/copilot_internal/user", fx.copilot_user())
    await learn_github(gate, "/copilot_internal/v2/token", fx.copilot_token_answer())


# Model endpoints, and requests with nothing new


@pytest.mark.parametrize(
    ("host", "path"),
    [
        (OPENAI, "/v1/chat/completions"),
        (OPENAI, "/v1/embeddings"),
        (OPENAI, "/v1/batches"),
        (OPENAI, "/v1/anything/new"),
        (ANTHROPIC, "/v1/messages/batches"),
        (ANTHROPIC, "/v1/complete"),
        ("api.githubcopilot.com", "/v2/chat/completions"),
    ],
)
async def test_every_model_endpoint_asks_whose_it_is(env: Env, host: str, path: str) -> None:
    gate = await _gate(env, ("openai", "anthropic", "github"))
    body = {"model": "some-model", "messages": [{"role": "user", "content": "hello"}]}
    d = await gate.send(req("POST", host, path, body, authorization="Bearer personal"))
    assert isinstance(d.verdict, Answer) and d.verdict.status == 403
    assert b"does not recognise this account yet" in d.verdict.body


async def test_a_model_endpoint_has_the_models_the_checks_and_a_record(env: Env) -> None:
    gate = await _gate(env, ("anthropic",))
    await gate.learn_cli()
    await gate.policy({"modes": {"input.secrets": "enforce"}})
    app = await gate.proxy.gws.gateway(gate.id)
    assert app is not None
    app.allowed_models = ["claude-haiku*"]
    gate.proxy.gws.gateway = _returns(app)

    def batch(*models: str, text: str = "hello") -> Any:
        requests = [
            {"custom_id": str(i), "params": {"model": m, "messages": [{"content": text}]}}
            for i, m in enumerate(models)
        ]
        return req(
            "POST",
            ANTHROPIC,
            "/v1/messages/batches",
            {"requests": requests},
            authorization=bearer(fx.ACCESS_TOKEN),
            content_type="application/json",
        )

    fine = await gate.send(batch("claude-haiku-4-5"))
    assert fine.verdict is None and fine.pending.model == "claude-haiku-4-5"
    other = await gate.send(batch("claude-haiku-4-5", "claude-opus-4-5"))
    assert isinstance(other.verdict, Answer) and other.verdict.status == 403
    secret = await gate.send(batch("claude-haiku-4-5", text=f"key {fx.SECRET}"))
    assert isinstance(secret.verdict, Answer) and fx.SECRET.encode() not in secret.verdict.body


def _returns(app: Any) -> Any:
    async def gateway(_id: str) -> Any:  # ruff: ignore[unused-async]
        return app

    return gateway


def test_the_models_a_request_names() -> None:
    def named(body: bytes, path: str = "/v1/batches") -> list[str]:
        return a_models._models(req("POST", OPENAI, path, body))

    assert named(b'{"model": "a"}') == ["a"]
    lines = b'{"body": {"model": "a"}}\n{"body": {"model": "b"}}\n{"body": {"model": "a"}}'
    assert named(lines) == ["a", "b"]
    form = b'--x\r\nContent-Disposition: form-data; name="model"\r\n\r\nwhisper-1\r\n--x--'
    assert named(form) == ["whisper-1"]
    assert named(b"{}", "/v1/engines/davinci/completions") == ["davinci"]


async def test_a_request_with_nothing_new_still_says_whose_it_is(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = await _gate(env, ("openai",), proxy_allowed_orgs={"openai": [fx.CHATGPT_ACCOUNT]})
    path = "/backend-api/f/conversation"
    adapter = gate.proxy.adapter("POST", "chatgpt.com", path)
    assert adapter is not None
    monkeypatch.setattr(type(adapter), "inspect", lambda *_: None)

    def asks(token: str) -> Any:
        return req("POST", "chatgpt.com", path, {"action": "variant"}, authorization=bearer(token))

    assert (await gate.send(asks(fx.chatgpt_jwt()))).verdict is None
    personal = await gate.send(asks(fx.chatgpt_jwt(account="personal")))
    assert personal.verdict is not None and b"outside the company" in personal.verdict.body
    nobody = await gate.send(asks("sk-personal"))
    assert nobody.verdict is not None and b"does not recognise" in nobody.verdict.body


async def test_the_console_of_a_provider_is_read_and_can_be_blocked(env: Env) -> None:
    gate = await _gate(env)
    proxy, host = gate.proxy, "platform.claude.com"
    assert proxy.adapter("POST", host, "/v1/oauth/token") is None
    console = proxy.adapter("POST", host, "/api/prompts")
    assert console is not None and console.mask
    assert not proxy.shut("POST", host, "/api/prompts")
    sent = [{"host": host, "action": "block"}, {"host": "api.github.com", "action": "block"}]
    listed = sites.parse(sent, strict=True, served=("anthropic", "github"))
    proxy.settings.sites = sites.SiteList(listed)
    assert proxy.shut("POST", host, "/api/prompts") and proxy.shut("GET", host, "/")
    assert not proxy.shut("POST", host, "/v1/oauth/token")
    assert proxy.shut("GET", "api.github.com", "/repos/a/b")
    assert not proxy.shut("GET", "api.github.com", "/copilot_internal/user")
    with pytest.raises(sites.SiteError):
        sites.parse([{"host": "claude.ai", "action": "block"}], strict=True, served=("anthropic",))


# Refusals of a part, and of the whole


def _two(first: str, second: str) -> bytes:
    data = fx.codex_create("x")
    data["input"] = [
        {"type": "message", "role": "user", "content": [{"type": "input_text", "text": t}]}
        for t in (first, second)
    ]
    return frame(data)


async def test_a_decoy_does_not_carry_a_refused_request_through(env: Env) -> None:
    gate = await _gate(env, ("openai",))
    adapter = gate.proxy.frame_adapter("chatgpt.com", "/backend-api/codex/responses")
    assert adapter is not None
    up = codex_upgrade()
    await gate.policy({"modes": {"input.secrets": "enforce"}})
    both = _two(f"key {fx.SECRET}", "the plan of the merger")
    # The secret alone: the other part is fine, and goes.
    part = await gate.proxy.frame(up, adapter, both)
    assert part.replace is not None and b"the plan of the merger" in part.replace
    # The same with a limit: nothing goes.
    await gate.policy({
        "modes": {"input.secrets": "enforce", "abuse.rate": "enforce"},
        "abuse": {"requests_per_minute": 1},
    })
    whole = [await gate.proxy.frame(up, adapter, both) for _ in range(3)][-1]
    assert whole.drop and whole.replace is None


async def test_cowork_sends_none_of_a_request_a_limit_refuses(env: Env) -> None:
    gate = await _gate(env)
    await gate.learn_desktop()
    await gate.policy({
        "modes": {"input.secrets": "enforce", "abuse.rate": "enforce"},
        "abuse": {"requests_per_minute": 1},
    })
    body = fx.cowork_body(f"key {fx.SECRET}")
    body["events"].append(fx.cowork_body("the plan of the merger")["events"][-1])
    asks = req("POST", "claude.ai", f"/v1/code/sessions/{fx.SESSION}/events", body, cookie=cookie())
    sent = [await gate.send(asks) for _ in range(3)][-1]
    assert isinstance(sent.verdict, Rewrite)
    assert b"merger" not in sent.verdict.body and fx.SECRET.encode() not in sent.verdict.body


async def test_a_picture_beside_a_decoy_is_taken_out_too(env: Env) -> None:
    gate = await _gate(env, ("openai",))
    await gate.policy({"modes": {"input.secrets": "enforce", "input.unread": "enforce"}})
    from evokai.gateway import checks

    person = (await gate.proxy._person(fx.EMAIL) or (None, None))[1]
    gw = await gate.proxy.gws.gateway(gate.id)
    assert person is not None and gw is not None
    parts = [f"key {fx.SECRET}", "a picture"]
    found = Inspection("\n".join(parts), parts=parts, data={}, unread={"image": 1})
    block = checks.Block("input.secrets", 400, "invalid_request", "")
    assert await gate.proxy._offending(gw, found, "openai", person, block) is None
    found.unread = {}
    assert await gate.proxy._offending(gw, found, "openai", person, block) == {0}


# A model's actions


async def test_the_actions_copilot_answers_with_are_judged(env: Env) -> None:
    gate = await _gate(env, ("github",))
    await _copilot(gate)
    plain = await gate.send(copilot_chat("hello"))
    assert plain.verdict is None and plain.pending.restore is None  # nothing on: as it is
    await gate.policy({
        "modes": {"tools.policy": "enforce", "input.secrets": "enforce"},
        "tools": {"commands": ["git push --force*"]},
        "gateway": {"action": "mask"},
    })
    d = await gate.send(copilot_chat("hello"))
    assert d.pending is not None and d.pending.restore is not None
    transform = gate.proxy.transform(d.pending, 200, "application/json", "")
    assert transform is not None
    call = {"name": "run", "arguments": json.dumps({"command": "git push --force origin"})}
    message = {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": "1", "type": "function", "function": call}],
    }
    answer = {"choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}]}
    out = transform.feed(json.dumps(answer).encode()) + await transform.judged()
    out += transform.finish() + await transform.judged()
    assert b"Action stopped" in out and b"tool_calls" not in out
    # It still cannot hide a value: a finding refuses.
    secret = await gate.send(copilot_chat(f"key {fx.SECRET}"))
    assert isinstance(secret.verdict, Answer) and fx.SECRET.encode() not in secret.verdict.body


async def test_a_surface_whose_actions_nobody_reads_is_said(env: Env) -> None:
    gate = await _gate(env)
    await gate.learn_desktop()
    await gate.policy({"modes": {"tools.policy": "enforce"}, "tools": {"deny": ["x"]}})
    path = f"/api/organizations/{fx.ORG}/chat_conversations/{fx.CONV}/completion"
    for _ in range(2):
        await gate.send(req("POST", "claude.ai", path, fx.chat_body("hello"), cookie=cookie()))
    said = [(e.control, e.rule, e.action) for e in await gate.events()]
    assert said == [("tools.policy", "answer_not_read", "logged")]


# Writes


async def test_a_heavy_write_stops_in_time_and_holds_nobody(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = await _gate(env, proxy_default_gateway="dev")
    await gate.policy({"modes": {"pii.model": "enforce"}})
    monkeypatch.setattr(writes, "STRANGER_SECONDS", 0.3)
    turns = 0

    async def others() -> None:
        nonlocal turns
        while True:
            await asyncio.sleep(0.01)
            turns += 1

    beside = asyncio.create_task(others())
    before = time.process_time()
    adapter = gate.proxy.adapter("PUT", "claude.ai", "/api/x")
    assert adapter is not None
    d = await gate.send(_write({"text": "2 " * 1_000_000}))  # nobody knows the sender
    beside.cancel()
    assert isinstance(d.verdict, Answer) and b"takes too long" in d.verdict.body
    assert time.process_time() - before < 6 and turns > 3


async def test_a_strangers_body_is_short_and_a_persons_is_not(env: Env) -> None:
    gate = await _gate(env)
    adapter = gate.proxy.adapter("PUT", "claude.ai", "/api/x")
    assert adapter is not None
    head = _write(b"")
    assert await gate.proxy.allowance(head, adapter) == (2 * 1024 * 1024, False)
    await gate.learn_desktop()
    assert await gate.proxy.allowance(head, adapter) == (gate.proxy.max_body, True)


async def test_a_write_is_covered_as_the_policys_level_says(env: Env) -> None:
    gate = await _gate(env)
    await gate.learn_desktop()
    await gate.policy({
        "modes": {"pii.model": "enforce", "scope": "enforce"},
        "pii": {"model": {"level": "light"}},
        "scope": {"deny": ["merger"]},
    })
    d = await gate.send(_write({"text": f"Mr. Henry Marsh, {MAIL}, on the merger"}))
    assert isinstance(d.verdict, Rewrite)
    assert MAIL.encode() not in d.verdict.body and b"Marsh" not in d.verdict.body
    found = {(e.control, e.rule, e.action) for e in await gate.events()}
    assert ("scope", "denied_topic", "logged") in found


def test_a_cover_finds_the_same_in_pieces() -> None:
    size = writes.PIECE
    filler = ("caffè " * size)[: size - 20]
    text = f"{filler} {fx.SECRET} {filler} {MAIL} {filler}{MAIL}"
    look = writes.Look("enforce", "enforce", frozenset({"email"}), words=Words(hide=("Falcon",)))
    (out,) = look.cover([text + " about Falcon"], 20)
    assert fx.SECRET not in out and MAIL not in out and "Falcon" not in out
    assert out.count(writes.MARK) == 4 and out.startswith(filler)
    watch = writes.Look("monitor", "monitor", frozenset({"email"}))
    assert watch.cover([text], 20)[0] is text and watch.seen and not watch.covered
    with pytest.raises(writes.TooSlow):
        look.cover([text], -1)


# What could not be read


async def test_a_yes_for_one_body_is_for_that_body(env: Env) -> None:
    from evokai.gateway import force

    gate = await _gate(env)
    await gate.learn_cli()
    names: list[str] = []

    def name_of(control: str, value: str) -> str:
        names.append(value)
        return f"{control}:{value}"

    real, force.name_of = force.name_of, name_of  # ty: ignore[invalid-assignment]
    try:
        allowed = force.allowed
        force.allowed = lambda *_: {"input.unread"}  # ty: ignore[invalid-assignment]
        await gate.policy({"modes": {"input.unread": "enforce"}})
        adapter = gate.proxy.adapter("POST", ANTHROPIC, "/v1/messages")
        assert adapter is not None
        for sent in (b"one", b"two", b""):
            r = req("POST", ANTHROPIC, "/v1/messages", authorization=bearer(fx.ACCESS_TOKEN))
            r.sent = sent
            d = await gate.proxy.decide(r, adapter, "encoding")
            assert isinstance(d.verdict, Answer)
    finally:
        force.name_of, force.allowed = real, allowed
    assert len(names) == len(set(names)) == 2


def test_a_model_request_in_no_format_is_unknown() -> None:
    r = req("POST", OPENAI, "/v1/chat/completions", b"\x00\x01", content_type="application/x-odd")
    with pytest.raises(FormatUnknown):
        a_models.Model().inspect(r)
