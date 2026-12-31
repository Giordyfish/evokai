"""The rules on models of an application (``/v1/admin/model-rules``).

Which models may receive what a request holds (``evokai.llm.content_rules``): ``GET`` shows them,
``PUT`` replaces them, and ``POST /try`` reads a text with them, or with some not saved yet, without
sending it anywhere.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit
from evokai.api.deps import admin_app, services
from evokai.core.errors import BadRequest, NotFound
from evokai.db import models as m
from evokai.gateway import model_rules
from evokai.identity.models import AppPrincipal
from evokai.llm import content_rules
from evokai.llm.content_rules import AppModelRule
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/model-rules", tags=["admin"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]
AppRules = Annotated[list[AppModelRule], Field(max_length=model_rules.MAX_RULES)]


async def _app(svc: Services, a: AppPrincipal) -> m.Application:
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    return app


def _view(app: m.Application) -> dict[str, Any]:
    try:
        rules, readable = content_rules.of(app), True
    except model_rules.Unreadable:
        rules, readable = [], False
    return {
        "items": [r.model_dump() for r in rules],
        "readable": readable,
        "data": list(model_rules.DATA),
    }


@router.get("")
async def read_app_rules(svc: Svc, a: Admin) -> dict[str, Any]:
    """The rules, in order.

    Returns:
        items; readable (false: one was written by a newer version, and every request to a model is
        refused); data (what a rule can look for).
    """
    return _view(await _app(svc, a))


class AppModelRulesChange(BaseModel):
    """The rules of the application, whole."""

    model_config = ConfigDict(extra="forbid")
    items: AppRules


@router.put("")
async def replace_app_rules(
    body: AppModelRulesChange, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Replace the rules. Effective from the next turn.

    Returns:
        As ``GET``.
    """
    app = await _app(svc, a)
    before = app.model_rules
    rules = [r.model_dump(exclude_defaults=True) for r in body.items]
    await svc.store.applications.update(app.id, model_rules=rules or None)
    await audit.record(
        request, a, "model_rules.put", before={"items": before or []}, after={"items": rules}
    )
    return _view(await _app(svc, a))


class AppModelRuleTry(BaseModel):
    """A text to try: it is read here and goes nowhere, and nothing of it is kept."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=200_000)
    model: str = Field(min_length=1, max_length=200)
    """The model, or the service, it would go to."""
    unread: bool = False
    """It comes with a file or an image nobody can read."""
    items: AppRules | None = None
    """Rules not saved yet, to try before saving them; null: the application's."""


@router.post("/try")
async def try_app_rules(body: AppModelRuleTry, svc: Svc, a: Admin) -> dict[str, Any]:
    """What would happen to a text on its way to a model. No model is called.

    Returns:
        outcome (``passes`` or ``refused``), here (it runs inside Evokai: the rules are not read),
        rule (the one that decided), then (what it says), found (what it was looking for, with how
        many), steps (the rules read: name, fits, missed).

    Raises:
        BadRequest: The saved rules cannot be read.
    """
    app = await _app(svc, a)
    if content_rules.stays_here(body.model):
        return {
            "outcome": "passes",
            "here": True,
            "rule": None,
            "then": None,
            "found": {},
            "steps": [],
        }
    try:
        rule, decided = await svc.models.decide(
            app, body.model, [body.text], unread=body.unread, rules=body.items
        )
    except model_rules.Unreadable as e:
        raise BadRequest("The saved rules cannot be read.", code="model_rules") from e
    passes = rule is None or rule.lets(body.model)
    return {
        "outcome": "passes" if passes else "refused",
        "here": False,
        "rule": rule.name if rule else None,
        "then": rule.then if rule else None,
        "found": decided.found if rule else {},
        "steps": [{"name": s.name, "fits": s.fits, "missed": s.missed} for s in decided.steps],
    }
