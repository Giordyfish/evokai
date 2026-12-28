"""Evals of an application's agents: test cases, runs on demand, history and comparisons.

Every figure is a share or a count: a run's spend is a share of the application's eval budget,
token use of the version under test is a share of the baseline's. No amount leaves the service.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from evokai import renames
from evokai.agents.prompts import PageContext
from evokai.api.deps import admin_app, services
from evokai.api.renaming import ResourcePatch, apply
from evokai.core.errors import BadRequest, Conflict, NotFound
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.evals.checks import parse_checks
from evokai.evals.runner import MAX_CASES, EvalLimit, shares, subject_of
from evokai.identity.models import AppPrincipal
from evokai.inheritance import defaults_of
from evokai.naming import MAX_DESCRIPTION, clean_description
from evokai.services import Services
from evokai.sessions.limits import eval_cap_usd

router = APIRouter(prefix="/v1/admin", tags=["evals"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]


MAX_TURNS = 10
"""Most turns of a case."""


def _valid_checks(v: list[dict[str, Any]]) -> list[dict[str, Any]]:
    try:
        parse_checks(v)
    except (ValidationError, ValueError) as e:
        raise ValueError(f"invalid checks: {str(e).splitlines()[0][:300]}") from e
    return v


def _root_page(page: PageContext | None) -> PageContext | None:
    """The prompt shows a page by its path: a page given by its text alone is the root.

    Returns:
        The page.
    """
    if page is not None and page.text and not page.path:
        return page.model_copy(update={"path": "/"})
    return page


class TurnBody(BaseModel):
    """One turn of a case: the message, the page the user would be looking at, its checks."""

    input: str = Field(min_length=1, max_length=8_000)
    page: PageContext | None = None
    checks: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    """The checks on this turn's answer (none: the turn only leads to the next)."""

    @field_validator("checks")
    @classmethod
    def _checks(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return _valid_checks(v)


class CaseBody(BaseModel):
    """A test case: one input (with its page and checks), or a conversation of several turns."""

    input: str | None = Field(default=None, min_length=1, max_length=8_000)
    page: PageContext | None = None
    """What the user would be looking at (path, title, visible text)."""
    checks: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    """contains, not_contains, regex, json_schema, tool_called, tool_not_called, rubric."""
    turns: list[TurnBody] | None = Field(default=None, min_length=1, max_length=MAX_TURNS)
    """A conversation of several turns run in order in one conversation, in place of ``input``,
    ``page`` and ``checks``: the case passes when every turn's checks pass."""
    enabled: bool = True
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION + 200)
    """What the case checks, plain text; left out, the stored one stays."""

    @field_validator("checks")
    @classmethod
    def _checks(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return _valid_checks(v)

    @model_validator(mode="after")
    def _one_or_turns(self) -> CaseBody:
        if self.turns is None and self.input is None:
            raise ValueError("a case has an input or turns")
        if self.turns is not None and (self.input is not None or self.page or self.checks):
            raise ValueError("a case of several turns puts its input, page and checks in turns")
        return self


def _case(c: m.EvalCase) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "description": c.description or "",
        "input": c.input,
        "page": c.page,
        "checks": c.checks or [],
        "turns": c.turns or None,
        "enabled": c.enabled,
        "updatedAt": c.updated_at.isoformat(),
    }


async def _app(svc: Services, a: AppPrincipal) -> m.Application:
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    return app


async def _agent_ref(svc: Services, a: AppPrincipal, ref: str) -> str:
    """An agent's name for a path that takes its name or its stable id.

    Returns:
        The name (the reference as it came when no agent has it).
    """
    return await svc.store.agents.name_of(a.application_id, ref) or ref


async def _case_of(svc: Services, a: AppPrincipal, agent: str, ref: str) -> m.EvalCase | None:
    cases = await svc.store.evals.cases(a.application_id, agent)
    return next((c for c in cases if c.name == ref), None) or next(
        (c for c in cases if c.id == ref), None
    )


async def _agent_exists(svc: Services, a: AppPrincipal, agent: str) -> m.AgentRecord:
    row = await svc.store.agents.active(a.application_id, agent)
    if row is None:
        raise NotFound("Unknown agent.", code="unknown_agent")
    return row


@router.get("/agents/{agent}/evals/cases")
async def list_cases(agent: str, svc: Svc, a: Admin) -> dict[str, Any]:
    """An agent's test cases.

    Returns:
        items.
    """
    agent = await _agent_ref(svc, a, agent)
    return {"items": [_case(c) for c in await svc.store.evals.cases(a.application_id, agent)]}


@router.put("/agents/{agent}/evals/cases/{name}")
async def put_case(agent: str, name: str, body: CaseBody, svc: Svc, a: Admin) -> dict[str, Any]:
    """Create or replace a test case.

    Returns:
        ok.

    Raises:
        BadRequest: A bad name, or too many cases.
    """
    agent = await _agent_ref(svc, a, agent)
    await _agent_exists(svc, a, agent)
    if not name.strip() or len(name) > 120:
        raise BadRequest("A case name has 1 to 120 characters.", code="case_name")
    cases = await svc.store.evals.cases(a.application_id, agent)
    if name not in {c.name for c in cases} and len(cases) >= MAX_CASES * 2:
        raise BadRequest(f"An agent has at most {MAX_CASES * 2} cases.", code="too_many_cases")
    described = (
        {"description": clean_description(body.description)} if body.description is not None else {}
    )
    if body.turns is not None:
        turns = []
        for turn in body.turns:
            page = _root_page(turn.page)
            turns.append({
                "input": turn.input,
                "page": page.model_dump(exclude_none=True) if page else None,
                "checks": turn.checks,
            })
        fields: dict[str, Any] = {
            "input": body.turns[0].input,
            "page": None,
            "checks": [],
            "turns": turns,
        }
    else:
        page = _root_page(body.page)
        fields = {
            "input": body.input,
            "page": page.model_dump(exclude_none=True) if page else None,
            "checks": body.checks,
            "turns": None,
        }
    await svc.store.evals.put_case(
        a.application_id, agent, name, enabled=body.enabled, **fields, **described
    )
    return {"ok": True}


@router.delete("/agents/{agent}/evals/cases/{name}")
async def delete_case(agent: str, name: str, svc: Svc, a: Admin) -> dict[str, bool]:
    """Remove a test case (its past results stay with their runs).

    Returns:
        ok.

    Raises:
        NotFound: Unknown case.
    """
    agent = await _agent_ref(svc, a, agent)
    known = await _case_of(svc, a, agent, name)
    if known is None or not await svc.store.evals.delete_case(a.application_id, agent, known.name):
        raise NotFound()
    return {"ok": True}


@router.patch("/agents/{agent}/evals/cases/{ref}")
async def patch_case(
    agent: str, ref: str, body: ResourcePatch, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Rename a test case or change its description; ``ref`` is its name or its id.

    Past results keep the name the case had when they ran.

    Returns:
        id, name, description, before (the old name, when renamed).

    Raises:
        NotFound: Unknown agent or case.
    """
    agent = await _agent_ref(svc, a, agent)
    case = await _case_of(svc, a, agent, ref)
    if case is None:
        raise NotFound("Unknown eval case.", code="unknown_case")
    row = case

    async def rename(new: str) -> renames.Renamed:
        return await renames.rename_eval_case(svc, a.application_id, agent, row.id, new)

    async def describe(text: str) -> None:
        await svc.store.evals.describe_case(row.id, text)

    return await apply(
        request,
        a,
        "eval_case",
        body,
        ident=row.id,
        name=row.name,
        description=row.description or "",
        rename=rename,
        describe=describe,
        target=lambda n: f"{agent}/{n}",
    )


class RunBody(BaseModel):
    """What to compare."""

    version: str | None = None
    """The version under test (default: the active one)."""
    baseline: str | None = None
    """The version to compare with (default: none)."""


@router.post("/agents/{agent}/evals/runs", status_code=202)
async def start_run(agent: str, body: RunBody, svc: Svc, a: Admin) -> dict[str, Any]:
    """Run the agent's enabled cases now, in the background (poll the run).

    Returns:
        runId.

    Raises:
        BadRequest: No enabled case, or an unknown version.
        Conflict: A run of this agent is going.
    """
    agent = await _agent_ref(svc, a, agent)
    app = await _app(svc, a)
    active = await _agent_exists(svc, a, agent)
    if not any(c.enabled for c in await svc.store.evals.cases(app.id, agent)):
        raise BadRequest("Add an enabled test case first.", code="no_cases")
    if await svc.store.evals.running(app.id, agent):
        raise Conflict("A run of this agent is going: wait for it to end.", code="eval_running")
    version = body.version or active.version
    for v in (version, body.baseline):
        if v and await svc.store.agents.version(app.id, agent, v) is None:
            raise BadRequest(f"Unknown version {v}.", code="unknown_version")
    run = await svc.evals.start(
        app, agent, version, body.baseline, trigger="manual", created_by=a.key_id
    )
    return {"runId": run.id}


class TryBody(BaseModel):
    """A message to send to an agent."""

    message: str = Field(min_length=1, max_length=4_000)
    page: PageContext | None = None
    """What the person would be looking at (path, title, visible text)."""


@router.post(
    "/agents/{agent}/try",
    responses={409: {"description": "This month's eval budget is used up (eval_budget)"}},
)
async def try_agent(agent: str, body: TryBody, svc: Svc, a: Admin) -> dict[str, Any]:
    """Send one message to an agent as a test subject and read its answer.

    A real turn of the active version, like the playground's, in a conversation that keeps
    nothing. A change the agent asks for stops at its confirmation and never runs. It is paid from
    the application's eval budget.

    Returns:
        answer, toolsAsked (names), toolsRan (names), stoppedAtConfirmation, error, and the eval
        budget used this month (share).

    Raises:
        Conflict: The eval budget is used up (``eval_budget``).
    """
    agent = await _agent_ref(svc, a, agent)
    app = await _app(svc, a)
    active = await _agent_exists(svc, a, agent)
    try:
        t = await svc.evals.converse(
            app,
            agent,
            active.version,
            body.message,
            page=body.page.model_dump(exclude_none=True) if body.page else None,
            name="try",
            subject=f"try:{agent}",
        )
    except EvalLimit:
        raise Conflict("This month's eval budget is used up.", code="eval_budget") from None
    used = await svc.store.usage.eval_spend(app.id, utcnow())
    cap = eval_cap_usd(app)
    return {
        "answer": t.answer,
        "toolsAsked": [str(c.get("name")) for c in t.calls],
        "toolsRan": t.ran,
        "stoppedAtConfirmation": t.reason == "confirm",
        "error": t.error,
        "budgetPct": round(min(100.0, used / cap * 100), 1) if cap > 0 else 100.0,
    }


def _run_view(run: m.EvalRun, app: m.Application) -> dict[str, Any]:
    versions = (run.summary or {}).get("versions") or {}
    new = versions.get(run.version) or {}
    base = versions.get(run.baseline or "") or {}
    out: dict[str, Any] = {
        "id": run.id,
        "agent": run.agent_name,
        "version": run.version,
        "baseline": run.baseline,
        "trigger": run.trigger,
        "status": run.status,
        "startedAt": run.started_at.isoformat(),
        "endedAt": run.ended_at.isoformat() if run.ended_at else None,
        "cases": (run.summary or {}).get("cases"),
        "summary": {v: shares(s, app) for v, s in versions.items()},
    }
    if new and base:
        tokens = new.get("inputTokens", 0) + new.get("outputTokens", 0)
        before = base.get("inputTokens", 0) + base.get("outputTokens", 0)
        out["comparison"] = {
            "passRateDelta": None
            if new.get("passRate") is None or base.get("passRate") is None
            else round(new["passRate"] - base["passRate"], 1),
            "latencyDeltaMs": None
            if new.get("latencyMs") is None or base.get("latencyMs") is None
            else new["latencyMs"] - base["latencyMs"],
            "tokensVsBaselinePct": round(tokens / before * 100, 1) if before else None,
        }
    return out


@router.get("/agents/{agent}/evals/runs")
async def list_runs(agent: str, svc: Svc, a: Admin, limit: int = 30) -> dict[str, Any]:
    """An agent's runs, newest first, with their figures as shares and counts.

    Returns:
        items, and the eval budget used this month (share).
    """
    agent = await _agent_ref(svc, a, agent)
    app = await _app(svc, a)
    runs = await svc.store.evals.runs(app.id, agent, max(1, min(limit, 100)))
    spent = await svc.store.usage.eval_spend(app.id, utcnow())
    cap = eval_cap_usd(app)
    return {
        "items": [_run_view(r, app) for r in runs],
        "budget": {
            "usedPct": 100.0 if cap <= 0 else round(spent / cap * 100, 2),
            "judge": bool((app.defaults or {}).get("eval_judge_model")),
            "onSave": defaults_of(app).get("eval_on_save", True),
            "subject": subject_of(agent),
        },
    }


@router.get("/evals/runs/{run_id}")
async def get_run(run_id: str, svc: Svc, a: Admin) -> dict[str, Any]:
    """A run with every case on both versions: checks, answers, tools, latency and tokens.

    Returns:
        The run, and ``cases``: name, ``results`` per version, and whether the outcome changed.

    Raises:
        NotFound: Unknown run.
    """
    app = await _app(svc, a)
    run = await svc.store.evals.run(app.id, run_id)
    if run is None:
        raise NotFound()
    by_case: dict[str, dict[str, Any]] = {}
    for r in await svc.store.evals.results(run.id):
        entry = by_case.setdefault(r.case_name, {"name": r.case_name, "results": {}})
        entry["results"][r.version] = {
            "passed": r.passed,
            "checks": r.checks,
            "answer": r.answer,
            "tools": r.tools,
            "reason": r.reason,
            "latencyMs": r.latency_ms,
            "inputTokens": r.input_tokens,
            "outputTokens": r.output_tokens,
            "error": r.error,
            "turns": r.turns,
            "score": r.score,
        }
    cases = list(by_case.values())
    for c in cases:
        new = c["results"].get(run.version)
        base = c["results"].get(run.baseline or "")
        c["changed"] = bool(new and base and new["passed"] != base["passed"])
        c["sameAnswer"] = bool(new and base and new["answer"].strip() == base["answer"].strip())
    return {**_run_view(run, app), "cases": cases}
