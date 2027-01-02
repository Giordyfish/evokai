"""The chat apps on a person's computer: a proxy of their own, with values that come back.

Claude Desktop, ChatGPT and GitHub Copilot (and the first two's sites in a browser) cannot be
pointed at another address, so they are read on the way out: ``ProxyService`` and its engine, as in
a company, listening on this computer only. What differs here:

- **One person.** Every request is theirs, on their gateway: nobody is looked up, no account or
  session is remembered.
- **Values come back.** The chats keep a conversation on their servers, so a placeholder of an
  earlier message may return in a later answer, or when the conversation is opened again. The
  values stay in memory while Evokai runs (``MAX_VALUES``), and in an encrypted file of this
  computer unless the person turned that off (:mod:`evokai.desktop.kept`).
- **Everything written is read**, whatever the page, so a new page of an app does not let data out:
  the words of a search too, when they are in the address. Only what concerns the account (an
  invitation, a payment) goes on as it is: a placeholder in an address would break it.
- **For the person's own programs.** Another account of the computer, and a page of another site,
  get no value back.
- **A tool let through is not read at all**: its hosts leave the PAC, and pass unopened meanwhile.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import datetime as dt
import functools
import gzip
import hashlib
import json
import logging
import re
import secrets
import socket
import sys
import threading
import time
from collections.abc import Callable, Coroutine, Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote_plus, urlsplit

from cryptography import x509

from evokai.db import models as m
from evokai.desktop import copilot_files, peers, profile
from evokai.desktop import files as chat_files
from evokai.desktop.kept import Kept
from evokai.gateway import (
    chat_answers,
    chat_formats,
    checks,
    force,
    levels,
    marks,
    masking,
    rules,
    typed,
    uploads,
    wire,
)
from evokai.gateway.actions import Said, Watch
from evokai.gateway.ai_services import Blocks
from evokai.gateway.chatgpt_stream import QUIET, ChatGPTEvents, GuestLines, Turns
from evokai.gateway.proxy import ca, catalogue, writes
from evokai.gateway.proxy.adapters import (
    Adapter,
    Answer,
    FormatUnknown,
    Frame,
    FrameAdapter,
    Inspection,
    Request,
    Rewrite,
    Verdict,
    anything,
    claude,
    models,
    openai,
)
from evokai.gateway.proxy.catalogue import Host
from evokai.gateway.proxy.engine import Engine
from evokai.gateway.proxy.service import Decision, Pending, ProxyService, Stream, Who
from evokai.gateway.proxy.texts import Texts, unasked
from evokai.gateway.service import GatewayPerson
from evokai.gateway.tools import tool_of
from evokai.guard import attached, documents
from evokai.guard.words import KIND

log = logging.getLogger("evokai.desktop")

PORT = 18788
HOSTS: dict[str, tuple[Host, ...]] = {
    "claude": (
        Host("claude.ai"),
        Host("claude.com"),
        Host("claudeusercontent.com", wildcard=True),
        Host("api.anthropic.com"),
    ),
    "chatgpt": (
        Host("chatgpt.com"),
        Host(openai.CHATGPT_SOCKET),
        Host(uploads.STORAGE, wildcard=True),
    ),
    "copilot": tuple(
        h for h in catalogue.INTERCEPTED[catalogue.GITHUB] if h.name not in catalogue.IDENTITY_ONLY
    ),
    "m365_copilot": catalogue.INTERCEPTED[catalogue.MICROSOFT],
    "gemini": (*catalogue.INTERCEPTED[catalogue.GOOGLE], Host(chat_files.GOOGLE_FILES)),
    "le_chat": catalogue.INTERCEPTED[catalogue.MISTRAL],
    "grok": (*catalogue.INTERCEPTED[catalogue.XAI], Host(chat_files.GROK_FILES)),
    "cursor": catalogue.INTERCEPTED[catalogue.CURSOR],
    "windsurf": catalogue.INTERCEPTED[catalogue.WINDSURF],
    "amp": catalogue.INTERCEPTED[catalogue.AMP],
    "kiro": catalogue.INTERCEPTED[catalogue.KIRO],
}
"""Each chat tool's hosts. Not the ones that only name an account: there is one person here."""
DOMAINS = (*catalogue.NAME_CONSTRAINTS, uploads.STORAGE, chat_files.GOOGLE_FILES)
"""What this computer's certificate can sign for."""
MAX_VALUES = 50_000
MAX_SENT = 5000
"""Texts sent with something hidden that are remembered, as they were sent."""
MAX_UNSENT = 500
"""Messages that did not go whose words are remembered."""
_ADDRESS_BYTES = 100_000
LEFT_TIMES, LEFT_SECONDS = 3, 600
"""Programs that leave a connection to OneDrive at its start, before it is a refusal."""
MOST_AT_ONCE = 60 * 1024 * 1024
"""Bytes OneDrive takes in one request."""
MESSAGE_SECONDS = 30
"""A message of a stream that nobody could check in this time ends its request."""
RENEW_DAYS = 30
SHORTEST = 4
"""Characters of a value looked for in the other texts of a conversation."""
CHAT_FORMATS = (
    chat_formats.CLAUDE_CHAT,
    chat_formats.CHATGPT,
    chat_formats.CHATGPT_GUEST,
    chat_formats.ELSEWHERE,
    wire.ANY,
)

_CONVERSATIONS = {
    "claude.ai": re.compile(r"^/api/organizations/[^/]+/(?:chat_conversations|projects)(?:/|$)"),
    "chatgpt.com": re.compile(
        r"^/backend-(?:api|anon)/(?:f/)?(?:conversations?|user_system_messages|memories)(?:/|$)"
    ),
}
"""Where a chat app writes and reads again what the person typed."""


_CLAUDE_TALK = re.compile(r"^/api/organizations/[^/]+/chat_conversations/([^/]+)/completion$")
_stopped: contextvars.ContextVar[bool] = contextvars.ContextVar("evokai_stopped", default=False)
"""Whether the message being decided was refused: its files may have gone with it."""
_went: contextvars.ContextVar[Callable[[], None]] = contextvars.ContextVar(
    "evokai_went", default=lambda: None
)
"""What to do once the message being decided has gone: remember what was said of its files."""
_talk: contextvars.ContextVar[tuple[str, str]] = contextvars.ContextVar(
    "evokai_talk", default=("", "")
)
"""The site of the message being read, and its conversation where the address names it."""


def conversation(host: str, path: str) -> bool:
    """Whether a path holds a person's conversations (titles, projects, what they saved).

    Returns:
        True when it does.
    """
    found = _CONVERSATIONS.get(host)
    return found is not None and found.match(path) is not None


_ACCOUNT = re.compile(
    r"(?i)^/(?:(?:api|rest|ajax|trpc|backend-(?:api|anon)|v\d+|_|u/\d+|dashboard|settings"
    r"|(?:organizations|workspaces|teams)/[^/]+)/){0,4}"
    r"(?:accounts?|members?|users?|invites?|invitations?|referrals?|billing|payments?|checkout"
    r"|subscriptions?|customers?|sentinel)(?:/|$)"
)
"""Writes that go on as they are: an address in an invitation or an invoice must stay an address,
and ``sentinel`` carries the site's own proof that a browser is there. Any other text is masked.
Only where a site's own addresses begin: further on, the same word may be a name a person gave."""
_TYPED = frozenset({
    "keyword",
    "keywords",
    "message",
    "prompt",
    "q",
    "query",
    "search",
    "search_query",
    "search_term",
    "searchquery",
    "searchterm",
    "term",
    "text",
})
"""The names an address gives to what a person typed. Of others nobody knows what would break."""
_PAGES = (
    ".cloud.microsoft",
    ".github.com",
    ".github.dev",
    ".google.com",
    ".live.com",
    ".microsoft.com",
    ".office.com",
    ".office365.com",
    ".sharepoint.com",
    ".vscode.dev",
    ".x.com",
)
"""Whose pages have an AI of the ones read here inside: what they ask is the person's."""
_PUBLISHED = (
    ".claudeusercontent.com",
    "." + uploads.STORAGE,
    ".script.google.com",
    ".sites.google.com",
)
"""Where the providers put what their users publish: a page there is anybody's."""
_OTHERS = re.compile(r"(?i)/(?:shared?|shares|public|published|chat_snapshots)(?:/|$)")
"""What another person wrote, and may have put a placeholder in."""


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


def _digest(text: str) -> str:
    text = marks.without_note(text)
    return hashlib.sha256(text.strip().encode("utf-8", "surrogatepass")).hexdigest()[:32]


class Values(dict[str, str]):
    """Placeholder to value (the oldest are forgotten first)."""

    def __init__(self, kept: Kept | None = None) -> None:
        """Start with those of the last time.

        Args:
            kept: Where they stay when Evokai is closed; None keeps them in memory only.
        """
        super().__init__()
        self.kept = kept
        self.lock = False
        """Whether they get a lock in an answer (``marks.Locks``), as the last request had it."""
        self.unsent: dict[str, str] = {}
        """What the person wrote in the messages that did not go, with its data covered, by the
        number of the request that went instead (``Texts.ref``)."""
        self.mine: dict[str, None] = {}
        """The texts sent with something hidden, to the apps whose format nobody publishes: their
        digests."""
        self.marked: dict[str, str] = {}
        """What was written at the top of an answer, by its id: a page reads it again from the
        site, which does not have it."""
        self.due: dict[str, str] = {}
        """What the next answer of a page has to say, where the site numbers it only later."""
        if kept is not None:
            values, sent = kept.read()
            self.update(values)
            self.mine.update(dict.fromkeys(sent))
            self._trim()
            kept.rewrite(self, self.mine)

    def _trim(self) -> None:
        while len(self) > MAX_VALUES:
            del self[next(iter(self))]
        while len(self.mine) > MAX_SENT:
            del self.mine[next(iter(self.mine))]

    def __bool__(self) -> bool:
        """Whether an answer may hold something to put back.

        Returns:
            True for a value, or for a message that did not go.
        """
        return bool(len(self) or self.unsent)

    def own(self, text: str, *, escape: bool) -> str:
        """What the person wrote in a message that did not go, as the page shows it.

        Returns:
            Their words, covered, in place of the request sent instead (else the text as it is).
        """
        return unasked(marks.without_note(text), self.unsent.get, escape=escape)

    def wrote(self, text: str) -> str | None:
        """A message sent, when its conversation is opened again: what is hidden stays covered.

        Never asked about an answer, where the AI may repeat the same words.

        Returns:
            It; None for any other text.
        """
        return masking.covered(text) if _digest(text) in self.mine else None

    def sent(self, texts: Iterable[str]) -> None:
        """Remember texts that went with something hidden, to know them when they come back."""
        digests = dict.fromkeys(_digest(t) for t in texts if masking.TOKEN.search(t))
        new = [d for d in digests if d not in self.mine]
        for digest in digests:
            self.mine.pop(digest, None)
            self.mine[digest] = None
        self._trim()
        if self.kept is not None and new:
            self.kept.add({}, new)

    def not_sent(self, text: str) -> str:
        """Keep a message that does not go.

        Returns:
            Its number.
        """
        ref = secrets.token_hex(4)
        self.unsent[ref] = text
        while len(self.unsent) > MAX_UNSENT:
            del self.unsent[next(iter(self.unsent))]
        return ref

    def answered(self, message: str, mark: str) -> None:
        """Remember the mark an answer carried."""
        self.marked[message] = mark
        while len(self.marked) > MAX_UNSENT:
            del self.marked[next(iter(self.marked))]

    def remember(self, values: dict[str, str]) -> None:
        """Keep a request's placeholders."""
        new = {t: v for t, v in values.items() if self.get(t) != v}
        for token, value in list(values.items()):
            self.pop(token, None)
            self[token] = value
        self._trim()
        if self.kept is not None and new:
            self.kept.add(new)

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


class _Storage(anything.Anything):
    """ChatGPT's storage: its page sends a file there, alone and without saying who it is."""

    name = "storage"
    provider = catalogue.OPENAI

    def inspect(self, req: Request) -> Inspection | None:
        """Nothing beside the files, which are read before.

        Returns:
            None.
        """
        del req
        return None


STORAGE = _Storage()


class OnePerson(ProxyService):
    """The proxy's decisions for the one person of this computer."""

    reads_uploads = True

    def __init__(self, svc: Any, person: GatewayPerson, kept: Kept | None = None) -> None:
        """Wire the proxy to the person's gateway (called on the service's loop)."""
        super().__init__(svc)
        # A program's own calls to a provider's API: only their known secrets and data are hidden.
        self.adapters = [a for a in self.adapters if not isinstance(a, models.Model)]
        self.longest = 16 * 1024**3
        self.home = asyncio.get_running_loop()
        self.person = person
        self.values = Values(kept)
        self.announced = uploads.Announced()
        """The names of the files the next requests send."""
        self.repeated: dict[str, frozenset[str]] = {}
        """What the person said of the files inside messages (``Checker.decided``)."""
        self.hid_file: set[str] = set()
        """The sites a file went to with something hidden, whose AI was not told yet."""
        self.explained: dict[str, None] = {}
        """The conversations whose AI knows what a placeholder is."""
        self.turns = Turns(self.values, self._shown, lambda: self._says(openai.CHATGPT))
        """The answers ChatGPT sends on its WebSocket."""
        self.reload: Callable[[], None] = lambda: None
        """Told once that ChatGPT's page has to be loaded again."""
        self._told_reload = False
        self._unread_sockets: set[str] = set()
        self.blocks = Blocks()
        """The AI services nobody may reach from this computer."""
        self.pieces = copilot_files.Pieces()
        """The files given to Microsoft 365 Copilot that are not all here yet."""
        self._left: list[float] = []
        self.untrusted = 0.0
        """When a program last refused this computer's certificate for OneDrive."""
        self.asks = True
        self.lets_go = False
        """Nothing goes on before ``serve`` says what is read and what is blocked: a connection let
        through meanwhile would stay unread as long as it lives."""

    def serve(self, hosts: tuple[Host, ...], blocks: Blocks) -> None:
        """Read these hosts, refuse the services blocked here and let everything else through."""
        # The engine asks from its own thread: what lets a host go is set last.
        self.blocks = blocks
        self.hosts = hosts
        self.lets_go = True

    # The person is known: nothing is learnt, bound or looked up

    async def refresh(self) -> None:
        """Nothing to read again: the choices are given to ``serve``."""

    def connect(self, host: str, port: int) -> str | None:
        """What is not read goes on unopened, but the services blocked here.

        The PAC file sends here only the hosts that are read. A program that takes one proxy for
        all it does (the Claude Code inside Claude Desktop) sends the rest too: connectors,
        packages, the person's own servers, on any port.

        Returns:
            ``intercept``, ``tunnel``, ``check`` or None (refused).
        """
        role = super().connect(host, port)
        if role is not None or not self.lets_go:
            return role
        return "tunnel" if self.blocks.match(host) is None else None

    @staticmethod
    def learns(method: str, host: str, path: str) -> str | None:
        """No account is learnt.

        Returns:
            None.
        """
        del method, host, path
        return None

    @staticmethod
    def confirms(host: str, path: str) -> bool:
        """No login is bound.

        Returns:
            False.
        """
        del host, path
        return False

    async def session_accepted(self, req: Request) -> None:
        """No session is bound."""

    async def proved(self, upgrade: Request, adapter: FrameAdapter) -> None:
        """Nor a WebSocket's login."""

    async def allowance(self, head: Request, adapter: Adapter) -> tuple[int, bool]:
        """Whoever uses this computer is known.

        Returns:
            The longest body that is read, and True.
        """
        del head, adapter
        return self.max_body, True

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
        if copilot_files.HOST.matches(host):
            return copilot_files.FILES  # only what ``leaves`` did not let go
        if host.lower().endswith("." + uploads.STORAGE):
            return STORAGE if method in ("PUT", "POST", "PATCH") else None
        if catalogue.canonical_host(host) in catalogue.IDENTITY_ONLY:
            return None
        found = super().adapter(method, host, path)
        writes = found is not None and (
            (found.mask and not conversation(host, path))
            or (found.hides == wire.ANY and not anything.asks(path))
        )
        account = _ACCOUNT.match(path) and catalogue.provider_of(host) != catalogue.GITHUB
        return None if writes and account else found

    def strange(self, client: int, server: int) -> bool:
        """Whether a connection comes from another account of this computer.

        Returns:
            True when it surely does.
        """
        return peers.of_another(client, server)

    def foreign(self, req: Request) -> bool:
        """Whether a page of another site makes a request, as a browser says it.

        Returns:
            True for it. An app's own page, and what is no page, are the person's.
        """
        origin = req.header("origin").strip().lower()
        if origin == "null":  # a frame that hides where it is from
            return req.header("sec-fetch-site") in ("cross-site", "same-site")
        if not origin.startswith(("http://", "https://")):
            return False
        with contextlib.suppress(ValueError):
            host = urlsplit(origin).hostname or ""
            if host == catalogue.canonical_host(req.host):
                return False
            if f".{host}".endswith(_PUBLISHED):
                return True
            read = any(h.matches(host) for hosts in HOSTS.values() for h in hosts)
            return not read and not f".{host}".endswith(_PAGES)
        return True

    async def typed_in(self, req: Request) -> str | None:
        """Hide what a search, or a prompt in an address, holds.

        Returns:
            The query that goes instead, or None (unchanged).
        """
        if not self._any_typed(req.query):
            return None
        return await self._at_home(self._typed_in(req))

    @staticmethod
    def _any_typed(query: str) -> bool:
        names = (piece.partition("=")[0] for piece in query.split("&"))
        return any(unquote_plus(n).lower() in _TYPED for n in names)

    async def _typed_in(self, req: Request) -> str | None:
        who = await self._who(None, None)
        if who.gw is None or who.person is None or copilot_files.HOST.matches(req.host):
            return None
        provider, surface = _place(req.host)
        policy = self._policy(who.gw, who.person, provider, surface)
        pieces = [piece.partition("=") for piece in req.query.split("&")]
        at = [i for i, (n, _, v) in enumerate(pieces) if v and unquote_plus(n).lower() in _TYPED]
        old = [unquote_plus(pieces[i][2]) for i in at]
        new, _, _ = await self._hidden(who.gw, policy, old)
        if new == old:
            return None
        for i, text in zip(at, new, strict=True):
            pieces[i] = (pieces[i][0], "=", quote(text, safe=""))
        return "&".join("".join(p) for p in pieces)

    async def _hidden(
        self, gw: m.Application, policy: Any, texts: list[str]
    ) -> tuple[list[str], dict[str, str], bool]:
        """Texts that are no message, without what the policy acts on, whether it hides or refuses.

        Returns:
            The texts, the kind of each placeholder put in them, and whether all that the policy
            looks for could be looked for.
        """
        plan = checks.find_plan(
            policy,
            key=bytes.fromhex(self.svc.guard.keyed("gateway-mask", gw.id, self.person.key_id)),
            known=self.svc.guard.known_secrets,
            own=self.person.own(),
        )
        words = policy.words if policy.words and policy.words.hide else None
        if words is not None:
            key = bytes.fromhex(self.svc.guard.keyed("gateway-mask", gw.id, self.person.key_id))
            plan = plan or masking.Plan(key, False, frozenset(), only=frozenset())
            plan = replace(plan, words=words)
        texts = [self.values.hide(t) for t in texts]
        if plan is None:
            return texts, {}, True
        level = None
        if policy.enforced("pii.model") and sum(map(len, texts)) <= writes.LEVEL_TEXT:
            level = levels.open_(policy, self.person.own(), chat=True)
        if level is not None:
            await level.learn(texts, self.svc.guard.detector)
            if level.unchecked:
                return texts, {}, False
        masker = masking.Masker(plan, level=level)
        long = sum(map(len, texts)) > masking.THREAD_CHARS
        texts = await asyncio.to_thread(masker.texts, texts) if long else masker.texts(texts)
        self.values.remember(masker.values)
        return texts, masker.kinds, True

    @staticmethod
    def leaves(head: Request) -> bool:
        """Everything on OneDrive but the files Copilot's page puts there.

        Returns:
            True for what goes on as it came.
        """
        return copilot_files.HOST.matches(head.host) and not copilot_files.given(head)

    def distrusted(self, host: str, why: str) -> None:
        """Remember that a program does not take the certificate for OneDrive.

        Some say so; others only leave, as any program may do once: it counts when it goes on.
        """
        if not copilot_files.HOST.matches(host):
            return
        now = time.time()
        if not why.startswith("The client does not trust"):  # the engine's words
            self._left = [*(at for at in self._left if at > now - LEFT_SECONDS), now]
            if len(self._left) < LEFT_TIMES:
                return
        self.untrusted = now
        log.info("onedrive_certificate_refused")

    async def _said(self, key: str) -> str:
        """A text of Evokai's, in the person's words and language.

        Returns:
            It.
        """
        return self.texts((await self._who(None, None)).gw).get(key)

    async def _given(self, req: Request, adapter: Adapter, unreadable: str) -> Decision:
        """A file, or a piece of it, that Copilot's page puts on OneDrive.

        Returns:
            What goes: the whole file with its last piece, its data hidden.
        """
        piece = None if unreadable else copilot_files.Pieces.of(req)
        told: bytes | Answer | None = None
        if piece is not None and not piece.total:
            return Decision(None, adapter=adapter.name)
        who = await self._who(None, None)
        if who.gw is not None and rules.blocked(
            who.gw.gateway or {}, who.person, copilot_files.TOOL
        ):
            self.refused("gateway.tool", adapter.name)
            said = self.texts(who.gw).refusal("gateway.tool")
            return Decision(adapter.failed(req, said), adapter=adapter.name)
        if piece is not None and piece.total > min(self.max_body, MOST_AT_ONCE):
            if piece.first:
                kind = uploads.File("", req.body).kind
                long = uploads.File("", b"", False, kind, piece.session, long_for=piece.total)
                upload = uploads.Upload([long], lambda _: b"")
                chosen = await self._chosen(req, adapter, upload, piece.total)
                if isinstance(chosen, Answer):
                    return Decision(chosen, adapter=adapter.name)
                self.pieces.let(piece)
            if self.pieces.passes(piece):
                return Decision(None, adapter=adapter.name)
        elif piece is not None:
            told = self.pieces.add(piece, req.body)
            for seconds in (copilot_files.AGAIN_SECONDS, copilot_files.WAIT_SECONDS):
                self.home.call_later(seconds + 1, self.pieces.forget)
        if piece is None or told is None:
            log.warning("file_piece_missing")
            self.refused("input.unread", adapter.name)
            said = await self._said("file_piece")
            return Decision(adapter.failed(req, said), adapter=adapter.name)
        if isinstance(told, Answer):
            return Decision(told, adapter=adapter.name)
        file = await asyncio.to_thread(copilot_files.as_file, told)
        files = await self._chosen(req, adapter, uploads.Upload([file], lambda new: new[0].data))
        if isinstance(files, Answer):
            return Decision(files, adapter=adapter.name)
        data = files[0].data if files else told
        if data == req.body:
            return Decision(None, adapter=adapter.name)
        ranged = {"content-range": f"bytes 0-{len(data) - 1}/{len(data)}"}
        return Decision(
            Rewrite(data, ranged if req.header("content-range") else {}), adapter=adapter.name
        )

    def masks(self, adapter: Adapter, req: Request) -> str:
        """The chats can be masked too: their values are kept.

        Returns:
            The format.
        """
        return adapter.masks or adapter.hides_as(req)

    def generic(self, req: Request) -> str:
        """A request of a known surface in a new shape is hidden and shown again all the same.

        Returns:
            The generic format.
        """
        del req
        return wire.ANY

    def frame_masks(self, adapter: FrameAdapter) -> str:
        """The messages of a WebSocket can be masked too.

        Returns:
            The format.
        """
        return adapter.masks or adapter.hides

    def keep(self, values: dict[str, str]) -> None:
        """What a WebSocket's message hid comes back in its answers, and later."""
        self.values.remember(values)

    def _says(self, host: str) -> Watch | None:
        """The controls on the text of a chat's answers, for one that comes with no request here.

        The engine asks, from a thread of its own; nothing is recorded, as the answer was read when
        it came the first time.

        Returns:
            They, or None when no one is on.
        """
        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        if here is self.home or not self.home.is_running():
            return None
        try:
            who = asyncio.run_coroutine_threadsafe(self._who(None, None), self.home).result(5)
        except TimeoutError:
            log.warning("chat_policy_not_read")
            return None
        if who.gw is None:
            return None
        policy = self._policy(who.gw, who.person, *_place(host))
        known = self.svc.guard.known_secrets
        watch = Watch(policy, lambda *_: None, lambda *_: "", known)
        return watch if watch.says else None

    def _shown(self, notice: str) -> None:
        with contextlib.suppress(RuntimeError):  # the service is stopping
            self.home.call_soon_threadsafe(self.gws.notice_shown, self.person, notice)

    def transform(
        self,
        pending: Pending,
        status: int,
        content_type: str,
        encoding: str,
        inner: str = "",
    ) -> Any:
        """What puts the values back in an answer; ChatGPT's may go on elsewhere.

        Returns:
            The transform, or None.
        """
        kind, restore = pending.restore or ("", None)
        # Gemini's page opens a conversation again with a request like any other of its own.
        page = kind == wire.ANY and pending.surface == "gemini" and not pending.record
        if restore is not None and (page or kind == chat_formats.ELSEWHERE):
            if not wire.Answer.reads(content_type, encoding):
                return None
            shown = chat_answers.Shown(
                self.values,
                said=self._said_in(chat_answers.GEMINI_HOST if page else claude.HOST),
            )
            return chat_answers.Elsewhere(shown, content_type, encoding, inner)
        if restore is not None and kind == chat_formats.CHATGPT_GUEST:
            if status < 400 and "ndjson" in content_type and encoding.lower() in ("", "identity"):
                return GuestLines(restore)
        out = super().transform(pending, status, content_type, encoding, inner)
        if isinstance(out, masking.Transform) and isinstance(out.events, ChatGPTEvents):
            self.turns.follow(out.r, out.events)
        return out

    def unsaid(self, pending: Pending, transform: Any, content_type: str, outcome: str) -> None:
        """An answer ended: its notice waits on the WebSocket only if the answer goes on there."""
        super().unsaid(pending, transform, content_type, outcome)
        if pending.restore is not None:
            self.turns.ended(pending.restore[1])
            with contextlib.suppress(RuntimeError):  # the service is stopping
                self.home.call_soon_threadsafe(self.home.call_later, QUIET + 1, self._stale)

    def _said_in(self, host: str) -> Said | None:
        watch = self._says(host)
        return Said(watch) if watch is not None else None

    def _stale(self) -> None:
        if not self.turns.stale:
            self._told_reload = False
        elif not self._told_reload:
            self._told_reload = True
            log.warning("chatgpt_page_opened_before")
            self.reload()

    def joiner(self, adapter: FrameAdapter) -> Any:
        """What puts the values back in the server's messages.

        Returns:
            It, or None for the WebSockets that do it themselves.
        """
        if adapter.hides == chat_formats.CHATGPT:
            return self.turns
        return wire.Joiner(self.values) if adapter.hides == wire.ANY else None

    def _socket(self, host: str) -> None:
        """ChatGPT was sent to a WebSocket on this host: said once in the log if it is not read."""
        if host and host not in self._unread_sockets and self.connect(host, 443) != "intercept":
            self._unread_sockets.add(host)
            log.warning("chatgpt_socket_not_read", extra={"host": host})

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

    def cut(self, head: Request, who: Who, left: int) -> None:
        """Record a stream that ended in the middle of a message."""
        record = functools.partial(super().cut, head, who, left)
        with contextlib.suppress(RuntimeError):  # the service is stopping
            self.home.call_soon_threadsafe(record)

    def done(self, *args: Any, **kwargs: Any) -> None:
        """Record a request whose answer ended."""
        record = functools.partial(super().done, *args, **kwargs)
        with contextlib.suppress(RuntimeError):  # the service is stopping
            self.home.call_soon_threadsafe(record)

    async def decide(self, req: Request, adapter: Adapter, unreadable: str = "") -> Decision:
        """Check a request; the values it hides are remembered for the conversation.

        Returns:
            The decision.
        """
        return await self._at_home(self._decide(req, adapter, unreadable))

    async def stream(self, head: Request, adapter: Adapter) -> Stream | Answer:
        """Check a request that is a stream before its first message.

        Returns:
            What reads its messages, or the refusal.
        """
        return await self._at_home(super().stream(head, adapter))

    async def _files(
        self, req: Request, adapter: Adapter
    ) -> tuple[Request, uploads.Back | None] | Decision:
        """The files a request sends: each is hidden, or the person says what to do with it.

        Returns:
            The decision when nothing is left to read. Otherwise the request without its files,
            and what puts those that go back in it (None when it has none).
        """
        upload = await asyncio.to_thread(uploads.find, req, self.announced)
        if upload is None:
            return req, None
        files = await self._chosen(req, adapter, upload)
        if isinstance(files, Answer):
            return Decision(files, adapter=adapter.name)
        if files is None and not upload.size:
            return req, None
        files = upload.files if files is None else files
        if upload.size:
            try:
                files = [replace(files[0], data=uploads.padded(files[0].data, upload.size))]
            except ValueError:
                log.warning("file_longer_than_said", extra={"adapter": adapter.name})
                said = await self._said("file_changed")
                return Decision(adapter.failed(req, said), adapter=adapter.name)
        if upload.only:
            if all(new is old for new, old in zip(files, upload.files, strict=True)):
                return Decision(None, adapter=adapter.name)
            body = await asyncio.to_thread(upload.write, files)
            return Decision(Rewrite(body), adapter=adapter.name)
        body, back = await asyncio.to_thread(upload.without, files)
        return replace(req, body=body, _json=None, _parsed=False), back

    async def _reads_pictures(self, req: Request) -> bool:
        """Whether a request says a picture comes next, and pictures are read.

        Returns:
            True when it may go covered, with another length.
        """
        said = uploads.announced(req)
        if said is None or documents.extension(said[1]) not in uploads.IMAGES:
            return False
        who = await self._who(None, None)
        if who.gw is None or who.person is None:
            return False
        return attached.on(self._policy(who.gw, who.person, *_place(req.host)))

    async def _chosen(
        self, req: Request, adapter: Adapter, upload: uploads.Upload, length: int = 0
    ) -> list[uploads.File] | Answer | None:
        """What goes of the files of a request.

        Returns:
            Them, the refusal when one must not go, or None when no policy is about them.
        """
        who = await self._who(None, None)
        if who.gw is None or who.person is None:
            return None
        provider, surface = _place(req.host)
        size = length or len(req.body)
        if rules.blocked(who.gw.gateway or {}, who.person, tool_of(provider, surface)):
            self._stopped(who.gw, who.person, adapter.name, "gateway.tool", req.host, size)
            return adapter.failed(req, self.texts(who.gw).refusal("gateway.tool"))
        checker = chat_files.Checker(
            self.gws,
            who.gw,
            who.person,
            self._policy(who.gw, who.person, provider, surface),
            tool_of(provider, surface),
            provider,
            surface,
            self.values.remember,
            self.repeated,
            # A message has the files of the ones before too.
            repeats=not upload.only and not chat_files.takes(req.method, req.path),
            talk=_talk_of(req),
        )
        files = await checker.files(upload)
        if files is not None:
            if checker.repeats:
                _went.set(checker.gone)  # the message may still be cancelled: see _decide
            else:
                checker.gone()
        if checker.events:
            self.gws._later(self.svc.guard.store_events(checker.events))
        if checker.values:
            self.hid_file.add(_site(req.host))
        if files is not None:
            return files
        control = checker.stopped or "input.unread"
        self._stopped(who.gw, who.person, adapter.name, control, req.host, size)
        return adapter.failed(req, self.texts(who.gw).get("cancelled"))

    def _stopped(
        self,
        gw: m.Application,
        person: GatewayPerson,
        adapter: str,
        control: str,
        host: str,
        size: int,
    ) -> None:
        """Record something that does not go, and is no message."""
        provider, surface = _place(host)
        self.refused(control, adapter)
        self.gws._later(
            self.gws._record(
                gw,
                person,
                provider,
                "",
                "blocked",
                403,
                size,
                time.perf_counter(),
                control=control,
                surface=surface,
            )
        )

    async def too_long(self, req: Request, adapter: Adapter, length: int) -> Answer | None:
        """A file too long to be read goes only with the person's yes; anything else does not.

        Args:
            req: The request, without its body.
            adapter: Its adapter.
            length: How long its body is.

        Returns:
            The refusal, or None when it goes as it is.
        """
        file = None
        if adapter.mask or adapter.hides in CHAT_FORMATS:
            file = uploads.too_long(req, length, self.announced)
            if file is None and chat_files.takes(req.method, req.path):
                # The form of an upload: its name is inside, and is not read either.
                file = uploads.File("", b"", False, session=secrets.token_hex(8), long_for=length)
        if file is None:
            return self.too_large(adapter, req)
        upload = uploads.Upload([file], lambda _: b"")
        chosen = await self._at_home(self._chosen(req, adapter, upload, length))
        return chosen if isinstance(chosen, Answer) else None

    async def _decide(self, req: Request, adapter: Adapter, unreadable: str = "") -> Decision:
        if adapter is copilot_files.FILES:
            return await self._given(req, adapter, unreadable)
        # A coding tool's requests repeat the whole conversation: the gateway reads their files.
        chat = adapter.mask or adapter.hides in CHAT_FORMATS
        if unreadable or not chat:
            return await self._message(req, adapter, unreadable)
        reads = await self._reads_pictures(req)
        said = self.announced.note(req, self.max_body, pictures=reads)
        if said is not None:
            req = replace(req, body=said.body, _json=None, _parsed=False)
        _went.set(lambda: None)
        told = await self._files(req, adapter)
        if isinstance(told, Decision):
            return told
        rest, back = told
        _stopped.set(False)
        decision = await self._message(rest, adapter)
        if not isinstance(decision.verdict, Answer) and not _stopped.get():
            _went.get()()
        if back is not None and not isinstance(decision.verdict, Answer):
            now = decision.verdict or Rewrite(rest.body)
            try:
                body = await asyncio.to_thread(back, now.body, whole=not _stopped.get())
            except ValueError:
                self.dropped(decision)
                log.warning("file_out_of_place", extra={"adapter": adapter.name})
                said = await self._said("file_changed")
                return Decision(adapter.failed(req, said), adapter=adapter.name)
            decision.verdict = replace(now, body=body)
        if said is not None and not isinstance(decision.verdict, Answer):
            now = decision.verdict or said
            decision.verdict = replace(now, headers={**now.headers, **said.headers})
        return decision

    @staticmethod
    def refused(reason: str, adapter: str = "") -> None:
        """The same, remembered while the message is being decided."""
        _stopped.set(True)
        ProxyService.refused(reason, adapter)

    async def _message(self, req: Request, adapter: Adapter, unreadable: str = "") -> Decision:
        named = _CLAUDE_TALK.match(req.path) if req.host == "claude.ai" else None
        _talk.set((_site(req.host), named[1] if named else ""))
        decision = await super().decide(req, adapter, unreadable)
        pending = decision.pending
        if adapter.hides == chat_formats.CHATGPT and conversation(req.host, req.path):
            sent = pending.restore[1] if pending is not None and pending.restore else None
            self.turns.expect(sent, _conversation_of(req))
        if pending is None:
            return decision
        kind = pending.restore[0] if pending.restore is not None else self.masks(adapter, req)
        if kind not in CHAT_FORMATS:
            return decision
        if self.foreign(req):
            if kind in (wire.ANY, chat_formats.ELSEWHERE):
                pending.restore = None  # their answers have every value known here
            return decision
        if pending.restore is not None:
            restore = pending.restore[1]
            self.values.remember(restore.values)
            restore.values = self.values
            if kind != wire.ANY:  # it says nothing of the locks
                self.values.lock = restore.lock
        elif self.values or kind == wire.ANY:
            # A generic answer may begin before the request ends: what it hides comes later.
            pending.restore = (kind, masking.Restore(self.values))
        if pending.restore is not None and isinstance(adapter, claude.Rpc | anything.Gemini):
            self._marks(pending.restore[1], *adapter.answers(req))
        if pending.restore is not None and decision.verdict is None:
            # Nothing hidden now, but the answer may repeat what an earlier message hid.
            decision.verdict = Rewrite(req.body, {"accept-encoding": "identity"})
        return decision

    def _marks(self, restore: masking.Restore, answer: str, page: str) -> None:
        """The answer comes on another request: the mark waits there for it."""
        mark = restore.take_notice() if answer or page else ""
        if mark and answer:
            self.values.answered(answer, mark)
        elif mark:
            self.values.due[page] = mark
            while len(self.values.due) > MAX_UNSENT:
                del self.values.due[next(iter(self.values.due))]

    async def _masked(
        self, kind: str, found: Any, checked: checks.Checked
    ) -> masking.Masked | None:
        """The same, remembering what goes to an app that does not say which texts are whose.

        Returns:
            The masked request, or None when nothing is masked.
        """
        masked = await super()._masked(kind, found, checked)
        # In an editor the same words may come back in the code.
        chat = checked.tool in typed.CHATS
        if masked is not None and masked.values and chat:
            if kind == wire.ANY:
                self.values.sent(found.data["texts"])
            elif kind == chat_formats.ELSEWHERE and found.data["prompt"]:
                self.values.sent([found.data["prompt"]])
        return self._explained(kind, found, masked) if chat and not checked.block else masked

    def _explained(
        self, kind: str, found: Inspection, masked: masking.Masked | None
    ) -> masking.Masked | None:
        """Tell the AI of a chat what the placeholders are, once in each conversation.

        Returns:
            The masked request.
        """
        if found.count or found.quiet or not isinstance(found.data, dict):
            return masked
        site, talk = _talk.get()
        files, talk = site in self.hid_file, talk or str(found.data.get("conversation_id") or "")
        if not files and (masked is None or not masked.values):
            return masked
        if talk and talk in self.explained:
            return masked
        at = _message_of(kind, found.data, files=files)
        if at is None:
            return masked
        holder, key = at
        holder[key] = f"{holder[key]}\n\n{marks.NOTE}"
        self.hid_file.discard(site)
        if talk:
            self.explained[talk] = None
            while len(self.explained) > MAX_UNSENT:
                del self.explained[next(iter(self.explained))]
        body = uploads.dumped(found.data)
        return replace(masked, body=body) if masked else masking.Masked(body, {}, {})

    async def _covered(self, found: Inspection, checked: checks.Checked) -> str | None:
        """What the person wrote in a message that does not go, with its data covered.

        Returns:
            It, or None when it could not be read.
        """
        text = _written(found)
        plan = checked.mask
        if plan is None and (gw := await self.gws.gateway(self.person.application_id)) is not None:
            policy = rules.policy(self.svc.guard, gw, self.person, checked.tool)
            key = bytes.fromhex(self.svc.guard.keyed("gateway-mask", gw.id, self.person.key_id))
            known = self.svc.guard.known_secrets
            plan = checks.find_plan(policy, key=key, known=known, own=self.person.own())
        if plan is not None:
            detector = self.svc.guard.detector
            text, masked = await masking.mask_text(text, plan, checked.level, detector)
            if masked.unchecked:
                return None
            self.values.remember(masked.values)
        return masking.covered(self.values.hide(text))

    async def refuse(
        self,
        adapter: Adapter,
        req: Request,
        found: Inspection,
        said: Texts,
        refusal: str,
        checked: checks.Checked,
    ) -> tuple[Verdict, tuple[str, masking.Restore] | None]:
        """In a chat the page goes on showing what the person wrote, with its data covered.

        The site has the request that went instead, and its page draws the message from there.

        Returns:
            What goes instead, and what puts the person's words back in its answer.
        """
        kind = self.masks(adapter, req)
        if kind not in CHAT_FORMATS or kind == wire.ANY:
            return await super().refuse(adapter, req, found, said, refusal, checked)
        numbered = copy.copy(said)
        if (wrote := await self._covered(found, checked)) is not None:
            numbered.ref = self.values.not_sent(wrote)
        verdict, _ = await super().refuse(adapter, req, found, numbered, refusal, checked)
        if not isinstance(verdict, Rewrite):
            return verdict, None
        restore = masking.Restore({})
        restore.lock = self.values.lock
        return Rewrite(verdict.body, {"accept-encoding": "identity"}), (kind, restore)

    def messages(self, head: Request, who: Who) -> Callable[[bytes], bytes | None]:
        """The messages of a stream, masked one by one.

        The engine lives in a thread of its own (:class:`Chats`): it waits here while the
        service's loop decides.

        Returns:
            A message to what goes instead, or None when it must not go.
        """
        del who
        adapter = anything.PartOfStream()

        async def decide(message: bytes) -> Decision:
            force.can_wait.set(False)  # every other request waits with this one
            return await self._decide(replace(head, body=message), adapter)

        def read(message: bytes) -> bytes | None:
            asked = asyncio.run_coroutine_threadsafe(decide(message), self.home)
            verdict = asked.result(MESSAGE_SECONDS).verdict
            if isinstance(verdict, Answer):
                return None
            return message if verdict is None else verdict.body

        return read

    async def _mask(
        self, req: Request, found: Inspection, who: Who, provider: str
    ) -> Verdict | str | None:
        """A title, a project's text: the known values and what the policy finds.

        It is hidden whether the policy hides or refuses: an app does not show why one of its own
        writes failed.

        Returns:
            The rewritten request, None (unchanged), or why it must not go.
        """
        if who.gw is None or who.person is None:
            return None
        surface = found.surface or _place(req.host)[1]
        saved = conversation(req.host, req.path) or chat_files.takes(req.method, req.path)
        if saved and rules.blocked(who.gw.gateway or {}, who.person, tool_of(provider, surface)):
            self._stopped(who.gw, who.person, "mask", "gateway.tool", req.host, len(req.body))
            return self.texts(who.gw).refusal("gateway.tool")
        policy = self._policy(who.gw, who.person, provider, surface)
        texts, kinds, looked = await self._hidden(who.gw, policy, found.data.texts)
        if not looked:
            return self.texts(who.gw).refusal("pii.model")
        events, record = checks.event_rows(who.gw.id, who.person.shown, provider, "")
        for control in force.VALUES:
            some = sorted({
                k for k in kinds.values() if checks.control_of(k) == control and k != KIND
            })
            if not some:
                continue
            named = {"types" if control == "pii.model" else "rules": some}
            record(control, min(some), "redacted", named)
        if KIND in kinds.values():  # apart: they are the person's own, and no company's
            record(checks.control_of(KIND), KIND, "redacted", {})
        await self._keep(req, found.text, who, who.gw, events)
        if texts == found.data.texts:
            return None
        new = found.data.write(texts)
        return None if new == req.body else Rewrite(new)

    def rereads(self, method: str, host: str, path: str) -> bool:
        """Conversations opened again; elsewhere, while some value is known.

        Returns:
            True for them.
        """
        if copilot_files.HOST.matches(host) or _OTHERS.search(path):
            return False
        if chat_files.takes(method, path):
            return True
        if len(self.values) and chat_files.gives(method, host, path):
            return True
        if host == openai.CHATGPT and openai.SOCKET_ADDRESS.match(path):
            return True
        if _elsewhere(host, path):
            return True
        # A message that did not go is told from its words, also after Evokai was started again.
        return conversation(host, path) or (
            bool(self.values) and catalogue.provider_of(host) in catalogue.GENERIC
        )

    def reread(
        self, content_type: str, encoding: str, host: str = "", path: str = "", query: str = ""
    ) -> Any:
        """The transform of a saved conversation, or of an answer that goes on.

        Returns:
            It, or None for anything but text.
        """
        enc = encoding.strip().lower()
        file = chat_files.gives("GET", host, path)
        if file and chat_files.Returned.reads(content_type, enc):
            return chat_files.Returned(self.values, enc)
        if _elsewhere(host, path) and wire.Answer.reads(content_type, encoding):
            due = anything.session_of(query)
            shown = chat_answers.Shown(self.values, due, self._said_in(host))
            return chat_answers.Elsewhere(shown, content_type, encoding)
        if host == openai.CHATGPT and openai.SOCKET_ADDRESS.match(path):
            return _Address(self._socket, enc) if enc in ("", "identity", "gzip") else None
        resumed = host == openai.CHATGPT and openai.RESUME.match(path)
        if resumed and "event-stream" in content_type and enc in ("", "identity", "gzip"):
            return self.turns.resumed(enc)
        # Text by text, where nobody says which ones the person wrote (``Values.wrote``).
        each = "json" not in content_type.lower() or (
            catalogue.provider_of(host) in catalogue.GENERIC
        )
        if each and wire.Answer.reads(content_type, encoding):
            return wire.Answer(self.values, content_type, encoding, own=self.values.wrote)
        if "json" not in content_type.lower() or enc not in ("", "identity", "gzip", "deflate"):
            return None
        watch = self._says(host) if conversation(host, path) else None
        return chat_formats.Reread(
            self.values,
            "" if enc == "identity" else enc,
            lock=self.values.lock,
            said=Said(watch) if watch is not None else None,
        )


def _message_of(kind: str, data: dict[str, Any], *, files: bool) -> tuple[Any, Any] | None:
    """Where the message the person wrote is in a chat's request.

    Args:
        kind: The request's format.
        data: The parsed request, with its values hidden.
        files: Whether they gave a file: the message may hold no placeholder.

    Returns:
        Its holder and its key, or None when nothing tells it from the rest.
    """
    if isinstance(data.get("prompt"), str):
        return data, "prompt"
    if kind == chat_formats.CHATGPT:
        try:
            parts = data["messages"][-1]["content"]["parts"]
        except (KeyError, IndexError, TypeError):
            return None
        at = [i for i, p in enumerate(parts) if isinstance(p, str)]
        return (parts, at[-1]) if at else None
    texts = data.get("texts") if kind == wire.ANY else None
    if not isinstance(texts, list):
        return None
    hidden = [i for i, t in enumerate(texts) if masking.TOKEN.search(t)]
    if hidden:
        return texts, max(hidden, key=lambda i: len(texts[i]))
    said = [i for i, t in enumerate(texts) if len(t.split()) > 1 and not t.startswith("Mozilla/")]
    return (texts, said[0]) if files and len(said) == 1 else None


def _elsewhere(host: str, path: str) -> bool:
    """Whether an answer may be drawn from here with no message in the same request.

    Returns:
        True for claude.ai's conversations and for Gemini's page.
    """
    if host == claude.HOST:
        return chat_answers.CLAUDE_PATH.match(path) is not None
    return host in (chat_answers.GEMINI_HOST, "gemini.google.com")


def _site(host: str) -> str:
    return "/".join(_place(host))


def _place(host: str) -> tuple[str, str]:
    """The provider and the surface of a chat's host, for its rules.

    Returns:
        Them.
    """
    if any(h.matches(host) for h in HOSTS["chatgpt"]):
        return catalogue.OPENAI, "chatgpt"
    if copilot_files.HOST.matches(host):
        return catalogue.MICROSOFT, copilot_files.TOOL
    provider = catalogue.provider_of(host) or catalogue.ANTHROPIC
    if provider == catalogue.ANTHROPIC:
        return provider, "web_chat"
    return provider, anything.surface_of(host)


def _written(found: Inspection) -> str:
    """What the person wrote in the message of a chat, without its files.

    Returns:
        The text.
    """
    data = found.data if isinstance(found.data, dict) else {}
    if isinstance(data.get("prompt"), str):
        return data["prompt"]
    try:
        parts = data["messages"][-1]["content"]["parts"]
    except (KeyError, IndexError, TypeError):
        return found.text
    return "\n".join(p for p in parts if isinstance(p, str))


_IN_PATH = re.compile(r"(?i)/(?:conversations?|chats?|c|threads?|sessions?)/([\w-]{8,})")


def _talk_of(req: Request) -> str:
    """The conversation a message with files is added to, wherever its site says it.

    Returns:
        Its id, or an empty text for a new one.
    """
    if (found := _IN_PATH.search(req.path)) is not None:
        return found[1]
    try:
        body = req.json()
    except (FormatUnknown, AttributeError):
        return ""
    if not isinstance(body, dict):
        return ""
    keys = ("conversation_id", "conversationId", "chat_id", "chatId", "threadId", "thread_id")
    return next((body[k] for k in keys if isinstance(body.get(k), str)), "")


def _conversation_of(req: Request) -> str:
    """The conversation a message is added to.

    Returns:
        Its id, or an empty text for a new one.
    """
    try:
        found = req.json().get("conversation_id")
    except (FormatUnknown, AttributeError):
        return ""
    return found if isinstance(found, str) else ""


class _Address:
    """The small answer that tells ChatGPT where its WebSocket is: read, never changed."""

    decompresses = False

    def __init__(self, tell: Callable[[str], None], encoding: str) -> None:
        self.tell = tell
        self.gzip = encoding == "gzip"
        self._buf = b""

    def feed(self, chunk: bytes) -> bytes:
        self._buf = (self._buf + chunk)[:_ADDRESS_BYTES]
        return chunk

    def finish(self) -> bytes:
        with contextlib.suppress(ValueError, AttributeError, OSError, EOFError):
            said = json.loads(gzip.decompress(self._buf) if self.gzip else self._buf)
            self.tell(urlsplit(said.get("websocket_url") or "").hostname or "")
        return b""


class Certificate:
    """This computer's own certificate authority: a root the person trusts, for the AI hosts only.

    The root's key signs the intermediate and is thrown away at once. The intermediate can sign
    only for the catalogue's names (X.509 Name Constraints).
    """

    def __init__(
        self, folder: Path, org: str = "Evokai Desktop", domains: tuple[str, ...] = DOMAINS
    ) -> None:
        """Keep the files in a folder of the person's.

        Args:
            folder: It.
            org: Who the certificate says it is of.
            domains: What it can sign for.
        """
        self.folder = folder
        self.org = org
        self.domains = domains
        self.root = folder / "root.crt"

    def load(self) -> ca.Authority | None:
        """The authority, when there is a good one for some time yet.

        Returns:
            It, or None.
        """
        try:
            found = ca.load(str(self.folder / "key.pem"), str(self.folder / "chain.pem"))
            x509.load_pem_x509_certificate(self.root.read_bytes())  # a power cut may empty it
        except (ca.CaError, OSError, ValueError):
            return None
        soon = dt.datetime.now(dt.UTC) + dt.timedelta(days=RENEW_DAYS)
        names = (
            [h.name for hosts in HOSTS.values() for h in hosts]
            if self.domains is DOMAINS
            else self.domains
        )
        good = found.cert.not_valid_after_utc > soon and all(
            ca.covers(found.permitted, n) for n in names
        )
        return found if good else None

    def make(self) -> ca.Authority:
        """A new authority in place of any other.

        Returns:
            It.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        _, root, key, cert = ca.make(self.org, self.domains)
        self.delete()
        ca._write(self.folder / "key.pem", ca._pem_key(key), secret=True)
        ca._write(self.folder / "chain.pem", ca._pem(cert) + ca._pem(root))
        ca._write(self.root, ca._pem(root))
        return ca.load(str(self.folder / "key.pem"), str(self.folder / "chain.pem"))

    def delete(self) -> None:
        """Forget it."""
        for name in ("key.pem", "chain.pem", "root.crt"):
            (self.folder / name).unlink(missing_ok=True)


def onedrive_certificate(home: Path) -> Certificate:
    """The certificate for OneDrive alone: the one of the other AIs stays as it is.

    Returns:
        It.
    """
    folder = home / copilot_files.FOLDER
    return Certificate(folder, copilot_files.ORG, (copilot_files.DOMAIN,))


def free_port(port: int) -> int:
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

    def __init__(
        self, svc: Any, reload: Callable[[], None] = lambda: None, kept: Kept | None = None
    ) -> None:
        """Nothing runs yet.

        Args:
            svc: The service.
            reload: ``OnePerson.reload``.
            kept: Where the values stay when Evokai is closed.
        """
        self.svc = svc
        self.kept = kept
        self.reload = reload
        self.proxy: OnePerson | None = None
        self.engine: Engine | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def stale(self) -> bool:
        """Whether ChatGPT's page has to be loaded again (``Turns.stale``)."""
        return self.running and self.proxy is not None and self.proxy.turns.stale

    @property
    def running(self) -> bool:
        """Whether it is listening."""
        return self._thread is not None and self._thread.is_alive() and self.engine is not None

    @property
    def reading(self) -> bool:
        """Whether it opens what a chat sends: in a pause everything passes unopened."""
        return self.running and self.proxy is not None and bool(self.proxy.hosts)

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
        self.proxy = OnePerson(self.svc, person, self.kept)
        self.proxy.reload = self.reload
        problem = ""
        for candidate in dict.fromkeys((free_port(port), 0)):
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

    def serve(self, hosts: tuple[Host, ...], blocks: Blocks) -> str:
        """Read these hosts, refuse the services blocked here and let everything else through.

        Returns:
            The address the hosts go to, for the PAC file.
        """
        if self.proxy is None or self.engine is None:
            return ""
        self.proxy.serve(hosts, blocks)
        return f"{profile.HOST}:{self.engine.port}"


NOTHING = 'function FindProxyForURL(url, host) {\n  return "DIRECT";\n}\n'
