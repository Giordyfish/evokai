"""Evokai Desktop on the computers of a gateway's people.

A person joins with their gateway key. Their computer then asks for the rules every few minutes and
applies them itself: their requests go straight from the computer to the AI provider, not through
this server. It sends back what happened, never what was written: which tool and model, how much,
what kinds of data were hidden, what was refused. So the usage pages show a person's work whichever
way it went, and the company's rules are one set.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import sqlalchemy as sa
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from evokai import policies
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.gateway import rules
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
PULSE_SECONDS = 300
"""How often a computer asks for the rules."""

Id = Field(min_length=8, max_length=36, pattern=r"^[A-Za-z0-9_-]+$")
Count = Field(default=0, ge=0, le=2_000_000_000)


class Row(BaseModel):
    """One request of a computer: ``GatewayRequest`` without who it is from."""

    model_config = ConfigDict(extra="ignore")
    id: str = Id
    at: AwareDatetime
    provider: Literal["anthropic", "openai", "google", "mistral", "github"]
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
    control: str = Field(max_length=40)
    rule: str = Field(max_length=60)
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


def rules_for(svc: Any, gw: m.Application, person: GatewayPerson) -> dict[str, Any]:
    """Everything a person's computer applies.

    Returns:
        company, group, person, contact, locale, every (seconds), desktop (what the company
        decides there), system and gateway (their policies), settings, models, and own (the
        person's rules).
    """
    settings = gw.gateway or {}
    sp = policies.system()
    return {
        "company": company(svc, gw),
        "group": gw.name,
        "person": person.label,
        "contact": Texts(gw, contact=svc.settings.proxy_contact).contact,
        "locale": locale_of(gw),
        "every": PULSE_SECONDS,
        "desktop": rules.of_desktops(settings).model_dump(),
        "system": {
            "security": sp.security.stored() if sp.security else None,
            "data_protection": sp.data_protection.stored() if sp.data_protection else None,
        },
        "gateway": {"security": gw.security, "data_protection": gw.data_protection},
        "settings": {
            k: settings[k]
            for k in (
                "providers",
                "blocked_tools",
                "tool_rules",
                "tokens_per_day",
                "tokens_per_month",
                "contact",
                "proxy_messages",
            )
            if settings.get(k)
        },
        "models": gw.allowed_models or [],
        "own": rules.of_person(person.rules).stored(),
    }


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

    async def left(self, person: GatewayPerson, computer: str) -> None:
        """Forget a computer that left."""
        c = m.DesktopComputer
        async with self.db.session() as s:
            await s.execute(sa.delete(c).where(c.id == computer, c.key_id == person.key_id))

    async def of(self, gateway_id: str) -> dict[str, list[dict[str, Any]]]:
        """A gateway's computers, by the person's key.

        Returns:
            Key id to version, system, paused, chats, tools, seenAt (the last seen first).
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


def _counts(types: dict[str, int]) -> dict[str, int]:
    return {str(k)[:40]: max(0, min(int(v), 1_000_000)) for k, v in types.items()}


def _when(at: datetime, now: datetime) -> datetime:
    """A record's time: a computer whose clock is ahead does not write in the future.

    Returns:
        The time in UTC.
    """
    return min(at.astimezone(UTC), now)


__all__ = ["Delivery", "Desktops", "company", "rules_for"]
