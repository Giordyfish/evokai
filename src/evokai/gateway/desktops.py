"""Evokai Desktop on the computers of a gateway's people.

A person joins with their gateway key, or by signing in with their work account. Their computer then
keeps a request open that is answered as soon as the rules change, and applies them itself: their
requests go straight from the computer to the AI provider, not through this server. It sends back
what happened, never what was written: which tool and model, how much, what kinds of data were
hidden, what was refused. So the usage pages show a person's work whichever way it went, and the
company's rules are one set.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import random
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import sqlalchemy as sa
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from evokai import policies
from evokai.core.errors import Conflict, Unauthorized
from evokai.core.security import (
    GATEWAY_KIND,
    generate_desktop_key,
    parse_desktop_key,
    secret_matches,
)
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.gateway import ai_services, force, model_rules, profiles, rules, skills
from evokai.gateway.checks import ProviderId
from evokai.gateway.proxy.texts import Texts
from evokai.gateway.tools import TOOLS
from evokai.i18n import locale_of
from evokai.identity.models import GatewayPerson

log = logging.getLogger("evokai.gateway")

MAX_ROWS = 500
"""Requests, and events, in one delivery."""
MAX_COMPUTERS = 20
"""Computers of one person: past them the one not seen for longest is forgotten."""
OLDEST = timedelta(days=90)
"""A computer that was off for longer does not bring its older records."""
PER_MINUTE = 120
"""Deliveries of a person's computers in a minute: ninety days of records come in many."""
PER_DAY = 200_000
"""Records of a person's computers in a day: more than ninety days of work, once."""
MAX_TOKENS = 100_000_000
"""Tokens one record may say: more than any model takes."""
PULSE_SECONDS = 300
"""How often a computer sends what happened, and asks for the rules when it cannot wait for them."""
UNUSED = timedelta(hours=1)
"""How long the key of a computer that did not join after all is kept."""
CODE_SECONDS = 120
"""How long a computer has to trade the code its person's browser brought back."""
WAIT_SECONDS = 25
"""How long a computer's request waits for a change: less than any proxy on the way allows."""
CROWD = 50
"""Past this many waiting computers, a change is read by them over some seconds."""

Id = Field(min_length=8, max_length=36, pattern=r"^[A-Za-z0-9_-]+$")
Count = Field(default=0, ge=0, le=2_000_000_000)


class Row(BaseModel):
    """One request of a computer: ``GatewayRequest`` without who it is from."""

    model_config = ConfigDict(extra="ignore")
    id: str = Id
    at: AwareDatetime
    provider: ProviderId
    model: str = Field(default="", max_length=120)
    outcome: Literal["forwarded", "upstream_error", "blocked", "failed", "cancelled"]
    control: str | None = Field(default=None, max_length=40)
    status: int = Field(default=0, ge=0, le=999)
    surface: str | None = Field(default=None, max_length=24)
    input_tokens: int = Count
    output_tokens: int = Count
    cache_read_tokens: int = Count
    cache_write_tokens: int = Count
    request_bytes: int = Count
    response_bytes: int = Count
    first_byte_ms: int | None = Field(default=None, ge=0, le=2_000_000_000)
    duration_ms: int = Count


class Event(BaseModel):
    """What a rule did on a computer: the kinds and how many, never a value."""

    model_config = ConfigDict(extra="ignore")
    id: str = Id
    at: AwareDatetime
    control: str = Field(max_length=40, pattern=r"^[a-z_]+(\.[a-z_]+)*$")
    rule: str = Field(max_length=60, pattern=r"^[^\x00-\x1f\x7f]*$")
    action: Literal["logged", "blocked", "redacted", "removed", "tokenized"]
    mode: Literal["off", "monitor", "enforce"] = "enforce"
    severity: Literal["low", "medium", "high"] = "medium"
    provider: str = Field(default="", max_length=16)
    model: str = Field(default="", max_length=120)
    surface: str | None = Field(default=None, max_length=24)
    types: dict[str, int] = Field(default_factory=dict, max_length=60)


class State(BaseModel):
    """What a computer says of itself (no name, no address, no user)."""

    model_config = ConfigDict(extra="ignore")
    computer: str = Id
    version: str = Field(default="", max_length=40)
    system: Literal["linux", "windows", "macos", ""] = ""
    paused: bool = False
    chats: bool = False
    tools: list[Annotated[str, Field(max_length=24)]] = Field(default_factory=list, max_length=20)
    rules: str = Field(default="", max_length=64)
    """The ``revision`` of the rules it applies (empty: a version that does not say it)."""

    @field_validator("tools")
    @classmethod
    def _known(cls, value: list[str]) -> list[str]:
        """Only the tools there are.

        Returns:
            Them, once each.
        """
        return [t for t in TOOLS if t in value]


class Delivery(BaseModel):
    """What a computer sends."""

    model_config = ConfigDict(extra="ignore")
    state: State
    rows: list[Row] = Field(default_factory=list, max_length=MAX_ROWS)
    events: list[Event] = Field(default_factory=list, max_length=MAX_ROWS)


def company(svc: Any, gw: m.Application) -> str:
    """The name people read on their computer for whoever decides the rules.

    Returns:
        The company's name as the gateway says it, or the server's address.
    """
    said = rules.of_desktops(gw.gateway or {}).company
    return said or urlsplit(svc.settings.public_url or "").hostname or gw.name


def _before_023(security: dict[str, Any] | None) -> dict[str, Any] | None:
    """A policy with the notice's word that computers before 0.23 know too.

    Such a computer refuses all the rules at a word it does not know; a newer one reads ``mark``
    as ``on``.

    Returns:
        The policy.
    """
    said = (security or {}).get("gateway") or {}
    if security is None or said.get("notice") != "on":
        return security
    return {**security, "gateway": {**said, "notice": "mark"}}


def _reads_pictures(security: dict[str, Any] | None) -> bool:
    return bool((((security or {}).get("pii") or {}).get("model") or {}).get("pictures"))


def _before_024(security: dict[str, Any] | None) -> dict[str, Any] | None:
    """A policy without ``pii.model.pictures``, a word that computers before 0.24 do not know.

    Such a computer refuses all the rules at a word it does not know: it gets the choice apart
    (``pictures``), and a newer one puts it back (``evokai.desktop.company``).

    Returns:
        The policy.
    """
    said = _before_023(security)
    model = ((said or {}).get("pii") or {}).get("model") or {}
    if said is None or "pictures" not in model:
        return said
    rest = {k: v for k, v in model.items() if k != "pictures"}
    return {**said, "pii": {**said["pii"], "model": rest}}


SETTINGS = (
    "providers",
    "blocked_tools",
    "tool_rules",
    "tokens_per_day",
    "tokens_per_month",
    "contact",
    "proxy_messages",
    force.SETTING,
    ai_services.SETTING,
)
"""The gateway's settings a computer applies: it takes no other one from a server."""


def rules_for(svc: Any, gw: m.Application, person: GatewayPerson) -> dict[str, Any]:
    """Everything a person's computer applies.

    Returns:
        company, group, person, contact, locale, every (seconds), wait (seconds a request may
        wait for a change), desktop (what the company decides there), updates (``person`` or
        ``company``: who decides the program's version), pictures (which of the two policies has
        them read), system and gateway (their policies), settings, models, own (the person's
        rules, their profiles' included), mcp (the decisions about the tools' MCP servers, while
        the gateway lists them), skills (the company's for this person, when there are some),
        model_rules (those that may concern this person, as a computer applies them), and
        revision (which rules these are).
    """
    settings = gw.gateway or {}
    sp = policies.system()
    decided = rules.of_desktops(settings).model_dump()
    by_person = decided["version"] == "person"
    if by_person:  # up to 0.22 a computer refuses all the rules at a word it does not know
        decided["version"] = "latest"
    said = {
        "company": company(svc, gw),
        "group": gw.name,
        "person": person.label,
        "contact": Texts(gw, contact=svc.settings.proxy_contact).contact,
        "locale": locale_of(gw),
        "every": PULSE_SECONDS,
        "wait": WAIT_SECONDS,
        "desktop": decided,
        "updates": "person" if by_person else "company",
        "pictures": {
            "system": _reads_pictures(sp.security.stored() if sp.security else None),
            "gateway": _reads_pictures(gw.security),
        },
        "system": {
            "security": _before_024(sp.security.stored()) if sp.security else None,
            "data_protection": sp.data_protection.stored() if sp.data_protection else None,
        },
        "gateway": {
            "security": _before_024(gw.security),
            "data_protection": gw.data_protection,
        },
        "settings": {k: settings[k] for k in SETTINGS if settings.get(k)},
        "models": profiles.models(gw, person),
        "own": rules.own(settings, person).for_computer(),
    }
    if (servers := profiles.servers(settings, person)).inventory:
        said["mcp"] = servers.model_dump()
    offered = skills.of(settings)
    mine = offered.for_person(settings, person)
    if mine or offered.install == "auto":  # a person reads it before they join
        said["skills"] = {
            "install": offered.install,
            "items": [
                {"name": n, **s.model_dump(include={"version", "description", "sha256"})}
                for n, s in mine.items()
            ],
        }
    if on_models := model_rules.for_computer(settings, person):
        said[model_rules.SETTING] = on_models
    whole = json.dumps(said, sort_keys=True, separators=(",", ":"), default=str)
    return {**said, "revision": hashlib.sha256(whole.encode()).hexdigest()[:16]}


_waiting = 0


async def next_rules(
    svc: Any, look: Callable[[], Awaitable[dict[str, Any]]], have: str, wait: float
) -> dict[str, Any] | None:
    """The rules once they are not the ones a computer has.

    Args:
        svc: Services.
        look: Reads the rules of now.
        have: The revision the computer applies.
        wait: For how many seconds at most.

    Returns:
        The rules; None when they did not change.
    """
    global _waiting
    until = time.monotonic() + min(wait, WAIT_SECONDS)
    while True:
        change = svc.changed.next()  # before reading: a change meanwhile is not lost
        said = await look()
        if said["revision"] != have:
            return said
        left = until - time.monotonic()
        if left <= 0 or svc.changed.stopped:
            return None
        _waiting += 1
        try:
            await asyncio.wait_for(change.wait(), left)
            if _waiting > CROWD:
                await asyncio.sleep(random.random() * min(5, _waiting / CROWD))  # ruff: ignore[suspicious-non-cryptographic-random-usage]
        except TimeoutError:
            return None
        finally:
            _waiting -= 1


class Desktops:
    """The computers that follow this server's gateways."""

    def __init__(self, db: Any) -> None:
        """Hold the database."""
        self.db = db

    async def seen(self, person: GatewayPerson, state: State) -> None:
        """Remember a computer, and forget a person's oldest past ``MAX_COMPUTERS``."""
        c = m.DesktopComputer
        now = utcnow()
        values = {
            "version": state.version,
            "system": state.system,
            "state": {"paused": state.paused, "chats": state.chats, "tools": state.tools},
            "revision": state.rules,
            "seen_at": now,
        }
        async with self.db.session() as s:
            row = await s.get(c, state.computer)
            if row is not None:
                if row.key_id == person.key_id:
                    for k, v in values.items():
                        setattr(row, k, v)
                return
            s.add(
                c(
                    id=state.computer,
                    application_id=person.application_id,
                    key_id=person.key_id,
                    created_at=now,
                    **values,
                )
            )
            await s.flush()
            q = sa.select(c.id).where(c.key_id == person.key_id).order_by(c.seen_at.desc())
            old = list((await s.execute(q.offset(MAX_COMPUTERS))).scalars())
            if old:
                await s.execute(sa.delete(c).where(c.id.in_(old)))
                servers = m.DesktopMcpServer
                await s.execute(sa.delete(servers).where(servers.computer_id.in_(old)))

    async def code(self, shared: Any, key_id: str, challenge: str) -> str:
        """A code for the computer whose person has just signed in: one use, two minutes.

        Args:
            shared: The state every instance shares.
            key_id: The person's gateway key.
            challenge: What only that computer can answer (PKCE, S256).

        Returns:
            The code.
        """
        code = token_urlsafe(32)
        await shared.set(_code(code), json.dumps([key_id, challenge]), CODE_SECONDS)
        return code

    async def enter(self, shared: Any, code: str, verifier: str) -> tuple[str, str] | None:
        """Trade a code for the computer's own key.

        Returns:
            The key and the person's key id; None when the code is not good.

        Raises:
            Conflict: The person has ``MAX_COMPUTERS`` in use: none is put out for a new one.
        """
        kept = await shared.take(_code(code))
        if kept is None:
            return None
        key_id, challenge = json.loads(kept)
        digest = hashlib.sha256(verifier.encode()).digest()
        said = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        if not hmac.compare_digest(said, challenge):
            return None
        key = generate_desktop_key()
        g = m.DesktopLogin
        now = utcnow()
        mine = g.key_id == key_id
        async with self.db.session() as s:
            given_up = sa.and_(g.used_at.is_(None), g.created_at < now - UNUSED)
            await s.execute(sa.delete(g).where(mine, given_up))
            many = sa.select(sa.func.count()).select_from(g).where(mine)
            if (await s.execute(many)).scalar_one() >= MAX_COMPUTERS:
                await s.execute(sa.delete(g).where(mine, g.used_at < now - OLDEST))
                if (await s.execute(many)).scalar_one() >= MAX_COMPUTERS:
                    raise Conflict("Too many computers joined as this person.", code="computers")
            s.add(g(prefix=key.prefix, secret_hash=key.secret_hash, key_id=key_id))
        return key.value, key_id

    async def used(self, presented: str) -> None:
        """Note that a computer's own key is in use."""
        parsed = parse_desktop_key(presented)
        if parsed is not None:
            g = m.DesktopLogin
            async with self.db.session() as s:
                await s.execute(sa.update(g).where(g.prefix == parsed[0]).values(used_at=utcnow()))

    async def person(self, presented: str) -> GatewayPerson:
        """Whose computer a key is.

        Returns:
            The person, as their gateway key is now.

        Raises:
            Unauthorized: An unknown key, or one of a person whose gateway key was revoked.
        """
        parsed = parse_desktop_key(presented)
        if parsed is not None:
            g, k = m.DesktopLogin, m.ApiKey
            async with self.db.session() as s:
                login = await s.get(g, parsed[0])
                if login is not None and secret_matches(parsed[1], login.secret_hash):
                    row = await s.get(k, login.key_id)
                    if row is not None and row.revoked_at is None and row.kind == GATEWAY_KIND:
                        return GatewayPerson.of(row)
        raise Unauthorized("Invalid key.", code="key")

    async def forget(self, presented: str) -> None:
        """Drop the key of a computer that left (a gateway key is the person's: it stays)."""
        parsed = parse_desktop_key(presented)
        if parsed is not None:
            g = m.DesktopLogin
            async with self.db.session() as s:
                await s.execute(sa.delete(g).where(g.prefix == parsed[0]))

    async def left(self, person: GatewayPerson, computer: str) -> None:
        """Forget a computer that left."""
        c = m.DesktopComputer
        async with self.db.session() as s:
            await s.execute(sa.delete(c).where(c.id == computer, c.key_id == person.key_id))
            v = m.DesktopMcpServer
            await s.execute(
                sa.delete(v).where(v.computer_id == computer, v.key_id == person.key_id)
            )

    async def of(self, gateway_id: str) -> dict[str, list[dict[str, Any]]]:
        """A gateway's computers, by the person's key.

        Returns:
            Key id to version, system, paused, chats, tools, revision (of the rules it applies),
            seenAt (the last seen first).
        """
        c = m.DesktopComputer
        async with self.db.session() as s:
            q = sa.select(c).where(c.application_id == gateway_id).order_by(c.seen_at.desc())
            out: dict[str, list[dict[str, Any]]] = {}
            for row in (await s.execute(q)).scalars():
                out.setdefault(row.key_id, []).append({
                    "version": row.version,
                    "system": row.system,
                    "seenAt": row.seen_at.isoformat(),
                    "revision": row.revision,
                    **(row.state or {}),
                })
            return out

    async def take(self, person: GatewayPerson, sent: Delivery) -> int:
        """Keep a computer's records, once each however often it sends them.

        Returns:
            How many were new.
        """
        now = utcnow()
        first = now - OLDEST
        for r in sent.rows:
            for name in (
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "cache_write_tokens",
            ):
                setattr(r, name, min(getattr(r, name), MAX_TOKENS))
        # The person's key is part of the id: nobody can overwrite another one's record.
        mark = person.key_id[:8]
        rows = {f"{r.id[:27]}-{mark}": r for r in sent.rows if r.at >= first}
        events = {f"{e.id[:27]}-{mark}": e for e in sent.events if e.at >= first}
        new = 0
        async with self.db.session() as s:
            r_, e_ = m.GatewayRequest, m.SecurityEvent
            have = set((await s.execute(sa.select(r_.id).where(r_.id.in_(rows)))).scalars())
            have |= set((await s.execute(sa.select(e_.id).where(e_.id.in_(events)))).scalars())
            for key, r in rows.items():
                if key in have:
                    continue
                new += 1
                s.add(
                    r_(
                        id=key,
                        application_id=person.application_id,
                        key_id=person.key_id,
                        person=person.label,
                        created_at=_when(r.at, now),
                        **r.model_dump(exclude={"id", "at"}),
                    )
                )
            for key, e in events.items():
                if key in have:
                    continue
                new += 1
                s.add(
                    e_(
                        id=key,
                        application_id=person.application_id,
                        subject=person.label[:200] or None,
                        created_at=_when(e.at, now),
                        control=e.control,
                        rule=e.rule,
                        action=e.action,
                        mode=e.mode,
                        severity=e.severity,
                        direction="input",
                        details={
                            "provider": e.provider,
                            "model": e.model,
                            "desktop": True,
                            **({"surface": e.surface} if e.surface else {}),
                            **({"types": _counts(e.types)} if e.types else {}),
                        },
                    )
                )
        return new


def _code(code: str) -> str:
    """Where a code waits: the shared state never holds the code itself.

    Returns:
        The key in the shared state.
    """
    return f"desktop:code:{hashlib.sha256(code.encode()).hexdigest()}"


def _counts(types: dict[str, int]) -> dict[str, int]:
    return {str(k)[:40]: max(0, min(int(v), 1_000_000)) for k, v in types.items()}


def _when(at: datetime, now: datetime) -> datetime:
    """A record's time: a computer whose clock is ahead does not write in the future.

    Returns:
        The time in UTC.
    """
    return min(at.astimezone(UTC), now)


__all__ = ["Delivery", "Desktops", "company", "rules_for"]
