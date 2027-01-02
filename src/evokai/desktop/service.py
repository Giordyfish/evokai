"""What a person chooses on Evokai Desktop, applied to the gateway and to their tools.

The rules live where a server keeps them: in the policy and the settings of a gateway, here the
only one, with one person. This service creates it, keeps the tools' settings in step with the
person's choices, pauses, and fetches the local model when ``strong`` is chosen. The console's
Protection and Activity pages read and write through it (``evokai.api.desktop_routes``).
"""

from __future__ import annotations

import asyncio
import getpass
import hashlib
import json
import logging
import re
import secrets
import secrets as random
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from evokai import policies
from evokai.core import modules
from evokai.core.errors import BadRequest, Conflict
from evokai.core.security import GATEWAY_KIND, generate_gateway_key, parse_gateway_key
from evokai.db import models as m
from evokai.db.repositories import GATEWAY
from evokai.desktop import ask, copilot_files, elsewhere, profile, repair, system
from evokai.desktop.ask import Asking
from evokai.desktop.chats import NOTHING, PORT, Certificate, Chats, onedrive_certificate
from evokai.desktop.company import Company
from evokai.desktop.files import InRequests
from evokai.desktop.judge import Judge
from evokai.desktop.kept import Kept
from evokai.desktop.more_tools import Noting
from evokai.desktop.others import Others
from evokai.desktop.pictures import Pictures
from evokai.desktop.tools import Door, ToolError, tools
from evokai.desktop.unblock import Unblocking
from evokai.desktop.window import Window, call_soon
from evokai.desktop.words import YOURS, Own
from evokai.gateway import ai_services, force, rules, supervisor
from evokai.gateway.actions import AGENT_CONTROLS
from evokai.gateway.ai_services import AiBlocks, Blocks
from evokai.gateway.checks import PROVIDERS, initial_policy, mask_plan, masks
from evokai.gateway.levels import NOT_ON_A_GATEWAY, Memo, open_
from evokai.gateway.masking import mask
from evokai.gateway.proxy import catalogue
from evokai.gateway.proxy.catalogue import Host
from evokai.gateway.tools import NAMES, tool_of
from evokai.guard import SecurityPolicy, pii_files
from evokai.guard.config import GatewaySettings, Notice, merge
from evokai.guard.extras import EXTRA_TYPES, OPT_IN, STRONG_ONLY
from evokai.guard.pii import PII_TYPES
from evokai.guard.words import KIND
from evokai.identity import preferences
from evokai.version import __version__

log = logging.getLogger("evokai.desktop")

SLUG = "desktop"
SETTING = "desktop"
ONEDRIVE = "copilot_files"
"""The choice to read the files given to Microsoft 365 Copilot (``copilot_files``)."""
ELSEWHERE = "claude_elsewhere"
"""Kept with the port: True while a setting sends Claude Desktop elsewhere, then when it ended."""
Choice = Literal["protect", "pass", "block"]
Hide = Literal["off", "basic", "light", "strong"]
CHATS = (
    "claude",
    "chatgpt",
    "copilot",
    "m365_copilot",
    "gemini",
    "le_chat",
    "grok",
    "cursor",
    "windsurf",
    "amp",
    "kiro",
)
"""The tools read through the chats' proxy."""
MAX_PAUSE_MINUTES = 24 * 60
ACTIVITY_EVENTS = 20_000
"""Events read for a summary (a person's own computer makes far fewer in a month)."""
BY = "desktop"
COUNTS = ("requests", "hidden", "blocked", "stopped")
SHOWN = (*rules.RULED, supervisor.CONTROL)
TOKEN = re.compile(r"\[([A-Z][A-Z0-9_]{1,39})_[0-9a-f]{8}(?:[0-9a-f]{8})?\]")
LIMITS = tuple(c for c in rules.RULED if c not in AGENT_CONTROLS)
EVENT_KINDS = {"blocked": "stopped", "removed": "cleaned", "logged": "noted"}
"""What the record calls the outcomes of the other controls."""


@dataclass
class Fetching:
    """The download of the local model."""

    done: int = 0
    error: str = ""
    stop: bool = False
    task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        """Whether it is downloading now."""
        return self.task is not None and not self.task.done()


@dataclass
class Desktop:
    """The person's choices on this computer."""

    svc: Any
    home: Path
    base: str
    """This service's address with its path, as the tools reach it."""
    window: Window = field(default_factory=Window)
    tools: dict[str, Any] = field(default_factory=tools)
    problems: dict[str, str] = field(default_factory=dict)
    """Tools that could not be connected or put back: why."""
    fetching: Fetching = field(default_factory=Fetching)
    chats: Chats | None = None
    """The chats' proxy, once it was needed."""
    chats_problem: str = ""
    """Why the chats are not protected though they should be (``system.NotPossible.code``)."""
    chats_detail: str = ""
    onedrive_problem: str = ""
    """Why the files given to Microsoft 365 Copilot are not read though they should be."""
    onedrive_detail: str = ""
    company: Company = field(init=False)
    others: Others = field(init=False)
    """The AI services blocked."""
    judge: Judge = field(init=False)
    asking: Asking = field(init=False)
    words: Own = field(init=False)
    pictures: Pictures = field(init=False)
    kept: Kept = field(init=False)
    """What the chats hid, from one start to the next."""
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _resume: asyncio.Task[None] | None = None
    _reading: asyncio.Task[None] | None = None
    _pac: str = NOTHING
    _run: str = field(default_factory=lambda: secrets.token_hex(8))
    _networked: bool = False
    """Whether the computer's network settings are Evokai's."""
    _key: str = ""
    _loop: asyncio.AbstractEventLoop | None = None

    def __post_init__(self) -> None:
        """No company until one is read or joined."""
        self.company = Company(self)
        self.others = Others(self)
        self.judge = Judge(self)
        self.words = Own(self)
        self.pictures = Pictures(self)
        self.kept = Kept(self.home, self.svc.keyring.fernet)
        self.svc.gateway.judge = self.judge.ask
        self.asking = Asking(self.window.say, lambda: self.window.there)
        self.svc.gateway.asker = self.asking.ask
        self.svc.gateway.unblock = Unblocking(self).ask
        self.svc.gateway.files = InRequests(self.svc.gateway, lambda _: None)

    @property
    def model(self) -> Path:
        """The folder of the local model."""
        return self.home / "models" / "pii"

    @property
    def backups(self) -> Path:
        """Where copies of the tools' settings go before a change."""
        return self.home / "backups"

    # Start and stop

    async def prepare(self) -> None:
        """On a first start only the gateway is on: agents are one click away (Modules)."""
        if await modules.stored(self.svc) is None:
            await modules.save(self.svc.store, [modules.GATEWAY], BY)

    async def start(self) -> None:
        """Create what a first start needs, then connect the tools as chosen."""
        self._loop = asyncio.get_running_loop()
        said = await self.svc.store.console_preferences.get(preferences.OPERATOR)
        if said is not None:
            self._look(preferences.read(said.value))
        gw = await self._gateway()
        await self._person(gw)
        await self.company.start()
        if await self._wants_strong():
            self._strong()
        await self._dress()
        state = await self._chosen()
        until = state.get("paused_until")
        if until is not None and until != 0 and until <= time.time():
            await self._save(paused_until=None)
        await self.apply()
        self._reading = asyncio.create_task(self.words.follow())

    async def look(self, chosen: preferences.Preferences) -> None:
        """Follow what the person has just chosen in the console: the language and the theme."""
        self._look(chosen)
        await self._gateway()

    def _look(self, chosen: preferences.Preferences) -> None:
        profile.speak(chosen.language)
        self.window.say("look", language=chosen.language, theme=chosen.theme)

    async def stop(self) -> None:
        """Put the tools back as they were; what cannot be put back is logged."""
        if self._resume is not None:
            self._resume.cancel()
        if self._reading is not None:
            self._reading.cancel()
        await self.company.stop()
        await self.judge.stop()
        self.fetching.stop = True
        self.pictures.stop()
        async with self._lock:
            for tool in self.tools.values():
                try:
                    tool.disconnect(self.backups)
                except Exception as e:
                    log.warning("tool_not_restored", extra={"tool": tool.id, "error": str(e)})
            await self._network_off()
            if self.chats is not None:
                await self.chats.stop()

    @property
    def key(self) -> str:
        """The person's own gateway key, for the programs of this computer."""
        return self._key

    async def gateway_id(self) -> str:
        """The gateway this computer uses.

        Returns:
            Its id.
        """
        return (await self._gateway()).id

    def waiting(self) -> None:
        """Tell the person that a call waits for their yes, on the Data page."""
        self.window.say("confirm")

    async def _gateway(self) -> m.Application:
        gw = await self.svc.store.applications.one(SLUG, GATEWAY)
        if gw is not None:
            new: dict[str, Any] = {}
            own = gw.gateway or {}
            if own.get("personal") and set(own.get("providers") or []) != set(PROVIDERS):
                # Made before Evokai knew one of them. A tool is closed by blocking the tool.
                new["gateway"] = {**own, "providers": sorted(PROVIDERS)}
            if (gw.defaults or {}).get("locale") != profile.language():
                new["defaults"] = {**(gw.defaults or {}), "locale": profile.language()}
            if new:
                await self.svc.store.applications.update(gw.id, by=BY, **new)
                self.svc.gateway.forget(gw.id)
                return await self._gateway()
            return gw
        policy = initial_policy()
        policy |= {
            "modes": {"input.secrets": "enforce", "pii.model": "enforce"},
            "gateway": {"action": "mask"},
            "pii": {"model": {"level": "light"}},
        }
        return await self.svc.store.applications.create(
            SLUG,
            "Evokai Desktop",
            by=BY,
            kind=GATEWAY,
            gateway={"providers": sorted(PROVIDERS), "personal": True},
            defaults={"locale": profile.language()},
            security=policy,
        )

    async def _person(self, gw: m.Application) -> None:
        """The person's gateway key: the one this install remembers, else a new one."""
        apps = self.svc.store.applications
        key = str(profile.read(self.home).get("key") or "")
        parsed = parse_gateway_key(key) if key else None
        if parsed is not None:
            row = await apps.key_by_prefix(parsed[0])
            if row is not None and row.application_id == gw.id:
                self._key = key
                return
        new = generate_gateway_key()
        name = getpass_name()
        await apps.add_key(gw.id, GATEWAY_KIND, new.prefix, new.secret_hash, name)
        profile.write(self.home, key=new.value)
        self._key = new.value

    # The person's choices

    async def _chosen(self) -> dict[str, Any]:
        return await self.svc.store.console_settings.get(SETTING) or {}

    async def _save(self, **values: Any) -> dict[str, Any]:
        state = {**await self._chosen(), **values}
        await self.svc.store.console_settings.put(SETTING, state, BY)
        return state

    async def _state(self) -> dict[str, Any]:
        """The person's choices, with the company's in their place where it decides.

        Returns:
            The choices that hold.
        """
        state = await self._chosen()
        if self.company.rules is None:
            return state
        said = self.company.desktop
        if not said.pause:
            tools = {k: v for k, v in (state.get("tools") or {}).items() if v != "pass"}
            state = {**state, "paused_until": None, "tools": tools}
        if said.chats != "choice":
            state = {**state, "chats": said.chats == "on"}
        return state

    @staticmethod
    def _choice(state: dict[str, Any], tool: str) -> Choice:
        value = (state.get("tools") or {}).get(tool)
        return value if value in ("protect", "pass", "block") else "protect"

    async def apply(self) -> None:
        """Make the tools' settings and the gateway follow the choices."""
        await self.words.hold(await self._gateway())
        self.pictures.follow(await self._gateway())
        async with self._lock:
            state = await self._state()
            paused = state.get("paused_until") is not None
            gw = await self._gateway()
            here = (*self.tools, *CHATS)
            blocked = [t for t in here if self._choice(state, t) == "block"]
            settings = dict(gw.gateway or {})
            theirs = ((self.company.rules or {}).get("settings") or {}).get("blocked_tools") or []
            others = [t for t in settings.get("blocked_tools") or [] if t not in here]
            blocked = sorted({*blocked, *theirs})
            if set(settings.get("blocked_tools") or []) != {*others, *blocked}:
                settings["blocked_tools"] = sorted({*others, *blocked})
                await self.svc.store.applications.update(gw.id, by=BY, gateway=settings)
                self.svc.gateway.forget(gw.id)
            strong = await self._wants_strong()
            reading = self.svc.guard.detector.model == str(self.model)
            if strong and not reading:
                self._strong()
            elif not strong and (reading or self.fetching.running):
                self.fetching.stop = True
                self.svc.guard.detector.point_at(None)
            (self.svc.gateway.paused.add if paused else self.svc.gateway.paused.discard)(gw.id)
            said = SecurityPolicy.model_validate(gw.security or {}).gateway
            marked = said is None or said.notice != "off"
            door = Door(self.base, self._key, self.home if marked else None)
            for tool in self.tools.values():
                self.problems.pop(tool.id, None)
                try:
                    if paused or self._choice(state, tool.id) == "pass":
                        tool.disconnect(self.backups)
                    elif (now := tool.state()) in ("connected", "disconnected"):
                        tool.connect(door, self.backups)
                    elif now in ("login", "nokey"):
                        tool.disconnect(self.backups)
                except (ToolError, OSError) as e:
                    self.problems[tool.id] = str(e)
                    log.warning("tool_not_changed", extra={"tool": tool.id, "error": str(e)})
                except Exception as e:  # settings nobody foresaw: the other tools go on
                    self.problems[tool.id] = f"{tool.path} cannot be changed safely"
                    log.warning("tool_failed", extra={"tool": tool.id, "error": type(e).__name__})
            await self._apply_network(state, paused=paused, gw=gw)
        self._wake_at(state.get("paused_until"))
        said, version = self.company.rules, self.company.desktop.version
        decided = said is not None and version != "person"
        self.window.say(
            "policy",
            company=said["company"] if said and decided else None,
            version=version if decided else None,
        )
        now = await self.protecting()
        self.window.say(
            "state",
            paused=paused,
            until=state.get("paused_until") or None,
            protected=now["tools"],
            locked=self.company.rules is not None and not self.company.desktop.pause,
        )

    async def protecting(self) -> dict[str, Any]:
        """What is protected now.

        Returns:
            paused, chats (read or not), tools (the ids).
        """
        state = await self._state()
        chats = self.chats is not None and self.chats.reading
        return {
            "paused": state.get("paused_until") is not None,
            "chats": chats,
            "tools": [
                t.id
                for t in self.tools.values()
                if self._choice(state, t.id) == "protect" and t.state() == "connected"
            ]
            + [
                t
                for t in CHATS
                if chats
                and self._choice(state, t) == "protect"
                and not self.others.refuses(t)
                and not await self._away(t)
            ],
        }

    async def _away(self, tool: str) -> bool:
        """Whether nobody protects an app: neither this Evokai nor the company's.

        Returns:
            True when it is so.
        """
        found = await self._bypass(tool)
        return found is not None and found["why"] != "company"

    async def _bypass(self, tool: str) -> dict[str, str] | None:
        """Why an app's messages do not come here although its chats are read, if so.

        That a setting sent it elsewhere is remembered: once it is taken away, an app still open
        since before keeps following it.

        Returns:
            What the page says (:meth:`elsewhere.Bypass.view`), or None.
        """
        if tool in repair.EDITORS:
            wrong = await asyncio.to_thread(repair.find, tool, port=self._chats_port())
            if wrong is None:
                return None
            return elsewhere.Bypass("setting", wrong.key, str(wrong.path), wrong.proxy).view()
        if tool != "claude":
            return None
        found = await asyncio.to_thread(
            elsewhere.claude,
            port=self._chats_port(),
            company=self.company.host,
        )
        known = profile.read(self.home).get(ELSEWHERE)
        if found is not None:
            if known is not True:
                profile.write(self.home, **{ELSEWHERE: True})
            return found.view()
        if known is None:
            return None
        if known is True:
            known = await asyncio.to_thread(elsewhere.changed)
            profile.write(self.home, **{ELSEWHERE: known})
        if await asyncio.to_thread(elsewhere.opened_before, known):
            return elsewhere.Bypass("restart").view()
        profile.write(self.home, **{ELSEWHERE: None})
        return None

    def _chats_port(self) -> int:
        engine = self.chats.engine if self.chats is not None else None
        return engine.port if engine is not None else 0

    async def _wrong(self, tool: str) -> repair.Wrong | None:
        """What sends an app elsewhere and the person can have taken out here.

        Returns:
            It, or None: nothing does, or a company decides on this computer.
        """
        if self.company.rules is not None:
            return None
        return await asyncio.to_thread(
            repair.find, tool, self.tools.get(tool), port=self._chats_port()
        )

    async def _fixable(self, tool: str) -> dict[str, Any] | None:
        wrong = await self._wrong(tool)
        return wrong.view() if wrong is not None else None

    async def fix(self, tool: str) -> str:
        """Take out of an app's settings what sends it elsewhere, and connect it again.

        Returns:
            Where the copy of its settings is.

        Raises:
            Conflict: There is nothing to take out, or it was not possible.
        """
        self.company.deciding()
        wrong = await self._wrong(tool)
        if wrong is None:
            raise Conflict("Nothing to put right for this tool.", code="nothing_wrong")
        try:
            copy = await asyncio.to_thread(repair.apply, wrong, self.home, tool)
        except system.NotPossible as e:
            raise Conflict(str(e), code=e.code) from e
        except (ToolError, OSError) as e:
            raise Conflict(str(e), code="not_changed") from e
        log.info("desktop_setting_removed", extra={"tool": tool, "keys": wrong.key})
        self.problems.pop(tool, None)
        await self.apply()
        # Another file may send it elsewhere too: the page shows that one next, as it did this one.
        again = await self._wrong(tool)
        if again is not None and (again.path, again.key) == (wrong.path, wrong.key):
            raise Conflict(f"Another program wrote it again. A copy is in {copy}", code="came_back")
        return str(copy)

    async def reopen(self) -> None:
        """Close Claude Desktop and open it again, so that it reads its settings.

        Raises:
            Conflict: It did not close, or it cannot be opened from here.
        """
        if not await asyncio.to_thread(repair.reopen):
            raise Conflict("The app did not close.", code="not_closed")

    # The chats

    async def _apply_network(
        self, state: dict[str, Any], *, paused: bool, gw: m.Application
    ) -> None:
        """Read the chats and block the other AIs as chosen, or put the network settings back.

        The two share the PAC file and nothing else: blocking needs no certificate, and goes on
        when the chats cannot be read. What a company blocks is not read, and holds in a pause.
        """
        tools = [t for t in CHATS if self._choice(state, t) != "pass"]
        self.chats_problem = self.chats_detail = ""
        self.onedrive_problem = self.onedrive_detail = ""
        self.others.problem = self.others.detail = ""
        network = None
        wanted = self.others.readable(tools)
        read: tuple[Host, ...] = ()
        if state.get("chats") and not paused and wanted:
            try:
                network = await self._network()
                await self._chats_on(gw)
                read = wanted
                if await self._onedrive(state):
                    read = (*wanted, copilot_files.HOST)
            except (system.NotPossible, OSError) as e:
                self._chats_failed(e)
        blocks = refused = self.others.blocks(state, paused=paused)
        if blocks:
            try:
                network = network or await self._network()
                await self.others.start(blocks)
            except (system.NotPossible, OSError) as e:
                self.others.failed(e)
                blocks = Blocks()
        if network is not None and (read or blocks):
            address = self.chats.serve(read, blocks) if read and self.chats else ""
            self._pac = catalogue.pac(
                read, address, services=blocks.domains, refuser=self.others.refuser.address
            )
            # With its content the address changes, and the apps read the PAC again. So it does at
            # every start: an app that found nobody here, while the service was down, would go on
            # without it for hours.
            version = hashlib.sha256(f"{self._run}{self._pac}".encode()).hexdigest()[:8]
            self._networked = True
            try:
                await asyncio.to_thread(network.set, f"{self.base}{system.PATH_MARK}?v={version}")
            except (system.NotPossible, OSError) as e:
                if read:
                    self._chats_failed(e)
                if blocks:
                    self.others.failed(e)
                read, blocks = (), Blocks()
        self.others.read = [h.entry for h in read]
        if read:
            await self._bypass("claude")  # what holds now is remembered
        await self._network_off(chats=not read, blocks=not blocks, refused=refused)
        engine = self.chats.engine if self.chats is not None else None
        if engine is not None and copilot_files.HOST not in read:
            engine.apart = None  # only now: until here its connections still came
        if not self._onedrive_chosen(state) and not (paused and state.get(ONEDRIVE)):
            await asyncio.to_thread(_forget, onedrive_certificate(self.home))

    def _onedrive_chosen(self, state: dict[str, Any]) -> bool:
        """Whether the files given to Microsoft 365 Copilot are to be read.

        Returns:
            True when they are, and Copilot itself is.
        """
        tool = copilot_files.TOOL
        chosen = bool(state.get("chats") and state.get(ONEDRIVE))
        return chosen and self._choice(state, tool) != "pass" and not self.others.refuses(tool)

    async def _onedrive(self, state: dict[str, Any]) -> bool:
        """Get ready to read the files given to Microsoft 365 Copilot, when that was chosen.

        Returns:
            Whether the connections to OneDrive come here. Without it the chats go on all the same.
        """
        engine = self.chats.engine if self.chats is not None else None
        if engine is None or not self._onedrive_chosen(state):
            return False
        certificate = onedrive_certificate(self.home)
        try:
            authority = certificate.load()
            if authority is not None and engine.apart and engine.apart[1].cert == authority.cert:
                return True  # in use already: the system is not asked at each choice
            if authority is None:
                if certificate.root.is_file():
                    await asyncio.to_thread(system.trust().remove, certificate.root)
                authority = certificate.make()
            await asyncio.to_thread(system.trust().add, certificate.root)
        except (system.NotPossible, OSError) as e:
            self.onedrive_problem, self.onedrive_detail = getattr(e, "code", "refused"), str(e)
            log.warning("onedrive_not_read", extra={"reason": self.onedrive_problem})
            return False
        engine.apart = (copilot_files.HOST, authority)
        return True

    async def read_onedrive(self, *, on: bool) -> None:
        """Read the files given to Microsoft 365 Copilot, or leave them alone.

        Args:
            on: Read them. Off takes away the certificate that is only for this.

        Raises:
            Conflict: The chats are not read, or they are in a pause.
        """
        if on and (self.chats is None or not self.chats.reading):
            raise Conflict("The chats are not read now.", code="chats_off")
        if self.chats is not None and self.chats.proxy is not None:
            self.chats.proxy.untrusted = 0.0
        await self._save(**{ONEDRIVE: on})
        await self.apply()
        if on and self.onedrive_problem:
            await self._save(**{ONEDRIVE: False})
            await asyncio.to_thread(_forget, onedrive_certificate(self.home))

    def _untrusted(self) -> float | None:
        """When a program last refused the certificate for OneDrive, if it was lately.

        Returns:
            The time, or None.
        """
        proxy = self.chats.proxy if self.chats is not None else None
        at = proxy.untrusted if proxy is not None else 0.0
        return at if at > time.time() - copilot_files.REFUSED_SECONDS else None

    @staticmethod
    async def _network() -> Any:
        """The computer's network settings: who else set a proxy is known before any change.

        Returns:
            Them.
        """
        network = system.network()
        await asyncio.to_thread(network.check)
        return network

    async def _chats_on(self, gw: m.Application) -> None:
        """The chats' certificate and proxy."""
        certificate = Certificate(self.home / "certificate")
        authority = certificate.load()
        if authority is None:
            if certificate.root.is_file():
                await asyncio.to_thread(system.trust().remove, certificate.root)
            authority = certificate.make()
            if self.chats is not None:
                await self.chats.stop()  # it would go on with the certificate of before
        if self.chats is not None and self.chats.running:
            return
        await asyncio.to_thread(system.trust().add, certificate.root)
        self.chats = self.chats or Chats(self.svc, lambda: self.window.say("reload"), self.kept)
        self.kept.on = (await self._chosen()).get("keep_values") is not False
        last = profile.read(self.home).get("chats_port")
        port = await self.chats.start(
            authority,
            gw,
            await self._key_id(),
            getpass_name(),
            last if isinstance(last, int) else PORT,
        )
        profile.write(self.home, chats_port=port)

    def _chats_failed(self, error: Exception) -> None:
        self.chats_problem = getattr(error, "code", "refused")
        self.chats_detail = str(error)
        log.warning(
            "chats_not_protected",
            extra={"reason": self.chats_problem, "error": self.chats_detail[:200]},
        )

    async def _network_off(
        self, *, chats: bool = True, blocks: bool = True, refused: Blocks | None = None
    ) -> None:
        """Stop what is not wanted: the network settings first, no app is left without an answer.

        Args:
            chats: Whether no chat is read any more.
            blocks: Whether no service is blocked any more.
            refused: What an app that still comes to the chats' proxy may not reach: in a pause,
                what the company blocks.
        """
        if chats and blocks:
            self._pac = NOTHING
            if self._networked:
                try:
                    await asyncio.to_thread(system.network().clear)
                    self._networked = False
                except system.NotPossible as e:
                    log.warning("network_not_restored", extra={"error": str(e)[:200]})
        if chats and self.chats is not None and self.chats.running:
            # It stays, and opens nothing: the Claude Code inside Claude Desktop keeps the proxy
            # it was started with, and would lose its connection.
            self.chats.serve((), refused or Blocks())
        if blocks:
            await self.others.stop()

    async def protect_chats(self, *, on: bool) -> None:
        """Turn the chats' protection on or off; off also takes the certificate away."""
        if self.company.desktop.chats != "choice":
            self.company.deciding()
        # What is turned on again later is asked again: it needs a certificate of its own.
        await self._save(**({"chats": on} if on else {"chats": on, ONEDRIVE: False}))
        await self.apply()
        if on:
            if not self.chats_problem:
                return
            await self._save(**{"chats": False, ONEDRIVE: False})
        async with self._lock:
            await asyncio.to_thread(forget_certificate, self.home)

    async def keep_values(self, *, on: bool) -> None:
        """Keep what the chats hid when Evokai is closed, or only while it is open.

        Args:
            on: Keep it; off also takes away what was kept.
        """
        await self._save(keep_values=on)
        self.kept.on = on
        if not on:
            await asyncio.to_thread(self.kept.forget)
        elif self.chats is not None and self.chats.proxy is not None:
            values = self.chats.proxy.values
            await asyncio.to_thread(self.kept.rewrite, dict(values), list(values.mine))

    async def leave_mine(self, *, on: bool) -> None:
        """Leave the person's own e-mail and name as they are in Claude Code, or hide them.

        Args:
            on: Leave them: Claude Code's provider has them already.
        """
        self.company.deciding()
        await self._save(**{YOURS: on})
        await self.words.hold(await self._gateway())

    async def chosen(self, name: str) -> Any:
        """One of the person's choices.

        Returns:
            It, or None when they never made it.
        """
        return (await self._chosen()).get(name)

    def pac(self) -> str:
        """The PAC file the apps of this computer read.

        Returns:
            Its JavaScript.
        """
        return self._pac

    async def block_ais(self, choice: AiBlocks) -> None:
        """Choose the AI services blocked here, over what a company blocks."""
        await self._save(**{ai_services.SETTING: ai_services.checked(choice)})
        await self.apply()

    async def _key_id(self) -> str:
        parsed = parse_gateway_key(self._key)
        row = await self.svc.store.applications.key_by_prefix(parsed[0]) if parsed else None
        if row is None:
            raise Conflict("The person's key is gone.", code="no_key")
        return row.id

    def _wake_at(self, until: float | None) -> None:
        if self._resume is not None:
            self._resume.cancel()
            self._resume = None
        if not until:
            return

        async def later() -> None:
            await asyncio.sleep(max(0.0, until - time.time()))
            self._resume = None  # apply() must not cancel the task it runs in
            await self._save(paused_until=None)
            await self.apply()

        self._resume = asyncio.create_task(later())

    async def choose(self, tool: str, choice: Choice) -> None:
        """Protect a tool, let it through, or block it.

        Raises:
            BadRequest: Not a tool of this computer.
        """
        if tool not in self.tools and tool not in CHATS:
            raise BadRequest("Unknown tool.", code="unknown_tool")
        if choice == "pass" and not self.company.desktop.pause:
            self.company.deciding()
        state = await self._chosen()
        await self._save(tools={**(state.get("tools") or {}), tool: choice})
        await self.apply()

    async def choose_all(self, choices: dict[str, Choice]) -> None:
        """The same as ``choose``, for several tools at once.

        Raises:
            BadRequest: One is not a tool of this computer.
        """
        if not set(choices) <= {*self.tools, *CHATS}:
            raise BadRequest("Unknown tool.", code="unknown_tool")
        if "pass" in choices.values() and not self.company.desktop.pause:
            self.company.deciding()
        state = await self._chosen()
        await self._save(tools={**(state.get("tools") or {}), **choices})
        await self.apply()

    async def pause(self, minutes: int | None) -> None:
        """Stop protecting: for some minutes, or until the person resumes (None)."""
        if not self.company.desktop.pause:
            self.company.deciding()
        until = 0 if minutes is None else time.time() + minutes * 60
        await self._save(paused_until=until)
        await self.apply()

    async def resume(self) -> None:
        """Protect again."""
        await self._save(paused_until=None)
        await self.apply()

    # The window

    def hear(self, message: dict[str, Any]) -> None:
        """Do what the window's menu asks (called from the window's thread)."""
        if message.get("do") == "pause" and self.company.desktop.pause:
            minutes = message.get("minutes")
            valid = isinstance(minutes, int) and 0 < minutes <= MAX_PAUSE_MINUTES
            call_soon(self._loop, lambda: self.pause(minutes if valid else None))
        elif message.get("do") == "resume":
            call_soon(self._loop, self.resume)
        elif message.get("do") == "decide" and self._loop is not None:
            self._loop.call_soon_threadsafe(self.asking.answer, message)

    # Messages a control stops

    async def blocked(self, tool: str) -> bool:
        """Whether a tool's requests are refused now, whoever chose it.

        Returns:
            True for a blocked tool.
        """
        return tool in (((await self._gateway()).gateway or {}).get("blocked_tools") or [])

    async def blocked_here(self, tool: str) -> bool:
        """Whether the person blocked a tool, on a computer where they decide.

        Returns:
            True when they can let it work again.
        """
        return self.company.rules is None and self._choice(await self._chosen(), tool) == "block"

    async def decide(self, when: force.When) -> None:
        """Choose when Evokai asks what to do with a message."""
        self.company.deciding()
        said = {"never": False, "stopped": True}.get(when, force.HIDING)
        await self._set(**{force.ASKS: said})

    async def decide_files(self, files: force.Files) -> None:
        """Choose what is done with the files given to an AI."""
        self.company.deciding()
        await self._set(**{force.FILES: files})

    async def _set(self, **said: Any) -> None:
        gw = await self._gateway()
        settings = {**(gw.gateway or {}), **said}
        await self.svc.store.applications.update(gw.id, by=BY, gateway=settings)
        self.svc.gateway.forget(gw.id)

    async def window_of_questions(self, *, mascot: str | None, waits: bool | None) -> None:
        """Choose how the window that asks looks, and whether it waits for the person.

        Args:
            mascot: ``ask.MASCOTS``; None leaves it as it is.
            waits: Whether a question stays until it is answered; None leaves it as it is.
        """
        said = {"mascot": mascot, "waits": waits}
        before = (await self._chosen()).get("asking") or {}
        await self._save(asking={**before, **{k: v for k, v in said.items() if v is not None}})
        await self._dress()

    async def _dress(self) -> None:
        said = (await self._chosen()).get("asking") or {}
        mascot = said.get("mascot")
        self.asking.mascot = mascot if mascot in ask.MASCOTS else ask.MASCOTS[0]
        self.asking.waits = said.get("waits") is True

    async def deciding(self) -> dict[str, Any]:
        """What the person decides on, for the Protection page.

        Returns:
            on, when (``force.when``), files (``force.files``), controls (those they may decide
            on), window (without one nobody is asked), mascot (``ask.MASCOTS``), waits (a question
            stays until it is answered), sent (what goes as it is from now on: name and when it
            was chosen), hidden (what goes hidden without asking, the same way).
        """
        gw = await self._gateway()
        policy = self.svc.guard.policy(gw)
        may = force.allowed(gw.gateway, policy.floors)
        return {
            "on": bool(may) and force.asks(gw.gateway),
            "when": force.when(gw.gateway),
            "files": force.files(gw.gateway),
            "controls": list(may),
            "window": self.window.there,
            "mascot": self.asking.mascot,
            "waits": self.asking.waits,
            "sent": await self.svc.gateway.choices.lasting(await self._key_id()),
            "hidden": await self.svc.gateway.choices.unasked(await self._key_id()),
        }

    async def ask_again(self, name: str) -> None:
        """Ask again before hiding a value that went hidden without asking.

        Args:
            name: Its placeholder.
        """
        await self.svc.gateway.choices.remove(await self._key_id(), force.QUIET + name)

    async def let_through(self, name: str, *, on: bool) -> None:
        """Send a value as it is from now on, or hide it again.

        Args:
            name: Its placeholder, as an answer's mark and the Activity page show it.
            on: Send it.

        Raises:
            Conflict: The company does not let people decide about this kind of data.
            BadRequest: Not a placeholder.
        """
        choices = self.svc.gateway.choices
        key_id = await self._key_id()
        if not on:
            await choices.remove(key_id, name)
            self.svc.gateway.typed.take_back(key_id, name)
            return
        if TOKEN.fullmatch(name) is None:
            raise BadRequest("Not a placeholder.", code="unknown_name")
        if name.startswith(f"[{KIND.upper()}_"):
            raise BadRequest("Take the word off your list to send it.", code="own_word")
        if force.control_of_name(name) not in (await self.deciding())["controls"]:
            raise Conflict("The company decides about this.", code="company_decides")
        await choices.add(key_id, [name], "send", always=True)

    def program(self) -> dict[str, Any]:
        """What the Program page shows.

        Returns:
            window (whether a window started this service), version, folder, then what the
            window said: autostart, updates (``auto`` or ``ask``), update (its state), managed.
        """
        known = self.window.program
        return {
            "window": self.window.there,
            "version": __version__,
            "folder": str(self.home),
            "autostart": known.get("autostart"),
            "updates": known.get("updates"),
            "update": known.get("update") or {"state": "none"},
            "managed": known.get("managed"),
        }

    async def ask(self, **choice: Any) -> dict[str, Any]:
        """Pass a choice of the Program page to the window, which does it and says so.

        Returns:
            The Program page's data, after the window answered (or a moment later).

        Raises:
            Conflict: No window: Evokai was started from a terminal.
        """
        if not self.window.there:
            raise Conflict("Evokai was started from a terminal.", code="no_window")
        before = self.window.program
        self.window.say("ask", **choice)
        for _ in range(40):
            await asyncio.sleep(0.05)
            if self.window.program is not before:
                break
        return self.program()

    # What is hidden

    async def hide(
        self,
        level: Hide,
        *,
        secrets: bool,
        types: list[str] | None,
        notice: Notice | None = None,
        allow: list[str] | None = None,
        locks: Notice | None = None,
    ) -> None:
        """Choose what the tools' requests hide from the AI provider.

        ``strong`` starts the download of the local model when it is missing; until it is there
        the ``light`` level applies. ``notice`` is how an answer says it; left out, it stays.
        ``locks`` is whether a value put back in an answer gets one; left out, it stays.
        ``allow`` are the types of the ``basic`` level that go as they are; left out, they stay.

        Raises:
            BadRequest: A type that does not exist.
        """
        self.company.deciding()
        gw = await self._gateway()
        current = SecurityPolicy.model_validate(gw.security or {}).stored() or {}
        model: dict[str, Any] = {"level": "basic" if level == "off" else level}
        if level == "strong" and not pii_files.present(self.model):
            model["level"] = "light"
        if types is not None:
            model["types"] = types
        kept = {
            k: v
            for k, v in ((current.get("pii") or {}).get("model") or {}).items()
            if k in ("fields", "on_error", "pictures")
        }
        if allow is not None and not set(allow) <= set(PII_TYPES):
            raise BadRequest("Unknown type of data.", code="unknown_type")
        policy = {
            **current,
            "modes": {
                **(current.get("modes") or {}),
                "input.secrets": "enforce" if secrets else "off",
                "pii.model": "off" if level == "off" else "enforce",
            },
            "gateway": {
                **(current.get("gateway") or {}),
                "action": "mask",
                **({"notice": notice} if notice else {}),
                **({"locks": locks} if locks else {}),
            },
            "pii": {
                **(current.get("pii") or {}),
                **({"allow": allow} if allow is not None else {}),
                "model": {**kept, **model},
            },
        }
        try:
            security = SecurityPolicy.model_validate(policy)
        except ValueError as e:
            raise BadRequest("Unknown type of data.", code="unknown_type") from e
        content = policies.PolicyContent(security=security, data_protection=None)
        await policies.save_application(
            self.svc, gw, content, by=BY, force=True, parts=("security",)
        )
        self.svc.gateway.forget(gw.id)
        await self._save(strong=level == "strong")
        if await self._wants_strong():
            self._strong()
        else:
            self.fetching.stop = True
            self.svc.guard.detector.point_at(None)
        if notice:
            await self.apply()  # Claude Code's component follows it

    async def rule(self, scope: str, said: rules.Rules) -> None:
        """Choose the other controls and the instructions, for every tool or for one.

        For every tool, what is left out stays as it is. For one tool the rules are whole: what is
        left out goes back to what holds for every tool.

        Args:
            scope: ``all``, or a tool of this computer.
            said: The rules (for ``all``, not the level nor the secrets: :meth:`hide` has them).

        Raises:
            BadRequest: Not a tool of this computer, or ``strong`` without its model.
        """
        self.company.deciding()
        gw = await self._gateway()
        if scope == "all":
            said = said.model_copy(update={"level": None, "secrets": None})
            current = SecurityPolicy.model_validate(gw.security or {}).stored() or {}
            security = SecurityPolicy.model_validate(merge(current, said.security()))
            await policies.save_application(
                self.svc,
                gw,
                policies.PolicyContent(security=security, data_protection=None),
                by=BY,
                force=True,
                parts=("security",),
            )
        else:
            if scope not in self.tools and scope not in CHATS:
                raise BadRequest("Unknown tool.", code="unknown_tool")
            if said.level == "strong" and not pii_files.present(self.model):
                raise BadRequest("The local model is not on this computer.", code="model_missing")
            settings = dict(gw.gateway or {})
            every = {k: v for k, v in (settings.get("tool_rules") or {}).items() if k != scope}
            if kept := said.stored():
                every[scope] = kept
            settings["tool_rules"] = every
            await self.svc.store.applications.update(gw.id, by=BY, gateway=settings)
        self.svc.gateway.forget(gw.id)
        if await self._wants_strong():
            self._strong()
        else:
            self.fetching.stop = True
            self.svc.guard.detector.point_at(None)

    async def ruled(self) -> dict[str, Any]:
        """The rules of now, for the Protection page.

        Returns:
            all (every field of ``Rules``), tools (what each one changes).
        """
        gw = await self._gateway()
        settings = gw.gateway or {}
        return {
            "all": rules.full(self.svc.guard.policy(gw)),
            "tools": {
                tool: rules.of_tool(settings, tool).stored() for tool in (*self.tools, *CHATS)
            },
        }

    async def sample(self, text: str, tool: str = "") -> dict[str, Any]:
        """What the AI would read of a text, with the choices of now. Nothing is kept or sent.

        Args:
            text: The text.
            tool: The tool it would be written in, whose own rules hold.

        Returns:
            text, counts (per type); ``stopped`` when a company refuses what its rules find.
        """
        gw = await self._gateway()
        key = await self.svc.store.applications.key(await self._key_id())
        policy = rules.policy(self.svc.guard, gw, key, tool)
        stops = not masks(policy)
        if stops:
            gateway = (policy.settings.gateway or GatewaySettings()).model_copy(
                update={"action": "mask"}
            )
            policy = replace(
                policy, settings=policy.settings.model_copy(update={"gateway": gateway})
            )
        plan = mask_plan(policy, key=random.token_bytes(32), known=(), own=())
        level = open_(policy, (), memo=Memo())
        if plan is None:
            return {"text": text, "counts": {}}
        body = {"messages": [{"role": "user", "content": text}]}
        if level is not None:
            await level.learn([text], self.svc.guard.detector)
        done = await mask("anthropic", body, plan, level, self.svc.guard.detector)
        if done.body is None:
            return {"text": text, "counts": {}}
        if stops and set(done.counts) - {KIND}:
            return {"text": "", "counts": done.counts, "stopped": True}
        return {"text": json.loads(done.body)["messages"][0]["content"], "counts": done.counts}

    async def _wants_strong(self) -> bool:
        if self.company.rules is not None:
            return self.company.wants_strong()
        if (await self._chosen()).get("strong"):
            return True
        settings = (await self._gateway()).gateway or {}
        return any(r.get("level") == "strong" for r in (settings.get("tool_rules") or {}).values())

    def _strong(self) -> None:
        """Use the local model, after downloading it when it is missing."""
        if pii_files.present(self.model):
            self.svc.guard.detector.point_at(str(self.model))
            return
        if self.fetching.running:
            self.fetching.stop = False
            return
        run = self.fetching = Fetching()

        def progress(done: int) -> bool:
            run.done = done
            return not run.stop

        async def fetch() -> None:
            try:
                await asyncio.to_thread(pii_files.fetch, self.model, progress)
            except pii_files.FetchError as e:
                run.error = "" if run.stop else str(e)
                log.warning("model_not_downloaded", extra={"error": str(e)[:200]})
                return
            if await self._wants_strong():
                await self._finish_strong()

        run.task = asyncio.create_task(fetch())

    async def _finish_strong(self) -> None:
        """The model arrived: raise the level the person, or their company, asked for."""
        self.svc.guard.detector.point_at(str(self.model))
        if self.company.rules is not None:
            await self.company.refresh()
            return
        if not (await self._chosen()).get("strong"):
            return
        now = await self.hidden()
        await self.hide("strong", secrets=now["secrets"], types=now["types"])

    async def hidden(self) -> dict[str, Any]:
        """What is hidden now.

        Returns:
            level (what the person asked for), active (what applies until the model is there),
            secrets, types, notice, model (state of the download).
        """
        gw = await self._gateway()
        policy = SecurityPolicy.model_validate(gw.security or {})
        modes = policy.modes or {}
        model = policy.pii.model if policy.pii else None
        active = (model.level if model else None) or "basic"
        if modes.get("pii.model") == "off":
            active = "off"
        strong = (
            self.company.wants_strong()
            if self.company.rules is not None
            else bool((await self._chosen()).get("strong"))
        )
        f = self.fetching
        return {
            "level": "strong" if strong else active,
            "active": active,
            "secrets": modes.get("input.secrets") == "enforce",
            "types": model.types if model else None,
            "notice": (policy.gateway.notice if policy.gateway else None) or "on",
            "locks": (policy.gateway.locks if policy.gateway else None) or "on",
            "allow": sorted((policy.pii.allow if policy.pii else None) or []),
            "basic": list(PII_TYPES),
            "available": [
                {"id": t, "optIn": t in OPT_IN, "strongOnly": t in STRONG_ONLY}
                for t in EXTRA_TYPES
                if t not in NOT_ON_A_GATEWAY
            ],
            "model": {
                "ready": pii_files.present(self.model),
                "downloading": f.running and not f.stop,
                "done": f.done,
                "size": pii_files.SIZE,
                "error": f.error,
            },
        }

    async def view(self) -> dict[str, Any]:
        """What the Protection page shows.

        Returns:
            paused, pausedUntil, tools (id, name, choice, state, problem), chats (on, running,
            problem, keeps, onedrive, tools), ais (the AI services blocked: ``Others.view``), hide,
            rules, words (hide, never), yours (on, values), pictures, decide, company (who decides
            instead of the person, if any).
        """
        state = await self._state()
        until = state.get("paused_until")
        decide = await self.deciding()
        # What is hidden there goes without asking, whatever the person chose.
        hide = await self.hidden()
        # Without the mark there is no component: opening the session again would not help.
        asks = decide["on"] and decide["when"] == force.HIDING and hide["notice"] != "off"
        mute = asks and self.svc.gateway.typed.mute(await self._key_id())
        return {
            "paused": until is not None,
            "pausedUntil": until or None,
            "tools": [
                {
                    "id": t.id,
                    "name": NAMES[t.id],
                    "choice": self._choice(state, t.id),
                    "state": t.state(),
                    "file": str(t.path),
                    "problem": self.problems.get(t.id, ""),
                    "fix": await self._fixable(t.id),
                    "notes": (t.notes() if isinstance(t, Noting) else [])
                    + (["reopen"] if mute and t.id == "claude_code" else []),
                }
                for t in self.tools.values()
            ],
            "chats": {
                "on": bool(state.get("chats")),
                "running": self.chats is not None and self.chats.reading,
                "problem": self.chats_problem,
                "detail": self.chats_detail,
                "keeps": state.get("keep_values") is not False,
                "onedrive": {
                    "on": bool(state.get(ONEDRIVE)),
                    "running": self.chats is not None
                    and self.chats.reading
                    and self.chats.engine is not None
                    and self.chats.engine.apart is not None,
                    "problem": self.onedrive_problem,
                    "detail": self.onedrive_detail,
                    "refusedAt": self._untrusted(),
                },
                "tools": [
                    {
                        "id": t,
                        "name": NAMES[t],
                        "choice": self._choice(state, t),
                        "bypass": (bypass := await self._bypass(t)),
                        "fix": await self._fixable(t) if bypass else None,
                        "reopen": bool(bypass)
                        and bypass["why"] == "restart"
                        and await asyncio.to_thread(repair.can_reopen),
                        "reload": t == "chatgpt" and self.chats is not None and self.chats.stale,
                        "refused": self.others.refuses(t),
                    }
                    for t in CHATS
                ],
            },
            "ais": await self.others.view(state),
            "hide": hide,
            "rules": await self.ruled(),
            "words": self.words.view(),
            "yours": await self.words.own(),
            "pictures": await self.pictures.view(),
            "decide": decide,
            "company": await self.company.view(await self._gateway()),
        }

    # Activity

    async def activity(self, days: int, limit: int = 100) -> dict[str, Any]:
        """What passed, what was hidden and what was blocked; never a text.

        Returns:
            days, totals (requests, hidden, blocked, stopped), byDay, byTool,
            hidden (per type), recent.
        """
        gw = await self._gateway()
        zone = datetime.now().astimezone().tzinfo
        today = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        first = today - timedelta(days=days - 1)
        rows = await self.svc.store.gateway.since(gw.id, first)
        events = await self.svc.store.security_events.query(
            gw.id, limit=ACTIVITY_EVENTS, start=first
        )
        by_day = {
            (first + timedelta(days=i)).date().isoformat(): dict.fromkeys(COUNTS, 0)
            for i in range(days)
        }
        by_tool: dict[str, dict[str, int]] = {}
        kinds: dict[str, int] = {}
        recent: list[dict[str, Any]] = []

        def day(at: datetime) -> dict[str, int]:
            local = _aware(at).astimezone(zone).date().isoformat()
            return by_day.setdefault(local, dict.fromkeys(COUNTS, 0))

        def tool(name: str) -> dict[str, int]:
            return by_tool.setdefault(name, dict.fromkeys(COUNTS, 0))

        for r in rows:
            name = tool_of(r.provider, r.surface)
            for row in (day(r.created_at), tool(name)):
                row["requests"] += 1
                row["blocked"] += r.outcome == "blocked"
            if r.outcome == "blocked":
                recent.append({
                    "at": _aware(r.created_at).isoformat(),
                    "tool": name,
                    "name": NAMES.get(name, name),
                    "kind": "blocked",
                    "control": r.control,
                    "types": {},
                })
        for e in events:
            details = e.details or {}
            if e.rule == force.RULE:
                name = tool_of(str(details.get("provider") or ""), details.get("surface"))
                recent.append({
                    "at": _aware(e.created_at).isoformat(),
                    "tool": name,
                    "name": NAMES.get(name, name),
                    "kind": "sent",
                    "control": e.control,
                    "types": details.get("types") or {},
                })
                continue
            if e.control in SHOWN and (kind := EVENT_KINDS.get(e.action)):
                if kind == "stopped" and e.control in LIMITS:
                    continue  # a refused request, already counted
                name = tool_of(str(details.get("provider") or ""), details.get("surface"))
                if kind == "stopped":
                    day(e.created_at)["stopped"] += 1
                    tool(name)["stopped"] += 1
                recent.append({
                    "at": _aware(e.created_at).isoformat(),
                    "tool": name,
                    "name": NAMES.get(name, name),
                    "kind": kind,
                    "control": e.control,
                    "types": {},
                })
                continue
            if e.action not in ("tokenized", "redacted"):
                continue
            types = details.get("types")
            if not isinstance(types, dict):
                types = {"secret": int(details.get("count") or 1)}
            n = sum(int(v) for v in types.values())
            name = tool_of(str(details.get("provider") or ""), details.get("surface"))
            day(e.created_at)["hidden"] += n
            tool(name)["hidden"] += n
            for k, v in types.items():
                kinds[k] = kinds.get(k, 0) + int(v)
            recent.append({
                "at": _aware(e.created_at).isoformat(),
                "tool": name,
                "name": NAMES.get(name, name),
                "kind": "hidden",
                "control": e.control,
                "types": types,
                "names": details.get("names") or [],
            })
        recent.sort(key=lambda x: x["at"], reverse=True)
        totals = {k: sum(d[k] for d in by_day.values()) for k in COUNTS}
        return {
            "days": days,
            "totals": totals,
            "byDay": [{"day": k, **v} for k, v in sorted(by_day.items())],
            "byTool": [
                {"tool": k, "name": NAMES.get(k, k), **v}
                for k, v in sorted(by_tool.items(), key=lambda kv: -kv[1]["requests"])
            ],
            "hidden": [
                {"type": k, "count": v} for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])
            ],
            "recent": recent[:limit],
        }

    async def clear_activity(self) -> int:
        """Delete every record of activity on this computer.

        Returns:
            How many were deleted.
        """
        gw = await self._gateway()
        await self.others.clear()
        return await self.svc.store.gateway.clear(gw.id)


def getpass_name() -> str:
    """The person's account name on this computer.

    Returns:
        It (``me`` where there is none).
    """
    try:
        return getpass.getuser()[:120]
    except (OSError, KeyError, ImportError):  # no account name (a container)
        return "me"


def forget_certificate(home: Path) -> None:
    """Take the chats' certificates out of the person's store, and delete them."""
    _forget(Certificate(home / "certificate"))
    _forget(onedrive_certificate(home))


def _forget(certificate: Certificate) -> None:
    if not certificate.root.is_file():
        return
    try:
        system.trust().remove(certificate.root)
    except system.NotPossible as e:
        log.warning("certificate_not_removed", extra={"error": str(e)[:200]})
        return
    certificate.delete()


def _aware(at: datetime) -> datetime:
    """A stored time with its zone (SQLite gives UTC without one).

    Returns:
        The time in UTC.
    """
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at


def of(app: Any) -> Desktop:
    """The Desktop service of an app.

    Returns:
        The service.

    Raises:
        Conflict: The service is not running as Evokai Desktop.
    """
    desktop = getattr(app.state, "desktop", None)
    if desktop is None:
        raise Conflict("This is not Evokai Desktop.", code="not_desktop")
    return desktop
