"""One inheritance for every setting: Evokai's default, the system, the application, the agent.

``SETTINGS`` is the only description of the settings that inherit: the resolver, the API's views,
the console's forms and the documentation read it. A setting has a **scope**:

- an ``agent`` setting is a field of the agent definition (its id is the field's path). The system
  and the application keep a value for it in their policy (``settings: {values, locked}``, a part
  of the versioned content, see ``evokai.policies``); an agent follows it only when it says so
  (``AgentDef.inherit``), so definitions saved before inheritance do not change;
- an ``application`` setting is one of the application's own (its id is the name ``PATCH
  /v1/admin/application`` takes). Its own value stays where it always was, on the application;
  the system keeps a value that applies where the application sets nothing.

Three agent settings inherited before this module (``max_output_tokens``, ``markup``,
``voice.wait_phrases``): the application's value stays in its defaults, and an agent that sets
nothing follows it, with or without ``inherit``.

A **lock** makes a level's effective value hold below it. ``fixed``: lower levels cannot change
it. ``lower``: they can only lower it or switch it off. The lock is applied when a value is read:
a looser value below stays saved and is ignored.

The resolved definition is made in one place, ``evokai.agents.registry``, on top of the cached
stored version: every reader of an agent gets it, a pinned conversation keeps its version, and a
change of the application or the system holds from the next turn.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import cache
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from evokai.core.errors import BadRequest

if TYPE_CHECKING:
    from evokai.agents.definitions import AgentDef

Scope = Literal["agent", "application"]
Kind = Literal["bool", "int", "number", "enum", "text", "list", "map"]
Merge = Literal["replace", "merge"]
Lock = Literal["fixed", "lower", "none"]
Source = Literal["default", "deployment", "system", "application", "agent"]
EVERY = "*"
"""In ``AgentDef.inherit``: every setting an agent can inherit, those added later included."""
EXCEPT = "!"
"""Before a setting id, next to ``EVERY``: every setting but this one."""
CAPABILITY = "capabilities."
GRANT = "grants."
"""``grants.<kind>:<name>``: the system's default of a permission."""


@dataclass(frozen=True)
class Setting:
    """One setting that inherits."""

    id: str
    group: str
    scope: Scope
    kind: Kind
    lock: Lock = "fixed"
    merge: Merge = "replace"
    default: Any = None
    """Evokai's own value (None: no value of its own)."""
    options: tuple[str, ...] | None = None
    """The values of an ``enum`` or a ``list``; an enum with a ``lower`` lock lists them from the
    most restrictive."""
    min: float | None = None
    max: float | None = None
    unit: str | None = None
    column: bool = False
    """The application's own value is a column of its row (else a key of its ``defaults``)."""
    stored_as: str | None = None
    """The key of the application's ``defaults`` that holds its value of an agent setting which
    inherited before this module."""
    env: str | None = None
    """The deployment setting (``evokai.core.config``) it starts from."""

    @property
    def path(self) -> tuple[str, ...]:
        """Where the value is in an agent definition.

        Returns:
            Field names.
        """
        return tuple(self.id.split("."))

    @property
    def by_itself(self) -> bool:
        """Whether an agent that sets nothing follows it without ``inherit``.

        Returns:
            True for the three settings that always did.
        """
        return self.scope == "agent" and self.stored_as is not None


def _agent(id_: str, group: str, kind: Kind, lock: Lock = "fixed", **more: Any) -> Setting:
    return Setting(id_, group, "agent", kind, lock, **more)


def _app(id_: str, group: str, kind: Kind, lock: Lock = "fixed", **more: Any) -> Setting:
    return Setting(id_, group, "application", kind, lock, **more)


_DECLARED: tuple[Setting, ...] = (
    # An agent's model
    _agent("model", "model", "text"),
    _agent("fallbacks", "model", "list"),
    _agent(
        "max_output_tokens",
        "model",
        "int",
        "lower",
        unit="tokens",
        stored_as="max_output_tokens",
        env="max_output_tokens",
    ),
    _agent("max_tool_calls_per_turn", "model", "int", "lower", min=1, max=100, unit="calls"),
    _agent("temperature", "model", "number"),
    _agent("model_settings", "model", "map", merge="merge"),
    _agent("prompt_cache", "model", "enum"),
    _agent("azure_api", "model", "enum"),
    _agent("reuse_read_only_answers", "model", "bool"),
    _agent("batch_tool_calls", "model", "bool"),
    # What it shows and may ask the browser to do
    _agent("show_reasoning", "answers", "bool", "lower"),
    _agent("show_tool_args", "answers", "bool", "lower"),
    _agent("client_tools.navigate.enabled", "answers", "bool", "lower"),
    _agent("client_tools.navigate.path_pattern", "answers", "text"),
    _agent("client_tools.chart", "answers", "bool", "lower"),
    _agent("client_tools.chart_from_tools", "answers", "bool"),
    _agent("client_tools.diagram", "answers", "bool", "lower"),
    _agent("client_tools.ask", "answers", "bool", "lower"),
    _agent("client_tools.memory", "answers", "bool", "lower"),
    _agent("client_tools.components.enabled", "answers", "bool", "lower"),
    _agent("client_tools.components.groups", "answers", "list", "lower"),
    _agent("client_tools.components.open", "answers", "list"),
    _agent("client_tools.forms", "answers", "bool", "lower"),
    _agent("client_tools.end_turn_after_ui", "answers", "bool"),
    _agent("follow_ups.enabled", "answers", "bool", "lower"),
    _agent("follow_ups.model", "answers", "text"),
    _agent("markup", "answers", "map", merge="merge", stored_as="markup"),
    # Files and code
    _agent("attachments.enabled", "files", "bool", "lower"),
    _agent("attachments.types", "files", "list", "lower"),
    _agent("attachments.max_file_mb", "files", "int", "lower", unit="MB"),
    _agent("attachments.max_files", "files", "int", "lower", unit="files"),
    _agent("attachments.max_conversation_mb", "files", "int", "lower", unit="MB"),
    _agent("code.enabled", "files", "bool", "lower"),
    _agent("code.max_calls_per_turn", "files", "int", "lower", unit="calls"),
    _agent("code.max_calls_per_day", "files", "int", "lower", unit="calls"),
    _agent("code.files.enabled", "files", "bool", "lower"),
    _agent("code.files.types", "files", "list", "lower"),
    _agent("code.files.max_file_mb", "files", "int", "lower", unit="MB"),
    _agent("code.files.max_files", "files", "int", "lower", unit="files"),
    _agent("code.files.max_conversation_mb", "files", "int", "lower", unit="MB"),
    # Knowledge and memory
    _agent("knowledge.auto", "knowledge", "bool"),
    _agent("knowledge.top_k", "knowledge", "int", "lower", unit="passages"),
    _agent("source_check.mode", "knowledge", "enum"),
    _agent("source_check.model", "knowledge", "text"),
    _agent("memory.episodes", "knowledge", "bool", "lower"),
    _agent("memory.recall", "knowledge", "int", "lower", unit="memories"),
    # Voice
    _agent("voice.first_clause_min_chars", "voice", "int", min=0, max=1000, unit="characters"),
    _agent("voice.prompt_rule", "voice", "text"),
    _agent("voice.voice_id", "voice", "text"),
    _agent(
        "voice.wait_phrases",
        "voice",
        "map",
        merge="merge",
        stored_as="wait_phrases",
        env="wait_phrases",
    ),
    # The application's own
    _app("locale", "region", "text", default="en"),
    _app("timezone", "region", "text", default="UTC"),
    _app("currency", "region", "text", default="USD", column=True),
    # It goes with the currency: the currency's lock holds both.
    _app("exchange_rate", "region", "number", "none", default=1.0, column=True),
    _app(
        "conversation_ttl_days",
        "retention",
        "int",
        "lower",
        min=1,
        max=3650,
        unit="days",
        column=True,
    ),
    _app(
        "audit_ttl_days",
        "retention",
        "int",
        min=1,
        max=3650,
        unit="days",
        column=True,
        env="audit_ttl_days",
    ),
    _app(
        "security_event_ttl_days",
        "retention",
        "int",
        min=1,
        max=3650,
        unit="days",
        column=True,
        env="security_event_ttl_days",
    ),
    _app("memory_mode", "retention", "enum", "lower", default="on", options=("off", "ask", "on")),
    _app("memory_ttl_days", "retention", "int", "lower", min=1, max=3650, unit="days"),
    _app(
        "tracing_content",
        "retention",
        "enum",
        "lower",
        default="masked",
        options=("none", "masked", "full"),
    ),
    _app("redteam_gate", "quality", "enum", default="off", options=("off", "monitor", "enforce")),
    _app("redteam_min_score", "quality", "number", default=80, min=0, max=100),
    _app("redteam_on_save", "quality", "bool", default=True),
    _app("eval_on_save", "quality", "bool", default=True),
    _app("unanswered_questions", "quality", "bool", default=False),
    _app("improvements", "quality", "bool", default=False),
    _app("promote_min_pass_rate", "quality", "number", min=0, max=100),
    _app("cost_alert_thresholds", "costs", "list", default=[75, 90, 100], unit="%"),
    _app("caps", "costs", "map", column=True),
    _app("speech_redaction", "speech", "bool", default=True),
    _app("stt_filter", "speech", "bool", default=True),
)


@cache
def settings() -> dict[str, Setting]:
    """Every setting of a fixed id (the capabilities included), completed from the definition.

    Defaults, limits and options of an agent setting come from ``AgentDef``: one description.

    Returns:
        Id to setting, in the order they are shown.
    """
    from evokai.capabilities import all_ids
    from evokai.capabilities.registry import HOST_LOCAL, get

    out = {s.id: _completed(s) if s.scope == "agent" else s for s in _DECLARED}
    for name in all_ids():
        if get(name).host == HOST_LOCAL:
            continue  # it runs on the service's own machine: no agent can use it
        out[CAPABILITY + name] = Setting(
            CAPABILITY + name,
            "capabilities",
            "agent",
            "map",
            default={"enabled": False, "config": {}},
        )
    return out


def _completed(s: Setting) -> Setting:
    """An agent setting with the default, the limits and the options its field declares.

    Returns:
        The setting.
    """
    from evokai.agents.definitions import AgentDef

    schema = AgentDef.model_json_schema()
    node: dict[str, Any] = schema
    for name in s.path:
        node = _object(node, schema)["properties"][name]
    default = node.get("default")
    if default is None and s.path[0] != "model":
        default = read(blank(), s.path)
    if isinstance(default, BaseModel):
        default = default.model_dump(mode="json")
    typed = [node, *(node.get("anyOf") or [])]
    if s.kind == "list":
        typed = [t["items"] for t in typed if isinstance(t.get("items"), dict)]
    low = next((t["minimum"] for t in typed if "minimum" in t), s.min)
    high = next((t["maximum"] for t in typed if "maximum" in t), s.max)
    options = next((tuple(t["enum"]) for t in typed if "enum" in t), s.options)
    return replace(s, default=default, min=low, max=high, options=options)


def _object(node: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    for t in (node, *(node.get("anyOf") or []), *(node.get("allOf") or [])):
        if "$ref" in t:
            return schema["$defs"][t["$ref"].rsplit("/", 1)[1]]
    return node


@cache
def blank() -> AgentDef:
    """A definition with everything at its default, every optional section present.

    Returns:
        It.
    """
    from evokai.agents.definitions import AgentDef

    return AgentDef.model_validate({
        "name": "x",
        "instructions": "x",
        "model": "x",
        "knowledge": {},
        "memory": {},
        "code": {"files": {}},
        "attachments": {},
        "source_check": {},
    })


def find(id_: str) -> Setting:
    """A setting by id, the permissions' defaults (``grants.<kind>:<name>``) included.

    Returns:
        The setting.

    Raises:
        BadRequest: Unknown id (400 ``unknown_setting``).
    """
    if known := settings().get(id_):
        return known
    if id_.startswith(GRANT):
        kind, colon, name = id_.removeprefix(GRANT).partition(":")
        if colon and name:
            from evokai.grants import KINDS, MODEL, Grants

            if kind in KINDS:
                levels = kind == MODEL
                return Setting(
                    id_,
                    "grants",
                    "application",
                    "enum" if levels else "bool",
                    "lower",
                    default=Grants(system={}).default(kind, name),
                    options=("off", "fallback", "any") if levels else None,
                )
    raise BadRequest(f"Unknown setting: {id_}", code="unknown_setting")


def agent_settings() -> list[Setting]:
    """The settings an agent inherits.

    Returns:
        Settings.
    """
    return [s for s in settings().values() if s.scope == "agent"]


# What a level sets


class SettingsPart(BaseModel):
    """What the system or an application sets for the levels below it."""

    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    """Setting id to value."""
    locked: list[str] = Field(default_factory=list)
    """The settings the levels below cannot change (or can only lower)."""

    @field_validator("values")
    @classmethod
    def _values(cls, v: dict[str, Any]) -> dict[str, Any]:
        return {k: checked(k, x) for k, x in v.items() if x is not None}

    @field_validator("locked")
    @classmethod
    def _locked(cls, v: list[str]) -> list[str]:
        for k in v:
            if find(k).lock == "none":
                raise ValueError(f"{k} cannot be locked")
        return sorted(set(v))

    def stored(self) -> dict[str, Any] | None:
        """The part as a policy version keeps it.

        Returns:
            ``{"values", "locked"}`` with what is set, or None when nothing is.
        """
        out: dict[str, Any] = {}
        if self.values:
            out["values"] = dict(sorted(self.values.items()))
        if self.locked:
            out["locked"] = list(self.locked)
        return out or None


def checked(id_: str, value: Any) -> Any:
    """A value of a setting, checked by the model that owns the field.

    Returns:
        The value as it is stored.

    Raises:
        ValueError: A value the setting does not take.
    """
    s = find(id_)
    if s.kind == "bool" and not isinstance(value, bool):
        raise ValueError(f"{id_} is true or false")
    if s.kind in {"int", "number"} and (
        isinstance(value, bool) or not isinstance(value, (int, float))
    ):
        raise ValueError(f"{id_} is a number")
    if id_.startswith(GRANT):
        from evokai.grants import check_value, normalize_name

        kind, _, name = id_.removeprefix(GRANT).partition(":")
        if normalize_name(kind, name) != name:
            raise ValueError(f"{id_}: write the whole name, {normalize_name(kind, name)}")
        try:
            return check_value(kind, name, value)
        except BadRequest as e:
            raise ValueError(e.message) from e
    if s.scope == "application":
        return _checked_application(s, value)
    from evokai.agents.definitions import AgentDef

    if s.id == "model" and (not isinstance(value, str) or not value.strip()):
        raise ValueError("model is the name of a model")
    if (s.min is not None and value < s.min) or (s.max is not None and value > s.max):
        raise ValueError(f"{id_} is from {s.min:g} to {s.max:g}")
    raw: dict[str, Any] = {"name": "x", "instructions": "x", "model": "x"}
    node = raw
    path = _path_of(s)
    for name in path[:-1]:
        node = node.setdefault(name, {})
    node[path[-1]] = value
    got = read(AgentDef.model_validate(raw), path)
    if s.id == "voice.wait_phrases":
        return got.stored()
    if isinstance(got, BaseModel):
        return got.model_dump(mode="json", exclude_none=True)
    return got


def _checked_application(s: Setting, value: Any) -> Any:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from evokai.api.admin_routes import AppPatch

    got = getattr(AppPatch.model_validate({s.id: value}), s.id)
    if s.id == "timezone":
        try:
            ZoneInfo(got)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown time zone: {got}") from None
    if s.id == "caps":
        return got.stored()
    return sorted(set(got)) if s.id == "cost_alert_thresholds" else got


@dataclass(frozen=True)
class Level:
    """What one level sets, as the resolver reads it."""

    values: Mapping[str, Any] = field(default_factory=dict)
    locked: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        """Whether it sets anything.

        Returns:
            True with a value or a lock.
        """
        return bool(self.values or self.locked)


EMPTY = Level()
_system = EMPTY
_deployment: Any = None


def level(part: Mapping[str, Any] | SettingsPart | None) -> Level:
    """A stored ``settings`` part as a level.

    A setting this version does not know (written by a newer one) is left out.

    Returns:
        The level.
    """
    if not part:
        return EMPTY
    raw = part.model_dump() if isinstance(part, SettingsPart) else part
    return Level(
        {k: v for k, v in (raw.get("values") or {}).items() if v is not None and _known(k)},
        frozenset(k for k in raw.get("locked") or () if _known(k)),
    )


def _known(id_: str) -> bool:
    try:
        find(id_)
    except BadRequest:
        return False
    return True


def system() -> Level:
    """What the system sets, in force in this process (``evokai.policies.set_system``).

    Returns:
        The level.
    """
    return _system


def set_system(part: Mapping[str, Any] | None) -> None:
    """Put the system's settings in force in this process."""
    global _system
    _system = level(part)


# Resolving


@dataclass(frozen=True)
class Resolved:
    """A setting's value down to a level."""

    value: Any
    source: Source
    locked_by: Literal["system", "application"] | None = None
    limits: Mapping[str, Any] = field(default_factory=dict)
    """Of ``model_settings`` only: what the locks of other settings leave of its keys, for every
    level below too (``_limits``)."""

    @property
    def is_set(self) -> bool:
        """Whether the system or the application decided it.

        Returns:
            True when the value is not Evokai's or the deployment's.
        """
        return self.source in {"system", "application"}


def merged(s: Setting, below: Any, over: Any) -> Any:
    """Two levels' values of a setting: the lower level's wins, key by key when it merges.

    Args:
        s: The setting.
        below: The inherited value.
        over: The lower level's own value.

    Returns:
        The value.
    """
    if s.merge != "merge" or not isinstance(below, Mapping) or not isinstance(over, Mapping):
        return over
    out = {**below, **over}
    if s.id == "voice.wait_phrases" and (below.get("phrases") or over.get("phrases")):
        out["phrases"] = {**(below.get("phrases") or {}), **(over.get("phrases") or {})}
    return out


def held(s: Setting, own: Any, limit: Any) -> Any:
    """What applies of a lower level's value under a lock.

    Args:
        s: The setting.
        own: The lower level's value.
        limit: The locked value.

    Returns:
        ``own`` when it only lowers the locked value, else the locked value (a list keeps what
        both have).
    """
    if s.lock != "lower" or own is None:
        return limit
    if limit is None:
        return own
    if s.kind == "bool":
        return bool(own and limit)
    if s.kind in {"int", "number"}:
        return min(own, limit)
    if s.kind == "enum":
        order = s.options or ()
        return min(own, limit, key=lambda x: order.index(x) if x in order else len(order))
    if s.kind == "list":
        return [x for x in own if x in limit] or limit
    return limit


def over(s: Setting, inherited: Resolved, own: Any, source: Source) -> Resolved:
    """A level's own value over what it inherits.

    Returns:
        What applies at that level.
    """
    if own is None:
        return inherited
    if inherited.locked_by:
        value = held(s, own, inherited.value)
        return (
            inherited
            if value == inherited.value
            else replace(inherited, value=value, source=source)
        )
    return Resolved(merged(s, inherited.value, own), source)


# Settings another one also decides
#
# A model call's options are one map (``model_settings``), and two of them are settings of their
# own: a lock on one holds the other spelling as well, or it would hold nothing.

_TOKEN_KEYS = frozenset({
    "maxtokens",
    "maxoutputtokens",
    "maxcompletiontokens",
    "maxnewtokens",
    "maxtokenstosample",
    "maxgenlen",
})
"""The output cap as providers spell it (lower case, no separators), at any depth of the options
sent as they are (``bedrock_additional_model_requests_fields``)."""

_IN_MODEL_SETTINGS = {
    "max_output_tokens": "max_tokens",
    "temperature": "temperature",
    "batch_tool_calls": "parallel_tool_calls",
}
"""Setting id to the key of ``model_settings`` that decides the same thing."""


def _limits(app: Level | None, sys_level: Level) -> dict[str, Any]:
    """What the locks of the output cap, the temperature and the batches leave of the options.

    Args:
        app: What the application sets, or None at the system's level.
        sys_level: What the system sets.

    Returns:
        Setting id to its locked value, for the ones that are locked.
    """
    locked = sys_level.locked | (app.locked if app is not None else frozenset())
    return {
        id_: _at(settings()[id_], app, sys_level).value
        for id_ in _IN_MODEL_SETTINGS
        if id_ in locked
    }


def _limited(options: Any, limits: Mapping[str, Any], *, top: bool = True) -> Any:
    """``model_settings`` under the locks of the settings its keys also decide.

    Returns:
        The options: an output cap no higher than the locked one, no temperature of their own,
        parallel calls not switched off under locked batches.
    """
    if not limits:
        return options
    if isinstance(options, list):
        return [_limited(x, limits, top=False) for x in options]
    if not isinstance(options, Mapping):
        return options
    out: dict[str, Any] = {}
    cap = limits.get("max_output_tokens")
    for key, value in options.items():
        name = str(key).lower().replace("_", "").replace("-", "")
        if name in _TOKEN_KEYS and cap is not None:
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            out[key] = min(value, cap) if number else cap
        elif name == "temperature" and "temperature" in limits:
            continue
        elif (
            top
            and key == "parallel_tool_calls"
            and value is False
            and limits.get("batch_tool_calls") is True
        ):
            continue
        else:
            out[key] = _limited(value, limits, top=False)
    return out


def held_elsewhere(s: Setting, values: Mapping[str, Any], r: Resolved) -> list[str]:
    """What else of a level decides a locked setting, and so does not count.

    Args:
        s: The setting.
        values: The level's own ``model_settings``, ``models`` and ``voice.fillers``, the ones it
            has.
        r: What the levels above leave it.

    Returns:
        Paths of a definition, for the view.
    """
    if not r.locked_by:
        return []
    if key := _IN_MODEL_SETTINGS.get(s.id):
        own = values.get("model_settings") or {}
        if _limited(own, {s.id: r.value}) == own:
            return []
        return [f"model_settings.{key}"]
    if s.id == "model" and values.get("models") and r.value is not None:
        return ["models"]
    if s.id == "voice.wait_phrases" and any(
        str(x).strip() for x in (values.get("voice.fillers") or {}).values()
    ):
        return ["voice.fillers"]
    return []


def set_deployment(config: Any) -> None:
    """The deployment's settings (``evokai.core.config``), where some settings start from."""
    global _deployment
    _deployment = config


def start(s: Setting) -> Resolved:
    """What a setting is before any level sets it.

    Returns:
        The deployment's value when it has one, else Evokai's default.
    """
    deployment = _deployment
    if s.env and deployment is not None:
        if s.id == "voice.wait_phrases":
            from evokai.audio.speech.waiting import deployment_wait_phrases

            return Resolved(deployment_wait_phrases(deployment), "deployment")
        return Resolved(getattr(deployment, s.env), "deployment")
    return Resolved(s.default, "default")


def at_system(s: Setting, *, system_level: Level | None = None) -> Resolved:
    """A setting as the system leaves it.

    Returns:
        Its value, source and lock.
    """
    return _at(s, None, _system if system_level is None else system_level)


def at_application(s: Setting, app: Level, *, system_level: Level | None = None) -> Resolved:
    """A setting as the application leaves it.

    Args:
        s: The setting.
        app: What the application sets (``of_application``).
        system_level: Another system level than the one in force (a preview).

    Returns:
        Its value, source and lock.
    """
    return _at(s, app, _system if system_level is None else system_level)


def _at(s: Setting, app: Level | None, sys_level: Level) -> Resolved:
    above = start(s) if app is None else _at(s, None, sys_level)
    source: Literal["system", "application"] = "system" if app is None else "application"
    lv = sys_level if app is None else app
    r = over(s, above, lv.values.get(s.id), source)
    if not r.locked_by:
        if s.id in lv.locked or (s.id == "exchange_rate" and "currency" in lv.locked):
            r = replace(r, locked_by=source)
        elif s.id == "temperature" and "model_settings" in lv.locked:
            # The locked options have a temperature: the one of the levels below may not replace it.
            options = _at(settings()["model_settings"], app, sys_level).value or {}
            if "temperature" in options:
                value = r.value if r.is_set else options["temperature"]
                r = Resolved(value, r.source if r.is_set else source, source)
    if s.id == "model_settings":
        limits = _limits(app, sys_level)
        r = replace(r, value=_limited(r.value, limits), limits=limits)
    return r


def voice_of(app: Any, agent: AgentDef | None, asked: str | None) -> str | None:
    """The voice of a session: its token's, unless the agent's is locked; else the agent's.

    Args:
        app: The application.
        agent: The effective definition.
        asked: The voice the session token names.

    Returns:
        The voice, or None for the engine's own.
    """
    own = (agent.voice.voice_id if agent is not None else "") or None
    return own if locked_by(app, "voice.voice_id") else asked or own


def locked_by(app: Any, id_: str) -> str | None:
    """Which level locks a setting for an application's agents.

    Returns:
        ``system``, ``application`` or None (also for a model that no level sets).
    """
    r = at_application(settings()[id_], of_application(app))
    return None if id_ == "model" and r.value is None else r.locked_by


def own_value(app: Any, s: Setting) -> Any:
    """What an application itself sets of a setting.

    Its row decides for its own settings and for the three agent settings that always lived
    there; the ``settings`` part of its policy for the others.

    Returns:
        The value, or None when it inherits.
    """
    if app is None:
        return None
    if s.id == "currency" or s.id == "exchange_rate":
        # The column is never empty: US dollars without a rate is what an application that chose
        # nothing has.
        rate = getattr(app, "exchange_rate", None)
        chosen = getattr(app, "currency", None) or "USD"
        if chosen == "USD" and rate is None:
            return None
        return chosen if s.id == "currency" else rate
    if s.id == "caps":
        return _own_caps(app)
    if s.column:
        return getattr(app, s.id, None)
    if s.scope == "application" or s.stored_as:
        value = (getattr(app, "defaults", None) or {}).get(s.stored_as or s.id)
        return None if value in ({}, []) else value
    part = getattr(app, "settings", None) or {}
    return (part.get("values") or {}).get(s.id)


def of_application(app: Any) -> Level:
    """What an application sets of the agents' settings, with its locks.

    Returns:
        The level (values of agent settings only).
    """
    if app is None:
        return EMPTY
    part = level(getattr(app, "settings", None))
    values = {k: v for k, v in part.values.items() if find(k).scope == "agent"}
    for s in _BY_ITSELF:
        if (value := own_value(app, s)) is not None:
            values[s.id] = value
    return Level(values, part.locked)


_BY_ITSELF = tuple(s for s in _DECLARED if s.by_itself)
_IN_DEFAULTS = tuple(
    s for s in _DECLARED if s.by_itself or (s.scope == "application" and not s.column)
)


def defaults_of(app: Any) -> dict[str, Any]:
    """An application's ``defaults`` with what it inherits from the system.

    Every runtime reader of an application's defaults goes through here; writers use the stored
    ``app.defaults``, so an inherited value is never saved as the application's own.

    Returns:
        The defaults (the stored ones when the system sets nothing).
    """
    own = (getattr(app, "defaults", None) or {}) if app is not None else {}
    if not _system:
        return own
    out = dict(own)
    for s in _IN_DEFAULTS:
        if s.id not in _system.values and s.id not in _system.locked:
            continue
        r = at_application(settings()[s.id], Level({s.id: own_value(app, s)}))
        if r.value is None:
            out.pop(s.stored_as or s.id, None)
        else:
            out[s.stored_as or s.id] = r.value
    return out


def money_of(app: Any) -> tuple[str, float | None]:
    """An application's currency with its exchange rate, always from the same level.

    Returns:
        The ISO code and the units of it per 1 USD (None when it is missing).
    """
    currency = settings()["currency"]
    own = own_value(app, currency)
    r = at_application(currency, Level({"currency": own}))
    if r.source == "application":
        return str(own), getattr(app, "exchange_rate", None)
    if r.source == "system":
        return str(r.value), _system.values.get("exchange_rate")
    return str(r.value), None


def caps_above(app: Any) -> dict[str, Any] | None:
    """The system's caps, when they are the ones that apply to an application.

    Returns:
        The caps, or None when the application's own apply (or the system sets none).
    """
    caps = _system.values.get("caps")
    if not caps or app is None:
        return None
    own = own_value(app, settings()["caps"])
    return dict(caps) if own is None or "caps" in _system.locked else None


def caps_locked() -> bool:
    """Whether the system locks the caps.

    Returns:
        True when nothing below it may raise them.
    """
    return "caps" in _system.locked


def _own_caps(app: Any) -> dict[str, Any] | None:
    """The caps an application chose: the new form, else the old USD fields somebody changed.

    Returns:
        ``{"application": [...], "subject": [...]}``, or None for one that chose nothing.
    """
    from evokai.core.caps import DEFAULT_MONTHLY_USD, LEGACY

    out: dict[str, list[Any]] = {k: list(v) for k, v in (getattr(app, "caps", None) or {}).items()}
    defaults = getattr(app, "defaults", None) or {}
    for (scope, period), name in LEGACY.items():
        value = getattr(app, name, None) if scope == "application" else defaults.get(name)
        if value is None or any(c.get("period") == period for c in out.get(scope) or []):
            continue
        if name == "monthly_cap_usd" and value == DEFAULT_MONTHLY_USD:
            continue
        out.setdefault(scope, []).append({"period": period, "amount": value})
    return out or None


def column_of(id_: str, own: Any) -> Any:
    """An application's column (a time to live) with what it inherits from the system.

    Args:
        id_: The column, also the setting's id.
        own: The application's stored value.

    Returns:
        The value that applies, or None when no level sets one.
    """
    if not _system:
        return own
    s = settings()[id_]
    if s.id not in _system.values and s.id not in _system.locked:
        return own
    return at_application(s, Level({id_: own or None})).value


# The agent


def read(agent: Any, path: Iterable[str]) -> Any:
    """A field of a definition by its path.

    Returns:
        The value, or None when a section on the way is not set.
    """
    node = agent
    for name in path:
        if node is None:
            return None
        node = node.get(name) if isinstance(node, Mapping) else getattr(node, name)
    return node


def _path_of(s: Setting) -> tuple[str, ...]:
    if s.id.startswith(CAPABILITY):
        return ("capabilities", s.id.removeprefix(CAPABILITY))
    return s.path


def own_of(agent: AgentDef, s: Setting) -> Any:
    """What a definition itself has for a setting, in plain values.

    Returns:
        The value (the field's default when the definition does not say).
    """
    got = read(agent, _path_of(s))
    if got is None and s.id not in {"model", "markup", "voice.wait_phrases"}:
        got = s.default if not s.by_itself else None
    if s.id == "voice.wait_phrases":
        return got.stored() if got is not None else None
    if isinstance(got, BaseModel):
        return got.model_dump(mode="json", exclude_none=True)
    return got


def follows(agent: AgentDef, s: Setting) -> bool:
    """Whether a definition follows its application for a setting.

    Returns:
        True when it says so, and for the settings that always inherited while it sets none.
    """
    listed = EVERY in agent.inherit and f"{EXCEPT}{s.id}" not in agent.inherit
    if listed or s.id in agent.inherit:
        return True
    return s.by_itself and own_of(agent, s) is None


def without(inherit: list[str], *ids: str) -> list[str]:
    """What a definition follows once it chooses some settings itself.

    Returns:
        ``inherit`` without them. ``"*"`` stays, with each of them as an exception, so a setting
        added later is still followed.
    """
    if EVERY in inherit:
        return list(dict.fromkeys([*inherit, *(f"{EXCEPT}{i}" for i in ids)]))
    return [x for x in inherit if x not in ids]


def agent_held(agent: AgentDef, s: Setting, inherited: Resolved) -> list[str]:
    """The other fields of a definition that decide a locked setting, and so do not count.

    Returns:
        Their paths (``model_settings.max_tokens``, ``models``, ``voice.fillers``...).
    """
    own = {
        "model_settings": agent.model_settings,
        "models": agent.models,
        "voice.fillers": agent.voice.fillers,
    }
    return held_elsewhere(s, own, inherited)


def for_agent(agent: AgentDef, s: Setting, inherited: Resolved) -> Resolved:
    """What applies to an agent for a setting.

    Args:
        agent: The stored definition.
        s: The setting.
        inherited: What the application leaves it (``at_application``).

    Returns:
        The value, its source and the lock.
    """
    r = _for_agent(agent, s, inherited)
    return replace(r, value=_limited(r.value, inherited.limits)) if inherited.limits else r


def _for_agent(agent: AgentDef, s: Setting, inherited: Resolved) -> Resolved:
    own = own_of(agent, s)
    if follows(agent, s):
        if s.merge == "merge" and own:
            return over(s, inherited, own, "agent")
        if inherited.value is None and s.id == "model":
            return Resolved(own, "agent")
        return inherited
    if inherited.locked_by and not (inherited.value is None and s.id == "model"):
        return over(s, inherited, own, "agent") if own is not None else inherited
    if s.by_itself:
        return over(s, inherited, own, "agent")
    return Resolved(own, "default" if own == s.default else "agent")


def _put(model: Any, path: tuple[str, ...], value: Any, full: Any) -> Any:
    """A copy of a model with one field changed, its sections created when needed.

    Returns:
        The copy.
    """
    head, *rest = path
    if isinstance(model, Mapping):
        return {**model, head: value}
    if not rest:
        return model.model_copy(update={head: value})
    child = getattr(model, head)
    if child is None:
        child = type(getattr(full, head))()
    return model.model_copy(
        update={head: _put(child, tuple(rest), value, getattr(full, head, None))}
    )


def resolve_agent(agent: AgentDef, app: Level, *, system_level: Level | None = None) -> AgentDef:
    """The definition an agent runs with: its own, with what it inherits, under the locks.

    The version stays the stored one's. Definitions that follow nothing, below levels that lock
    nothing, come back as they are.

    Args:
        agent: The stored definition.
        app: What its application sets (``of_application``).
        system_level: Another system level than the one in force (a preview).

    Returns:
        The effective definition.
    """
    from evokai.agents.definitions import CapabilityUse

    sys_level = _system if system_level is None else system_level
    if not agent.inherit and not app.locked and not sys_level.locked:
        return agent
    out = agent
    used = {
        *(CAPABILITY + name for name in agent.capabilities),
        *app.values,
        *app.locked,
        *sys_level.values,
        *sys_level.locked,
    }
    for s in agent_settings():
        if s.group == "capabilities" and s.id not in used:
            continue
        inherited = at_application(s, app, system_level=sys_level)
        own = own_of(agent, s)
        if inherited.locked_by and s.id == "model" and inherited.value is not None:
            out = out.model_copy(update={"models": []})  # nothing else for a token to choose
        if inherited.locked_by and s.id == "voice.wait_phrases" and out.voice.fillers:
            out = _put(out, ("voice", "fillers"), {}, blank())
        value = for_agent(agent, s, inherited).value
        if s.by_itself:
            # Their readers go on to the application's value when the agent has none: only a
            # value that does not count is taken out, or lowered.
            if own is None or value == own or (s.merge == "merge" and not inherited.locked_by):
                continue
            value = None if value == inherited.value else value
        elif value == own or (s.path[0] == "knowledge" and agent.knowledge is None):
            continue  # an agent without knowledge bases searches nothing
        if s.id.startswith(CAPABILITY):
            value = CapabilityUse.model_validate(value)
        out = _put(out, _path_of(s), value, blank())
    if out.batch_tool_calls and out.model_settings.get("parallel_tool_calls") is False:
        out = out.model_copy(update={"batch_tool_calls": False})
    return out
