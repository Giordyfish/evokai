"""An application's rules on models, met by what really sends content to a model."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    BinaryContent,
    CompactionPart,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.tools import ToolDefinition

from evokai.core.errors import ConfigError
from evokai.db import models as m
from evokai.gateway import model_rules
from evokai.llm import content_rules
from evokai.llm.content_rules import ModelRefused, content_of
from tests.conftest import Env, Tool

ADA = "ada" + "@" + "example.org"
URL = "/agent/v1/admin/model-rules"
PERSONAL = {"name": "Personal data", "when": {"data": ["personal"]}}
ONLY_BACKUP = {**PERSONAL, "then": "only", "to": ["function:backup"]}
REFUSE = {**PERSONAL, "then": "refuse"}


@pytest.fixture(autouse=True)
def _away(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scripted models and engines stand for providers: nothing here runs inside Evokai."""
    monkeypatch.setattr(content_rules, "stays_here", lambda _name: False)


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


async def _rules(env: Env, *items: dict[str, Any], status: int = 200) -> dict[str, Any]:
    r = await env.client.put(URL, json={"items": list(items)}, headers=_adm(env))
    assert r.status_code == status, r.text
    return r.json()


async def _app(env: Env) -> m.Application:
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None
    return app


async def _events(env: Env) -> list[m.SecurityEvent]:
    async with env.svc.db.session() as s:
        q = sa.select(m.SecurityEvent).where(m.SecurityEvent.control == content_rules.CONTROL)
        return list((await s.execute(q)).scalars())


def _asked(env: Env) -> list[str]:
    return [name for name, _ in env.script.seen]


async def _chat(env: Env, text: str, **token: Any) -> list[dict[str, Any]]:
    return await env.chat((await env.token(**token))["token"], text=text)


def _error(events: list[dict[str, Any]]) -> dict[str, Any]:
    return next(e for e in events if e["type"] == "error")


# ── turns ────────────────────────────────────────────────────────────────────────────────────────


async def test_the_chain_keeps_only_the_models_a_rule_allows(env: Env) -> None:
    await _rules(env, ONLY_BACKUP)
    env.script.add("function:backup", ["Written."])
    events = await _chat(env, f"Write to {ADA}")
    assert _asked(env) == ["function:backup"]
    assert "".join(e["delta"] for e in events if e["type"] == "text") == "Written."
    (event,) = await _events(env)
    assert (event.rule, event.details["model"]) == ("other_models_only", "function:primary")
    assert ADA not in json.dumps(event.details) and event.snippet == ""


async def test_what_no_rule_fits_goes_where_it_went(env: Env) -> None:
    await _rules(env, ONLY_BACKUP)
    await _chat(env, "Hello")
    assert _asked(env) == ["function:primary"]
    assert await _events(env) == []


async def test_none_left_is_a_refusal_the_person_reads(env: Env) -> None:
    for rule in (REFUSE, {**PERSONAL, "then": "only", "to": ["mistral:*"]}):
        await _rules(env, rule)
        said = _error(await _chat(env, f"Write to {ADA}"))
        assert said["code"] == "model_rule" and "rule" in said["message"]
        assert "Personal data" not in said["message"]
    italian = _error(await _chat(env, f"Scrivi a {ADA}", locale="it"))
    assert "regola" in italian["message"]
    assert env.script.seen == []


async def test_a_tool_s_answer_is_read_before_the_next_call(env: Env) -> None:
    """The first call holds nothing; the second would carry what the tool answered."""
    await _rules(env, ONLY_BACKUP)
    env.mcp.extra = {"customer": ADA}
    env.script.add("function:primary", [Tool("orders_month", {"period": "2026-10"})])
    env.script.add("function:backup", ["24 orders."])
    await _chat(env, "How many orders?")
    assert _asked(env) == ["function:primary", "function:backup"]


async def test_an_earlier_message_counts_in_the_next_turn(env: Env) -> None:
    tok = (await env.token())["token"]
    await env.chat(tok, text=f"I am {ADA}")
    await _rules(env, REFUSE)
    env.script.seen.clear()
    assert _error(await env.chat(tok, text="And now?"))["code"] == "model_rule"
    assert env.script.seen == []


async def test_a_retry_on_a_fallback_reads_the_rules_for_that_model(env: Env) -> None:
    """The first model may have it and does not answer: the second may not."""
    await _rules(env, {**PERSONAL, "then": "only", "to": ["function:primary"]})
    env.script.add("function:primary", ModelHTTPError(503, "primary", "busy"))
    assert _error(await _chat(env, f"Write to {ADA}"))["code"] == "model_rule"
    assert _asked(env) == ["function:primary"]


async def test_a_refused_model_is_not_a_broken_one(env: Env) -> None:
    await _rules(env, ONLY_BACKUP)
    await _chat(env, f"Write to {ADA}")
    env.script.seen.clear()
    await _chat(env, "Hello")
    assert _asked(env) == ["function:primary"]


# ── closed when it cannot read ───────────────────────────────────────────────────────────────────


async def test_rules_that_cannot_be_read_refuse_everything(env: Env) -> None:
    stored = [{"name": "Later", "then": "something_new"}]
    await env.svc.store.applications.update(env.app_id, model_rules=stored)
    assert _error(await _chat(env, "Hello"))["code"] == "model_rule"
    assert env.script.seen == []
    assert [e.rule for e in await _events(env)] == ["rule_not_readable"]
    assert (await env.client.get(URL, headers=_adm(env))).json()["readable"] is False


async def test_a_check_that_breaks_refuses(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    await _rules(env, ONLY_BACKUP)

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("the detector is gone")

    monkeypatch.setattr(model_rules, "decide", broken)
    assert _error(await _chat(env, "Hello"))["code"] == "model_rule"
    assert env.script.seen == []
    assert {e.rule for e in await _events(env)} == {"check_failed"}


async def test_no_rules_no_wrapper(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing in between: the catalogue's own model, and nothing decided."""

    def never(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("read without rules")

    monkeypatch.setattr(env.svc.models, "decide", never)
    app = await _app(env)
    model = env.svc.models.model(app, "function:primary")
    assert model is env.svc.catalog.get("function:primary")
    await _rules(env)
    assert (await _app(env)).model_rules is None
    await env.svc.models.check(app, "function:primary", [ADA])
    await _chat(env, f"Write to {ADA}")
    assert _asked(env) == ["function:primary"]


# ── the other ways to a model ────────────────────────────────────────────────────────────────────


async def test_a_run_of_a_server_agent(env: Env) -> None:
    from tests.test_server_runs import TRIAGE, _put, _run

    await _put(env, TRIAGE)
    await _rules(env, ONLY_BACKUP)
    env.script.add(
        "function:backup", [Tool("final_result", {"category": "order", "priority": 2}, "o")]
    )
    r = await _run(env, "triage", input=f"From {ADA}: it never came")
    assert r.status_code == 200, r.text
    assert _asked(env) == ["function:backup"]
    await _rules(env, REFUSE)
    r = await _run(env, "triage", input=f"From {ADA}: it never came")
    assert (r.status_code, r.json()["error"]) == (403, "model_rule")
    assert _asked(env) == ["function:backup"]


async def test_the_workers_route(env: Env) -> None:
    from tests.test_capability_worker import _model_call, _register, _running_token

    await _register(env, "worker", worker=True)
    token = await _running_token(env)
    await _rules(env, {"name": "All", "then": "refuse"})
    r = await _model_call(env, token)
    assert (r.status_code, r.json()["error"]) == (403, "model_rule")
    assert env.script.seen == []


async def test_a_document_and_a_question_on_their_way_to_an_embedding_model(env: Env) -> None:
    from tests.test_knowledge import KB, _base, _ready

    kb = await _base(env)
    await _ready(env, "open.md", "# Hours\n\nThe shop opens at nine.\n")
    await _rules(env, REFUSE)
    doc = await _ready(env, "staff.md", f"# Staff\n\nWrite to {ADA} for the rota.\n")
    assert doc["status"] == "failed" and "rule on models" in doc["reason"]
    app = await _app(env)
    bases = [b for b in await env.svc.knowledge.repo.bases(app.id) if b.name == kb["name"]]
    # The words of the question are still looked for here, where nothing leaves.
    found = await env.svc.knowledge.search(app, bases, f"opens nine {ADA}", groups=None)
    assert [f.document.title for f in found] == ["Hours"]
    r = await env.client.put(
        f"{KB}/norme", json={**kb, "retrieval": {"hybrid": False}}, headers=_adm(env)
    )
    if r.status_code == 200:
        bases = [b for b in await env.svc.knowledge.repo.bases(app.id) if b.name == kb["name"]]
        with pytest.raises(ModelRefused):
            await env.svc.knowledge.search(app, bases, f"opens nine {ADA}", groups=None)


async def test_a_subagent(env: Env) -> None:
    from tests.test_capabilities import RESEARCHER, _enable

    r = await env.client.put(
        "/agent/v1/admin/agents/researcher", json=RESEARCHER, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    await _enable(env, "subagents", subagents=["researcher"])
    when = {"data": ["personal"], "models": ["function:child"]}
    await _rules(env, {"name": "Not to the child", "when": when, "then": "refuse"})
    task = {"agent_name": "researcher", "task": f"Find {ADA}"}
    env.script.add("function:primary", [Tool("delegate_task", task)], ["I could not."])
    await _chat(env, "Ask the researcher")
    assert _asked(env) == ["function:primary", "function:primary"]
    assert [e.details["model"] for e in await _events(env)] == ["function:child"]


async def test_the_summary_of_a_long_conversation(env: Env) -> None:
    """The model of the summary may not read it: nothing is folded, and the chain answers."""
    from tests.test_capabilities import _enable

    await _enable(env, "compaction", {"keep_tokens": 500})
    env.svc.settings.history_messages = 4
    tok = (await env.token())["token"]
    for text in (f"I am {ADA}", f"Two {ADA}", f"Three {ADA}"):
        await env.chat(tok, text=text)

    async def written() -> list[Any]:
        async with env.svc.db.session() as s:
            rows = (await s.execute(sa.select(m.ConversationSummary))).scalars()
            return [(r.id, r.updated_at) for r in rows]

    before = await written()
    await _rules(env, ONLY_BACKUP)
    env.script.seen.clear()
    await env.chat(tok, text="Four")
    assert await written() == before
    assert not any("Summar" in str(x) for name, x in env.script.seen if name != "function:backup")
    assert any(e.rule == "other_models_only" for e in await _events(env))


async def test_the_episode_of_a_conversation_is_refused_once(env: Env) -> None:
    items = (await env.client.get("/agent/v1/admin/agents", headers=_adm(env))).json()["items"]
    helper = next(a for a in items if a["name"] == "helper")
    helper = {k: v for k, v in helper.items() if k != "version"} | {"memory": {"episodes": True}}
    r = await env.client.put("/agent/v1/admin/agents/helper", json=helper, headers=_adm(env))
    assert r.status_code == 200, r.text
    tok = (await env.token())["token"]
    for text in ("Check the orders", "Refund them"):
        await env.chat(tok, text=text)
    await _rules(env, {"name": "All", "then": "refuse"})
    env.script.seen.clear()
    later = datetime.now(UTC) + timedelta(hours=1)
    for _ in range(3):
        assert await env.svc.memory.summarize_finished(later) == 0
    assert env.script.seen == [] and len(await _events(env)) == 1


async def test_the_judge_of_the_evals(env: Env) -> None:
    from evokai.evals.checks import Grading

    app = await _app(env)
    app.defaults = {**(app.defaults or {}), "eval_judge_model": "function:judge"}
    app.model_rules = [REFUSE]
    agent = await env.svc.agents.active(app.id, "helper")
    judge = env.svc.evals.judge(app, agent.name)
    assert judge is not None
    with pytest.raises(ModelRefused):
        await judge(Grading(rubric="Is it polite?", answer=f"Dear {ADA}", question="Hi"))
    assert env.script.seen == []


def _not_to(model: str) -> dict[str, Any]:
    return {"name": "Not to this one", "when": {"models": [model]}, "then": "refuse"}


async def test_the_check_of_the_sources_says_it_could_not_be_made(env: Env) -> None:
    from tests import test_source_check as sources
    from tests.test_knowledge import _base, _ready

    await _base(env)
    await _ready(env, "reclami.md", sources.NOTE)
    await sources._agent(env, model="function:judge")
    await _rules(env, _not_to("function:judge"))
    await sources._ask(env)
    (row,) = await sources._rows(env)
    assert (row.status, row.reason) == ("not_checked", "model")
    assert set(_asked(env)) == {"function:primary"}


async def test_a_proposal_is_not_drafted_by_a_model_that_may_not_read_the_cases(env: Env) -> None:
    from tests import test_improvements as improvements

    await improvements._setup(env)
    await improvements._dislike(env, "Fate consegne in montagna?", "Costano 9 euro.")
    await _rules(env, _not_to("function:primary"))
    env.script.seen.clear()
    got = await improvements._propose(env, improvements.GOOD)
    assert (got["status"], got["reason"]) == ("failed", "model")
    assert env.script.seen == []


async def test_an_unanswered_question_is_grouped_by_its_words(env: Env) -> None:
    from evokai.db.repositories import Who
    from tests.test_knowledge import _base

    await _base(env)
    app = await _app(env)
    agent = await env.svc.agents.active(app.id, "helper")
    embed = env.svc.engine.questions._embed
    text = "Fate consegne in montagna?"
    vector, model = await embed(app, agent, Who(app.id, "u1"), text, "s", "t")
    assert vector and model
    app.model_rules = [_not_to(model.rpartition("/")[0])]
    assert await embed(app, agent, Who(app.id, "u1"), text, "s", "t") == (None, None)


async def test_a_gateway_s_supervisor_keeps_to_the_gateway_s_rules(env: Env) -> None:
    from evokai.gateway import supervisor
    from evokai.identity.models import GatewayPerson

    gw: Any = await _app(env)
    person = GatewayPerson(gw.id, "", "")

    async def ask(*items: dict[str, Any]) -> str:
        gw.gateway = {"model_rules": list(items)}
        return await env.svc.gateway.ask(
            gw, person, "claude_code", "function:primary", "Judge", f"mail {ADA}"
        )

    env.script.add("function:primary", ["fine"], ["fine"])
    assert await ask() == "fine"
    assert await ask({**PERSONAL, "then": "send", "to": ["function:primary"]}) == "fine"
    for rule in (REFUSE, {**PERSONAL, "then": "send", "to": ["mistral:small"]}, {"then": "x"}):
        with pytest.raises(supervisor.Unavailable):
            await ask(rule)
    assert len(env.script.seen) == 2


# ── everything that is sent ──────────────────────────────────────────────────────────────────────


def _request(*parts: Any) -> list[Any]:
    return [ModelRequest(parts=list(parts))]


@pytest.mark.parametrize(
    "messages",
    [
        _request(UserPromptPart(["Hello", f"I am {ADA}"])),
        _request(ToolReturnPart("find", {"people": [{"kind": "file", "mail": ADA}]}, "c1")),
        _request(ToolReturnPart("find", {ADA: 3}, "c1")),
        [ModelResponse(parts=[TextPart(f"Wrote to {ADA}")])],
        [ModelResponse(parts=[CompactionPart(content=f"They are {ADA}")])],
        [ModelRequest(parts=[UserPromptPart("Hello")], instructions=f"Speak with {ADA}")],
    ],
)
def test_every_part_is_read(messages: list[Any]) -> None:
    texts, unread = content_of(messages)
    assert any(ADA in t for t in texts) and not unread


@pytest.mark.parametrize(
    "messages",
    [
        _request(UserPromptPart(["Look", BinaryContent(b"\x89PNG", media_type="image/png")])),
        _request(ToolReturnPart("shot", BinaryContent(b"%PDF", media_type="image/png"), "c1")),
        [ModelResponse(parts=[CompactionPart(encrypted_content="gAAAA", provider_name="openai")])],
    ],
)
def test_what_nobody_can_read_counts_as_unread(messages: list[Any]) -> None:
    assert content_of(messages)[1]


async def test_the_descriptions_of_the_tools_are_sent_too(env: Env) -> None:
    await _rules(env, REFUSE)
    model = env.svc.models.model(await _app(env), "function:primary")
    tool = ToolDefinition(name="ask", description=f"Ask {ADA}", parameters_json_schema={})
    with pytest.raises(ModelRefused):
        await model.request(
            _request(UserPromptPart("Hello")), None, ModelRequestParameters(function_tools=[tool])
        )


async def test_unread_content_and_long_content(env: Env) -> None:
    app = await _app(env)
    app.model_rules = [
        {"name": "Files", "when": {"data": ["unread"]}, "then": "refuse"},
        {"name": "Long", "when": {"over_chars": 10}, "then": "only", "to": ["function:other"]},
    ]
    check = env.svc.models.check
    await check(app, "function:primary", ["short"])
    with pytest.raises(ModelRefused):
        await check(app, "function:primary", ["short"], unread=True)
    with pytest.raises(ModelRefused):
        await check(app, "function:primary", ["sixsix", "sixsix"])
    await check(app, "function:other", ["sixsix", "sixsix"])


async def test_an_exception_and_a_condition_on_the_model(env: Env) -> None:
    app = await _app(env)
    app.model_rules = [
        {**PERSONAL, "when": {"data": ["personal"], "models": ["mistral:*"]}, "then": "pass"},
        {**PERSONAL, "then": "refuse"},
    ]
    await env.svc.models.check(app, "mistral:mistral-large", [ADA])
    with pytest.raises(ModelRefused):
        await env.svc.models.check(app, "openai:gpt-5", [ADA])


# ── speech and the guard's classifiers ───────────────────────────────────────────────────────────


async def test_a_classifier_that_may_not_read_is_not_asked(env: Env) -> None:
    app = await _app(env)
    when = {"data": ["personal"], "models": ["azure-prompt-shields"]}
    app.model_rules = [{"name": "Not there", "when": when, "then": "refuse"}]
    with pytest.raises(ModelRefused):
        await env.svc.guard.may_read(app, "azure_prompt_shields", ADA)
    await env.svc.guard.may_read(app, "azure_prompt_shields", "Hello")
    await env.svc.guard.may_read(app, "openai_moderation", ADA)
    env.svc.guard.rules = None
    with pytest.raises(RuntimeError):
        await env.svc.guard.may_read(app, "openai_moderation", "Hello")


@pytest.fixture
async def spoken(env: Env) -> AsyncIterator[Any]:
    pytest.importorskip("pipecat")
    from tests.test_speech_routes import _app as speech_app
    from tests.test_speech_routes import _client

    async with _client(speech_app(env)) as client:
        yield client


async def test_a_voice_and_a_recogniser(env: Env, spoken: Any) -> None:
    from tests.test_speech_routes import _h, _wav

    await _rules(env, REFUSE, {"name": "Files", "when": {"data": ["unread"]}, "then": "refuse"})
    say = "/agent/v1/session/speech"
    tok = (await env.token())["token"]
    # A voice gets personal data as neutral words, unless the application says otherwise.
    r = await spoken.post(say, json={"text": f"Write to {ADA}"}, headers=_h(tok))
    assert r.status_code == 200
    app = await _app(env)
    off = {**(app.defaults or {}), "speech_redaction": False}
    await env.svc.store.applications.update(app.id, defaults=off)
    r = await spoken.post(say, json={"text": f"Write to {ADA}"}, headers=_h(tok))
    assert (r.status_code, r.json()["error"]) == (403, "model_rule")
    assert (await spoken.post(say, json={"text": "Hello"}, headers=_h(tok))).status_code == 200
    r = await spoken.post(
        "/agent/v1/session/transcribe",
        content=_wav(0.5),
        headers={**_h(tok), "Content-Type": "audio/wav"},
    )
    assert (r.status_code, r.json()["error"]) == (403, "model_rule")


async def test_in_a_voice_session_a_refused_sentence_stays_written(env: Env) -> None:
    pytest.importorskip("pipecat")
    from evokai.audio.voice.agent import EvokaiAgentProcessor

    async def may_say(texts: list[str]) -> None:  # ruff: ignore[unused-async]
        if any(ADA in t for t in texts):
            raise ModelRefused

    agent = EvokaiAgentProcessor(engine=env.svc.engine, principal=None, may_say=may_say)  # ty: ignore[invalid-argument-type]
    assert not await agent._may_say([ADA])
    assert await agent._may_say(["Hello"])


def test_a_service_is_never_taken_for_a_model_of_the_default_provider() -> None:
    """A name without a provider is Bedrock's: a rule for Bedrock must not let a voice through."""
    from evokai.guard.classifiers import CLASSIFIER_IDS, MODERATION_IDS, PROCESSORS
    from evokai.knowledge import readers
    from evokai.llm import providers

    def lets(to: str, name: str) -> bool:
        (rule,) = content_rules.parse([{"name": "x", "then": "only", "to": [to]}])
        return rule.lets(name)

    services = [PROCESSORS.get(x, x) for x in (*CLASSIFIER_IDS, *MODERATION_IDS)]
    services += [c.processor for c in vars(readers).values() if hasattr(c, "processor")]
    assert len(services) > len(CLASSIFIER_IDS) + len(MODERATION_IDS)
    for service in (*services, "tts:elevenlabs", "stt:azure"):
        assert service.startswith(("tts:", "stt:")) or service in providers.current().processors
        assert not lets("bedrock:*", service)
        assert lets(service, service)
    assert lets("tts:*", "tts:elevenlabs") and not lets("tts:*", "stt:azure")
    assert lets("bedrock:*", "eu.anthropic.claude-haiku-4-5-v1:0")
    assert lets("ollama:*", "ollama:llama3") and not lets("ollama:*", "openai:gpt-5")
    assert not lets("claude-*", "anthropic:claude-opus-5")  # Bedrock's, as it is shown once saved


# ── where a model runs ───────────────────────────────────────────────────────────────────────────


def test_only_what_runs_inside_evokai_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    here = content_rules.stays_here
    assert here("tts:kokoro") and here("stt:whisper") and here("prompt-guard")
    for away in ("tts:piper", "ollama:llama3", "openai:gpt-5", "azure-prompt-shields", "unknown"):
        assert not here(away), away


# ── the routes ───────────────────────────────────────────────────────────────────────────────────


async def test_only_who_manages_the_application_reads_and_changes_them(env: Env) -> None:
    tok = (await env.token())["token"]
    for key in (env.server_key, tok, "nobody"):
        h = {"Authorization": f"Bearer {key}"}
        assert (await env.client.get(URL, headers=h)).status_code in {401, 403}
        assert (await env.client.put(URL, json={"items": []}, headers=h)).status_code in {401, 403}
        r = await env.client.post(f"{URL}/try", json={"text": "x", "model": "a:b"}, headers=h)
        assert r.status_code in {401, 403}
    assert (await _app(env)).model_rules is None


async def test_a_change_is_checked_and_recorded(env: Env) -> None:
    for bad in (
        {**PERSONAL, "then": "only"},
        {**PERSONAL, "then": "only", "to": ["two words"]},
        {**PERSONAL, "then": "send", "to": ["a:b"]},
        {"name": "", "then": "refuse"},
        {"name": "x", "then": "refuse", "when": {"people": ["k1"]}},
    ):
        r = await env.client.put(URL, json={"items": [bad]}, headers=_adm(env))
        assert r.status_code == 400, bad
    saved = await _rules(env, ONLY_BACKUP)
    assert saved["items"][0]["to"] == ["function:backup"] and saved["readable"]
    async with env.svc.db.session() as s:
        q = sa.select(m.AuditEntry).where(m.AuditEntry.action == "model_rules.put")
        (row,) = (await s.execute(q)).scalars()
    assert "Personal data" in json.dumps([row.before, row.after])


async def test_a_text_can_be_tried_and_nothing_is_kept(env: Env) -> None:
    async def attempt(**body: Any) -> dict[str, Any]:
        r = await env.client.post(f"{URL}/try", json=body, headers=_adm(env))
        assert r.status_code == 200, r.text
        return r.json()

    said = await attempt(text=ADA, model="openai:gpt-5", items=[REFUSE])
    assert (said["outcome"], said["rule"]) == ("refused", "Personal data") and said["found"]
    assert (await attempt(text=ADA, model="openai:gpt-5"))["outcome"] == "passes"
    await _rules(env, ONLY_BACKUP)
    assert (await attempt(text=ADA, model="openai:gpt-5"))["outcome"] == "refused"
    assert (await attempt(text=ADA, model="function:backup"))["outcome"] == "passes"
    assert await _events(env) == [] and env.script.seen == []


async def test_a_text_tried_on_what_runs_here(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    body = {"text": ADA, "model": "tts:kokoro", "items": [REFUSE]}
    said = (await env.client.post(f"{URL}/try", json=body, headers=_adm(env))).json()
    assert (said["outcome"], said["here"], said["steps"]) == ("passes", True, [])


def test_the_config_file_sets_them() -> None:
    from evokai.agents.bootstrap import _model_rules

    assert _model_rules([ONLY_BACKUP]) == [ONLY_BACKUP]
    assert _model_rules(None) is None
    with pytest.raises(ConfigError):
        _model_rules([{"name": "x", "then": "only"}])
