"""Evokai Desktop in a company: the rules come from its server, the work stays on the computer.

The person signs in with their work account in the browser, or uses a code (the server's address and
their gateway key). A change of the rules arrives at once: this computer keeps a request open. From
then on the company's policies are this computer's: the same documents the server applies to who
goes through it (``evokai.gateway.desktops``), saved here in the same places, so one engine decides
in both. Requests still go from this computer straight to the AI provider. The server gets what
happened, from the moment the person joined, and never a text. When it cannot be reached the last
rules hold and the records wait; when the key is revoked, or the person leaves, their own choices
come back.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import hashlib
import json
import logging
import math
import random
import secrets
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import sqlalchemy as sa
from pydantic import BaseModel, Field

from evokai import policies
from evokai.core.errors import BadRequest, Conflict
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.desktop import company_skills, managed, mcp_servers, profile
from evokai.desktop.judge import LOCAL
from evokai.gateway import checks, levels, masking, model_rules
from evokai.gateway import mcp_servers as decisions
from evokai.gateway.desktops import MAX_ROWS, PULSE_SECONDS, SETTINGS
from evokai.gateway.relay import KEY_HEADER
from evokai.gateway.rules import (
    SHARED,
    DesktopRules,
    PersonRules,
    Rules,
    blocked,
    of_desktops,
    policy,
    shown,
)
from evokai.gateway.skills import SkillFile, digest
from evokai.gateway.tools import DATA, DOOR, PROVIDERS_OF, TOOLS
from evokai.guard import SecurityPolicy, pii_files
from evokai.guard.config import resolve
from evokai.guard.words import KIND
from evokai.identity.models import GatewayPerson
from evokai.protection import DataProtection
from evokai.version import __version__

log = logging.getLogger("evokai.desktop")

SETTING = "desktop_company"
MARK = "evokai-join:"
BY = "company"
KEPT = ("security", "data_protection", "gateway", "allowed_models")
"""What of the person's own gateway is put aside while the company decides."""
CUTS = 3
"""Open requests cut one after the other before the rules are asked for now and then instead: a
proxy on the way may not let a request wait."""
RETRY_SECONDS = (5, 15, 60, 300)
"""When the server cannot be reached: how long until the next tries, a little less or more each."""
SIGN_IN_SECONDS = 600
"""How long the person has to sign in, in the browser."""
ANSWER_SECONDS = 30
ANSWER_BYTES = 4_000_000
"""What a server's answer may take and weigh: whoever holds the address decides neither."""
AGREED = ("supervisor", "skills", "instructions")
"""What a company's rules may do that a person must have read: a model of its server reads what
their coding tools do, its skills are installed by themselves, and its own instructions are added to
every conversation."""
ALWAYS_HIDDEN = {
    "modes": {"input.secrets": "enforce", "pii.model": "enforce"},
    "pii": {"model": {"level": "light"}},
}
"""What never leaves for the company's server, whatever its rules hide from the AI."""
SYSTEM = {"linux": "linux", "win32": "windows", "darwin": "macos"}


class CannotJoin(BadRequest):
    """Why a computer cannot join.

    Its code: ``company_code``, ``company_address``, ``company_key``, ``company_unreachable``,
    ``company_answer`` or ``company_signin`` (the server has no sign-in for computers, or it was not
    finished).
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


def challenge(verifier: str) -> str:
    """What a server sees of a sign-in's secret (PKCE, S256).

    Returns:
        The challenge.
    """
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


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
        block_ais: dict[str, Any] = {}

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


def with_pictures(said: Any) -> Any:
    """The rules with ``pii.model.pictures`` back in the policies that ask for it.

    A server sends the choice apart, for the computers that do not know it (``desktops``).

    Returns:
        Them.
    """
    asked = said.get("pictures") if isinstance(said, dict) else None
    if not isinstance(asked, dict):
        return said
    out = copy.deepcopy(said)
    for part in ("system", "gateway"):
        if asked.get(part) is True and isinstance(out.get(part), dict):
            security = out[part].get("security") or {}
            pii = security.get("pii") or {}
            pii = {**pii, "model": {**(pii.get("model") or {}), "pictures": True}}
            out[part]["security"] = {**security, "pii": pii}
    return out


def checked(said: Any) -> dict[str, Any]:
    """The rules a server sent, if this version can apply them.

    Returns:
        Them.

    Raises:
        CannotJoin: They are not rules, or of a version this one does not know.
    """
    try:
        said = with_pictures(said)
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


def disclosed(said: dict[str, Any] | None) -> dict[str, Any]:
    """What of a company's rules a person must have read (``AGREED``), wherever it is in them.

    Returns:
        supervisor and skills (whether they are on) and instructions (the texts).
    """
    texts: list[str] = []
    asked = False
    left: list[Any] = [(said or {}).get(k) for k in ("system", "gateway", "settings", "own")]
    left.append((said or {}).get(model_rules.SETTING))
    while left:
        x = left.pop(0)
        if isinstance(x, list):
            left += x
        if not isinstance(x, dict):
            continue
        for k, v in x.items():
            if k == "instructions" and isinstance(v, str) and v.strip():
                texts += [v] if v not in texts else []
            elif k == "supervisor" and isinstance(v, dict) and v.get("mode") in _ASKS:
                asked = asked or str(v.get("model") or "").partition(":")[0] not in LOCAL
            else:
                left.append(v)
    skills = (said or {}).get("skills")
    auto = isinstance(skills, dict) and skills.get("install") == "auto"
    return {"supervisor": asked, "skills": auto, "instructions": texts}


_ASKS = ("monitor", "enforce")


def mark_of(said: dict[str, Any]) -> str:
    """Which :func:`disclosed` this is: a yes is for what was on the page.

    Returns:
        A hash.
    """
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()


def news_of(said: dict[str, Any], agreed: dict[str, Any]) -> list[str]:
    """What the person has not read yet.

    Args:
        said: What the rules do (:func:`disclosed`).
        agreed: What they read.

    Returns:
        Its names, in ``AGREED`` order; nothing for what is not there any more.
    """
    return [k for k in AGREED if said[k] and said[k] != agreed.get(k)]


def _same_host(one: str, other: str) -> bool:
    """Whether two addresses are of one host: what stands before a server may change the rest.

    Returns:
        True when they are.
    """
    try:
        return urlsplit(one).hostname == urlsplit(other).hostname
    except ValueError:
        return False


@dataclass
class SignIn:
    """A sign-in in the browser, from the click to the person's yes."""

    server: str
    state: str
    verifier: str
    until: float
    key: str = ""
    """This computer's key, once the browser came back."""
    problem: str = ""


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
        self._signing: SignIn | None = None
        self._cut = 0
        self.keeper = mcp_servers.Keeper(desk.home)
        self.servers: mcp_servers.Found | None = None
        """The MCP servers of the tools here, while the company lists them."""
        self.skills = company_skills.Skills(desk.home)
        self._told: list[str] = []
        self._unread: list[str] = []
        self._read: dict[str, dict[str, Any]] = {}
        """What a person was shown of a server's rules before they joined, by address."""

    # What holds now

    @property
    def rules(self) -> dict[str, Any] | None:
        """The company's rules, or None when the person decides."""
        return self.state.get("rules")

    @property
    def desktop(self) -> DesktopRules:
        """What the company decides for this program."""
        said = self.rules or {}
        decided = of_desktops({"desktop": said.get("desktop")})
        if said.get("updates") == "person":
            return decided.model_copy(update={"version": "person"})
        return decided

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
            reached, live (a change arrives at once), seen, pause, chats, version, hides (tool by
            tool), mcp (the MCP servers of the tools here, exactly as the company is told; None
            when it does not ask) and refuses (the tools it lets nobody, or not this person, use:
            ``tool``, or ``provider`` when it is their provider that is not enabled). While the
            person decides, only ``ended`` (a name) when a company has just let this computer go,
            and ``invited``
            (an address) when who manages this computer said which company it belongs to. And
            supervisor, instructions (``disclosed``), news (which of them, or ``skills``, the person
            has not read yet) and shown (what a yes is about: :meth:`agree`).
        """
        said = self.rules
        if said is None:
            invited = managed.server()
            out = {
                **({"ended": self.state["ended"]} if self.state.get("ended") else {}),
                **({"invited": invited} if invited else {}),
            }
            return out or None
        own = GatewayPerson(gw.id, "", "", rules=said["own"])
        does = disclosed(said)
        return {
            "supervisor": does["supervisor"],
            "instructions": does["instructions"],
            "news": self.news,
            "shown": mark_of(does),
            "name": said["company"],
            "group": said["group"],
            "person": said["person"],
            "contact": said["contact"],
            "server": urlsplit(self._link()[0]).hostname,
            "since": self.state.get("since"),
            "seen": self.state.get("seen"),
            "reached": self.reached,
            "live": self.reached and bool(said.get("wait")) and self._cut < CUTS,
            **{k: v for k, v in self.desktop.model_dump().items() if k != "company"},
            "hides": {t: shown(policy(self.svc.guard, gw, own, t)) for t in TOOLS},
            "refuses": {t: why for t in TOOLS if (why := _refused(said, own, t))},
            "mcp": self.servers.servers if self.servers is not None else None,
        }

    @property
    def news(self) -> list[str]:
        """What the company's rules do and the person has not read (``AGREED``).

        Returns:
            Its names.
        """
        return news_of(disclosed(self.rules), self.state.get("agreed") or {})

    async def agree(self, shown: str) -> None:
        """The person read what the company's rules do.

        Args:
            shown: What was on their page (``shown`` of :meth:`view`).

        Raises:
            Conflict: The rules changed meanwhile, or no company is followed.
        """
        async with self._lock:
            now = disclosed(self.rules)
            if self.rules is None or mark_of(now) != shown:
                raise Conflict("The rules changed. Read them again.", code="company_changed")
            await self._save(agreed=now)
        await self._skills()

    @property
    def host(self) -> str:
        """The host of the company's server: the one joined, or the one this computer names.

        Returns:
            It, or an empty text.
        """
        return urlsplit(self._link()[0] or managed.server()).hostname or ""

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
        waiting = float((more.get("params") or {}).get("wait") or 0)
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=20, follow_redirects=False)
        if waiting:
            more["timeout"] = httpx.Timeout(20, read=waiting + 15)
        body = bytearray()
        address = f"{url}/gw/desktop{path}"
        try:
            async with (
                asyncio.timeout(ANSWER_SECONDS + waiting),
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
        """Ask the company's supervisor about an action.

        Its server gets no personal data and no keys, also where the rules hide nothing from the
        AI, and the person's own words only once they know it.

        Returns:
            The model's answer.
        """
        text, values = await self._covered(text)
        said = await self._call("POST", *self._link(), "/judge", json={"tool": tool, "text": text})
        # The answer is JSON, and so is what goes back in it.
        return masking.TOKEN.sub(
            lambda m: json.dumps(values[m[0]])[1:-1] if m[0] in values else m[0],
            str(said["answer"]),
        )

    async def _covered(self, text: str) -> tuple[str, dict[str, str]]:
        """A supervisor's question without the person's data.

        Returns:
            It, and what was hidden now: placeholder to value.
        """
        gw = await self.desk._gateway()
        guard = self.svc.guard
        policy = resolve(ALWAYS_HIDDEN)
        key = bytes.fromhex(guard.keyed("gateway-mask", gw.id, await self.desk._key_id()))
        plan = checks.find_plan(policy, key=key, known=guard.known_secrets)
        plan = replace(plan or masking.Plan(key, True, frozenset()), words=guard.words)
        level = levels.open_(policy, chat=True)
        try:
            said = json.loads(text)
        except ValueError:
            said = text
        if isinstance(said, dict) and "asked" in said:
            if "supervisor" in self.news:
                said["asked"] = ""
        rows = said if isinstance(said, dict) else {"": text}
        names = [k for k, v in rows.items() if isinstance(v, str)]
        texts = [rows[k] for k in names]
        if level is not None:
            await level.learn(texts, guard.detector)
        masker = masking.Masker(plan, level=level)
        rows |= zip(names, await asyncio.to_thread(masker.texts, texts), strict=True)
        out = json.dumps(rows, ensure_ascii=False) if isinstance(said, dict) else rows[""]
        return out, masker.values

    async def look(self, url: str, key: str) -> tuple[str, dict[str, Any]]:
        """Ask a server for a person's rules, to show them before anything changes here.

        Returns:
            The address that answered, and the rules.
        """
        at, said = await self._rules(url, key)
        self._read = {at: disclosed(said)}
        return at, said

    async def _rules(self, url: str, key: str) -> tuple[str, dict[str, Any]]:
        """Ask a server for a person's rules.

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

    # The sign-in, in the browser

    async def sign_in(self, url: str) -> str:
        """Start joining with the person's work account.

        Args:
            url: The server's address, as the person knows it.

        Returns:
            The page to open in the browser.

        Raises:
            CannotJoin: There is no Evokai there, or it has no sign-in for computers.
        """
        self.not_joined()
        await self.give_up()
        base = address(url)
        for at in dict.fromkeys((base, f"{base}/agent")):
            try:
                said = await self._call("GET", at, "", "")
            except httpx.HTTPStatusError as e:
                if e.response.status_code in (404, 405):  # 405: a version before this one
                    continue
                raise CannotJoin("The server refused.", code="company_answer") from e
            except (Revoked, ValueError):
                continue
            except httpx.HTTPError as e:
                raise CannotJoin(
                    f"The server cannot be reached: {type(e).__name__}", code="company_unreachable"
                ) from e
            if isinstance(said, dict) and said.get("signIn") is True:
                verifier = secrets.token_urlsafe(32)
                self._signing = SignIn(
                    at, secrets.token_urlsafe(32), verifier, time.monotonic() + SIGN_IN_SECONDS
                )
                q = {
                    "port": self.svc.settings.port,
                    "state": self._signing.state,
                    "challenge": challenge(verifier),
                }
                return f"{at}/data/computer?{urlencode(q)}"
        raise CannotJoin("This server has no sign-in for computers.", code="company_signin")

    async def returned(self, state: str, code: str, issuer: str = "") -> bool:
        """The browser came back from the company's page.

        Args:
            state: What this computer gave the page.
            code: What the page gives back.
            issuer: The server the page is of; empty from one of an older version. A server that
                sends the browser on to another one's page would get that one's code.

        Returns:
            Whether this computer had asked, and the server gave it its key.
        """
        s = self._signing
        if s is None or s.key or time.monotonic() > s.until:
            return False
        if not secrets.compare_digest(s.state.encode(), state.encode()):
            return False
        s.state = secrets.token_urlsafe(32)  # once
        if issuer and not _same_host(issuer, s.server):
            log.warning("company_sign_in_elsewhere")
            s.problem = "company_elsewhere"
            return False
        try:
            said = await self._call(
                "POST", s.server, "", "/enter", json={"code": code, "verifier": s.verifier}
            )
            s.key = str(said["key"])
        except (Revoked, httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            log.info("company_sign_in_failed", extra={"error": type(e).__name__})
            full = isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 409
            s.problem = "company_computers" if full else "company_signin_failed"
        return bool(s.key)

    async def signing(self) -> dict[str, Any]:
        """How the sign-in in the browser is going.

        Returns:
            state (``none``, ``waiting``, ``ready`` or ``failed``), when ready the server's
            address and its rules, and when failed why.
        """
        s = self._signing
        if s is None or (not s.key and time.monotonic() > s.until):
            self._signing = None
            return {"state": "none"}
        if s.problem:
            self._signing = None
            return {"state": "failed", "why": s.problem}
        if not s.key:
            return {"state": "waiting"}
        at, said = await self.look(s.server, s.key)
        return {"state": "ready", "at": at, "rules": said}

    def signed(self) -> tuple[str, str]:
        """The server and the key of the sign-in that is ready.

        Returns:
            (address, key).

        Raises:
            CannotJoin: There is none.
        """
        s = self._signing
        if s is None or not s.key:
            raise CannotJoin("Sign in again.", code="company_signin")
        return s.server, s.key

    async def give_up(self) -> None:
        """The person changed their mind: the key they were given is dropped there too."""
        s, self._signing = self._signing, None
        if s is not None and s.key:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(3):
                    await self._call("DELETE", s.server, s.key, "", params={"computer": "0" * 32})

    def not_joined(self) -> None:
        """Refuse a second company.

        Raises:
            Conflict: This computer already follows one.
        """
        if self.rules is not None:
            raise Conflict("This computer already follows a company.", code="company_joined")

    # In and out

    async def start(self) -> None:
        """Take up what was left at the last quit, and follow the server again."""
        self.state = await self.svc.store.console_settings.get(SETTING) or {}
        if self.rules is not None:
            if "agreed" not in self.state:
                # Joined with a version that did not ask: what works goes on, and they read it now.
                skills = disclosed(self.rules)["skills"]
                await self._save(agreed={"skills": skills})
            try:
                await self._apply()
            except Exception:  # what was applied last is still in the database
                log.exception("company_not_applied")
                self.reached = False
            self._follow()
        else:
            await self._mcp(ended=True)  # what could not go back when this computer left
            await asyncio.to_thread(self.skills.restore)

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
        """Follow a company's rules from now on (one at a time: ``not_joined``)."""
        self.not_joined()
        # From here the key is this computer's: giving up the sign-in meanwhile does not drop it.
        signing, self._signing = self._signing, None
        try:
            await self._join(url, key)
        except BaseException:
            self._signing = signing
            raise
        self._follow()
        await self.desk.apply()

    async def _join(self, url: str, key: str) -> None:
        at, said = await self._rules(url, key)
        now = utcnow().isoformat()
        async with self._lock:
            self.not_joined()  # another click, while the server answered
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
                agreed=self._read.pop(at, {}),
                own={
                    "gateway": {k: getattr(gw, k) for k in KEPT},
                    "system": policies.system().content().stored(),
                },
            )
            await self._apply()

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
            await self._mcp(ended=True)
            await asyncio.to_thread(self.skills.restore)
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
        settings = {k: v for k, v in said["settings"].items() if k in SETTINGS}
        settings |= {"personal": False, "contact": said["contact"]}
        if on_models := said.get(model_rules.SETTING):
            settings[model_rules.SETTING] = on_models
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
        await self._mcp()
        await apps.rule_key(await self.desk._key_id(), said["own"] or None)
        self.svc.gateway.forget(gw.id)
        await self.svc.auth.forget_cached_keys()

    async def _mcp(self, *, ended: bool = False) -> None:
        """Hold the company's decisions about the tools' MCP servers, or put everything back."""
        decided = decisions.of(self.rules)
        try:
            if self.rules is not None and decided.inventory and not ended:
                self.servers = await asyncio.to_thread(self.keeper.check, decided)
            else:
                self.servers = None
                await asyncio.to_thread(self.keeper.restore)
        except Exception:  # a file nobody foresaw: the other rules hold all the same
            log.exception("mcp_servers_not_read")
            if self.servers is None and self.rules is not None and not ended:
                # What was blocked the last time still is, also after a new start.
                was = self.state.get("blocked_servers") or {}
                self.svc.gateway.blocked_servers = {t: frozenset(n) for t, n in was.items()}
                return
        self.svc.gateway.blocked_servers = self.servers.names if self.servers else {}
        self.svc.gateway.allowed_servers = self.servers.allowed if self.servers else {}
        names = {t: sorted(n) for t, n in self.svc.gateway.blocked_servers.items()}
        if self.rules is not None and not ended and names != self.state.get("blocked_servers", {}):
            await self._save(blocked_servers=names)

    async def fetch_skill(self, name: str, version: int) -> list[dict[str, str]]:
        """The files of a company skill, from its server.

        Returns:
            path and content of each.
        """
        said = await self._call(
            "GET", *self._link(), f"/skills/{name}", params={"version": version}
        )
        return said["files"]

    async def skill_files(self, name: str, version: int) -> list[SkillFile]:
        """What is in a skill the company offers, for the person to read.

        Returns:
            Its files, checked.

        Raises:
            Conflict: No company is followed, or it offers another version now.
            CannotJoin: Its server cannot be reached.
        """
        if self.rules is None:
            raise Conflict("This computer follows no company.", code="skill_changed")
        try:
            return await self.skills.files(name, version, self.fetch_skill)
        except (httpx.HTTPError, Revoked) as e:
            raise CannotJoin("The server cannot be reached.", code="company_unreachable") from e

    async def install_skill(self, name: str, version: int, sha256: str) -> None:
        """Write a skill after the person's yes.

        Args:
            name: The skill.
            version: The version they read.
            sha256: The hash of what they read: a server may give other files under that version.

        Raises:
            Conflict: It is not what the company offers now.
            BadRequest: A folder cannot be written.
        """
        async with self._lock:
            files = await self.skill_files(name, version)
            if digest(files) != sha256:
                raise Conflict("The company offers other files now.", code="skill_changed")
            try:
                await asyncio.to_thread(self.skills.install, name, files)
            except OSError as e:
                raise BadRequest("The skill cannot be written.", code="skill_not_written") from e

    async def refuse_skill(self, name: str) -> None:
        """Take a skill away, or do not install it."""
        async with self._lock:
            await asyncio.to_thread(self.skills.decline, name)

    async def _skills(self) -> None:
        """Hold the skills the company offers now."""
        async with self._lock:
            if self.rules is None:
                return
            try:
                await self.skills.follow(
                    self.rules.get("skills"), self.fetch_skill, agreed="skills" not in self.news
                )
            except Exception:  # a folder nobody foresaw: the rules hold all the same
                log.exception("company_skills_not_followed")
            news = self.skills.view()["news"]
        if news and news != self._told:
            self.desk.window.say("skills")
        self._told = news

    async def refresh(self) -> None:
        """Apply the rules again (the local model arrived)."""
        async with self._lock:
            await self._apply()

    # Following

    def _follow(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        failed, sent, asked = 0, -math.inf, 0
        self._cut = 0
        while self.rules is not None:
            every = _seconds(self.rules.get("every"), PULSE_SECONDS, 60, 3600)
            wait = _seconds(self.rules.get("wait"), 0, 0, 60) if self._cut < CUTS else 0
            due = time.monotonic() - sent >= every
            waiting = bool(wait) and not due and not failed
            try:
                if self.servers is not None:  # a server added again meanwhile
                    async with self._lock:
                        await self._mcp()
                if waiting:
                    await self.wait(wait)
                else:
                    await self.pulse()
                    sent = time.monotonic()
            except Exception:
                log.exception("company_pulse_failed")
                self.reached = False
            if waiting:
                self._cut = 0 if self.reached else self._cut + 1
            elif self._cut >= CUTS:
                asked += 1
                if asked >= 12:  # an hour: the network may be another one
                    asked = self._cut = 0
            if not self.reached:
                pause = RETRY_SECONDS[min(failed, len(RETRY_SECONDS) - 1)]
                failed += 1
                await asyncio.sleep(pause * random.uniform(0.8, 1.2))  # ruff: ignore[suspicious-non-cryptographic-random-usage] (not a secret)
                continue
            failed = 0
            if not wait:  # a server that answers at once
                await asyncio.sleep(every)

    async def wait(self, seconds: float) -> None:
        """Keep a request open until the rules change: they hold here at once.

        Args:
            seconds: How long the server may keep it.
        """
        asked = time.monotonic()
        have = str((self.rules or {}).get("revision") or "")

        async def follow(url: str, key: str) -> None:
            said = await self._call(
                "GET", url, key, "/rules", params={"have": have, "wait": seconds}
            )
            if said != {"same": True}:
                await self._take(checked(said))
                await self._send(url, key)  # the server learns that this computer has them

        await self._reach(follow)
        # Whatever a server answers, it is not asked more than once in two seconds.
        await asyncio.sleep(max(0.0, 2 - (time.monotonic() - asked)))

    async def pulse(self) -> None:
        """Take the rules of now and send what happened since the last time."""

        async def follow(url: str, key: str) -> None:
            await self._take(checked(await self._call("GET", url, key, "/rules")))
            await self._send(url, key)

        await self._reach(follow)

    async def _take(self, said: dict[str, Any]) -> None:
        changed = said != self.rules
        async with self._lock:
            if changed:
                await self._save(rules=said)
            await self._apply()  # a choice made here meanwhile gives way too
        await self._skills()
        if changed:
            before, self._unread = self._unread, self.news
            if set(self._unread) - set(before):
                self.desk.window.say("company")
            await self.desk.apply()

    async def _reach(self, follow: Callable[[str, str], Awaitable[None]]) -> None:
        try:
            await follow(*self._link())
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
            "rules": str((self.rules or {}).get("revision") or ""),
            **protecting,
        }
        while True:
            # What this computer shares with its own apps is the person's own: neither its calls nor
            # what the rules found in them go to the company.
            asked = m.GatewayRequest.provider.in_(self._known())
            rows = await self._after(m.GatewayRequest, gw.id, self.state["rows"], asked)
            noted = m.SecurityEvent.details[DOOR].as_boolean().is_(None)
            # Nor what the person's own words hid.
            theirs = m.SecurityEvent.rule != KIND
            events = await self._after(m.SecurityEvent, gw.id, self.state["events"], noted, theirs)
            await self._call(
                "POST",
                url,
                key,
                "/activity",
                json={
                    "state": state,
                    "rows": [_row(r) for r in rows],
                    "events": [said for e in events if (said := _event(e))],
                },
            )
            # The last one is sent again the next time: the server keeps it once.
            await self._save(
                rows=_iso(rows[-1].created_at) if rows else self.state["rows"],
                events=_iso(events[-1].created_at) if events else self.state["events"],
            )
            if len(rows) < MAX_ROWS and len(events) < MAX_ROWS:
                break
        if self.servers is not None:
            said = {"computer": state["computer"], "servers": self.servers.servers}
            await self._call("POST", url, key, "/mcp", json=said)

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


def _refused(said: dict[str, Any], person: GatewayPerson, tool: str) -> str:
    """Why a company's rules let no request of a tool through.

    Returns:
        ``tool``, ``provider`` (none of the tool's is enabled), or an empty text.
    """
    if blocked(said["settings"], person, tool):
        return "tool"
    enabled = said["settings"].get("providers") or []
    return "" if any(p in enabled for p in PROVIDERS_OF.get(tool, ())) else "provider"


def _seconds(value: Any, usual: float, least: float, most: float) -> float:
    """A time a server says, within reason.

    Returns:
        The seconds.
    """
    ok = isinstance(value, int | float) and not isinstance(value, bool)
    return max(least, min(value, most)) if ok else usual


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


def _event(e: m.SecurityEvent) -> dict[str, Any] | None:
    """What a rule did, as the server takes it: kinds and counts.

    Returns:
        The event; None when only the person's own words are in it, which are not the company's.
    """
    details = e.details or {}
    types = details.get("types")
    if not isinstance(types, dict):
        types = {"secret": int(details["count"])} if details.get("count") else {}
    elif KIND in types:
        types = {k: v for k, v in types.items() if k != KIND}
        if not types:
            return None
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
