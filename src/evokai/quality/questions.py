"""The questions the knowledge bases could not answer, grouped by subject.

Off by default (``unanswered_questions`` of an application). When it is on, a turn leaves its
question here for one of four reasons (``SIGNALS``): the search found nothing, it found passages
and the answer used none, the source check found an unsupported sentence, the person gave a
thumbs down.

The question is masked for good before it is stored, whatever the policy says: this list is read
to see what is missing, not who asked. It is kept only for conversations Evokai keeps, never for
the console assistant's, and goes with the conversation, the person's data and the
conversations' time to live. The only text of a group is the draft document somebody writes for it.

Grouping uses the embeddings of the application's knowledge bases when its data protection allows
that model, else the words of the questions.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from evokai.environments import TEST, current
from evokai.guard import secrets
from evokai.inheritance import defaults_of
from evokai.knowledge.embeddings import cosine, pack, unpack
from evokai.llm.catalog import bare, normalize
from evokai.llm.prices import embedding_cost_micro_usd
from evokai.observability.logging import error_class
from evokai.protection import protection
from evokai.quality.claims import folded, is_greeting

if TYPE_CHECKING:
    from evokai.agents.definitions import AgentDef
    from evokai.db import models as m
    from evokai.db.repositories import Who
    from evokai.guard import TurnGuard
    from evokai.quality.sources import Search

log = logging.getLogger("evokai.quality")

SETTING = "unanswered_questions"
SIGNALS = ("no_match", "weak_match", "unsupported", "thumbs_down")
ENDINGS = frozenset({"end_turn", "max_tokens", "max_steps", "ask"})
"""How a turn ends when it gave an answer."""
MAX_QUESTION = 500
MAX_COMPARED = 2_000
"""The latest questions of the application a new one is compared with."""
PER_GROUP = 10
"""The latest questions of a group that stand for it."""
CLOSE = 0.5
"""How alike a question and a group are at least, from 0 (as any two questions) to 1."""
BASELINE_FROM = 4
"""Questions needed to know how alike any two questions are for an embedding model."""

_CITED = re.compile(r"\[\d{1,3}\]")
_COMMON = frozenset(
    folded(
        "about does have what when where which with would could from there this that your they "
        "come cosa dove quale quali quando quanto quanti quanta quante sono della delle dello "
        "degli dalla nella alla alle agli posso puoi devo deve fare avere essere questo questa "
        "perche vorrei sapere anche come wie was wann welche welcher wird kann koennen haben "
        "eine einen como cuando cuanto donde cual cuales puedo tiene para quel quelle quels "
        "comment combien quand peut avec pour dans cum unde cand care cate pentru este vad hur "
        "nar vilka finns"
    ).split()
)


def enabled(app: m.Application) -> bool:
    """Whether an application collects its unanswered questions.

    Returns:
        True when the setting is on, for an application of people (not the console assistant's).
    """
    return bool(defaults_of(app).get(SETTING)) and not app.system


def terms(text: str) -> frozenset[str]:
    """The words that say what a question is about: stems, without the most common words.

    Returns:
        The stems.
    """
    found = re.findall(r"\w{2,}", folded(text))
    return frozenset(w[:5] for w in found if (len(w) > 3 or w.isdigit()) and w not in _COMMON)


def is_question(text: str) -> bool:
    """Whether a message asks something a knowledge base could answer.

    Every message is searched for an agent that searches by itself (``knowledge.auto``):
    greetings, thanks and one-word messages are not unanswered questions.

    Returns:
        True when it does.
    """
    text = " ".join(text.split())
    if not text or is_greeting(text) or not terms(text):
        return False
    return "?" in text or len(text.split()) >= 4


def signal_of(searches: Sequence[Search], answer: str) -> str | None:
    """What a turn's searches say of its question.

    Returns:
        ``no_match``, ``weak_match`` (passages found, none cited by the answer), or None.
    """
    if not searches:
        return None
    if not any(s.passages for s in searches):
        return "no_match"
    return None if _CITED.search(answer) else "weak_match"


# Grouping


@dataclass
class Known:
    """A question already stored, as the grouping sees it."""

    group_id: str
    text: str
    vector: bytes | None = None
    model: str | None = None


def words_alike(a: frozenset[str], b: frozenset[str]) -> float:
    """How alike two questions are by their words, 0 to 1.

    Returns:
        The share of the shorter one's words in the other; one shared word of several says
        nothing.
    """
    if not a or not b:
        return 0.0
    both = len(a & b)
    if both < 2 and a != b:
        return 0.0
    return both / min(len(a), len(b))


def group_for(
    text: str, vector: Sequence[float] | None, model: str | None, known: Sequence[Known]
) -> str | None:
    """The group a new question belongs to.

    With vectors of the same model, likeness is measured from what is usual between any two
    questions of the application: models differ in how alike they find unrelated texts.

    Args:
        text: The question.
        vector: Its embedding, when there is one.
        model: The embedding's model.
        known: The latest questions, newest first.

    Returns:
        A group id, or None for a new group.
    """
    groups: dict[str, list[Known]] = {}
    for k in known:
        members = groups.setdefault(k.group_id, [])
        if len(members) < PER_GROUP:
            members.append(k)
    wanted = terms(text)
    sims: dict[int, float] = {}
    if vector is not None:
        for members in groups.values():
            for k in members:
                if k.vector is not None and k.model == model:
                    sims[id(k)] = cosine(vector, unpack(k.vector))
    # The usual likeness, one value per group so that a large group does not raise it.
    usual = [
        min(sims[id(k)] for k in g if id(k) in sims)
        for g in groups.values()
        if any(id(k) in sims for k in g)
    ]
    base = max(0.0, sorted(usual)[len(usual) // 2]) if len(usual) >= BASELINE_FROM else None
    best, score = None, 0.0
    for gid, members in groups.items():
        likeness = []
        for k in members:
            by_words = words_alike(wanted, terms(k.text))
            if id(k) not in sims:
                likeness.append(by_words)
            elif base is None:
                # Too few questions to know what is usual: alike by meaning and by a word.
                shared = bool(wanted & terms(k.text))
                likeness.append(max(by_words, sims[id(k)] if shared else 0.0))
            else:
                likeness.append((sims[id(k)] - base) / max(1e-6, 1 - base))
        mean = sum(likeness) / len(likeness)
        if mean >= CLOSE and mean > score:
            best, score = gid, mean
    return best


class Questions:
    """Collects questions in the background (one per process, owned by the engine)."""

    def __init__(self, engine: Any) -> None:
        """Share the engine's store, guard and knowledge bases."""
        self.engine = engine
        self.tasks: set[asyncio.Task[None]] = set()
        self._one = asyncio.Lock()
        """One question at a time: two alike at once would open two groups."""

    async def close(self) -> None:
        """Wait a moment for what is being stored, then stop."""
        if self.tasks:
            await asyncio.wait(list(self.tasks), timeout=5)
        for t in list(self.tasks):
            t.cancel()
            with contextlib.suppress(BaseException):
                await t

    async def settle(self) -> None:
        """Wait for what is being stored (tests)."""
        while self.tasks:
            await asyncio.wait(list(self.tasks))

    def _start(self, aw: Any) -> None:
        task = asyncio.create_task(aw)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def turn(self, run: Any, inp: Any) -> None:
        """After a turn: keep its question when the knowledge bases did not answer it."""
        if inp.evaluation or run.storage != "evokai" or not enabled(run.app):
            return
        # A turn that waits for a confirmation, or stopped at a cap, has not answered yet.
        answered = run.status == "done" and run.reason in ENDINGS
        signal = signal_of(run.searches, run.answer) if answered else None
        if signal is None:
            return
        self.note(
            signal,
            app=run.app,
            agent=run.agent,
            who=run.who,
            guard=run.guard,
            turn_id=run.turn_id,
            session_id=run.session.id,
            question=inp.text or "",
            searches=run.searches,
        )

    def note(self, signal: str, **fields: Any) -> None:
        """Keep a question in the background (see ``add``), unless it was asked in test."""
        if current() == TEST:
            return
        self._start(self._safely(signal, fields))

    async def _safely(self, signal: str, fields: dict[str, Any]) -> None:
        try:
            await self.add(signal, **fields)
        except Exception as e:
            log.warning(
                "question_not_kept",
                extra={"turnId": fields.get("turn_id"), "error": error_class(e)},
            )

    async def add(
        self,
        signal: str,
        *,
        app: m.Application,
        agent: AgentDef,
        who: Who,
        guard: TurnGuard,
        turn_id: str,
        session_id: str,
        question: str,
        searches: Sequence[Search] = (),
    ) -> str | None:
        """Keep a turn's question with why it is here, in the group of its subject.

        A turn is kept once: a second reason is added to it.

        Returns:
            Its group, or None when it is not kept (not a question, or its personal data could
            not be checked).
        """
        repo = self.engine.store.quality
        async with self._one:
            if (group := await repo.add_signal(app.id, turn_id, signal)) is not None:
                return group
            if not is_question(question):
                return None
            masked = await self._masked(guard, question)
            if masked is None or not terms(masked):
                return None
            # The model's own query says the subject also of «and in December?».
            asked = next((s.query for s in searches if s.query and s.query != question), None)
            subject = (await self._masked(guard, asked) if asked else None) or masked
            vector, model = await self._embed(app, agent, who, subject, session_id, turn_id)
            known = [Known(*r) for r in await repo.known(app.id, MAX_COMPARED)]
            return await repo.add_question(
                who,
                group_for(subject, vector, model, known),
                id=turn_id,
                session_id=session_id,
                agent_name=agent.name,
                question=masked,
                subject_text=subject,
                signals=[signal],
                vector=pack(vector) if vector is not None else None,
                vector_model=model,
            )

    async def _masked(self, guard: TurnGuard, text: str) -> str | None:
        text = secrets.redact(" ".join(text.split()), known=self.engine.guard.known_secrets)
        masked = await guard.masked_transcript(text)
        await guard.flush()
        # Cut last: an address across the cut would no longer be recognised.
        return masked[:MAX_QUESTION] if masked is not None else None

    async def _embed(
        self,
        app: m.Application,
        agent: AgentDef,
        who: Who,
        text: str,
        session_id: str,
        turn_id: str,
    ) -> tuple[list[float] | None, str | None]:
        """The question's embedding, with the model of the agent's first usable knowledge base.

        Returns:
            (vector, model), or (None, None): the words decide.
        """
        knowledge = self.engine.knowledge
        bases = await self.engine.store.knowledge.bases(app.id) if knowledge is not None else []
        mine = agent.knowledge.bases if agent.knowledge else []
        for kb in sorted(bases, key=lambda b: b.name not in mine):
            name = normalize(kb.embedding_model)
            if not knowledge.catalog.allowed(name, protection(app)):
                continue
            started = time.perf_counter()
            try:
                await self.engine.models.check(app, name, [text])
                out = await knowledge.catalog.get(name, kb.dimensions).embed([text], "query")
            except Exception as e:
                log.warning("question_not_embedded", extra={"error": error_class(e)})
                return None, None
            await self.engine.store.usage.record(
                who,
                ["evokai:quality"],
                kind="embed",
                model=bare(name),
                agent_name=agent.name,
                session_id=session_id,
                turn_id=turn_id,
                input_tokens=out.tokens,
                cost_micro_usd=embedding_cost_micro_usd(name, out.tokens),
                latency_ms=round((time.perf_counter() - started) * 1000),
            )
            return out.vectors[0], f"{name}/{kb.dimensions}"
        return None, None

    async def feedback(self, app: m.Application, who: Who, message_id: str, down: bool) -> None:
        """A thumb changed on an answer: down keeps its question here, else it no longer does."""
        store = self.engine.store
        turn = await store.quality.question_of(who, message_id)
        if turn is None:
            return
        if not down:
            await store.quality.drop_signal(app.id, turn.turn_id, "thumbs_down")
            return
        agent = await self.engine.agents.pinned(app.id, turn.agent, turn.version)
        guard = self.engine.guard.turn(
            app,
            agent,
            subject=who.subject,
            session_id=turn.session_id,
            turn_id=turn.turn_id,
            channel="browser",
        )
        self.note(
            "thumbs_down",
            app=app,
            agent=agent,
            who=who,
            guard=guard,
            turn_id=turn.turn_id,
            session_id=turn.session_id,
            question=turn.text,
        )


def group_view(group: m.QuestionGroup, rows: Sequence[m.UnansweredQuestion]) -> dict[str, Any]:
    """A group for the console; ``rows`` are its questions, newest first.

    Returns:
        id, status, question (the latest), questions, people, agents, signals, firstAt, lastAt,
        askedAgain (after it was marked solved), decidedAt, decidedBy, draft (title, text, base,
        savedAt, savedBy, or None). Without questions left (their conversations are gone) question
        is empty and the dates are the group's.
    """
    signals = Counter(s for r in rows for s in r.signals or [])
    return {
        "id": group.id,
        "status": group.status,
        "question": rows[0].question if rows else "",
        "questions": len(rows),
        "people": len({r.subject for r in rows}),
        "agents": sorted({r.agent_name for r in rows}),
        "signals": {s: signals[s] for s in SIGNALS if signals[s]},
        "firstAt": (rows[-1] if rows else group).created_at.isoformat(),
        "lastAt": (rows[0] if rows else group).created_at.isoformat(),
        "askedAgain": group.status == "open" and group.decided_at is not None,
        "decidedAt": group.decided_at.isoformat() if group.decided_at else None,
        "decidedBy": group.decided_by or None,
        "draft": group.draft,
    }


def question_view(row: m.UnansweredQuestion) -> dict[str, Any]:
    """One question for the console: never who asked it.

    Returns:
        id (its turn), question, agent, signals, at, conversationId.
    """
    return {
        "id": row.id,
        "question": row.question,
        "agent": row.agent_name,
        "signals": row.signals or [],
        "at": row.created_at.isoformat(),
        "conversationId": row.session_id,
    }
