"""What holds for one tool or one person of a gateway, over the gateway's own policy.

The same rules at every step, the nearest first: the person's, the tool's, the gateway's (its
group of people), then the system policy's defaults. A rule names little: whether personal data is
hidden and how much is looked for, whether secrets are, whether the tool may be used, the token
caps. The system policy's minimums and what it or the gateway locks hold whatever a rule says
(``evokai.guard.config.resolve``).
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from evokai.gateway.tools import TOOLS, ToolId
from evokai.guard.config import Effective

Hide = Literal["off", "basic", "light", "strong"]
SHARED = "data"
"""The gateway's setting with what it shares with people's AI apps (``evokai.data_door``)."""


class Rules(BaseModel):
    """What a tool or a person changes; what is left out stays as the gateway says."""

    model_config = ConfigDict(extra="forbid")
    level: Hide | None = None
    """Personal data: ``off``, or hidden at a level of ``pii.model.level``."""
    secrets: bool | None = None
    """Passwords and access keys: hidden or not."""

    def security(self) -> dict[str, Any]:
        """The rules as a security policy's part.

        Returns:
            ``modes`` and ``pii``, only what is set.
        """
        modes: dict[str, str] = {}
        out: dict[str, Any] = {}
        if self.secrets is not None:
            modes["input.secrets"] = "enforce" if self.secrets else "off"
        if self.level is not None:
            modes["pii.model"] = "off" if self.level == "off" else "enforce"
            if self.level != "off":
                out["pii"] = {"model": {"level": self.level}}
        return {**out, "modes": modes} if modes else out

    def stored(self) -> dict[str, Any]:
        """The rules as they are kept.

        Returns:
            Only what is set.
        """
        return self.model_dump(exclude_none=True)


class PersonRules(Rules):
    """What holds for one person."""

    tools: dict[ToolId, Literal["allow", "block"]] | None = None
    """Tools they may use though the gateway blocks them, or may not."""
    tokens_per_day: int | None = Field(default=None, ge=0)
    """Their daily cap instead of the gateway's; 0: none."""
    tokens_per_month: int | None = Field(default=None, ge=0)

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
    version: str = Field(default="latest", pattern=r"^(latest|hold|\d{1,4}\.\d{1,4}\.\d{1,4})$")
    """The version they install: the newest, none (``hold``: they stay as they are), or this."""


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
    said = (of_person(getattr(person, "rules", None)).tools or {}).get(tool)  # type: ignore[arg-type]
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
    own = getattr(of_person(getattr(person, "rules", None)), field)
    return int(own if own is not None else settings.get(field) or 0)


def policy(
    guard: Any, gw: Any, person: Any = None, tool: str = "", *, sure: bool = True
) -> Effective:
    """The policy of a request: the system's, the gateway's, the tool's, then the person's.

    Args:
        guard: The guard.
        gw: The gateway.
        person: Who asks, when known.
        tool: The tool they use, when known.
        sure: False when the tool only says which one it is, or does not say: then it gets the
            strictest rules of any tool, whatever it says, and never less than the gateway's.

    Returns:
        The policy.
    """
    settings = getattr(gw, "gateway", None) or {}
    said = of_tool(settings, tool) if sure else _strictest(settings, shown(guard.policy(gw)))
    over: dict[str, Any] = {}
    for part in (
        said.security(),
        of_person(getattr(person, "rules", None)).security(),
    ):
        over = {
            **over,
            **part,
            "modes": {**(over.get("modes") or {}), **(part.get("modes") or {})},
        }
    if not over.get("modes"):
        return guard.policy(gw)
    return guard.policy(gw, SimpleNamespace(security=over))


def _strictest(settings: dict[str, Any], base: dict[str, Any]) -> Rules:
    """What hides most among the rules of every tool, where it hides more than the gateway does.

    Returns:
        The rules.
    """
    order = get_args(Hide)
    every = [of_tool(settings, tool) for tool in TOOLS]
    level = max((r.level for r in every if r.level is not None), key=order.index, default=None)
    more = level is not None and order.index(level) > order.index(base["level"])
    return Rules(level=level if more else None, secrets=any(r.secrets for r in every) or None)


def shown(p: Effective) -> dict[str, Any]:
    """What a policy hides, in the words of a rule.

    Returns:
        level, secrets, action (``mask`` or ``refuse``).
    """
    model = p.settings.pii.model if p.settings.pii else None
    level = (model.level if model else None) or "basic"
    action = p.settings.gateway.action if p.settings.gateway else None
    return {
        "level": level if p.enforced("pii.model") else "off",
        "secrets": p.enforced("input.secrets"),
        "action": action or "refuse",
    }
