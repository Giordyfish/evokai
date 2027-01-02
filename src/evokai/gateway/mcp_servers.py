"""The MCP servers of the AI tools on people's computers: what a gateway knows of them and decides.

A computer with Evokai Desktop that joined a gateway reads the configuration of the AI tools it
knows (``evokai.desktop.mcp_servers``) and says which MCP servers are there: the tool, the server's
name, whether it runs on the computer or at an address, and the program's name or the host. Never
its arguments, its environment, its keys or a path. It does so only once an owner turned the list
on, which the notice to the people must say first (``docs/gateway.md``).

A server is known by what it connects to: a remote one by its host, whatever each person calls it; a
local one by its program and name, because half of them are started by ``npx`` or ``uvx``.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Annotated, Any, Literal, get_args

import sqlalchemy as sa
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidatorFunctionWrapHandler,
    field_validator,
)

from evokai.core import webhost
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.gateway.tools import TOOLS
from evokai.guard import secrets
from evokai.identity.models import GatewayPerson

log = logging.getLogger("evokai.gateway")

SETTING = "mcp"
"""The gateway's setting with the list's switch and the decisions."""
MAX_SERVERS = 200
"""Servers one computer says it has."""
MAX_RULES = 1_000
MAX_KEPT = 1_000
"""Servers remembered for one computer, those it no longer has too; the oldest of these go first."""
MAX_LISTED = 50_000
"""Rows read for the list of some gateways, the last seen first."""
HIDDEN = "(hidden)"
"""In the place of a name that holds what reads as a key."""
UNKNOWN = "(unknown)"
"""The target of a server when nobody can say what it connects to."""
_MAX_NAME = 400
"""Characters of a name that are read: no more than 80 are shown."""

Decision = Literal["allow", "review", "block"]
"""``review`` changes nothing on the computer: the server works, and waits for somebody's look."""
Kind = Literal["local", "remote"]

_KEY = re.compile(
    r"(?:remote:[a-z0-9_.:\[\]-]{1,253}|local:[^:\x00-\x1f]{1,80}:[^\x00-\x1f]{1,80})"
)
_HOST = re.compile(r"[^\s/\\?#@%]{1,260}")


def clean_name(name: str) -> str:
    """A server's name as it may leave the computer.

    Returns:
        One line of 80 characters at most, or ``HIDDEN`` when it holds what reads as a key.
    """
    line = "".join(c for c in str(name)[:_MAX_NAME] if c.isprintable()).strip()
    return (HIDDEN if secrets.find(line) else line[:80]) or "-"


def clean_target(kind: str, target: str) -> str:
    """The program's name or the host, without anything else.

    Returns:
        It; empty when nothing of it can be said.
    """
    target = target.strip()
    if kind == "remote":
        return place_of(f"//{target}") if _HOST.fullmatch(target) else ""
    target = target[-_MAX_NAME:]
    name = re.split(r"[\\/]", target)[-1].replace(":", "")
    return clean_name(re.sub(r"\.(exe|cmd|bat|ps1)$", "", name, flags=re.IGNORECASE))


def place_of(address: str) -> str:
    """Where an address leads, in the one form a decision is about.

    The same for the gateway and for the computers: small letters, ASCII, no final dot, and no
    port where it is the web's own.

    Args:
        address: ``https://...``, or ``//host:port``.

    Returns:
        ``host`` or ``host:port``; empty when two programs may read it differently, or nobody can.
    """
    if "\\" in address or any(c <= " " or c == "\x7f" for c in address):
        return ""
    found = webhost.read(address)
    if found is None or not re.fullmatch(r"[a-z0-9_.:-]{1,240}", found[0]):
        return ""
    host = f"[{found[0]}]" if ":" in found[0] else found[0]
    return host if found[1] in (None, 80, 443) else f"{host}:{found[1]}"


def one_form(key: str) -> str:
    """A server's key as :func:`key_of` makes it now (an older version kept ports and final dots).

    Returns:
        It; as it is when it is not one.
    """
    kind, _, rest = key.partition(":")
    return f"remote:{clean_target(kind, rest) or rest}" if kind == "remote" else key


def key_of(kind: str, name: str, target: str) -> str:
    """What a decision is about.

    Returns:
        ``remote:<host>``, or ``local:<program>:<name>``.
    """
    return f"remote:{target}" if kind == "remote" else f"local:{target.lower()}:{name.lower()}"


def _known_key(key: str) -> str:
    if not _KEY.fullmatch(key):
        raise ValueError("not a server of the list")
    return one_form(key)


ServerKey = Annotated[str, AfterValidator(_known_key)]


class Decisions(BaseModel):
    """What a gateway decides about the MCP servers of its people's tools."""

    model_config = ConfigDict(extra="ignore")
    inventory: bool = False
    """Computers say which servers they have; off, nothing is read and nothing is stopped."""
    new: Decision = "allow"
    """For a server nobody decided about."""
    rules: dict[ServerKey, Decision] = Field(default_factory=dict, max_length=MAX_RULES)

    @field_validator("rules", mode="wrap")
    @classmethod
    def _strictest(cls, said: Any, read: ValidatorFunctionWrapHandler) -> dict[str, Decision]:
        """Two forms of one server become one key: a block among them holds.

        Returns:
            The decisions.
        """
        out = read(said)
        for key, decision in said.items() if isinstance(said, dict) else ():
            if decision == "block" and isinstance(key, str):
                out[one_form(key)] = "block"
        return out

    def of(self, key: str) -> Decision:
        """What holds for a server.

        Returns:
            The decision.
        """
        return self.rules.get(one_form(key), self.new)


def of(settings: Any) -> Decisions:
    """A gateway's decisions.

    Returns:
        Them (the defaults, which read nothing, when nothing is stored). What this version cannot
        read never lifts a block: that server, or every server nobody decided about, is blocked.
    """
    raw = (settings or {}).get(SETTING) or {}
    try:
        return Decisions.model_validate(raw)
    except ValueError:
        log.warning("mcp_decisions_unreadable")
    if not isinstance(raw, dict):
        return Decisions(inventory=True, new="block")
    stored = raw.get("rules")
    rules = stored if isinstance(stored, dict) else {}
    sound: dict[str, Any] = {
        k: d if d in get_args(Decision) else "block"
        for k, d in rules.items()
        if isinstance(k, str) and _KEY.fullmatch(k)
    }
    whole = isinstance(stored, dict | None) and len(sound) == len(rules) <= MAX_RULES
    new = raw.get("new", "allow")
    return Decisions(
        inventory=raw.get("inventory", False) is not False,
        new=new if whole and new in get_args(Decision) else "block",
        rules=dict(list(sound.items())[:MAX_RULES]),
    )


class Seen(BaseModel):
    """One MCP server as a computer says it."""

    model_config = ConfigDict(extra="ignore")
    tool: str = Field(max_length=24)
    name: str = Field(max_length=400)
    kind: Kind
    target: str = Field(max_length=400)
    state: Literal["on", "blocked", "cannot"] = "on"
    """``cannot``: the gateway blocks it, and it is where Evokai does not change the settings."""


class Report(BaseModel):
    """The MCP servers of a computer, all of them."""

    model_config = ConfigDict(extra="ignore")
    computer: str = Field(min_length=8, max_length=36, pattern=r"^[A-Za-z0-9_-]+$")
    servers: list[Seen] = Field(default_factory=list, max_length=MAX_SERVERS)


class McpServers:
    """What the computers said, and when."""

    def __init__(self, db: Any) -> None:
        """Hold the database."""
        self.db = db

    async def take(self, person: GatewayPerson, report: Report) -> int:
        """Keep what a computer of the person's has now.

        What it no longer has stays, with the day it was last seen, until the records' retention
        or until there are more than ``MAX_KEPT``.

        Returns:
            How many servers it has; 0 for a computer that is not theirs.
        """
        t, c = m.DesktopMcpServer, m.DesktopComputer
        now = utcnow()
        async with self.db.session() as s:
            computer = await s.get(c, report.computer)
            if computer is None or computer.key_id != person.key_id:
                return 0
            mine = t.computer_id == report.computer
            said: dict[tuple[str, str], tuple[Seen, str, str]] = {}
            for x in report.servers:
                # Cleaned here too: a server does not trust what a computer calls clean.
                name, target = clean_name(x.name), clean_target(x.kind, x.target)
                if x.tool in TOOLS and target:
                    said.setdefault((x.tool, key_of(x.kind, name, target)), (x, name, target))
            q = sa.select(t).where(mine, t.server.in_({key for _, key in said}))
            have = {(r.tool, r.server): r for r in (await s.execute(q)).scalars()}
            await s.execute(
                sa
                .update(t)
                .where(mine, t.state != "gone", t.server.not_in({key for _, key in said}))
                .values(state="gone")
                .execution_options(synchronize_session=False)
            )
            for key, (x, name, target) in said.items():
                row = have.get(key)
                if row is None:
                    s.add(
                        t(
                            id=str(uuid.uuid4()),
                            application_id=person.application_id,
                            key_id=person.key_id,
                            computer_id=report.computer,
                            tool=x.tool,
                            server=key[1],
                            name=name,
                            kind=x.kind,
                            target=target,
                            state=x.state,
                            first_seen=now,
                            last_seen=now,
                        )
                    )
                else:
                    row.name, row.state, row.last_seen = name, x.state, now
            for key, row in have.items():
                if key not in said:
                    row.state = "gone"  # the same server, in another tool
            await s.flush()
            newest = sa.select(t.id).where(mine).order_by(t.state == "gone", t.last_seen.desc())
            await s.execute(
                sa
                .delete(t)
                .where(mine, t.id.in_(newest.offset(MAX_KEPT)))
                .execution_options(synchronize_session=False)
            )
        return len(said)

    async def listed(self, gateway_ids: list[str]) -> list[dict[str, Any]]:
        """The servers of some gateways' computers, one row for each server of each gateway.

        Returns:
            gateway, key, names, kind, target, tools, people, computers (that have it now),
            blocked and cannot (on how many it is), first, last; the most used first.
        """
        if not gateway_ids:
            return []
        t, k = m.DesktopMcpServer, m.ApiKey
        async with self.db.session() as s:
            q = (
                sa
                .select(t, k.label)
                .join(k, k.id == t.key_id)
                .where(t.application_id.in_(gateway_ids))
                .order_by(t.last_seen.desc())
                .limit(MAX_LISTED)
            )
            found = [(r[0], r[1]) for r in (await s.execute(q)).all()]
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for r, person in found:
            row = out.setdefault(
                (r.application_id, r.server),
                {
                    "gateway": r.application_id,
                    "key": r.server,
                    "kind": r.kind,
                    "target": r.target,
                    "names": set(),
                    "tools": set(),
                    "people": set(),
                    "computers": set(),
                    "blocked": set(),
                    "cannot": set(),
                    "first": r.first_seen,
                    "last": r.last_seen,
                },
            )
            row["names"].add(r.name)
            row["tools"].add(r.tool)
            row["people"].add(person)
            row["first"] = min(row["first"], r.first_seen)
            row["last"] = max(row["last"], r.last_seen)
            if r.state != "gone":
                row["computers"].add(r.computer_id)
            if r.state in ("blocked", "cannot"):
                row[r.state].add(r.computer_id)
        return sorted(
            (
                {
                    **row,
                    **{x: sorted(row[x]) for x in ("names", "tools", "people")},
                    **{x: len(row[x]) for x in ("computers", "blocked", "cannot")},
                }
                for row in out.values()
            ),
            key=lambda x: (-x["computers"], x["key"]),
        )

    async def clear(self, gateway_id: str) -> None:
        """Forget every server of a gateway's computers (its owner turned the list off)."""
        t = m.DesktopMcpServer
        async with self.db.session() as s:
            await s.execute(sa.delete(t).where(t.application_id == gateway_id))
