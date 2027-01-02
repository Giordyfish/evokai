"""Workflow definitions: steps, triggers, inputs and outputs, as data (YAML or JSON), never code.

A workflow is a list of steps with ids. Steps run in order; a ``condition`` jumps to one of two
later steps, any step may jump forward with ``next``, and ``parallel`` runs branches of steps at
the same time and joins them. Jumps only go forward (or to ``end``), so a run always ends.

Definitions are versioned like agents (the version is a hash of the content) and a run keeps the
version it started with.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from evokai.core import schemas, yamls
from evokai.environments import Environment
from evokai.workflows import expressions as ex
from evokai.workflows.cron import Cron, CronError, zone

STEP_ID = r"^[a-z][a-z0-9_]{0,39}$"
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,79}$")
RESERVED_NAMES = frozenset({"runs", "approvals", "validate", "hooks"})
END = "end"
EVENTS = ("agent_run.finished",)
MAX_STEPS = 100
MAX_PROBLEMS = 100
"""The most problems of a definition that are said at once."""
MAX_CHOICES = 100
"""The most different ``enum`` templates in the output schemas of a definition."""
MAX_WAIT_SECONDS = 366 * 86_400
MAX_VARS = 50_000
"""The longest ``vars`` of a definition, as JSON."""

Role = Literal["viewer", "operator", "owner"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Retry(_Model):
    """Retries of a step that failed for a reason that may pass (a timeout, a tool error)."""

    max_attempts: int = Field(default=3, ge=1, le=20)
    """Attempts in all, the first included."""
    backoff_seconds: float = Field(default=10, ge=0, le=3_600)
    """Wait before the second attempt; doubled for each next one."""
    max_backoff_seconds: float = Field(default=600, ge=0, le=86_400)


class _Step(_Model):
    id: str = Field(pattern=STEP_ID)
    title: str = Field(default="", max_length=200)
    next: str | None = None
    """The step to go to after this one (a later step of the same list, or ``end``)."""
    timeout_seconds: int | None = Field(default=None, ge=1, le=86_400)
    retry: Retry | None = None
    continue_on_error: bool = False
    """A step that fails for good does not fail the run: its output is null and the run goes on."""


def _with_choices(schema: Any, choices: Callable[[str], Any]) -> Any:
    """A schema whose ``enum`` templates are replaced.

    Args:
        schema: The schema.
        choices: From a template to the list of choices.

    Returns:
        A copy.
    """
    if isinstance(schema, list):
        return [_with_choices(x, choices) for x in schema]
    if not isinstance(schema, dict):
        return schema
    return {
        k: choices(v) if k == "enum" and isinstance(v, str) else _with_choices(v, choices)
        for k, v in schema.items()
    }


class AgentStep(_Step):
    """A server run of an agent of the application (its ``channels`` must include ``server``)."""

    kind: Literal["agent"]
    agent: str = Field(min_length=1, max_length=80)
    environment: Environment = "production"
    """``test``: the version the agent has in test (``docs/environments.md``)."""
    input: str | list[dict[str, Any]] = Field(min_length=1)
    """A template of the run's input text, or of its messages (``[{role, text}]``)."""
    attachments: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    """Templates of text attachments: ``{name, text, mediaType?}``."""
    output_schema: dict[str, Any] | None = None
    """JSON Schema of the structured answer (an object); default the agent's own. An ``enum`` may
    be a template over ``vars`` (``"{{ vars.offices | pluck('name') }}"``)."""
    groups: list[str] = Field(default_factory=list, max_length=50)
    """Groups the run searches knowledge bases as."""
    durable: bool = False
    """Run as a pgtask task, its model calls checkpointed: a crashed step resumes from its last
    model call (Postgres and ``EVOKAI_WORKFLOW_DURABLE_AGENTS``, ``evokai.workflows.durable``)."""

    @field_validator("output_schema")
    @classmethod
    def _schema(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None:
            # Choices written as a template are checked once ``vars`` are known (``check``).
            schemas.check(_with_choices(v, lambda _expr: ["x"]))
            if v.get("type") != "object":
                raise ValueError("output_schema must describe an object")
        return v


class ToolStep(_Step):
    """A call of a tool of one of the application's MCP servers, with mapped arguments."""

    kind: Literal["tool"]
    server: str = Field(min_length=1, max_length=80)
    tool: str = Field(min_length=1, max_length=120)
    """The tool's own name on that server (without the server's prefix)."""
    arguments: dict[str, Any] = Field(default_factory=dict)
    """Templates of the arguments."""
    approval: str | None = None
    """The approval step that authorises this call (required for a tool that changes data,
    unless ``safe`` and the application is granted ``workflows.autonomous``)."""
    safe: bool = False
    """The definition vouches that this call may change data without a person deciding."""
    label: str | list[str] = Field(default_factory=list)
    """What the approval shows for this call: templates over the arguments as in agents'
    ``confirm_labels`` (``{field}``, ``{field|count}``, ``{field|map:table}``); the first complete
    one wins."""
    label_values: dict[str, dict[str, str]] = Field(default_factory=dict)


def _operator() -> list[Role]:
    return ["operator"]


class Approvers(_Model):
    """Who may decide."""

    roles: list[Role] = Field(default_factory=_operator)
    """Console roles (the role or a higher one) that may decide in the console."""
    groups: list[str] = Field(default_factory=list, max_length=50)
    """Groups of the application's users that may decide through the API (any of them); empty =
    any user the application vouches for."""


class ApprovalEdit(_Model):
    """What the approver may correct before approving: the proposal of an earlier agent step."""

    from_: str = Field(alias="from", pattern=STEP_ID)
    """The agent step whose output is the proposal; it comes before the approval."""
    fields: list[str] | None = Field(default=None, min_length=1, max_length=100)
    """The top-level fields the approver may change (default all of them)."""


class ApprovalStep(_Step):
    """A person's decision."""

    kind: Literal["approval"]
    question: str = Field(min_length=1, max_length=1_000)
    """Template of the question."""
    summary: str | list[str] | None = None
    """Templates of what will happen, one line each; default the labels of the tool steps this
    approval authorises."""
    details: dict[str, Any] = Field(default_factory=dict)
    """Templates of facts shown with the question (``{amount: "{{ steps.x.output.total }}"}``)."""
    approvers: Approvers = Field(default_factory=Approvers)
    timeout_seconds: int | None = Field(default=7 * 86_400, ge=60, le=90 * 86_400)
    """How long the decision may wait; then ``on_timeout`` applies."""
    on_timeout: Literal["reject", "approve"] = "reject"
    on_reject: Literal["end", "continue"] = "end"
    """``end``: a rejection ends the run (status ``rejected``); ``continue``: the run goes on and a
    condition can read ``steps.<id>.output.approved``."""
    edit: ApprovalEdit | None = None
    """Let the approver correct an earlier agent step's proposal; later steps read the corrected
    values in ``steps.<id>.output.values``."""


class ConditionStep(_Step):
    """A branch on an expression over the input and earlier outputs."""

    kind: Literal["condition"]
    if_: str = Field(alias="if", min_length=1, max_length=ex.MAX_EXPRESSION)
    then: str | None = None
    """Where to go when true (default the next step)."""
    else_: str | None = Field(default=None, alias="else")
    """Where to go when false (default the next step)."""


class WaitStep(_Step):
    """A pause: a duration, or until a date or time."""

    kind: Literal["wait"]
    seconds: int | None = Field(default=None, ge=0, le=MAX_WAIT_SECONDS)
    until: str | None = Field(default=None, max_length=500)
    """Template of an ISO date or time (a date means midnight in the workflow's time zone)."""


SecretEnv = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{0,99}$")]


def _secret_env(name: str | None) -> str | None:
    """A ``secret_env`` that is not a variable of the deployment itself.

    Returns:
        The name.

    Raises:
        ValueError: A name reserved to the deployment (``EVOKAI_*``, cloud and provider keys).
    """
    from evokai.connectors.base import reserved_env

    if name is not None and reserved_env(name):
        raise ValueError(f"{name} is reserved to the deployment: name a variable of its own")
    return name


class NotifyStep(_Step):
    """A signed webhook to an allowed address."""

    kind: Literal["notify"]
    url: str = Field(min_length=8, max_length=2_000)
    """Template of the address (https, on a domain of ``EVOKAI_WORKFLOW_NOTIFY_ALLOW``)."""
    body: Any = None
    """Template of the JSON body; default the run's id, workflow and step outputs so far."""
    secret_env: SecretEnv | None = None
    """The environment variable that holds the HMAC secret (``X-Evokai-Signature``)."""

    _reserved = field_validator("secret_env")(_secret_env)


class Branch(_Model):
    """One branch of a ``parallel`` step."""

    name: str = Field(pattern=STEP_ID)
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)


class ParallelStep(_Step):
    """Branches run at the same time; the step ends when every branch has."""

    kind: Literal["parallel"]
    branches: list[Branch] = Field(min_length=2, max_length=10)


Step = Annotated[
    AgentStep | ToolStep | ApprovalStep | ConditionStep | WaitStep | NotifyStep | ParallelStep,
    Field(discriminator="kind"),
]


class Trigger(_Model):
    """How runs start besides a manual start (console, admin API, server API)."""

    kind: Literal["schedule", "webhook", "event", "mail"]
    cron: str | None = None
    """``schedule``: a cron expression in the workflow's time zone."""
    event: Literal["agent_run.finished"] | None = None
    """``event``: an internal event."""
    agent: str | None = None
    """``event``: only the runs of this agent."""
    status: Literal["done", "failed", "any"] = "done"
    """``event``: only runs that ended this way."""
    secret_env: SecretEnv | None = None
    """``webhook``: the environment variable that holds the HMAC secret callers sign with."""

    server: str | None = Field(default=None, max_length=80)
    """``mail``: the MCP server of a mailbox connector (``imap``, ``microsoft_mail``)."""
    folder: str | None = Field(default=None, max_length=200)
    """``mail``: the folder to watch, one of the connector's ``folders``."""
    poll_seconds: int = Field(default=60, ge=15, le=3_600)
    """``mail``: how often the folder is read."""
    max_per_hour: int = Field(default=200, ge=1, le=10_000)
    """``mail``: runs started in an hour at most; the messages over it wait in the mailbox."""
    include_automatic: bool = False
    """``mail``: also mailing lists, bulk mail and no-reply senders (web forms, shops). Automatic
    answers, delivery reports and the mailbox's own mail never start a run."""

    _reserved = field_validator("secret_env")(_secret_env)
    input: Any = None
    """Template of the run's input over ``trigger`` (and ``event``, ``now``); default the
    trigger's payload."""
    subject: str | None = Field(default=None, max_length=500)
    """Template of the run's subject (whose data it is), when it has one."""
    email: str | None = Field(default=None, max_length=500)
    """Template of the e-mail address of the person who asked, when whoever triggers the run vouches
    for it: kept only as a keyed hash, so that they never approve a call of theirs that a rule sends
    to a manager, and a manager who signs in to the console can."""


class WorkflowDef(_Model):
    """A workflow definition."""

    name: str
    title: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=2_000)
    enabled: bool = True
    """Off: no trigger and no call of the application starts it; a person still can, from the
    console, to try it. Runs under way go on."""
    input_schema: dict[str, Any] | None = None
    """JSON Schema of the run's input (an object)."""
    vars: dict[str, Any] = Field(default_factory=dict)
    """Fixed values every template and condition reads as ``vars.<name>``: a table of offices, a
    threshold. They are the definition's, so nothing a run receives can change them."""
    vars_schema: dict[str, Any] | None = None
    """JSON Schema of ``vars`` (an object): the console shows them as a form, and values that do
    not match it are refused."""
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)
    triggers: list[Trigger] = Field(default_factory=list, max_length=10)
    output: Any = None
    """Template of the run's output; default the output of the last step that ran."""
    timezone: str | None = None
    """Default the application's time zone, else UTC."""
    retention_days: int = Field(default=90, ge=1, le=3_650)
    """Finished runs are deleted this many days after they started."""
    tags: list[str] = Field(default_factory=list, max_length=20)
    """Usage tags of its agent steps."""
    version: str = ""

    @field_validator("vars")
    @classmethod
    def _vars(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(v, ensure_ascii=False)) > MAX_VARS:
            raise ValueError(f"vars longer than {MAX_VARS} characters")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not NAME.match(v) or v in RESERVED_NAMES:
            raise ValueError(
                "workflow name: lowercase letters, digits, - and _ (not a reserved word)"
            )
        return v

    @field_validator("input_schema")
    @classmethod
    def _input_schema(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None:
            schemas.check(v)
            if v.get("type") != "object":
                raise ValueError("input_schema must describe an object")
        return v

    @field_validator("vars_schema")
    @classmethod
    def _vars_schema(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None:
            schemas.check(v)
            if v.get("type") != "object":
                raise ValueError("vars_schema must describe an object")
        return v

    def output_schema(self, step: AgentStep) -> dict[str, Any] | None:
        """An agent step's output schema with its choices read from ``vars``.

        Returns:
            The schema, or None when the step has none.
        """
        if step.output_schema is None:
            return None
        return _with_choices(step.output_schema, lambda t: ex.render(t, {"vars": self.vars}))

    def content(self) -> dict[str, Any]:
        """The definition without its version.

        Returns:
            A JSON-able dict (aliases as written: ``if``, ``else``).
        """
        return self.model_dump(exclude={"version"}, by_alias=True, exclude_defaults=True)

    def with_version(self) -> WorkflowDef:
        """This definition with its content hash as version.

        Returns:
            A copy with ``version`` set.
        """
        raw = json.dumps(self.content(), sort_keys=True, ensure_ascii=False)
        return self.model_copy(update={"version": hashlib.sha256(raw.encode()).hexdigest()[:12]})

    def all_steps(self) -> list[Any]:
        """Every step, nested ones included, in the order they are written.

        Returns:
            The steps.
        """
        out: list[Any] = []

        def walk(steps: list[Any]) -> None:
            for s in steps:
                out.append(s)
                if isinstance(s, ParallelStep):
                    for b in s.branches:
                        walk(b.steps)

        walk(self.steps)
        return out

    def step(self, step_id: str) -> Any:
        """A step by id.

        Returns:
            The step, or None.
        """
        return next((s for s in self.all_steps() if s.id == step_id), None)


Branch.model_rebuild()
ParallelStep.model_rebuild()
WorkflowDef.model_rebuild()


# where a step sits


def containers(defn: WorkflowDef) -> dict[str, tuple[str, list[Any]]]:
    """The list each step belongs to.

    Returns:
        Step id → (container path, the list): ``""`` for the top level, ``<parallel id>/<branch
        index>`` for a branch.
    """
    out: dict[str, tuple[str, list[Any]]] = {}

    def walk(steps: list[Any], path: str) -> None:
        for s in steps:
            out[s.id] = (path, steps)
            if isinstance(s, ParallelStep):
                for i, b in enumerate(s.branches):
                    walk(b.steps, f"{s.id}/{i}")

    walk(defn.steps, "")
    return out


# validation


class Problem(BaseModel):
    """A problem of a definition, where it is."""

    path: str
    message: str
    line: int | None = None
    code: str = ""
    """What is wrong with an option, for a form that says it in the reader's language:
    ``required``, ``form``, ``few``, ``min``, ``max``, ``twice``; else empty."""
    value: str = ""
    """The limit, or the text that is there twice."""


def _path(loc: tuple[Any, ...]) -> str:
    out = ""
    for p in loc:
        if isinstance(p, int):
            out += f"[{p}]"
        elif p in {
            "agent",
            "tool",
            "approval",
            "condition",
            "wait",
            "notify",
            "parallel",
        } and out.endswith("]"):
            continue  # the discriminator's tag pydantic adds to a union's location
        else:
            out += f".{p}" if out else str(p)
    return out


def _edit_problems(
    defn: WorkflowDef, s: ApprovalStep, base: str, order: dict[str, int]
) -> list[Problem]:
    """The problems of an approval's ``edit``: an earlier agent step, fields of its schema.

    Returns:
        The problems.
    """
    if s.edit is None:
        return []
    src = s.edit.from_
    path = f"{base}.edit.from"
    if src not in order:
        return [Problem(path=path, message=f"unknown step {src}")]
    a = defn.step(src)
    if not isinstance(a, AgentStep):
        return [Problem(path=path, message=f"{src} is not an agent step")]
    if order[a.id] > order[s.id]:
        return [Problem(path=path, message=f"{src} comes after {s.id}")]
    props = (a.output_schema or {}).get("properties")
    if s.edit.fields and a.output_schema is not None and isinstance(props, dict):
        return [
            Problem(
                path=f"{base}.edit.fields", message=f"{f} is not a field of {src}'s output_schema"
            )
            for f in s.edit.fields
            if f not in props
        ]
    return []


_WORDS = {
    "required": ("required", "this is needed"),
    "minLength": ("required", "this is needed"),
    "pattern": ("form", "this is not in the form asked for"),
    "minItems": ("few", "at least {} of these"),
    "minimum": ("min", "at least {}"),
    "maximum": ("max", "at most {}"),
}
"""The code and the words for what the schema refuses; the others in jsonschema's words."""


def _vars_problems(defn: WorkflowDef) -> list[Problem]:
    """The values of ``vars`` that ``vars_schema`` refuses, each on its own field.

    Returns:
        The problems.
    """
    if defn.vars_schema is None:
        return []
    out: dict[str, Problem] = {}
    try:
        found = schemas.errors(defn.vars_schema, defn.vars)
    except schemas.SchemaError as e:
        return [Problem(path="vars_schema", message=str(e))]
    for e in found:
        at: tuple[Any, ...] = ("vars", *e.absolute_path)
        code, words = _WORDS.get(str(e.validator), ("", e.message))
        value = "" if code in {"", "required", "form"} else str(e.validator_value)
        places = [at]
        if e.validator == "required" and isinstance(e.instance, dict):
            places = [(*at, k) for k in e.validator_value if k not in e.instance]
        for place in places:
            path = _path(place)
            out[path] = Problem(path=path, message=words.format(value), code=code, value=value)
    return sorted(out.values(), key=lambda p: p.path)[:50]


def _choice_problem(defn: WorkflowDef, template: str) -> Problem | None:
    """What is wrong with the list an ``enum`` template gives.

    Returns:
        The problem, its path empty when it is on the ``enum`` itself; None when it is fine.
    """
    try:
        got = ex.render(template, {"vars": defn.vars})
    except ex.ExpressionError as e:
        return Problem(path="", message=str(e))
    if not isinstance(got, list) or not got or not all(isinstance(x, str) for x in got):
        return Problem(path="", message="this must be a list of texts from vars")
    seen: set[str] = set()
    for i, x in enumerate(got):
        if x in seen:
            at = _column(defn.vars, got)
            return Problem(
                path=at.format(i) if at else "",
                message=f"{x} is there twice",
                code="twice",
                value=x,
            )
        seen.add(x)
    return None


def _choice_problems(
    defn: WorkflowDef, step: AgentStep, base: str, known: dict[str, Problem | None]
) -> list[Problem]:
    """The ``enum`` templates of an output schema that do not give a list of different texts.

    Args:
        defn: The definition.
        step: The step.
        base: The step's path.
        known: What is known of each template; filled here, so that one is rendered once.

    Returns:
        The problems: on the row of ``vars`` that repeats a choice when it can be told, else on
        the ``enum``.
    """
    out: list[Problem] = []

    def look(schema: Any, path: str) -> None:
        if isinstance(schema, list):
            for i, x in enumerate(schema):
                look(x, f"{path}[{i}]")
        if not isinstance(schema, dict):
            return
        for k, v in schema.items():
            here = f"{path}.{k}"
            if k != "enum" or not isinstance(v, str):
                look(v, here)
                continue
            if len(out) >= MAX_PROBLEMS:
                return
            if v not in known:
                if len(known) >= MAX_CHOICES:
                    words = f"more than {MAX_CHOICES} different lists of choices"
                    out.append(Problem(path=here, message=words))
                    continue
                known[v] = _choice_problem(defn, v)
            if (p := known[v]) is not None:
                out.append(p.model_copy(update={"path": p.path or here}))

    look(step.output_schema, f"{base}.output_schema")
    return out


def _column(tables: dict[str, Any], values: list[Any]) -> str | None:
    """The column of a table of ``vars`` that holds these values.

    Returns:
        Its path with ``{}`` for the row (``vars.offices[{}].name``), or None.
    """
    for name, rows in tables.items():
        if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
            continue
        for key in {k for x in rows for k in x}:
            if [x.get(key) for x in rows] == values:
                return f"vars.{name}[{{}}].{key}"
    return None


def check(defn: WorkflowDef) -> list[Problem]:
    """The problems of a parsed definition that its types cannot catch.

    Unique ids, forward jumps, approvals before the tools they authorise, expressions, cron,
    time zone.

    Returns:
        The problems (empty when it is fine; only the number of steps when they are too many).
    """
    steps = defn.all_steps()
    if len(steps) > MAX_STEPS:
        return [Problem(path="steps", message=f"more than {MAX_STEPS} steps")]
    problems = _vars_problems(defn)
    where = containers(defn)
    order = {s.id: i for i, s in enumerate(steps)}
    paths = step_paths(defn)
    choices: dict[str, Problem | None] = {}
    problems += [
        Problem(path=path, message=f"duplicate step id {sid}")
        for sid, path in _all_paths(defn.steps, "steps")
        if paths[sid] != path
    ]

    def target(s: Any, field: str, value: str | None) -> None:
        if value is None or value == END:
            return
        path = f"{paths[s.id]}.{field}"
        if value not in where:
            problems.append(Problem(path=path, message=f"unknown step {value}"))
            return
        here, items = where[s.id]
        there, _ = where[value]
        if here != there:
            problems.append(Problem(path=path, message=f"{value} is not in the same list of steps"))
        elif [x.id for x in items].index(value) <= [x.id for x in items].index(s.id):
            problems.append(Problem(path=path, message=f"{value} does not come after {s.id}"))

    for s in steps:
        base = paths[s.id]
        target(s, "next", s.next)
        if isinstance(s, ConditionStep):
            target(s, "then", s.then)
            target(s, "else", s.else_)
            try:
                ex.compile_expression(s.if_)
            except ex.ExpressionError as e:
                problems.append(Problem(path=f"{base}.if", message=str(e)))
        templated: dict[str, Any] = {}
        if isinstance(s, AgentStep):
            templated = {"input": s.input, "attachments": s.attachments}
            if not problems or not problems[0].path.startswith("vars"):
                # Choices of wrong options are wrong because of them: said once.
                problems += _choice_problems(defn, s, base, choices)
        elif isinstance(s, ToolStep):
            templated = {"arguments": s.arguments}
            if s.approval is not None:
                a = defn.step(s.approval)
                if not isinstance(a, ApprovalStep):
                    problems.append(
                        Problem(
                            path=f"{base}.approval", message=f"{s.approval} is not an approval step"
                        )
                    )
                elif order[a.id] > order[s.id]:
                    problems.append(
                        Problem(path=f"{base}.approval", message=f"{s.approval} comes after {s.id}")
                    )
        elif isinstance(s, ApprovalStep):
            templated = {"question": s.question, "summary": s.summary, "details": s.details}
            if s.edit is not None:
                problems += _edit_problems(defn, s, base, order)
        elif isinstance(s, WaitStep):
            if (s.seconds is None) == (s.until is None):
                problems.append(
                    Problem(path=base, message="a wait has seconds or until (one of them)")
                )
            templated = {"until": s.until}
        elif isinstance(s, NotifyStep):
            templated = {"url": s.url, "body": s.body}
        for field, value in templated.items():
            for sub, msg in ex.check_template(value):
                problems.append(
                    Problem(
                        path=f"{base}.{field}{'.' if sub and not sub.startswith('[') else ''}{sub}",
                        message=msg,
                    )
                )
    for sub, msg in ex.check_template(defn.output):
        problems.append(Problem(path=f"output{'.' + sub if sub else ''}", message=msg))
    try:
        zone(defn.timezone)
    except CronError as e:
        problems.append(Problem(path="timezone", message=str(e)))
    hooks = 0
    for i, t in enumerate(defn.triggers):
        path = f"triggers[{i}]"
        if t.kind == "schedule":
            if not t.cron:
                problems.append(
                    Problem(path=f"{path}.cron", message="a schedule needs a cron expression")
                )
            else:
                try:
                    Cron.parse(t.cron)
                except CronError as e:
                    problems.append(Problem(path=f"{path}.cron", message=str(e)))
        elif t.kind == "event":
            if not t.event:
                problems.append(
                    Problem(
                        path=f"{path}.event",
                        message=f"an event trigger names one of {', '.join(EVENTS)}",
                    )
                )
        elif t.kind == "mail":
            if not t.server:
                problems.append(
                    Problem(
                        path=f"{path}.server",
                        message="a mail trigger names the MCP server of a mailbox",
                    )
                )
            if not t.folder:
                problems.append(
                    Problem(path=f"{path}.folder", message="a mail trigger names a folder to watch")
                )
            elif any(
                (x.server, x.folder) == (t.server, t.folder)
                for x in defn.triggers[:i]
                if x.kind == "mail"
            ):
                problems.append(Problem(path=path, message="this folder is watched already"))
        elif t.kind == "webhook":
            hooks += 1
            if not t.secret_env:
                problems.append(
                    Problem(
                        path=f"{path}.secret_env",
                        message="a webhook needs the environment variable of its secret",
                    )
                )
        for sub, msg in ex.check_template({
            "input": t.input,
            "subject": t.subject,
            "email": t.email,
        }):
            problems.append(Problem(path=f"{path}.{sub}", message=msg))
    if hooks > 1:
        problems.append(Problem(path="triggers", message="at most one webhook trigger"))
    return problems


def _all_paths(steps: list[Any], prefix: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for i, s in enumerate(steps):
        here = f"{prefix}[{i}]"
        out.append((s.id, here))
        if isinstance(s, ParallelStep):
            for j, b in enumerate(s.branches):
                out += _all_paths(b.steps, f"{here}.branches[{j}].steps")
    return out


def step_paths(defn: WorkflowDef) -> dict[str, str]:
    """Where each step is written (``steps[2].branches[0].steps[1]``).

    Returns:
        Step id to its path; the first of two steps with one id.
    """
    return dict(reversed(_all_paths(defn.steps, "steps")))


def _too_many_steps(raw: dict[str, Any]) -> bool:
    """Whether a definition not yet read has more steps than one may.

    Returns:
        True when it has.
    """
    count = 0
    todo: list[Any] = [raw.get("steps")]
    while todo:
        steps = todo.pop()
        if not isinstance(steps, list):
            continue
        count += len(steps)
        if count > MAX_STEPS:
            return True
        for s in steps:
            branches = s.get("branches") if isinstance(s, dict) else None
            if isinstance(branches, list):
                todo += [b.get("steps") for b in branches if isinstance(b, dict)]
    return False


def parse(raw: dict[str, Any]) -> tuple[WorkflowDef | None, list[Problem]]:
    """Parse and check a definition.

    Returns:
        The definition with its version (None when it has problems) and the problems.
    """
    if not isinstance(raw, dict):
        return None, [Problem(path="", message="a workflow is an object")]
    if _too_many_steps(raw):
        return None, [Problem(path="steps", message=f"more than {MAX_STEPS} steps")]
    try:
        defn = WorkflowDef.model_validate(raw)
    except ValidationError as e:
        return None, [
            Problem(path=_path(tuple(err.get("loc", ()))), message=str(err.get("msg", "invalid")))
            for err in e.errors()[:50]
        ]
    problems = check(defn)[:MAX_PROBLEMS]
    return (None if problems else defn.with_version()), problems


def parse_text(text: str, fmt: str = "yaml") -> tuple[WorkflowDef | None, list[Problem], Any]:
    """Parse a definition written as YAML or JSON, with the lines of its problems.

    Returns:
        The definition (None with problems), the problems, and the parsed document.
    """
    try:
        raw = json.loads(text) if fmt == "json" else yamls.load(text)
    except json.JSONDecodeError as e:
        return None, [Problem(path="", message=e.msg, line=e.lineno)], None
    except yamls.YamlError as e:
        why = e.__cause__ or e
        mark = getattr(why, "problem_mark", None)
        msg = str(getattr(why, "problem", None) or e)
        return None, [Problem(path="", message=msg, line=mark.line + 1 if mark else None)], None
    except (ValueError, RecursionError):
        return None, [Problem(path="", message="this is not valid JSON")], None
    defn, problems = parse(raw)
    if problems and fmt != "json":
        add_lines(text, problems)
    return defn, problems, raw


def add_lines(text: str, problems: list[Problem]) -> None:
    """Give each problem the line of a YAML document where its path is written."""
    try:
        top = yaml.compose(text, Loader=yaml.SafeLoader)
    except (yaml.YAMLError, RecursionError):
        return
    for p in problems:
        p.line = _line(top, p.path)


def line_of(text: str, path: str) -> int | None:
    """The line of a YAML document where a path (``steps[2].if``) is written.

    Returns:
        The line (1-based), or None when it cannot be found.
    """
    problem = Problem(path=path, message="")
    add_lines(text, [problem])
    return problem.line


def _line(node: yaml.Node | None, path: str) -> int | None:
    parts = re.findall(r"[^.\[\]]+|\[\d+\]", path)
    best = node
    for p in parts:
        if node is None:
            break
        if p.startswith("["):
            i = int(p[1:-1])
            if isinstance(node, yaml.SequenceNode) and i < len(node.value):
                node = node.value[i]
                best = node
            else:
                break
        elif isinstance(node, yaml.MappingNode):
            nxt = next((v for k, v in node.value if getattr(k, "value", None) == p), None)
            if nxt is None:
                break
            node = nxt
            best = node
        else:
            break
    return best.start_mark.line + 1 if best is not None else None


def _edit_outline(edit: Any) -> dict[str, Any] | None:
    """An approval's ``edit`` as the outline shows it (``{from, fields}``).

    Returns:
        It, or None.
    """
    if isinstance(edit, ApprovalEdit):
        return edit.model_dump(by_alias=True)
    if isinstance(edit, dict):
        return {"from": edit.get("from"), "fields": edit.get("fields")}
    return None


def outline(defn: WorkflowDef | None, raw: Any = None) -> list[dict[str, Any]]:
    """The steps as the console draws them (a vertical flow).

    From a definition or, when it has problems, from what could be read of it.

    Returns:
        ``[{id, kind, title, next, then, else, approval, branches: [{name, steps}]}]``.
    """

    def item(s: Any) -> dict[str, Any]:
        get = s.get if isinstance(s, dict) else lambda k, d=None: getattr(s, k, d)
        kind = get("kind")
        out: dict[str, Any] = {
            "id": str(get("id") or "?"),
            "kind": str(kind or "?"),
            "title": str(get("title") or ""),
        }
        detail = {
            "agent": get("agent"),
            "tool": f"{get('server')}/{get('tool')}" if kind == "tool" else None,
            "if": get("if") if isinstance(s, dict) else getattr(s, "if_", None),
            "then": get("then"),
            "else": get("else") if isinstance(s, dict) else getattr(s, "else_", None),
            "next": get("next"),
            "approval": get("approval"),
            "edit": _edit_outline(get("edit")),
            "question": get("question"),
            "seconds": get("seconds"),
            "until": get("until"),
            "url": get("url"),
        }
        out.update({k: v for k, v in detail.items() if v not in (None, "")})
        branches = get("branches")
        if isinstance(branches, list):
            out["branches"] = [
                {
                    "name": str((b.get("name") if isinstance(b, dict) else b.name) or "?"),
                    "steps": [
                        item(x)
                        for x in ((b.get("steps") if isinstance(b, dict) else b.steps) or [])
                        if isinstance(x, (dict, BaseModel))
                    ],
                }
                for b in branches
                if isinstance(b, (dict, BaseModel))
            ]
        return out

    if defn is not None:
        return [item(s) for s in defn.steps]
    steps = raw.get("steps") if isinstance(raw, dict) else None
    return [item(s) for s in steps or [] if isinstance(s, dict)]
