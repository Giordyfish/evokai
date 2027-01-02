"""What the proxy decides about a request: who, the organisation, the gateway's checks, the verdict.

Free of the network engine: ``evokai.gateway.proxy.engine`` hands it neutral requests
(``adapters.Request``) and applies what it returns. The checks, the records and the security
events are the base URL door's (``evokai.gateway.service.GatewayService``).

Who sends a request is known from one thing only: what the provider's own host answered to the
credential it carries. What the credential says of itself (a JWT's claims) stands for the request
in hand where the provider looks at the login, and what is counted and recorded goes meanwhile
under the credential's digest (``GatewayPerson.unproved``); nothing is learnt from an answer of the
proxy's own, of another host, or from a WebSocket that is merely open.

In order, for a request an adapter handles:

1. the adapter reads it; in a shape it does not know, its texts are looked for all the same
   (``adapters.anything``, with a ``proxy.format_unknown`` event), and what cannot be read at all
   is let through, recorded or refused as ``input.unread`` says;
2. the session's key (a digest of the credential it sends) and its binding (``identity``); an
   account the body states that is not the binding's refuses it, whatever the settings; the
   organisation
   must be one of ``allowed_orgs`` for the provider when that is set, and an organisation that
   cannot be told is refused too (``proxy.org_refused``), but for a request with no binding at
   all, which step 3 decides;
3. the binding's e-mail is a gateway person; when it is not (or no binding is known yet), the
   ``unidentified`` setting blocks (``proxy.unidentified``) or, in ``record``, lets it through on
   the default gateway (``EVOKAI_PROXY_DEFAULT_GATEWAY``), whose rules, records and retention then
   apply; ``record`` without a default gateway blocks;
4. the gateway's checks (provider, model, data protection, rate, caps, the input checks on the new
   text); a refusal is the adapter's (a synthetic answer or a rewrite). With ``gateway.action:
   mask`` an adapter that knows its format (``Adapter.masks``) forwards the request masked and
   its answer gets the values back (``evokai.gateway.masking``); any other refuses, saying so;
5. one usage row per model request, when its answer ends.

A request an adapter finds nothing new in goes through steps 2 and 3 all the same. A write that is
no model request (the adapter ``mask``) is only covered (``proxy.writes``).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import html
import ipaddress
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field, replace
from typing import Any

from evokai import policies
from evokai.core.util import TtlCache
from evokai.db import models as m
from evokai.db.kinds import GATEWAY
from evokai.gateway import (
    actions,
    ai_services,
    checks,
    force,
    levels,
    masking,
    model_rules,
    profiles,
    rules,
    wire,
)
from evokai.gateway.ai_services import Blocks
from evokai.gateway.proxy import ca, catalogue, sites, writes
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
    providers_with_adapters,
    registry,
)
from evokai.gateway.proxy.adapters import anthropic as anthropic_adapters
from evokai.gateway.proxy.adapters import claude as claude_adapters
from evokai.gateway.proxy.adapters import openai as openai_adapters
from evokai.gateway.proxy.identity import (
    Binding,
    Claims,
    IdentityBook,
    Key,
    claude_ai_key,
    from_claude_account,
    from_copilot_token,
    from_copilot_user,
    from_github_user,
    from_oauth_profile,
    from_token_key,
    from_token_response,
    github_key,
    github_label,
    login_of,
    mask_email,
    needs_login,
    openai_identity,
)
from evokai.gateway.proxy.signed import Signatures, Word
from evokai.gateway.proxy.sites import SiteList
from evokai.gateway.proxy.status import SiteCounts
from evokai.gateway.proxy.texts import Texts
from evokai.gateway.relay import Usage
from evokai.gateway.tools import tool_of
from evokai.guard.pii import PII_TYPES
from evokai.identity.models import GatewayPerson
from evokai.observability import telemetry

log = logging.getLogger("evokai.gateway.proxy")

SETTING = "proxy"
"""The console setting that overrides ``allowed_orgs``, ``unidentified``, ``default_gateway`` and
``sites``."""
REFRESH_SECONDS = 30
"""How often the providers enabled on gateways and the console setting are read again."""
EVENT_ONCE_SECONDS = 300
NOT_JUDGED_SECONDS = 86_400
SITE_LOG_SECONDS = 300
"""A listed site's attempt is logged once per site, action and PC address in this time."""
PERSON_TTL = 30
LEARN_CLAUDE = "claude_account"
LEARN_PROFILE = "oauth_profile"
LEARN_SIGNIN = "oauth_signin"
LEARN_CHATGPT = "chatgpt_me"
CHATGPT_ME = "/backend-api/me"
"""``chatgpt.com``'s answer that names the account of a login."""
PROOF_SECONDS = 5
"""How long the record of a WebSocket's message waits for the server's first answer."""
STRANGER_BODY = 2 * 1024 * 1024
"""Bytes read of a request whose sender nobody knows, where such a request is refused anyway."""
ASIDE_BYTES = 64 * 1024
"""A body longer than this is read away from the event loop."""
MAX_FRESH = 20_000
"""Texts of a request that are looked for among the ones already sent; of more, all are new."""
CONTENT = frozenset({"input.secrets", "pii.model", "scope", "input.size"})
"""The controls that judge a text: a refusal of theirs may leave the other parts of the request as
they are. Any other (a limit, a model, a tool) is about the whole request."""
TOLD_SECONDS = 7 * 86_400
HEAD = 5
"""Bytes of the envelope of a message in a gRPC or Connect stream."""
WS_STATUS = 101
"""The status of a model request made on a WebSocket (the upgrade's: its answers have none)."""
GITHUB_HOST = "api.github.com"
LEARN_GITHUB_USER = "github_user"
LEARN_COPILOT_USER = "copilot_user"
LEARN_COPILOT_MINT = "copilot_mint"
UNKNOWN_ORG = ""
"""The organisation of a ``proxy.org_refused`` event when it could not be told."""
GITHUB_LEARN = {
    "/user": LEARN_GITHUB_USER,
    "/copilot_internal/user": LEARN_COPILOT_USER,
    "/copilot_internal/v2/token": LEARN_COPILOT_MINT,
}
"""``api.github.com``'s answers that name a Copilot user (best effort, not measured); everything
else on that host passes unread."""


def _with_link(said: str, block: checks.Block, texts: Texts) -> str:
    """A refusal, with where to decide to send the message anyway when the person may.

    Returns:
        The text.
    """
    return f"{said} {texts.get('force.link', link=block.link)}" if block.link else said


@dataclass
class Pending:
    """A forwarded model request, recorded when its answer ends."""

    gw: m.Application
    person: GatewayPerson
    provider: str
    model: str
    surface: str
    size: int
    t0: float
    usage: bool = False
    restore: tuple[str, masking.Restore] | None = None
    """A masked request: its format and what its answer needs to get the values back."""
    record: bool = True
    """False for a request that asks no model anything: only its answer is changed."""
    held: tuple[GatewayPerson, checks.Checked] | None = None
    """Whose caps it counts against while it is under way, and what the checks found
    (``GatewayService.reserve``)."""

    def proved(self) -> None:
        """The provider accepted the login: the request is the person's."""
        self.person = replace(self.person, unproved="")


class Stream:
    """A request that is a stream of messages (gRPC, Connect), read one by one as they pass."""

    def __init__(
        self,
        read: Callable[[bytes], bytes | None],
        max_message: int,
        pending: Pending | None,
        cut: Callable[[int], None] = lambda _left: None,
    ) -> None:
        """Start.

        Args:
            read: A message with its envelope to what goes instead, or None when it must not go.
            max_message: Bytes of a message that are read; a longer one ends the request.
            pending: The request, recorded when its answer ends.
            cut: Told how many bytes were left of a message the request ended in the middle of.
        """
        self.read = read
        self.cut = cut
        self.max = max_message
        self.pending = pending
        self.stopped = False
        self._buf = bytearray()

    def feed(self, chunk: bytes) -> bytes:
        """Take a piece of the request.

        Returns:
            The whole messages that can go (nothing more once one must not).
        """
        self._buf += chunk
        out = b""
        while not self.stopped and len(self._buf) >= HEAD:
            size = HEAD + int.from_bytes(self._buf[1:HEAD])
            if size > self.max:
                self.stopped = True
                break
            if len(self._buf) < size:
                break
            one = bytes(memoryview(self._buf)[:size])
            del self._buf[:size]
            new = self.read(one)
            if new is None:
                self.stopped = True
                break
            out += new
        return out

    def finish(self) -> bytes:
        """The request ended: a message cut half way was not read, so it does not go.

        Returns:
            Nothing.
        """
        if self._buf and not self.stopped:
            self.stopped = True
            self.cut(len(self._buf))
        self._buf.clear()
        return b""


def _why(binding: Binding | None) -> str:
    return "no_person" if binding and (binding.email or binding.account_id) else "no_binding"


def _account(binding: Binding | None) -> dict[str, str]:
    """What an administrator labels a person with, for a GitHub account without an e-mail.

    Returns:
        The detail of the event, if any.
    """
    if binding is None or binding.provider != "github" or not binding.account_id:
        return {}
    return {"account": github_label(binding.account_id)}


def _by_control(kinds: dict[str, int]) -> list[tuple[str, list[str]]]:
    """The kinds of value found in a write, under the control that looks for them.

    Returns:
        (control, its kinds) for the controls that found something.
    """
    secrets = sorted(k for k in kinds if k in writes.SECRETS)
    personal = sorted(k for k in kinds if k not in writes.SECRETS)
    return [(c, k) for c, k in (("input.secrets", secrets), ("pii.model", personal)) if k]


def _cannot(why: str) -> Inspection:
    """Say that a request cannot be read.

    Raises:
        FormatUnknown: Always.
    """
    raise FormatUnknown(why)


@dataclass
class Decision:
    """What to do with a request: forward it (maybe rewritten) or answer it."""

    verdict: Verdict | None = None
    pending: Pending | None = None
    adapter: str = ""
    restore: tuple[str, masking.Restore] | None = None
    """How the answer of a request that goes is changed, until ``pending`` has it."""


@dataclass
class Who:
    """A request's person and gateway, once resolved.

    An unidentified request has the default gateway (and a person named after its account), or
    no gateway at all when none is set.
    """

    gw: m.Application | None
    person: GatewayPerson | None
    identified: bool
    binding: Binding | None = None


@dataclass
class Sender:
    """Who a request says it is from, and who it is."""

    key: Key | None
    binding: Binding | None
    who: Who
    mismatch: bool = False
    """The account its body names is not the one its credential belongs to."""


@dataclass
class Settings:
    """The proxy's settings that the console may override."""

    allowed_orgs: dict[str, list[str]] = field(default_factory=dict)
    unidentified: str = "block"
    default_gateway: str | None = None
    """The default gateway's id, once resolved from its slug or id."""
    sites: SiteList = field(default_factory=SiteList)
    """The listed sites, blocked or passed unread."""
    ais: Blocks = field(default_factory=Blocks)
    """The AI services blocked (``evokai.gateway.ai_services``); a host read is never looked up."""


class ProxyService:
    """The proxy's decisions, on the gateway's services."""

    asks = False
    """Whether a person may be asked before something goes: only on their own computer."""
    reads_uploads = False
    """Whether the files a chat sends to its storage are read on their way (a person's own
    computer): a message that names them has then nothing unread."""
    lets_go = False
    """Whether the hosts it does not know go on unread (a person's own computer), or are refused
    (a company's proxy, which must not become an open door)."""

    def __init__(
        self,
        svc: Any,
        *,
        adapters: list[Adapter] | None = None,
        frames: list[FrameAdapter] | None = None,
    ) -> None:
        """Wire the proxy.

        Args:
            svc: Services (the gateway's, the guard's, the store).
            adapters: HTTP adapters (default: this build's, ``adapters.registry``).
            frames: WebSocket adapters.
        """
        self.svc = svc
        self.gws = svc.gateway
        s = svc.settings
        http, ws = registry()
        self.adapters = adapters if adapters is not None else http
        self.frames = frames if frames is not None else ws
        self.book = IdentityBook(svc.db, by_address=s.proxy_address_identity == "on")
        self.signatures = Signatures(svc.http)
        self.max_body = int(s.proxy_max_body_mb) * 1024 * 1024
        self.clients = [ipaddress.ip_network(x, strict=False) for x in s.proxy_clients]
        self._proofs: dict[str, asyncio.Event] = {}
        """Logins whose first message waits to be recorded, by their digest."""
        self._reading = asyncio.Semaphore(2)
        self._reading_strangers = asyncio.Semaphore(1)
        """Writes being covered at once (``writes``): a stranger's never make the others wait."""
        self._parsing = asyncio.Semaphore(4)
        """Long bodies being read at once."""
        self.longest = 0
        """The longest body that passes at all, when it is not a few times ``max_body``: on a
        person's own computer a long film goes, unread, when they said so."""
        self.locale = s.proxy_locale
        self.contact = s.proxy_contact
        self.settings = Settings(
            allowed_orgs={k: list(v) for k, v in (s.proxy_allowed_orgs or {}).items()},
            unidentified=s.proxy_unidentified,
            sites=SiteList(sites.parse(s.proxy_sites, strict=False)),
            ais=Blocks(ai_services.blocked(ai_services.chosen(s, None))),
        )
        self.site_counts = SiteCounts()
        """Attempts per listed site and day (written with the heartbeat, ``status.beat``)."""
        self._site_logged: TtlCache[tuple[str, str, str], bool] = TtlCache(
            max_items=20_000, ttl_seconds=SITE_LOG_SECONDS
        )
        self.floor = m.Application(
            id="",
            slug="",
            name="",
            status="active",
            kind=GATEWAY,
            gateway={"providers": []},
            allowed_models=[],
            security=checks.initial_policy(),
            data_protection=None,
            residency=None,
            defaults={"locale": self.locale},
        )
        """Never stored: the policy (the system policy's floors) that masks a write of an account
        no gateway owns."""
        self.providers: list[str] = []
        """The catalogue providers served now (enabled on a gateway, with adapters)."""
        self.hosts: tuple[catalogue.Host, ...] = ()
        self._people: TtlCache[str, GatewayPerson | None] = TtlCache(
            max_items=20_000, ttl_seconds=PERSON_TTL
        )
        self.clock = time.time
        self.told: TtlCache[bytes, bool] = TtlCache(max_items=200_000, ttl_seconds=TOLD_SECONDS)
        """Texts of a generic format already checked for a person (digests): what an app sends
        again with each message is not new."""
        self._minted: TtlCache[str, str] = TtlCache(max_items=20_000, ttl_seconds=3600)
        """The digest of the Copilot token last minted for a GitHub token (by its key's digest),
        until that GitHub token's account is known."""

    # Settings and the catalogue

    async def refresh(self) -> None:
        """Read again the providers enabled on active gateways and the console setting.

        While the gateway module is off no provider is served: every host is refused.
        """
        from evokai.core import modules

        enabled: set[str] = set()
        gateways: list[m.Application] = []
        if await modules.is_enabled(self.svc, modules.GATEWAY):
            gateways = list(await self.svc.store.applications.all(GATEWAY))
            for app in gateways:
                if app.status == "active":
                    enabled.update((app.gateway or {}).get("providers") or [])
        self.providers = catalogue.served(enabled, providers_with_adapters())
        used, self.hosts = ca.read(self.providers, self.svc.settings.proxy_ca_cert)
        stored = await self.svc.store.console_settings.get(SETTING)
        value = stored
        s = self.svc.settings
        orgs = s.proxy_allowed_orgs or {}
        mode = s.proxy_unidentified
        default = s.proxy_default_gateway
        if isinstance(value, dict):
            if isinstance(value.get("allowed_orgs"), dict):
                orgs = value["allowed_orgs"]
            if value.get("unidentified") in ("block", "record"):
                mode = value["unidentified"]
            if isinstance(value.get("default_gateway"), str):
                default = value["default_gateway"]
        default_id = None
        if default and default.strip():
            name = default.strip()
            hit = next((g for g in gateways if name in (g.id, g.slug)), None)
            if hit is None:
                log.warning("proxy_default_gateway_unknown")
            default_id = hit.id if hit is not None else None
        self.settings = Settings(
            allowed_orgs={str(k): [str(x) for x in v or []] for k, v in orgs.items()},
            unidentified=mode,
            default_gateway=default_id,
            sites=SiteList(sites.effective(s, stored)),
            ais=Blocks(ai_services.blocked(ai_services.chosen(s, stored), spare=used)),
        )

    async def changed(self, body: dict[str, Any]) -> None:
        """Read the settings again when another instance changed them (``evokai.core.changes``)."""
        if body["what"] == "keys":
            self._people.clear()
        if body["what"] in {"proxy", "gateway", "modules"}:
            await self.refresh()

    async def run_refresh(self) -> None:
        """Keep the settings, the system policy and the bindings current (a background task)."""
        last_purge = 0.0
        while True:
            await asyncio.sleep(REFRESH_SECONDS)
            try:
                await self.refresh()
                await policies.load_system(self.svc.store)
                if time.monotonic() - last_purge > 3600:
                    last_purge = time.monotonic()
                    await self.book.purge()
            except Exception as e:
                log.warning("proxy_refresh_failed", extra={"error_type": type(e).__name__})

    def connect(self, host: str, port: int) -> str | None:
        """What a ``CONNECT`` (or a plain request) to a host gets.

        What is read comes first; then the listed sites: ``pass`` is tunnelled unread, ``block``
        refused, as is any other host. Only port 443 is ever opened or tunnelled.

        Returns:
            ``intercept``, ``tunnel``, ``check`` or None (refused).
        """
        host = catalogue.canonical_host(host)
        if host == catalogue.CHECK_HOST:
            return "check"
        if port != 443:
            return None
        if any(h.matches(host) for h in self.hosts):
            return "intercept"
        action = self._listed(host)[1]
        if action is None:
            return "tunnel" if catalogue.is_tunnelled(host) else None
        return "tunnel" if action == sites.PASS else None

    def strange(self, client: int, server: int) -> bool:  # ruff: ignore[unused-method-parameter] (only a computer's own proxy asks)
        """Whether a connection inside this computer comes from another account of it.

        Args:
            client: The port it comes from.
            server: The port it goes to.

        Returns:
            False: a proxy for many people has ``admits``.
        """
        return False

    def foreign(self, req: Request) -> bool:  # ruff: ignore[unused-method-parameter] (no value is kept here)
        """Whether a page of somebody else's makes a request: no value kept here goes back to it.

        Returns:
            False.
        """
        return False

    async def typed_in(self, req: Request) -> str | None:  # ruff: ignore[unused-method-parameter] (only Desktop can hide it)
        """What a person typed in an address (a search), hidden.

        Returns:
            The query that goes instead, or None (unchanged).
        """
        return None

    def admits(self, address: str) -> bool:
        """Whether a network address may use the proxy (``EVOKAI_PROXY_CLIENTS``).

        Returns:
            True when it is in the list; without one, when it is no address of the internet.
        """
        try:
            ip = ipaddress.ip_address(address.partition("%")[0])
        except ValueError:
            return False
        ip = getattr(ip, "ipv4_mapped", None) or ip
        return any(ip in net for net in self.clients) if self.clients else not ip.is_global

    def shut(self, method: str, host: str, path: str) -> bool:
        """Whether an administrator blocked a host that is opened only to learn who signed in.

        Returns:
            True for everything on it but the requests that say it.
        """
        if host not in catalogue.IDENTITY_ONLY or self.learns(method, host, path):
            return False
        return self._listed(host)[1] == sites.BLOCK

    def _listed(self, host: str) -> tuple[str, str | None]:
        """The listed site, or the blocked AI service, a host is: a site somebody wrote wins.

        Returns:
            What its attempts are counted under, and the action (None: neither).
        """
        if catalogue.is_tunnelled(host) and catalogue.ANTHROPIC in self.providers:
            return "", None
        site = self.settings.sites.match(host)
        if site is not None:
            return site.entry, site.action
        service = self.settings.ais.match(host)
        if service is not None:
            return ai_services.ENTRY + service.id, sites.BLOCK
        return "", None

    def note_site(self, host: str, client: str) -> str | None:
        """Count an attempt on a listed site or a blocked AI service, never its content.

        An attempt is a ``CONNECT`` or a plain request.

        Counted per site and day in memory (``SiteCounts``, written with the heartbeat: no row per
        attempt), and logged with the PC's address once per site, action and address every
        ``SITE_LOG_SECONDS``.

        Returns:
            The action, or None for a host that is neither (or is read).
        """
        host = catalogue.canonical_host(host)
        if host == catalogue.CHECK_HOST or any(h.matches(host) for h in self.hosts):
            return None
        entry, action = self._listed(host)
        if action is None:
            return None
        self.site_counts.note(entry, action, self.clock())
        key = (host, action, client or "")
        if self._site_logged.get(key) is None:
            self._site_logged.set(key, True)
            log.info(
                "proxy_site_" + ("passed" if action == sites.PASS else "blocked"),
                extra={"host": host, "site": entry, "client": client or ""},
            )
        return action

    @staticmethod
    def leaves(head: Request) -> bool:
        """Whether a request of a host that is read goes on as it came, and so does its answer.

        Args:
            head: The request, without its body.

        Returns:
            False: what each adapter takes is decided from the address.
        """
        del head
        return False

    def distrusted(self, host: str, why: str) -> None:
        """A program closed the connection when it saw the certificate of a host."""

    def adapter(self, method: str, host: str, path: str) -> Adapter | None:
        """The adapter of a request on an intercepted host.

        Returns:
            The adapter, or None (the request passes unread: a read, a static asset, a sign-in,
            GitHub's own API).
        """
        host = catalogue.canonical_host(host)
        if host == GITHUB_HOST or (host, path) == catalogue.SIGN_IN:
            return None
        return next((a for a in self.adapters if a.matches(method, host, path)), None)

    def frame_adapter(self, host: str, path: str) -> FrameAdapter | None:
        """The adapter of a WebSocket.

        Returns:
            The adapter, or None.
        """
        return next(
            (a for a in self.frames if a.matches(catalogue.canonical_host(host), path)), None
        )

    @staticmethod
    def learns(method: str, host: str, path: str) -> str | None:
        """Whether a request's answer names an account (it is then read whole, it is small).

        Returns:
            Which reader, or None.
        """
        if method == "POST" and (host, path) == catalogue.SIGN_IN:
            return LEARN_SIGNIN
        if method != "GET":
            return None
        if host == claude_adapters.HOST and path == claude_adapters.ACCOUNT_PATH:
            return LEARN_CLAUDE
        if host == anthropic_adapters.HOST and path == anthropic_adapters.PROFILE_PATH:
            return LEARN_PROFILE
        if (host, path) == (openai_adapters.CHATGPT, CHATGPT_ME):
            return LEARN_CHATGPT
        if host == GITHUB_HOST:
            return GITHUB_LEARN.get(path)
        return None

    # Identity

    async def learn(self, kind: str, req: Request, status: int, body: bytes) -> None:
        """Bind the credential an answer was given for to the account it names.

        ``/api/account`` binds the claude.ai session cookie it was asked with;
        ``/api/oauth/profile`` the token in its ``Authorization``; the OAuth token answer the
        access token it issues (digested, never kept). Never logs the answer (the token answer
        holds the tokens).
        """
        if status != 200 or not body:
            return
        try:
            data = Request("GET", "", "", [], body).json()
        except FormatUnknown:
            return
        if kind in (LEARN_GITHUB_USER, LEARN_COPILOT_USER, LEARN_COPILOT_MINT):
            await self._learn_github(kind, req, data)
            return
        if kind == LEARN_CLAUDE:
            email, account, org = from_claude_account(data)
            key = claude_ai_key(req.all("cookie"), None)
        elif kind == LEARN_SIGNIN:
            email, account, org = from_token_response(data)
            key = from_token_key(data)
        elif kind == LEARN_CHATGPT:
            key, claims = openai_identity(req.header("authorization")) or (None, None)
            email = str(data.get("email") or "").strip().lower() if isinstance(data, dict) else ""
            if claims is None or (claims.email and claims.email != email):
                return  # an API key, or a login that names somebody else
            account, org = claims.account, claims.org
        else:
            email, account, org = from_oauth_profile(data)
            key = anthropic_adapters.Messages().key(req)
        if key is None or not email:
            return
        try:
            b = await self.book.bind(key, email, account, org)
        except Exception as e:
            log.warning("proxy_identity_not_bound", extra={"error_type": type(e).__name__})
            return
        await self.book.seen(req.client, b, self.clock())
        log.info("proxy_identity_learned", extra={"kind": kind})

    async def _learn_github(self, kind: str, req: Request, data: Any) -> None:
        """Bind a GitHub token to its account, and the Copilot token it minted to the same one.

        Never logs the answer (the token answer holds the Copilot token, digested here).
        """
        gh = github_key(req.header("authorization"))
        if gh is None:
            return
        # An account is known by its number: a login can be given up and taken by anyone.
        try:
            if kind == LEARN_COPILOT_MINT:
                minted = from_copilot_token(data)
                if minted is None:
                    return
                self._minted.set(gh.digest, minted.digest)
                b = await self.book.lookup(gh)
                if b is not None:
                    tb = await self.book.bind(minted, b.email, b.account_id, b.org_id or "")
                    await self.book.seen(req.client, tb, self.clock())
                return
            if kind == LEARN_COPILOT_USER:
                email, account, orgs = from_copilot_user(data)
            else:
                email, account = from_github_user(data)
                orgs = None
            if not email and not account and orgs is None:
                return
            b = await self.book.bind(gh, email, account, orgs)
            await self.book.seen(req.client, b, self.clock())
            if digest := self._minted.get(gh.digest):
                await self.book.bind_digest(digest, "github", b.email, b.account_id, b.org_id or "")
        except Exception as e:
            log.warning("proxy_identity_not_bound", extra={"error_type": type(e).__name__})
            return
        log.info("proxy_identity_learned", extra={"kind": kind})

    async def _person(self, email: str | None) -> tuple[m.Application, GatewayPerson] | None:
        """The gateway person of an e-mail.

        Returns:
            (gateway, person), or None when no live key (or more than one) has it.
        """
        if not email:
            return None
        hit = self._people.get(email)
        if hit is None and email not in self._people._items:
            rows = await self.svc.store.applications.gateway_keys_by_email(email)
            row = rows[0] if len(rows) == 1 else None
            hit = GatewayPerson.of(row) if row else None
            self._people.set(email, hit)
        if hit is None:
            return None
        gw = await self.gws.gateway(hit.application_id)
        if gw is None:
            return None
        return gw, hit if hit.email else replace(hit, email=email)

    async def _unidentified(self, b: Binding | None, key: Key | None) -> Who:
        """An account no gateway person has: on the default gateway, when one is set.

        Returns:
            Who (without a gateway when no default gateway is set).
        """
        gw = None
        if b and b.email and await self.svc.auth.left(b.email):
            return Who(None, None, identified=False, binding=b)  # not even as somebody unknown
        if self.settings.default_gateway:
            gw = await self.gws.gateway(self.settings.default_gateway)
        if gw is None:
            return Who(None, None, identified=False, binding=b)
        digest = (b.key_hash if b else key.digest if key else "")[:16]
        if b and not b.provisional and (account := b.account_id or b.email):
            # The account's own name: its limits do not start again with its next token.
            digest = hashlib.sha256(f"{b.provider}\0{account}".encode()).hexdigest()[:16]
        label = f"unidentified {b.email}" if b and b.email else "unidentified"
        person = GatewayPerson(
            application_id=gw.id,
            key_id=f"proxy:{digest}" if digest else "proxy:anonymous",
            label=label[:120],
            email=b.email if b else None,
        )
        return Who(gw, person, identified=False, binding=b)

    def texts(self, gw: m.Application | None) -> Texts:
        """The texts of a gateway (or the deployment's).

        Returns:
            The texts.
        """
        if gw is None or not gw.id:
            return Texts(None, locale=self.locale, contact=self.contact)
        return Texts(gw, contact=self.contact)

    @staticmethod
    def refused(reason: str, adapter: str = "") -> None:
        """Count a refusal (OpenTelemetry ``evokai.proxy.refusals``, when metrics are on)."""
        telemetry.record("proxy_refusals", 1, reason=reason, adapter=adapter or None)

    async def _event(self, who: Who, control: str, rule: str, once: str, **details: Any) -> None:
        """A proxy event, once per subject and rule every few minutes, on the request's gateway.

        ``proxy.format_unknown`` (recorded, the request goes on), ``proxy.org_refused`` or
        ``proxy.unidentified``. A request with no gateway (unidentified, no default gateway) is
        only logged: an event belongs to a gateway.
        """
        if who.gw is None:
            log.warning(control.replace(".", "_"), extra={"rule": rule, **details})
            return
        if not await self.svc.shared.set_once(
            f"proxy:event:{control}:{rule}:{once}", "1", EVENT_ONCE_SECONDS
        ):
            return
        label = who.person.shown if who.person else ""
        if not who.identified and who.binding and who.binding.email:
            label = who.binding.email
        row = checks.gateway_event(who.gw.id, label, control, rule, details)
        if control == "proxy.format_unknown":
            row |= {"action": "logged", "mode": "monitor"}
        self.gws._later(self.svc.guard.store_events([row]))

    async def _binding(
        self, req: Request, key: Key | None, claims: Claims | None
    ) -> Binding | None:
        """A key's binding, learned from an upstream answer to that key.

        A request that states its account (a ChatGPT or Microsoft JWT) and whose key is not bound
        yet stands for that account provisionally, where the provider looks at the login
        (``identity.needs_login``): nothing is stored until it accepted the key (``confirm``). A
        ChatGPT login OpenAI did not sign says nothing at all (``signed``).

        Returns:
            The binding (maybe provisional), or None.
        """
        said = await self._signed(key)
        if said == "forged":
            return None
        binding = await self.book.lookup(key) if key else None
        if binding is not None:
            await self.book.seen(req.client, binding, self.clock())
        elif (
            key
            and claims
            and claims.email
            and said != "unknown"
            and needs_login(req.host, req.path)
        ):
            binding = Binding(
                key.digest, key.provider, claims.email, claims.account, claims.org, True
            )
        return binding

    async def _signed(self, key: Key | None) -> Word | None:
        """What OpenAI's published keys say of a ChatGPT login.

        Returns:
            The word, or None for any other login.
        """
        if key is None or (key.provider, key.kind) != ("openai", "jwt"):
            return None
        said = await self.signatures.check(key)
        if said == "forged":
            log.warning("proxy_login_forged")
            self.refused("login_forged", "openai")
        return said

    async def _sender(
        self, req: Request, adapter: Adapter | FrameAdapter, *, session: str | None = None
    ) -> Sender:
        """Whose a request is.

        Args:
            req: The request, or the one that opened a WebSocket.
            adapter: Its adapter.
            session: The Cowork session it names, for a WebSocket with no credential of its own.

        Returns:
            Them.
        """
        key = adapter.key(req)
        binding = await self._binding(req, key, adapter.claims(req))
        if binding is None and adapter.by_address:
            # The person of the Cowork session it names, else (only with
            # EVOKAI_PROXY_ADDRESS_IDENTITY=on) the identity seen last from the PC.
            binding = await self.book.session(session)
            if binding is None:
                binding = await self.book.at_address(req.client, self.clock())
        hint = adapter.account_hint(req) if isinstance(adapter, Adapter) else None
        if binding and hint and binding.account_id and hint != binding.account_id:
            log.warning("proxy_account_mismatch", extra={"adapter": adapter.name})
            return Sender(key, binding, await self._unidentified(binding, key), mismatch=True)
        return Sender(key, binding, await self._who(binding, key))

    async def allowance(self, head: Request, adapter: Adapter) -> tuple[int, bool]:
        """How much of a request is read, once its headers say who sends it.

        Args:
            head: The request, without its body.
            adapter: Its adapter.

        Returns:
            (bytes, whether the sender is known: a login nobody confirmed yet is not).
        """
        who = (await self._sender(head, adapter)).who
        if who.identified and who.person is not None:
            return self.max_body, not who.person.unproved
        refused = self.settings.unidentified == "block" or who.gw is None
        return (min(self.max_body, STRANGER_BODY) if refused else self.max_body), False

    def stranger(self, adapter: Adapter, req: Request) -> Answer:
        """The refusal of a body too long for a sender nobody knows.

        Returns:
            The answer.
        """
        log.warning("proxy_body_of_a_stranger", extra={"adapter": adapter.name})
        self.refused("unidentified", adapter.name)
        texts = self.texts(None)
        return adapter.failed(req, texts.get("unidentified", contact=texts.contact))

    def busy(self, adapter: Adapter, req: Request) -> Answer:
        """The refusal of a body there is no room for now.

        Returns:
            The answer.
        """
        self.refused("busy", adapter.name)
        return adapter.failed(req, self.texts(None).get("busy"))

    async def _bind_claims(self, key: Key, claims: Claims) -> Binding | None:
        try:
            return await self.book.bind(key, claims.email, claims.account, claims.org)
        except Exception as e:
            log.warning("proxy_identity_not_bound", extra={"error_type": type(e).__name__})
            return None

    @staticmethod
    def confirms(host: str, path: str) -> bool:
        """Whether a 2xx answer confirms the claims of the login its request carries.

        Returns:
            True where the provider gives one to a valid login only.
        """
        return needs_login(host, path, proof=True)

    async def confirm(self, req: Request) -> None:
        """The provider accepted a request's login: bind its digest to its claims.

        Called after a 2xx answer of the provider's own, where ``confirms`` says so. A key already
        bound keeps its binding: the same token states the same claims.
        """
        if (found := login_of(req.host, req.header("authorization"))) is not None:
            await self._accepted(*found)

    async def proved(self, upgrade: Request, adapter: FrameAdapter) -> None:
        """A WebSocket's server answered to the login it was opened with (``adapter.proves``)."""
        if (key := adapter.key(upgrade)) is not None:
            await self._accepted(key, adapter.claims(upgrade))

    async def _accepted(self, key: Key, claims: Claims | None) -> None:
        if claims is None or not claims.email or await self._signed(key) == "forged":
            return
        if await self.book.lookup(key) is None and await self._bind_claims(key, claims):
            log.info("proxy_identity_learned", extra={"kind": f"{key.provider}_login"})
            if (waiting := self._proofs.pop(key.digest, None)) is not None:
                waiting.set()

    async def _once_proved(self, key: Key, sent: Pending) -> None:
        """Record a WebSocket's message once its server says whose the login is, or does not."""
        waiting = self._proofs.setdefault(key.digest, asyncio.Event())
        with contextlib.suppress(TimeoutError):
            if await self.book.lookup(key) is None:
                await asyncio.wait_for(waiting.wait(), PROOF_SECONDS)
            sent.proved()
        if self._proofs.get(key.digest) is waiting:
            del self._proofs[key.digest]
        self.done(sent, WS_STATUS, None, "forwarded", None)

    def _org_refused(
        self, provider: str, key: Key | None, binding: Binding | None, *, write: bool = False
    ) -> str | None:
        """The organisation of a request when ``allowed_orgs`` does not list it for the provider.

        A GitHub account names its organisations joined by commas: one listed is enough. With
        ``allowed_orgs`` set, an organisation that cannot be told is refused too (fail closed),
        but for a request with no binding at all (the ``unidentified`` setting decides it, so
        ``record`` stays an explicit choice) and for a write (``mask``: masked, never a model
        request).

        Returns:
            The organisation refused (``UNKNOWN_ORG`` when it could not be told), or None.
        """
        allowed = {o.strip().lower() for o in self.settings.allowed_orgs.get(provider) or []}
        if not allowed:
            return None
        if key is not None and key.stated:
            return next((o for o in key.stated if o.lower() not in allowed), None)
        org = (key.org if key else None) or (binding.org_id if binding else None)
        if org:
            return None if set(org.lower().split(",")) & allowed else org
        if binding is None or write:
            return None
        return UNKNOWN_ORG

    # Requests

    def too_large(self, adapter: Adapter, req: Request) -> Answer:
        """The refusal of a body over ``EVOKAI_PROXY_MAX_BODY_MB`` (fail closed).

        Returns:
            The answer.
        """
        log.warning("proxy_body_too_large", extra={"adapter": adapter.name})
        self.refused("too_large", adapter.name)
        return adapter.failed(req, self.texts(None).get("too_large", mb=self.max_body // 1048576))

    async def too_long(self, req: Request, adapter: Adapter, length: int) -> Answer | None:
        """Decide on a request that says it is longer than what is read, before it arrives.

        Args:
            req: The request, without its body.
            adapter: Its adapter.
            length: How long its body is.

        Returns:
            The refusal, or None when it goes unread: here never.
        """
        log.info("proxy_request_too_long", extra={"adapter": adapter.name, "length": length})
        return self.too_large(adapter, req)

    async def decide(self, req: Request, adapter: Adapter, unreadable: str = "") -> Decision:
        """Check a request an adapter handles.

        Args:
            req: The request.
            adapter: Its adapter.
            unreadable: Why its body cannot be read (a compression nobody knows), if so.

        Returns:
            The decision.
        """
        t0 = time.perf_counter()
        decision = Decision(adapter=adapter.name)
        sender = await self._sender(req, adapter)
        key, binding, who = sender.key, sender.binding, sender.who
        texts = self.texts(who.gw)
        once = key.digest if key else req.client
        # ``mask`` serves every provider's hosts: its checks and organisations are the host's.
        host_provider = adapter.provider or catalogue.provider_of(req.host) or ""
        provider = catalogue.GATEWAY_PROVIDER.get(host_provider, adapter.gateway_provider)
        generic = False
        sent = (req.host, req.header("content-encoding"), req.sent or req.body)
        try:
            found = (
                await self._aside(len(req.body), lambda: adapter.inspect(req))
                if not unreadable
                else _cannot(unreadable)
            )
        except FormatUnknown as e:
            log.warning("proxy_format_unknown", extra={"adapter": adapter.name, "why": e.why})
            surface = adapter.surface or anything.surface_of(req.host)
            found = (
                None
                if unreadable or adapter.mask or adapter.hides == wire.ANY
                else await self._aside(len(req.body), lambda: anything.stand_in(req, surface))
            )
            generic = True
            details = {"why": e.why, "host": req.host, "surface": surface}
            if found is not None:
                await self._event(who, "proxy.format_unknown", adapter.name, once, **details)
            elif stop := await self._unread(who, provider, adapter.name, once, details, sent):
                self.refused("format_unknown", adapter.name)
                decision.verdict = adapter.failed(
                    req, _with_link(texts.get("format_unknown", contact=texts.contact), stop, texts)
                )
                if not adapter.mask:
                    self._not_read(who, provider, surface, len(req.body), t0)
                return decision
            else:
                # It goes on unread, if the organisation, the person and the tool may.
                found = anything.nothing_read(surface, record=not adapter.mask)
        nothing = found is None
        if found is not None and self.reads_uploads:
            found.unread = {k: n for k, n in found.unread.items() if k != openai_adapters.UPLOADED}
        if found is None:
            # Nothing new in it: whose it is still counts.
            found = Inspection("", record=False, surface=adapter.surface)
        if found.unread:
            details = {"kinds": found.unread, "host": req.host, "surface": found.surface}
            if stop := await self._unread(who, provider, "unread_content", once, details, sent):
                self.refused("unread_content", adapter.name)
                decision.verdict = adapter.failed(
                    req, _with_link(texts.get("unread_content", contact=texts.contact), stop, texts)
                )
                if found.record:
                    self._not_read(who, provider, found.surface, len(req.body), t0)
                return decision
        # The organisation: stated by the request (claude.ai, a ChatGPT login), else by the
        # account's answers.
        if (org := self._org_refused(host_provider, key, binding, write=adapter.mask)) is not None:
            await self._event(
                who,
                "proxy.org_refused",
                host_provider,
                once,
                org=org[:80],
                surface=found.surface,
            )
            self.refused("org_refused", adapter.name)
            decision.verdict = adapter.failed(req, texts.get("org_refused", contact=texts.contact))
            return decision
        if adapter.mask:
            wait = time.monotonic() + (force.WAIT_SECONDS if force.can_wait.get() else 0)
            if who.person and await self.gws.typed.cancelled(who.person.key_id, found.text, wait):
                decision.verdict = adapter.failed(req, texts.get("cancelled"))
            elif found.data is not None:
                new = await self._mask(req, found, who, provider)
                if isinstance(new, str):
                    self.refused("not_covered", adapter.name)
                    new = adapter.failed(req, new)
                decision.verdict = new
            return decision
        if sender.mismatch or self._stranger(who):
            await self._event(
                who,
                "proxy.unidentified",
                "account_mismatch" if sender.mismatch else _why(binding),
                once,
                provider=provider,
                surface=found.surface,
                **_account(binding),
            )
            self.refused("unidentified", adapter.name)
            decision.verdict = adapter.failed(req, texts.get("unidentified", contact=texts.contact))
            return decision
        if nothing:
            return decision
        if who.gw is None or who.person is None:  # identified implies both; keeps the types honest
            return decision
        if who.gw.status != "active":
            self.refused("gateway_disabled", adapter.name)
            decision.verdict = adapter.failed(
                req, texts.get("refusal_other", reason="gateway disabled", contact=texts.contact)
            )
            return decision
        size = len(req.body)
        hides = self.generic(req) if generic else self.masks(adapter, req)
        kind = hides or ("" if generic else adapter.watches(req))
        if not kind and not generic and found.record:
            await self._not_judged(who, provider, found.surface)
        fresh, checked, masked = await self._judged(
            who.gw, who.person, provider, found, kind, bool(hides), size, found.surface
        )
        if checked.block is not None:
            block = checked.block
            found.offending = await self._offending(who.gw, found, provider, who.person, block)
            self.refused(block.control, adapter.name)
            refusal = texts.refusal(block.control, found.model)
            if block.cancelled:
                refusal = texts.get("cancelled")
            elif (
                not hides
                and block.control in checks.MASKED_CONTROLS
                and checks.masks(self._policy(who.gw, who.person, provider, found.surface))
            ):
                refusal += " " + texts.get("mask_unsupported")
            if block.history:
                refusal += " " + texts.get("refused.history")
            refusal = _with_link(refusal, block, texts)
            verdict, restore = (
                (adapter.failed(req, refusal), None)
                if generic
                else await self.refuse(adapter, req, found, texts, refusal, checked)
            )
            decision.verdict = verdict
            if restore is not None:
                decision.pending = Pending(
                    who.gw,
                    who.person,
                    provider,
                    found.model,
                    found.surface,
                    size,
                    t0,
                    restore=restore,
                    record=False,
                )
            if found.record:
                # Off the request's path, as every record: the database never delays a person.
                self.gws._later(
                    self.gws._record(
                        who.gw,
                        who.person,
                        provider,
                        found.model,
                        "blocked",
                        verdict.status if isinstance(verdict, Answer) else 200,
                        size,
                        t0,
                        control=block.control,
                        surface=found.surface,
                    )
                )
            log.info(
                "proxy_refused",
                extra={"adapter": adapter.name, "control": block.control, "surface": found.surface},
            )
            return decision
        for digest in fresh:
            self.told.set(digest, True)
        try:
            await self._goes(req, found, who.gw, who.person, kind, checked, masked, decision)
        except BaseException:
            await self.gws.release(who.person, checked)
            raise
        if found.record or found.write is not None:
            decision.pending = Pending(
                who.gw,
                who.person,
                provider,
                found.model,
                found.surface,
                size,
                t0,
                found.usage,
                decision.restore,
                record=found.record,
                held=(who.person, checked) if checked.holds else None,
            )
        return decision

    async def _goes(
        self,
        req: Request,
        found: Inspection,
        gw: m.Application,
        person: GatewayPerson,
        kind: str,
        checked: checks.Checked,
        masked: masking.Masked | None,
        decision: Decision,
    ) -> None:
        """Say how a request that passed goes: as it came or masked, and how its answer is read."""
        restore = None
        if masked is not None:
            if masked.body is not None:
                body = masked.body if found.write is None else found.write(found.data)
                decision.verdict = Rewrite(body, {"accept-encoding": "identity"})
            if found.write is not None and kind == wire.ANY:
                restore = (kind, masking.Restore(masked.values))
            elif found.record and not found.count:
                r = await self.gws.restore_for(gw, person, checked, masked)
                restore = (kind, r)
                if (checked.watch is not None or r.notice) and decision.verdict is None:
                    # Its answer is read: no encoding that could not be.
                    decision.verdict = Rewrite(req.body, {"accept-encoding": "identity"})
        decision.restore = restore

    async def _judged(
        self,
        gw: m.Application,
        person: GatewayPerson,
        provider: str,
        found: Inspection,
        kind: str,
        hides: bool,
        size: int,
        where: str,
    ) -> tuple[list[bytes], checks.Checked, masking.Masked | None]:
        """Apply the policy and the limits to what was read of a request.

        One that may go counts as under way from here: ``done``, ``dropped`` or its refusal ends
        it.

        Args:
            gw: The person's gateway.
            person: Who sends it.
            provider: Who it is for.
            found: What was read.
            kind: The format it can be checked, and masked, in.
            hides: Whether its values can be masked.
            size: Its bytes.
            where: The surface its events say.

        Returns:
            The digests of its new texts, what the controls found, and the masked request.
        """
        may = profiles.models(gw, person)
        if other := next((x for x in found.models if not checks.model_allowed(x, may)), None):
            found.model = other  # it names several: the one that may not be used is judged
        fresh = self._fresh(found, gw, person, provider)
        waits = force.can_wait.set(force.can_wait.get() and not found.quiet)
        try:
            checked = await self.gws._controls(
                gw,
                person,
                provider,
                found.model,
                found.data if isinstance(found.data, dict) else {},
                count=found.count,
                text=found.text,
                check_model=found.check_model,
                kind=kind,
                surface=found.surface,
                blind=found.blind or bool(found.unread),
                hides=hides,
            )
        finally:
            force.can_wait.reset(waits)
        checked.fingerprint = (
            found.fingerprint
            or hashlib.sha256(found.text.encode("utf-8", "surrogatepass")).hexdigest()[:24]
        )
        masked = await self._masked(kind, found, checked)
        await self._within_caps(gw, person, provider, found, checked, size)
        try:
            events = await self.gws._first_seen(person, checked)
        except BaseException:
            await self.gws.release(person, checked)
            raise
        for e in events:
            e["details"]["surface"] = where
        if events:
            self.gws._later(self.svc.guard.store_events(events))
        return fresh, checked, masked

    async def _within_caps(
        self,
        gw: m.Application,
        person: GatewayPerson,
        provider: str,
        found: Inspection,
        checked: checks.Checked,
        size: int,
    ) -> None:
        """Count a request that passed against its person's caps until it ends (``done``).

        The ones that are not counted one by one (``Inspection.capped``) only stop at a cap.
        """
        if checked.block is not None or gw.id in self.gws.paused:
            return
        if found.record and not found.count:
            checked.block = await self.gws.reserve(gw, person, provider, found.model, checked, size)
        elif found.capped and (over := await self.gws._caps(person, gw.gateway or {})):
            about = {"provider": provider, "model": found.model[:120]}
            checked.events.append(
                checks.gateway_event(gw.id, person.shown, "gateway.cap", over[0], about)
            )
            checked.block = over[1]

    def dropped(self, decision: Decision) -> None:
        """A request that could go does not: it counts against no cap any more."""
        pending, decision.pending = decision.pending, None
        if pending is not None and pending.held is not None:
            self.gws._later(self.gws.release(*pending.held))

    async def stream(self, head: Request, adapter: Adapter) -> Stream | Answer:
        """Check a request that is a stream before its first message.

        Args:
            head: The request, without its body.
            adapter: Its adapter.

        Returns:
            What reads its messages, or the refusal.
        """
        first = replace(head, body=wire.envelope(0, b""))
        decision = await self.decide(first, adapter)
        if isinstance(decision.verdict, Answer):
            return decision.verdict
        who = (await self._sender(head, adapter)).who
        cut = functools.partial(self.cut, head, who)
        return Stream(self.messages(head, who), self.max_body, decision.pending, cut)

    def cut(self, head: Request, who: Who, left: int) -> None:
        """Record that a stream ended in the middle of a message, which was not sent."""
        log.warning("proxy_stream_cut", extra={"host": head.host, "left": left})
        gw = who.gw or self.floor
        if not gw.id:
            return
        events, record = checks.event_rows(gw.id, who.person.shown if who.person else "", "", "")
        details = {"host": head.host, "surface": anything.surface_of(head.host), "bytes": left}
        record("input.unread", "unfinished_message", "blocked", details)
        self.gws._later(self.svc.guard.store_events(events))

    async def _aside[T](self, size: int, work: Callable[[], T]) -> T:
        """Read a body: a long one in a thread, a few at a time, as the proxy serves the others.

        Returns:
            What the work returns.
        """
        if size < ASIDE_BYTES:
            return work()
        async with self._parsing:
            return await asyncio.to_thread(work)

    def _stranger(self, who: Who) -> bool:
        """Whether nobody knows who sends a request, and the settings refuse it.

        Returns:
            True when they do.
        """
        return not who.identified and (self.settings.unidentified == "block" or who.gw is None)

    async def _not_judged(self, who: Who, provider: str, surface: str) -> None:
        """Record once a day that the rules on a model's actions do not act on a surface.

        Nobody can read this app's answers here: an administrator who wrote such rules has to know.
        """
        if who.gw is None or who.person is None:
            return
        policy = self._policy(who.gw, who.person, provider, surface)
        if actions.mode_of(policy, "tools.policy") != "enforce" or not (
            await self.svc.shared.set_once(
                f"proxy:event:not_judged:{who.gw.id}:{surface}", "1", NOT_JUDGED_SECONDS
            )
        ):
            return
        events, record = checks.event_rows(who.gw.id, who.person.shown, provider, "")
        record("tools.policy", "answer_not_read", "logged", {"surface": surface})
        self.gws._later(self.svc.guard.store_events(events))

    def messages(self, head: Request, who: Who) -> Callable[[bytes], bytes | None]:
        """What reads the messages of a stream, without waiting for anything.

        The engine cannot wait while a request passes: the local model of ``strong`` is not asked
        here, only its rules. Nothing is masked: a finding ends the request.

        Args:
            head: The request.
            who: Whose it is.

        Returns:
            A message to the same message, or None when it must not go.
        """
        provider = catalogue.provider_of(head.host) or ""
        surface = anything.surface_of(head.host)
        gw = who.gw or self.floor
        policy = self._policy(gw, who.person, provider, surface)
        own = who.person.own() if who.person else ()
        known = self.svc.guard.known_secrets
        label = who.person.shown if who.person else ""
        tool = tool_of(provider, surface)

        def by_rule(texts: list[str], unread: bool) -> str:
            """The rules on models: nothing can be taken to another one here.

            Returns:
                Why the message must not go; empty when it may.
            """
            if who.person is None or gw.id in self.gws.paused:
                return ""
            return model_rules.of_message(
                gw.gateway, who.person, tool, texts, unread, policy=policy, known=known, own=own
            )

        def read(message: bytes) -> bytes | None:
            events, record = checks.event_rows(gw.id, label, provider, "")
            stops, texts, unread = False, [], False
            try:
                body = wire.read(
                    message, head.header("content-type"), anything.inner_encoding(head)
                )
            except wire.Unreadable as e:
                stops, unread = checks.unread(policy, "anything", record, {"why": str(e)}), True
            else:
                texts, unread = body.texts, bool(body.unread)
                if body.unread:
                    stops = checks.unread(policy, "unread_content", record, {"kinds": body.unread})
                level = levels.open_(policy, own, chat=True)
                if level is not None:
                    level.note(body.texts)
                block = checks.text_checks(
                    policy,
                    "\n".join(body.texts),
                    provider=provider,
                    known=known,
                    record=record,
                    own=own,
                    personal=level.counts(body.texts) if level is not None else None,
                )
                stops = stops or block is not None
            if why := by_rule(texts, unread):
                stops = True
                events.append(
                    checks.gateway_event(
                        gw.id, label, model_rules.CONTROL, why, {"provider": provider}
                    )
                )
            if events and gw.id:
                for e in events:
                    e["details"].update(surface=surface, host=head.host)
                self.gws._later(self.svc.guard.store_events(events))
            return None if stops else message

        return read

    def _fresh(
        self, found: Inspection, gw: m.Application, person: GatewayPerson, provider: str
    ) -> list[bytes]:
        """Leave in a generic request's text only what this person has not sent yet.

        Under other rules everything is new again.

        Returns:
            The digests of what is new, to remember once the request goes.
        """
        if found.write is None or "texts" not in found.data:
            return []
        if len(found.data["texts"]) > MAX_FRESH:
            return []
        policy = self._policy(gw, person, provider, found.surface)
        held = f"{person.key_id}\0{policy.modes}\0{policy.settings.model_dump_json()}"
        held += f"\0{policy.words!r}" if policy.words else ""
        key = hashlib.sha256(held.encode()).digest()
        out: list[bytes] = []
        new: list[str] = []
        for text in found.data["texts"]:
            digest = hashlib.blake2b(
                text.encode("utf-8", "surrogatepass"), digest_size=16, key=key
            ).digest()
            if self.told.get(digest) is None:
                out.append(digest)
                new.append(text)
        found.text = "\n".join(new)
        return out

    async def _unread(
        self,
        who: Who,
        provider: str,
        rule: str,
        once: str,
        details: dict[str, Any],
        sent: tuple[str, str, bytes],
    ) -> checks.Block | None:
        """Something the checks could not read, treated as ``input.unread`` says.

        Where people decide about it (``evokai.gateway.force``) they are asked first. Their yes
        is for these bytes (``sent``: the host, the compression and the body as it came): with none
        to tell this request from the next one, nothing is asked.

        Returns:
            The block when it must not go, with the link to decide when there is one.
        """
        gw = who.gw or self.floor
        surface = str(details.get("surface") or "")
        events, record = checks.event_rows(gw.id, who.person.shown if who.person else "", "", "")
        policy = self._policy(gw, who.person, provider, surface)
        stops = checks.unread(
            policy, rule, record, {k: v for k, v in details.items() if v and k != "provider"}
        )
        control = checks.UNREAD.control
        asked = checks.Checked(block=checks.UNREAD)
        may = control in force.allowed(gw.gateway, policy.floors) and bool(sent[2])
        if stops and who.person is not None and may:
            said = f"{sent[0]}\0{sent[1]}\0".encode() + sent[2]
            name = force.name_of(control, hashlib.sha256(said).hexdigest())
            tool = tool_of(provider, surface)
            ask = force.Question(control, tool, (name,))
            known = name in await self.gws.choices.every(who.person.key_id)
            if known or (force.asks(gw.gateway) and await self.gws.decided(who.person, ask, asked)):
                events.clear()
                record(control, force.RULE, "logged", {})
                stops = False
        if not events:
            return asked.block if stops else None
        if not gw.id:
            log.warning("proxy_unread", extra={"rule": rule, "stopped": stops})
        elif await self.svc.shared.set_once(
            f"proxy:event:input.unread:{rule}:{stops}:{once}", "1", EVENT_ONCE_SECONDS
        ):
            for e in events:
                e["details"]["provider"] = provider
            self.gws._later(self.svc.guard.store_events(events))
        return asked.block if stops else None

    def _not_read(self, who: Who, provider: str, surface: str, size: int, t0: float) -> None:
        """Record a request refused because it could not be read, as any refused request."""
        if who.gw is None or who.person is None:
            return
        self.gws._later(
            self.gws._record(
                who.gw,
                who.person,
                provider,
                "",
                "blocked",
                403,
                size,
                t0,
                control=checks.UNREAD.control,
                surface=surface,
            )
        )

    def generic(self, req: Request) -> str:  # ruff: ignore[unused-method-parameter] (Desktop's reads it)
        """The format a request read without knowing its shape can be masked in.

        Returns:
            Empty: a finding refuses it (no value is kept here).
        """
        return ""

    def masks(self, adapter: Adapter, req: Request) -> str:  # ruff: ignore[unused-method-parameter] (Desktop's reads it)
        """The format a request can be masked in; empty: a finding refuses it instead.

        Returns:
            The format (``masking.FORMATS``).
        """
        return adapter.masks

    def rereads(self, method: str, host: str, path: str) -> bool:  # ruff: ignore[unused-method-parameter] (no value is kept here)
        """Whether an answer shows again texts sent before, whose placeholders are known.

        Never on a server: it keeps no value once an answer ended.

        Returns:
            True when it does.
        """
        return False

    def reread(
        self, content_type: str, encoding: str, host: str = "", path: str = "", query: str = ""
    ) -> Any:
        """What puts the values back in such an answer (``feed`` and ``finish``).

        Returns:
            The transform, or None.
        """
        del content_type, encoding, host, path, query
        return None

    async def refuse(
        self,
        adapter: Adapter,
        req: Request,
        found: Inspection,
        said: Texts,
        refusal: str,
        checked: checks.Checked,
    ) -> tuple[Verdict, tuple[str, masking.Restore] | None]:
        """Refuse a request in its surface's own way.

        Args:
            adapter: Its adapter.
            req: The request.
            found: What the adapter read.
            said: The gateway's wording.
            refusal: What the person reads.
            checked: What the controls did.

        Returns:
            What goes instead, and how its answer is changed, if it is.
        """
        del checked
        return adapter.refuse(req, found, said, refusal), None

    async def _masked(
        self, kind: str, found: Any, checked: checks.Checked
    ) -> masking.Masked | None:
        """Mask a checked request in a format that can carry it masked.

        A text the policy holds until it is read (``on_error: closed``) refuses the request.

        Returns:
            The masked request, or None when nothing is masked.
        """
        if checked.block or not kind:
            return None
        acts = checked.mask or checked.changed or checked.watch or checked.seen or checked.sent
        if not acts:
            return None
        if not isinstance(found.data, dict):
            return None
        masked = await self.gws.masked(kind, found.data, checked)
        if masked.unchecked:
            checked.block = checks.UNCHECKED
            return None
        return masked

    @staticmethod
    def session_used(
        req: Request, key: Key | None, binding: Binding | None
    ) -> tuple[str, Binding] | None:
        """The Cowork session a claude.ai request with a known session cookie uses.

        Returns:
            (session id, the cookie's binding), or None.
        """
        if (
            req.host != claude_adapters.HOST
            or key is None
            or key.kind != "cookie"
            or binding is None
            or binding.provisional
        ):
            return None
        sid = claude_adapters.session_of(req.path)
        return (sid, binding) if sid else None

    async def session_accepted(self, req: Request) -> None:
        """claude.ai answered 2xx to a request on a Cowork session: bind the session's person.

        Any request on the session counts (the never-ending event stream too, at its headers).
        """
        key = claude_ai_key(req.all("cookie"), None)
        binding = await self.book.lookup(key) if key else None
        used = self.session_used(req, key, binding)
        if used is not None:
            try:
                await self.book.bind_session(*used)
            except Exception as e:
                log.warning("proxy_session_not_bound", extra={"error_type": type(e).__name__})

    async def _who(self, binding: Binding | None, key: Key | None) -> Who:
        found = await self._person(binding.email if binding else None)
        if found is None and binding is not None and not binding.email:
            # A GitHub account without a public e-mail: a person labelled with its number.
            if binding.provider == "github" and binding.account_id:
                found = await self._person(github_label(binding.account_id))
        if found is None:
            return await self._unidentified(binding, key)
        gw, person = found
        if binding is not None and binding.provisional:
            person = replace(person, unproved=f"proxy:{binding.key_hash[:16]}")
        return Who(gw, person, identified=True, binding=binding)

    def _policy(
        self, gw: m.Application, person: GatewayPerson | None, provider: str, surface: str | None
    ) -> Any:
        """The policy of a request, with its tool's and its person's rules.

        Returns:
            The policy.
        """
        return rules.policy(self.svc.guard, gw, person, tool_of(provider, surface))

    async def _offending(
        self,
        gw: m.Application,
        found: Inspection,
        provider: str,
        person: GatewayPerson,
        block: checks.Block,
    ) -> set[int] | None:
        """The parts that a check refuses on their own (no events: those were recorded).

        Returns:
            Their indices; None for every part: the refusal is about the whole request, or what
            is wrong is in no part alone, or one of them could not be read.
        """
        if not found.parts or not (block.control in CONTENT or block == checks.OWN_WORD):
            return None
        policy = self._policy(gw, person, provider, found.surface)
        unread = found.unread or checks.unread_content(found.data or {})
        if unread and policy.enforced("input.unread"):
            return None
        known, own = self.svc.guard.known_secrets, person.own()
        parts = list(found.parts or ())
        level = levels.open_(policy, own, chat=True)
        if level is not None:
            await level.learn(parts, self.svc.guard.detector)
            if level.unchecked:
                return None
        return {
            i
            for i, part in enumerate(parts)
            if checks.text_checks(
                policy,
                part,
                provider=provider,
                known=known,
                own=own,
                personal=level.counts([part]) if level is not None else None,
            )
            is not None
        } or None

    async def _mask(
        self, req: Request, found: Inspection, who: Who, provider: str
    ) -> Verdict | str | None:
        """Mask what the policy enforces in a write, record what it only monitors.

        A write of an account no gateway owns is masked under the system policy's floors, and
        its findings are only logged.

        Returns:
            The rewritten request, None (unchanged), or why it must not go.
        """
        gw = who.gw or self.floor
        policy = self._policy(gw, who.person, provider, found.surface)
        known = self._known(who)
        texts = self.texts(who.gw)
        look, partly = self._look(policy, who, found.data.texts)
        label = who.person.shown if who.person else ""
        events, record = checks.event_rows(gw.id, label, "", "")
        new = found.data.texts
        if look is not None:
            try:
                new = await self._cover(look, found.data.texts, known=known)
            except writes.TooSlow:
                log.warning("proxy_write_too_slow", extra={"host": req.host})
                if "enforce" in (look.secrets, look.personal) or look.words:
                    return texts.get("too_slow", contact=texts.contact)
                partly = True
            if look.level is not None and look.level.unchecked:
                return texts.refusal("pii.model")
        for topic in checks.topics(policy, found.text) if policy.on("scope") else []:
            # Said and not refused: an app does not show why one of its own writes failed.
            record("scope", "denied_topic", "logged", {"topic": topic[:80]})
        if look is not None:
            for where, action in ((look.covered, "redacted"), (look.seen, "logged")):
                for control, kinds in _by_control(where):
                    named = {"types" if control == "pii.model" else "rules": kinds}
                    record(control, min(kinds), action, named)
        if partly:
            record("input.unread", "write_partly_read", "logged", {})
        await self._keep(req, found.text, who, gw, events)
        if all(a is b for a, b in zip(new, found.data.texts, strict=True)):
            return None
        body = found.data.write(new)
        return None if body == req.body else Rewrite(body)

    async def _keep(
        self, req: Request, text: str, who: Who, gw: m.Application, events: list[dict[str, Any]]
    ) -> None:
        """Store what was found in a write, once for the same text."""
        for e in events:
            e["details"] |= {"surface": "mask", "host": req.host}
            if e["action"] == "redacted":
                e["mode"] = "enforce"
        if events and not gw.id:
            log.info("proxy_masked_without_gateway", extra={"count": len(events)})
        elif events:
            once = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:24]
            subject = who.person.counted if who.person else req.client
            if await self.svc.shared.set_once(
                f"proxy:mask:{subject}:{once}", "1", EVENT_ONCE_SECONDS
            ):
                self.gws._later(self.svc.guard.store_events(events))

    def _look(self, policy: Any, who: Who, texts: list[str]) -> tuple[writes.Look | None, bool]:
        """What a policy has to find in a write.

        Returns:
            It (None: nothing), and whether the texts are too long for the policy's level.
        """
        words = policy.words if policy.words and policy.words.hide else None
        types: frozenset[str] = frozenset()
        if policy.on("pii.model"):
            s = policy.settings.pii
            allowed = set((s.allow if s else None) or ())
            types = frozenset(
                t for t in (s.types if s else None) or PII_TYPES if t in PII_TYPES
            ) - frozenset(allowed)
        own = who.person.own() if who.person else ()
        level = levels.open_(policy, own)
        partly = level is not None and sum(map(len, texts)) > writes.LEVEL_TEXT
        never = policy.words.never if policy.words else ()
        look = writes.Look(
            policy.mode("input.secrets"),
            policy.mode("pii.model"),
            types,
            self.svc.guard.known_secrets,
            (*own, *never),
            None if partly else level,
            words,
        )
        on = policy.on("input.secrets") or types or look.level is not None or words
        return (look if on else None), partly

    @staticmethod
    def _known(who: Who) -> bool:
        return who.identified and who.person is not None and not who.person.unproved

    async def _cover(self, look: writes.Look, texts: list[str], *, known: bool) -> list[str]:
        """Cover a write's texts away from the event loop, a few writes at a time.

        Returns:
            The texts (``writes.TooSlow`` is raised when they take too long).
        """
        if look.level is not None:
            await look.level.learn(texts, self.svc.guard.detector)
        seconds = writes.SECONDS if known else writes.STRANGER_SECONDS
        async with self._reading if known else self._reading_strangers:
            return await asyncio.to_thread(look.cover, texts, seconds)

    def done(
        self,
        pending: Pending,
        status: int,
        usage: Usage | None,
        outcome: str,
        first_byte_ms: int | None,
    ) -> None:
        """Record a forwarded model request once its answer ended.

        Written off the path: the engine runs a connection's hooks one after the other, so an
        awaited write would hold the connection's next request.
        """
        if not pending.record:
            return
        record = self.gws._record(
            pending.gw,
            pending.person,
            pending.provider,
            pending.model,
            outcome,
            status,
            pending.size,
            pending.t0,
            usage=usage,
            first_byte_ms=first_byte_ms,
            surface=pending.surface,
        )
        self.gws._later(self._ended(record, pending.held))

    async def _ended(
        self,
        record: Coroutine[Any, Any, None],
        held: tuple[GatewayPerson, checks.Checked] | None,
    ) -> None:
        """Write a request's record, and only then stop counting it as under way."""
        try:
            await record
        finally:
            if held is not None:
                await self.gws.release(*held)

    @staticmethod
    def transform(
        pending: Pending, status: int, content_type: str, encoding: str, inner: str = ""
    ) -> masking.Transform | wire.Answer | None:
        """What puts the values back in a masked request's answer.

        ``inner``: the compression of the messages in a gRPC or Connect answer.

        Returns:
            The transform, or None (not masked, an error answer, or a format it cannot read).
        """
        if pending.restore is None:
            return None
        kind, restore = pending.restore
        out: masking.Transform | wire.Answer | None = None
        if kind == wire.ANY:
            reads = wire.Answer.reads(content_type, encoding)
            return wire.Answer(restore.values, content_type, encoding, inner) if reads else None
        if status < 400 and restore.active:
            out = masking.transform(kind, restore, content_type, encoding)
            if out is None:
                log.warning("proxy_mask_not_restored", extra={"surface": pending.surface})
        if out is None:
            restore.ended()
        return out

    def unsaid(self, pending: Pending, transform: Any, content_type: str, outcome: str) -> None:
        """An answer ended, or was cut: a notice it did not carry is not lost, and the log says why.

        The log has the shape of the answer in the provider's own field names, never its text.
        """
        kind, restore = pending.restore or ("", None)
        if restore is None or not restore.notice or kind == wire.ANY:
            return
        carried = getattr(transform, "carried", None)
        events = getattr(transform, "events", transform)
        if carried is None:
            carried = getattr(events, "carried", restore.notice_used)
        restore.ended()  # an answer cut half way never came to its end
        if carried:
            return
        handed = bool(getattr(events, "handed", False))
        log.log(
            logging.INFO if handed else logging.WARNING,
            "proxy_notice_elsewhere" if handed else "proxy_notice_not_shown",
            extra={
                "surface": pending.surface,
                "outcome": outcome,
                "content_type": content_type.partition(";")[0][:60],
                "shape": list(getattr(events, "shape", ())),
            },
        )

    def usage(self, pending: Pending, content_type: str, encoding: str) -> Usage | None:
        """A reader of the answer's token counts, when the surface's answers carry them.

        Returns:
            The reader, or None.
        """
        return Usage(pending.provider, content_type, encoding) if pending.usage else None

    # WebSocket messages

    async def frame(self, upgrade: Request, adapter: FrameAdapter, content: bytes) -> Frame:
        """Check a message from the app on a WebSocket an adapter reads.

        Args:
            upgrade: The request that opened the WebSocket (its headers and the PC's address).
            adapter: The adapter.
            content: The message.

        Returns:
            What to do with it (and, for a model request, what to record when it ends).
        """
        t0 = time.perf_counter()
        sender = await self._sender(upgrade, adapter, session=adapter.session(upgrade))
        key, binding, who = sender.key, sender.binding, sender.who
        texts = self.texts(who.gw)
        once = key.digest if key else upgrade.client
        provider = adapter.provider_on(upgrade.host)
        sent = (upgrade.host, "", content)
        generic = False
        try:
            found = await self._aside(len(content), lambda: adapter.read(upgrade, content))
        except FormatUnknown as e:
            log.warning("proxy_format_unknown", extra={"adapter": adapter.name, "why": e.why})
            surface = adapter.event_surface or anything.surface_of(upgrade.host)
            generic = True
            found = None
            if adapter.hides != wire.ANY:
                other = functools.partial(
                    anything.AnySocket().read, upgrade, content, asks_=adapter.asks
                )
                with contextlib.suppress(FormatUnknown):
                    found = await self._aside(len(content), other)
                if found is not None and adapter.asks:
                    found.surface = surface
            details = {"why": e.why, "host": upgrade.host, "surface": surface}
            if found is not None:
                await self._event(who, "proxy.format_unknown", adapter.name, once, **details)
            elif stop := await self._unread(who, provider, adapter.name, once, details, sent):
                self.refused("format_unknown", adapter.name)
                return adapter.failed(
                    content,
                    None,
                    texts,
                    _with_link(texts.get("format_unknown", contact=texts.contact), stop, texts),
                )
            else:
                found = anything.nothing_read(surface, record=adapter.asks)
        shown = None if generic else found
        nothing = found is None
        if found is None:
            if adapter.by_address:
                return Frame()  # whose it is may be learnt later: what says nothing keeps it open
            found = Inspection("", record=False, surface=adapter.event_surface)
        if found.unread:
            details = {"kinds": found.unread, "host": upgrade.host, "surface": found.surface}
            if stop := await self._unread(who, provider, "unread_content", once, details, sent):
                self.refused("unread_content", adapter.name)
                return adapter.failed(
                    content,
                    shown,
                    texts,
                    _with_link(texts.get("unread_content", contact=texts.contact), stop, texts),
                )
        if (org := self._org_refused(adapter.provider or provider, key, binding)) is not None:
            await self._event(
                who,
                "proxy.org_refused",
                adapter.provider or provider,
                once,
                org=org[:80],
                surface=found.surface,
            )
            self.refused("org_refused", adapter.name)
            return adapter.failed(
                content, shown, texts, texts.get("org_refused", contact=texts.contact)
            )
        if self._stranger(who):
            await self._event(
                who,
                "proxy.unidentified",
                _why(binding),
                once,
                provider=provider,
                surface=found.surface,
                **_account(binding),
            )
            self.refused("unidentified", adapter.name)
            return adapter.failed(
                content, shown, texts, texts.get("unidentified", contact=texts.contact)
            )
        if nothing or who.gw is None or who.person is None:
            return Frame()
        if who.gw.status != "active":
            return adapter.failed(
                content,
                shown,
                texts,
                texts.get("refusal_other", reason="gateway disabled", contact=texts.contact),
            )
        hides = kind = self.generic(upgrade) if generic else self.frame_masks(adapter)
        size = len(content)
        fresh, checked, masked = await self._judged(
            who.gw,
            who.person,
            provider,
            found,
            kind,
            bool(hides),
            size,
            adapter.event_surface or found.surface,
        )
        held = (who.person, checked) if checked.holds else None
        if checked.block is None and found.write is not None:
            for digest in fresh:
                self.told.set(digest, True)
            if found.record:
                sent = Pending(who.gw, who.person, provider, found.model, found.surface, size, t0)
                sent.held = held
                if key is not None and who.person.unproved:
                    self.gws._later(self._once_proved(key, sent))
                else:
                    self.done(sent, WS_STATUS, None, "forwarded", None)
            if masked is None or masked.body is None:
                return Frame()
            self.keep(masked.values)
            # Kept with the others when something else reads the server's messages.
            back = (masked.values, None, None) if generic and not self.joiner(adapter) else None
            return Frame(replace=found.write(found.data), restore=back)
        if checked.block is None:
            replace = restore = None
            if masked is not None:
                replace = masked.body
                notice, watch, lock = None, None, None
                if found.record:
                    try:
                        r = await self.gws.restore_for(who.gw, who.person, checked, masked)
                    except BaseException:
                        await self.gws.release(who.person, checked)
                        raise
                    notice, watch, lock = r.notice, checked.watch, r.lock
                restore = (masked.values, notice, watch, lock)
            if not found.record:
                return Frame(replace=replace, restore=restore)
            return Frame(
                replace=replace,
                restore=restore,
                pending=Pending(
                    who.gw,
                    who.person,
                    provider,
                    found.model,
                    found.surface,
                    size,
                    t0,
                    found.usage,
                    held=held,
                ),
            )
        block = checked.block
        found.offending = await self._offending(who.gw, found, provider, who.person, block)
        self.refused(block.control, adapter.name)
        notice = adapter.notice(texts, block.control, found.model)
        if block.cancelled:
            notice = texts.get("cancelled")
        log.info("proxy_refused", extra={"adapter": adapter.name, "control": block.control})
        if found.record:
            self.gws._later(
                self.gws._record(
                    who.gw,
                    who.person,
                    provider,
                    found.model,
                    "blocked",
                    WS_STATUS,
                    size,
                    t0,
                    control=block.control,
                    surface=found.surface,
                )
            )
        if generic or (found.parts and found.offending is None):
            # About the whole message: nothing of it goes, not even to have the refusal said.
            return adapter.failed(content, None if generic else found, texts, notice)
        return adapter.refused(content, found, texts, notice)

    def frame_masks(self, adapter: FrameAdapter) -> str:
        """The format a WebSocket's messages can be masked in; empty: a finding refuses them.

        Returns:
            The format.
        """
        return adapter.masks

    def keep(self, values: dict[str, str]) -> None:
        """The values a WebSocket's message hid (only Desktop hides them, and keeps them)."""

    def joiner(self, adapter: FrameAdapter) -> wire.Joiner | None:  # ruff: ignore[unused-method-parameter] (no value is kept here)
        """What puts the values back in the server's messages of a generic WebSocket.

        Returns:
            It, or None.
        """
        return None

    # The check host

    async def check_page(self, req: Request, *, tls: bool) -> Answer:
        """``evokai.check``: does this PC go through the proxy, and as whom.

        Returns:
            A small HTML page (no-store).
        """
        it = self.locale.startswith("it")
        recent = await self.book.recent(req.client, self.clock())
        lines = [
            "Questo PC passa dal proxy aziendale di Evokai."
            if it
            else "This PC goes through the company's Evokai proxy.",
            (
                "Certificato del proxy: attendibile (HTTPS)."
                if it
                else "Proxy certificate: trusted (HTTPS)."
            )
            if tls
            else (
                "Pagina aperta in HTTP: apri https://evokai.check per provare il certificato."
                if it
                else "Opened over HTTP: open https://evokai.check to test the certificate."
            ),
        ]
        if recent:
            for b in recent[:3]:
                gateway = await self.gateway_name(b)
                lines.append(
                    ("Identità: " if it else "Identity: ")
                    + (mask_email(b.email) or "?")
                    + (
                        f" (gateway: {gateway})"
                        if gateway
                        else (" (in nessun gateway)" if it else " (in no gateway)")
                    )
                )
        elif not self.book.by_address:
            lines.append(
                "Identità: non mostrata qui (il proxy non vede l'indirizzo di ogni PC)."
                if it
                else "Identity: not shown here (the proxy does not see each PC's own address)."
            )
        else:
            lines.append(
                "Identità: nessuna ancora (apri Claude o riavvialo)."
                if it
                else "Identity: none yet (open Claude, or restart it)."
            )
        lines.append(
            ("Provider serviti: " if it else "Providers served: ")
            + (", ".join(self.providers) or "-")
        )
        body = "".join(f"<p>{html.escape(x)}</p>" for x in lines)
        page = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Evokai proxy</title></head>"
            "<body style='font-family:system-ui,sans-serif;max-width:40rem;margin:2rem auto;"
            f"padding:0 1rem'><h1>Evokai proxy</h1>{body}</body></html>"
        )
        return Answer(
            200,
            {"content-type": "text/html; charset=utf-8", "cache-control": "no-store"},
            page.encode(),
        )

    async def gateway_name(self, b: Binding | None) -> str | None:
        """The gateway a binding's person belongs to (for the check page).

        Returns:
            Its name, or None.
        """
        with contextlib.suppress(Exception):
            found = await self._person(b.email if b else None)
            if found:
                return found[0].name
        return None
