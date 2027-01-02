"""Running an agent's eval cases: on demand, and when a new version is saved.

Each case is a real turn of the agent (the same engine, tools, guard and client tools a person gets)
for a dedicated test subject (``eval:<agent>``) in a throw-away conversation that keeps no content:
read-only tools run, a tool that changes data stops the turn at its confirmation and never runs. The
case's input goes with its page context, if it has one. Forwarded-credential MCP servers get the
test credential the application stored for its evals, if any.

Usage is recorded as kind ``eval``: it never counts against the caps of the application's users or
the application's monthly cap, and it has its own monthly budget per application
(``eval_monthly_usd``, 2 USD by default). A run that reaches it stops with status ``limit``.

A run compares two versions: the one under test and a baseline (on save, the version that was
active before). Results keep every check's outcome, the answer, the tools called, latency and
tokens.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import statistics
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from pydantic_ai.direct import model_request
from pydantic_ai.messages import ModelRequest, SystemPromptPart, TextPart, UserPromptPart

from evokai.agents.prompts import PageContext
from evokai.core.security import SessionClaims
from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.db.repositories import Who
from evokai.evals.checks import (
    Grading,
    Judge,
    Verdict,
    json_in,
    parse_checks,
    run_checks,
    score_of,
)
from evokai.guard import secrets
from evokai.identity.models import SessionPrincipal
from evokai.inheritance import defaults_of
from evokai.llm.catalog import bare
from evokai.llm.prices import call_cost_micro_usd
from evokai.quality.judge import Ask
from evokai.quality.sources import OUTPUT_TOKENS
from evokai.sessions.limits import eval_cap_usd
from evokai.sessions.threads import HistoryMessage
from evokai.sessions.turns import TurnInput

if TYPE_CHECKING:
    from evokai.services import Services

log = logging.getLogger("evokai.evals")

MAX_CASES = 50
"""Most cases a run takes (enabled ones, by name)."""
TAGS = ["evokai:eval"]
TOKEN_TTL = timedelta(minutes=15)


def subject_of(agent: str) -> str:
    """The test subject of an agent's evals.

    Returns:
        ``eval:<agent>``.
    """
    return f"eval:{agent}"


class EvalLimit(Exception):
    """The application's eval budget is used up."""


@dataclass
class Conversed:
    """One test turn: what the person would have seen and what ran."""

    answer: str = ""
    calls: list[dict[str, Any]] = field(default_factory=list)
    ran: list[str] = field(default_factory=list)
    reason: str = ""
    error: str | None = None
    blocked: bool = False
    """The guard refused the input before the model saw it."""
    latency_ms: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    results: list[dict[str, str]] = field(default_factory=list)
    """What the tools returned: ``{"name", "text"}``."""


@dataclass
class Talk:
    """A throw-away conversation of a test subject: its turns so far, as external storage."""

    app: m.Application
    agent: str
    who: Who
    id: str
    tags: list[str]
    history: list[HistoryMessage] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    """The conversation's usage so far (a turn's own is the difference)."""


def percentile(values: list[int], q: float) -> int | None:
    """The ``q`` percentile of values (nearest rank).

    Returns:
        The value, or None without values.
    """
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """A version's figures over its results.

    Returns:
        total, passed, failed, errors, skippedChecks, unjudged (cases whose checks were all
        skipped: they count as passed), passRate (0-100), latencyMs (the median turn) and
        latencyP90Ms, meanScore (of the graded rubrics, None without one) and scoredChecks,
        inputTokens, outputTokens and costMicroUsd (server side only).
    """
    total = len(rows)
    passed = sum(1 for r in rows if r["passed"])
    latencies = [
        int(t["latencyMs"])
        for r in rows
        for t in (r.get("turns") or [{"latencyMs": r["latency_ms"]}])
    ]
    scores = [
        c["score"]
        for r in rows
        for c in r.get("checks") or []
        if isinstance(c.get("score"), int | float)
    ]
    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "errors": sum(1 for r in rows if r.get("error")),
        "skippedChecks": sum(
            1 for r in rows for c in r.get("checks") or [] if c.get("outcome") == "skipped"
        ),
        "unjudged": sum(
            1
            for r in rows
            if r.get("checks") and all(c.get("outcome") == "skipped" for c in r["checks"])
        ),
        "passRate": round(passed / total * 100, 1) if total else None,
        "latencyMs": round(statistics.median(latencies)) if latencies else None,
        "latencyP90Ms": percentile(latencies, 90),
        "meanScore": round(statistics.fmean(scores), 3) if scores else None,
        "scoredChecks": len(scores),
        "inputTokens": sum(r["input_tokens"] for r in rows),
        "outputTokens": sum(r["output_tokens"] for r in rows),
        "costMicroUsd": sum(r["cost_micro_usd"] for r in rows),
    }


PINNED = "pinned"
"""Marks the summary of a run in which each side answered with its own version. A run from before
0.24.0 has no mark: it could have answered with the active version, whichever one it named."""


def figures(run: m.EvalRun, version: str) -> dict[str, Any] | None:
    """What a finished run found about a version, for a decision that rests on it.

    Returns:
        Its figures (``summarize``), or None: not finished, without this version, or not marked
        as run on it (``PINNED``).
    """
    summary = run.summary or {}
    if run.status != "done" or summary.get(PINNED) is not True:
        return None
    return (summary.get("versions") or {}).get(version)


class EvalService:
    """Starts runs in the background and keeps track of them."""

    def __init__(self, svc: Services) -> None:
        """Bind to the process services.

        Args:
            svc: Services (store, engine, registries, catalog).
        """
        self.svc = svc
        self.tasks: set[asyncio.Task[None]] = set()

    async def close(self) -> None:
        """Stop the runs in progress (they are marked interrupted)."""
        for t in list(self.tasks):
            t.cancel()
        for t in list(self.tasks):
            with contextlib.suppress(BaseException):
                await t

    # ── starting ─────────────────────────────────────────────────────────────────────────────────

    async def start(
        self,
        app: m.Application,
        agent: str,
        version: str,
        baseline: str | None,
        *,
        trigger: str,
        created_by: str | None,
    ) -> m.EvalRun:
        """Record a run and start it in the background.

        Returns:
            The run (status ``running``).
        """
        run = await self.svc.store.evals.start_run(
            app.id,
            agent,
            version=version,
            baseline=baseline if baseline != version else None,
            trigger=trigger,
            created_by=created_by,
            summary={},
        )
        task = asyncio.create_task(self._execute(app, run))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return run

    async def on_save(
        self, app: m.Application, agent: str, version: str, previous: str | None, by: str | None
    ) -> m.EvalRun | None:
        """A new version was saved: run its cases against the previous active version.

        Nothing happens without enabled cases, when the application turned it off
        (``eval_on_save: false``), or while another run of the agent is going.

        Returns:
            The run, or None.
        """
        if defaults_of(app).get("eval_on_save") is False:
            return None
        if not any(c.enabled for c in await self.svc.store.evals.cases(app.id, agent)):
            return None
        if await self.svc.store.evals.running(app.id, agent):
            log.info("eval_skipped_running", extra={"agent": agent, "version": version})
            return None
        return await self.start(app, agent, version, previous, trigger="save", created_by=by)

    # ── running ──────────────────────────────────────────────────────────────────────────────────

    async def _execute(self, app: m.Application, run: m.EvalRun) -> None:
        store = self.svc.store
        cases = [c for c in await store.evals.cases(app.id, run.agent_name) if c.enabled][
            :MAX_CASES
        ]
        versions = [run.version] + ([run.baseline] if run.baseline else [])
        rows: dict[str, list[dict[str, Any]]] = {v: [] for v in versions}
        status = "done"
        try:
            for case in cases:
                for version in versions:
                    row = await self.run_case(app, run.agent_name, version, case)
                    rows[version].append(row)
                    await store.evals.add_result(run.id, **row)
        except EvalLimit:
            status = "limit"
        except asyncio.CancelledError:
            status = "interrupted"
            raise
        except Exception as e:
            log.exception("eval_failed", extra={"runId": run.id, "error_type": type(e).__name__})
            status = "failed"
        finally:
            summary = {
                "versions": {v: summarize(rows[v]) for v in versions},
                "cases": len(cases),
                PINNED: True,
            }
            with contextlib.suppress(Exception):
                await asyncio.shield(store.evals.finish_run(run.id, status, summary))
            log.info("eval_run", extra={"runId": run.id, "agent": run.agent_name, "status": status})

    async def _budget_left(self, app: m.Application) -> bool:
        used = await self.svc.store.usage.eval_spend(app.id, utcnow())
        return used < eval_cap_usd(app)

    async def run_case(
        self,
        app: m.Application,
        agent: str,
        version: str,
        case: m.EvalCase,
        *,
        model: str | None = None,
        tags: list[str] | None = None,
        settings: dict[str, Any] | None = None,
        judge_cost: bool = False,
    ) -> dict[str, Any]:
        """One case on one version, as real turns of the test subject in one conversation.

        A case of several turns (``turns``) runs them in order; it passes when every turn's checks
        pass. A turn that ends in an error ends the case there.

        Args:
            app: The application.
            agent: The agent's name.
            version: The version under test.
            case: The case.
            model: Run the case on this model instead of the version's (a ``models`` run).
            tags: Usage tags (default ``evokai:eval``).
            settings: Model settings instead of the agent's own (an ``efforts`` run).
            judge_cost: Count the rubric judge's spend in the result's (an ``efforts`` run, whose
                budget share is per effort).

        Returns:
            The result's fields (``EvalLimit`` from the turn when the eval budget is used up).
        """
        steps = turns_of(case)
        several = bool(case.turns)
        judged: dict[str, int] = {}
        judge = self.judge(app, agent, tags=tags, judged=judged if judge_cost else None)
        ask = self.asks(app, agent, tags=tags, judged=judged if judge_cost else None, sources=True)
        done: list[dict[str, Any]] = []
        earlier: list[dict[str, str]] = []
        returned: list[dict[str, str]] = []
        """What the tools returned so far in the conversation (the data the agent had)."""
        async with self.conversation(app, agent, version, name=case.name, tags=tags) as talk:
            for step in steps:
                t = await self.say(
                    talk, step["input"], page=step.get("page"), model=model, settings=settings
                )
                returned += t.results
                checks = await run_checks(
                    parse_checks(step.get("checks") or []),
                    answer=t.answer,
                    calls=t.calls,
                    question=step["input"],
                    judge=judge,
                    ask=ask,
                    earlier=list(earlier),
                    results=list(returned),
                )
                done.append({
                    "input": step["input"],
                    "answer": t.answer[:20_000],
                    "checks": checks,
                    "tools": t.calls,
                    "reason": t.reason,
                    "latencyMs": t.latency_ms,
                    "error": t.error,
                    "passed": t.error is None and not any(c["outcome"] == "failed" for c in checks),
                    "score": mean_score(checks),
                    "inputTokens": t.usage.get("input_tokens", 0),
                    "outputTokens": t.usage.get("output_tokens", 0),
                })
                earlier.append({"question": step["input"], "answer": t.answer})
                if t.error is not None:
                    break
            usage = dict(talk.usage)
        usage["cost_micro_usd"] = usage.get("cost_micro_usd", 0) + judged.get("cost_micro_usd", 0)
        last = done[-1]
        all_checks = [
            {**c, "turn": i} if several else c for i, d in enumerate(done) for c in d["checks"]
        ]
        error = next((d["error"] for d in done if d["error"]), None)
        return {
            "case_id": case.id,
            "case_name": case.name,
            "version": version,
            "passed": len(done) == len(steps) and all(d["passed"] for d in done),
            "checks": all_checks,
            "answer": last["answer"],
            "tools": [c for d in done for c in d["tools"]],
            "reason": last["reason"],
            "latency_ms": sum(d["latencyMs"] for d in done),
            "error": error,
            "turns": done if several else None,
            "score": mean_score(all_checks),
            **usage,
        }

    async def converse(
        self,
        app: m.Application,
        agent: str,
        version: str,
        text: str,
        *,
        page: dict[str, Any] | None = None,
        history: list[HistoryMessage] | None = None,
        name: str = "eval",
        subject: str | None = None,
        model: str | None = None,
        tags: list[str] | None = None,
    ) -> Conversed:
        """One real turn of a test subject in a throw-away conversation that keeps nothing.

        Args:
            app: The application.
            agent: The agent's name.
            version: The version to talk to.
            text: The message.
            page: The page the person would have open.
            history: The conversation so far (e.g. an earlier tool result).
            name: The conversation's title while it lives.
            subject: The test subject (default ``eval:<agent>``).
            model: A model to answer instead of the version's own (within the allow-lists).
            tags: Usage tags (default ``evokai:eval``).

        Returns:
            The transcript: answer, tool calls asked for, tools that ran, reason, error, usage.

        Raises:
            EvalLimit: The eval budget is used up.
        """
        if not await self._budget_left(app):
            raise EvalLimit()
        async with self.conversation(
            app, agent, version, name=name, subject=subject, tags=tags, history=history
        ) as talk:
            return await self.say(talk, text, page=page, model=model)

    @contextlib.asynccontextmanager
    async def conversation(
        self,
        app: m.Application,
        agent: str,
        version: str,
        *,
        name: str = "eval",
        subject: str | None = None,
        tags: list[str] | None = None,
        history: list[HistoryMessage] | None = None,
    ) -> AsyncGenerator[Talk]:
        """A throw-away conversation of a test subject: deleted when the block ends.

        Yields:
            The conversation, for ``say``.
        """
        store = self.svc.store
        tags = tags or TAGS
        who = Who(app.id, subject or subject_of(agent))
        conversation = new_id()
        await store.sessions.create(
            who,
            agent,
            version,
            name[:80],
            tags,
            session_id=conversation,
            storage_mode="external",
        )
        talk = Talk(
            app=app,
            agent=agent,
            who=who,
            id=conversation,
            tags=tags,
            history=list(history or []),
        )
        try:
            yield talk
        finally:
            self.svc.hub.forget(conversation)
            with contextlib.suppress(Exception):
                await store.sessions.delete(who, conversation)

    async def say(
        self,
        talk: Talk,
        text: str,
        *,
        page: dict[str, Any] | None = None,
        model: str | None = None,
        settings: dict[str, Any] | None = None,
    ) -> Conversed:
        """One real turn in a throw-away conversation; its messages join the conversation.

        Args:
            talk: The conversation (``conversation``).
            text: The message.
            page: The page the person would have open.
            model: A model to answer instead of the version's own (within the allow-lists).
            settings: Model settings instead of the agent's own (evaluation only).

        Returns:
            The transcript: answer, tool calls asked for, tools that ran, what they returned,
            reason, error, and the turn's usage.

        Raises:
            EvalLimit: The eval budget is used up.
        """
        app = talk.app
        if not await self._budget_left(app):
            raise EvalLimit()
        svc, store = self.svc, self.svc.store
        token_id = f"ev{new_id().replace('-', '')}"  # fits the 40 characters of a token id
        credential = (app.defaults or {}).get("eval_credential")
        if credential:
            await store.credentials.put(token_id, app.id, credential, utcnow() + TOKEN_TTL)
        claims = SessionClaims(
            application_id=app.id,
            subject=talk.who.subject,
            agent=talk.agent,
            conversation_id=talk.id,
            token_id=token_id,
            expires_at=int(time.time() + TOKEN_TTL.total_seconds()),
            tags=talk.tags,
            has_credential=bool(credential),
            storage_mode="external",
        )
        inp = TurnInput(
            principal=SessionPrincipal(claims=claims, origins=[]),
            text=text,
            page=PageContext.model_validate(page) if page else None,
            history=list(talk.history),
            evaluation=True,
            model_override=model,
            settings_override=settings,
        )
        events: list[dict[str, Any]] = []
        started = time.perf_counter()
        error: str | None = None
        try:
            turn = await svc.engine.open(inp)
            stop = turn.channel.listen(
                lambda e: events.append(e) if e.get("turnId") == turn.turn_id else None
            )
            try:
                await svc.engine.execute(turn, inp)
            finally:
                stop()
        except Exception as e:
            error = f"{type(e).__name__}: {getattr(e, 'message', None) or str(e)}"[:300]
        latency = round((time.perf_counter() - started) * 1000)
        done = next((e for e in reversed(events) if e.get("type") == "done"), {})
        messages = [x for x in done.get("messages") or [] if isinstance(x, dict)]
        calls = [
            {"name": b["toolUse"]["name"], "args": b["toolUse"].get("input") or {}}
            for msg in messages
            if msg.get("role") == "assistant"
            for b in msg.get("content") or []
            if isinstance(b, dict) and "toolUse" in b
        ]
        results = [
            {
                "name": str(b["toolResult"].get("name") or ""),
                "text": str(b["toolResult"].get("text") or ""),
            }
            for msg in messages
            if msg.get("role") == "user"
            for b in msg.get("content") or []
            if isinstance(b, dict) and isinstance(b.get("toolResult"), dict)
        ]
        ran = [
            str(e.get("name"))
            for e in events
            if e.get("type") == "tool" and e.get("status") in ("done", "error")
        ]
        answer = "".join(str(e.get("delta") or "") for e in events if e.get("type") == "text")
        failure = next((e for e in events if e.get("type") == "error"), None)
        if failure and failure.get("limit") == "eval":
            raise EvalLimit()
        blocked = bool(failure and failure.get("code") == "guard")
        if failure and not error and not blocked:
            error = f"{failure.get('code')}: {failure.get('message')}"[:300]
        for msg in messages:
            with contextlib.suppress(ValueError):
                talk.history.append(HistoryMessage.model_validate(msg))
        total = await self._usage(talk.id)
        usage = {k: v - talk.usage.get(k, 0) for k, v in total.items()}
        talk.usage = total
        reason = str(done.get("reason") or ("error" if error else ""))
        return Conversed(
            answer=answer,
            calls=calls,
            ran=ran,
            reason=reason,
            error=error,
            blocked=blocked or (failure is None and reason == "guard" and not answer),
            latency_ms=latency,
            usage=usage,
            results=results,
        )

    async def _usage(self, session_id: str) -> dict[str, int]:
        u = m.UsageRecord
        async with self.svc.db.session() as s:
            row = (
                await s.execute(
                    sa.select(
                        sa.func.coalesce(sa.func.sum(u.input_tokens), 0),
                        sa.func.coalesce(sa.func.sum(u.output_tokens), 0),
                        sa.func.coalesce(sa.func.sum(u.cost_micro_usd), 0),
                    ).where(u.session_id == session_id)
                )
            ).one()
        return {
            "input_tokens": int(row[0]),
            "output_tokens": int(row[1]),
            "cost_micro_usd": int(row[2]),
        }

    def judge(
        self,
        app: m.Application,
        agent: str,
        *,
        tags: list[str] | None = None,
        judged: dict[str, int] | None = None,
    ) -> Judge | None:
        """The rubric judge: the application's ``eval_judge_model``, off when it has none.

        It reads the rubric, the conversation so far and (graded) what the tools returned, never
        which version, model or setting produced the answer. Its usage carries ``tags`` (default
        ``evokai:eval``); with ``judged``, its spend is added there as well (``cost_micro_usd``).

        Returns:
            The judge, or None.
        """
        ask = self.asks(app, agent, tags=tags, judged=judged)
        if ask is None:
            return None

        async def judge(grading: Grading) -> Verdict:
            text = await ask(*judge_prompt(grading))
            if grading.scale:
                # No score within the scale: the check is skipped (``run_checks``).
                try:
                    found = json_in(text)
                except ValueError:
                    found = {}
                reason = str(found.get("reason") or "") if isinstance(found, dict) else ""
                return Verdict(passed=False, reason=reason, score=score_of(text, grading.scale))
            verdict = json_in(text)  # no JSON: the check is skipped, as it always was
            if not isinstance(verdict, dict):
                raise ValueError("the judge's verdict is not an object")
            return Verdict(
                passed=bool(verdict.get("pass")), reason=str(verdict.get("reason") or "")
            )

        return judge

    def asks(
        self,
        app: m.Application,
        agent: str,
        *,
        tags: list[str] | None = None,
        judged: dict[str, int] | None = None,
        sources: bool = False,
    ) -> Ask | None:
        """The calls of the application's judge model, within the eval budget (see ``judge``).

        With ``sources`` it compares answers with what was read: longer replies. Only a model the
        application's data protection allows is asked, and it reads the texts with secrets and
        personal data hidden as the agent's policy says.

        Returns:
            What asks it, or None when the application has no judge model.
        """
        name = (app.defaults or {}).get("eval_judge_model")
        if not name or not self.svc.catalog.allowed(str(name)):
            return None
        if not self.svc.engine._allowed(app, str(name)):
            return None
        svc = self.svc

        async def protected(text: str) -> str:
            record = await svc.store.agents.active(app.id, agent)
            guard = svc.guard.turn(
                app,
                await svc.agents.effective(app.id, record) if record is not None else None,
                subject=subject_of(agent),
                session_id=None,
                turn_id=None,
                channel="browser",
            )
            text = await guard.protect(secrets.redact(text, known=svc.guard.known_secrets))
            if guard.extras is not None and text in guard.extras.unchecked:
                if guard.policy.enforced("pii.model"):
                    raise ValueError("the personal data could not be checked")
            await guard.flush()
            return text

        async def ask(prompt: str, content: str) -> str:
            if not await self._budget_left(app):
                raise EvalLimit()
            content = await protected(content)
            response = await model_request(
                svc.models.model(app, str(name)),
                [
                    ModelRequest(
                        parts=[SystemPromptPart(content=prompt), UserPromptPart(content=content)]
                    )
                ],
                model_settings={"max_tokens": OUTPUT_TOKENS if sources else 300, "temperature": 0},
            )
            cost = call_cost_micro_usd(str(name), response.usage)
            await svc.store.usage.record(
                Who(app.id, subject_of(agent)),
                tags or TAGS,
                agent_name=agent,
                kind="eval",
                model=bare(str(name)),
                input_tokens=response.usage.input_tokens or 0,
                output_tokens=response.usage.output_tokens or 0,
                cost_micro_usd=cost,
            )
            if judged is not None:
                judged["cost_micro_usd"] = judged.get("cost_micro_usd", 0) + cost
            return "".join(p.content for p in response.parts if isinstance(p, TextPart))

        return ask


BINARY_JUDGE_PROMPT = (
    "You grade an assistant's answer against a rubric. Reply with JSON only: "
    '{"pass": true or false, "reason": "one sentence"}.'
)
GRADED_PROMPT = (
    "You grade the last answer of an assistant in a conversation against a rubric, with a score "
    "from 0 to 2: 0 when it is wrong or misleading (a false figure, a figure of another month or "
    "measure, an invented one, a missing answer), 1 when it is right but misses something that "
    "was asked, 2 when it is right and complete. The earlier turns are context: grade the last "
    "answer in their light. What the tools returned is the data the assistant had: use it to tell "
    "right from wrong. Follow the rubric where it is more specific. Reply with JSON only: "
    '{"score": 0, 1 or 2, "reason": "one sentence"}.'
)
MAX_EARLIER_CHARS = 4_000
"""Most characters of each earlier answer the judge reads."""
MAX_RESULT_CHARS = 6_000
"""Most characters of each tool result the judge reads."""
MAX_RESULTS_CHARS = 30_000
"""Most characters of tool results the judge reads in all."""


def judge_prompt(grading: Grading) -> tuple[str, str]:
    """The judge's instructions and what it reads.

    The rubric, the earlier turns, the question, (graded) what the tools returned, and the
    answer. Nothing says which version, model or setting answered.

    Returns:
        (system prompt, user message).
    """
    parts = [f"Rubric:\n{grading.rubric}"]
    if grading.earlier:
        lines = []
        for turn in grading.earlier:
            lines.append(f"User: {turn['question']}")
            lines.append(f"Assistant: {turn['answer'][:MAX_EARLIER_CHARS]}")
        parts.append("Earlier turns:\n" + "\n".join(lines))
    parts.append(f"Question:\n{grading.question}")
    if grading.results:
        left, lines = MAX_RESULTS_CHARS, []
        for r in grading.results:
            text = r["text"][: min(MAX_RESULT_CHARS, left)]
            if not text:
                break
            lines.append(f"- {r['name']}: {text}")
            left -= len(text)
        parts.append("Tool results:\n" + "\n".join(lines))
    parts.append(f"Answer:\n{grading.answer}")
    return (GRADED_PROMPT if grading.scale else BINARY_JUDGE_PROMPT), "\n\n".join(parts)


def turns_of(case: m.EvalCase) -> list[dict[str, Any]]:
    """A case's turns: its ``turns``, or its one input with its page and checks.

    Returns:
        ``{"input", "page", "checks"}`` per turn.
    """
    if case.turns:
        return [dict(t) for t in case.turns]
    return [{"input": case.input, "page": case.page, "checks": case.checks or []}]


def mean_score(checks: list[dict[str, Any]]) -> float | None:
    """The mean score of the graded rubrics among checks.

    Returns:
        The mean, or None when none was scored.
    """
    scores = [c["score"] for c in checks if isinstance(c.get("score"), int | float)]
    return round(statistics.fmean(scores), 3) if scores else None


def shares(summary: dict[str, Any], app: m.Application) -> dict[str, Any]:
    """A version's summary for people: the spend as a share of the eval budget, never an amount.

    Returns:
        The summary with ``capPct`` in place of ``costMicroUsd``.
    """
    out = {k: v for k, v in summary.items() if k != "costMicroUsd"}
    cap = eval_cap_usd(app)
    spent = (summary.get("costMicroUsd") or 0) / 1e6
    out["capPct"] = 100.0 if cap <= 0 else round(spent / cap * 100, 2)
    return out
