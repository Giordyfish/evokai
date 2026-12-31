"""The security policy: controls, their modes and their settings, per application and per agent.

Every control is ``off``, ``monitor`` (detect and record a security event, change nothing) or
``enforce`` (block, redact or mark, and record). The mode of a control is the first one set, from
the most specific scope to the least: the agent's mode for that control, the agent's ``mode``, the
application's mode for that control, the application's ``mode``, then the defaults below. The
deployment's system policy (``evokai.policies``) then raises it to its minimum for that control,
when it sets one: the effective mode is the stricter of the two. Its settings are defaults, read
before the application's.

An agent's choice wins over its application's, also when it is looser. A control that the
application or the system policy **locks** (``locked``) is the exception: the agent may only make
it stricter, and the settings the control reads (``CONTROL_SETTINGS``) stay the application's.

The defaults keep existing agents working: everything in monitor, except what cannot break an
answer and closes a real hole: secrets never leave in an answer, the tool policy (allow, deny,
forced confirmation) applies, egress allow-lists apply when one is set, and tool output, documents
and e-mails always reach the model marked as data.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from evokai.guard.words import Words

Mode = Literal["off", "monitor", "enforce"]
PolicySource = Literal["default", "system", "application", "agent"]
"""Which scope decided the effective mode of a control."""
ClassifierChoice = Literal[
    "none",
    "default",
    "bedrock_guardrails",
    "prompt_guard",
    "azure_prompt_shields",
    "model_armor",
    "mistral_moderation",
    "custom",
]
"""What ``injection.classifier`` may say (see ``evokai.guard.classifiers``)."""
Notice = Annotated[
    Literal["off", "on"], BeforeValidator(lambda v: "on" if v in ("mark", "full") else v)
]
"""What ``gateway.notice`` may say (``mark`` and ``full``, of versions before 0.23, are ``on``)."""
MODES: tuple[Mode, ...] = ("off", "monitor", "enforce")
RANK: dict[str, int] = {m: i for i, m in enumerate(MODES)}
"""off < monitor < enforce: the order a system policy's minimum compares modes in."""


@dataclass(frozen=True)
class Control:
    """A control of the security layer."""

    id: str
    label: str
    owasp: tuple[str, ...]
    """OWASP Top 10 for LLM Applications 2025 ids (LLM01..LLM10)."""
    default: Mode
    enforce: str
    """What enforce does."""


CONTROLS: tuple[Control, ...] = (
    Control(
        "input.injection",
        "Prompt injection and jailbreaks in the user's input",
        ("LLM01",),
        "monitor",
        "The turn is refused before the model sees it.",
    ),
    Control(
        "input.moderation",
        "Harmful content in the user's input (a moderation classifier)",
        ("LLM01",),
        "off",
        "The turn is refused before the model sees it.",
    ),
    Control(
        "input.encoding",
        "Hidden text: zero-width characters, homoglyphs, encoded blobs",
        ("LLM01",),
        "monitor",
        "Invisible characters are removed from the input.",
    ),
    Control(
        "input.size", "Input size", ("LLM10",), "monitor", "Inputs over the limit are refused."
    ),
    Control(
        "input.secrets",
        "Secrets and credentials in the user's input",
        ("LLM02",),
        "monitor",
        "The turn is refused before the model sees it.",
    ),
    Control(
        "input.unread",
        "Requests and files the checks cannot read (AI tools only)",
        ("LLM02",),
        "monitor",
        "The request is not sent.",
    ),
    Control(
        "untrusted.spotlight",
        "Tool output, documents and e-mails marked as data",
        ("LLM01",),
        "enforce",
        "Untrusted content reaches the model between data markers it is told never to obey.",
    ),
    Control(
        "untrusted.injection",
        "Instructions hidden in tool output, documents and e-mails",
        ("LLM01",),
        "monitor",
        "Instruction-like lines are removed from the content before the model sees it.",
    ),
    Control(
        "pii.model",
        "Personal data sent to the model",
        ("LLM02",),
        "monitor",
        "Identifiers are tokenised (tools still get the real value) or masked.",
    ),
    Control(
        "pii.history",
        "Personal data stored in conversations",
        ("LLM02",),
        "monitor",
        "Identifiers are masked in what is stored.",
    ),
    Control(
        "pii.logs",
        "Personal data in logs",
        ("LLM02",),
        "enforce",
        "Identifiers are masked in every log line.",
    ),
    Control(
        "pii.browser",
        "Personal data in answers to the browser",
        ("LLM02",),
        "monitor",
        "Identifiers are masked in the answer.",
    ),
    Control(
        "output.secrets",
        "Secrets and credentials in answers",
        ("LLM02",),
        "enforce",
        "Secrets are replaced with [SECRET] before they leave.",
    ),
    Control(
        "output.system_prompt",
        "System prompt leakage",
        ("LLM07",),
        "monitor",
        "The answer stops and is replaced by a refusal.",
    ),
    Control(
        "output.links",
        "Links and images outside the allowed targets",
        ("LLM05", "LLM02"),
        "monitor",
        "Links to other targets keep their text and lose the address; such images are dropped.",
    ),
    Control(
        "scope",
        "Topics outside the agent's scope",
        ("LLM09", "LLM10"),
        "monitor",
        "Requests on a denied topic get the agent's refusal without a model call.",
    ),
    Control(
        "memory.write",
        "What agents remember about a user",
        ("LLM04",),
        "monitor",
        "Memories with instructions, secrets or identifiers are not stored.",
    ),
    Control(
        "tools.policy",
        "Tool allow and deny lists, forced confirmation",
        ("LLM06",),
        "enforce",
        "Denied tools are not offered and their calls are refused.",
    ),
    Control(
        "tools.args",
        "Tool arguments against the tool's schema",
        ("LLM05", "LLM06"),
        "monitor",
        "Invalid calls are returned to the model as errors, never run.",
    ),
    Control(
        "tools.changes",
        "New and changed tools of MCP servers",
        ("LLM03", "LLM01"),
        "off",
        "New and changed tools are not offered until somebody approves them.",
    ),
    Control(
        "tools.rate",
        "Calls per tool per user per minute",
        ("LLM06", "LLM10"),
        "monitor",
        "Calls over the rate are refused.",
    ),
    Control(
        "tools.egress",
        "Addresses a tool may reach (when an allow-list is set)",
        ("LLM06", "LLM02"),
        "enforce",
        "Calls with an address outside the allow-list are refused.",
    ),
    Control(
        "tools.loop",
        "The same tool call repeated in a turn",
        ("LLM10", "LLM06"),
        "monitor",
        "The repeated call is refused.",
    ),
    Control(
        "turn.budget",
        "Tool calls and tokens per turn",
        ("LLM10",),
        "monitor",
        "The turn ends when a budget is spent.",
    ),
    Control(
        "abuse.rate",
        "Requests per user per minute",
        ("LLM10",),
        "monitor",
        "Requests over the rate get 429.",
    ),
    Control(
        "abuse.concurrency",
        "Simultaneous turns per user",
        ("LLM10",),
        "monitor",
        "Requests over the limit get 429.",
    ),
    Control(
        "abuse.length",
        "Turns per conversation",
        ("LLM10",),
        "monitor",
        "Longer conversations get 429; the user starts a new one.",
    ),
)
AI_TOOLS_ONLY = frozenset({"input.unread"})
"""Controls of people's AI tools: an application reads what it receives whole, but for pictures
(``pii.model.pictures``), whose reading may fail."""
BY_NAME = frozenset({"tools.changes"})
"""Controls that only their own mode turns on, never a policy's ``mode``: enforced, they hold back
what works today until a person has decided."""
CONTROL_IDS = frozenset(c.id for c in CONTROLS)
DEFAULT_MODES: dict[str, Mode] = {c.id: c.default for c in CONTROLS}
EVERY_CONTROL = "*"
"""In ``locked``: every control."""

CONTROL_SETTINGS: dict[str, tuple[str, ...]] = {
    # ``untrusted.input: untrusted`` replaces the checks of a person's message with those of
    # untrusted content, so the locks of those checks hold it too.
    "input.injection": ("injection", "untrusted"),
    "input.moderation": ("moderation", "untrusted"),
    "input.encoding": (),
    "input.size": ("input",),
    "input.secrets": (),
    "input.unread": (),
    "untrusted.spotlight": ("untrusted",),
    "untrusted.injection": ("untrusted", "injection"),
    # The personal data settings are shared: one locked control holds them all.
    "pii.model": ("pii",),
    "pii.history": ("pii",),
    "pii.logs": ("pii",),
    "pii.browser": ("pii",),
    "output.secrets": (),
    "output.system_prompt": (),
    "output.links": ("links",),
    "scope": ("scope", "untrusted"),
    "memory.write": ("pii",),
    "tools.policy": ("tools.allow", "tools.deny", "tools.confirm", "tools.commands"),
    "tools.args": (),
    "tools.changes": (),
    "tools.rate": ("tools.rate_per_minute",),
    "tools.egress": ("tools.egress_allow", "tools.egress_tools"),
    "tools.loop": ("tools.loop_threshold",),
    "turn.budget": ("tools.max_calls_per_turn", "tools.max_tokens_per_turn"),
    "abuse.rate": ("abuse.requests_per_minute", "abuse.runs_per_minute"),
    "abuse.concurrency": ("abuse.concurrent_turns",),
    "abuse.length": ("abuse.max_turns_per_conversation",),
}
"""The settings each control reads (a group, or one setting of a group): what its lock holds."""


class InjectionSettings(BaseModel):
    """Prompt-injection heuristics."""

    model_config = ConfigDict(extra="forbid")
    threshold: int | None = Field(default=None, ge=1, le=20)
    """Score that flags a text (one strong rule is 3)."""
    classifier: ClassifierChoice | None = None
    """Also ask a classifier model: ``none``, ``bedrock_guardrails`` (Amazon Bedrock Guardrails),
    ``prompt_guard`` (Llama Prompt Guard 2 on the service's CPU), ``custom``
    (``EVOKAI_GUARD_CLASSIFIER``) or ``default`` (the deployment's choice). ``true`` and ``false``
    are still read, as ``default`` and ``none``. A score of 0.8 or more counts as a strong rule."""
    classifier_max_chars: int | None = Field(default=None, ge=0, le=1_000_000)
    """Characters a turn or a run may send to the classifier, the person's message and untrusted
    content together (Bedrock bills per 1,000 characters); what is over is not classified."""
    classifier_on_error: Literal["open", "closed"] | None = None
    """What a text the classifier could not check counts as (a timeout, a 429, a 5xx, an
    authentication failure, a classifier that is not configured or that the data protection
    profile excludes): ``open`` (the default) lets the rules alone decide, ``closed`` counts it as
    an attack, so ``enforce`` blocks the message (or withholds the untrusted content) and
    ``monitor`` records it. Either way ``classifier_unavailable`` is recorded. Text over
    ``classifier_max_chars`` is not an error."""

    @field_validator("classifier", mode="before")
    @classmethod
    def _old_boolean(cls, v: Any) -> Any:
        # The policy used to say classifier: true/false.
        if v is True:
            return "default"
        if v is False:
            return "none"
        return v


class ModerationSettings(BaseModel):
    """Harmful content in the person's message (control ``input.moderation``).

    Moderation is not prompt injection detection: it judges hate, violence, sexual content,
    self-harm and the like, while an injection is usually polite text.
    """

    model_config = ConfigDict(extra="forbid")
    classifier: (
        Literal[
            "none",
            "azure_content_safety",
            "openai_moderation",
            "mistral_moderation",
            "model_armor",
            "llama_guard",
        ]
        | None
    ) = None
    """The moderation classifier (``evokai.guard.classifiers.http``), or ``none``."""
    threshold: float | None = Field(default=None, ge=0.05, le=1)
    """The score that flags a message (default 0.8)."""


class InputSettings(BaseModel):
    """Input limits."""

    model_config = ConfigDict(extra="forbid")
    max_chars: int | None = Field(default=None, ge=1, le=1_000_000)
    """Longest user message (browser turns)."""
    max_run_chars: int | None = Field(default=None, ge=1, le=5_000_000)
    """Longest input of a server run, attachments included."""


class UntrustedSettings(BaseModel):
    """Untrusted content."""

    model_config = ConfigDict(extra="forbid")
    input: Literal["auto", "trusted", "untrusted"] | None = None
    """Whether the user's own input is data: ``auto`` treats server-run inputs (e-mails, tickets)
    as data and a person's chat messages as instructions."""


class ModelPiiSettings(BaseModel):
    """How much personal data ``pii.model`` hides from the model provider.

    Only what goes to the model changes: what a person reads (``pii.browser``), what is stored
    (``pii.history``) and what is logged keep the identifiers of ``pii.types``.
    """

    model_config = ConfigDict(extra="forbid")
    level: Literal["basic", "light", "strong"] | None = None
    """``basic`` (the default): the identifiers with a checkable format (``pii.types``).
    ``light``: also names, addresses, birth dates, documents and codes, by rules and by
    ``fields``. ``strong``: also the local model of the deployment (``EVOKAI_PII_MODEL``) on free
    text."""
    types: list[str] | None = None
    """Which types a level adds (default: every one but ``place``, ``attribute`` and
    ``organization``, looked for only when named here)."""
    fields: dict[str, str] | None = None
    """Fields of tool results and arguments whose values are always hidden: a field name, or a
    pattern (``*_name``), optionally of one tool (``crm_*:name``), to its type; ``none`` leaves
    a field as written. The application's and the agent's are added together."""
    keep: list[str] | None = None
    """Words a level never hides (a company, a product, an authority), unless they are the value
    of a field in ``fields``. Capitals do not count."""
    on_error: Literal["open", "closed"] | None = None
    """When the local model cannot read a text (missing, failed, out of time): ``open`` (the
    default) sends it with the rules and the fields applied, ``closed`` withholds it."""
    pictures: bool | None = None
    """Read the text of pictures with the deployment's networks (``EVOKAI_OCR_MODEL``) and paint
    over what ``pii.model`` and ``input.secrets`` find there (default: no). A picture that could
    not be read follows ``input.unread``."""

    @field_validator("types")
    @classmethod
    def _types(cls, v: list[str] | None) -> list[str] | None:
        from evokai.guard.extras import EXTRA_TYPES

        if v is not None and (bad := [t for t in v if t not in EXTRA_TYPES]):
            raise ValueError(f"unknown personal data types: {bad} (one of {list(EXTRA_TYPES)})")
        return v

    @field_validator("fields")
    @classmethod
    def _fields(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        from evokai.guard.extras import EXTRA_TYPES, NONE, field_key
        from evokai.guard.identifiers import NAME
        from evokai.guard.pii import PII_TYPES

        for name, kind in (v or {}).items():
            if not field_key(name.rpartition(":")[2]).strip("*?_"):
                raise ValueError(f"fields: {name!r} is not a field name")
            if kind not in (*EXTRA_TYPES, *PII_TYPES, NONE) and not NAME.fullmatch(kind):
                raise ValueError(f"fields: {name}: unknown personal data type {kind!r}")
        return v


class PiiSettings(BaseModel):
    """Personal data."""

    model_config = ConfigDict(extra="forbid")
    types: list[str] | None = None
    """Which identifiers (default all): codice_fiscale, partita_iva, iban, email, phone,
    card, and the names of the application's own identifiers (``application.identifiers``)."""
    allow: list[str] | None = None
    """Types left as written by every personal data control of the application's turns and
    runs (codes its people work with): their values are still recognised, so no other type is
    looked for in their text (a meter code is not masked as a phone number), and they win over
    ``types``. Log lines are masked of every type regardless."""
    model_action: Literal["tokenize", "mask"] | None = None
    """What ``pii.model: enforce`` does: reversible tokens (tools get the real value) or masks."""
    model: ModelPiiSettings | None = None
    """How much ``pii.model`` hides (default: only ``types``)."""

    @field_validator("types", "allow")
    @classmethod
    def _types(cls, v: list[str] | None) -> list[str] | None:
        from evokai.guard.identifiers import NAME
        from evokai.guard.pii import PII_TYPES

        # A declared identifier's name is checked against the application's declarations where
        # they are known (the config file, the console); here only its shape.
        if v is not None and (
            bad := [t for t in v if t not in PII_TYPES and not NAME.fullmatch(t)]
        ):
            raise ValueError(f"unknown personal data types: {bad}")
        return v


class LinkSettings(BaseModel):
    """Links in answers."""

    model_config = ConfigDict(extra="forbid")
    allow: list[str] | None = None
    """Domains links may point to (subdomains included), besides relative paths and the
    application's own origins."""


class ScopeSettings(BaseModel):
    """What the agent talks about."""

    model_config = ConfigDict(extra="forbid")
    topics: list[str] | None = None
    """Topics the agent covers (added to its prompt)."""
    deny: list[str] | None = None
    """Words or regular expressions of topics it must refuse."""
    refusal: str | None = Field(default=None, max_length=500)
    """What it answers on a denied topic."""


class ToolSettings(BaseModel):
    """The tool policy."""

    model_config = ConfigDict(extra="forbid")
    allow: list[str] | None = None
    """Tool names or globs that may be used (default all)."""
    deny: list[str] | None = None
    """Tool names or globs that may never be used (wins over allow)."""
    confirm: list[str] | None = None
    """Tools that always need the user's confirmation, whatever their annotations say."""
    rate_per_minute: dict[str, int] | None = None
    """Tool glob → calls per user per minute (``"*"`` for every tool)."""
    egress_allow: list[str] | None = None
    """Domains a tool argument that is an address may point to (none set: no check)."""
    egress_tools: list[str] | None = None
    """Which tools the egress check looks at (default every tool)."""
    commands: list[str] | None = Field(default=None, max_length=200)
    """Commands and files a coding tool on a gateway may not run or touch (``git push --force*``,
    ``*.env``: ``evokai.gateway.commands``). Only gateways read it."""
    max_calls_per_turn: int | None = Field(default=None, ge=1, le=100)
    max_tokens_per_turn: int | None = Field(default=None, ge=100)
    """Input plus output tokens of every model call in a turn or a run."""
    loop_threshold: int | None = Field(default=None, ge=2, le=20)
    """The same call (tool and arguments) this many times in a turn is a loop."""


class AbuseSettings(BaseModel):
    """Per-user limits."""

    model_config = ConfigDict(extra="forbid")
    requests_per_minute: int | None = Field(default=None, ge=1)
    """Browser turns per user per minute."""
    runs_per_minute: int | None = Field(default=None, ge=1)
    """Server runs per subject per minute."""
    concurrent_turns: int | None = Field(default=None, ge=1)
    max_turns_per_conversation: int | None = Field(default=None, ge=1)


class SupervisorSettings(BaseModel):
    """A model asked about the actions of a coding tool (``evokai.gateway.supervisor``)."""

    model_config = ConfigDict(extra="forbid")
    mode: Mode | None = None
    """``off`` (the default); ``monitor`` records what it would stop; ``enforce`` stops it."""
    rules: str | None = Field(default=None, max_length=4000)
    """What to stop, in plain words. Empty: what deletes, publishes, sends data out or uses
    credentials when the person did not ask for it."""
    when: Literal["risky", "every"] | None = None
    """Which actions it is asked about (default ``risky``)."""
    model: str | None = Field(default=None, max_length=200)
    """``provider:model``."""


class GatewaySettings(BaseModel):
    """What a gateway does with the findings of ``input.secrets`` and ``pii.model`` in enforce.

    Only gateways read it (``evokai.gateway``); an application's policy may carry it to no effect.
    """

    model_config = ConfigDict(extra="forbid")
    action: Literal["refuse", "mask"] | None = None
    """``refuse`` the request (the default), or ``mask``: the request goes on with each value
    replaced by a placeholder that is stable for the person, and the real values are put back in
    the answer (``evokai.gateway.masking``)."""
    notice: Notice | None = None
    """Whether an answer opens with what was hidden or reported in the person's message, once for
    each message (``evokai.gateway.marks``). Not set: ``on``."""
    locks: Notice | None = None
    """Whether a lock goes before each value put back in the text of a chat's or Codex's answer,
    never in code (with ``notice`` on). Not set: ``on``."""
    instructions: str | None = Field(default=None, max_length=8000)
    """What the model is told in every conversation of a coding tool, after the tool's own
    instructions (``evokai.gateway.instructions``)."""
    supervisor: SupervisorSettings | None = None


class SecurityPolicy(BaseModel):
    """A security policy of an application or of an agent (every field optional: unset inherits)."""

    model_config = ConfigDict(extra="forbid")
    mode: Mode | None = None
    """The mode of every control not set in ``modes`` (but those of ``BY_NAME``)."""
    modes: dict[str, Mode] | None = None
    """Control id → mode."""
    locked: list[str] | None = None
    """Controls (``"*"`` for every one) that agents may only make stricter, their settings
    included (``CONTROL_SETTINGS``). Read from the application's policy and the system policy, which
    add up; it has no effect in an agent's own policy."""
    injection: InjectionSettings | None = None
    moderation: ModerationSettings | None = None
    input: InputSettings | None = None
    untrusted: UntrustedSettings | None = None
    pii: PiiSettings | None = None
    links: LinkSettings | None = None
    scope: ScopeSettings | None = None
    tools: ToolSettings | None = None
    abuse: AbuseSettings | None = None
    gateway: GatewaySettings | None = None

    @field_validator("mode", mode="before")
    @classmethod
    def _bare_off(cls, v: Any) -> Any:
        # YAML reads a bare off as false (and on as true).
        return "off" if v is False else v

    @field_validator("modes", mode="before")
    @classmethod
    def _modes(cls, v: Any) -> Any:
        if isinstance(v, dict):
            v = {k: ("off" if x is False else x) for k, x in v.items()}
            if bad := [k for k in v if k not in CONTROL_IDS]:
                raise ValueError(f"unknown security controls: {bad}")
        return v

    @field_validator("locked")
    @classmethod
    def _locked(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        if bad := [k for k in v if k != EVERY_CONTROL and k not in CONTROL_IDS]:
            raise ValueError(f"unknown security controls: {bad}")
        return list(dict.fromkeys(v))

    def stored(self) -> dict[str, Any] | None:
        """The policy as stored (unset fields left out).

        Returns:
            A JSON-able dict, or None when nothing is set.
        """
        out = self.model_dump(mode="json", exclude_none=True)
        return out or None


DEFAULT_SETTINGS = SecurityPolicy(
    injection=InjectionSettings(
        threshold=3, classifier="none", classifier_max_chars=24_000, classifier_on_error="open"
    ),
    moderation=ModerationSettings(classifier="none", threshold=0.8),
    input=InputSettings(max_chars=8_000, max_run_chars=400_000),
    untrusted=UntrustedSettings(input="auto"),
    pii=PiiSettings(types=None, allow=[], model_action="tokenize"),
    links=LinkSettings(allow=[]),
    scope=ScopeSettings(topics=[], deny=[], refusal=None),
    tools=ToolSettings(
        allow=None,
        deny=[],
        confirm=[],
        rate_per_minute={"*": 30},
        egress_allow=None,
        egress_tools=["*"],
        max_calls_per_turn=None,
        max_tokens_per_turn=None,
        loop_threshold=3,
    ),
    abuse=AbuseSettings(
        requests_per_minute=30,
        runs_per_minute=120,
        concurrent_turns=3,
        max_turns_per_conversation=200,
    ),
    gateway=GatewaySettings(action="refuse"),
)
"""The settings every policy starts from."""


def parse(raw: dict[str, Any] | SecurityPolicy | None) -> SecurityPolicy:
    """A stored or written policy.

    Returns:
        The policy (empty when none).
    """
    if isinstance(raw, SecurityPolicy):
        return raw
    return SecurityPolicy.model_validate(raw or {})


def merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    """Settings with others over them, group by group.

    Returns:
        A new dictionary.
    """
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "rate_per_minute":
            out[k] = merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass(frozen=True)
class Effective:
    """The policy that applies to one agent of one application."""

    settings: SecurityPolicy
    modes: dict[str, Mode]
    floors: dict[str, Mode] = field(default_factory=dict)
    """The system policy's minimum per control (only the controls it raises above ``off``)."""
    sources: dict[str, PolicySource] = field(default_factory=dict)
    """Which scope decided the mode of each control."""
    locked: tuple[str, ...] = ()
    """The locked controls, ``"*"`` expanded, in the catalogue's order."""
    ignored: tuple[str, ...] = ()
    """What the agent's own policy sets to no effect, or not in full: controls it asks to be
    looser than a lock or a system minimum allows, and settings (``settings.pii.allow``) a lock
    holds."""
    words: Words | None = None
    """The words of the person whose computer this is (Evokai Desktop)."""

    def mode(self, control: str) -> Mode:
        """The mode of a control.

        Returns:
            off, monitor or enforce.
        """
        return self.modes.get(control, "off")

    def on(self, control: str) -> bool:
        """Whether a control does anything (monitor or enforce).

        Returns:
            True unless off.
        """
        return self.mode(control) != "off"

    def enforced(self, control: str) -> bool:
        """Whether a control blocks or changes things.

        Returns:
            True in enforce mode.
        """
        return self.mode(control) == "enforce"

    def view(self) -> dict[str, Any]:
        """The effective policy, for the console.

        Returns:
            modes, settings, floors, sources and locked.
        """
        settings = self.settings.model_dump(mode="json", exclude={"mode", "modes", "locked"})
        return {
            "modes": dict(self.modes),
            "settings": settings,
            "floors": dict(self.floors),
            "sources": dict(self.sources),
            "locked": list(self.locked),
        }


def floors(system: dict[str, Any] | SecurityPolicy | None) -> dict[str, Mode]:
    """The minimum mode a system policy sets for each control.

    The system policy's mode for a control, else its ``mode``; ``off`` is no minimum.

    Returns:
        Control id to its minimum (only controls with one).
    """
    s = parse(system)
    out: dict[str, Mode] = {}
    for c in CONTROLS:
        m = _asked(s, c.id)
        if m and m != "off":
            out[c.id] = m
    return out


def locks(*policies: SecurityPolicy) -> tuple[str, ...]:
    """The controls locked by any of some policies, ``"*"`` expanded.

    Returns:
        Control ids, in the catalogue's order.
    """
    named = {k for p in policies for k in p.locked or ()}
    return tuple(c.id for c in CONTROLS if EVERY_CONTROL in named or c.id in named)


def _covers_name(theirs: str, ours: str) -> bool:
    """Whether every tool an agent's glob matches is matched by the application's.

    Returns:
        True when it surely is (an application's glob with more than ``*`` covers only itself).
    """
    if theirs == ours:
        return True
    return not re.search(r"[?\[]", ours) and "[" not in theirs and fnmatch.fnmatchcase(theirs, ours)


def _covers_domain(theirs: str, ours: str) -> bool:
    theirs, ours = theirs.lower(), ours.lower()
    return theirs == ours or theirs.endswith("." + ours)


def _joined(ours: Any, theirs: Any) -> Any:
    return list(dict.fromkeys([*(ours or []), *theirs]))


def _lowest(ours: Any, theirs: Any) -> Any:
    return theirs if ours is None else min(ours, theirs)


def _within(covers: Callable[[str, str], bool]) -> Callable[[Any, Any], Any]:
    def narrow(ours: Any, theirs: Any) -> Any:
        if ours is None:
            return theirs
        return [t for t in theirs if any(covers(t, o) for o in ours)]

    return narrow


_TIGHTEN: dict[str, Callable[[Any, Any], Any]] = {
    # Deny and confirm lists add up.
    "tools.deny": _joined,
    "tools.commands": _joined,
    "tools.confirm": _joined,
    "scope.deny": _joined,
    # An allow list may only get narrower.
    "tools.allow": _within(_covers_name),
    "tools.egress_allow": _within(_covers_domain),
    "links.allow": _within(_covers_domain),
    # A limit or a threshold may only get lower.
    "injection.threshold": _lowest,
    "moderation.threshold": _lowest,
    "input.max_chars": _lowest,
    "input.max_run_chars": _lowest,
    "tools.loop_threshold": _lowest,
    "tools.max_calls_per_turn": _lowest,
    "tools.max_tokens_per_turn": _lowest,
    "abuse.requests_per_minute": _lowest,
    "abuse.runs_per_minute": _lowest,
    "abuse.concurrent_turns": _lowest,
    "abuse.max_turns_per_conversation": _lowest,
}
"""How an agent's value of a locked setting is still read, when it can only tighten: (the
application's value, the agent's) to the value that applies. Any other locked setting stays the
application's."""


def _held(
    ours: dict[str, Any], theirs: dict[str, Any], locked: tuple[str, ...]
) -> tuple[dict[str, Any], list[str]]:
    """An agent's settings without what the locks hold.

    Args:
        ours: The settings the agent inherits.
        theirs: The agent's own settings.
        locked: The locked controls.

    Returns:
        The settings that apply over the inherited ones, and the paths that do not count (in full).
    """
    held = {path for c in locked for path in CONTROL_SETTINGS[c]}
    if not held:
        return theirs, []
    out: dict[str, Any] = {}
    ignored: list[str] = []
    for group, values in theirs.items():
        kept: dict[str, Any] = {}
        inherited = ours.get(group) or {}
        for key, value in values.items():
            path = f"{group}.{key}"
            if group not in held and path not in held:
                kept[key] = value
                continue
            before = inherited.get(key)
            tighten = _TIGHTEN.get(path)
            applied = tighten(before, value) if tighten else before
            if tighten:
                kept[key] = applied
            loses = tighten is not _joined and applied != value
            if loses:
                ignored.append(f"settings.{path}")
        if kept:
            out[group] = kept
    return out, ignored


def settings_above(system: dict[str, Any] | SecurityPolicy | None = None) -> dict[str, Any]:
    """The settings an application has without its own, and who gives each.

    Returns:
        settings (the defaults under the system policy's), and sources: ``system`` for each path
        (``tools.deny``) the system policy sets; every other one is Evokai's default.
    """
    not_settings = {"mode", "modes", "locked"}
    given = parse(system).model_dump(exclude_none=True, exclude=not_settings)
    merged = merge(DEFAULT_SETTINGS.model_dump(exclude_none=True), given)
    settings = SecurityPolicy.model_validate(merged).model_dump(mode="json", exclude=not_settings)
    sources = {f"{group}.{key}": "system" for group, values in given.items() for key in values}
    return {"settings": settings, "sources": sources}


def _asked(policy: SecurityPolicy, control: str) -> Mode | None:
    named = (policy.modes or {}).get(control)
    return named or (None if control in BY_NAME else policy.mode)


def resolve(
    app: dict[str, Any] | SecurityPolicy | None,
    agent: dict[str, Any] | SecurityPolicy | None = None,
    *,
    disabled: bool = False,
    system: dict[str, Any] | SecurityPolicy | None = None,
) -> Effective:
    """The effective policy of an agent: defaults, then the application's, then the agent's.

    Args:
        app: The application's policy.
        agent: The agent's policy.
        disabled: The deployment's kill switch (``EVOKAI_GUARD_ENABLED=false``): every control off.
        system: The deployment's system policy: its modes are minimums (the stricter mode wins),
            its settings are defaults under the application's.

    Returns:
        The effective policy.
    """
    a, g, sp = parse(app), parse(agent), parse(system)
    not_settings = {"mode", "modes", "locked"}
    base = merge(
        DEFAULT_SETTINGS.model_dump(exclude_none=True),
        sp.model_dump(exclude_none=True, exclude=not_settings),
    )
    inherited = merge(base, a.model_dump(exclude_none=True, exclude=not_settings))
    locked = locks(sp, a)
    own, held = _held(inherited, g.model_dump(exclude_none=True, exclude=not_settings), locked)
    settings = SecurityPolicy.model_validate(merge(inherited, own))
    low = {} if disabled else floors(sp)
    modes: dict[str, Mode] = {}
    sources: dict[str, PolicySource] = {}
    ignored: list[str] = ["settings.locked"] if g.locked else []
    for c in CONTROLS:
        if disabled:
            modes[c.id], sources[c.id] = "off", "default"
            continue
        mode: Mode = c.default
        source: PolicySource = "default"
        if chosen := _asked(a, c.id):
            mode, source = chosen, "application"
        asked = _asked(g, c.id)
        if asked and (c.id not in locked or RANK[asked] >= RANK[mode]):
            mode, source = asked, "agent"
        floor = low.get(c.id)
        if floor and RANK[floor] > RANK[mode]:
            mode, source = floor, "system"
        modes[c.id], sources[c.id] = mode, source
        if asked and RANK[asked] < RANK[mode]:
            ignored.append(c.id)
    return Effective(settings, modes, low, sources, locked, (*ignored, *held))


def catalogue(*, ai_tools: bool = True) -> list[dict[str, Any]]:
    """The controls, for the console and the docs.

    Args:
        ai_tools: False for an application and its agents: without the controls that only act on
            people's AI tools (``AI_TOOLS_ONLY``).

    Returns:
        id, label, owasp, default, enforce of each control.
    """
    return [
        {
            "id": c.id,
            "label": c.label,
            "owasp": list(c.owasp),
            "default": c.default,
            "enforce": c.enforce,
        }
        for c in CONTROLS
        if ai_tools or c.id not in AI_TOOLS_ONLY
    ]
