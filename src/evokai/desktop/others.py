"""The AI services blocked on a person's computer: by the person, by their company, or by both.

What is blocked is chosen from the catalogue (``evokai.gateway.ai_services``). The apps of the
computer ask the PAC file where to go, as they do for the chats (``evokai.desktop.chats``), and for
the domains of a blocked service it names a small server on this computer that refuses everything.
Nothing is opened or read, so this needs no certificate, and it works whether or not the chats are
read. It counts the attempts per service, for a week: never an address or a page.

A company's choice and the person's add up: the person may block more, never less. The services of
the providers in use are not blocked by a group: for the person those Evokai can protect (each has
its own choice among the tools), for a company the ones it enables.

A host the chats read goes to be read, though the person blocked its service: that tool's own choice
decides. It is decided host by host, so the service's other addresses stay blocked. What the company
blocks comes before the reading, and a pause does not open it: a pause stops the reading and the
person's own blocks. While Evokai is closed nothing is blocked.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from evokai.desktop import profile
from evokai.desktop.chats import HOSTS, free_port
from evokai.gateway import ai_services
from evokai.gateway.ai_services import AiBlocks, Blocks
from evokai.gateway.checks import PROVIDERS
from evokai.gateway.proxy.catalogue import Host
from evokai.gateway.proxy.sites import BLOCK
from evokai.gateway.proxy.status import SiteCounts

log = logging.getLogger("evokai.desktop")

PORT = 18789
"""Where the refusals are, unless another program holds it."""
SETTING = "desktop_blocked"
"""The console setting that keeps the attempts."""
SAVE_SECONDS = 60
"""How long an attempt may wait to be written: a page alone makes many."""
HEAD_SECONDS = 10
HEAD_BYTES = 16 * 1024
BY = "desktop"

_SAID = {
    "en": "Evokai Desktop blocks this AI service on this computer.",
    "it": "Evokai Desktop blocca questo servizio di IA su questo computer.",
}


class Refuser:
    """A server on this computer that says no to every request."""

    def __init__(self) -> None:
        """Nothing runs yet."""
        self.blocks = Blocks()
        self.counts = SiteCounts()
        self.unsaved = False
        self._server: asyncio.Server | None = None

    @property
    def address(self) -> str:
        """Where it listens (empty: it does not)."""
        if self._server is None or not self._server.sockets:
            return ""
        return f"{profile.HOST}:{self._server.sockets[0].getsockname()[1]}"

    async def start(self, port: int) -> int:
        """Listen on this computer (on another port when that one is taken).

        Returns:
            The port.
        """
        if self._server is None:
            self._server = await asyncio.start_server(
                self._refuse, profile.HOST, free_port(port), limit=HEAD_BYTES
            )
        return int(self.address.rpartition(":")[2])

    def stop(self) -> None:
        """Stop listening."""
        if self._server is not None:
            self._server.close()
            self._server = None

    async def _refuse(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(
            TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError
        ):
            async with asyncio.timeout(HEAD_SECONDS):
                head = await reader.readuntil(b"\r\n\r\n")
                self._note(_host(head))
                said = _SAID[profile.language()].encode()
                writer.write(
                    b"HTTP/1.1 403 Forbidden\r\ncontent-type: text/plain; charset=utf-8\r\n"
                    b"content-length: %d\r\nconnection: close\r\n\r\n%s" % (len(said), said)
                )
                await writer.drain()
        writer.close()

    def _note(self, host: str) -> None:
        service = self.blocks.match(host)
        if service is not None:
            self.counts.note(service.id, BLOCK)
            self.unsaved = True


def _host(head: bytes) -> str:
    """The host a request to a proxy is for.

    Returns:
        It, or an empty text.
    """
    parts = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
    if len(parts) != 3:
        return ""
    target = parts[1] if "://" in parts[1] else f"//{parts[1]}"
    try:
        return urlsplit(target).hostname or ""
    except ValueError:
        return ""


class Others:
    """The other AIs of this computer: what is chosen, and what holds."""

    def __init__(self, desk: Any) -> None:
        """Hold the program's service."""
        self.desk = desk
        self.refuser = Refuser()
        self.problem = ""
        """Why nothing is blocked though it should be (``system.NotPossible.code``)."""
        self.detail = ""
        self.read: list[str] = []
        """The hosts the chats' proxy reads now (``Host.entry``)."""
        self._saving: asyncio.Task[None] | None = None

    # What is chosen

    def company(self) -> AiBlocks | None:
        """What the company of this computer blocks.

        Returns:
            Its choice; None when the person decides alone.
        """
        if self.desk.company.rules is None:
            return None
        return ai_services.of((self.desk.company.rules["settings"]).get(ai_services.SETTING))

    def spare(self) -> list[str]:
        """The providers a company lets its people use.

        Returns:
            Them (none when the person decides alone).
        """
        rules = self.desk.company.rules
        return list(rules["settings"].get("providers") or []) if rules is not None else []

    def theirs(self) -> Blocks:
        """What the company blocks, whatever the person chooses.

        Returns:
            It (nothing when the person decides alone).
        """
        choice = self.company()
        return Blocks(ai_services.blocked(choice, spare=self.spare()) if choice else ())

    def blocks(self, state: dict[str, Any], *, paused: bool) -> Blocks:
        """What is blocked: the company's, and the person's own unless they paused.

        Returns:
            It.
        """
        ids = self.theirs().ids
        if not paused:
            mine = ai_services.of(state.get(ai_services.SETTING))
            ids |= ai_services.blocked(mine, spare=PROVIDERS)
        return Blocks(ids)

    def readable(self, tools: Iterable[str]) -> tuple[Host, ...]:
        """The hosts of some chat tools that may be read: not those the company blocks.

        Returns:
            Them.
        """
        refused = self.theirs()
        return tuple(h for t in tools for h in HOSTS[t] if refused.match(h.name) is None)

    def refuses(self, tool: str) -> bool:
        """Whether the company blocks a chat tool's own service, and not only its API.

        Returns:
            True when it does.
        """
        found = map(self.theirs().match, (h.name for h in HOSTS[tool]))
        return any(s is not None and not s.infrastructure for s in found)

    # What holds

    async def start(self, blocks: Blocks) -> None:
        """Refuse these services.

        Raises:
            OSError: It cannot listen.
        """  # ruff: ignore[extraneous-docstring-exception]
        last = profile.read(self.desk.home).get("blocked_port")
        port = await self.refuser.start(last if isinstance(last, int) else PORT)
        if port != last:
            profile.write(self.desk.home, blocked_port=port)
        self.refuser.blocks = blocks
        if self._saving is None:
            store = self.desk.svc.store.console_settings
            self.refuser.counts = SiteCounts()
            self.refuser.counts.load(await store.get(SETTING))
            self._saving = asyncio.create_task(self._save_often())

    async def stop(self) -> None:
        """Refuse nothing: called once no app is sent here."""
        self.refuser.stop()
        self.refuser.blocks = Blocks()
        if self._saving is not None:
            self._saving.cancel()
            await asyncio.gather(self._saving, return_exceptions=True)
            self._saving = None
            await self._save()

    def failed(self, error: Exception) -> None:
        """Remember why nothing is blocked."""
        self.problem, self.detail = getattr(error, "code", "refused"), str(error)
        log.warning(
            "ai_services_not_blocked", extra={"reason": self.problem, "error": self.detail[:200]}
        )

    async def _save_often(self) -> None:
        while True:
            await asyncio.sleep(SAVE_SECONDS)
            await self._save()

    async def _save(self) -> None:
        if not self.refuser.unsaved:
            return
        self.refuser.unsaved = False
        try:
            store = self.desk.svc.store.console_settings
            await store.put(SETTING, self.refuser.counts.snapshot(), BY)
        except Exception as e:  # counts only: the next minute tries again
            self.refuser.unsaved = True
            log.warning("ai_attempts_not_saved", extra={"error": type(e).__name__})

    async def clear(self) -> None:
        """Forget the attempts."""
        self.refuser.counts = SiteCounts()
        self.refuser.unsaved = False
        await self.desk.svc.store.console_settings.delete(SETTING)

    async def view(self, state: dict[str, Any]) -> dict[str, Any]:
        """What the Protection page shows.

        Returns:
            choice (the person's), company (its choice, or None), allowed (the providers it
            enables), read (the hosts read now in the chats), running, problem, detail,
            attempts (per service, over a week).
        """
        counts = self.refuser.counts
        if self._saving is None:
            counts = SiteCounts()
            counts.load(await self.desk.svc.store.console_settings.get(SETTING))
        attempts: dict[str, int] = {}
        for day in counts.snapshot().values():
            for service, said in day.items():
                attempts[service] = attempts.get(service, 0) + said.get(BLOCK, 0)
        theirs = self.company()
        return {
            "choice": ai_services.of(state.get(ai_services.SETTING)).stored(),
            "company": theirs.stored() if theirs is not None else None,
            "allowed": self.spare(),
            "read": self.read,
            "running": bool(self.refuser.address),
            "problem": self.problem,
            "detail": self.detail,
            "attempts": attempts,
        }
