"""A turn never ends in an empty bubble reported as a success.

A reasoning model can spend the whole output cap (``max_output_tokens``, reasoning included) and
write nothing: the turn ends as ``max_tokens`` with a short sentence, like ``max_steps``. A
question card ends a turn only when it has a question.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic_ai.models.function import FunctionStreamedResponse

from evokai.db import models as m
from evokai.i18n import message
from tests.conftest import Env, Think, Tool


@pytest.fixture
def cut(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every scripted model call stops at the output cap (the provider's ``length``)."""
    original = FunctionStreamedResponse._get_event_iterator

    async def at_the_cap(self: FunctionStreamedResponse) -> AsyncIterator[Any]:
        async for event in original(self):
            yield event
        self.finish_reason = "length"

    monkeypatch.setattr(FunctionStreamedResponse, "_get_event_iterator", at_the_cap)


def _sentence() -> str:
    return message(None, "turn.maxTokens")


async def _chat_spans(env: Env, done: dict[str, Any]) -> list[dict[str, Any]]:
    await env.settled(done["conversationId"])
    trace = await _turn(env, done["turnId"])
    return [x for x in trace.spans if str(x.get("name", "")).startswith("chat ")]


async def _turn(env: Env, turn_id: str) -> m.Trace:
    async with env.svc.db.session() as s:
        trace = await s.get(m.Trace, turn_id)
    assert trace is not None
    return trace


@pytest.mark.usefixtures("cut")
async def test_an_answer_spent_on_reasoning_says_it_was_cut(env: Env) -> None:
    env.script.add("function:primary", [Think("thinking " * 50)])
    tok = await env.token()
    events = await env.chat(tok["token"], text="Analizza tutto")
    assert events[-1]["type"] == "done" and events[-1]["reason"] == "max_tokens"
    said = "".join(e["delta"] for e in events if e["type"] == "text")
    assert _sentence() and _sentence() in said
    (span,) = await _chat_spans(env, events[-1])
    assert span["attrs"]["stop"] == "max_tokens"
    assert (await _turn(env, events[-1]["turnId"])).reason == "max_tokens"
    # The sentence is kept with the conversation, so a reload shows it too.
    r = await env.client.get(
        "/agent/v1/session/conversation", headers={"Authorization": f"Bearer {tok['token']}"}
    )
    assert _sentence() in r.text


@pytest.mark.usefixtures("cut")
async def test_the_last_call_after_tools_cut_with_nothing_said(env: Env) -> None:
    env.script.add(
        "function:primary", [Tool("orders_month", {"month": "2026-10"})], [Think("hmm " * 40)]
    )
    events = await env.chat((await env.token())["token"], text="Ordini?")
    assert events[-1]["reason"] == "max_tokens"
    assert _sentence() in "".join(e["delta"] for e in events if e["type"] == "text")


@pytest.mark.usefixtures("cut")
async def test_an_answer_cut_after_some_text_stays_an_answer(env: Env) -> None:
    env.script.add("function:primary", ["Ecco i primi numeri"])
    events = await env.chat((await env.token())["token"], text="Numeri?")
    assert events[-1]["reason"] == "end_turn"
    assert _sentence() not in "".join(e["delta"] for e in events if e["type"] == "text")


async def test_an_answer_that_ends_normally_is_unchanged(env: Env) -> None:
    env.script.add("function:primary", ["Fatto."])
    events = await env.chat((await env.token())["token"], text="Ciao")
    assert events[-1]["reason"] == "end_turn"
    (span,) = await _chat_spans(env, events[-1])
    assert span["attrs"]["stop"] == "end_turn"


async def test_a_question_card_without_a_question_does_not_end_the_turn(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evokai.tools import visuals

    monkeypatch.setattr(
        visuals,
        "to_ask",
        lambda _args: {"question": "", "options": ["A", "B"], "multiple": False, "other": False},
    )
    env.script.add(
        "function:primary",
        [Tool("ui_ask", {"question": " ", "options": ["A", "B"]})],
        ["Ti serve A o B?"],
    )
    events = await env.chat((await env.token())["token"], text="Scegli")
    assert events[-1]["reason"] == "end_turn"
    assert not [e for e in events if e["type"] == "ask"]
    assert "Ti serve A o B?" in "".join(e["delta"] for e in events if e["type"] == "text")
