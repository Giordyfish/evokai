"""What holds for one tool or one person of a gateway, over the gateway's own policy.

The same rules at every step, the nearest first: the person's, their profiles'
(``evokai.gateway.profiles``), the tool's, the gateway's (its group of people), then the system
policy's defaults. A rule names little: whether personal data is
hidden and how much is looked for, whether secrets are, the other controls and their lists, the
instructions added to every conversation, whether the tool may be used, the token caps. The system
policy's minimums and what it or the gateway locks hold whatever a rule says
(``evokai.guard.config.resolve``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from types import SimpleNamespace
from typing import Annotated, Any, Literal, get_args

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from evokai.gateway.actions import AGENT_CONTROLS, mode_of
from evokai.gateway.supervisor import settings_of as supervisor_of
from evokai.gateway.tools import TOOLS, ToolId
from evokai.guard.config import Effective, Mode, SupervisorSettings, merge

Hide = Literal["off", "basic", "light", "strong"]
RULED = ("input.unread", "input.size", "scope", "abuse.rate", *AGENT_CONTROLS)
"""The controls a rule can set, besides personal data and secrets."""
SHARED = "data"
"""The gateway's setting with what it shares with people's AI apps (``evokai.data_door``)."""


def _ruled(control: str) -> str:
    if control not in RULED:
        raise ValueError(f"not a control of a gateway: {control}")
    return control


def _lines(rows: list[str]) -> list[str]:
    return list(dict.fromkeys(x for r in rows if (x := r.strip())))


Control = Annotated[str, AfterValidator(_ruled)]
Lines = Annotated[
    list[Annotated[str, Field(max_length=300)]], Field(max_length=200), AfterValidator(_lines)
]

Names = Annotated[
    list[Annotated[str, Field(max_length=64)]], Field(max_length=100), AfterValidator(_lines)
]
SERVERS_OWN = ("skills",)
"""The parts of a person's rules a computer never sees as such."""


class Rules(BaseModel):
    """What a tool or a person changes; what is left out stays as the gateway says."""

    model_config = ConfigDict(extra="forbid")
    level: Hide | None = None
    """Personal data: ``off``, or hidden at a level of ``pii.model.level``."""
    secrets: bool | None = None
    """Passwords and access keys: hidden or not."""
    controls: dict[Control, Mode] | None = None
    """The mode of each other control a gateway applies."""
    topics: Lines | None = None
    """Topics a request may not mention (``scope``)."""
    commands: Lines | None = None
    """Commands and files a tool may not run or touch (``tools.policy``)."""
    hosts: Lines | None = None
    """The only addresses a tool's actions may reach (``tools.egress``)."""
    links: Lines | None = None
    """The sites the links of an answer may point to (``output.links``)."""
    max_chars: int | None = Field(default=None, ge=1, le=1_000_000)
    """The new text of one request (``input.size``)."""
    requests_per_minute: int | None = Field(default=None, ge=1, le=100_000)
    """Per person (``abuse.rate``)."""
    instructions: str | None = Field(default=None, max_length=8000)
    """What the model is told in every conversation."""
    supervisor: SupervisorSettings | None = None
    """The model asked about the tool's actions."""

    def security(self) -> dict[str, Any]:
        """The rules as a security policy's part.

        Returns:
            ``modes`` and the settings, only what is set.
        """
        modes: dict[str, str] = {}
        out: dict[str, Any] = {}
        if self.secrets is not None:
            modes["input.secrets"] = "enforce" if self.secrets else "off"
        if self.level is not None:
            modes["pii.model"] = "off" if self.level == "off" else "enforce"
            if self.level != "off":
                out["pii"] = {"model": {"level": self.level}}
        modes.update(self.controls or {})
        for group, key, value in (
            ("scope", "deny", self.topics),
            ("tools", "commands", self.commands),
            ("tools", "egress_allow", self.hosts),
            ("links", "allow", self.links),
            ("input", "max_chars", self.max_chars),
            ("abuse", "requests_per_minute", self.requests_per_minute),
            ("gateway", "instructions", self.instructions),
        ):
            if value is not None:
                out.setdefault(group, {})[key] = value
        if self.supervisor and (said := self.supervisor.model_dump(exclude_none=True)):
            out.setdefault("gateway", {})["supervisor"] = said
        return {**out, "modes": modes} if modes else out

    def stored(self) -> dict[str, Any]:
        """The rules as they are kept.

        Returns:
            Only what is set.
        """
        return {k: v for k, v in self.model_dump(exclude_none=True).items() if v != {}}


class PersonRules(Rules):
    """What holds for one person."""

    tools: dict[ToolId, Literal["allow", "block"]] | None = None
    """Tools they may use though the gateway blocks them, or may not."""
    tokens_per_day: int | None = Field(default=None, ge=0)
    """Their daily cap instead of the gateway's; 0: none."""
    tokens_per_month: int | None = Field(default=None, ge=0)
    skills: Names | None = None
    """The company's skills they get besides those for everyone (``evokai.gateway.skills``)."""

    def for_computer(self) -> dict[str, Any]:
        """The rules a computer applies by itself.

        A computer refuses all the rules at a word it does not know: what the server works out for
        it (``SERVERS_OWN``) is left out here.

        Returns:
            Only what is set.
        """
        return {k: v for k, v in self.stored().items() if k not in SERVERS_OWN}

    def stored(self) -> dict[str, Any]:
        """The rules as they are kept.

        Returns:
            Only what is set.
        """
        return {k: v for k, v in super().stored().items() if v != {}}


class DesktopRules(BaseModel):
    """What a gateway decides for the computers that join it (``evokai.gateway.desktops``)."""

    model_config = ConfigDict(extra="forbid")
    company: str = Field(default="", max_length=80)
    """Who decides, as people read it on their computer (default: this server's address)."""
    pause: bool = True
    """People may pause the protection, or let a tool through."""
    chats: Literal["choice", "on", "off"] = "choice"
    """The chat apps: the person chooses, always read, or never."""
    version: str = Field(
        default="person", pattern=r"^(person|latest|hold|\d{1,4}\.\d{1,4}\.\d{1,4})$"
    )
    """Who decides the version: each person, or the company: the newest by itself (``latest``), none
    (``hold``: they stay as they are), or this one."""


def _of(raw: Any, kind: type[Rules]) -> Rules:
    try:
        return kind.model_validate(raw or {})
    except ValueError:  # written by a newer version: what this one cannot read does not apply
        return kind()


def of_tool(settings: dict[str, Any], tool: str) -> Rules:
    """A gateway's rules for a tool.

    Returns:
        The rules.
    """
    return _of((settings.get("tool_rules") or {}).get(tool), Rules)


def of_person(raw: Any) -> PersonRules:
    """A person's rules.

    Returns:
        The rules.
    """
    rules = _of(raw, PersonRules)
    return rules if isinstance(rules, PersonRules) else PersonRules()


def own(settings: dict[str, Any], person: Any) -> PersonRules:
    """What holds for a person on a gateway: their own rules, over those of their profiles.

    Returns:
        The rules.
    """
    from evokai.gateway import profiles

    return profiles.rules_of(settings, person, of_person(getattr(person, "rules", None)))


def of_desktops(settings: dict[str, Any]) -> DesktopRules:
    """What a gateway decides for its computers.

    Returns:
        The rules (the defaults when nothing valid is stored).
    """
    try:
        return DesktopRules.model_validate(settings.get("desktop") or {})
    except ValueError:
        return DesktopRules()


def blocked(settings: dict[str, Any], person: Any, tool: str) -> bool:
    """Whether a person may not use a tool.

    Returns:
        True when it is blocked for them.
    """
    said = (own(settings, person).tools or {}).get(tool)  # type: ignore[arg-type]
    if said is not None:
        return said == "block"
    return tool in (settings.get("blocked_tools") or [])


def any_blocked(settings: dict[str, Any], person: Any) -> bool:
    """Whether there is a tool a person may not use.

    Returns:
        True when one is blocked for them.
    """
    return any(blocked(settings, person, tool) for tool in TOOLS)


def cap(settings: dict[str, Any], person: Any, field: str) -> int:
    """A person's token cap.

    Args:
        settings: The gateway's.
        person: Whose.
        field: ``tokens_per_day`` or ``tokens_per_month``.

    Returns:
        The cap (0: none).
    """
    said = getattr(own(settings, person), field)
    return int(said if said is not None else settings.get(field) or 0)


def policy(
    guard: Any,
    gw: Any,
    person: Any = None,
    tool: str = "",
    *,
    sure: bool = True,
    named: bool = False,
) -> Effective:
    """The policy of a request: the system's, the gateway's, the tool's, then the person's.

    A person's profiles count with their own rules (``own``).

    Args:
        guard: The guard.
        gw: The gateway.
        person: Who asks, when known.
        tool: The tool they use, when known.
        sure: False when the tool only says which one it is, or does not say: then it gets the
            strictest rules of any tool, whatever it says, and never less than the gateway's.
        named: The request itself names the tool: its rules count where they ask for more than
            the gateway's, and take nothing away.

    Returns:
        The policy.
    """
    settings = getattr(gw, "gateway", None) or {}
    if sure and not named:
        said = of_tool(settings, tool)
    else:
        said = _strictest(settings, guard.policy(gw), (tool,) if sure else TOOLS)
    over: dict[str, Any] = {}
    for part in (
        said.security(),
        own(settings, person).security(),
    ):
        over = merge(over, part)
    found = guard.policy(gw, SimpleNamespace(security=over)) if over else guard.policy(gw)
    words = (getattr(guard, "words_in", {}).get(tool) if sure else None) or getattr(
        guard, "words", None
    )
    return replace(found, words=words) if words else found


_MODES = ("off", "monitor", "enforce")
_NOWHERE = "nowhere.invalid"
"""The only address left when two lists of allowed ones have none in common."""


def _common(lists: list[list[str]]) -> list[str] | None:
    """The addresses every list allows.

    Returns:
        Them; None without a list.
    """
    lists = [x for x in lists if x]
    if not lists:
        return None
    return [h for h in lists[0] if all(h in x for x in lists[1:])] or [_NOWHERE]


def _strictest(settings: dict[str, Any], p: Effective, tools: Iterable[str]) -> Rules:
    """What holds most among the rules of some tools, where it holds more than the gateway's.

    Returns:
        The rules.
    """
    base = shown(p)
    order = get_args(Hide)
    every = [of_tool(settings, tool) for tool in tools]
    level = max((r.level for r in every if r.level is not None), key=order.index, default=None)
    more = level is not None and order.index(level) > order.index(base["level"])
    s = p.settings
    controls: dict[str, Mode] = {}
    for r in every:
        for control, mode in (r.controls or {}).items():
            if _MODES.index(mode) > _MODES.index(controls.get(control) or applied(p, control)):
                controls[control] = mode
    topics = [t for r in every for t in r.topics or []]
    commands = [c for r in every for c in r.commands or []]
    hosts = [r.hosts for r in every if r.hosts]
    links = [r.links for r in every if r.links]
    sizes = [r.max_chars for r in every if r.max_chars]
    rates = [r.requests_per_minute for r in every if r.requests_per_minute]
    asked = [r.supervisor for r in every if r.supervisor and r.supervisor.mode not in (None, "off")]
    asked.sort(key=lambda a: _MODES.index(a.mode or "off"))
    return Rules.model_validate({
        "level": level if more else None,
        "secrets": any(r.secrets for r in every) or None,
        "controls": controls or None,
        "topics": list(dict.fromkeys([*((s.scope and s.scope.deny) or ()), *topics]))
        if topics
        else None,
        "commands": list(dict.fromkeys([*((s.tools and s.tools.commands) or ()), *commands]))
        if commands
        else None,
        "hosts": _common([list(s.tools.egress_allow or ()) if s.tools else [], *hosts])
        if hosts
        else None,
        "links": _common([list(s.links.allow or ()) if s.links else [], *links]) if links else None,
        "max_chars": min([*sizes, *([s.input.max_chars] if s.input and s.input.max_chars else [])])
        if sizes
        else None,
        "requests_per_minute": min([
            *rates,
            *([s.abuse.requests_per_minute] if s.abuse and s.abuse.requests_per_minute else []),
        ])
        if rates
        else None,
        "supervisor": asked[-1] if asked and not supervisor_of(p) else None,
    })


def shown(p: Effective) -> dict[str, Any]:
    """What a policy hides, in the words of a rule.

    Returns:
        level, secrets, action (``mask`` or ``refuse``), controls (the others that are on),
        supervisor (its mode, when a model is asked about the actions).
    """
    model = p.settings.pii.model if p.settings.pii else None
    level = (model.level if model else None) or "basic"
    action = p.settings.gateway.action if p.settings.gateway else None
    return {
        "level": level if p.enforced("pii.model") else "off",
        "secrets": p.enforced("input.secrets"),
        "action": action or "refuse",
        "controls": {c: mode for c in RULED if (mode := applied(p, c)) != "off"},
        "supervisor": asked.mode if (asked := supervisor_of(p)) else None,
    }


def applied(p: Effective, control: str) -> Mode:
    """How a gateway applies a control.

    Returns:
        Its mode.
    """
    if control in AGENT_CONTROLS:
        return mode_of(p, control)
    idle = control == "scope" and not (p.settings.scope and p.settings.scope.deny)
    return "off" if idle and p.sources.get(control) == "default" else p.mode(control)


def full(p: Effective) -> dict[str, Any]:
    """A policy in the words of a rule, everything said.

    Returns:
        The fields of :class:`Rules`.
    """
    s = p.settings
    hides = shown(p)
    asked = s.gateway.supervisor if s.gateway else None
    return {
        "level": hides["level"],
        "secrets": hides["secrets"],
        "controls": {c: applied(p, c) for c in RULED},
        "topics": list((s.scope.deny if s.scope else None) or []),
        "commands": list((s.tools.commands if s.tools else None) or []),
        "hosts": list((s.tools.egress_allow if s.tools else None) or []),
        "links": list((s.links.allow if s.links else None) or []),
        "max_chars": s.input.max_chars if s.input else None,
        "requests_per_minute": s.abuse.requests_per_minute if s.abuse else None,
        "instructions": (s.gateway.instructions if s.gateway else None) or "",
        "supervisor": {
            "mode": "off",
            "rules": "",
            "when": "risky",
            "model": "",
            **(asked.model_dump(exclude_none=True) if asked else {}),
        },
    }
