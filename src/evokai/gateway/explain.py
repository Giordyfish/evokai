"""What applies to a person of a gateway, with one tool, and where each thing comes from.

Computed from the rules a real request meets (``evokai.gateway.rules``); no session or key of the
person takes part.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from evokai import policies
from evokai.db import models as m
from evokai.gateway import mcp_servers, model_rules, profiles, rules, skills
from evokai.identity.models import GatewayPerson

From = Literal["person", "profile", "tool", "gateway", "system", "default", "several"]
"""``several``: more than one level adds to it, or limits it."""

SETTINGS = {
    "topics": ("scope", "deny", "scope"),
    "commands": ("tools", "commands", "tools.policy"),
    "hosts": ("tools", "egress_allow", "tools.egress"),
    "links": ("links", "allow", "output.links"),
    "max_chars": ("input", "max_chars", "input.size"),
    "requests_per_minute": ("abuse", "requests_per_minute", "abuse.rate"),
    "instructions": ("gateway", "instructions", "gateway.instructions"),
}
"""Where a policy keeps each field of a rule, and the control that uses it."""


@dataclass(frozen=True)
class Level:
    """One place where something is said."""

    where: From
    name: str
    """The profile's name, or empty."""
    said: dict[str, Any]
    """In the words of a rule, the controls one by one (``controls.input.size``)."""


def _words(own: rules.Rules) -> dict[str, Any]:
    out = own.stored()
    out |= {f"controls.{c}": mode for c, mode in out.pop("controls", {}).items()}
    if "supervisor" in out:
        out["supervisor"] = out["supervisor"].get("mode", "off")
    return out


def _of_policy(raw: Any) -> dict[str, Any]:
    """A security policy in the words of a rule.

    Returns:
        Only what it says.
    """
    said = raw if isinstance(raw, dict) else raw.model_dump(exclude_none=True) if raw else {}
    every, modes = said.get("mode"), said.get("modes") or {}
    out: dict[str, Any] = {}
    level = ((said.get("pii") or {}).get("model") or {}).get("level")
    mode = modes.get("pii.model") or every
    if mode is not None or level is not None:
        out["level"] = "off" if mode in {"off", "monitor"} else level or "basic"
    if (mode := modes.get("input.secrets") or every) is not None:
        out["secrets"] = mode == "enforce"
    for control in rules.RULED:
        if (mode := modes.get(control) or every) is not None:
            out[f"controls.{control}"] = mode
    for field, (group, key, _) in SETTINGS.items():
        if (value := (said.get(group) or {}).get(key)) is not None:
            out[field] = value
    if mode := ((said.get("gateway") or {}).get("supervisor") or {}).get("mode"):
        out["supervisor"] = mode
    return out


def _row(field: str, value: Any, levels: list[Level], *, locked: bool = False) -> dict[str, Any]:
    """One thing that applies.

    Returns:
        field, value, from, name, locked, and others: what the other levels say (from, name,
        value, and nearer: it comes before the one that applies, and a lock or a minimum held).
    """
    said = [(x, x.said[field]) for x in levels if field in x.said]
    at = next((i for i, (_, v) in enumerate(said) if v == value), None)
    where: From = said[at][0].where if at is not None else "several" if said else "default"
    return {
        "field": field,
        "value": value,
        "from": where,
        "name": said[at][0].name if at is not None else "",
        "locked": locked,
        "others": [
            {"from": x.where, "name": x.name, "value": v, "nearer": at is None or i < at}
            for i, (x, v) in enumerate(said)
            if i != at
        ],
    }


def of(guard: Any, gw: m.Application, person: GatewayPerson, tool: str) -> dict[str, Any]:
    """What applies to a person when they use a tool.

    Args:
        guard: The guard.
        gw: The gateway.
        person: Who.
        tool: The tool.

    Returns:
        profiles (id, name, group: the one that gives it, null when it was given by hand), rows
        (``_row``: use, models, the caps, what is hidden, the controls and their lists), skills
        (name, from, profile), mcp (new and rules: a ``_row`` each; null while the gateway does not
        list the servers) and modelRules (the names of the rules on models that may concern them).
    """
    settings = gw.gateway or {}
    given = profiles.given(settings, person)
    alone = rules.of_person(person.rules)
    policy = rules.policy(guard, gw, person, tool)
    levels = [
        Level("person", "", _words(alone)),
        *(Level("profile", p.name, _words(p.rules)) for p, _ in given),
        Level("tool", "", _words(rules.of_tool(settings, tool))),
        Level("gateway", "", _of_policy(gw.security)),
        Level("system", "", _of_policy(policies.system().security)),
    ]
    use = [
        Level(x.where, x.name, {"use": said})
        for x in levels
        if (said := (x.said.get("tools") or {}).get(tool)) is not None
    ]
    if tool in (settings.get("blocked_tools") or []):
        use.append(Level("gateway", "", {"use": "block"}))
    models = [
        Level("profile", p.name, {"models": p.models}) for p, _ in given if p.models is not None
    ]
    if gw.allowed_models:
        models.append(Level("gateway", "", {"models": list(gw.allowed_models)}))
    capped = {k: settings[k] for k in ("tokens_per_day", "tokens_per_month") if settings.get(k)}
    caps = [*levels, Level("gateway", "", capped)]
    whole, locked = rules.full(policy), set(policy.locked)
    rows = [
        _row("use", "block" if rules.blocked(settings, person, tool) else "allow", use),
        _row("models", profiles.models(gw, person), models),
        *(_row(f, rules.cap(settings, person, f), caps) for f in capped_fields()),
        _row("level", whole["level"], levels, locked="pii.model" in locked),
        _row("secrets", whole["secrets"], levels, locked="input.secrets" in locked),
        *(
            _row(f"controls.{c}", mode, levels, locked=c in locked)
            for c, mode in whole["controls"].items()
        ),
        *(_row(f, whole[f], levels, locked=c in locked) for f, (_, _, c) in SETTINGS.items()),
        _row("supervisor", whole["supervisor"]["mode"], levels),
    ]
    return {
        "profiles": [{"id": p.id, "name": p.name, "group": group} for p, group in given],
        "rows": rows,
        "skills": _skills(settings, person, alone, given),
        "mcp": _servers(settings, person, given),
        "modelRules": [r["name"] for r in model_rules.for_computer(settings, person)],
    }


def capped_fields() -> tuple[str, str]:
    """The caps a person has.

    Returns:
        Their fields.
    """
    return ("tokens_per_day", "tokens_per_month")


def _skills(
    settings: dict[str, Any], person: Any, alone: rules.PersonRules, given: list[Any]
) -> list[dict[str, Any]]:
    out = []
    for name, s in skills.of(settings).for_person(settings, person).items():
        by = next((p.name for p, _ in given if name in (p.rules.skills or [])), "")
        where = "gateway" if s.everyone else "person" if name in (alone.skills or []) else "profile"
        out.append({"name": name, "from": where, "profile": by if where == "profile" else ""})
    return out


def _servers(settings: dict[str, Any], person: Any, given: list[Any]) -> dict[str, Any] | None:
    gateway = mcp_servers.of(settings)
    if not gateway.inventory:
        return None
    levels = [
        Level("profile", p.name, {**p.mcp.rules, **({"new": p.mcp.new} if p.mcp.new else {})})
        for p, _ in given
        if p.mcp is not None
    ]
    levels.append(Level("gateway", "", {**gateway.rules, "new": gateway.new}))
    said = profiles.servers(settings, person)
    return {
        "new": _row("new", said.new, levels),
        "rules": [_row(key, said.rules[key], levels) for key in sorted(said.rules)],
    }
