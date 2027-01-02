"""Agent definitions: prompt, models, MCP servers, skills, client tools and voice.

They belong to an application and are versioned: the version is a hash of the definition, and a
conversation pins the version it started with.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from evokai.audio.speech.markup import MarkupDef
from evokai.audio.speech.waiting import WaitPhrasesDef
from evokai.core import linear, schemas
from evokai.guard.ask import AskRule
from evokai.guard.ask import stored as ask_stored
from evokai.llm.caching import PromptCache
from evokai.llm.catalog import AzureApi
from evokai.llm.policy import check_agent_settings
from evokai.tools.components.catalog import COMPONENTS

MAX_PATH = 2_000
"""Longest path of a page of the application an agent opens (browsers stop near there too)."""


class NavigateDef(BaseModel):
    """The client navigation tool."""

    enabled: bool = True
    description: str = "Take the user to a page of the application."
    path_pattern: str = r"^/[A-Za-z0-9/_?=&.-]*$"
    """Only paths that match are sent to the client; anything else is refused."""

    def allows(self, path: str) -> bool:
        """Whether a path may be sent to the client.

        Returns:
            True when it matches; False also when it is too long or the pattern cannot be run.
        """
        if len(path) > MAX_PATH:
            return False
        try:
            return linear.compiled(self.path_pattern).match(path)
        except linear.PatternError:
            return False


CLIENT_TOOL_NAME = r"^[a-z][a-z0-9_]{1,47}$"
"""The name of a custom client tool (the model sees it as ``client_<name>``)."""
RESERVED_CLIENT_TOOLS = frozenset({"navigate", "chart", "diagram", "ask", "confirm", "memory"})
"""Names of the built-in client tools and grant items, refused for a custom tool (``session``
too: it is the grant of session-declared tools)."""
MAX_CLIENT_TOOL_SCHEMA = 16_384
"""Bytes of a custom client tool's parameters schema (as compact JSON)."""


def _check_parameters(v: dict[str, Any]) -> dict[str, Any]:
    if v.get("type") != "object":
        raise ValueError("parameters: the schema is an object (type: object), as tools take")
    if len(json.dumps(v, separators=(",", ":"))) > MAX_CLIENT_TOOL_SCHEMA:
        raise ValueError("parameters: the schema is larger than 16 KB")
    try:
        schemas.check(v)
    except schemas.SchemaError as e:
        raise ValueError(f"parameters: not a valid JSON Schema ({clip_message(e)})") from e
    return v


class ClientToolDef(BaseModel):
    """A custom client tool: the client application runs it (``client_tool`` event)."""

    name: str = Field(pattern=CLIENT_TOOL_NAME)
    description: str = Field(min_length=1, max_length=1_000)
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    """The JSON Schema of the arguments (checked as a schema, at most 16 KB)."""
    wait: bool = False
    """False: Evokai sends the event and answers ``ok`` to the model at once. True: the turn waits
    for the client's result (``POST /v1/session/tool-results``), up to the timeout."""

    @field_validator("name")
    @classmethod
    def _not_reserved(cls, v: str) -> str:
        if v in RESERVED_CLIENT_TOOLS or v == "session":
            raise ValueError(f"{v} is reserved for a built-in client tool or grant")
        return v

    @field_validator("parameters")
    @classmethod
    def _schema(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _check_parameters(v)


def clip_message(e: Exception) -> str:
    """The first line of an error, short.

    Returns:
        At most 200 characters.
    """
    return str(getattr(e, "message", e)).splitlines()[0][:200]


BUILTIN_KINDS = (
    "web_search",
    "web_fetch",
    "code_execution",
    "image_generation",
    "file_search",
    "mcp_server",
    "memory",
)


class BuiltinToolDef(BaseModel):
    """A provider built-in tool (``evokai.engine.builtin_tools``)."""

    kind: Literal[
        "web_search",
        "web_fetch",
        "code_execution",
        "image_generation",
        "file_search",
        "mcp_server",
        "memory",
    ]
    config: dict[str, Any] = Field(default_factory=dict)
    """pydantic-ai's settings of the tool (``max_uses``, ``file_store_ids``...); never a secret."""

    @model_validator(mode="after")
    def _valid(self) -> BuiltinToolDef:
        from evokai.engine.builtin_tools import build

        build(self.kind, self.config)
        return self


class ComponentDef(BaseModel):
    """An interface component of the application's own: its page draws it (``toolRenderers``)."""

    name: str = Field(pattern=CLIENT_TOOL_NAME)
    description: str = Field(min_length=1, max_length=1_000)
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    """The JSON Schema of its data (checked as a schema, at most 16 KB)."""

    @field_validator("name")
    @classmethod
    def _own(cls, v: str) -> str:
        if v in COMPONENTS or v == "text":
            raise ValueError(f"{v} is a component Evokai has: replace how it is drawn instead")
        return v

    @field_validator("parameters")
    @classmethod
    def _schema(cls, v: dict[str, Any]) -> dict[str, Any]:
        return _check_parameters(v)


class FollowUpsDef(BaseModel):
    """Suggestions after an answer (``evokai.sessions.follow_ups``)."""

    enabled: bool = False
    model: str | None = Field(default=None, max_length=200)
    """The model that writes them, a small one for instance; the agent's own when empty."""


ComponentGroup = Literal[
    "structure",
    "data",
    "forms",
    "media",
    "numbers",
    "comparisons",
    "time",
    "business",
    "people",
]
"""The groups of ``evokai.tools.components``."""
OpenGroup = Literal[
    "structure",
    "data",
    "forms",
    "media",
    "numbers",
    "comparisons",
    "time",
    "business",
    "people",
    "app",
]
"""The same, with the application's own components."""


class ComponentsDef(BaseModel):
    """Interface components in answers (``evokai.tools.components``)."""

    enabled: bool = False
    groups: list[ComponentGroup] = Field(default_factory=lambda: list(get_args(ComponentGroup)))
    """The groups the agent may open."""
    open: list[OpenGroup] = Field(default_factory=list)
    """The groups always open: their description is in the agent's instructions, so it costs its
    tokens in every request and saves opening them. ``app`` is the application's own."""
    custom: list[ComponentDef] = Field(default_factory=list, max_length=32)
    """Components of the application's own, in the group ``app``."""

    @field_validator("groups", "open")
    @classmethod
    def _once(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))

    @field_validator("custom")
    @classmethod
    def _unique(cls, v: list[ComponentDef]) -> list[ComponentDef]:
        names = [t.name for t in v]
        if len(names) != len(set(names)):
            raise ValueError("a component is declared twice")
        return v


class ClientToolsDef(BaseModel):
    """Which client tools the agent has."""

    navigate: NavigateDef = Field(default_factory=NavigateDef)
    chart: bool = True
    chart_from_tools: bool = False
    """Every value of a chart must be a number a tool returned in the same turn (rounding
    allowed): a chart the model wrote from memory is refused and it reads the data again."""
    diagram: bool = True
    ask: bool = True
    memory: bool = True
    end_turn_after_ui: bool = False
    """A model step that wrote its answer and called only ``ui_navigate``, ``ui_chart``,
    ``ui_diagram`` or ``ui_show`` ends the turn once they are shown, without one more model
    call (about a second less). Off by default: that call is where a model comments on the chart it
    drew, and with this on a model that would have done so does not."""
    components: ComponentsDef = Field(default_factory=ComponentsDef)
    """Interface components in answers (``docs/components.md``), off by default."""
    forms: bool = False
    """The agent may fill in the form open on the page, field by field, while the person sees and
    corrects it (``docs/client-tools.md``); it never submits it."""
    custom: list[ClientToolDef] = Field(default_factory=list, max_length=32)
    """Client tools of the application's own (``docs/client-tools.md``)."""

    @field_validator("custom")
    @classmethod
    def _unique(cls, v: list[ClientToolDef]) -> list[ClientToolDef]:
        names = [t.name for t in v]
        if len(names) != len(set(names)):
            raise ValueError("a custom client tool is declared twice")
        return v


class VoiceDef(BaseModel):
    """How the agent speaks."""

    first_clause_min_chars: int = 48
    """Speak the first clause as soon as it is this long (0 = wait for the first sentence)."""
    fillers: dict[str, str] = Field(default_factory=dict)
    """The older single phrase: tool name (or '*') to what to say once while a tool runs longer
    than ``EVOKAI_FILLER_AFTER_MS``. Kept for the agents that set it and no ``wait_phrases``."""
    wait_phrases: WaitPhrasesDef | None = None
    """What the agent says while the person waits (``evokai.audio.speech.waiting``); every field
    left out is inherited from the application, then the deployment."""
    prompt_rule: str = (
        "The user is talking to you and your answer is also read aloud: answer in 1-3 short, "
        "natural sentences meant to be heard, with no tables or long lists; key numbers in plain "
        "words; put charts and details in the visuals, not in the text. Do not read codes, "
        "account numbers or personal data aloud: point to the screen instead."
    )
    """Added to the prompt in voice mode. Write it in the agent's language in its definition."""
    voice_id: str = ""
    """Voice for server-side speech."""


class KnowledgeDef(BaseModel):
    """The knowledge bases an agent searches (``evokai.knowledge``)."""

    bases: list[str] = Field(default_factory=list, max_length=20)
    """Names of the application's knowledge bases; the agent gets the ``knowledge_search`` tool."""
    auto: bool = False
    """Search with the user's message before the first model step of every turn."""
    top_k: int | None = Field(default=None, ge=1, le=20)
    """Passages per search (default: the base's own setting)."""

    @field_validator("bases")
    @classmethod
    def _bases(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(x.strip() for x in v if x.strip()))


class MemoryDef(BaseModel):
    """What the agent remembers about a person beyond preferences (``evokai.memory``)."""

    episodes: bool = False
    """Keep a short summary of each finished conversation and recall it when relevant (opt-in)."""
    recall: int = Field(default=6, ge=0, le=20)
    """Semantic facts and episodes recalled per turn (preferences are always recalled)."""


class SourceCheckDef(BaseModel):
    """Whether answers are compared with the sources they were made from (``evokai.quality``)."""

    mode: Literal["off", "monitor", "show"] = "off"
    """``monitor`` records the sentences no source supports, for the console; ``show`` also marks
    them for the person. The answer is never changed, held back or delayed."""
    model: str = Field(default="", max_length=200)
    """The model that compares (empty: the agent's own). It must be one the application may use."""

    @field_validator("mode", mode="before")
    @classmethod
    def _mode(cls, v: Any) -> Any:
        return "off" if v is None or v is False else v  # YAML reads a bare off as false


FileKind = Literal["xlsx", "docx", "pptx", "pdf", "csv", "png"]
"""Kinds of files the agent may give the person (``evokai.sandbox.files.KINDS``)."""
_ALL_FILE_KINDS: list[FileKind] = ["xlsx", "docx", "pptx", "pdf", "csv", "png"]


class FilesDef(BaseModel):
    """Files the code sandbox saves under ``output/`` that the person downloads.

    See ``evokai.sandbox.files``. Needs a sandbox that reads files back (Azure sessions).
    """

    enabled: bool = False
    """Give the person the allowed files the code saved (browser conversations stored by Evokai)."""
    types: list[FileKind] = Field(default_factory=lambda: list(_ALL_FILE_KINDS))
    """The kinds given, checked against the bytes (the name's extension must match them)."""
    max_file_mb: int = Field(default=10, ge=1, le=50)
    """Largest file, in MB."""
    max_files: int = Field(default=5, ge=1, le=10)
    """Files one call gives."""
    max_conversation_mb: int = Field(default=50, ge=1, le=1000)
    """Everything kept for one conversation (attachments and files together), in MB."""

    @field_validator("types")
    @classmethod
    def _types(cls, v: list[FileKind]) -> list[FileKind]:
        if not v:
            raise ValueError("code.files.types needs at least one kind")
        return list(dict.fromkeys(v))


class CodeDef(BaseModel):
    """Isolated code execution for the agent (``evokai.sandbox``): the ``code_run`` tool."""

    enabled: bool = False
    """Offer ``code_run`` (also needs ``EVOKAI_CODE_ENABLED`` and the application's ``code``
    grant)."""
    files: FilesDef | None = None
    """Files the code saves that the person gets (None: none, the default)."""
    max_calls_per_turn: int = Field(default=6, ge=1, le=50)
    """Sandbox calls (``code_run`` and ``skill_run`` together) one turn may make."""
    max_calls_per_day: int = Field(default=60, ge=1, le=10_000)
    """Sandbox calls one person may make in a day (UTC), across the application's agents."""


AttachmentKind = Literal[
    "png", "jpeg", "webp", "gif", "pdf", "docx", "xlsx", "pptx", "txt", "md", "csv"
]
"""Kinds of files a person may attach (``evokai.attachments.KINDS``)."""
_ALL_ATTACHMENT_KINDS: list[AttachmentKind] = [
    "png", "jpeg", "webp", "gif", "pdf", "docx", "xlsx", "pptx", "txt", "md", "csv"
]  # fmt: skip


class AttachmentsDef(BaseModel):
    """Files people attach to their chat messages (``evokai.attachments``)."""

    enabled: bool = False
    """Accept attachments (also needs the application's ``attachments`` grant)."""
    types: list[AttachmentKind] = Field(default_factory=lambda: list(_ALL_ATTACHMENT_KINDS))
    """The kinds accepted, detected from the bytes (never the name or the declared type)."""
    max_file_mb: int = Field(default=10, ge=1, le=50)
    """Largest file, in MB."""
    max_files: int = Field(default=5, ge=1, le=10)
    """Files in one message."""
    max_conversation_mb: int = Field(default=50, ge=1, le=1000)
    """Everything kept for one conversation, in MB (Evokai storage)."""

    @field_validator("types")
    @classmethod
    def _types(cls, v: list[AttachmentKind]) -> list[AttachmentKind]:
        if not v:
            raise ValueError("attachments.types needs at least one kind")
        return list(dict.fromkeys(v))


class CapabilityUse(BaseModel):
    """One capability of the catalog (``evokai.capabilities``) as the agent uses it."""

    enabled: bool = False
    """Turned on for this agent (also needs the deployment and the application's grant)."""
    config: dict[str, Any] = Field(default_factory=dict)
    """The capability's settings, checked against its schema in the catalog."""


class PromptRef(BaseModel):
    """A named prompt of the application; without a version, the latest is used."""

    name: str
    version: int | None = None


class ModuleRef(BaseModel):
    """A prompt module the agent may use (``evokai.agents.modules``), with its defaults."""

    name: str = Field(min_length=1, max_length=80)
    """An application prompt; a module when it has a parameter schema."""
    version: int | None = Field(default=None, ge=1)
    """None: the latest version when a conversation starts, then pinned for that conversation."""
    on: bool = True
    """Whether the module is in the prompt unless a session token switches it."""
    params: dict[str, Any] = Field(default_factory=dict)
    """The agent's values for the module's parameters (the schema's defaults fill the rest)."""
    session: bool = False
    """Whether a session token may switch the module or change its parameters."""


Channel = Literal["browser", "server", "email", "teams", "slack"]
TemplateSyntax = Literal["legacy", "handlebars"]
"""How a text is rendered: ``handlebars`` (``{{date}}``), or ``legacy`` for the versions saved
before Handlebars (``{date}``, labels' ``{field|count}``), which keep rendering as they did."""

_HASHED_VOICE_RULE = (
    "The user is talking to you and your answer is also read aloud: answer in 1-3 short, "
    "natural sentences meant to be heard, with no tables or long lists; key numbers in plain "
    "words; put charts and details in the visuals, not in the text. Do not read tax codes, "
    "IBANs, meter codes or personal data aloud: point to the screen instead."
)
"""The default voice rule the first versions were hashed with. An agent that keeps the default
rule is hashed with this text, so rewording the default does not give it a new version."""

_LATER_DEFAULTS: dict[str, Any] = {
    "preload_skills": [],
    "prompt_cache": "off",
    "suggestions": [],
    "suggestions_by_locale": {},
    "follow_ups": {"enabled": False, "model": None},
    "security": None,
    "a2a": False,
    "knowledge": None,
    "memory": None,
    "handoff_to": [],
    "code": None,
    "capabilities": {},
    "subagents": [],
    "ask_rules": [],
    "modules": [],
    "template_syntax": "legacy",
    "builtin_tools": [],
    "openai_confirm": False,
    "attachments": None,
    "markup": None,
    "show_reasoning": False,
    "show_tool_args": False,
    "max_output_tokens": None,
    "reuse_read_only_answers": False,
    "batch_tool_calls": False,
    "azure_api": "chat",
    "inherit": [],
    "source_check": None,
}
"""Options added after the first versions, with their defaults (see ``AgentDef.content``)."""


def _browser_only() -> list[Channel]:
    return ["browser"]


class AgentDef(BaseModel):
    """A versioned agent definition."""

    name: str
    title: str = ""
    instructions: str = ""
    """System prompt template (or use `prompt`): Handlebars with ``{{date}}`` and ``{{app}}``."""
    prompt: PromptRef | None = None
    """A versioned prompt of the application, instead of inline instructions."""
    model: str
    fallbacks: list[str] = Field(default_factory=list)
    models: list[str] = Field(default_factory=list)
    """Models a session token may pick as primary (besides `model`)."""
    mcp_servers: list[str] = Field(default_factory=list)
    """Names of the application's MCP servers this agent uses."""
    skills: list[str] | None = None
    """Names of the application's skills; None = all of them."""
    preload_skills: list[str] = Field(default_factory=list)
    """Skills whose text is put in the system prompt, so the agent never has to load them (each one
    must be among ``skills``). The others stay on demand."""
    prompt_cache: PromptCache = "off"
    """Prompt caching on Bedrock Anthropic models: ``off``, ``5m`` or ``1h`` (llm.caching)."""
    client_tools: ClientToolsDef = Field(default_factory=ClientToolsDef)
    suggestions: list[str] = Field(default_factory=list, max_length=8)
    """Starter questions the client shows before the first message (in the agent's language)."""
    suggestions_by_locale: dict[
        Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}$")],
        Annotated[list[str], Field(max_length=8)],
    ] = Field(default_factory=dict, max_length=16)
    """Starter questions per language (``it: [...]``): the session's language picks its list, else
    ``suggestions``."""
    follow_ups: FollowUpsDef = Field(default_factory=FollowUpsDef)
    """Up to three short questions to go on with, after each answer (off by default)."""
    confirm_labels: dict[str, str | list[str]] = Field(default_factory=dict)
    """Tool name → label template(s) for its confirmation card (evokai.tools.labels)."""
    confirm_values: dict[str, dict[str, str]] = Field(default_factory=dict)
    """Tables of words for ``{{map field "table"}}`` in the label templates."""
    max_tool_calls_per_turn: int = 6
    reuse_read_only_answers: bool = False
    """A call the model repeats in the same turn, same tool and same arguments, of a tool its
    server marks read-only, gets the answer of the first call instead of a second call to the
    server, as long as no other kind of tool ran in between (a model that lists the same records
    twice saves a round trip). Off by default: a read-only tool may still answer differently the
    second time (a status that changes, a page still loading)."""
    batch_tool_calls: bool = False
    """The model may ask for several tools in one step (its prompt says so), and the read-only
    calls of an MCP server that are next to each other in that step run at the same time
    (``evokai.engine.batches``): a question that reads data and opens its page needs one model
    call less, and two reads wait for the slower one instead of both. Every call passes the same
    checks as alone, in the model's order; a call that changes data or waits for the person still
    runs alone, as before; a chart (``chart_from_tools``) shows only values the model had read
    before its step. Off by default: the model then writes some calls before reading the results
    of others, which changes what it does."""
    max_output_tokens: int | None = Field(default=None, ge=64, le=128_000)
    """The longest answer of one model call, in tokens; None inherits the application's
    ``max_output_tokens``, then the deployment's ``EVOKAI_MAX_OUTPUT_TOKENS``. A ``max_tokens`` in
    ``model_settings`` is the most specific and wins over all three."""
    model_settings: dict[str, Any] = Field(default_factory=dict)
    """Sampling, reasoning effort, priority processing (evokai.llm.policy.ALLOWED_SETTINGS)."""
    azure_api: AzureApi = "chat"
    """The API the agent's Azure OpenAI models (``azure:``) are called with: ``chat`` (Chat
    Completions, the default) or ``responses`` (the Responses API, which takes function tools
    together with ``openai_reasoning_effort``: GPT-6 models refuse that pair on Chat Completions).
    Storage stays off either way; the agent's other models ignore it (``evokai.llm.catalog``)."""
    voice: VoiceDef = Field(default_factory=VoiceDef)
    markup: MarkupDef | None = None
    """Inline markup (cues, speech tags) over the application's, kind by kind (docs/markup.md)."""
    temperature: float | None = Field(default=None, ge=0, le=2)
    output_schema: dict[str, Any] | None = None
    """JSON Schema of a structured answer (server runs): the output is validated against it."""
    channels: list[Channel] = Field(default_factory=_browser_only)
    """Where the agent can be used: browser sessions, server runs (``/v1/agents/{name}/run``), and
    the channels beyond the web panel (``email``, ``teams``, ``slack``: ``evokai.channels``)."""
    a2a: bool = False
    """Published to other agents over A2A (an Agent Card and JSON-RPC calls run as server runs),
    when the application is granted the ``a2a`` channel (``evokai.api.a2a_routes``)."""
    security: dict[str, Any] | None = None
    """The agent's security policy, over the application's (``evokai.guard.SecurityPolicy``)."""
    knowledge: KnowledgeDef | None = None
    """Knowledge bases the agent searches, and whether it searches before answering."""
    source_check: SourceCheckDef | None = None
    """Whether the sentences of an answer made from the knowledge bases are compared with what was
    read (None: off)."""
    memory: MemoryDef | None = None
    """Episodes and how many memories a turn recalls (None: the defaults, no episodes). Whether
    anything is remembered at all is the application's ``memory_mode`` and the person's consent."""
    handoff_to: list[str] = Field(default_factory=list, max_length=20)
    """Agents of the same application this agent may hand the conversation to: it gets the
    ``handoff`` tool, and the conversation goes on with the other agent from the next turn."""
    code: CodeDef | None = None
    """Isolated code execution: ``code_run`` for analysis of data the conversation has."""
    builtin_tools: list[BuiltinToolDef] = Field(default_factory=list, max_length=len(BUILTIN_KINDS))
    """Provider built-in tools (web search, code execution...), each granted (``builtin``)."""
    openai_confirm: bool = False
    """Over the OpenAI-compatible API, offer the tools that change data: a call waits for the
    person's yes in the next request (needs the grant ``openai:confirm``)."""
    attachments: AttachmentsDef | None = None
    """Files people may attach to chat messages, which kinds and how large (needs the grant
    ``attachments``)."""
    show_reasoning: bool = False
    """Stream a summary of the model's reasoning to the browser while it works (``reasoning``
    events, shown collapsed), each piece through the output checks first. Only a model that
    reasons and returns its reasoning sends one (``thinking`` in ``model_settings``; see
    ``docs/streaming.md``)."""
    show_tool_args: bool = False
    """Send the arguments of the agent's tool calls to the browser as the model writes them
    (``tool`` events with ``status: "args"``), through the output checks. Off by default: without
    it a browser sees a tool's name and status only."""

    @field_validator("builtin_tools")
    @classmethod
    def _one_of_each(cls, v: list[BuiltinToolDef]) -> list[BuiltinToolDef]:
        kinds = [t.kind for t in v]
        if len(kinds) != len(set(kinds)):
            raise ValueError("a built-in tool is listed twice")
        return v

    capabilities: dict[str, CapabilityUse] = Field(default_factory=dict)
    """Capabilities of the catalog the agent turns on, with their settings (``code_mode``,
    ``compaction``, ``subagents`` and the pydantic-ai-harness ones): each also needs the deployment
    (``EVOKAI_CAPABILITIES``) and the application's ``capability`` grant."""
    subagents: list[str] = Field(default_factory=list, max_length=10)
    """Agents of the same application this agent may call as tools (``delegate_task``), each with
    its own definition, as the same person; needs the ``subagents`` capability."""
    ask_rules: list[AskRule] = Field(default_factory=list, max_length=100)
    """Rules that make calls of this agent's tools wait for the person's confirmation, on top of
    the deployment's and the application's (in this list the last match wins;
    ``evokai.guard.ask``). They only add confirmations: never lift an ``ask`` of another level."""
    modules: list[ModuleRef] = Field(default_factory=list, max_length=20)
    """Prompt modules rendered after the instructions, in this order (``evokai.agents.modules``):
    each names an application prompt, its default state and parameters, and whether a session
    token may change them."""
    inherit: list[str] = Field(default_factory=list, max_length=200)
    """The settings that follow the application (and, above it, the system) instead of this
    definition's own fields: setting ids (``evokai.inheritance``: ``model``,
    ``client_tools.chart``, ``capabilities.compaction``...), or ``"*"`` for every one an agent can
    inherit, with ``"!model"`` for each exception. A setting left out applies as the definition
    says. A map (``model_settings``) merges: the agent's own keys win. The own values of the
    settings listed here stay saved, unused."""
    template_syntax: TemplateSyntax = "legacy"
    """The syntax of the instructions and the confirm labels. A definition without it was saved
    before Handlebars and stays ``legacy``; saving through the API or the YAML file makes it
    ``handlebars`` (``evokai.agents.templates``)."""
    version: str = ""

    @field_validator("modules")
    @classmethod
    def _modules(cls, v: list[ModuleRef]) -> list[ModuleRef]:
        names = [m.name for m in v]
        if len(set(names)) != len(names):
            raise ValueError("each module may be listed only once")
        return v

    @field_validator("inherit")
    @classmethod
    def _inherit(cls, v: list[str]) -> list[str]:
        from evokai.inheritance import EVERY, EXCEPT, settings

        known = {k for k, s in settings().items() if s.scope == "agent"} if v else set()
        if bad := [x for x in v if x != EVERY and x.removeprefix(EXCEPT) not in known]:
            raise ValueError(f"not settings an agent can inherit: {', '.join(bad)}")
        exceptions = [x for x in v if x.startswith(EXCEPT)]
        if EVERY in v:
            return [EVERY, *sorted(set(exceptions))]
        if exceptions:
            raise ValueError(f'an exception needs "{EVERY}" next to it: {", ".join(exceptions)}')
        return list(dict.fromkeys(v))

    @field_validator("handoff_to", "subagents")
    @classmethod
    def _handoff(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(x.strip() for x in v if x.strip()))

    @field_validator("capabilities")
    @classmethod
    def _capabilities(cls, v: dict[str, CapabilityUse]) -> dict[str, CapabilityUse]:
        from evokai.capabilities import check_use, upgrade

        for name, use in v.items():
            # Saved, or sent, with the names of an older harness: read as today's.
            use.config = upgrade(name, use.config)
            check_use(name, use.config)
        return v

    @field_validator("security")
    @classmethod
    def _security(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        from evokai.guard.config import SecurityPolicy

        return SecurityPolicy.model_validate(v).stored() if v is not None else None

    @field_validator("output_schema")
    @classmethod
    def _schema(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None:
            schemas.check(v)
            if v.get("type") != "object":
                raise ValueError("output_schema must describe an object")
        return v

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not v or not v.replace("-", "").replace("_", "").isalnum():
            raise ValueError("agent name: letters, digits, - and _ only")
        return v

    @field_validator("prompt_cache", mode="before")
    @classmethod
    def _prompt_cache(cls, v: Any) -> Any:
        # YAML reads a bare off as false (and on as true).
        if v is None or v is False:
            return "off"
        if v is True:
            return "5m"
        return v

    @field_validator("preload_skills")
    @classmethod
    def _preload(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))

    @field_validator("model_settings")
    @classmethod
    def _settings(cls, v: dict[str, Any]) -> dict[str, Any]:
        return check_agent_settings(v)

    @model_validator(mode="after")
    def _instructions_or_prompt(self) -> AgentDef:
        if not self.instructions.strip() and not self.prompt:
            raise ValueError("an agent needs instructions or a prompt reference")
        if self.batch_tool_calls and self.model_settings.get("parallel_tool_calls") is False:
            raise ValueError(
                "batch_tool_calls needs the model to call tools together: remove "
                "model_settings.parallel_tool_calls: false"
            )
        if self.skills is not None:
            missing = [s for s in self.preload_skills if s not in self.skills]
            if missing:
                raise ValueError(f"preload_skills must be among the agent's skills: {missing}")
        return self

    def content(self) -> dict[str, Any]:
        """The definition without its version (what the version is computed from).

        Returns:
            A JSON-able dict. Options added later are left out while at their default, so an agent
            that does not use them keeps its version.
        """
        out = self.model_dump(exclude={"version"})
        out["ask_rules"] = ask_stored(self.ask_rules)
        for key, default in _LATER_DEFAULTS.items():
            if out.get(key) == default:
                out.pop(key, None)
        ct = out.get("client_tools")
        if isinstance(ct, dict):
            if not ct.get("custom"):
                ct.pop("custom", None)  # custom client tools came later
            if not ct.get("chart_from_tools"):
                ct.pop("chart_from_tools", None)  # so did checked charts
            if not ct.get("end_turn_after_ui"):
                ct.pop("end_turn_after_ui", None)  # and the turn that ends on its UI tools
            if ct.get("components") == ComponentsDef().model_dump():
                ct.pop("components", None)  # and interface components
            if not ct.get("forms"):
                ct.pop("forms", None)  # and forms filled together
        voice = out.get("voice")
        if isinstance(voice, dict):
            # Wait phrases came later: an agent that sets none of them keeps its version.
            own = self.voice.wait_phrases.stored() if self.voice.wait_phrases else None
            if own is None:
                voice.pop("wait_phrases", None)
            else:
                voice["wait_phrases"] = own
        return out

    def with_version(self) -> AgentDef:
        """This definition with its content hash as version.

        Returns:
            A copy with `version` set.
        """
        content = self.content()
        voice = content.get("voice")
        if isinstance(voice, dict) and voice.get("prompt_rule") == VoiceDef().prompt_rule:
            content["voice"] = {**voice, "prompt_rule": _HASHED_VOICE_RULE}
        raw = json.dumps(content, sort_keys=True, ensure_ascii=False)
        return self.model_copy(update={"version": hashlib.sha256(raw.encode()).hexdigest()[:12]})
