"""The caps of a person hold for what the gateway's proxy lets through."""

import asyncio
import json
from typing import Any

import pytest

from evokai.gateway.proxy import service
from evokai.gateway.proxy.adapters import openai
from evokai.gateway.relay import Usage
from tests import proxy_fixtures as fx
from tests.conftest import Env
from tests.test_gateway_proxy import (
    GW,
    OP,
    Gate,
    _gate,
    chat_path,
    cli_message,
    cookie,
    req,
)
from tests.test_gateway_proxy_openai import bearer, codex_upgrade, copilot_chat, frame, learn_github

LONG = "some words " * 400


async def _capped(env: Env, tokens: int = 2_000) -> Gate:
    gate = await _gate(env, ("anthropic", "openai", "github"))
    r = await env.client.patch(f"{GW}/{gate.id}", json={"tokens_per_day": tokens}, headers=OP)
    assert r.status_code == 200, r.text
    env.svc.gateway.forget(gate.id)
    await gate.learn_cli()
    await gate.learn_desktop()
    return gate


async def _under_way(gate: Gate, person: Any) -> int:
    """The tokens that count as under way for a person."""
    shared, key = gate.env.svc.shared, f"gw:under-way:{person.counted}"
    weight = await shared.hold(key, "probe", 0, 60)
    await shared.drop(key, "probe")
    return weight


def _chat(text: str) -> Any:
    return req("POST", "claude.ai", chat_path(), fx.chat_body(text), cookie=cookie())


@pytest.mark.parametrize("make", [cli_message, _chat])
async def test_a_cap_holds_for_requests_sent_together(env: Env, make: Any) -> None:
    gate = await _capped(env)
    sent = await asyncio.gather(*(gate.send(make(f"{i} {LONG}")) for i in range(6)))
    gone = [d for d in sent if d.verdict is None]
    assert 1 <= len(gone) < 6
    person = gone[0].pending.person
    assert await _under_way(gate, person) > 0
    for d in gone:
        gate.proxy.done(d.pending, 200, None, "forwarded", None)
    await gate.env.svc.gateway.idle()
    assert await _under_way(gate, person) == 0


async def test_nothing_stays_reserved_after_a_refusal(env: Env) -> None:
    gate = await _capped(env, 100_000)
    await gate.policy({"modes": {"input.secrets": "enforce"}})
    ok = await gate.send(cli_message("hello"))
    person = ok.pending.person
    gate.proxy.done(ok.pending, 200, None, "disconnected", None)
    for r in (cli_message(f"key {fx.SECRET}"), _chat(f"key {fx.SECRET}")):
        assert (await gate.send(r)).verdict is not None
    await gate.env.svc.gateway.idle()
    assert await _under_way(gate, person) == 0


async def test_nothing_stays_reserved_after_an_error(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = await _capped(env, 100_000)
    ok = await gate.send(cli_message("hello"))
    person = ok.pending.person
    gate.proxy.dropped(ok)
    await gate.env.svc.gateway.idle()
    assert await _under_way(gate, person) == 0 and ok.pending is None

    async def fails(*_: Any) -> Any:  # ruff: ignore[unused-async]
        raise RuntimeError

    monkeypatch.setattr(env.svc.gateway, "_first_seen", fails)
    with pytest.raises(RuntimeError):
        await gate.send(cli_message("hello"))
    assert await _under_way(gate, person) == 0


async def test_a_message_of_codex_counts_until_its_answer_ends(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "PROOF_SECONDS", 0.01)
    gate = await _capped(env)
    adapter = openai.CodexSocket()
    content = frame(fx.codex_create(LONG))
    frames = [await gate.proxy.frame(codex_upgrade(), adapter, content) for _ in range(6)]
    gone = [f for f in frames if f.pending is not None]
    assert 1 <= len(gone) < 6
    for f in gone:
        gate.proxy.done(f.pending, 101, None, "forwarded", None)
    await gate.env.svc.gateway.idle()
    assert await _under_way(gate, gone[0].pending.person) == 0
    other = frame({"type": "response.new", "model": "m", "input": "some words to send"})
    strange = await gate.proxy.frame(codex_upgrade(), adapter, other)
    await gate.env.svc.gateway.idle()
    assert not strange.drop
    assert any(r.surface == "codex" and r.model == "m" for r in await gate.records())


async def test_inline_suggestions_stop_at_the_cap(env: Env) -> None:
    gate = await _capped(env, 1_000)
    await learn_github(gate, "/copilot_internal/user", fx.copilot_user())
    await learn_github(gate, "/copilot_internal/v2/token", fx.copilot_token_answer())

    def suggestion() -> Any:
        return req(
            "POST",
            "api.business.githubcopilot.com",
            "/v1/engines/fake-codex/completions",
            fx.copilot_completion("x = "),
            authorization=bearer(fx.copilot_token()),
        )

    assert (await gate.send(suggestion())).verdict is None
    chat = await gate.send(copilot_chat("hello"))
    assert chat.verdict is None
    usage = Usage("github", "application/json")
    usage.input_tokens = 5_000
    await gate.env.svc.gateway._record(
        chat.pending.gw,
        chat.pending.person,
        "github",
        "m",
        "forwarded",
        200,
        10,
        0.0,
        usage=usage,
    )
    gate.proxy.done(chat.pending, 200, None, "forwarded", None)
    await gate.env.svc.gateway.idle()
    stopped = await gate.send(suggestion())
    assert stopped.verdict is not None
    assert json.loads(stopped.verdict.body.split(b"data: ")[1])["choices"][0]["text"] == ""
    assert "gateway.cap" in {e.control for e in await gate.events()}


async def test_a_long_body_is_read_away_from_the_others(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = await _capped(env, 10_000_000)
    apart: list[bool] = []
    real = asyncio.to_thread

    async def seen(work: Any, *args: Any) -> Any:
        apart.append(True)
        return await real(work, *args)

    monkeypatch.setattr(asyncio, "to_thread", seen)
    assert (await gate.send(_chat("short"))).verdict is None
    assert not apart
    assert (await gate.send(_chat("some words " * 10_000))).verdict is None
    assert apart
