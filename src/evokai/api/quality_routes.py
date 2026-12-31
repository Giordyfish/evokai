"""What the quality checks found, for the console: the questions nobody could answer.

Reads need the viewer role, changes the operator role (``evokai.identity.roles``). A question is
shown masked and never with who asked it; the conversation it comes from opens on its own page,
with that page's rules.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from evokai import audit
from evokai.api.deps import admin_app, services
from evokai.core.errors import NotFound
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.identity.models import AppPrincipal
from evokai.quality import questions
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
