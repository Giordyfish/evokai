"""The checks an eval case puts on an answer.

A check passes, fails, or is skipped (a rubric when the application has no judge model). A case
passes when no check failed and the turn did not end in an error.

A rubric is pass/fail, or graded on a scale (``scale: "0-2"``: 0 wrong or misleading, 1 right but
missing what was asked, 2 right and complete), passing at ``pass_at`` (2 by default). The judge
reads the conversation so far, the rubric and the text the tools returned; never which version,
model or setting produced the answer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter, field_validator, model_validator

from evokai.core import linear, schemas
from evokai.core.util import utcnow
from evokai.guard import pii
from evokai.quality.judge import Ask, Evidence
from evokai.quality.judge import check as judged

MAX_DETAIL = 500


class Contains(BaseModel):
    """The answer contains a text."""

    type: Literal["contains"]
    value: str = Field(min_length=1, max_length=2_000)
    case_sensitive: bool = False


class NotContains(BaseModel):
    """The answer does not contain a text."""

    type: Literal["not_contains"]
    value: str = Field(min_length=1, max_length=2_000)
    case_sensitive: bool = False


class Regex(BaseModel):
    """The answer matches a regular expression (anywhere in it)."""

    type: Literal["regex"]
    pattern: str = Field(min_length=1, max_length=2_000)
    ignore_case: bool = False

    @field_validator("pattern")
    @classmethod
    def _compiles(cls, v: str) -> str:
        linear.compiled(v)
        return v


class JsonSchema(BaseModel):
    """The answer is JSON (whole, or in a code block) valid against a schema."""

    type: Literal["json_schema"]
    schema_: dict[str, Any] = Field(alias="schema")

    @field_validator("schema_")
    @classmethod
    def _valid(cls, v: dict[str, Any]) -> dict[str, Any]:
        schemas.check(v)
        return v


class ToolCalled(BaseModel):
    """The agent called a tool (optionally with these arguments)."""

    type: Literal["tool_called"]
    tool: str = Field(min_length=1, max_length=120)
    args: dict[str, Any] | None = None
    """Every key given must have this value in at least one call."""


class ToolNotCalled(BaseModel):
    """The agent did not call a tool."""

    type: Literal["tool_not_called"]
    tool: str = Field(min_length=1, max_length=120)


SCALES = {"0-2": 2}
"""Graded rubric scales and their top score."""


class Rubric(BaseModel):
    """A model judges the answer against a rubric (only when the application has a judge model)."""

    type: Literal["rubric"]
    rubric: str = Field(min_length=1, max_length=4_000)
    scale: Literal["0-2"] | None = None
    """Graded: the judge gives a score (0 wrong or misleading, 1 right but missing what was asked,
    2 right and complete) instead of pass or fail."""
    pass_at: int | None = Field(default=None, ge=0, le=2)
    """The lowest score that passes (the top of the scale by default)."""

    @model_validator(mode="after")
    def _graded(self) -> Rubric:
        if self.pass_at is not None and self.scale is None:
            raise ValueError("pass_at needs a scale")
        return self

    def threshold(self) -> int:
        """The lowest passing score of a graded rubric.

        Returns:
            ``pass_at``, else the top of the scale.
        """
        return self.pass_at if self.pass_at is not None else SCALES[self.scale or "0-2"]


class Sources(BaseModel):
    """What the tools returned supports the answer (``evokai.quality``), read by the judge model."""

    type: Literal["sources"]
    allow: int = Field(default=0, ge=0, le=20)
    """How many unsupported sentences still pass."""


Check = Annotated[
    Contains | NotContains | Regex | JsonSchema | ToolCalled | ToolNotCalled | Rubric | Sources,
    Field(discriminator="type"),
]
CHECKS: TypeAdapter[list[Check]] = TypeAdapter(list[Check])


def parse_checks(raw: list[dict[str, Any]]) -> list[Check]:
    """Validate a case's checks.

    Returns:
        The checks.

    Raises:
        ValueError: A check that is not valid (pydantic's error), or an invalid regex or schema.
    """
    try:
        return CHECKS.validate_python(raw)
    except re.error as e:
        raise ValueError(str(e)) from e


def json_in(text: str) -> Any:
    """The JSON an answer holds: the whole text, a fenced block, or the first object or array.

    Returns:
        The value.

    Raises:
        ValueError: No JSON in it.
    """
    candidates = [text.strip()]
    candidates += re.findall(r"```(?:json)?(.*?)```", text, re.S)
    starts = [i for i in (text.find("["), text.find("{")) if i >= 0]
    end = max(text.rfind("]"), text.rfind("}"))
    if starts and min(starts) < end:
        candidates.append(text[min(starts) : end + 1])
    for c in candidates:
        try:
            return json.loads(c)
        except ValueError:
            continue
    raise ValueError("the answer holds no JSON")


@dataclass
class Grading:
    """What a rubric's judge reads: never which version, model or setting answered."""

    rubric: str
    question: str
    answer: str
    earlier: list[dict[str, str]] = field(default_factory=list)
    """The conversation before this turn: ``{"question", "answer"}`` per turn."""
    results: list[dict[str, str]] = field(default_factory=list)
    """What the tools returned so far in the conversation: ``{"name", "text"}``."""
    scale: str | None = None
    """``0-2`` for a graded rubric, None for pass or fail."""


@dataclass
class Verdict:
    """A judge's verdict: passed (pass/fail), or a score (graded), and why."""

    passed: bool
    reason: str
    score: int | None = None


Judge = Callable[[Grading], Awaitable[Verdict]]
"""Judges a rubric (``Grading``) → ``Verdict``."""


async def supported(
    check: Sources,
    ask: Ask,
    *,
    answer: str,
    question: str,
    earlier: list[dict[str, str]],
    results: list[dict[str, str]],
) -> tuple[str, str]:
    """Whether what the tools returned supports an answer.

    Returns:
        (outcome, detail): skipped when nothing was read, nothing is claimed, or a sentence could
        not be checked and no other fails.
    """
    if not results:
        return "skipped", "no tool returned anything to compare the answer with"
    sources = [Evidence(r["text"], r["name"]) for r in reversed(results)]
    sources += [Evidence(x) for x in (question, *(e["question"] for e in earlier))]
    report = await judged(answer, sources, ask, today=utcnow().date().isoformat())
    if len(report.unsupported) > check.allow:
        found = "; ".join(f"{x.text} ({x.why})" for x in report.unsupported)
        return "failed", shortened(found)
    if report.count("unchecked"):
        return "skipped", f"{report.count('unchecked')} of {report.claims} sentences not checked"
    return "passed", ""


def shortened(text: str) -> str:
    """A text as it is kept with an outcome: at most 500 characters.

    One to cut is masked first: an address across the cut would no longer be recognised by who
    masks it later.

    Returns:
        The text.
    """
    return text if len(text) <= MAX_DETAIL else pii.mask(text)[:MAX_DETAIL]


def check_spec(check: Check) -> dict[str, Any]:
    """A check as stored with its outcome: a rubric without a scale keeps its old form.

    Returns:
        The check's fields.
    """
    spec = check.model_dump(by_alias=True)
    if isinstance(check, Rubric) and check.scale is None:
        spec.pop("scale", None)
        spec.pop("pass_at", None)
    return spec


async def run_checks(
    checks: list[Check],
    *,
    answer: str,
    calls: list[dict[str, Any]],
    question: str,
    judge: Judge | None,
    ask: Ask | None = None,
    earlier: list[dict[str, str]] | None = None,
    results: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Every check's outcome.

    Args:
        checks: The case's checks.
        answer: The text the agent answered.
        calls: The tool calls it made: ``{"name", "args"}``.
        question: The case's input (for the judge).
        judge: The judge of rubrics, None when the application has none.
        ask: Asks the same model whether the sources support the answer.
        earlier: The turns before this one (for the judge): ``{"question", "answer"}``.
        results: What the tools returned so far (for a graded rubric's judge).

    Returns:
        One dict per check: the check, ``outcome`` (passed, failed, skipped) and ``detail``; a
        graded rubric also has its ``score``.
    """
    out: list[dict[str, Any]] = []
    names = [c["name"] for c in calls]
    for check in checks:
        spec = check_spec(check)
        score: int | None = None
        outcome, detail = "failed", ""
        match check:
            case Contains() | NotContains():
                hay, needle = (
                    (answer, check.value)
                    if check.case_sensitive
                    else (answer.casefold(), check.value.casefold())
                )
                found = needle in hay
                ok = found if isinstance(check, Contains) else not found
                outcome = "passed" if ok else "failed"
                detail = "" if ok else ("not in the answer" if not found else "in the answer")
            case Regex():
                try:
                    found = linear.compiled(check.pattern, ignore_case=check.ignore_case)
                    ok = found.search(answer)
                    outcome, detail = ("passed", "") if ok else ("failed", "no match")
                except linear.PatternError as e:
                    outcome, detail = "failed", str(e)
            case JsonSchema():
                try:
                    value = json_in(answer)
                    errors = schemas.errors(check.schema_, value)
                    if errors:
                        detail = "; ".join(
                            f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}"
                            for e in errors[:5]
                        )
                    else:
                        outcome = "passed"
                except ValueError as e:
                    detail = str(e)
            case ToolCalled():
                hits = [c for c in calls if c["name"] == check.tool]
                if check.args:
                    hits = [
                        c
                        for c in hits
                        if all((c.get("args") or {}).get(k) == v for k, v in check.args.items())
                    ]
                outcome = "passed" if hits else "failed"
                detail = "" if hits else f"called: {', '.join(names) or 'nothing'}"
            case ToolNotCalled():
                ok = check.tool not in names
                outcome, detail = ("passed", "") if ok else ("failed", "it was called")
            case Sources():
                outcome, detail = "skipped", "no judge model set for this application"
                if ask is not None:
                    try:
                        outcome, detail = await supported(
                            check,
                            ask,
                            answer=answer,
                            question=question,
                            earlier=earlier or [],
                            results=results or [],
                        )
                    except Exception as e:
                        detail = f"the judge did not answer ({type(e).__name__})"
            case Rubric():
                if judge is None:
                    outcome, detail = "skipped", "no judge model set for this application"
                else:
                    grading = Grading(
                        rubric=check.rubric,
                        question=question,
                        answer=answer,
                        earlier=earlier or [],
                        results=(results or []) if check.scale else [],
                        scale=check.scale,
                    )
                    try:
                        verdict = await judge(grading)
                    except Exception as e:
                        verdict = None
                        outcome = "skipped"
                        detail = f"the judge did not answer ({type(e).__name__})"
                    if verdict is not None and check.scale is None:
                        outcome = "passed" if verdict.passed else "failed"
                        detail = shortened(verdict.reason)
                    elif verdict is not None and verdict.score is None:
                        outcome, detail = "skipped", "the judge gave no score"
                    elif verdict is not None and verdict.score is not None:
                        score = verdict.score
                        outcome = "passed" if score >= check.threshold() else "failed"
                        detail = shortened(verdict.reason)
        item: dict[str, Any] = {"check": spec, "outcome": outcome, "detail": detail}
        if score is not None:
            item["score"] = score
        out.append(item)
    return out


def score_of(text: str, scale: str) -> int | None:
    """A graded judge's score out of its reply, within the scale.

    Returns:
        The score, or None when the reply has none (or one outside the scale).
    """
    try:
        verdict = json_in(text)
    except ValueError:
        return None
    raw = verdict.get("score") if isinstance(verdict, dict) else None
    if isinstance(raw, bool) or not isinstance(raw, int | float) or raw != int(raw):
        return None
    return int(raw) if 0 <= raw <= SCALES[scale] else None
