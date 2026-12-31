"""«Is the answer supported by its sources?», after a turn or a server run that searched.

Off by default (``source_check.mode`` of an agent, inherited like any setting): ``monitor``
records the outcome for the console, ``show`` also marks the sentences for the person. It starts
when the answer is over, so it never delays it, and it changes nothing of it.

Whatever goes wrong (no model the application allows, a cap reached, a timeout, a reply that is
no verdict) leaves ``not_checked`` with the reason: never «supported».

What is kept is a row per checked turn (``evokai_answer_checks``): counts, and the unsupported
sentences only where the conversation itself is kept, masked like it (``pii.history``). It goes
with the conversation, with the person's data and with the traces' time to live.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from pydantic_ai.direct import model_request
from pydantic_ai.messages import (
    ModelRequest,
    SystemPromptPart,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.settings import ModelSettings

from evokai.guard import secrets
from evokai.knowledge.tool import TOOL_NAME as KNOWLEDGE_TOOL
from evokai.knowledge.tool import passages_of
from evokai.llm.catalog import bare
from evokai.llm.content_rules import ModelRefused
from evokai.llm.policy import agent_settings, enforce_settings, request_settings
from evokai.llm.prices import call_cost_micro_usd, estimate_call_usd
from evokai.observability.logging import error_class
from evokai.quality import questions
from evokai.quality.judge import MAX_NOTE, Evidence, Report, check
from evokai.sessions.limits import cap_state

if TYPE_CHECKING:
    from evokai.agents.definitions import AgentDef
    from evokai.db import models as m
    from evokai.db.repositories import Who
    from evokai.grants import Grants
    from evokai.guard import TurnGuard

log = logging.getLogger("evokai.quality")

TIMEOUT_SECONDS = 45.0
"""The whole check, the model's reply included."""
RESULT_TTL = 600.0
"""Seconds the outcome of a turn waits for the page that shows it."""
WAIT_SECONDS = 25.0
"""How long one request of the page waits for it."""
USAGE_KIND = "check"
OUTPUT_TOKENS = 4_000
HISTORY_MESSAGES = 60
"""Messages of the conversation whose sources count."""
CHECKED = "checked"
NOT_CHECKED = "not_checked"
PENDING = "pending"


@dataclass
class Search:
    """One ``knowledge_search`` of a turn: what was asked, what was read."""

    query: str
    passages: list[Evidence] = field(default_factory=list)
    best: float | None = None
    """The best passage's similarity with the question (None: none, or found by its words)."""


@dataclass
class Job:
    """An answer to check, with what the check needs once the turn is gone."""

    app: m.Application
    agent: AgentDef
    who: Who
    grants: Grants
    guard: TurnGuard
    turn_id: str
    answer: str
    tags: list[str]
    session_id: str | None = None
    message_id: str | None = None
    """The stored answer, to keep the marks with it."""
    kept: bool = False
    """The conversation is stored by Evokai: so may be its unsupported sentences."""
    searches: list[Search] = field(default_factory=list)
    question: str = ""
    messages: Any = None
    """Reads the conversation's latest messages (its tool results are sources too)."""
    read: list[str] = field(default_factory=list)
    """Other things read: the tool results of a server run, the page."""
    background: list[str] = field(default_factory=list)
    """What the agent was told: its instructions."""
    limits: dict[str, Any] | None = None
    subject_caps: bool = True
    live: bool = True
    """A person is reading the answer in the chat (a server run is recorded only)."""

    @property
    def show(self) -> bool:
        """Whether the person sees the outcome.

        Returns:
            True in ``show`` mode.
        """
        return self.live and mode_of(self.agent) == "show"


def mode_of(agent: AgentDef) -> str:
    """The mode of an agent.

    Returns:
        ``off``, ``monitor`` or ``show``.
    """
    return agent.source_check.mode if agent.source_check is not None else "off"


class NotChecked(Exception):
    """The check cannot be made; the message is the reason that is recorded."""


class SourceChecks:
    """Checks answers in the background (one per process, owned by the engine)."""

    def __init__(self, engine: Any) -> None:
        """Share the turn engine's store, catalog, caps and shared state."""
        self.engine = engine
        self.tasks: set[asyncio.Task[None]] = set()

    async def close(self) -> None:
        """Stop the checks in progress (their answers stay not checked)."""
        for t in list(self.tasks):
            t.cancel()
        for t in list(self.tasks):
            with contextlib.suppress(BaseException):
                await t

    async def settle(self) -> None:
        """Wait for the checks in progress (tests, a clean stop)."""
        while self.tasks:
            await asyncio.wait(list(self.tasks))

    # Turns

    @staticmethod
    def due(run: Any, inp: Any) -> bool:
        """Whether a turn's answer is checked: it searched the knowledge bases and answered.

        Returns:
            True when it is.
        """
        return bool(
            mode_of(run.agent) != "off"
            and not inp.evaluation
            and run.searches
            and run.status == "done"
            and run.reason in questions.ENDINGS
            and run.answer.strip()
        )

    def turn(self, run: Any, inp: Any) -> None:
        """Start the check of a turn that is over."""
        claims, page = inp.principal.claims, inp.page
        last = run.last_answer
        read = [f"{page.title or ''} {page.path or ''}\n{page.text or ''}"] if page else []
        self.start(
            Job(
                app=run.app,
                agent=run.agent,
                who=run.who,
                grants=run.grants,
                guard=run.guard,
                turn_id=run.turn_id,
                answer=run.markup.clean(run.answer) if run.markup else run.answer,
                tags=claims.tags,
                session_id=run.session.id,
                message_id=last[1] if last else None,
                kept=run.storage == "evokai",
                searches=run.searches,
                question=inp.text or "",
                messages=run.threads,
                read=read,
                background=[run.guard.instructions or ""],
                limits=claims.limits,
            )
        )

    def start(self, job: Job) -> None:
        """Check an answer in the background."""
        task = asyncio.create_task(self._run(job))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _run(self, job: Job) -> None:
        started = time.perf_counter()
        report, reason, model = Report(), "", ""
        try:
            model = self.model_of(job)
            async with asyncio.timeout(TIMEOUT_SECONDS):
                report = await self._check(job, model)
        except NotChecked as e:
            reason = str(e)
        except ModelRefused:  # a rule on models keeps this content from it
            reason = "model"
        except TimeoutError:
            reason = "timeout"
        except ValueError:
            reason = "reply"
        except Exception as e:
            reason = "error"
            log.warning(
                "source_check_failed", extra={"turnId": job.turn_id, "error": error_class(e)}
            )
        try:
            await self._keep(
                job, report, reason, model, round((time.perf_counter() - started) * 1e3)
            )
        except Exception as e:
            log.warning(
                "source_check_not_kept", extra={"turnId": job.turn_id, "error": error_class(e)}
            )

    def model_of(self, job: Job) -> str:
        """The judging model: the one the setting names, else the agent's own.

        Returns:
            Its name.

        Raises:
            NotChecked: The application's data protection profile, its models or its permissions
                do not let it be used (``model``). Another model is not tried in its place.
        """
        use = job.agent.source_check
        name = (use.model if use is not None else "") or job.agent.model
        if not (self.engine._allowed(job.app, name) and job.grants.chain([name])):
            raise NotChecked("model")
        return name

    async def _sources(self, job: Job) -> list[Evidence]:
        """What was read in the conversation, this turn's passages first.

        Returns:
            Evidence, without repeats.
        """
        out = [p for s in job.searches for p in s.passages]
        out += [Evidence(t) for t in job.read]
        messages = await job.messages.recent(HISTORY_MESSAGES) if job.messages is not None else []
        for msg in reversed(messages):
            if msg.role != "user":
                continue
            if msg.text:
                out.append(Evidence(msg.text, "person"))
            for b in msg.content:
                result = b.get("toolResult")
                if isinstance(result, dict):
                    text = str(result.get("text") or "")
                    if result.get("name") == KNOWLEDGE_TOOL:
                        out += [Evidence(p, source) for source, p in passages_of(text)]
                    else:
                        out.append(Evidence(text, str(result.get("name") or "")))
                elif "file" in b and b.get("text"):
                    out.append(Evidence(str(b["text"]), "file"))
        out += [Evidence(t, background=True) for t in job.background]
        # The first of each text: this turn's passage, with its number, before the stored one.
        return list({e.text: e for e in reversed(out) if e.text.strip()}.values())[::-1]

    async def _check(self, job: Job, model: str) -> Report:
        engine, guard = self.engine, job.guard

        async def ask(system: str, text: str) -> str:
            return await self.ask(job, model, system, text)

        async def protect(text: str) -> str:
            text = await guard.protect(secrets.redact(text, known=engine.guard.known_secrets))
            if guard.extras is not None and guard.policy.enforced("pii.model"):
                if text in guard.extras.unchecked:
                    raise NotChecked("protection")
            return text

        report = await check(
            job.answer,
            await self._sources(job),
            ask,
            today=engine.now().date().isoformat(),
            protect=protect,
        )
        with contextlib.suppress(Exception):
            await guard.flush()
        return report

    async def ask(self, job: Job, model: str, system: str, text: str) -> str:
        """One call of a judging model within the caps, recorded as usage.

        Returns:
            Its reply.

        Raises:
            NotChecked: A cap would be passed (``limit``).
        """
        e, hold = self.engine, f"check:{job.turn_id}"
        caps = await cap_state(
            e.store, job.app, job.who, e.now(), job.limits, subject=job.subject_caps
        )
        estimate = estimate_call_usd(model)
        try:
            if caps.uses:
                caps = caps.with_held(*await e.holds.take(job.who, hold, estimate))
            if caps.hit(estimate):
                raise NotChecked("limit")
            own = bare(model) == bare(job.agent.model)
            base = agent_settings(job.agent) if own else {}
            top = max(OUTPUT_TOKENS, int(base.get("max_tokens") or 0))
            started = time.perf_counter()
            response = await model_request(
                e.models.model(job.app, model, job.agent.azure_api),
                [
                    ModelRequest(
                        parts=[SystemPromptPart(content=system), UserPromptPart(content=text)]
                    )
                ],
                model_settings=cast(
                    ModelSettings,
                    enforce_settings({**request_settings(base, top), "max_tokens": top}),
                ),
            )
            u = response.usage
            await asyncio.shield(
                e.store.usage.record(
                    job.who,
                    job.tags,
                    agent_name=job.agent.name,
                    session_id=job.session_id,
                    turn_id=job.turn_id,
                    kind=USAGE_KIND,
                    model=bare(model),
                    input_tokens=u.input_tokens or 0,
                    output_tokens=u.output_tokens or 0,
                    cache_read_tokens=u.cache_read_tokens or 0,
                    cache_write_tokens=u.cache_write_tokens or 0,
                    cost_micro_usd=call_cost_micro_usd(model, u),
                    latency_ms=round((time.perf_counter() - started) * 1000),
                )
            )
        finally:
            await e.holds.give(job.who, hold)
        return "".join(p.content for p in response.parts if isinstance(p, TextPart))

    # The outcome

    async def _keep(self, job: Job, report: Report, reason: str, model: str, ms: int) -> None:
        """Store the outcome, and leave it for the page when the person sees it."""
        e = self.engine
        status = NOT_CHECKED if reason else CHECKED
        if status == CHECKED and report.claims and report.count("unchecked") == report.claims:
            status, reason = NOT_CHECKED, "reply"
        mask = job.guard
        items = [
            {
                "text": mask.for_storage([], x.text)[1] if job.kept else "",
                "why": x.why,
                # Masked whole, then cut: an address across the cut would not be recognised.
                "note": mask.for_storage([], self._clean(job, x.note))[1][:MAX_NOTE]
                if job.kept
                else "",
                "source": x.source,
            }
            for x in report.unsupported
        ]
        shown = {
            "status": status,
            "sentences": [
                {"text": x.text, "why": x.why, "source": x.source} for x in report.unsupported
            ],
        }
        event = None
        if job.show and job.kept and job.message_id:
            stored = [{k: i[k] for k in ("text", "why", "source")} for i in items]
            event = {"type": "source_check", "status": status, "sentences": stored}
        kept = await e.store.quality.add_check(
            job.who,
            job.message_id,
            event,
            id=job.turn_id,
            session_id=job.session_id,
            agent_name=job.agent.name,
            agent_version=job.agent.version,
            mode=mode_of(job.agent),
            status=status,
            reason=reason or None,
            claims=report.claims,
            supported=report.count("supported"),
            unsupported=len(items),
            unchecked=report.count("unchecked"),
            items=items,
            model=bare(model) if model else "",
            latency_ms=ms,
        )
        if not kept:  # the conversation was deleted, or the answer replaced, meanwhile
            return
        if report.unsupported and job.kept and job.session_id and questions.enabled(job.app):
            e.questions.note(
                "unsupported",
                app=job.app,
                agent=job.agent,
                who=job.who,
                guard=job.guard,
                turn_id=job.turn_id,
                session_id=job.session_id,
                question=job.question,
                searches=job.searches,
            )
        if job.show:
            text = json.dumps(shown, ensure_ascii=False)
            await e.shared.set(self._key(job.turn_id), e.keyring.encrypt(text), RESULT_TTL)
        log.info(
            "source_check",
            extra={
                "turnId": job.turn_id,
                "status": status,
                "reason": reason,
                "claims": report.claims,
                "unsupported": len(items),
                "latencyMs": ms,
            },
        )

    def _clean(self, job: Job, note: str) -> str:
        """The judge's reason with the real values back and without secrets.

        Returns:
            The text.
        """
        if job.guard.vault is not None:
            note = job.guard.vault.restore(note)
        return secrets.redact(note, known=self.engine.guard.known_secrets)

    @staticmethod
    def _key(turn_id: str) -> str:
        return f"sources:{turn_id}"

    async def expected(self, run: Any) -> bool:
        """Note, before ``done`` announces it, that a turn's outcome will come.

        Returns:
            Whether the person will see one.
        """
        if mode_of(run.agent) != "show":
            return False
        try:
            await self.engine.shared.set(f"{self._key(run.turn_id)}:of", run.session.id, RESULT_TTL)
        except Exception as e:
            log.warning(
                "source_check_not_announced",
                extra={"turnId": run.turn_id, "error": error_class(e)},
            )
            return False
        return True

    async def outcome(self, turn_id: str, session_id: str) -> dict[str, Any] | None:
        """The outcome of a turn of a conversation, waiting for it a while.

        Returns:
            ``{"status", "sentences"}`` (``pending`` when it is still being made), or None for a
            turn of another conversation, or one that shows no outcome.
        """
        shared = self.engine.shared
        if await shared.get(f"{self._key(turn_id)}:of") != session_id:
            return None
        until = time.monotonic() + WAIT_SECONDS
        while True:
            sealed = await shared.get(self._key(turn_id))
            text = self.engine.keyring.decrypt(sealed) if sealed else None
            if text is not None:
                return json.loads(text)
            if time.monotonic() >= until:
                return {"status": PENDING, "sentences": []}
            await asyncio.sleep(0.25)


def search_of(query: str, found: Sequence[tuple[int, Any, str]]) -> Search:
    """What a search read, for the check and the unanswered questions.

    Args:
        query: The question searched.
        found: (number, passage, its text as scanned by the guard).

    Returns:
        The search.
    """
    sims = [f.similarity for _, f, _ in found if f.similarity is not None]
    return Search(
        query,
        [
            Evidence(f"{f.document.title or f.document.source}\n{text}", "passage", n)
            for n, f, text in found
        ],
        max(sims) if sims else None,
    )


def view(row: m.AnswerCheck) -> dict[str, Any]:
    """A check for the console.

    Returns:
        turnId, mode, status, reason, claims, supported, unsupported, unchecked, sentences
        (text, why, note, source), model, latencyMs.
    """
    return {
        "turnId": row.id,
        "mode": row.mode,
        "status": row.status,
        "reason": row.reason,
        "claims": row.claims,
        "supported": row.supported,
        "unsupported": row.unsupported,
        "unchecked": row.unchecked,
        "sentences": row.items or [],
        "model": row.model,
        "latencyMs": row.latency_ms,
    }


def tool_texts(messages: Sequence[Any], guard: TurnGuard) -> list[str]:
    """What the tools of a server run returned, the real values back in place of tokens.

    The knowledge searches are left out: their passages are read apart.

    Returns:
        Texts.
    """
    texts = [
        p.model_response_str()
        for msg in messages
        for p in getattr(msg, "parts", [])
        if isinstance(p, ToolReturnPart) and p.tool_name != KNOWLEDGE_TOOL
    ]
    return [guard.vault.restore(t) if guard.vault is not None else t for t in texts]
