"""Wait phrases: said while the person waits in voice mode, never part of the answer."""

from __future__ import annotations

import asyncio
import itertools
import random
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from evokai.agents.definitions import AgentDef
from evokai.audio.speech.waiting import (
    WaitPhrasesDef,
    WaitPlan,
    WaitTicker,
    built_in_phrases,
    legacy_fillers,
    wait_plan,
)
from evokai.core.config import Settings
from evokai.db import models as m
from tests.conftest import AGENTS_YAML, ORIGIN, Env, Tool, make_env, parse_sse

LEGACY = '      fillers: {"*": "One moment."}\n'


def _agent(**voice: Any) -> AgentDef:
    return AgentDef(name="a", instructions="x", model="function:x", voice=voice)


def _app(**waits: Any) -> SimpleNamespace:
    return SimpleNamespace(defaults={"wait_phrases": waits} if waits else {})


def _phrases(plan: WaitPlan | None) -> tuple[str, ...]:
    assert plan is not None
    return plan.phrases


def _session(locale: str) -> SimpleNamespace:
    return SimpleNamespace(prompt_options={"locale": locale})


# ── settings and inheritance ───────────────────────────────────────────────────────────────────


def test_on_by_default_with_the_built_in_phrases_of_the_session_language() -> None:
    plan = wait_plan(_agent(), _app(), Settings(), _session("it-IT"))
    assert plan is not None
    assert plan.language == "it"
    assert plan.phrases == tuple(built_in_phrases("it"))
    assert "Un attimo, sto verificando." in plan.phrases
    assert (plan.answer_after_ms, plan.tool_after_ms, plan.repeat_ms, plan.quiet_ms) == (
        4500,
        2500,
        10000,
        3000,
    )
    # Without a session language: the application's locale, else English.
    en = wait_plan(_agent(), _app(), Settings())
    assert en is not None and en.language == "en"
    fr = wait_plan(_agent(), SimpleNamespace(defaults={"locale": "fr"}), Settings())
    assert fr is not None and fr.language == "fr"


def test_every_field_is_inherited_from_the_most_specific_level() -> None:
    settings = Settings(wait_repeat_ms=7000, wait_phrases_by_language={"it": ["Deploy."]})
    app = _app(answer_after_ms=1000, quiet_ms=500, phrases={"en": ["App."]})
    agent = _agent(wait_phrases={"answer_after_ms": 2000, "phrases": {"de": ["Agent."]}})
    plan = wait_plan(agent, app, settings, _session("it"))
    assert plan is not None
    assert (plan.answer_after_ms, plan.quiet_ms, plan.repeat_ms, plan.tool_after_ms) == (
        2000,
        500,
        7000,
        2500,
    )
    # Phrases per language: the agent's German, the application's English, the deployment's
    # Italian, the built-in Spanish.
    assert plan.phrases == ("Deploy.",)
    assert _phrases(wait_plan(agent, app, settings, _session("en-GB"))) == ("App.",)
    assert _phrases(wait_plan(agent, app, settings, _session("de"))) == ("Agent.",)
    es = wait_plan(agent, app, settings, _session("es"))
    assert es is not None and es.phrases == tuple(built_in_phrases("es"))


def test_off_at_any_level_and_silent_in_a_language_without_phrases() -> None:
    assert wait_plan(_agent(), _app(), Settings(wait_phrases=False)) is None
    assert wait_plan(_agent(), _app(enabled=False), Settings()) is None
    on = _agent(wait_phrases={"enabled": True})
    assert wait_plan(on, _app(enabled=False), Settings(wait_phrases=False)) is not None
    off = _agent(wait_phrases={"enabled": False})
    assert wait_plan(off, _app(enabled=True), Settings()) is None
    # Never a phrase in another language: Portuguese has none.
    assert wait_plan(_agent(), _app(), Settings(), _session("pt-BR")) is None
    own = _agent(wait_phrases={"phrases": {"pt": ["Um momento."]}})
    assert _phrases(wait_plan(own, _app(), Settings(), _session("pt-BR"))) == ("Um momento.",)


def test_an_agent_with_the_older_fillers_keeps_its_behaviour_and_version() -> None:
    legacy = _agent(fillers={"*": "One moment."})
    assert legacy_fillers(legacy)
    assert wait_plan(legacy, _app(), Settings()) is None
    # An empty phrase (the console wrote one) is no filler.
    assert not legacy_fillers(_agent(fillers={"*": ""}))
    # Setting wait phrases moves the agent to them.
    moved = _agent(fillers={"*": "One moment."}, wait_phrases={"repeat_ms": 5000})
    assert not legacy_fillers(moved)
    assert wait_plan(moved, _app(), Settings()) is not None


def test_agents_without_wait_phrases_keep_their_version() -> None:
    def agent(**voice: Any) -> AgentDef:
        return AgentDef(name="x", instructions="hi", model="m", voice=voice)

    # The versions these definitions had before wait phrases existed.
    plain = agent()
    empty = agent(wait_phrases={})
    assert "wait_phrases" not in plain.content()["voice"]
    assert "wait_phrases" not in empty.content()["voice"]
    assert plain.with_version().version == empty.with_version().version == "0102acef9c7d"
    legacy = agent(fillers={"*": "One moment."})
    assert legacy.with_version().version == "81754479a436"
    own = agent(wait_phrases={"repeat_ms": 5000, "phrases": {"IT": ["Un attimo.", "Un attimo."]}})
    assert own.content()["voice"]["wait_phrases"] == {
        "repeat_ms": 5000,
        "phrases": {"it": ["Un attimo."]},
    }
    assert own.with_version().version != plain.with_version().version


@pytest.mark.parametrize(
    "bad",
    [
        {"phrases": {"italiano": ["x"]}},
        {"phrases": {"it": [""]}},
        {"phrases": {"it": ["x" * 201]}},
        {"phrases": {"it": [f"p{i}" for i in range(21)]}},
        {"repeat_ms": 10},
        {"answer_after_ms": -1},
        {"tool_after_ms": 600_000},
    ],
)
def test_wrong_settings_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        WaitPhrasesDef.model_validate(bad)


def test_every_shipped_language_has_wait_phrases() -> None:
    for lang in ("en", "it", "es", "fr", "de", "sv", "ro"):
        phrases = built_in_phrases(lang)
        assert len(phrases) == 6, lang
        assert all("{" not in p and "[" not in p for p in phrases), lang
    assert built_in_phrases("pt") == []


# ── the ticker ─────────────────────────────────────────────────────────────────────────────────


def _plan(**ms: int) -> WaitPlan:
    values = {"answer_after_ms": 30, "tool_after_ms": 30, "repeat_ms": 40, "quiet_ms": 0}
    return WaitPlan(language="en", phrases=("A", "B", "C"), **{**values, **ms})


async def test_a_slow_answer_gets_phrases_until_the_model_speaks() -> None:
    said: list[str] = []
    ticker = WaitTicker(_plan(), said.append, rng=random.Random(1))  # ruff: ignore[suspicious-non-cryptographic-random-usage]
    ticker.start()
    await asyncio.sleep(0.02)
    assert said == []
    await asyncio.sleep(0.15)
    assert len(said) >= 2
    # Random, never the same twice in a row.
    assert all(a != b for a, b in itertools.pairwise(said))
    ticker.observe({"type": "text", "delta": "Here"})
    n = len(said)
    await asyncio.sleep(0.12)
    assert len(said) == n
    ticker.stop()


async def test_a_long_tool_gets_phrases_but_not_right_after_the_model_spoke() -> None:
    said: list[str] = []
    ticker = WaitTicker(_plan(answer_after_ms=10_000, quiet_ms=200, repeat_ms=200), said.append)
    ticker.start()
    ticker.observe({"type": "text", "delta": "Let me check."})
    ticker.observe({"type": "tool", "name": "orders", "status": "start"})
    await asyncio.sleep(0.1)
    assert said == []  # quiet after the model's own words, though the tool is slow
    await asyncio.sleep(0.2)
    assert len(said) == 1
    # A finished tool does not end the wait: the model still reads its result.
    ticker.observe({"type": "tool", "name": "orders", "status": "done"})
    await asyncio.sleep(0.15)
    assert len(said) == 2
    # Our own phrases are not the model's words.
    ticker.observe({"type": "say", "index": 0, "text": "A", "filler": True})
    await asyncio.sleep(0.2)
    assert len(said) == 3
    ticker.stop()
    await asyncio.sleep(0.25)
    assert len(said) == 3


@pytest.mark.parametrize(
    "event",
    [
        {"type": "client_tool", "name": "pick", "wait": True},
        {"type": "ask", "question": "Which one?"},
        {"type": "confirm", "items": []},
        {"type": "error", "code": "internal"},
        {"type": "say", "index": 0, "text": "Ecco."},
    ],
)
async def test_a_turn_that_waits_for_the_person_or_speaks_stops_the_phrases(
    event: dict[str, Any],
) -> None:
    said: list[str] = []
    ticker = WaitTicker(_plan(), said.append)
    ticker.start()
    ticker.observe(event)
    await asyncio.sleep(0.1)
    assert said == []
    ticker.stop()


# ── a turn ─────────────────────────────────────────────────────────────────────────────────────


async def _slow_turn(env: Env, token: str, text: str, mode: str = "voice") -> list[dict[str, Any]]:
    """A turn whose model waits before it answers, until a wait phrase came."""
    env.script.gate = asyncio.Event()

    async def start() -> list[dict[str, Any]]:
        r = await env.client.post(
            "/agent/v1/session/chat",
            json={"text": text, "mode": mode},
            headers={"Authorization": f"Bearer {token}", "Origin": ORIGIN},
        )
        return parse_sse(r.text)

    task = asyncio.create_task(start())
    await asyncio.wait_for(env.script.waiting.wait(), 10)
    await asyncio.sleep(0.15)
    env.script.gate.set()
    return await task


async def test_a_slow_turn_says_wait_phrases_never_kept_in_the_answer(tmp_path: Path) -> None:
    yaml = AGENTS_YAML.replace(LEGACY, "").replace(
        '  allowed_origins: ["http://app.test"]\n',
        '  allowed_origins: ["http://app.test"]\n  wait_phrases: {answer_after_ms: 20}\n',
        1,
    )
    async with make_env(tmp_path, agents_yaml=yaml) as env:
        env.script.add("function:primary", ["WAIT", "Ecco la risposta."])
        tok = await env.token(locale="it-IT")
        ev = await _slow_turn(env, tok["token"], "Quanti ordini?")
        start = next(e for e in ev if e["type"] == "conversation")
        assert start["waitPhrases"] is True
        says = [e for e in ev if e["type"] == "say"]
        waits = [e for e in says if e.get("filler")]
        answer = [e for e in says if not e.get("filler")]
        assert waits and all(e["text"] in built_in_phrases("it") for e in waits)
        assert [e["text"] for e in answer] == ["Ecco la risposta."]
        # One sequence of segments, the wait phrases first.
        assert [e["index"] for e in says] == list(range(len(says)))
        assert says.index(answer[0]) > says.index(waits[0])
        # Never in the answer, the history or the transcript.
        text = "".join(e["delta"] for e in ev if e["type"] == "text")
        assert text == "Ecco la risposta."
        await env.settled(tok["conversationId"])
        conv = (
            await env.client.get(
                "/agent/v1/session/conversation",
                headers={"Authorization": f"Bearer {tok['token']}"},
            )
        ).json()
        kept = " ".join(str(m.get("text") or "") for m in conv["messages"])
        assert not any(p in kept for p in built_in_phrases("it"))
        async with env.svc.db.session() as s:
            rows = await s.execute(
                sa.select(m.Turn).where(m.Turn.session_id == tok["conversationId"])
            )
            turn = rows.scalars().one()
        assert turn.timings["waitPhrases"] == len(waits)
        assert turn.timings["firstSayMs"] >= 100  # the answer's first segment, not a wait phrase

        # Text mode: no phrases, and the turn does not claim any.
        env.script.add("function:primary", ["WAIT", "Ecco."])
        ev = await _slow_turn(env, tok["token"], "Ancora?", mode="text")
        assert "waitPhrases" not in next(e for e in ev if e["type"] == "conversation")
        assert not [e for e in ev if e["type"] == "say"]

        # An application that turns them off.
        r = await env.client.patch(
            "/agent/v1/admin/application",
            headers={"Authorization": f"Bearer {env.admin_key}"},
            json={"wait_phrases": {"enabled": False}},
        )
        assert r.status_code == 200, r.text
        env.script.add("function:primary", ["WAIT", "Ecco."])
        tok = await env.token(locale="it-IT")
        ev = await _slow_turn(env, tok["token"], "E ora?")
        assert "waitPhrases" not in next(e for e in ev if e["type"] == "conversation")
        assert not [e for e in ev if e["type"] == "say" and e.get("filler")]


async def test_the_older_fillers_still_say_one_phrase_for_a_slow_tool(env: Env) -> None:
    # The test agent keeps ``fillers: {"*": "One moment."}`` (EVOKAI_FILLER_AFTER_MS 10 here),
    # even when its application asks for quick wait phrases.
    r = await env.client.patch(
        "/agent/v1/admin/application",
        headers={"Authorization": f"Bearer {env.admin_key}"},
        json={"wait_phrases": {"answer_after_ms": 20}},
    )
    assert r.status_code == 200, r.text
    env.script.add("function:primary", ["WAIT", Tool("orders_month", {"period": "May"})], ["Done."])
    tok = await env.token()
    ev = await _slow_turn(env, tok["token"], "Orders?")
    assert next(e for e in ev if e["type"] == "conversation")["waitPhrases"] is True
    waits = [e["text"] for e in ev if e["type"] == "say" and e.get("filler")]
    # Nothing for the slow answer: only the older phrase of a slow tool, at most once.
    assert waits in ([], ["One moment."])


async def test_the_application_sets_checks_exports_and_bootstraps_them(
    env: Env, tmp_path: Path
) -> None:
    from evokai.agents.bootstrap import bootstrap

    adm = {"Authorization": f"Bearer {env.admin_key}"}
    got = (await env.client.get("/agent/v1/admin/application", headers=adm)).json()
    assert got["wait_phrases"] is None
    default = got["waitPhrasesDefault"]
    assert default["enabled"] is True and default["repeat_ms"] == 10000
    assert default["phrases"]["it"] == built_in_phrases("it")
    for bad in ({"phrases": {"italian": ["x"]}}, {"repeat_ms": 1}, {"phrases": {"it": [""]}}):
        r = await env.client.patch(
            "/agent/v1/admin/application", headers=adm, json={"wait_phrases": bad}
        )
        assert r.status_code in (400, 422), bad
    body = {"repeat_ms": 6000, "phrases": {"it": ["Un momento."], "en": []}}
    r = await env.client.patch(
        "/agent/v1/admin/application", headers=adm, json={"wait_phrases": body}
    )
    assert r.status_code == 200, r.text
    got = (await env.client.get("/agent/v1/admin/application", headers=adm)).json()
    assert got["wait_phrases"] == {"repeat_ms": 6000, "phrases": {"it": ["Un momento."]}}
    text = (await env.client.get("/agent/v1/admin/export", headers=adm)).json()["yaml"]
    assert "wait_phrases:" in text and "Un momento." in text
    (tmp_path / "copy.yaml").write_text(text.replace("slug: test", "slug: copy"), "utf-8")
    copy_id = await bootstrap(env.svc.store, env.svc.keyring, tmp_path / "copy.yaml", {})
    copy = await env.svc.store.applications.get(copy_id)
    assert copy is not None
    assert copy.defaults["wait_phrases"] == {"repeat_ms": 6000, "phrases": {"it": ["Un momento."]}}
    r = await env.client.patch(
        "/agent/v1/admin/application", headers=adm, json={"wait_phrases": None}
    )
    got = (await env.client.get("/agent/v1/admin/application", headers=adm)).json()
    assert got["wait_phrases"] is None
