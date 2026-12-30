"""Evokai Desktop in a company: the rules come from its server, the work stays on the computer.

The person joins with a code (or the server's address and their gateway key). From then on the
company's policies are this computer's: the same documents the server applies to who goes through
it (``evokai.gateway.desktops``), saved here in the same places, so one engine decides in both.
Requests still go from this computer straight to the AI provider. The server gets what happened,
from the moment the person joined, and never a text. When it cannot be reached the last rules hold
and the records wait; when the key is revoked, or the person leaves, their own choices come back.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import json
import logging
import secrets
import sys
from datetime import UTC, datetime
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlsplit

import httpx
import sqlalchemy as sa
from pydantic import BaseModel, Field

from evokai import policies
from evokai.core.errors import BadRequest, Conflict
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.desktop import profile
from evokai.gateway.desktops import MAX_ROWS, PULSE_SECONDS
from evokai.gateway.relay import KEY_HEADER
from evokai.gateway.rules import (
    SHARED,
    DesktopRules,
    PersonRules,
    Rules,
    of_desktops,
    policy,
    shown,
)
from evokai.gateway.tools import DATA, DOOR, TOOLS
from evokai.guard import SecurityPolicy, pii_files
from evokai.identity.models import GatewayPerson
from evokai.protection import DataProtection
from evokai.version import __version__

log = logging.getLogger("evokai.desktop")

SETTING = "desktop_company"
MARK = "evokai-join:"
BY = "company"
KEPT = ("security", "data_protection", "gateway", "allowed_models")
"""What of the person's own gateway is put aside while the company decides."""
ANSWER_SECONDS = 30
ANSWER_BYTES = 4_000_000
"""What a server's answer may take and weigh: whoever holds the address decides neither."""
SYSTEM = {"linux": "linux", "win32": "windows", "darwin": "macos"}


class CannotJoin(BadRequest):
    """Why a computer cannot join.

    Its code: ``company_code``, ``company_address``, ``company_key``, ``company_unreachable`` or
    ``company_answer``.
    """


class Revoked(Exception):
    """The server no longer knows the person's key."""


def join_code(url: str, key: str) -> str:
    """The code a company gives a person: the server's address and their key.

    Returns:
        The code.
    """
    raw = json.dumps({"u": url, "k": key}, separators=(",", ":")).encode()
    return MARK + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def read_code(text: str) -> tuple[str, str]:
    """The address and the key in a code.

    Returns:
        (address, key).

    Raises:
        CannotJoin: Not a code.
    """
    body = "".join(text.split()).removeprefix(MARK)
    try:
        value = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return str(value["u"]), str(value["k"])
    except (ValueError, KeyError, TypeError) as e:
        raise CannotJoin("This is not a code to join a company.", code="company_code") from e


def address(url: str) -> str:
    """A server's address, checked: the person's key travels on it.

    Returns:
        The address without a trailing slash.

    Raises:
        CannotJoin: Not an address, or one that is not encrypted (but on this computer).
    """
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    url = url.rstrip("/")
    try:
        parts = urlsplit(url)
        host, _ = parts.hostname or "", parts.port
    except ValueError:
        host, parts = "", urlsplit("")
    here = host == "localhost"
    try:
        here = here or ip_address(host).is_loopback
    except ValueError:
        pass
    plain = parts.username is None and not parts.query and not parts.fragment
    if not host or not plain or parts.scheme not in (("https", "http") if here else ("https",)):
        raise CannotJoin("The address must start with https://.", code="company_address")
    return url


def lowered(said: dict[str, Any]) -> dict[str, Any]:
    """The rules until the local model is on this computer: ``light`` where they say ``strong``.

    Returns:
        A copy.
    """
    out = copy.deepcopy(said)
    for security in ((out.get("system") or {}), (out.get("gateway") or {})):
        model = (((security.get("security") or {}).get("pii")) or {}).get("model") or {}
        if model.get("level") == "strong":
            model["level"] = "light"
    every = [out.get("own") or {}, *((out.get("settings") or {}).get("tool_rules") or {}).values()]
    for rule in every:
        if rule.get("level") == "strong":
            rule["level"] = "light"
    return out


class Answer(BaseModel):
    """What a server says to a computer that follows it (``desktops.rules_for``)."""

    class Part(BaseModel):
        """A policy of the server."""

        security: dict[str, Any] | None
        data_protection: dict[str, Any] | None

    class Settings(BaseModel):
        """A gateway's settings a computer applies."""

        providers: list[str] = []
        blocked_tools: list[str] = []
        tool_rules: dict[str, Rules] = {}
        tokens_per_day: int = 0
        tokens_per_month: int = 0
        contact: str = ""
        proxy_messages: dict[str, Any] = {}

    company: str = Field(min_length=1, max_length=200)
    group: str = Field(max_length=200)
    person: str = Field(max_length=320)
    contact: str = Field(max_length=500)
    desktop: DesktopRules
    system: Part
    gateway: Part
    settings: Settings
    models: list[str]
    own: PersonRules | None


def checked(said: Any) -> dict[str, Any]:
    """The rules a server sent, if this version can apply them.

    Returns:
        Them.

    Raises:
        CannotJoin: They are not rules, or of a version this one does not know.
    """
    try:
        answer = Answer.model_validate(said)
        for part in (answer.system, answer.gateway):
            SecurityPolicy.model_validate(part.security or {})
            if part.data_protection:
                DataProtection.from_stored(part.data_protection)
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        raise CannotJoin(
            "This server's rules need another version of Evokai.", code="company_answer"
        ) from e
    return said


class Company:
    """The company this computer follows, or none."""

    def __init__(self, desk: Any) -> None:
        """Hold the Desktop service."""
        self.desk = desk
        self.svc = desk.svc
        self.client: httpx.AsyncClient | None = None
        self.state: dict[str, Any] = {}
        self.reached = True
        """Whether the server answered the last time."""
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    # What holds now

    @property
    def rules(self) -> dict[str, Any] | None:
        """The company's rules, or None when the person decides."""
        return self.state.get("rules")

    @property
    def desktop(self) -> DesktopRules:
        """What the company decides for this program."""
        return of_desktops({"desktop": (self.rules or {}).get("desktop")})

    def deciding(self) -> None:
        """Refuse a choice that is the company's.

        Raises:
            Conflict: This computer follows a company.
        """
        if self.rules is not None:
            raise Conflict("Your company decides this.", code="company_decides")

    async def view(self, gw: m.Application) -> dict[str, Any] | None:
        """What the console shows.

        Returns:
            None when the person decides; else name, group, person, contact, server, since,
            reached, seen, pause, chats, version, and hides (tool by tool). ``ended`` (a name)
            alone when a company has just let this computer go.
        """
        said = self.rules
        if said is None:
            return {"ended": self.state["ended"]} if self.state.get("ended") else None
        own = GatewayPerson(gw.id, "", "", rules=said["own"])
        return {
            "name": said["company"],
            "group": said["group"],
            "person": said["person"],
            "contact": said["contact"],
            "server": urlsplit(self._link()[0]).hostname,
            "since": self.state.get("since"),
            "seen": self.state.get("seen"),
            "reached": self.reached,
            **{k: v for k, v in self.desktop.model_dump().items() if k != "company"},
            "hides": {t: shown(policy(self.svc.guard, gw, own, t)) for t in TOOLS},
        }

    def wants_strong(self) -> bool:
        """Whether a rule asks for the local model.

        Returns:
            True when it does.
        """
        return self.rules is not None and lowered(self.rules) != self.rules

    # The server

    def _link(self) -> tuple[str, str]:
        link = profile.read(self.desk.home).get("company")
        link = link if isinstance(link, dict) else {}
        return str(link.get("url") or ""), str(link.get("key") or "")

    async def _call(self, method: str, url: str, key: str, path: str, **more: Any) -> Any:
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=20, follow_redirects=False)
        body = bytearray()
        address = f"{url}/gw/desktop{path}"
        try:
            async with (
                asyncio.timeout(ANSWER_SECONDS),
                self.client.stream(method, address, headers={KEY_HEADER: key}, **more) as r,
            ):
                async for piece in r.aiter_bytes():
                    body += piece
                    if len(body) > ANSWER_BYTES:
                        raise ValueError("an answer too long")
        except TimeoutError as e:
            raise httpx.ReadTimeout("the server is too slow") from e
        if r.status_code == 401:
            with contextlib.suppress(ValueError):
                said = json.loads(body)
                if isinstance(said, dict) and said.get("error") == "key":
                    raise Revoked
        r.raise_for_status()
        return json.loads(body)

    async def judge(self, tool: str, text: str) -> str:
        """Ask the company's supervisor about an action, its data already hidden.

        Returns:
            The model's answer.
        """
        said = await self._call("POST", *self._link(), "/judge", json={"tool": tool, "text": text})
        return str(said["answer"])

    async def look(self, url: str, key: str) -> tuple[str, dict[str, Any]]:
        """Ask a server for a person's rules, before anything changes here.

        Returns:
            The address that answered, and the rules.

        Raises:
            CannotJoin: Why not.
        """
        base = address(url)
        # A person types the address they know; the service usually lives under /agent.
        for at in dict.fromkeys((base, f"{base}/agent")):
            try:
                return at, checked(await self._call("GET", at, key, "/rules"))
            except Revoked as e:
                raise CannotJoin("The key is not valid.", code="company_key") from e
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 401:
                    raise CannotJoin("The group is not active.", code="company_key") from e
                if e.response.status_code == 404:
                    continue
                raise CannotJoin("The server refused.", code="company_answer") from e
            except httpx.HTTPError as e:
                raise CannotJoin(
                    f"The server cannot be reached: {type(e).__name__}", code="company_unreachable"
                ) from e
            except ValueError:  # a page, not an answer of Evokai
                continue
        raise CannotJoin("There is no Evokai at this address.", code="company_answer")

    # In and out

    async def start(self) -> None:
        """Take up what was left at the last quit, and follow the server again."""
        self.state = await self.svc.store.console_settings.get(SETTING) or {}
        if self.rules is not None:
            try:
                await self._apply()
            except Exception:  # what was applied last is still in the database
                log.exception("company_not_applied")
                self.reached = False
            self._follow()

    async def stop(self) -> None:
        """Stop following (the rules stay for the next start)."""
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self.client is not None:
            await self.client.aclose()
            self.client = None

    async def _save(self, **values: Any) -> None:
        self.state = {**self.state, **values}
        await self.svc.store.console_settings.put(SETTING, self.state, BY)

    async def join(self, url: str, key: str) -> None:
        """Follow a company's rules from now on.

        Raises:
            Conflict: This computer already follows one.
        """
        if self.rules is not None:
            raise Conflict("This computer already follows a company.", code="company_joined")
        at, said = await self.look(url, key)
        now = utcnow().isoformat()
        async with self._lock:
            if self.rules is not None:  # another click, while the server answered
                raise Conflict("This computer already follows a company.", code="company_joined")
            gw = await self.desk._gateway()
            profile.write(
                self.desk.home,
                company={"url": at, "key": key, "computer": secrets.token_hex(16)},
            )
            self.state = {}
            await self._save(
                rules=said,
                since=now,
                seen=now,
                rows=now,
                events=now,
                own={
                    "gateway": {k: getattr(gw, k) for k in KEPT},
                    "system": policies.system().content().stored(),
                },
            )
            await self._apply()
        self._follow()
        await self.desk.apply()

    async def leave(self) -> None:
        """Go back to the person's own choices, telling the server when it can be reached."""
        url, key = self._link()
        computer = self._computer()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        try:
            # What happened until now is still the company's to count; nothing after. Whatever the
            # server does, the person leaves within ten seconds.
            async with asyncio.timeout(10):
                await self._send(url, key)
                await self._call("DELETE", url, key, "", params={"computer": computer})
        except Exception as e:
            log.info("company_not_told", extra={"error": type(e).__name__})
        await self._own_again()

    async def _own_again(self, *, ended: str = "") -> None:
        async with self._lock:
            own = self.state.get("own") or {}
            gw = await self.desk._gateway()
            apps = self.svc.store.applications
            if own:
                fields = dict(own["gateway"])
                now = {k: v for k, v in (fields.get("gateway") or {}).items() if k != SHARED}
                if shared := (gw.gateway or {}).get(SHARED):
                    now[SHARED] = shared
                await apps.update(gw.id, by=BY, **{**fields, "gateway": now})
                await policies.save_system(
                    self.svc, policies.content_of(own["system"]), by=BY, force=True
                )
            await apps.rule_key(await self.desk._key_id(), None)
            profile.write(self.desk.home, company=None)
            self.state = {}
            await self._save(ended=ended)
            self.reached = True
            self.svc.gateway.forget(gw.id)
            await self.svc.auth.forget_cached_keys()
        await self.desk.apply()

    async def seen_end(self) -> None:
        """The person read that a company let this computer go."""
        if self.rules is None:
            await self._save(ended="")

    async def _apply(self) -> None:
        """Put the company's rules where this computer's engine reads them."""
        said = self.rules
        if said is None:
            return
        if self.wants_strong() and not pii_files.present(self.desk.model):
            said = lowered(said)
        gw = await self.desk._gateway()
        apps = self.svc.store.applications
        settings = {**said["settings"], "personal": False, "contact": said["contact"]}
        if shared := (gw.gateway or {}).get(SHARED):
            settings[SHARED] = shared  # what this computer shares with its own apps stays
        fields = {
            "security": said["gateway"]["security"],
            "data_protection": said["gateway"]["data_protection"],
            "gateway": settings,
            "allowed_models": said["models"],
        }
        if any(getattr(gw, k) != v for k, v in fields.items()):
            await apps.update(gw.id, by=BY, **fields)
        now = policies.system().content().stored()
        part = {k: said["system"][k] for k in ("security", "data_protection")}
        if {k: now.get(k) for k in part} != part:
            await policies.save_system(
                self.svc, policies.content_of({**now, **part}), by=BY, force=True
            )
        await apps.rule_key(await self.desk._key_id(), said["own"] or None)
        self.svc.gateway.forget(gw.id)
        await self.svc.auth.forget_cached_keys()

    async def refresh(self) -> None:
        """Apply the rules again (the local model arrived)."""
        async with self._lock:
            await self._apply()

    # Following

    def _follow(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while self.rules is not None:
            try:
                await self.pulse()
            except Exception:
                log.exception("company_pulse_failed")
            every = (self.rules or {}).get("every")
            every = every if isinstance(every, int) else PULSE_SECONDS
            await asyncio.sleep(max(60, min(every, 3600)))

    async def pulse(self) -> None:
        """Take the rules of now and send what happened since the last time."""
        url, key = self._link()
        try:
            said = checked(await self._call("GET", url, key, "/rules"))
            changed = said != self.rules
            async with self._lock:
                if changed:
                    await self._save(rules=said)
                await self._apply()  # a choice made here meanwhile gives way too
            if changed:
                await self.desk.apply()
            await self._send(url, key)
        except Revoked:
            name = str((self.rules or {}).get("company") or "")
            log.warning("company_key_revoked")
            await self._own_again(ended=name)
            return
        except (httpx.HTTPError, ValueError, CannotJoin) as e:
            # Not reached, or rules of a newer version: the last ones hold, the records wait.
            self.reached = False
            log.info("company_not_reached", extra={"error": type(e).__name__})
            return
        self.reached = True
        await self._save(seen=utcnow().isoformat())

    def _computer(self) -> str:
        link = profile.read(self.desk.home).get("company")
        return str(link.get("computer") or "") if isinstance(link, dict) else ""

    def _known(self) -> list[str]:
        """The providers whose requests are counted there.

        An older server refuses a delivery that names a provider it does not know.

        Returns:
            The three every version knows, and those the company's gateway uses.
        """
        theirs = ((self.rules or {}).get("settings") or {}).get("providers") or []
        return sorted({"anthropic", "openai", "github", *theirs} - {DATA})

    async def _send(self, url: str, key: str) -> None:
        await self.svc.gateway.idle(5)
        gw = await self.desk._gateway()
        protecting = await self.desk.protecting()
        state = {
            "computer": self._computer(),
            "version": __version__,
            "system": SYSTEM.get(sys.platform, ""),
            **protecting,
        }
        while True:
            # What this computer shares with its own apps is the person's own: neither its calls nor
            # what the rules found in them go to the company.
            asked = m.GatewayRequest.provider.in_(self._known())
            rows = await self._after(m.GatewayRequest, gw.id, self.state["rows"], asked)
            noted = m.SecurityEvent.details[DOOR].as_boolean().is_(None)
            events = await self._after(m.SecurityEvent, gw.id, self.state["events"], noted)
            await self._call(
                "POST",
                url,
                key,
                "/activity",
                json={
                    "state": state,
                    "rows": [_row(r) for r in rows],
                    "events": [_event(e) for e in events],
                },
            )
            # The last one is sent again the next time: the server keeps it once.
            await self._save(
                rows=_iso(rows[-1].created_at) if rows else self.state["rows"],
                events=_iso(events[-1].created_at) if events else self.state["events"],
            )
            if len(rows) < MAX_ROWS and len(events) < MAX_ROWS:
                return

    async def _after(self, table: Any, gateway_id: str, start: str, *where: Any) -> list[Any]:
        async with self.svc.store.db.session() as s:
            q = (
                sa
                .select(table)
                .where(
                    table.application_id == gateway_id,
                    table.created_at >= datetime.fromisoformat(start),
                    *where,
                )
                .order_by(table.created_at, table.id)
                .limit(MAX_ROWS)
            )
            return list((await s.execute(q)).scalars())


def _iso(at: datetime) -> str:
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).isoformat()


def _row(r: m.GatewayRequest) -> dict[str, Any]:
    """A request as the server takes it: no name, no text.

    Returns:
        The row.
    """
    return {
        "id": r.id.replace("-", ""),
        "at": _iso(r.created_at),
        "provider": r.provider,
        "model": r.model,
        "outcome": r.outcome,
        "control": r.control,
        "status": r.status,
        "surface": r.surface,
        "input_tokens": r.input_tokens,
        "output_tokens": r.output_tokens,
        "cache_read_tokens": r.cache_read_tokens,
        "cache_write_tokens": r.cache_write_tokens,
        "request_bytes": r.request_bytes,
        "response_bytes": r.response_bytes,
        "first_byte_ms": r.first_byte_ms,
        "duration_ms": r.duration_ms,
    }


def _event(e: m.SecurityEvent) -> dict[str, Any]:
    """What a rule did, as the server takes it: kinds and counts.

    Returns:
        The event.
    """
    details = e.details or {}
    types = details.get("types")
    if not isinstance(types, dict):
        types = {"secret": int(details["count"])} if details.get("count") else {}
    return {
        "id": e.id.replace("-", ""),
        "at": _iso(e.created_at),
        "control": e.control,
        "rule": e.rule,
        "action": e.action,
        "mode": e.mode,
        "severity": e.severity,
        "provider": str(details.get("provider") or ""),
        "model": str(details.get("model") or ""),
        "surface": details.get("surface"),
        "types": {k: v for k, v in types.items() if isinstance(v, int)},
    }
