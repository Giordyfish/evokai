"""What the quality checks found, for the console.

The questions nobody could answer, and the changes to an agent proposed from what went wrong.

Reads need the viewer role, changes the operator role (``evokai.identity.roles``). A question is
shown masked and never with who asked it; the conversation it comes from opens on its own page,
with that page's rules.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from evokai import audit
from evokai.agents.definitions import AgentDef
from evokai.api.admin_routes import save_agent
from evokai.api.deps import admin_app, services
from evokai.core.errors import BadRequest, Conflict, NotFound
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.db.repositories import _aware
from evokai.evals import runner
from evokai.identity.models import AppPrincipal
from evokai.quality import improving, questions
from evokai.quality.improvements import build
from evokai.services import Services

router = APIRouter(prefix="/v1/admin", tags=["quality"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]

Status = Literal["open", "solved", "ignored"]
MAX_SHOWN = 200
"""Most questions of a group in one answer, the latest first."""


async def _app(svc: Services, a: AppPrincipal) -> m.Application:
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    return app


@router.get("/questions")
async def list_questions(svc: Svc, a: Admin, status: Status | None = None) -> dict[str, Any]:
    """The questions the knowledge bases could not answer, by subject, the most asked first.

    Returns:
        enabled (whether they are collected now), and items: id, status, question (the latest of
        the group, masked), questions, people, agents, signals, firstAt, lastAt, askedAgain,
        decidedAt, decidedBy, draft.
    """
    app = await _app(svc, a)
    groups = await svc.store.quality.question_groups(app.id, status)
    return {
        "enabled": questions.enabled(app),
        "items": [questions.group_view(g, rows) for g, rows in groups],
    }


@router.get("/questions/{group_id}")
async def get_question(group_id: str, svc: Svc, a: Admin) -> dict[str, Any]:
    """One subject with its questions.

    Returns:
        The group, and items: id (the turn), question (masked), agent, signals, at,
        conversationId.

    Raises:
        NotFound: No such group in this application.
    """
    groups = await svc.store.quality.question_groups(a.application_id)
    found = next(((g, rows) for g, rows in groups if g.id == group_id), None)
    if found is None:
        raise NotFound()
    group, rows = found
    return {
        **questions.group_view(group, rows),
        "items": [questions.question_view(r) for r in rows[:MAX_SHOWN]],
    }


class QuestionPatch(BaseModel):
    """A decision on a subject."""

    status: Status


@router.patch("/questions/{group_id}")
async def patch_question(
    group_id: str, body: QuestionPatch, svc: Svc, a: Admin, request: Request
) -> dict[str, bool]:
    """Mark a subject solved (a new question opens it again) or ignored, or open it (audited).

    Returns:
        ok.

    Raises:
        NotFound: No such group in this application.
    """
    before = await svc.store.quality.set_group_status(
        a.application_id, group_id, body.status, a.actor or a.key_id
    )
    if before is None:
        raise NotFound()
    await audit.record(
        request,
        a,
        "question.status",
        target=f"question:{group_id}",
        before={"status": before},
        after={"status": body.status},
    )
    return {"ok": True}


class DraftBody(BaseModel):
    """A document being written to answer a subject."""

    title: str = Field(default="", max_length=300)
    text: str = Field(min_length=1, max_length=100_000)
    base: str | None = Field(default=None, max_length=80)
    """The knowledge base it is meant for."""


@router.put("/questions/{group_id}/draft")
async def put_draft(
    group_id: str, body: DraftBody, svc: Svc, a: Admin, request: Request
) -> dict[str, bool]:
    """Keep the document somebody is writing for a subject (audited, without its text).

    A draft is never searched: it becomes knowledge when a person uploads it to a base
    (``POST /v1/admin/knowledge/{name}/documents``).

    Returns:
        ok.

    Raises:
        NotFound: No such group in this application.
    """
    by = a.actor or a.key_id
    draft = {**body.model_dump(), "savedAt": utcnow().isoformat(), "savedBy": by}
    if not await svc.store.quality.set_draft(a.application_id, group_id, draft):
        raise NotFound()
    await audit.record(
        request,
        a,
        "question.draft",
        target=f"question:{group_id}",
        after={"characters": len(body.text), "base": body.base},
    )
    return {"ok": True}


@router.delete("/questions/{group_id}/draft")
async def delete_draft(group_id: str, svc: Svc, a: Admin, request: Request) -> dict[str, bool]:
    """Drop a subject's draft (audited).

    Returns:
        ok.

    Raises:
        NotFound: No such group in this application.
    """
    if not await svc.store.quality.set_draft(a.application_id, group_id, None):
        raise NotFound()
    await audit.record(request, a, "question.draft.delete", target=f"question:{group_id}")
    return {"ok": True}


@router.delete("/questions/{group_id}")
async def delete_question(group_id: str, svc: Svc, a: Admin, request: Request) -> dict[str, bool]:
    """Delete a subject with its questions; the conversations stay (audited).

    Returns:
        ok.

    Raises:
        NotFound: No such group in this application.
    """
    deleted = await svc.store.quality.delete_group(a.application_id, group_id)
    if deleted is None:
        raise NotFound()
    await audit.record(
        request, a, "question.delete", target=f"question:{group_id}", before={"questions": deleted}
    )
    return {"ok": True}


# Proposed improvements


def _stale(row: m.Improvement) -> bool:
    if row.status != improving.DRAFTING:
        return False
    return _aware(row.created_at) < utcnow() - improving.STALE  # SQLite gives it without a zone


def _improvement(row: m.Improvement, titles: dict[str, str]) -> dict[str, Any]:
    stale = _stale(row)
    return {
        "id": row.id,
        "agent": row.agent_name,
        "baseVersion": row.base_version,
        "status": improving.FAILED if stale else row.status,
        "reason": "interrupted" if stale else row.reason or None,
        "changes": row.changes or [],
        "dropped": row.dropped or {},
        "cases": [
            {
                "key": c["key"],
                "kind": c["kind"],
                "ref": c["ref"],
                "question": titles.get(c["ref"]) if c["kind"] == "question" else None,
            }
            for c in row.cases or []
        ],
        "chosen": row.chosen or [],
        "version": row.version,
        "evalRunId": row.eval_run_id,
        "model": row.model,
        "createdAt": row.created_at.isoformat(),
        "createdBy": row.created_by,
        "decidedAt": row.decided_at.isoformat() if row.decided_at else None,
        "decidedBy": row.decided_by or None,
    }


async def _active(svc: Services, a: AppPrincipal, agent: str) -> m.AgentRecord:
    name = await svc.store.agents.name_of(a.application_id, agent)
    record = await svc.store.agents.active(a.application_id, name) if name else None
    if record is None:
        raise NotFound("Unknown agent.", code="unknown_agent")
    return record


async def _titles(svc: Services, app: m.Application, rows: list[m.Improvement]) -> dict[str, str]:
    if not any(c["kind"] == "question" for r in rows for c in r.cases or []):
        return {}
    groups = await svc.store.quality.question_groups(app.id)
    return {g.id: q[0].question for g, q in groups if q}


@router.get("/agents/{agent}/improvements")
async def list_improvements(agent: str, svc: Svc, a: Admin) -> dict[str, Any]:
    """The changes proposed for an agent, newest first.

    Returns:
        enabled, version (the active one), testCases (how many run), and items: id, status,
        reason, changes (id, field, name, before, after, why, cases, removes), dropped (what was
        left out, by reason), cases (key, kind, ref, question), chosen, version, evalRunId, model,
        baseVersion, createdAt, createdBy, decidedAt, decidedBy.
    """
    app = await _app(svc, a)
    record = await _active(svc, a, agent)
    rows = await svc.store.quality.improvements(app.id, record.name)
    titles = await _titles(svc, app, rows)
    cases = await svc.store.evals.cases(app.id, record.name)
    return {
        "enabled": improving.enabled(app),
        "version": record.version,
        "testCases": sum(1 for c in cases if c.enabled),
        "items": [_improvement(r, titles) for r in rows],
    }


@router.post("/agents/{agent}/improvements", status_code=202)
async def start_improvement(agent: str, svc: Svc, a: Admin, request: Request) -> dict[str, Any]:
    """Draft changes to an agent from what went wrong, in the background (poll it; audited).

    Returns:
        id.

    Raises:
        Conflict: Turned off (``improvements_off``), or one is being drafted
            (``improvement_drafting``).
    """
    app = await _enabled(svc, a)
    record = await _active(svc, a, agent)
    rows = await svc.store.quality.improvements(app.id, record.name, 5)
    if any(r.status == improving.DRAFTING and not _stale(r) for r in rows):
        raise Conflict("A proposal is being drafted: wait for it.", code="improvement_drafting")
    row = await svc.improvements.start(app, record, a.actor or a.key_id)
    await audit.record(request, a, "improvement.draft", target=record.name, after={"id": row.id})
    return {"id": row.id}


async def _enabled(svc: Services, a: AppPrincipal) -> m.Application:
    app = await _app(svc, a)
    if not improving.enabled(app):
        raise Conflict(
            "Proposed improvements are off for this application.", code="improvements_off"
        )
    return app


async def _one(svc: Services, a: AppPrincipal, improvement_id: str) -> m.Improvement:
    row = await svc.store.quality.improvement(a.application_id, improvement_id)
    if row is None:
        raise NotFound()
    return row


@router.get("/improvements/{improvement_id}")
async def get_improvement(improvement_id: str, svc: Svc, a: Admin) -> dict[str, Any]:
    """One proposal.

    Returns:
        It, as in the list.
    """
    app = await _app(svc, a)
    row = await _one(svc, a, improvement_id)
    return _improvement(row, await _titles(svc, app, [row]))


class ChosenBody(BaseModel):
    """The changes of a proposal to try or to apply."""

    changes: list[int] = Field(min_length=1, max_length=20)
    """Their ids."""


class ApplyBody(ChosenBody):
    """Apply changes."""

    untested: bool = False
    """Apply them although the agent's test cases did not finish on exactly these changes."""


async def _changed(
    svc: Services, a: AppPrincipal, row: m.Improvement, ids: list[int]
) -> tuple[m.AgentRecord, AgentDef]:
    """The agent with some of a proposal's changes.

    Returns:
        Its active version, and the definition with them.

    Raises:
        Conflict: Decided already, or the agent changed since.
        BadRequest: An id that is not one of the proposal's.
    """
    if row.status != improving.READY:
        raise Conflict("This proposal is closed.", code="improvement_closed")
    record = await _active(svc, a, row.agent_name)
    if record.version != row.base_version:
        raise Conflict(
            "The agent changed since this was proposed: ask for a new proposal.",
            code="improvement_outdated",
        )
    changes = [c for c in row.changes if c["id"] in ids]
    if len(changes) != len(set(ids)):
        raise BadRequest("Unknown change.", code="unknown_change")
    stored = AgentDef.model_validate({**record.definition, "version": record.version})
    return record, build(stored, changes)


@router.post("/improvements/{improvement_id}/try", status_code=202)
async def try_improvement(
    improvement_id: str, body: ChosenBody, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Make a version of the chosen changes that nobody gets, and run the test cases on it.

    They run against the version in use, in the background (poll the run).

    Returns:
        version, evalRunId (None when the agent has no test case).

    Raises:
        Conflict: Off, closed, the agent changed since, or a run of the agent is going.
    """
    app = await _enabled(svc, a)
    row = await _one(svc, a, improvement_id)
    record, agent = await _changed(svc, a, row, body.changes)
    if await svc.store.evals.running(app.id, record.name):
        raise Conflict("A run of this agent is going: wait for it to end.", code="eval_running")
    saved = await save_agent(record.name, agent, svc, a, request, aside=True)
    run = None
    if any(c.enabled for c in await svc.store.evals.cases(app.id, record.name)):
        run = await svc.evals.start(
            app,
            record.name,
            saved["version"],
            record.version,
            trigger="improvement",
            created_by=a.key_id,
        )
    out = {"version": saved["version"], "evalRunId": run.id if run else None}
    await svc.store.quality.set_improvement(
        row.id,
        chosen=sorted(set(body.changes)),
        version=out["version"],
        eval_run_id=out["evalRunId"],
    )
    await audit.record(
        request, a, "improvement.try", target=record.name, after={"id": row.id, **out}
    )
    return out


@router.post("/improvements/{improvement_id}/apply")
async def apply_improvement(
    improvement_id: str, body: ApplyBody, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Save the agent with the chosen changes, as any other save (audited).

    Returns:
        As saving an agent: version, created, published, publishState.

    Raises:
        Conflict: Off, closed, the agent changed since, or its test cases did not finish on
            exactly these changes, or one had no check that could be made, and ``untested`` is
            not given (``improvement_untested``).
    """
    app = await _enabled(svc, a)
    row = await _one(svc, a, improvement_id)
    record, agent = await _changed(svc, a, row, body.changes)
    version = agent.with_version().version
    runs = await svc.store.evals.runs(app.id, record.name, 50)
    compared = any(
        r.version == version
        and r.baseline == record.version
        and (figures := runner.figures(r, version)) is not None
        and not figures["unjudged"]
        for r in runs
    )
    cases = any(c.enabled for c in await svc.store.evals.cases(app.id, record.name))
    if cases and not compared and not body.untested:
        raise Conflict("Run the test cases on these changes first.", code="improvement_untested")
    out = await save_agent(record.name, agent, svc, a, request, compared=compared)
    await svc.store.quality.set_improvement(
        row.id,
        status=improving.APPLIED,
        chosen=sorted(set(body.changes)),
        version=out["version"],
        decided_at=utcnow(),
        decided_by=a.actor or a.key_id,
    )
    await audit.record(
        request,
        a,
        "improvement.apply",
        target=record.name,
        after={
            "id": row.id,
            "changes": sorted(set(body.changes)),
            "version": out["version"],
            "tested": compared,
        },
    )
    return out


@router.post("/improvements/{improvement_id}/dismiss")
async def dismiss_improvement(
    improvement_id: str, svc: Svc, a: Admin, request: Request
) -> dict[str, bool]:
    """Close a proposal without applying it (audited).

    Returns:
        ok.

    Raises:
        Conflict: It was applied or closed already.
    """
    row = await _one(svc, a, improvement_id)
    if row.status in {improving.APPLIED, improving.DISMISSED, improving.DRAFTING}:
        raise Conflict("This proposal is closed.", code="improvement_closed")
    await svc.store.quality.set_improvement(
        row.id,
        status=improving.DISMISSED,
        decided_at=utcnow(),
        decided_by=a.actor or a.key_id,
    )
    await audit.record(
        request, a, "improvement.dismiss", target=row.agent_name, after={"id": row.id}
    )
    return {"ok": True}
