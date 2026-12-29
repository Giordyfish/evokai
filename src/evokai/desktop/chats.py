"""The chat apps on a person's computer: a proxy of their own, with values that come back.

Claude Desktop, ChatGPT and GitHub Copilot (and the first two's sites in a browser) cannot be
pointed at another address, so they are read on the way out: ``ProxyService`` and its engine, as in
a company, listening on this computer only. What differs here:

- **One person.** Every request is theirs, on their gateway: nobody is looked up, no account or
  session is remembered.
- **Values come back.** The chats keep a conversation on their servers, so a placeholder of an
  earlier message may return in a later answer, or when the conversation is opened again. The
  values stay in memory while Evokai runs (``MAX_VALUES``), never on disk. After a restart, older
  conversations show the placeholders.
- **Everything written is read**, whatever the page, so a new page of an app does not let data out.
  Only what concerns the account (an invitation, a payment) goes on as it is: a placeholder in an
  address would break it.
- **A tool let through is not read at all**: its hosts leave the PAC, and pass unopened meanwhile.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import functools
import hashlib
import logging
import re
import socket
import sys
import threading
from collections.abc import Coroutine
from dataclasses import replace
from pathlib import Path
from typing import Any

from evokai.db import models as m
from evokai.desktop import profile
from evokai.gateway import chat_formats, checks, masking
from evokai.gateway.proxy import ca, catalogue
from evokai.gateway.proxy.adapters import (
    Adapter,
    Answer,
    Frame,
    FrameAdapter,
    Inspection,
    Request,
    Rewrite,
    Verdict,
)
from evokai.gateway.proxy.adapters import claude as claude_adapters
from evokai.gateway.proxy.catalogue import Host
from evokai.gateway.proxy.engine import Engine
from evokai.gateway.proxy.service import Decision, ProxyService, Who
from evokai.gateway.service import GatewayPerson

log = logging.getLogger("evokai.desktop")

PORT = 18788
HOSTS: dict[str, tuple[Host, ...]] = {
    "claude": (
        Host("claude.ai"),
        Host("claude.com"),
        Host("claudeusercontent.com", wildcard=True),
        Host("api.anthropic.com"),
    ),
    "chatgpt": (Host("chatgpt.com"),),
    "copilot": tuple(
        h for h in catalogue.INTERCEPTED[catalogue.GITHUB] if h.name not in catalogue.IDENTITY_ONLY
    ),
}
"""Each chat tool's hosts. Not the ones that only name an account: there is one person here."""
MAX_VALUES = 50_000
RENEW_DAYS = 30
SHORTEST = 4
"""Characters of a value looked for in the other texts of a conversation."""
CHAT_FORMATS = (chat_formats.CLAUDE_CHAT, chat_formats.CHATGPT)

_CONVERSATIONS = {
    "claude.ai": re.compile(r"^/api/organizations/[^/]+/(?:chat_conversations|projects)(?:/|$)"),
    "chatgpt.com": re.compile(
        r"^/backend-(?:api|anon)/(?:f/)?(?:conversations?|user_system_messages|memories)(?:/|$)"
    ),
}
"""Where a chat app writes and reads again what the person typed."""


def conversation(host: str, path: str) -> bool:
    """Whether a path holds a person's conversations (titles, projects, what they saved).

    Returns:
        True when it does.
    """
    found = _CONVERSATIONS.get(host)
    return found is not None and found.match(path) is not None


_ACCOUNT = re.compile(
    r"(?i)/(?:accounts?|members?|users?|invites?|invitations?|referrals?|billing|payments?|checkout"
    r"|subscriptions?|customers?|sentinel)(?:/|$)"
)
"""Writes that go on as they are: an address in an invitation or an invoice must stay an address,
and ``sentinel`` carries the site's own proof that a browser is there. Any other text is masked."""


_CHECK = {
    "en": (
        "Evokai Desktop reads the chats of this computer, and its certificate is trusted.",
        "Evokai Desktop reads the chats of this computer.",
    ),
    "it": (
        "Evokai Desktop legge le chat di questo computer, e il suo certificato è accettato.",
        "Evokai Desktop legge le chat di questo computer.",
    ),
}


class Values(dict[str, str]):
    """Placeholder to value, while Evokai runs (the oldest are forgotten first)."""

    def remember(self, values: dict[str, str]) -> None:
        """Keep a request's placeholders."""
        for token, value in values.items():
            self.pop(token, None)
            self[token] = value
        while len(self) > MAX_VALUES:
            del self[next(iter(self))]

    def hide(self, text: str) -> str:
        """A text with every value already known replaced by its placeholder.

        Returns:
            The text.
        """
        for value, token in sorted(
            ((v, t) for t, v in self.items() if len(v) >= SHORTEST), key=lambda x: -len(x[0])
        ):
            if value in text:
                text = text.replace(value, token)
        return text


class OnePerson(ProxyService):
    """The proxy's decisions for the one person of this computer."""

    def __init__(self, svc: Any, person: GatewayPerson) -> None:
        """Wire the proxy to the person's gateway (called on the service's loop)."""
        super().__init__(svc)
        self.home = asyncio.get_running_loop()
        self.person = person
        self.values = Values()
        self.passed: tuple[Host, ...] = ()
        """The hosts of the tools let through: tunnelled unread."""

    def serve(self, read: list[str]) -> None:
        """Read these tools (``HOSTS``) and let the others through."""
        self.hosts = tuple(h for t in read for h in HOSTS[t])
        self.passed = tuple(h for t, hosts in HOSTS.items() if t not in read for h in hosts)

    def pac(self, port: int) -> str:
        """The PAC file of this computer: the hosts read go to the proxy, the rest direct.

        Returns:
            Its JavaScript.
        """
        return catalogue.pac(self.hosts, f"{profile.HOST}:{port}")

    # The person is known: nothing is learnt, bound or looked up

    async def refresh(self) -> None:
        """Nothing to read again: the choices are given to ``serve``."""

    def connect(self, host: str, port: int) -> str | None:
        """As a company's proxy, but the hosts of a tool let through are tunnelled.

        Returns:
            ``intercept``, ``tunnel``, ``check`` or None (refused).
        """
        if port == 443 and any(h.matches(host.lower().rstrip(".")) for h in self.passed):
            return "tunnel"
        return super().connect(host, port)

    @staticmethod
    def learns(method: str, host: str, path: str) -> str | None:
        """No account is learnt.

        Returns:
            None.
        """
        del method, host, path
        return None

    @staticmethod
    def confirms(host: str) -> bool:
        """No login is bound.

        Returns:
            False.
        """
        del host
        return False

    async def session_accepted(self, req: Request) -> None:
        """No session is bound."""

    async def _binding(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs

    async def _who(self, binding: Any, key: Any) -> Who:
        del binding, key
        gw = await self.gws.gateway(self.person.application_id)
        if gw is None:
            return Who(None, None, identified=False)
        row = await self.svc.store.applications.key(self.person.key_id)
        person = replace(self.person, rules=row.rules if row else None)  # a company's, if any
        return Who(gw, person, identified=True)

    # What is hidden

    def adapter(self, method: str, host: str, path: str) -> Adapter | None:
        """The adapter of a request; what concerns the account goes on as it is.

        Returns:
            The adapter, or None (the request goes on as it is).
        """
        found = super().adapter(method, host, path)
        if found is not None and found.mask and not conversation(host, path):
            return None if _ACCOUNT.search(path) else found
        return found

    def masks(self, adapter: Adapter, req: Request) -> str:
        """The chats can be masked too: their values are kept.

        Returns:
            The format.
        """
        return adapter.masks or adapter.hides_as(req)

    async def _at_home[T](self, work: Coroutine[Any, Any, T]) -> T:
        """Do something on the service's loop, where the database and the caches are.

        Returns:
            Its result.
        """
        if asyncio.get_running_loop() is self.home:
            return await work
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(work, self.home))

    async def check_page(self, req: Request, *, tls: bool) -> Answer:
        """``https://evokai.check``: that this computer's apps come through here.

        Returns:
            One line of text.
        """
        del req
        said = _CHECK[profile.language()][0 if tls else 1]
        return Answer(200, {"content-type": "text/plain; charset=utf-8"}, said.encode())

    async def frame(self, upgrade: Request, adapter: FrameAdapter, content: bytes) -> Frame:
        """Check a WebSocket message.

        Returns:
            What to do with it.
        """
        return await self._at_home(super().frame(upgrade, adapter, content))

    def done(self, *args: Any, **kwargs: Any) -> None:
        """Record a request whose answer ended."""
        record = functools.partial(super().done, *args, **kwargs)
        with contextlib.suppress(RuntimeError):  # the service is stopping
            self.home.call_soon_threadsafe(record)

    async def decide(self, req: Request, adapter: Adapter) -> Decision:
        """Check a request; the values it hides are remembered for the conversation.

        Returns:
            The decision.
        """
        return await self._at_home(self._decide(req, adapter))

    async def _decide(self, req: Request, adapter: Adapter) -> Decision:
        decision = await super().decide(req, adapter)
        pending = decision.pending
        kind = self.masks(adapter, req)
        if pending is None or kind not in CHAT_FORMATS:
            return decision
        if pending.restore is not None:
            restore = pending.restore[1]
            self.values.remember(restore.values)
            restore.values = self.values
        elif self.values:
            pending.restore = (kind, masking.Restore(self.values))
        if pending.restore is not None and decision.verdict is None:
            # Nothing hidden now, but the answer may repeat what an earlier message hid.
            decision.verdict = Rewrite(req.body, {"accept-encoding": "identity"})
        return decision

    async def _mask(
        self, req: Request, found: Inspection, who: Who, provider: str
    ) -> Verdict | None:
        """A title, a project's text: the known values and what the policy finds.

        Returns:
            The rewritten request, or None (unchanged).
        """
        if who.gw is None:
            return None
        policy = self._policy(who.gw, who.person, provider, found.surface)
        plan = checks.mask_plan(
            policy,
            key=bytes.fromhex(self.svc.guard.keyed("gateway-mask", who.gw.id, self.person.key_id)),
            known=self.svc.guard.known_secrets,
        )
        if plan is None:
            return None
        masker = masking.Masker(plan)
        new = claude_adapters.masked(
            found.text,
            "json" in req.header("content-type").lower(),
            lambda text: masker.texts([self.values.hide(text)])[0],
        )
        self.values.remember(masker.values)
        return None if new == found.text else Rewrite(new.encode())

    def rereads(self, method: str, host: str, path: str) -> bool:
        """Conversations opened again, while some value is known.

        Returns:
            True for them.
        """
        del method
        return bool(self.values) and conversation(host, path)

    def reread(self, content_type: str, encoding: str) -> Any:
        """The transform of a saved conversation.

        Returns:
            It, or None for anything but JSON.
        """
        enc = encoding.strip().lower()
        if "json" not in content_type.lower() or enc not in ("", "identity", "gzip", "deflate"):
            return None
        return chat_formats.Reread(self.values, "" if enc == "identity" else enc)


class Certificate:
    """This computer's own certificate authority: a root the person trusts, for the AI hosts only.

    The root's key signs the intermediate and is thrown away at once. The intermediate can sign
    only for the catalogue's names (X.509 Name Constraints).
    """

    def __init__(self, folder: Path) -> None:
        """Keep the files in a folder of the person's."""
        self.folder = folder
        self.root = folder / "root.crt"

    def load(self) -> ca.Authority | None:
        """The authority, when there is a good one for some time yet.

        Returns:
            It, or None.
        """
        try:
            found = ca.load(str(self.folder / "key.pem"), str(self.folder / "chain.pem"))
        except ca.CaError:
            return None
        soon = dt.datetime.now(dt.UTC) + dt.timedelta(days=RENEW_DAYS)
        names = [h.name for hosts in HOSTS.values() for h in hosts]
        good = found.cert.not_valid_after_utc > soon and all(
            ca.covers(found.permitted, n) for n in names
        )
        return found if good and self.root.is_file() else None

    def make(self) -> ca.Authority:
        """A new authority in place of any other.

        Returns:
            It.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        _, root, key, cert = ca.make("Evokai Desktop")
        self.delete()
        ca._write(self.folder / "key.pem", ca._pem_key(key), secret=True)
        ca._write(self.folder / "chain.pem", ca._pem(cert) + ca._pem(root))
        ca._write(self.root, ca._pem(root))
        return ca.load(str(self.folder / "key.pem"), str(self.folder / "chain.pem"))

    def delete(self) -> None:
        """Forget it."""
        for name in ("key.pem", "chain.pem", "root.crt"):
            (self.folder / name).unlink(missing_ok=True)


def _free(port: int) -> int:
    """The port when nothing holds it, else 0 (any free one).

    Returns:
        The port to ask for.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if sys.platform != "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((profile.HOST, port))
        except OSError:
            return 0
    return port


class Chats:
    """The proxy running on this computer, or not.

    It lives in a thread with an event loop of its own: the network engine changes how its loop
    starts tasks, which must not reach the rest of the service. Its decisions come back to the
    service's loop, where the database is (``OnePerson``).
    """

    def __init__(self, svc: Any) -> None:
        """Nothing runs yet."""
        self.svc = svc
        self.proxy: OnePerson | None = None
        self.engine: Engine | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def running(self) -> bool:
        """Whether it is listening."""
        return self._thread is not None and self._thread.is_alive() and self.engine is not None

    async def start(
        self, authority: ca.Authority, gw: m.Application, key_id: str, label: str, port: int
    ) -> int:
        """Listen on this computer (on another port when that one is taken).

        Returns:
            The port.

        Raises:
            OSError: It cannot listen.
        """
        if self.running and self.engine is not None:
            return self.engine.port
        person = GatewayPerson(application_id=gw.id, key_id=key_id, label=label, email=None)
        self.proxy = OnePerson(self.svc, person)
        problem = ""
        for candidate in dict.fromkeys((_free(port), 0)):
            engine = Engine(self.proxy, authority, host=profile.HOST, port=candidate, exits=False)
            problem = await self._live(engine)
            if not problem:
                self.engine = engine
                return engine.port
        raise OSError(f"the chats' proxy cannot listen: {problem}")

    async def _live(self, engine: Engine) -> str:
        """Run an engine in a thread, until it listens or fails.

        Returns:
            Why it failed, or an empty text.
        """
        home = asyncio.get_running_loop()
        ready: asyncio.Future[str] = home.create_future()

        def say(problem: str) -> None:
            def once() -> None:
                if not ready.done():
                    ready.set_result(problem)

            with contextlib.suppress(RuntimeError):  # the service stopped meanwhile
                home.call_soon_threadsafe(once)

        async def live() -> None:
            self._loop = asyncio.get_running_loop()
            run = asyncio.create_task(engine.run())
            started = asyncio.create_task(engine.started.wait())
            await asyncio.wait({run, started}, return_when=asyncio.FIRST_COMPLETED)
            started.cancel()
            if engine.started.is_set():
                say("")
            await run

        def thread() -> None:
            try:
                asyncio.run(live())
                say("it stopped")
            except Exception as e:
                log.warning("chats_proxy_ended", extra={"error": str(e)[:200]})
                say(str(e) or type(e).__name__)

        self._thread = threading.Thread(target=thread, name="evokai-chats", daemon=True)
        self._thread.start()
        return await ready

    async def stop(self) -> None:
        """Stop listening: the apps' open connections end with it."""
        engine, thread, loop = self.engine, self._thread, self._loop
        self.engine = self._thread = self._loop = None
        if engine is None or thread is None or loop is None:
            return
        with contextlib.suppress(RuntimeError):  # it ended by itself
            loop.call_soon_threadsafe(engine.stop)
        await asyncio.to_thread(thread.join, 5)

    def pac(self) -> str:
        """The PAC file served now.

        Returns:
            Its JavaScript (everything direct when nothing runs).
        """
        if self.proxy is None or self.engine is None:
            return NOTHING
        return self.proxy.pac(self.engine.port)

    def serve(self, read: list[str]) -> str:
        """Read these tools and let the others through.

        Returns:
            A mark of the PAC's new content: with it the address changes, and the apps read the
            PAC again.
        """
        if self.proxy is not None:
            self.proxy.serve(read)
        return hashlib.sha256(self.pac().encode()).hexdigest()[:8]


NOTHING = 'function FindProxyForURL(url, host) {\n  return "DIRECT";\n}\n'
