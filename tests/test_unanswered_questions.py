"""Unanswered questions: what is collected, how it is grouped, who reads it, when it goes."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa

from evokai import privacy
from evokai.core import modules
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.db.repositories import Who
from evokai.knowledge.embeddings import HashEmbedder, pack
from evokai.knowledge.tool import TOOL_NAME
from evokai.quality.judge import Evidence
from evokai.quality.questions import Known, group_for, is_question, signal_of, terms
from evokai.quality.sources import Search
from tests.conftest import Env, Tool
from tests.test_knowledge import _adm, _base, _ready

ADDRESS = "@".join(("lettrice", "example.com"))
NOTE = "# Reclami\n\nIl negozio risponde ai reclami entro 30 giorni dalla ricezione.\n"


# What counts, and how it is grouped


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ciao!", False),
        ("Grazie mille", False),
        ("ok", False),
        ("", False),
        ("Fate consegne in montagna?", True),
        ("vorrei sapere gli orari del sabato", True),
        ("How long is the warranty?", True),
    ],
)
def test_greetings_are_not_questions(text: str, expected: bool) -> None:
    assert is_question(text) is expected


def test_a_signal_comes_from_what_the_searches_found() -> None:
    nothing, found = Search("x"), Search("x", [Evidence("a passage", number=1)])
    assert signal_of([], "answer") is None
    assert signal_of([nothing], "I found nothing") == "no_match"
    assert signal_of([nothing, found], "It takes 3 days [1].") is None
    assert signal_of([found], "I do not know.") == "weak_match"


def _groups(questions: list[str], *, vectors: bool) -> list[int]:
    """The group of each question, in the order they arrive.

    Returns:
        Group numbers.
    """
    known: list[Known] = []
    for q in questions:
        v = HashEmbedder().vector(q) if vectors else None
        gid = group_for(q, v, "test:hash" if vectors else None, known)
        packed = pack(v) if v is not None else None
        fresh = str(len({k.group_id for k in known}))
        known.insert(0, Known(gid or fresh, q, packed, "test:hash" if vectors else None))
    return [int(k.group_id) for k in reversed(known)]


@pytest.mark.parametrize("vectors", [True, False])
def test_questions_on_one_subject_share_a_group(vectors: bool) -> None:
    asked = [
        "Fate consegne in montagna?",
        "Quanto dura la garanzia dei libri usati?",
        "Le consegne in montagna si pagano?",
        "Posso pagare con un assegno?",
        "Vorrei sapere quanto dura la garanzia sui libri",
        "Consegne: arrivate anche in montagna?",
    ]
    assert _groups(asked, vectors=vectors) == [0, 1, 0, 2, 1, 0]


def test_a_model_that_finds_everything_alike_does_not_make_one_group() -> None:
    # Unrelated texts at 0.80 with this model, related ones at 0.95.
    def vector(axis: int) -> list[float]:
        v = [0.0] * 9
        v[0], v[axis] = 0.8**0.5, 0.2**0.5
        return v

    known = [Known(str(i), f"argomento{i}", pack(vector(i)), "x") for i in range(1, 6)]
    assert group_for("altro ancora", vector(7), "x", known) is None
    close = [0.8**0.5, 0.0, 0.0, 0.15**0.5, 0.0, 0.0, 0.0, 0.05**0.5, 0.0]
    assert group_for("altro ancora", close, "x", known) == "3"


def test_vectors_of_another_model_are_not_compared() -> None:
    known = [Known("a", "garanzia dei libri usati", pack([1.0, 0.0]), "old/2")]
    assert group_for("consegne in montagna", [1.0, 0.0], "new/2", known) is None
    assert group_for("la garanzia dei libri usati", [0.0, 1.0], "new/2", known) == "a"


def test_common_words_say_nothing() -> None:
    assert terms("Come posso avere questo?") == frozenset()


# A turn


async def _on(env: Env, on: bool = True) -> None:
    r = await env.client.patch(
        "/agent/v1/admin/application", json={"unanswered_questions": on}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text


async def _agent(env: Env, **more: Any) -> None:
    body = {
        "name": "esperto",
        "model": "function:primary",
        "instructions": "Rispondi sulle norme.",
        "knowledge": {"bases": ["norme"]},
        **more,
    }
    r = await env.client.put("/agent/v1/admin/agents/esperto", json=body, headers=_adm(env))
    assert r.status_code == 200, r.text


async def _ask(
    env: Env, text: str, query: str | None = None, answer: str = "Non lo so.", subject: str = "u1"
) -> tuple[str, str]:
    """One conversation of one question.

    Returns:
        (its token, its turn).
    """
    steps = [[Tool(TOOL_NAME, {"query": query})]] if query else []
    env.script.add("function:primary", *steps, [answer])
    token = (await env.token(agent="esperto", subject=subject))["token"]
    events = await env.chat(token, text=text)
    await env.svc.engine.source_checks.settle()
    await env.svc.engine.questions.settle()
    return token, next(e["turnId"] for e in events if e["type"] == "done")


async def _list(env: Env, path: str = "", key: str | None = None) -> Any:
    headers = {"Authorization": f"Bearer {key}"} if key else _adm(env)
    return await env.client.get(f"/agent/v1/admin/questions{path}", headers=headers)


async def test_nothing_is_collected_until_it_is_turned_on(env: Env) -> None:
    await _base(env)
    await _agent(env)
    await _ask(env, "Fate consegne in montagna?", "consegne montagna")
    assert (await _list(env)).json() == {"enabled": False, "items": []}


async def test_a_subject_with_who_asked_and_when(env: Env) -> None:
    await _base(env)
    await _agent(env)
    await _on(env)
    await _ask(env, "Fate consegne in montagna?", "consegne montagna")
    await _ask(
        env,
        f"Arrivate in montagna? Scrivetemi a {ADDRESS}",
        "consegne montagna",
        subject="u2",
    )
    await _ask(env, "E le consegne in montagna quanto costano?", "costo consegne montagna")
    await _ask(env, "Accettate assegni circolari?", "assegni circolari")
    await _ask(env, "Buongiorno!", "saluto")

    out = (await _list(env)).json()
    assert out["enabled"] is True and len(out["items"]) == 2
    top = out["items"][0]
    assert (top["questions"], top["people"], top["status"]) == (3, 2, "open")
    assert top["signals"] == {"no_match": 3} and top["agents"] == ["esperto"]
    assert top["firstAt"] < top["lastAt"]

    one = (await _list(env, f"/{top['id']}")).json()
    text = json.dumps(one)
    # The address is masked, and nothing says who asked.
    assert ADDRESS not in text and "[EMAIL]" in text
    assert '"u2"' not in text and "subject" not in text
    # The conversation opens on its own page.
    conv = await env.client.get(
        f"/agent/v1/admin/conversations/{one['items'][0]['conversationId']}", headers=_adm(env)
    )
    assert conv.status_code == 200


async def test_solved_opens_again_and_ignored_stays(env: Env) -> None:
    await _base(env)
    await _agent(env)
    await _on(env)
    await _ask(env, "Fate consegne in montagna?", "consegne montagna")
    gid = (await _list(env)).json()["items"][0]["id"]
    url = f"/agent/v1/admin/questions/{gid}"
    for status, after in (("solved", "open"), ("ignored", "ignored")):
        r = await env.client.patch(url, json={"status": status}, headers=_adm(env))
        assert r.status_code == 200
        assert (await _list(env, f"/{gid}")).json()["status"] == status
        await _ask(env, "Fate consegne in montagna?", "consegne montagna")
        got = (await _list(env, f"/{gid}")).json()
        assert got["status"] == after and got["askedAgain"] is (status == "solved")
    assert (await env.client.patch(url, json={"status": "x"}, headers=_adm(env))).status_code == 400

    async with env.svc.db.session() as s:
        actions = (await s.execute(sa.select(m.AuditEntry.action))).scalars().all()
    assert actions.count("question.status") == 2
    assert (await env.client.delete(url, headers=_adm(env))).status_code == 200
    assert (await _list(env)).json()["items"] == []
    assert (await env.client.delete(url, headers=_adm(env))).status_code == 404


async def test_other_callers_get_nothing(env: Env) -> None:
    await _base(env)
    await _agent(env)
    await _on(env)
    token, _ = await _ask(env, "Fate consegne in montagna?", "consegne montagna")
    gid = (await _list(env)).json()["items"][0]["id"]
    assert (await _list(env, key=token)).status_code in {401, 403}
    assert (await _list(env, key=env.server_key)).status_code in {401, 403}
    # Another application's administrator does not find it.
    other = await env.svc.store.applications.create("other", "Other")
    assert await env.svc.store.quality.question_groups(other.id) == []
    assert await env.svc.store.quality.set_group_status(other.id, gid, "solved", "x") is None
    assert await env.svc.store.quality.delete_group(other.id, gid) is None


async def test_a_thumb_down_adds_its_question_and_taking_it_back_removes_it(env: Env) -> None:
    await _base(env)
    await _ready(env, "reclami.md", NOTE)
    await _agent(env)
    await _on(env)
    token, _ = await _ask(env, "Quando rispondete ai reclami?", "reclami", "Entro 30 giorni [1].")
    assert (await _list(env)).json()["items"] == []
    h = {"Authorization": f"Bearer {token}"}
    conv = (await env.client.get("/agent/v1/session/conversation", headers=h)).json()
    answer = conv["messages"][-1]["id"]
    for value, count in ((-1, 1), (-1, 1), (1, 0), (-1, 1), (None, 0)):
        r = await env.client.post(
            f"/agent/v1/session/messages/{answer}/feedback", json={"value": value}, headers=h
        )
        assert r.status_code == 200
        await env.svc.engine.questions.settle()
        items = (await _list(env)).json()["items"]
        assert len(items) == count
        if items:
            assert items[0]["signals"] == {"thumbs_down": 1}


async def test_an_unsupported_sentence_adds_its_question(env: Env) -> None:
    await _base(env)
    await _ready(env, "reclami.md", NOTE)
    await _agent(env, source_check={"mode": "monitor"})
    await _on(env)
    verdict = json.dumps({"sentences": [{"n": 1, "verdict": "unsupported"}]})
    env.script.add(
        "function:primary",
        [Tool(TOOL_NAME, {"query": "reclami"})],
        ["I reclami si fanno solo di persona [1]."],
        [verdict],
    )
    token = (await env.token(agent="esperto"))["token"]
    await env.chat(token, text="Come si fa un reclamo?")
    await env.svc.engine.source_checks.settle()
    await env.svc.engine.questions.settle()
    assert (await _list(env)).json()["items"][0]["signals"] == {"unsupported": 1}


async def test_without_an_allowed_embedding_model_the_words_group(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _base(env)
    await _agent(env)
    await _on(env)
    monkeypatch.setattr(env.svc.knowledge.catalog, "allowed", lambda *_a: False)
    await _ask(env, "Fate consegne in montagna?")  # no search: not collected
    who = Who(env.app_id, "u1")
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None
    agent = await env.svc.agents.active(env.app_id, "esperto")
    sess, _ = await env.svc.store.sessions.create(who, "esperto", agent.version, "t", [])
    guard = env.svc.guard.turn(
        app, agent, subject="u1", session_id=sess.id, turn_id="t", channel="browser"
    )
    groups = [
        await env.svc.engine.questions.add(
            "no_match",
            app=app,
            agent=agent,
            who=who,
            guard=guard,
            turn_id=f"t{i}",
            session_id=sess.id,
            question=q,
        )
        for i, q in enumerate(["Fate consegne in montagna?", "Consegne in montagna: si può?"])
    ]
    assert groups[0] is not None and groups[0] == groups[1]
    async with env.svc.db.session() as s:
        rows = (await s.execute(sa.select(m.UnansweredQuestion))).scalars().all()
    assert all(r.vector is None for r in rows)


async def test_questions_go_with_the_conversation_the_person_and_time(env: Env) -> None:
    await _base(env)
    await _agent(env)
    await _on(env)
    for subject in ("u1", "u2", "u3"):
        await _ask(env, "Fate consegne in montagna?", "consegne montagna", subject=subject)
    repo, store = env.svc.store.quality, env.svc.store
    item = (await _list(env)).json()["items"][0]
    assert item["people"] == 3
    async with env.svc.db.session() as s:
        rows = {r.subject: r for r in (await s.execute(sa.select(m.UnansweredQuestion))).scalars()}

    assert await store.sessions.delete(Who(env.app_id, "u1"), rows["u1"].session_id)
    out = await privacy.export_subject(store, Who(env.app_id, "u2"), amounts=False)
    assert out["unansweredQuestions"][0]["question"] == "Fate consegne in montagna?"
    await privacy.erase_subject(store, Who(env.app_id, "u2"), "k" * 40)
    assert (await _list(env)).json()["items"][0]["people"] == 1

    async with env.svc.db.session() as s:
        await s.execute(sa.update(m.Application).values(conversation_ttl_days=30))
    assert await repo.purge(utcnow() + timedelta(days=29)) == 0
    assert await repo.purge(utcnow() + timedelta(days=31)) == 1
    async with env.svc.db.session() as s:
        assert (await s.execute(sa.select(m.QuestionGroup))).first() is None


async def test_a_draft_is_kept_until_somebody_drops_it(env: Env) -> None:
    await _base(env)
    await _agent(env)
    await _on(env)
    await _ask(env, "Fate consegne in montagna?", "consegne montagna")
    gid = (await _list(env)).json()["items"][0]["id"]
    url = f"/agent/v1/admin/questions/{gid}/draft"
    body = {"title": "Consegne", "text": "Consegniamo ovunque, in 5 giorni.", "base": "norme"}
    assert (await env.client.put(url, json={"text": ""}, headers=_adm(env))).status_code == 400
    assert (await env.client.put(url, json=body, headers=_adm(env))).status_code == 200
    # No agent reads it: the base has no document.
    kb = (await env.client.get("/agent/v1/admin/knowledge/norme", headers=_adm(env))).json()
    assert kb["documents"] == 0
    async with env.svc.db.session() as s:
        entries = (await s.execute(sa.select(m.AuditEntry))).scalars().all()
        await s.execute(sa.update(m.Application).values(conversation_ttl_days=30))
    kept = [e for e in entries if e.action == "question.draft"]
    assert len(kept) == 1 and "Consegniamo" not in json.dumps(kept[0].after)

    # The question goes with time, the work of the person writing does not.
    await env.svc.store.quality.purge(utcnow() + timedelta(days=31))
    left = (await _list(env)).json()["items"][0]
    assert (left["question"], left["questions"], left["people"]) == ("", 0, 0)
    assert left["draft"]["text"] == body["text"] and left["draft"]["savedBy"]
    assert (await env.client.delete(url, headers=_adm(env))).status_code == 200
    assert (await _list(env)).json()["items"] == []
    assert (await env.client.put(url, json=body, headers=_adm(env))).status_code == 404


def test_a_viewer_reads_and_changes_nothing() -> None:
    from evokai.identity.roles import required

    base = "/v1/admin/questions"
    assert required("GET", base) == required("GET", f"{base}/{{group_id}}") == "viewer"
    for method, path in (
        ("PATCH", f"{base}/{{group_id}}"),
        ("DELETE", f"{base}/{{group_id}}"),
        ("PUT", f"{base}/{{group_id}}/draft"),
        ("DELETE", f"{base}/{{group_id}}/draft"),
    ):
        assert required(method, path) == "operator"


async def test_versions_say_how_many_sentences_had_no_source(env: Env) -> None:
    await _base(env)
    await _ready(env, "reclami.md", NOTE)
    await _agent(env, source_check={"mode": "monitor"})
    verdict = json.dumps({"sentences": [{"n": 1, "verdict": "unsupported"}]})
    env.script.add(
        "function:primary",
        [Tool(TOOL_NAME, {"query": "reclami"})],
        ["I reclami si fanno solo di persona [1]."],
        [verdict],
    )
    await env.chat((await env.token(agent="esperto"))["token"], text="Come si fa un reclamo?")
    await env.svc.engine.source_checks.settle()
    r = await env.client.get("/agent/v1/admin/agents/esperto/version-stats", headers=_adm(env))
    now = next(x for x in r.json()["items"] if x["active"])
    assert (now["sourceChecks"], now["unsupportedRate"]) == (1, 100.0)


async def test_an_address_across_the_cut_is_masked_first(env: Env) -> None:
    await _base(env)
    await _agent(env)
    await _on(env)
    text = "Fate consegne in montagna? " + "x" * 464 + " " + ADDRESS
    assert text.index(ADDRESS) < 500 < text.index(ADDRESS) + len(ADDRESS)
    await _ask(env, text, text)
    async with env.svc.db.session() as s:
        row = (await s.execute(sa.select(m.UnansweredQuestion))).scalar_one()
    for kept in (row.question, row.subject_text):
        assert kept.startswith("Fate consegne") and len(kept) <= 500 and "lettrice" not in kept


async def test_a_turn_waiting_for_a_confirmation_is_not_unanswered(env: Env) -> None:
    await _base(env)
    await _agent(env, mcp_servers=["app"])
    await _on(env)
    env.script.add(
        "function:primary",
        [Tool(TOOL_NAME, {"query": "rimborso ordini"})],
        [Tool("order_refund", {"period": "2026-10", "reason": "damaged"})],
    )
    token = (await env.token(agent="esperto"))["token"]
    events = await env.chat(token, text="Puoi rimborsare gli ordini di ottobre?")
    assert next(e for e in events if e["type"] == "done")["reason"] == "confirm"
    await env.svc.engine.questions.settle()
    assert (await _list(env)).json()["items"] == []


async def test_old_questions_go_while_the_applications_module_is_off(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _base(env)
    await _agent(env)
    await _on(env)
    await _ask(env, "Fate consegne in montagna?", "consegne montagna")
    await env.svc.store.applications.update(env.app_id, conversation_ttl_days=30)
    monkeypatch.setattr(modules, "visible", lambda _: False)
    quality = env.svc.store.quality
    assert await quality.purge(utcnow() + timedelta(days=29)) == 0
    assert await quality.purge(utcnow() + timedelta(days=31)) == 1
