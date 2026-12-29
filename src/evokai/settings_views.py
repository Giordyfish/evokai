"""The inherited settings for the console and the API: what applies, where from, and changing it.

``evokai.inheritance`` says what a setting is and how it resolves. Here: the view of a level (the
system or an application) with its agents, what a change would do before it is saved, the change
itself and making agents follow their application.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from evokai import inheritance, policies
from evokai.agents.definitions import AgentDef
from evokai.core.errors import AppError, BadRequest
from evokai.grants import Grants, grants_of, normalize_name, system_grants
from evokai.guard.config import SecurityPolicy, resolve
from evokai.inheritance import (
    CAPABILITY,
    EVERY,
    EXCEPT,
    GRANT,
    Level,
    Resolved,
    Setting,
    SettingsPart,
    at_application,
    at_system,
    find,
    follows,
    for_agent,
    level,
    of_application,
    own_of,
    own_value,
    resolve_agent,
    start,
)
from evokai.llm.catalog import matches
from evokai.privacy import residency_allows
from evokai.protection import DataProtection, protection

_NOTHING = inheritance.EMPTY


class SettingsChange(BaseModel):
    """A change of what a level sets."""

    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    """Setting id to value; null goes back to inheriting. A setting left out stays as it is."""
    locked: list[str] | None = None
    """Every setting this level locks for the ones below; left out, the locks stay."""


class SaveSettings(SettingsChange):
    """A change to save."""

    note: str | None = Field(default=None, max_length=500)
    """Why it changes (kept with the policy version)."""


class PreviewSettings(SettingsChange):
    """A change to look at before it is saved, with the policy's other parts when they change."""

    note: str | None = Field(default=None, max_length=500)
    security: SecurityPolicy | None = None
    """The whole new security part, when it changes too."""
    data_protection: DataProtection | None = None
    """The whole new data protection part, when it changes too."""


class Follow(BaseModel):
    """Which agents follow the application, for which settings."""

    model_config = ConfigDict(extra="forbid")
    agents: list[str] | Literal["*"]
    ids: list[str] | Literal["*"] = "*"


# The view


@cache
def _schema(id_: str) -> dict[str, Any] | None:
    """The JSON Schema of a map's value, so a form can be drawn from it.

    Returns:
        The schema (of ``config`` for a capability), or None for a setting that is not a map.
    """
    if id_.startswith(CAPABILITY):
        from evokai.capabilities.registry import schema

        return schema(id_.removeprefix(CAPABILITY))
    if id_ == "model_settings":
        from evokai.llm.policy import settings_schema

        return settings_schema()
    if id_ == "markup":
        from evokai.audio.speech.markup import MarkupDef

        return MarkupDef.model_json_schema()
    if id_ == "voice.wait_phrases":
        from evokai.audio.speech.waiting import WaitPhrasesDef

        return WaitPhrasesDef.model_json_schema()
    if id_ == "caps":
        from evokai.core.caps import CapsSpec

        return CapsSpec.model_json_schema()
    return None


def _shown(svc: Any, *, set_ids: Iterable[str], system: bool) -> list[Setting]:
    """The settings a level's view lists.

    Every one of a fixed id; a capability when the deployment offers it (or something sets it);
    the permissions' defaults on the system only.

    Returns:
        Settings.
    """
    from evokai.capabilities.registry import offered

    named = set(set_ids)
    out = [
        s
        for s in inheritance.settings().values()
        if s.group != "capabilities"
        or s.id in named
        or offered(s.id.removeprefix(CAPABILITY), svc.settings.capabilities)
    ]
    if system:
        ids = dict.fromkeys([*_permissions(), *sorted(k for k in named if k.startswith(GRANT))])
        out += [find(k) for k in ids]
    return out


@cache
def _permissions() -> tuple[str, ...]:
    """The permissions every deployment has, by id (servers, skills, models are its own).

    Returns:
        Setting ids.
    """
    from evokai import grants as g

    fixed: dict[str, Iterable[str]] = {
        g.CHANNEL: g.CHANNELS,
        g.VOICE: g.VOICE_ENGINES,
        g.CLIENT: (*g.CLIENT_TOOLS, g.CLIENT_SESSION),
        g.KNOWLEDGE: (g.KNOWLEDGE_ALL,),
        g.WORKFLOW: g.WORKFLOW_ITEMS,
        g.CODE: g.CODE_ITEMS,
        g.ATTACHMENTS: g.ATTACHMENT_ITEMS,
        g.OPENAI: g.OPENAI_ITEMS,
        g.BUILTIN: g.BUILTIN_KINDS,
        g.CONNECTION: g.CONNECTION_ITEMS,
    }
    return tuple(f"{GRANT}{kind}:{name}" for kind, names in fixed.items() for name in names)


def item_view(s: Setting, app: Any = None) -> dict[str, Any]:
    """A setting as a level sees it: the system's (no application), or an application's.

    Returns:
        The setting's description, the value of each level (null where a level sets none), what
        applies here, where it comes from, what it would be without this level's own value, and
        which level locks it.
    """
    lv = inheritance.system()
    own = own_value(app, s) if app is not None else None
    above = at_system(s) if app is not None else start(s)
    here = (
        at_application(
            s,
            Level({s.id: own}, of_application(app).locked),
        )
        if app is not None
        else at_system(s)
    )
    held = inheritance.held_elsewhere(
        s, {"model_settings": _own_options(app)}, above if app is not None else here
    )
    out: dict[str, Any] = {
        "id": s.id,
        "group": s.group,
        "scope": s.scope,
        "kind": s.kind,
        "merge": s.merge,
        "lock": s.lock,
        "default": start(s).value,
        "system": lv.values.get(s.id),
        "application": own,
        "inherited": above.value,
        "effective": here.value,
        "source": here.source,
        "lockedBy": here.locked_by,
    }
    more = {
        "options": list(s.options) if s.options else None,
        "min": s.min,
        "max": s.max,
        "unit": s.unit,
        "schema": _schema(s.id),
        "held": held or None,
    }
    return out | {k: v for k, v in more.items() if v is not None}


def _own_options(app: Any) -> Any:
    """The ``model_settings`` a level itself sets.

    Returns:
        The application's (the system's with none), or None.
    """
    s = find("model_settings")
    return inheritance.system().values.get(s.id) if app is None else own_value(app, s)


def agent_value(agent: AgentDef, s: Setting, inherited: Resolved) -> dict[str, Any]:
    """A setting of an agent.

    Returns:
        ``own`` (null when the definition says nothing), ``inherits``, ``inherited``,
        ``effective``, ``source``, ``lockedBy``, ``ignored`` (its own value does not count, or
        not in full, because of a lock) and, when there are any, ``held``: its other fields that
        decide the same thing and do not count either.
    """
    own, inherits = own_of(agent, s), follows(agent, s)
    r = for_agent(agent, s, inherited)
    held = inheritance.agent_held(agent, s, inherited)
    return {
        "own": None if inherits and own == s.default else own,
        "inherits": inherits,
        "inherited": inherited.value,
        "effective": r.value,
        "source": r.source,
        "lockedBy": inherited.locked_by,
        "ignored": bool(held)
        or bool(inherited.locked_by and not inherits and own != s.default and r.value != own),
        **({"held": held} if held else {}),
    }


def stored_agent(record: Any) -> AgentDef:
    """An agent's definition as it is stored, without what it inherits.

    Returns:
        The definition.
    """
    return AgentDef.model_validate({**record.definition, "version": record.version})


async def application_view(svc: Any, app: Any) -> dict[str, Any]:
    """What an application sets and inherits, and each of its agents.

    Returns:
        version (of its policy), locked (its own locks), items and agents.
    """
    records = await svc.store.agents.active_all(app.id)
    agents = [stored_agent(r) for r in records]
    mine, above = of_application(app), inheritance.system()
    named = {*mine.values, *mine.locked, *above.values, *above.locked}
    named |= {CAPABILITY + c for a in agents for c in a.capabilities}
    shown = _shown(svc, set_ids=named, system=False)
    of_agents = [(s, at_application(s, mine)) for s in shown if s.scope == "agent"]
    latest = await svc.store.policies.latest(app.id)
    return {
        "version": latest.number if latest else 0,
        "locked": sorted(mine.locked),
        "items": [item_view(s, app) for s in shown],
        "agents": [
            {
                "name": a.name,
                "inherit": list(a.inherit),
                "items": {s.id: agent_value(a, s, r) for s, r in of_agents},
            }
            for a in agents
        ],
    }


def system_view(svc: Any) -> dict[str, Any]:
    """What the system sets for every application and agent.

    Returns:
        version (of the system policy), locked, items, no agents, and models (the known ones
        this deployment allows, to choose from).
    """
    from evokai.llm.prices import known_models

    lv = inheritance.system()
    shown = _shown(svc, set_ids={*lv.values, *lv.locked}, system=True)
    return {
        "version": policies.system().version,
        "locked": sorted(lv.locked),
        "items": [item_view(s) for s in shown],
        "agents": [],
        "models": [n for n in known_models() if svc.catalog.allowed(n)],
    }


# A change


def _checked(values: Mapping[str, Any]) -> dict[str, Any]:
    """The values of a change, each checked (null stays).

    Returns:
        Setting id to value.

    Raises:
        BadRequest: An unknown setting, or a value it does not take (400 ``invalid_setting``).
    """
    out: dict[str, Any] = {}
    for id_, value in values.items():
        find(id_)
        try:
            out[id_] = None if value is None else inheritance.checked(id_, value)
        except ValueError as e:
            raise BadRequest(f"{id_}: {_reason(e)}", code="invalid_setting") from e
    return out


def _reason(e: ValueError) -> str:
    errors = getattr(e, "errors", None)
    return str(errors()[0]["msg"]) if callable(errors) else str(e)


def part_after(
    before: Mapping[str, Any] | SettingsPart | None, body: SettingsChange, *, system: bool
) -> SettingsPart:
    """A level's ``settings`` part after a change.

    Args:
        before: The part as it is.
        body: The change.
        system: The system's part (an application's keeps only what agents inherit: its own
            settings stay on the application).

    Returns:
        The part.

    Raises:
        BadRequest: An unknown setting, a value it does not take, or a lock on a setting that
            has no value to hold (400 ``lock_without_value``).
    """
    now = level(before)
    values = dict(now.values)
    for id_, value in _checked(body.values).items():
        if not system and not in_part(find(id_)):
            continue
        if value is None:
            values.pop(id_, None)
        else:
            values[id_] = value
    locked = sorted(set(now.locked if body.locked is None else body.locked))
    for id_ in locked:
        s = find(id_)
        if s.lock == "none" or (not system and s.scope != "agent"):
            raise BadRequest(f"{id_} cannot be locked here.", code="not_lockable")
    if system and "currency" in values:
        from evokai.core.caps import check_currency

        try:
            check_currency(values["currency"], values.get("exchange_rate"))
        except ValueError as e:
            raise BadRequest(str(e), code="currency") from None
    return SettingsPart.model_construct(values=values, locked=locked)


def in_part(s: Setting) -> bool:
    """Whether an application's own value of a setting lives in its policy's ``settings`` part.

    Returns:
        False for the application's own settings and the three kept in its defaults.
    """
    return s.scope == "agent" and not s.by_itself


def own_fields(body: SettingsChange) -> dict[str, Any]:
    """The part of a change that is the application's own settings, as ``PATCH`` names them.

    Returns:
        Field to value.

    Raises:
        BadRequest: A permission (``PATCH /v1/admin/grants`` changes an application's).
    """
    out: dict[str, Any] = {}
    for id_, value in _checked(body.values).items():
        s = find(id_)
        if s.group == "grants":
            raise BadRequest(
                "An application's permissions are changed with /v1/admin/grants; here the "
                "system sets their defaults.",
                code="invalid_setting",
            )
        if not in_part(s):
            out[s.stored_as or s.id] = value
    if "currency" in out:
        if out["currency"] is None:
            out.update(currency="USD", exchange_rate=None)
        elif out["currency"] == "USD":
            out["exchange_rate"] = 1.0  # chosen, not just never set
    return out


@dataclass(frozen=True)
class _App:
    """An application as a preview reads it: its row with some fields changed."""

    row: Any
    changes: Mapping[str, Any]

    def __getattr__(self, name: str) -> Any:
        """A changed field, else the row's.

        Returns:
            The value.
        """
        return self.changes[name] if name in self.changes else getattr(self.row, name)


def check_lock_values(app: Level, sys_level: Level) -> None:
    """A model or caps can be locked only where a level sets them: Evokai has no value to hold.

    Raises:
        BadRequest: 400 ``lock_without_value``.
    """
    model = find("model")
    if "model" in sys_level.locked and at_system(model, system_level=sys_level).value is None:
        raise BadRequest("Set the model before locking it.", code="lock_without_value")
    if "caps" in sys_level.locked and not sys_level.values.get("caps"):
        raise BadRequest("Set the caps before locking them.", code="lock_without_value")
    r = at_application(model, app, system_level=sys_level)
    if "model" in app.locked and r.value is None:
        raise BadRequest("Set the model before locking it.", code="lock_without_value")


class InheritedNotAllowed(AppError):
    """A change that would give agents a model their application may not use."""

    def __init__(self, problems: list[str]) -> None:
        """Hold the problems.

        Args:
            problems: One line per agent and model.
        """
        super().__init__(
            "Some agents would inherit what their application is not allowed: "
            + "; ".join(problems[:10])
            + ".",
            code="inherited_not_allowed",
            status=400,
        )
        self.extra = {"problems": problems}


def model_problems(svc: Any, app: Any, grants: Grants, agent: AgentDef) -> list[str]:
    """Why an agent's effective models could not be called.

    The deployment's allow-list, the application's, its permissions and its data protection: what
    is checked again at every call.

    Args:
        svc: The services.
        app: The application.
        grants: Its permissions.
        agent: The effective definition.

    Returns:
        One line per problem.
    """
    out = []
    rules = protection(app)
    for name in dict.fromkeys((agent.model, *agent.fallbacks)):
        primary = name == agent.model
        granted = grants.model(name)
        if not svc.catalog.allowed(name):
            out.append(f"{name} is not allowed on this deployment")
        elif app.allowed_models and not matches(app.allowed_models, name):
            out.append(f"{name} is not among the application's models")
        elif granted == "off" or (primary and granted != "any"):
            out.append(f"{name} is not granted" + (" as primary" if primary else ""))
        elif not residency_allows(rules, name, svc.settings.aws_region):
            out.append(f"{name} is outside the application's data protection")
    return out


async def check_models(svc: Any, app: Any, after: Level, sys_after: Level) -> None:
    """Refuse a change that gives an agent of an application a model it may not call.

    Only agents whose effective models the change touches are checked.

    Raises:
        InheritedNotAllowed: 400 ``inherited_not_allowed``, with ``problems``.
    """
    before = of_application(app)
    problems: list[str] = []
    grants: Grants | None = None
    for record in await svc.store.agents.active_all(app.id):
        agent = stored_agent(record)
        new = resolve_agent(agent, after, system_level=sys_after)
        old = resolve_agent(agent, before)
        if (new.model, new.fallbacks) == (old.model, old.fallbacks):
            continue
        if grants is None:
            grants = await _grants(svc, app, sys_after)
        problems += [f"{agent.name}: {p}" for p in model_problems(svc, app, grants, new)]
    if problems:
        raise InheritedNotAllowed(problems)


async def _grants(svc: Any, app: Any, sys_level: Level) -> Grants:
    now = await grants_of(svc.store, app)
    return Grants(now.overrides, now.storage_mode, **system_grants(sys_level))


async def check_application_change(svc: Any, app: Any, changed: Mapping[str, Any]) -> None:
    """The checks of a change of what an application's agents inherit, whatever way it is saved.

    Args:
        svc: The services.
        app: The application as it is.
        changed: The columns that change (``settings``, ``defaults``...). What is not allowed is
            refused by ``check_lock_values`` and ``check_models``.
    """
    after = of_application(_App(app, changed))
    if after == of_application(app):
        return
    check_lock_values(after, inheritance.system())
    await check_models(svc, app, after, inheritance.system())


async def check_system_part(svc: Any, part: SettingsPart | None) -> None:
    """The checks of the system's ``settings`` part, whatever way it is saved.

    The models it sets must be allowed on the deployment, and every agent that would follow them
    must be allowed to call them.

    Raises:
        BadRequest: Something in it is not allowed.
    """
    after = level(part)
    if after == inheritance.system():
        return
    check_lock_values(_NOTHING, after)
    named = [after.values.get("model"), *(after.values.get("fallbacks") or [])]
    if bad := [x for x in named if x and not svc.catalog.allowed(x)]:
        raise BadRequest(f"Model not allowed: {', '.join(bad)}", code="model")
    for app in await svc.store.applications.all():
        await check_models(svc, app, of_application(app), after)


# Before saving


def _changed(
    scope: str, name: str, id_: str, before: Any, after: Any, app: str
) -> list[dict[str, Any]]:
    if before == after:
        return []
    return [
        {
            "scope": scope,
            "application": app,
            "name": name,
            "id": id_,
            "before": before,
            "after": after,
        }
    ]


def _flat(value: Any, prefix: str, out: dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, Mapping):
        for k, v in value.items():
            _flat(v, f"{prefix}.{k}", out)
    elif value is not None:
        out[prefix] = value
    return out


def _policy_rows(
    scope: str, name: str, app: str, before: Mapping[str, Any], after: Mapping[str, Any]
) -> list[dict[str, Any]]:
    return [
        row
        for id_ in dict.fromkeys((*before, *after))
        for row in _changed(scope, name, id_, before.get(id_), after.get(id_), app)
    ]


async def changes(
    svc: Any,
    app: Any,
    body: PreviewSettings,
    *,
    system: bool,
) -> list[dict[str, Any]]:
    """What a change would do to an application and its agents.

    Args:
        svc: The services.
        app: The application.
        body: The change, of the application or (``system``) of the system.
        system: Whose change it is.

    Returns:
        Rows: scope, application (its slug), name, id, before, after.
    """
    sys_before = inheritance.system()
    if system:
        part = part_after(_raw_system(), body, system=True)
        sys_after, new = level(part), app
    else:
        part = part_after(app.settings, body, system=False)
        sys_after, new = sys_before, _App(app, _row_changes(app, own_fields(body), part))
    old_level, new_level = of_application(app), of_application(new)
    out: list[dict[str, Any]] = []
    for s in inheritance.settings().values():
        if s.scope != "application":
            continue
        a = at_application(s, Level({s.id: own_value(app, s)}), system_level=sys_before).value
        b = at_application(s, Level({s.id: own_value(new, s)}), system_level=sys_after).value
        out += _changed("application", app.slug, s.id, a, b, app.slug)
    if system:
        out += await _grant_rows(svc, app, sys_before, sys_after)
    records = await svc.store.agents.active_all(app.id)
    agents = [stored_agent(r) for r in records]
    for s in inheritance.agent_settings():
        x = at_application(s, old_level, system_level=sys_before)
        y = at_application(s, new_level, system_level=sys_after)
        if x == y:
            continue
        for agent in agents:
            a, b = for_agent(agent, s, x).value, for_agent(agent, s, y).value
            out += _changed("agent", agent.name, s.id, a, b, app.slug)
    given = body.model_fields_set
    if "security" in given:
        out += _security_rows(svc, app, agents, body.security, system=system)
    if "data_protection" in given:
        now = policies.system_protection()
        raw = app.data_protection if not system else now.stored() if now else None
        out += _policy_rows(
            "application",
            app.slug,
            app.slug,
            _flat(raw or {}, "data_protection", {}),
            _flat(
                (body.data_protection.stored() if body.data_protection else None) or {},
                "data_protection",
                {},
            ),
        )
    return out


async def _grant_rows(svc: Any, app: Any, before: Level, after: Level) -> list[dict[str, Any]]:
    ids = {
        k
        for lv in (before, after)
        for k in (*lv.values, *lv.locked)
        if k.startswith(GRANT)
        and (before.values.get(k), k in before.locked) != (after.values.get(k), k in after.locked)
    }
    if not ids:
        return []
    a, b = await _grants(svc, app, before), await _grants(svc, app, after)
    out = []
    for id_ in sorted(ids):
        kind, _, name = id_.removeprefix(GRANT).partition(":")
        name = normalize_name(kind, name)
        out += _changed(
            "application", app.slug, id_, a.value(kind, name), b.value(kind, name), app.slug
        )
    return out


def _security_rows(
    svc: Any, app: Any, agents: list[AgentDef], security: SecurityPolicy | None, *, system: bool
) -> list[dict[str, Any]]:
    now = policies.system_security()

    def flat(own: Any, above: Any, agent: Any) -> dict[str, Any]:
        view = resolve(own, agent, disabled=not svc.guard.enabled, system=above).view()
        out = {f"security.{k}": v for k, v in view["modes"].items()}
        return _flat(view["settings"], "security", out)

    out: list[dict[str, Any]] = []
    rows = [("application", app.slug, None), *(("agent", a.name, a.security) for a in agents)]
    for scope, name, own in rows:
        before = flat(app.security, now, own)
        after = flat(app.security if system else security, security if system else now, own)
        out += _policy_rows(scope, name, app.slug, before, after)
    return out


def _raw_system() -> SettingsPart | None:
    return policies.system().settings


def _row_changes(app: Any, fields: Mapping[str, Any], part: SettingsPart) -> dict[str, Any]:
    """The columns of an application a change writes, for a preview.

    Returns:
        Column to value.
    """
    from evokai.api.admin_routes import DEFAULT_KEYS

    defaults = dict(app.defaults or {})
    out: dict[str, Any] = {"settings": part.stored(), "defaults": defaults}
    for key, value in fields.items():
        if key not in DEFAULT_KEYS:
            out[key] = value
        elif value is None:
            defaults.pop(key, None)
        else:
            defaults[key] = value
    return out


async def system_changes(svc: Any, body: PreviewSettings) -> list[dict[str, Any]]:
    """What a change of the system would do to every application and agent.

    Returns:
        Rows (``changes``).
    """
    out: list[dict[str, Any]] = []
    for app in await svc.store.applications.all():
        out += await changes(svc, app, body, system=True)
    return out


def followed(agent: AgentDef, ids: list[str] | Literal["*"]) -> AgentDef:
    """A definition that follows its application for more settings.

    Its own values of them stay saved, so going back finds them.

    Returns:
        The definition (without its new version's hash).
    """
    if ids == EVERY:
        inherit = [EVERY]
    elif EVERY in agent.inherit:
        again = {f"{EXCEPT}{i}" for i in ids}
        inherit = [x for x in agent.inherit if x not in again]
    else:
        inherit = [*agent.inherit, *ids]
    data = agent.model_dump(exclude={"version"})
    return AgentDef.model_validate({**data, "inherit": inherit})
