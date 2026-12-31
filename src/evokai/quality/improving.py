"""Drafting a proposal in the background: the cases, the model call, what is kept of them.

The call is paid from the application's eval budget (``eval_monthly_usd``), not from the caps of
its people, and goes only to a model its data protection allows: ``eval_judge_model``, else the
agent's own. A proposal keeps where its cases are, never their text.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any, cast

from pydantic_ai.direct import model_request
from pydantic_ai.messages import ModelRequest, SystemPromptPart, TextPart, UserPromptPart
from pydantic_ai.settings import ModelSettings

from evokai.agents.definitions import AgentDef
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.db.repositories import Who
from evokai.evals.checks import json_in
from evokai.evals.runner import TAGS, EvalLimit, subject_of
from evokai.grants import grants_of
from evokai.guard import secrets
from evokai.inheritance import defaults_of
from evokai.llm.catalog import bare
from evokai.llm.content_rules import ModelRefused
from evokai.llm.policy import agent_settings, enforce_settings, request_settings
from evokai.llm.prices import call_cost_micro_usd
from evokai.observability.logging import error_class
from evokai.quality.improvements import (
    QUOTES,
    SETTING,
    Case,
    Quote,
    Subject,
    chosen,
    message,
    read,
)

if TYPE_CHECKING:
    from evokai.guard import TurnGuard
    from evokai.services import Services

log = logging.getLogger("evokai.quality")

DRAFTING, READY, EMPTY, FAILED = "drafting", "ready", "empty", "failed"
APPLIED, DISMISSED = "applied", "dismissed"
TIMEOUT_SECONDS = 180.0
STALE = timedelta(minutes=10)
"""A proposal still being drafted after this was left behind by a stopped process."""
LOOK_BACK = timedelta(days=90)
OUTPUT_TOKENS = 6_000
GROUPS, ANSWERS, FAILURES = 15, 40, 15
MAX_QUESTION, MAX_ANSWER = 500, 1_200
CANDIDATES = QUOTES * 2
"""Questions masked in each group: some of their people may have no room left."""


class CannotDraft(Exception):
    """Why a proposal could not be drafted: ``model``, ``limit``, ``reply``, ``no_cases``."""


def enabled(app: m.Application) -> bool:
    """Whether an application lets a person ask for proposals.

    Returns:
        True when the setting is on, never for the console assistant's application.
    """
    return bool(defaults_of(app).get(SETTING)) and not app.system


class ImprovementService:
    """Drafts proposals in the background, one at a time for each agent."""

    def __init__(self, svc: Services) -> None:
        """Bind to the process services."""
        self.svc = svc
        self.tasks: set[asyncio.Task[None]] = set()

    async def close(self) -> None:
        """Stop what is being drafted (it ends as failed)."""
        for t in list(self.tasks):
            t.cancel()
            with contextlib.suppress(BaseException):
                await t

    async def settle(self) -> None:
        """Wait for what is being drafted (tests)."""
        while self.tasks:
            await asyncio.wait(list(self.tasks))

    async def start(self, app: m.Application, record: m.AgentRecord, by: str) -> m.Improvement:
        """Draft a proposal for an agent's active version, in the background.

        Returns:
            The proposal (``drafting``).
        """
        row = await self.svc.store.quality.add_improvement(
            application_id=app.id,
            agent_name=record.name,
            base_version=record.version,
            created_by=by[:200],
        )
        task = asyncio.create_task(self._draft(app, record, row.id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return row

    async def _draft(self, app: m.Application, record: m.AgentRecord, row_id: str) -> None:
        out: dict[str, Any] = {"status": FAILED, "reason": "error"}
        sessions: list[str] = []
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                out, sessions = await self.propose(app, record)
        except CannotDraft as e:
            out = {"status": EMPTY if str(e) == "no_cases" else FAILED, "reason": str(e)}
        except EvalLimit:
            out = {"status": FAILED, "reason": "limit"}
        except TimeoutError:
            out = {"status": FAILED, "reason": "timeout"}
        except asyncio.CancelledError:
            out = {"status": FAILED, "reason": "interrupted"}
            raise
        except Exception as e:
            log.warning("improvement_failed", extra={"id": row_id, "error": error_class(e)})
        finally:
            with contextlib.suppress(Exception):
                await asyncio.shield(
                    self.svc.store.quality.finish_improvement(row_id, sessions, **out)
                )

    async def subject(self, app: m.Application, record: m.AgentRecord) -> Subject:
        """What a change to an agent may name.

        Returns:
            Its definition, the skills it may use and its modules' parameters.
        """
        store = self.svc.store
        agent = AgentDef.model_validate({**record.definition, "version": record.version})
        grants = await grants_of(store, app)
        skills = {
            x.name: x.description
            for x in await store.skills.all(app.id)
            if grants.skill(x.name) and (agent.skills is None or x.name in agent.skills)
        }
        modules = {}
        for ref in agent.modules:
            prompt = await store.prompts.get(app.id, ref.name, ref.version)
            if prompt is not None:
                modules[ref.name] = prompt.parameters
        return Subject(agent, skills, modules)

    async def propose(
        self, app: m.Application, record: m.AgentRecord
    ) -> tuple[dict[str, Any], list[str]]:
        """Read what went wrong and ask the model for changes.

        Returns:
            (the fields of the finished proposal, every conversation the model read a part of).

        Raises:
            CannotDraft: No case to read, no model allowed, or a reply that is not one.
        """
        subject = await self.subject(app, record)
        found = await self.cases(app, record)
        cases, suspect = chosen(found)
        if not cases:
            raise CannotDraft("no_cases")
        model, text = await self._ask(app, subject.agent, *message(subject, cases))
        try:
            reply = json_in(text)
        except ValueError:
            raise CannotDraft("reply") from None
        if not isinstance(reply, dict) or not isinstance(reply.get("changes"), list):
            raise CannotDraft("reply")
        changes, dropped = read(reply, subject, cases)
        if suspect:
            dropped["suspect_case"] = suspect
        used = {k for c in changes for k in c["cases"]}
        fields = {
            "status": READY if changes else EMPTY,
            "reason": "" if changes else "nothing",
            "changes": changes,
            "dropped": dropped,
            "cases": [c.stored() for c in cases if c.key in used],
            "model": bare(model),
        }
        return fields, [x for c in cases for x in c.sessions]

    async def cases(self, app: m.Application, record: m.AgentRecord) -> list[Case]:
        """What went wrong with an agent: open questions, thumbs down, failed test cases.

        Returns:
            Cases, masked; one whose personal data could not be checked is left out.
        """
        store, name = self.svc.store, record.name
        agent = await self.svc.agents.effective(app.id, record)
        guard = self.svc.guard.turn(
            app,
            agent,
            subject=subject_of(name),
            session_id=None,
            turn_id=None,
            channel="browser",
        )
        out: list[Case] = []

        async def masked(text: str, limit: int) -> str | None:
            # Masked whole, then cut: an address across the cut would no longer be recognised.
            whole = await self._masked(guard, text)
            return whole[:limit] if whole is not None else None

        seen: set[str] = set()
        for group, rows in await store.quality.question_groups(app.id, "open"):
            mine = [r for r in rows if r.agent_name == name]
            seen |= {r.id for r in mine}
            if not mine or len(seen) > GROUPS * 20:
                continue
            newest: dict[str, m.UnansweredQuestion] = {}
            for r in mine:
                newest.setdefault(r.subject, r)
            quotes = [
                Quote(r.subject, r.session_id, text)
                for r in list(newest.values())[:CANDIDATES]
                if (text := await masked(r.question, MAX_QUESTION))
            ]
            why = ", ".join(sorted({s for r in mine for s in r.signals or []}))
            if quotes:
                head = f"Asked by {len(newest)} people, not answered ({why}):"
                out.append(Case("question", group.id, head, quotes=quotes))
        for t in await store.quality.disliked(app.id, name, utcnow() - LOOK_BACK, ANSWERS):
            if t.turn_id in seen:
                continue
            question = await masked(t.question, MAX_QUESTION)
            answer = await masked(t.answer, MAX_ANSWER)
            if question and answer:
                text = (
                    f"The person asked: {question}\nThe assistant answered, and the person "
                    f"disliked it: {answer}"
                )
                out.append(Case("thumbs_down", t.session_id, text, [t.subject], [t.session_id]))
        for case, (asked, why), said in await self._failed(app, record):
            question = await masked(asked, MAX_QUESTION)
            answer = await masked(said, MAX_ANSWER)
            wrong = await masked(why, MAX_QUESTION)
            if question is not None and answer is not None and wrong is not None:
                text = (
                    f"Test case. Asked: {question}\nThe assistant answered: {answer}\n"
                    f"What was wrong: {wrong}"
                )
                out.append(Case("eval", case, text))
        return out

    async def _failed(
        self, app: m.Application, record: m.AgentRecord
    ) -> list[tuple[str, tuple[str, str], str]]:
        """The test cases the active version failed in its latest finished run.

        Returns:
            (case, (its question, what was wrong), the answer).
        """
        store = self.svc.store
        runs = await store.evals.runs(app.id, record.name, 20)
        run = next((r for r in runs if r.status == "done" and r.version == record.version), None)
        if run is None:
            return []
        inputs = {c.name: c.input for c in await store.evals.cases(app.id, record.name)}
        out = []
        for r in await store.evals.results(run.id):
            if r.passed or r.version != record.version or r.case_name not in inputs or r.error:
                continue
            wrong = "; ".join(
                str(c.get("detail") or c.get("type"))
                for c in r.checks or []
                if c.get("outcome") == "failed"
            )
            out.append((r.case_name, (inputs[r.case_name], wrong), r.answer or ""))
        return out[:FAILURES]

    async def _masked(self, guard: TurnGuard, text: str) -> str | None:
        masked = await guard.masked_transcript(
            secrets.redact(text, known=self.svc.guard.known_secrets)
        )
        await guard.flush()
        return masked

    async def _ask(
        self, app: m.Application, agent: AgentDef, system: str, text: str
    ) -> tuple[str, str]:
        svc, own = self.svc, agent.model
        effective = await svc.agents.active(app.id, agent.name)
        for name in (defaults_of(app).get("eval_judge_model"), effective.model, own):
            if name and svc.catalog.allowed(str(name)) and svc.engine._allowed(app, str(name)):
                model = str(name)
                break
        else:
            raise CannotDraft("model")
        if not await svc.evals._budget_left(app):
            raise EvalLimit()
        base = agent_settings(effective) if bare(model) == bare(effective.model) else {}
        top = max(OUTPUT_TOKENS, int(base.get("max_tokens") or 0))
        try:
            response = await model_request(
                svc.models.model(app, model, agent.azure_api),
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
        except ModelRefused as e:  # a rule on models keeps these cases from it
            raise CannotDraft("model") from e
        u = response.usage
        await svc.store.usage.record(
            Who(app.id, subject_of(agent.name)),
            TAGS,
            agent_name=agent.name,
            kind="eval",
            model=bare(model),
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cost_micro_usd=call_cost_micro_usd(model, u),
        )
        return model, "".join(p.content for p in response.parts if isinstance(p, TextPart))
