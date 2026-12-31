"""Profiles: the settings of a gateway for a role or a department, given to several people at once.

A profile holds what a person's own rules may (``evokai.gateway.rules``), and the models and the MCP
servers too. It is given by hand, to the people it names, or by the groups of the company's
directory, as the sign-in or the directory's provisioning last said them
(``evokai.identity.directory``).

It stands between a tool's rules and the person's own: system, gateway, tool, **profiles**, person.
Somebody with two profiles gets both; where both say something about the same thing, **the one that
comes first in the gateway's list wins**, whatever gave it. Skills add up. What the system policy or
the gateway locks, and the system's minimums, hold over a profile as over a person's rules.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from evokai.gateway import mcp_servers
from evokai.gateway.rules import PersonRules
from evokai.gateway.tools import TOOLS
from evokai.guard.config import merge

SETTING = "profiles"
"""The gateway's setting with its profiles, the first one first."""
MAX_PROFILES = 50


def _names(rows: list[str]) -> list[str]:
    return list(dict.fromkeys(x for r in rows if (x := r.strip())))


Group = Annotated[str, Field(max_length=300)]


class ProfileServers(BaseModel):
    """What a profile decides about the MCP servers of its people's tools."""

    model_config = ConfigDict(extra="forbid")
    new: mcp_servers.Decision | None = None
    """For a server nobody decided about."""
    rules: dict[mcp_servers.ServerKey, mcp_servers.Decision] = Field(
        default_factory=dict, max_length=200
    )


class GatewayProfile(BaseModel):
    """What holds for the people of a role or a department."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9_-]+$")
    """It stays the same when the name changes."""
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    groups: Annotated[list[Group], AfterValidator(_names)] = Field(
        default_factory=list, max_length=50
    )
    """Groups of the company's directory (their id, or their name) whose people get it."""
    people: list[Annotated[str, Field(max_length=64)]] = Field(
        default_factory=list, max_length=2_000
    )
    """The people it is given to by hand (the ids of their gateway keys)."""
    rules: PersonRules = Field(default_factory=PersonRules)
    models: list[Annotated[str, Field(min_length=1, max_length=200)]] | None = Field(
        default=None, max_length=50
    )
    """The models they may use, in place of the gateway's list; empty: any; None: the gateway's."""
    mcp: ProfileServers | None = None

    def stored(self) -> dict[str, Any]:
        """The profile as it is kept.

        Returns:
            Only what is set.
        """
        said = self.model_dump(exclude_defaults=True, exclude={"rules"})
        return {**said, **({"rules": own} if (own := self.rules.stored()) else {})}


def _raw(settings: Any) -> list[dict[str, Any]]:
    rows = (settings or {}).get(SETTING) or []
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _read(raw: dict[str, Any]) -> GatewayProfile:
    """A stored profile.

    Returns:
        It. One this version cannot read may have forbidden anything: its people use no tool.
    """
    try:
        return GatewayProfile.model_validate(raw)
    except ValidationError:
        return GatewayProfile(
            id="unreadable",
            name=str(raw.get("name") or "?")[:80],
            rules=PersonRules.model_validate({"tools": dict.fromkeys(TOOLS, "block")}),
        )


def of(settings: Any) -> list[GatewayProfile]:
    """A gateway's profiles, in order.

    Returns:
        Them.
    """
    return [_read(r) for r in _raw(settings)]


def readable(settings: Any) -> bool:
    """Whether this version can read every profile.

    Returns:
        False when one was written by a newer version.
    """
    for r in _raw(settings):
        try:
            GatewayProfile.model_validate(r)
        except ValidationError:
            return False
    return True


def known(value: str) -> str:
    """A group as it is compared.

    Returns:
        Without regard to upper and lower case.
    """
    return value.strip().casefold()


def _strings(value: Any) -> Iterable[str]:
    return (x for x in value if isinstance(x, str)) if isinstance(value, list) else ()


def by_group(raw: dict[str, Any], person: Any) -> str | None:
    """The group that gives a stored profile to a person.

    Returns:
        It, as the profile names it; None when none does.
    """
    theirs = {known(g) for g in getattr(person, "groups", None) or ()}
    return next((g for g in _strings(raw.get("groups")) if known(g) in theirs), None)


def given(settings: Any, person: Any) -> list[tuple[GatewayProfile, str | None]]:
    """A person's profiles, the first one first.

    Returns:
        Each one, and the group that gives it (None: by hand).
    """
    key_id = getattr(person, "key_id", None)
    out = []
    for raw in _raw(settings):
        by_hand = bool(key_id) and key_id in _strings(raw.get("people"))
        group = None if by_hand else by_group(raw, person)
        if by_hand or group is not None:
            out.append((_read(raw), group))
    return out


def mine(settings: Any, person: Any) -> list[GatewayProfile]:
    """A person's profiles, the first one first.

    Returns:
        Them.
    """
    return [p for p, _ in given(settings, person)]


def rules_of(settings: Any, person: Any, own: PersonRules) -> PersonRules:
    """A person's rules with their profiles' under them.

    Args:
        settings: The gateway's.
        person: Whose.
        own: What holds for them alone.

    Returns:
        The rules.
    """
    theirs = mine(settings, person)
    if not theirs:
        return own
    said: dict[str, Any] = {}
    names: list[str] = []
    for rules in (*(p.rules for p in reversed(theirs)), own):
        stored = rules.stored()
        names += stored.pop("skills", [])
        said = merge(said, stored)
    return PersonRules.model_validate({**said, **({"skills": names[:100]} if names else {})})


def models(gw: Any, person: Any) -> list[str]:
    """The models a person may ask for.

    Returns:
        Patterns (empty: any).
    """
    for p in mine(getattr(gw, "gateway", None), person):
        if p.models is not None:
            return p.models
    return list(gw.allowed_models or [])


def servers(settings: Any, person: Any) -> mcp_servers.Decisions:
    """What holds for the MCP servers of a person's tools.

    Returns:
        The gateway's decisions, with the profiles' over them.
    """
    out = mcp_servers.of(settings)
    for p in reversed(mine(settings, person)):
        if p.mcp is not None:
            changed = {"rules": {**out.rules, **p.mcp.rules}, "new": p.mcp.new or out.new}
            out = out.model_copy(update=changed)
    return out


def named(settings: Any) -> set[str]:
    """The groups the profiles of a gateway name: the only ones worth remembering of a person.

    Returns:
        Them, as they are compared.
    """
    return {known(g) for r in _raw(settings) for g in _strings(r.get("groups"))}
