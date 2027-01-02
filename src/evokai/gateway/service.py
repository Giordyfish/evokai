"""A gateway request from start to end: who, the controls, the forward, the record."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import functools
import hashlib
import json
import logging
import time
import traceback
from collections import Counter
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from datetime import datetime
from typing import Any
from weakref import WeakValueDictionary

import httpx
from fastapi import Request
from httpx import LocalProtocolError
from pydantic_ai.exceptions import ModelConnectionError, ModelHTTPError
from starlette.responses import Response

from evokai import protection
from evokai.core.errors import Unauthorized
from evokai.core.util import TtlCache, new_id, utcnow
from evokai.db import models as m
from evokai.db.repositories import GATEWAY, Who
from evokai.gateway import (
    actions,
    chat_formats,
    checks,
    ending,
    force,
    gemini,
    instructions,
    levels,
    marks,
    masking,
    model_rules,
    pictures,
    profiles,
    rehearsal,
    rules,
    supervisor,
    targets,
    tools,
    typed,
    unsent,
)
from evokai.gateway.checks import (
    ANTHROPIC,
    GOOGLE,
    MISTRAL,
    OPENAI,
    PROVIDER_NAMES,
    Block,
)
from evokai.gateway.levels import THREAD_CHARS
from evokai.gateway.marks import Touched
from evokai.gateway.owed import Owed
from evokai.gateway.proxy.texts import Texts
from evokai.gateway.relay import (
    CHARS_PER_TOKEN,
    CHATGPT,
    KEY_HEADER,
    MAX_ESTIMATE,
    Relay,
    Usage,
    anthropic_error,
    build_request,
    elapsed_ms,
    gemini_error,
    openai_error,
    openai_login,
)
from evokai.gateway.stages import STAGES
from evokai.gateway.uploads import InRequest
from evokai.guard.text import strip_invisible
from evokai.guard.words import KIND
from evokai.i18n import locale_of
from evokai.identity.models import GatewayPerson
from evokai.llm.catalog import bare, normalize
from evokai.llm.errors import is_capacity_error
from evokai.llm.prices import call_cost_micro_usd
from evokai.llm.rest import refuses_key

log = logging.getLogger("evokai.gateway")
FELL = (TypeError, AttributeError, KeyError, IndexError, ValueError, RecursionError)
"""What a request in a shape nobody foresaw raises: not a database or a network that is down."""

CLOSE_WAIT = 10.0
"""Seconds the shutdown waits for records still being written."""

APP_TTL = 5
"""Seconds a process trusts its copy of a gateway's settings and policy."""
EVENT_ONCE_SECONDS = 300
"""A refused request sent again within this time (a tool's retries) records no new event."""
USED_TTL = 30
"""Seconds a process trusts its sum of a person's tokens (token caps)."""
TURN_SECONDS = 6 * 3600
"""How long the answers to one message of the person share one short mark."""
HISTORY_SECONDS = 30 * 24 * 3600
"""How long a gateway remembers that a message went, for when it comes back as history."""
HOLD_SECONDS = 900
"""How long a request under way counts against its person's caps when nobody says that it ended."""
COUNTS = 5
"""Token counts a person may ask for each request ``abuse.requests_per_minute`` allows."""
MAX_MODEL = 300
"""Characters of a model's name."""
MAX_NEW_TEXT = 5_000_000
"""Characters of new text in a request, whatever ``input.size`` says: more than any model reads."""
NOTICE_VALUES = 2_000
"""Values a notice looks at (it names a few, and counts the others)."""
OWED_TTL = 900
MAX_PENDING_WRITES = 5_000
"""Records being written off the request's path at most at once: past it a new one is dropped (and
counted) instead of holding memory while the database is down or slow."""
DROPPED_LOG_SECONDS = 60
"""Seconds a masking notice waits for an answer with text to carry it (this process only)."""


def _too_long(policy: Any, parts: list[str], chosen: Mapping[str, Any]) -> tuple[str, ...]:
    """What names the texts that take a request over ``input.size``, by their content.

    Args:
        policy: The request's policy.
        parts: The new texts.
        chosen: What the person already chose to send.

    Returns:
        ``force.name_of`` the longest ones, enough to be within the limit without them; empty when
        it is within the limit already.
    """
    limit = (policy.settings.input.max_chars if policy.settings.input else None) or 0
    size = sum(map(len, parts)) + max(0, len(parts) - 1)
    if not policy.on("input.size") or not limit or size <= limit:
        return ()
    whole = force.name_of("input.size", "\n".join(parts))
    if whole in chosen:
        return ()
    left = [(p, name) for p in parts if (name := force.name_of("input.size", p)) not in chosen]
    size = sum(len(p) + 1 for p, _ in left) - 1
    names: list[str] = []
    for p, name in sorted(left, key=lambda x: -len(x[0])):
        if size <= limit:
            break
        names.append(name)
        size -= len(p) + 1
    return tuple(names) if len(names) <= 50 else (whole,)


def _digest(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8", "surrogatepass")).hexdigest()


def _body_digest(body: Any, text: str) -> str:
    """What tells a chat's message from the one before with the same words: its own ids.

    Returns:
        A digest of the request.
    """
    said = json.dumps(body, sort_keys=True, default=str) if body else text
    return hashlib.sha256(said.encode("utf-8", "surrogatepass")).hexdigest()


def _not_sent(control: str) -> Block:
    """A message its person chose not to send.

    Returns:
        The block; its text is written in their language (``Texts``, ``cancelled``).
    """
    return Block(control, 400, "invalid_request", "", cancelled=True)


def _items(groups: dict[str, Any]) -> list[dict[str, str]]:
    """The values of a message, for a tool that shows the marks in it.

    Returns:
        value, show (a secret by its ends only), token and how, for each.
    """
    return [
        {"value": it.value, "show": marks.plain(it), "token": it.token[1:-1], "how": how}
        for how, items in groups.items()
        for it in items
    ]


def _typed(person: GatewayPerson, text: str) -> str:
    return f"{person.key_id}:{_digest(text)}"


class GatewayService:
    """The gateways' doors: one HTTP client to the providers, short caches of settings."""

    def __init__(self, svc: Any, client: httpx.AsyncClient | None = None) -> None:
        """Wire the gateway.

        Args:
            svc: Services.
            client: The client to the providers (tests pass one with a fake transport).
        """
        self.svc = svc
        s = svc.settings
        self.client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10, read=s.gateway_timeout_seconds, write=120, pool=60),
            limits=httpx.Limits(max_connections=None, max_keepalive_connections=256),
            follow_redirects=False,
        )
        self.upstreams: dict[str, str] = {
            ANTHROPIC: s.gateway_anthropic_url.rstrip("/"),
            OPENAI: s.gateway_openai_url.rstrip("/"),
            CHATGPT: s.gateway_chatgpt_url.rstrip("/"),
            GOOGLE: s.gateway_google_url.rstrip("/"),
            MISTRAL: s.gateway_mistral_url.rstrip("/"),
        }
        self.announce: Callable[[str], None] | None = None
        """Tells the other instances that a gateway changed."""
        self._apps: TtlCache[str, m.Application] = TtlCache(max_items=500, ttl_seconds=APP_TTL)
        self._used: TtlCache[str, int] = TtlCache(max_items=10_000, ttl_seconds=USED_TTL)
        self._verdicts: TtlCache[str, protection.Verdict] = TtlCache(
            max_items=1_000, ttl_seconds=APP_TTL
        )
        self._reading: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        """Who has a long text being read (``_aside``)."""
        self._clean: TtlCache[str, bool] = TtlCache(max_items=50_000, ttl_seconds=HISTORY_SECONDS)
        """Messages of a history that the policy does not refuse, by their digest."""
        self.judge: Callable[[str, str, str, str], Awaitable[str]] | None = None
        """Who asks the supervisor's model, instead of the deployment's catalog (Evokai
        Desktop)."""
        self.running = ending.Running(getattr(svc, "bus", None))
        """The answers being streamed, which end with the key they were asked with."""
        self.choices = force.Choices(svc)
        """What people chose for the values that stopped a message of theirs."""
        self.files: Callable[[InRequest, dict[str, Any], str], Awaitable[set[int]]] | None = None
        """What reads and hides the documents inside a request (Evokai Desktop). None: they go as
        ``input.unread`` says."""
        self.asker: Callable[[force.Question], Awaitable[force.Reply]] | None = None
        """Who asks the person about a message a control would stop, while it waits (Evokai
        Desktop's window). None: the refusal has a link instead."""
        self.unblock: Callable[[str, str, float], Awaitable[bool]] | None = None
        """Asks whether a tool its person blocked may work again (the tool, the message, until
        when it waits); True when it does."""
        self.typed = typed.Typed()
        self.unsent = unsent.Unsent(svc)
        """The messages that did not go, taken out of what a coding tool sends later."""
        self.paused: set[str] = set()
        """Gateways that let everything through for now, on this instance (Evokai Desktop's pause:
        a tool that was already open keeps its address)."""
        self.blocked_servers: dict[str, frozenset[str]] = {}
        """For each tool, the MCP servers its company blocks (Evokai Desktop: a server does not
        know what a name stands for on each computer)."""
        self.allowed_servers: dict[str, frozenset[str]] = {}
        """The ones it does not, for when a settings file cannot be read (``actions.ANY``)."""
        self._owed = Owed(OWED_TTL)
        """A masking notice per person and tool whose answer had no text to carry it."""
        self._shown: TtlCache[str, str] = TtlCache(max_items=10_000, ttl_seconds=TURN_SECONDS)
        self._waiting: TtlCache[str, str] = TtlCache(max_items=10_000, ttl_seconds=TURN_SECONDS)
        self._settled: TtlCache[str, dict[str, Any]] = TtlCache(
            max_items=10_000, ttl_seconds=TURN_SECONDS
        )
        """The messages whose marks the person's tool shows by itself, by their digest."""
        self._results: TtlCache[str, list[dict[str, Any]]] = TtlCache(
            max_items=10_000, ttl_seconds=TURN_SECONDS
        )
        """What a provider that keeps the conversation must get for the actions stopped in an
        answer, by the answer's id."""

        self._writes: set[asyncio.Task[None]] = set()
        self.dropped = 0
        """Records dropped because ``MAX_PENDING_WRITES`` were pending."""
        self._dropped_logged = 0.0

    def _later(self, write: Coroutine[Any, Any, None]) -> None:
        """Write a record off the request's path (the forward does not wait for the database).

        At most ``MAX_PENDING_WRITES`` are pending: past that the record is dropped, counted
        (``evokai.gateway.writes_dropped``) and logged at most once a minute. The request itself is
        never held or refused for it. Nothing is written about a rehearsal.
        """
        if rehearsal.on():
            write.close()
            return
        if len(self._writes) >= MAX_PENDING_WRITES:
            write.close()
            self.dropped += 1
            from evokai.observability import telemetry

            telemetry.record("proxy_writes_dropped", 1)
            now = time.monotonic()
            if now - self._dropped_logged >= DROPPED_LOG_SECONDS:
                self._dropped_logged = now
                log.warning(
                    "gateway_writes_dropped",
                    extra={"dropped": self.dropped, "pending": len(self._writes)},
                )
            return
        task = asyncio.create_task(write)
        self._writes.add(task)
        task.add_done_callback(self._writes.discard)

    async def idle(self, timeout: float | None = None) -> bool:
        """Wait for the records still being written.

        Args:
            timeout: Give up after this many seconds (None: wait as long as it takes).

        Returns:
            True when every record was written, False when some were still pending at the timeout.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        # Only the writes not done: a finished one leaves the set by a done callback, which runs
        # on the loop's next turn. Waiting on it again (the earlier ``gather`` loop) completed at
        # once without yielding, since Python 3.12 gathers done tasks eagerly, so that callback
        # never ran and the wait spun forever: the CI "hang" at close, with no write pending.
        while pending := [t for t in self._writes if not t.done()]:
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                return False
            await asyncio.wait(pending, timeout=left)
        return True

    async def close(self) -> int:
        """Finish the records being written and release the connections.

        It waits at most ``CLOSE_WAIT`` seconds: a write that hangs (a database that does not
        answer) must not hold the shutdown, so what is still pending is cancelled and logged.

        Returns:
            How many records were dropped (0 when every one was written).
        """
        dropped = 0
        if not await self.idle(CLOSE_WAIT):
            pending = [t for t in self._writes if not t.done()]
            dropped = len(pending)
            log.warning("gateway_records_dropped", extra={"count": dropped})
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        await self.client.aclose()
        return dropped

    async def gateway(self, gateway_id: str) -> m.Application | None:
        """A gateway's row (cached for ``APP_TTL`` seconds).

        Returns:
            The row, or None when it is not a gateway.
        """
        hit = self._apps.get(gateway_id)
        if hit is None:
            hit = await self.svc.store.applications.one(gateway_id, GATEWAY)
            if hit is None or hit.id != gateway_id:
                return None
            self._apps.set(gateway_id, hit)
        return hit

    def forget(self, gateway_id: str) -> None:
        """Read a gateway again on its next request, on every instance (after a change here)."""
        self.drop(gateway_id)
        if self.announce is not None:
            self.announce(gateway_id)

    def drop(self, gateway_id: str) -> None:
        """``forget``, on this instance only."""
        self._apps.pop(gateway_id)

    # The door

    @staticmethod
    def _fell(
        gw: m.Application, provider: str, error: Callable[..., Response], e: Exception
    ) -> Response:
        """The answer to a request the gateway could not read: it does not go on, and says why.

        The same request would fail again: the tool is told not to repeat it.

        Returns:
            The refusal.
        """
        # Where, and never the error's own words: they may hold what the person wrote.
        steps = traceback.extract_tb(e.__traceback__)[-4:]
        where = " > ".join(f"{s.filename.rpartition('evokai')[2]}:{s.lineno}" for s in steps)
        log.error(
            "gateway_request_unread",
            extra={"provider": provider, "error_type": type(e).__name__, "where": where},
        )
        b = refusal_for(
            provider, checks.Block("input.unread", 400, "invalid_request", Texts(gw).get("fell"))
        )
        return error(b.status, b.kind, b.message, **_refusal_headers(provider, b))

    async def relay(
        self,
        request: Request,
        provider: str,
        path: str,
        *,
        upstream: str | None = None,
        kind: str | None = None,
        model: str | None = None,
    ) -> Response:
        """Check a request and forward it, or refuse it in the provider's error shape.

        Args:
            request: The tool's request.
            provider: One of ``checks.PROVIDERS`` with a door.
            path: The provider's path (``/v1/messages``).
            upstream: The provider's base URL, when it is not the provider's default.
            kind: The request's format, when it is not the provider's default.
            model: The model, when the path names it and not the body.

        Returns:
            The provider's answer, streamed, or the refusal.
        """
        t0 = time.perf_counter()
        kind = kind or format_of(provider)
        error = ERRORS.get(kind, openai_error)
        surface = tools.surface_of(request.headers.get(tools.TOOL_HEADER, ""))
        if surface is None and provider == OPENAI and kind == "completions":
            surface = "other"  # Codex speaks Responses only
        try:
            person = await self.svc.auth.gateway(request.headers.get(KEY_HEADER, ""))
        except Unauthorized as e:
            return error(401, "authentication", _key_message(provider, e.code))
        gw = await self.gateway(person.application_id)
        if gw is None or gw.status != "active":
            return error(401, "authentication", "Evokai gateway: this gateway is not active.")
        body = await request.body()
        size = len(body)
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        if not isinstance(parsed, dict):
            return error(400, "invalid_request", "Evokai gateway: the request body is not JSON.")
        if kind == gemini.GEMINI and not gemini.readable(parsed):
            return error(400, "invalid_request", "Evokai gateway: the request has no contents.")
        if model is None:
            model = str(parsed.get("model") or "")
        if len(model) > MAX_MODEL:
            return error(400, "invalid_request", "Evokai gateway: the model's name is too long.")
        # On a person's own computer Evokai wrote the header itself.
        named = surface not in (None, "other") and not self.svc.settings.desktop
        login = CHATGPT if upstream and upstream == self.upstreams.get(CHATGPT) else ""
        count = path.endswith(("/count_tokens", ":countTokens"))
        try:
            found = await self._controls(
                gw,
                person,
                provider,
                model,
                parsed,
                count=count,
                kind=kind,
                surface=surface,
                movable=not targets.of_subscription(kind, request.headers, request.query_params),
                named=named,
                login=login,
            )
        except FELL as e:
            return self._fell(gw, provider, error, e)
        if found.waiting and not count:
            await self._settle(gw, person, found)
        if events := await self._first_seen(person, found):
            self._later(self.svc.guard.store_events(events))

        async def refused(b: Block) -> Response:
            """Answer that the request does not go, and keep its row.

            Returns:
                The provider's own form of error.
            """
            if not count:
                await self._record(
                    gw,
                    person,
                    provider,
                    model,
                    "blocked",
                    b.status,
                    size,
                    t0,
                    control=b.control,
                    surface=surface,
                )
            return error(b.status, b.kind, b.message, **_refusal_headers(provider, b))

        if found.block is not None:
            b = refusal_for(provider, found.block)
            if b.cancelled:
                b = dataclasses.replace(b, message=Texts(gw).get("cancelled"))
            if b.link:
                said = Texts(gw).get("force.link", link=b.link)
                b = dataclasses.replace(b, message=f"{b.message} {said}")
            return await refused(b)
        restore: masking.Restore | None = None
        if (
            found.mask is not None
            or found.changed
            or found.watch is not None
            or found.seen
            or found.sent
        ):
            # Gemini counts the messages alone: there is no place for instructions in that request.
            tell = not (count and kind == gemini.GEMINI)
            try:
                masked = await self.masked(kind, parsed, found, tell=tell)
            except FELL as e:
                return self._fell(gw, provider, error, e)
            if masked.unchecked:
                return await refused(refusal_for(provider, checks.UNCHECKED))
            if masked.body is not None:
                body = masked.body
            if not count:
                restore = await self.restore_for(gw, person, found, masked)
        if not count and (full := await self.reserve(gw, person, provider, model, found, size)):
            return await refused(refusal_for(provider, full))
        base = upstream or self.upstreams[provider]
        query = request.url.query
        url = f"{base}{path}" + (f"?{query}" if query else "")
        plain = restore is not None
        """The answer is read to put the values back: no encoding it could not read."""
        client = rehearsal.client() or self.client
        try:
            if found.route is not None:
                name = "the model a rule of this gateway chose"
                answer, model = await self._elsewhere(
                    gw, found.route, request, kind, path, body, plain
                )
            else:
                name = PROVIDER_NAMES[provider]
                req = build_request(client, url, request.headers.raw, body)
                if plain:
                    req.headers["accept-encoding"] = "identity"
                answer = await client.send(req, stream=True)
        except httpx.HTTPError as e:
            log.warning("gateway_upstream_unreachable", extra={"error_type": type(e).__name__})
            await self.release(person, found)
            if not count:
                await self._record(
                    gw, person, provider, model, "failed", 502, size, t0, surface=surface
                )
            return error(
                504 if isinstance(e, httpx.TimeoutException) else 502,
                "api",
                f"Evokai gateway: {name} could not be reached ({type(e).__name__}). Try again.",
            )
        first_byte = elapsed_ms(t0)
        usage = Usage(
            provider,
            answer.headers.get("content-type", ""),
            answer.headers.get("content-encoding", ""),
        )

        transform = None
        if restore is not None:
            if answer.status_code < 400 and restore.active:
                transform = masking.transform(
                    kind,
                    restore,
                    answer.headers.get("content-type", ""),
                    answer.headers.get("content-encoding", ""),
                )
                if transform is None:
                    log.warning("gateway_mask_not_restored", extra={"provider": provider})
            if transform is None:
                restore.ended()

        async def done(outcome: str) -> None:
            if count:
                return
            if answer.status_code < 400:
                usage.settle(size)
            await self._record(
                gw,
                person,
                provider,
                model,
                outcome,
                answer.status_code,
                size,
                t0,
                usage=usage,
                first_byte_ms=first_byte,
                surface=surface,
            )
            await self.release(person, found)

        hold = functools.partial(self.running.hold, person.key_id)
        return Relay(answer, usage, done, transform, hold)

    async def _elsewhere(
        self,
        gw: m.Application,
        rule: model_rules.ModelRule,
        request: Request,
        kind: str,
        path: str,
        body: bytes,
        plain: bool,
    ) -> tuple[httpx.Response, str]:
        """Send a request to the first model of a rule that answers, with the deployment's key.

        A model that is throttled or failing rests like in an application's turns
        (``evokai.llm.rest``), and the next one of the rule is asked.

        Args:
            gw: The gateway.
            rule: The rule that sends it.
            request: The tool's request.
            kind: Its format.
            path: The path the tool called.
            body: What to send, already checked and masked.
            plain: The answer will be read: no encoding.

        Returns:
            The answer and the model that gives it (the last one's, when all of them fail). When
            the last cannot be reached its error is raised: the request goes nowhere else.

        Raises:
            LocalProtocolError: What the tool sent cannot be written as a request.
        """
        failed: httpx.HTTPError = httpx.ConnectError("no model of the rule can answer")
        rest = self.svc.engine.model_rest
        client = rehearsal.client() or self.client
        left = {}
        for model in rule.to:
            with contextlib.suppress(targets.Unusable):
                left[model] = targets.find(self.svc, gw, model, kind)
        while left:
            model = await rest.choose(list(left))
            target = left.pop(model)
            req = build_request(
                client,
                target.url(kind, path, request.url.query),
                await target.headers(kind, request.headers.raw),
                target.body(kind, body),
            )
            if plain:
                req.headers["accept-encoding"] = "identity"
            try:
                answer = await client.send(req, stream=True)
            except LocalProtocolError:
                raise  # what the tool sent cannot be written: no model failed
            except httpx.HTTPError as e:
                log.warning(
                    "gateway_target_unreachable",
                    extra={"model": model, "error_type": type(e).__name__},
                )
                await rest.failed(model, ModelConnectionError(model, type(e).__name__))
                failed = e
                continue
            if answer.status_code < 400:
                if not rehearsal.on():  # a made-up answer says nothing about the model
                    await rest.answered(model)
                return answer, model
            error = ModelHTTPError(answer.status_code, model, None, headers=dict(answer.headers))
            await rest.failed(model, error)
            if not left or not (is_capacity_error(error) or refuses_key(error)):
                return answer, model
            await answer.aclose()
        raise failed

    async def masked(
        self, kind: str, body: dict[str, Any], found: checks.Checked, *, tell: bool = True
    ) -> masking.Masked:
        """Mask a checked request (``found.mask``) at its policy's level, and tell the model.

        Args:
            kind: The request's format.
            body: The parsed request.
            found: What the controls said.
            tell: Whether the request has a place to say it.

        Returns:
            The masked request; ``unchecked`` when it must not go.
        """
        masked = masking.Masked(None, {}, {})
        if found.mask is not None:
            masked = await masking.mask(
                kind, body, found.mask, found.level, self.svc.guard.detector
            )
        if found.file_values and not masked.unchecked:
            masked = dataclasses.replace(
                masked,
                values={**found.file_values, **masked.values},
                kinds={**found.file_kinds, **masked.kinds},
            )
        tell = tell and bool(masked.values) and not found.structured
        told = tell and instructions.explain(kind, body)
        if told or (found.changed and masked.body is None and not masked.unchecked):
            masked.body = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        return masked

    async def restore_for(
        self,
        gw: m.Application,
        person: GatewayPerson,
        found: checks.Checked,
        masked: masking.Masked,
    ) -> masking.Restore:
        """What a checked request's answer needs: the placeholders' values and the notice.

        The notice says what was touched in the new text (``marks.block``), once for each message
        of the person, however many steps the tool takes to answer it. When that answer has no
        text, the next one that has carries it (``OWED_TTL``).

        Returns:
            The restore.
        """
        notice = None
        mine = f"{person.key_id}:{found.tool}"
        if found.notice == "off" or found.structured or rehearsal.on():
            if found.notice == "off":
                self._owed.pop(mine)
            return masking.Restore(masked.values, watch=found.watch)
        hidden = [
            Touched(value, masked.kinds.get(token, ""), token)
            for token, value in list(masked.values.items())[-NOTICE_VALUES:]
            if value in found.text and value not in found.typed
        ]
        message = hashlib.sha256(found.place.encode()).hexdigest()[:24] if found.place else ""
        once = f"gw:mask-notice:{person.key_id}:{message or found.fingerprint}"
        seen, sent = (
            [it for it in items[:NOTICE_VALUES] if it.value not in found.typed]
            for items in (found.seen, found.sent)
        )
        if (hidden or seen or sent) and await self.svc.shared.set_once(once, "1", TURN_SECONDS):
            # An agent's request is mostly what the tool adds: its notes, files, commands.
            told = found.wrote is None or found.tool not in typed.AGENTS
            written, added = [], []
            for it in hidden:
                mine_ = told or it.value in (found.wrote or "")
                (written if mine_ else added).append(it)
            notice = marks.block(Texts(gw), written, seen, sent, added)
        elif owed := self._owed.get(mine):
            notice = owed
        if notice:
            self._owed.pop(mine)

        def owe(text: str) -> None:
            self._owed.set(mine, text, found.tool)

        restore = masking.Restore(masked.values, notice, owe, found.watch)
        restore.lock = found.locks
        return restore

    def notice_shown(self, person: GatewayPerson, notice: str) -> None:
        """A notice owed was carried by an answer that came by another way (a WebSocket)."""
        self._owed.shown(person.key_id, notice)

    async def openai_models(self, request: Request) -> Response:
        """Codex's list of models, from the upstream its login goes to (no content, no record).

        Only a live key of a gateway with OpenAI enabled is asked for: the list is the person's
        own seat's, and a model they pick is checked when they use it.

        Returns:
            The provider's answer, or the gateway's refusal.
        """
        kind = openai_login(request.headers.get("authorization", ""))
        return await self.models(request, OPENAI, self.upstreams[kind] if kind else "", "/models")

    async def models(self, request: Request, provider: str, upstream: str, path: str) -> Response:
        """A provider's list of models, with the person's own login (no content, no record).

        Returns:
            The provider's answer, or the gateway's refusal.
        """
        error = ERRORS.get(format_of(provider), openai_error)
        try:
            person = await self.svc.auth.gateway(request.headers.get(KEY_HEADER, ""))
        except Unauthorized as e:
            return error(401, "authentication", _key_message(provider, e.code))
        gw = await self.gateway(person.application_id)
        if gw is None or gw.status != "active":
            return error(401, "authentication", "Evokai gateway: this gateway is not active.")
        if not upstream or provider not in ((gw.gateway or {}).get("providers") or []):
            return error(404, "invalid_request", "Evokai gateway: no models here.")
        query = request.url.query
        url = f"{upstream}{path}" + (f"?{query}" if query else "")
        req = build_request(self.client, url, request.headers.raw, b"", method="GET")
        try:
            answer = await self.client.send(req, stream=True)
        except httpx.HTTPError as e:
            return error(
                502,
                "api",
                f"Evokai gateway: {PROVIDER_NAMES[provider]} could not be reached "
                f"({type(e).__name__}).",
            )

        async def done(_outcome: str) -> None:  # ruff: ignore[unused-async] (no record)
            return None

        return Relay(answer, Usage(provider, "text/plain"), done)

    async def completions(self, request: Request) -> Response:
        """A chat completions request to the OpenAI API, with the person's own API key.

        Returns:
            The provider's answer, streamed, or the gateway's refusal.
        """
        if openai_login(request.headers.get("authorization", "")) == CHATGPT:
            return openai_error(
                400,
                "invalid_request",
                "Evokai gateway: a ChatGPT login has no chat completions. Use the Responses API, "
                "or an OpenAI API key.",
            )
        return await self.relay(request, OPENAI, "/chat/completions", kind="completions")

    async def openai(self, request: Request) -> Response:
        """Codex's Responses request: to ChatGPT's Codex backend or to the OpenAI API, by its token.

        A ChatGPT login's token (a JWT whose claims hold ``https://api.openai.com/auth``) goes to
        ``EVOKAI_GATEWAY_CHATGPT_URL``; an API key (``sk-...``) to ``EVOKAI_GATEWAY_OPENAI_URL``.
        The token is only looked at, never verified, logged or kept: the provider checks it.

        Returns:
            The provider's answer, streamed, or the gateway's refusal.
        """
        kind = openai_login(request.headers.get("authorization", ""))
        if kind is None:
            try:
                await self.svc.auth.gateway(request.headers.get(KEY_HEADER, ""))
            except Unauthorized as e:
                return openai_error(401, "authentication", _key_message(OPENAI, e.code))
            return openai_error(
                401,
                "authentication",
                "Evokai gateway: Codex must send its own login: sign in with ChatGPT "
                "(requires_openai_auth = true in the provider) or use an OpenAI API key.",
            )
        return await self.relay(request, OPENAI, "/responses", upstream=self.upstreams[kind])

    # The controls

    async def _controls(
        self,
        gw: m.Application,
        person: GatewayPerson,
        provider: str,
        model: str,
        body: dict[str, Any],
        *,
        count: bool,
        kind: str | None = None,
        surface: str | None = None,
        **more: Any,
    ) -> checks.Checked:
        """:func:`_checked`, without the messages of the conversation that did not go.

        A tool that keeps the conversation itself sends them again every time: they are taken out
        (``evokai.gateway.unsent``), so that they are neither asked about nor sent with the next
        message.

        Args:
            gw: The gateway.
            person: Who sends it.
            provider: As in ``_checked``.
            model: The model the request names.
            body: The request, changed in place.
            count: A token count.
            kind: The request's format.
            surface: Where the request comes from through the proxy.
            more: The rest of ``_checked``.

        Returns:
            What the controls did.
        """
        how = format_of(provider) if kind is None else kind
        mine = self.asker is not None and how in unsent.FORMATS and isinstance(body, dict)
        turn, talk, mark = unsent.Turn(), "", ""
        if mine:
            talk = typed.conversation(body)
            mark = checks.turn_of(gemini.as_messages(body) if how == gemini.GEMINI else body)
            tool = tools.tool_of(provider, surface)
            begins = functools.partial(self.typed.begins_with, person.key_id, tool)
            turn = await self.unsent.out_of(person.key_id, talk, body, how, begins)
        if turn.changed:
            more["text"] = None  # it was read with them
        out = await self._checked(
            gw,
            person,
            provider,
            model,
            body,
            count=count,
            kind=kind,
            surface=surface,
            turn=mark if turn.changed else "",
            talk=talk,
            asked=turn.decided,
            **more,
        )
        out.changed = out.changed or turn.changed
        if mine and out.parts and not count:
            stopped = out.block is not None
            if out.block is None or out.block.cancelled or out.block.control in force.CONTROLS:
                await self.unsent.ended(person.key_id, turn, went=not stopped)
        return out

    async def _checked(
        self,
        gw: m.Application,
        person: GatewayPerson,
        provider: str,
        model: str,
        body: dict[str, Any],
        *,
        count: bool,
        text: str | None = None,
        check_model: bool = True,
        kind: str | None = None,
        surface: str | None = None,
        movable: bool = False,
        blind: bool = False,
        hides: bool = True,
        turn: str = "",
        talk: str = "",
        asked: frozenset[str] = frozenset(),
        named: bool = False,
        login: str = "",
    ) -> checks.Checked:
        """Every control of a request, in order; the first that refuses ends them.

        A token count (``count_tokens``) is not a model call, but its body reaches the provider:
        its text passes the same checks (a refusal stops it), with no rate or cap counted. A count
        the gateway masks reaches the provider masked and is not checked again.

        Args:
            gw: The gateway.
            person: Who sends it.
            provider: ``anthropic`` or ``openai``.
            model: The model the request names.
            body: The provider's request (its new text is read from it unless ``text`` is given).
            count: A token count: no rate or cap counts; its text is checked unless the
                request is masked (it can carry what is then not sent for real).
            text: The new text, when the caller read it from another shape (the gateway proxy's
                surfaces).
            check_model: False for a surface that names no model (Cowork's events).
            kind: The format the request can be changed in (default: the door's); empty: none, and
                the masked controls refuse as in ``refuse``.
            surface: Where the request comes from through the proxy.
            movable: Whether a rule may send it to another model: it came to this server's own
                address, with no sign-in that belongs to its provider.
            blind: The caller met something in it that nobody can read (a format it does not
                know, a picture).
            hides: False for a request whose answer is read but that cannot be masked: a finding
                refuses it.
            turn: What tells the person's message from the others (``checks.turn_of``), when
                something was taken out before it.
            talk: The conversation (``typed.conversation``), where the request repeats it.
            asked: The texts of the messages nobody answered that went: they were decided about.
            named: The request itself says which tool it is: that tool's rules then count only
                where they ask for more than the gateway's.
            login: The kind of account the request goes with, where its terms are its own
                (``chatgpt``).

        Returns:
            The events, the block, if any, and the masking plan when the request is masked.
        """
        out = checks.Checked(fingerprint=model[:120])
        if gw.id in self.paused:
            return out
        settings = gw.gateway or {}
        tool = tools.tool_of(provider, surface)
        name = PROVIDER_NAMES.get(provider, provider)
        out.tool = tool
        # What a choice for a moment holds in: a title has its message's name, if any.
        where = (typed.named(body) if isinstance(body, dict) else "") or f"tool:{tool}"
        out.structured = isinstance(body, dict) and checks.structured(body)

        def refuse(control: str, rule: str, block: Block, **details: Any) -> checks.Checked:
            out.events.append(
                checks.gateway_event(
                    gw.id,
                    person.shown,
                    control,
                    rule,
                    {**details, "provider": provider, "model": model[:120]},
                )
            )
            out.block = block
            return out

        if provider not in (settings.get("providers") or []):
            return refuse(
                "gateway.provider",
                "provider_disabled",
                Block(
                    "gateway.provider",
                    400,
                    "invalid_request",
                    f"Evokai gateway: {name} is not enabled on this gateway.",
                ),
            )
        by = time.monotonic() + force.WAIT_SECONDS
        if kind is None:
            kind = format_of(provider)
        view = gemini.as_messages(body) if kind == gemini.GEMINI else body
        blocked, hiding = rules.blocked(settings, person, tool), force.when(settings) == "hiding"
        wrote: list[str] = []
        if self.asker is not None and not count and force.can_wait.get():
            wrote = typed.words(body, view, kind, tool, text)
            out.wrote, out.parts = "\n".join(wrote), tuple(wrote)
        if blocked and not (
            wrote
            and self.unblock is not None
            and settings.get("personal")
            and force.asks(settings)
            and await self.unblock(
                tool, turn or checks.turn_of(view) or _digest("\n".join(wrote)), by
            )
        ):
            return refuse(
                "gateway.tool",
                "tool_blocked",
                Block(
                    "gateway.tool",
                    400,
                    "invalid_request",
                    texts.refusal("gateway.tool")
                    if (texts := Texts(gw)).personal
                    else f"Evokai gateway: {tools.NAMES[tool]} is not allowed here.",
                ),
                tool=tool,
            )
        if check_model and not checks.model_allowed(model, may := profiles.models(gw, person)):
            allowed = ", ".join(may)
            return refuse(
                "gateway.model",
                "model_not_allowed",
                Block(
                    "gateway.model",
                    400,
                    "invalid_request",
                    f"Evokai gateway: the model {model or '(none)'} is not allowed on this "
                    f"gateway. Allowed: {allowed}.",
                ),
            )
        policy = rules.policy(self.svc.guard, gw, person, tool, named=named)
        events, record = checks.event_rows(gw.id, person.shown, provider, model)

        async def over() -> bool:
            """Whether a limit of the person's stops the request (``out`` then says so).

            Returns:
                True when it does.
            """
            if rehearsal.on():
                return False
            if count:
                out.block = await self._rate(person, policy, None, counts=True)
            elif block := await self._rate(person, policy, record):
                out.events += events
                out.block = block
            elif capped := await self._caps(person, settings):
                refuse("gateway.cap", capped[0], capped[1])
            return out.block is not None

        limited = False
        if settings.get(model_rules.SETTING):
            # Its rules read the whole conversation: the limits come first.
            if await over():
                return out
            limited = True
            form = format_of(provider) if kind is None else kind
            stop = await self._by_rule(
                out, gw, person, tool, model, body, text, form, movable, blind
            )
            if stop is not None:
                return refuse(model_rules.CONTROL, *stop)
        verdict = self._verdict(gw, provider, model, login) if out.route is None else None
        if verdict is not None and not verdict.allowed:
            reasons = "; ".join(_reason_text(r) for r in verdict.reasons)
            return refuse(
                "gateway.protection",
                verdict.reasons[0].dimension if verdict.reasons else "profile",
                Block(
                    "gateway.protection",
                    400,
                    "invalid_request",
                    f"Evokai gateway: the data protection profile of this gateway does not let "
                    f"data reach {name} ({model}): {reasons}.",
                ),
                reasons=[r.view() for r in verdict.reasons],
            )
        key = bytes.fromhex(self.svc.guard.keyed("gateway-mask", gw.id, person.key_id))
        said = policy.settings.gateway.notice if policy.settings.gateway else None
        out.notice = said or "on"
        out.locks = (
            out.notice == "on"
            and (policy.settings.gateway is None or policy.settings.gateway.locks != "off")
            and (tool in typed.CHATS or (tool == "codex" and typed._has_tools(body)))
        )
        if kind and hides:
            out.mask = checks.mask_plan(
                policy, key=key, known=self.svc.guard.known_secrets, own=person.own()
            )
        masking_all = out.mask is not None and checks.masks(policy)
        level = levels.open_(policy, person.own(), chat=tool in typed.CHATS)
        # In monitor the level only counts: it must not change a request masked for its secrets.
        # Nor does it read a request masked only for the person's own words.
        reads = policy.enforced("pii.model") and (masking_all or out.mask is None)
        out.level = level if reads else None
        read = body
        done: set[int] = set()
        if self.files is not None and kind in masking.FORMATS and isinstance(body, dict):
            asks = InRequest(
                gw,
                person,
                policy,
                tool,
                provider,
                surface or "",
                count,
                turn=turn or checks.turn_of(view),
            )
            if done := await self.files(asks, body, kind):
                read = pictures.without(body, done)
                out.changed = asks.changed
                out.file_values, out.file_kinds = asks.values, asks.kinds
                events += asks.events
        if kind in masking.FORMATS and isinstance(body, dict) and pictures.wanted(policy, body):
            if count:
                out.changed = await pictures.blank(policy, body) or out.changed
            else:
                # Reading takes this service's own processor: the limits come first.
                if not limited and await over():
                    return out
                limited = True
                may = force.allowed(settings, policy.floors)
                let = force.held_to(await self._held(person, talk, where), may, can_hide=True)
                looked = await pictures.look(
                    self.svc.guard,
                    policy,
                    body,
                    record,
                    kind=kind,
                    who=f"{gw.id}:{person.key_id}",
                    own=person.own(),
                    let=let,
                    done=done,
                )
                read, out.changed = looked.view, looked.changed or out.changed
                if looked.held:
                    out.events += events
                    out.block = checks.PICTURE
                    return out
        view = gemini.as_messages(read) if kind == gemini.GEMINI else read
        parts = checks.new_parts(view, kind or provider) if text is None else [text]
        if asked and wrote:
            wrote = [p for p in wrote if p not in asked]
            if text is None:
                parts = [left for p in parts if (left := _undecided(p, asked))]
        if kind in masking.FORMATS and isinstance(body, dict):
            await self._prepare(
                out,
                gw,
                person,
                provider,
                model,
                body,
                kind,
                policy,
                parts,
                record,
                count,
                surface,
                view,
            )
        if text is None and policy.enforced("input.encoding"):
            # They were read before the body was cleaned: what goes is what is checked.
            parts = [strip_invisible(p) for p in parts]
        if (long := sum(len(p) for p in parts)) > MAX_NEW_TEXT:
            record("input.size", "too_long", "blocked", {"chars": long, "limit": MAX_NEW_TEXT})
            out.events += events
            out.block = Block(
                "input.size",
                413,
                "invalid_request",
                f"Evokai gateway: the new text in this request is {long:,} characters, more than "
                f"any model reads ({MAX_NEW_TEXT:,}). Send less at once.",
            )
            return out
        aside = functools.partial(self._aside, person, long)
        if hiding and not wrote and force.can_wait.get():
            if await self.typed.cancelled(person.key_id, "\n".join(parts), by):
                out.block = _not_sent("pii.model")
                return out
        if count and masking_all and text is None:
            # A masked count reaches the provider masked. What masking leaves as it is (files,
            # topics, how long it is) is refused as in the request it counts.
            if limited or not await over():
                may = force.allowed(settings, policy.floors)
                let = force.held_to(await self._held(person, talk, where), may, can_hide=True)
                left = functools.partial(self._left, policy, view, parts, let, provider)
                out.block = await aside(left)
            return out
        if not limited and await over():
            return out
        if text is None:
            text = "\n".join(parts)
        out.text = text
        out.fingerprint = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:24]
        out.turn = turn or checks.turn_of(view)
        out.place = f"{typed.place(body)}|{out.turn or _body_digest(body, text)}"
        out.typed = next((p for p in parts if self._shown.get(_typed(person, p))), "")
        out.waiting = next((p for p in parts if self._waiting.get(_typed(person, p))), "")
        if level is not None:
            await level.learn(parts, self.svc.guard.detector)
            if level.unchecked and policy.enforced("pii.model"):
                record("pii.model", "local_model_unavailable", "blocked", {"onError": "closed"})
                out.block = checks.UNCHECKED
                out.events += events
                return out
        may = force.allowed(settings, policy.floors)
        unread = checks.unread_content(view)
        unread_names = checks.unread_names(view) if unread else ()
        can_hide = hides and kind in masking.FORMATS and bool(body)
        first = self.typed.own(person.key_id, tool, body, wrote)
        new = first or (wrote if self.typed.cannot_tell(person.key_id, tool, body) else [])
        if new and self.typed.begins(person.key_id, out.place):
            await self._renew(person, policy, new, key, level, talk)
        if not (masking_all and hiding):
            first = []
        written = tuple(first)
        beside = typed.notes(body, view, kind, tool, text) if first else []
        if beside:
            await self._ask_here(person, policy, beside, first, key, level, talk)
        while True:
            chosen = force.held_to(await self._held(person, talk, where), may, can_hide=can_hide)
            long = _too_long(policy, parts, chosen)
            unasked = tuple(n for n in unread_names if n not in chosen)
            seen_events = len(events)
            clean = await aside(
                functools.partial(
                    self._chosen, out, policy, person, chosen, parts, key, level, record, can_hide
                )
            )
            out.block = await aside(
                functools.partial(
                    checks.text_checks,
                    policy,
                    text if clean is parts else "\n".join(clean),
                    provider=provider,
                    known=self.svc.guard.known_secrets,
                    record=record,
                    own=person.own(),
                    mask=out.mask is not None,
                    personal=functools.partial(level.counts, clean) if level is not None else None,
                    skip=chosen if long else {*chosen, "input.size"},
                )
            )
            if out.block is None and unread and (unasked or not unread_names):
                # Images and files the checks cannot read, and masking cannot change.
                if checks.unread(policy, "unread_content", record, {"kinds": unread}):
                    out.block = dataclasses.replace(checks.UNREAD, names=unasked)
            if out.block is None and first:
                said = "\n".join(first), "\n".join(beside)
                question = await self._before_hiding(
                    out, policy, person, tool, clean, said, key, level, by, may, talk, where
                )
                first = []  # once per message
                if question is not None:
                    reply = await self.asked(person, question, written, talk, where)
                    if reply.do == "send" or reply.clear:
                        del events[seen_events:]
                        continue
                    if reply.do == "stop":
                        del events[seen_events:]
                        out.block = self._cancelled(question, record)
                break
            if out.block is None or count or out.block.control not in may:
                break
            if not force.asks(settings):
                break
            if out.block.control == "input.size":
                out.block = dataclasses.replace(out.block, names=long)
            question = self._question(
                out, policy, person, tool, clean, key, level, by, can_hide=can_hide
            )
            before = {n: chosen.get(n) for n in question.names}
            if not await self.decided(person, question, out, where):
                break
            again = force.held_to(await self._held(person, talk, where), may, can_hide=can_hide)
            if before == {n: again.get(n) for n in question.names}:
                break  # the answer changes nothing here: it stays stopped
            del events[seen_events:]
        if written and (out.block is None or not out.block.cancelled):
            self.typed.answered(person.key_id, written, cancelled=False)
        if out.block is None and not masking_all and kind in masking.FORMATS and body:
            out.block = await self._before_it(
                gw, person, policy, view, kind, parts, provider, record
            )
        if self.asker is None and not count and kind in masking.FORMATS and body:
            out.block = await self._came_back(
                gw, person, policy, view, kind, parts, unread_names, provider, record, out.block
            )
        if out.block is None:
            if out.mask is None and body and masking.without_marks(kind, body):
                out.changed = True
            if policy.enforced("input.size") and not long and _too_long(policy, parts, {}):
                record("input.size", force.RULE, "logged", {"chars": len(text)})
            if policy.enforced("input.unread") and unread_names and not unasked:
                record("input.unread", force.RULE, "logged", {"kinds": unread})
            if policy.enforced("scope"):
                for topic in checks.topics(policy, text):
                    record("scope", force.RULE, "logged", {"topic": topic[:80]})
            if self.asker is not None and masking_all:
                await aside(
                    functools.partial(self._name, events, policy, person, clean, key, level)
                )
            if out.notice == "on":
                out.seen = await aside(
                    functools.partial(
                        checks.values_in,
                        policy,
                        [text],
                        known=self.svc.guard.known_secrets,
                        own=person.own(),
                        level=level,
                        mode="monitor",
                    )
                )
        out.events += events
        return out

    async def _aside[T](self, person: GatewayPerson, chars: int, work: Callable[[], T]) -> T:
        """Read a text: a long one in a thread, one at a time for each person.

        Everybody's requests share one event loop: nobody's text may hold it.

        Args:
            person: Whose it is.
            chars: How long it is.
            work: What to do.

        Returns:
            What it gives.
        """
        if chars <= THREAD_CHARS:
            return work()
        key = f"{person.key_id}:{id(asyncio.get_running_loop())}"
        lock = self._reading.get(key)
        if lock is None:
            lock = self._reading[key] = asyncio.Lock()
        async with lock:
            return await asyncio.to_thread(work)

    @staticmethod
    def _left(
        policy: Any,
        view: dict[str, Any],
        parts: list[str],
        chosen: Any,
        provider: str,
    ) -> Block | None:
        """What stops a request that is masked: what masking cannot change.

        Returns:
            The block, or None.
        """
        if policy.enforced("input.unread") and checks.unread_content(view):
            names = checks.unread_names(view)
            if not names or any(n not in chosen for n in names):
                return checks.UNREAD
        skip = chosen if _too_long(policy, parts, chosen) else {*chosen, "input.size"}
        return checks.text_checks(
            policy, "\n".join(parts), provider=provider, mask=True, personal={}, skip=skip
        )

    async def _before_it(
        self,
        gw: m.Application,
        person: GatewayPerson,
        policy: Any,
        view: dict[str, Any],
        kind: str,
        parts: list[str],
        provider: str,
        record: Any,
    ) -> Block | None:
        """Check the messages before the last turn, on a gateway that refuses.

        They were checked when they were new, but only the tool says so: a message that was
        refused, or one written elsewhere, comes back as history. What went then (a value the
        person chose to send) is remembered for ``HISTORY_SECONDS``.

        Returns:
            The block, when one of them holds what the policy refuses.
        """
        if not any(policy.enforced(c) for c in ("input.secrets", "pii.model")) and not policy.words:
            return None

        def name(text: str) -> str:
            return self.svc.guard.keyed("gateway-went", person.key_id, text)

        shared = self.svc.shared

        def stopped(text: str) -> Block | None:
            return checks.text_checks(
                policy,
                text,
                provider=provider,
                known=self.svc.guard.known_secrets,
                own=person.own(),
                skip={"input.size", *self._topics(policy)},
            )

        async def read(texts: list[str]) -> list[str]:
            """Those the policy refuses, in a thread when they are long.

            Returns:
                Them.
            """
            long = sum(len(t) for t in texts)
            return await self._aside(person, long, lambda: [t for t in texts if stopped(t)])

        for text in await read(parts):
            await shared.set(f"gw:went:{name(text)}", "1", HISTORY_SECONDS)
        stamp = hashlib.sha256(repr(policy.settings).encode()).hexdigest()[:16]
        old = {f"{stamp}:{name(t)}": t for t in checks.old_parts(view, kind)}
        new = {n: t for n, t in old.items() if self._clean.get(n) is None}
        refused = set(await read(list(new.values())))
        for n, text in new.items():
            if text in refused and not await shared.get(f"gw:went:{name(text)}"):
                block = stopped(text)
                if block is not None:
                    record(block.control, "history", "blocked", {})
                    said = Texts(gw).get("refused.history")
                    said = f"{block.message} {said}"
                    return dataclasses.replace(block, message=said, history=True)
            self._clean.set(n, True)
        return None

    async def _came_back(
        self,
        gw: m.Application,
        person: GatewayPerson,
        policy: Any,
        view: dict[str, Any],
        kind: str,
        parts: list[str],
        unread: tuple[str, ...],
        provider: str,
        record: Any,
        block: Block | None,
    ) -> Block | None:
        """Keep out of the history a topic or a file that was refused when it was new.

        A tool shows a refusal as the model's answer, and sends what was refused again as history.
        What no check refused when it was new, or the person chose to send, goes on as before.

        Returns:
            The block: the request's own, or the one of what comes back.
        """

        def name(said: str) -> str:
            return f"gw:stopped:{self.svc.guard.keyed('gateway-stopped', person.key_id, said)}"

        shared = self.svc.shared
        said = [p for p in parts if checks.topics(policy, p)]
        if block is not None:
            new = {"scope": said, "input.unread": unread}.get(block.control, ())
            for one in new:
                await shared.set(name(one), "1", HISTORY_SECONDS)
            return block
        for one in (*said, *unread):
            await shared.delete(name(one))
        if policy.enforced("scope"):
            for text in checks.old_parts(view, kind):
                if checks.topics(policy, text) and await shared.get(name(text)):
                    # Only for its topics: of its values, ``_before_it`` and masking take care.
                    block = checks.text_checks(
                        policy,
                        text,
                        provider=provider,
                        own=person.own(),
                        mask=True,
                        personal={},
                        skip={"input.size"},
                    )
        if policy.enforced("input.unread") and block is None:
            for one in checks.unread_names(view, old=True):
                if await shared.get(name(one)):
                    block = checks.UNREAD
        if block is None:
            return None
        record(block.control, "history", "blocked", {})
        message = f"{block.message} {Texts(gw).get('refused.history')}"
        return dataclasses.replace(block, message=message, history=True)

    @staticmethod
    def _topics(policy: Any) -> set[str]:
        scope = policy.settings.scope
        return {force.name_of("scope", t) for t in (scope.deny if scope else None) or []}

    async def _by_rule(
        self,
        out: checks.Checked,
        gw: m.Application,
        person: GatewayPerson,
        tool: str,
        model: str,
        body: Any,
        text: str | None,
        kind: str,
        movable: bool,
        unread: bool,
    ) -> tuple[str, Block] | None:
        """Read the gateway's rules on models (``evokai.gateway.model_rules``).

        ``out.route`` says which rule sends the request to another model.

        Returns:
            What stops the request: the reason and the block; None when it goes on.
        """
        try:
            rules_ = model_rules.of(gw.gateway)
        except model_rules.Unreadable:
            return "rule_not_readable", _stopped_by_rule("", "rule_not_readable")
        view = gemini.as_messages(body) if kind == gemini.GEMINI else body
        parts = [text] if text is not None else checks.new_parts(view, kind)
        texts, met, cleaned = model_rules.texts_of(kind, body, parts)
        unread = unread or met or bool(checks.unread_content(view))
        out.changed = cleaned or out.changed
        theirs = frozenset(p.id for p in profiles.mine(gw.gateway, person))
        asked = model_rules.Asked(model, tool, person.key_id, texts, unread, theirs)
        look = functools.partial(
            model_rules.look,
            asked,
            policy=rules.policy(self.svc.guard, gw, person, tool),
            detector=self.svc.guard.detector,
            known=self.svc.guard.known_secrets,
            own=person.own(),
        )
        out.decided = await model_rules.decide(rules_, asked, look)
        rule = out.decided.rule
        if rule is None or rule.then == "pass":
            return None
        if rule.then == "refuse":
            return "refused", _stopped_by_rule(rule.name, "refused")
        if not movable:
            if rule.subscriptions == "pass":
                return None
            return "not_movable", _stopped_by_rule(rule.name, "not_movable")
        if self.first_target(gw, rule, kind) is None:
            return "no_model", _stopped_by_rule(rule.name, "no_model")
        out.route = rule
        return None

    def first_target(self, gw: Any, rule: model_rules.ModelRule, kind: str) -> str | None:
        """The model a rule would send a request to.

        Args:
            gw: The gateway.
            rule: The rule.
            kind: The request's format.

        Returns:
            The first that can take it, or None.
        """
        for name in rule.to:
            try:
                return targets.find(self.svc, gw, name, kind).model
            except targets.Unusable as e:
                log.info("gateway_target_unusable", extra={"model": name, "reason": e.reason})
        return None

    async def marks(
        self, gw: m.Application, person: GatewayPerson, text: str, *, shown: bool
    ) -> dict[str, Any]:
        """What the controls do to a message, for a tool that shows it in the message itself.

        Nothing is recorded, and only the text it was given comes back.

        Args:
            gw: The gateway.
            person: Who wrote it.
            text: The message.
            shown: The tool is about to send it: the answer does not have to say the same.

        Returns:
            items (value, token, show, how: ``hidden``, ``seen``, ``sent`` or ``stopped``),
            line (what to write beneath; empty when nothing was touched), wait (a control stops the
            message and the person may still decide: the rest is how it looks if they do not).
        """
        out = checks.Checked()
        nothing = {"items": [], "line": ""}
        typed = _typed(person, text)
        if shown:
            self._settled.pop(typed)
        elif settled := self._settled.get(typed):
            return settled
        policy = rules.policy(self.svc.guard, gw, person, tools.tool_of(ANTHROPIC, ""))
        aside = functools.partial(self._aside, person, len(text))
        said = policy.settings.gateway.notice if policy.settings.gateway else None
        if gw.id in self.paused or not text.strip():
            return nothing
        if shown:
            self.typed.note(person.key_id, text)
        if said == "off":
            return nothing
        key = bytes.fromhex(self.svc.guard.keyed("gateway-mask", gw.id, person.key_id))
        known, own = self.svc.guard.known_secrets, person.own()
        out.mask = checks.mask_plan(policy, key=key, known=known, own=own)
        level = levels.open_(policy, own)
        if level is not None:
            await level.learn([text], self.svc.guard.detector)
        held = await self.choices.every(person.key_id)
        if shown and self.asker is not None:
            # Not forgotten yet: the message before may still be working.
            again = await aside(
                functools.partial(
                    checks.values_in,
                    policy,
                    [text],
                    key=key,
                    known=known,
                    own=own,
                    level=level,
                )
            )
            held = force.renewed(held, [it.token for it in again])
        chosen = force.held_to(
            held,
            force.allowed(gw.gateway, policy.floors),
            can_hide=True,
        )
        clean = await aside(
            functools.partial(
                self._chosen,
                out,
                policy,
                person,
                chosen,
                [text],
                key,
                level,
                lambda *_: None,
                can_hide=True,
            )
        )
        hidden: tuple[Touched, ...] = ()
        if out.mask is not None:
            masker = masking.Masker(out.mask, level=level if policy.enforced("pii.model") else None)
            await aside(functools.partial(masker.texts, [text]))
            hidden = tuple(Touched(v, masker.kinds[t], t) for t, v in masker.values.items())
        names = [it.token for it in hidden]
        if self.asker is not None and force.when(gw.gateway) == force.HIDING:
            may = force.allowed(gw.gateway, policy.floors)
            if self.undecided(held, names, may) and self.typed.waits(
                person.key_id, text, now=shown
            ):
                if shown:
                    self._waiting.set(typed, "1")
                return {**nothing, "wait": True}
        found: dict[str, Any] = {"key": key, "known": known, "own": own, "level": level}
        look = functools.partial(checks.values_in, policy, **found)
        stopped = () if checks.masks(policy) else await aside(functools.partial(look, clean))
        if stopped:
            control = checks.control_of(stopped[0].kind)
            reason = Texts(gw).get(f"reason.{control}")
            if shown:
                self._waiting.set(typed, "1")
            return {
                "items": _items({"stopped": stopped}),
                "line": Texts(gw).get("mark.stopped", reason=reason),
                "wait": True,
            }
        seen = await aside(functools.partial(look, [text], mode="monitor"))
        groups = {"hidden": hidden, "seen": seen, "sent": out.sent}
        if shown and any(groups.values()):
            self._shown.set(typed, "1")
        return {
            "items": _items(groups),
            "line": marks.line(Texts(gw), hidden, seen, out.sent),
        }

    async def _settle(self, gw: m.Application, person: GatewayPerson, out: checks.Checked) -> None:
        """Remember how a message a control had stopped ended, for the tool that shows it.

        A choice to send a value lasts minutes, the message stays on the screen for hours.
        """
        typed = _typed(person, out.waiting)
        self._settled.pop(typed)
        found = await self.marks(gw, person, out.waiting, shown=False)
        waits = found.pop("wait", False)
        if out.block is not None and not (waits and found["items"]):
            reason = Texts(gw).get(f"reason.{out.block.control}")
            found = {"items": [], "line": Texts(gw).get("mark.stopped", reason=reason)}
        elif out.block is None and waits:
            found = {"items": [], "line": ""}
        self._settled.set(typed, found)

    def _chosen(
        self,
        out: checks.Checked,
        policy: Any,
        person: GatewayPerson,
        chosen: dict[str, dict[str, Any]],
        parts: list[str],
        key: bytes,
        level: Any,
        record: Any,
        can_hide: bool,
    ) -> list[str]:
        """Take out of the new text the values the person already decided about.

        A value they chose to send stays in the request; one they chose to hide is masked in the
        whole of it, wherever the conversation repeats it.

        Returns:
            The texts the controls still have to read (the same list when nothing was decided).
        """
        send = frozenset(n for n, c in chosen.items() if c["do"] == "send")
        hide = frozenset(n for n, c in chosen.items() if c["do"] == "hide")
        known, own = self.svc.guard.known_secrets, person.own()
        plan = checks.find_plan(policy, key=key, known=known, own=own) if chosen else None
        if plan is None:
            return parts
        if checks.masks(policy):
            if out.mask is not None:
                out.mask = dataclasses.replace(out.mask, sent=send)
            hide = frozenset()
        elif hide and can_hide:
            out.mask = dataclasses.replace(plan, only=hide, words=policy.words)
            out.level = level if policy.enforced("pii.model") else None
        else:
            hide = frozenset()
        cover = masking.Masker(dataclasses.replace(plan, only=send | hide), level=level)
        clean = cover.texts(parts)
        if not cover.values:
            return parts
        out.sent = tuple(
            Touched(v, cover.kinds[t], t)
            for t, v in cover.values.items()
            if t in send and chosen[t]["until"] is not None
        )
        for names, rule, action in (
            (send, force.RULE, "logged"),
            (hide, force.HIDDEN_RULE, "tokenized"),
        ):
            kinds = [cover.kinds[t] for t in cover.values if t in names]
            for control in force.VALUES:
                types = Counter(k for k in kinds if checks.control_of(k) == control)
                if types:
                    record(control, rule, action, {"types": dict(types)})
        return clean

    def _question(
        self,
        out: checks.Checked,
        policy: Any,
        person: GatewayPerson,
        tool: str,
        texts: list[str],
        key: bytes,
        level: Any,
        by: float,
        *,
        can_hide: bool,
    ) -> force.Question:
        """What the person is asked about a message that a control stopped.

        Returns:
            The question.
        """
        block = out.block or checks.UNREAD
        message = out.turn or out.fingerprint
        if block.control not in force.VALUES:
            return force.Question(
                block.control, tool, block.names, detail=block.detail, message=message, by=by
            )
        items = tuple(
            it
            for it in checks.values_in(
                policy,
                texts,
                key=key,
                known=self.svc.guard.known_secrets,
                own=person.own(),
                level=level,
            )
            if checks.control_of(it.kind) == block.control
        )
        return force.Question(
            block.control,
            tool,
            tuple(it.token for it in items),
            items,
            can_hide=can_hide,
            message=message,
            by=by,
        )

    async def _renew(
        self,
        person: GatewayPerson,
        policy: Any,
        texts: list[str],
        key: bytes,
        level: Any,
        talk: str,
    ) -> None:
        """A new message: what was chosen for a moment about its values is asked again."""
        known, own = self.svc.guard.known_secrets, person.own()
        found = checks.values_in(policy, texts, key=key, known=known, own=own, level=level)
        await self.choices.renew(person.key_id, [it.token for it in found])
        here = self.typed.decided(person.key_id, talk)
        self.typed.decide(
            person.key_id, talk, {it.token: False for it in found if it.token in here}
        )

    async def _ask_here(
        self,
        person: GatewayPerson,
        policy: Any,
        notes: list[str],
        wrote: list[str],
        key: bytes,
        level: Any,
        talk: str,
    ) -> None:
        """A choice made for a moment elsewhere does not hold for this conversation's notes."""
        known, own = self.svc.guard.known_secrets, person.own()
        found = checks.values_in(policy, notes, key=key, known=known, own=own, level=level)
        here, said = self.typed.decided(person.key_id, talk), "\n".join(wrote)
        new = [it.token for it in found if it.token not in here and it.value not in said]
        if new:
            await self.choices.renew(person.key_id, new)

    async def _held(
        self, person: GatewayPerson, talk: str, where: str
    ) -> dict[str, dict[str, Any]]:
        """The person's choices, with those that hold as long as this conversation.

        Returns:
            As ``Choices.every``.
        """
        held = force.here(await self.choices.every(person.key_id), where)
        until = time.time() + force.ONCE_SECONDS
        for name, clear in self.typed.decided(person.key_id, talk).items():
            if clear and name not in held and force.QUIET + name not in held:
                held[name] = {"do": "send", "until": until, "at": int(time.time())}
        return held

    @staticmethod
    def undecided(known: Mapping[str, Any], names: list[str], may: tuple[str, ...]) -> set[str]:
        """The values the person has not chosen about yet, and may.

        Returns:
            Their placeholders.
        """
        return {
            n
            for n in names
            if not n.startswith(f"[{KIND.upper()}_")
            and force.control_of_name(n) in may
            and force.QUIET + n not in known
            and (n not in known or known[n]["do"] != "hide")
        }

    async def _before_hiding(
        self,
        out: checks.Checked,
        policy: Any,
        person: GatewayPerson,
        tool: str,
        texts: list[str],
        said: tuple[str, str],
        key: bytes,
        level: Any,
        by: float,
        may: tuple[str, ...],
        talk: str,
        where: str,
    ) -> force.Question | None:
        """What the person is asked before their message goes with something hidden.

        About what they wrote, at every message; about what their tool put beside it (``said``),
        once in each conversation.

        Returns:
            The question, or None when there is nothing new to hide.
        """
        (wrote, beside), here = said, self.typed.decided(person.key_id, talk)
        found = [
            it
            for it in checks.values_in(
                policy,
                texts,
                key=key,
                known=self.svc.guard.known_secrets,
                own=person.own(),
                level=level,
            )
            if it.value in wrote or (it.value in beside and it.token not in here)
        ]
        new = self.undecided(await self._held(person, talk, where), [it.token for it in found], may)
        items = tuple(it for it in found if it.token in new)
        items = tuple(sorted(items, key=lambda it: it.value not in wrote))
        if not items:
            return None
        return force.Question(
            force.HIDING,
            tool,
            tuple(it.token for it in items),
            items,
            frozenset(it.token for it in items if it.value not in wrote),
            can_hide=True,
            message=out.turn or out.fingerprint,
            by=by,
            otherwise="hide",
        )

    async def asked(
        self,
        person: GatewayPerson,
        question: force.Question,
        written: tuple[str, ...],
        talk: str = "",
        where: str | None = None,
    ) -> force.Reply:
        """Ask before hiding, and remember what the person chose.

        Args:
            person: Who wrote the message.
            question: What to ask.
            written: The message.
            talk: Its conversation, which goes on as they chose.
            where: What a choice for a moment holds in (``force.here``).

        Returns:
            Their reply; ``hide`` when nobody answered.
        """
        if self.asker is None:
            return force.Reply(question.otherwise, given=False, seen=False)
        self.typed.asking(person.key_id, written, held=True)
        cancelled = False
        try:
            reply = await self.asker(question)
            cancelled = reply.do == "stop"
        finally:
            self.typed.answered(person.key_id, written, cancelled=cancelled)
        send = question.names if reply.do == "send" else reply.clear
        if question.file and not reply.always:
            return reply  # it was about that file: a message with the same value is asked about
        if reply.do != "stop" and reply.seen:
            self.typed.decide(person.key_id, talk, {n: n in send for n in question.names})
        if send:
            how: dict[str, Any] = {"always": reply.always, "answer": True, "where": where}
            await self.choices.add(person.key_id, send, "send", **how)
        if reply.do == "hide" and reply.seen:
            hide = [n for n in question.names if n not in send]
            await self.choices.leave_hidden(person.key_id, hide, always=reply.always)
        return reply

    @staticmethod
    def _cancelled(question: force.Question, record: Any) -> Block:
        """The person cancelled their own message.

        Returns:
            The block.
        """
        types: dict[str, Counter[str]] = {}
        for it in question.items:
            types.setdefault(checks.control_of(it.kind), Counter())[it.kind] += 1
        for control, kinds in types.items():
            record(control, force.CANCELLED, "blocked", {"types": dict(kinds)})
        return _not_sent(next(iter(types)))

    async def decided(
        self,
        person: GatewayPerson,
        question: force.Question,
        out: checks.Checked,
        where: str | None = None,
    ) -> bool:
        """Ask the person about a message a control stopped, or leave them a link.

        Args:
            person: Who sent it.
            question: What to ask.
            out: The request's result: it gets the link.
            where: What a choice for a moment holds in (``force.here``).

        Returns:
            True when they chose to send it, and what they chose is remembered.
        """
        if not question.names or not force.can_wait.get():
            return False
        if self.asker is None:
            public = self.svc.settings.public_url
            if public and not self.svc.settings.desktop and out.block is not None:
                at = await force.ticket(self.svc.shared, person.key_id, question)
                link = f"{public.rstrip('/')}/data/send/{at}"
                out.block = dataclasses.replace(out.block, link=link)
            return False
        reply = await self.asker(question)
        if reply.do == "stop" or (reply.do == "hide" and not question.can_hide):
            return False
        always = reply.always and question.lasting
        names = [n for n in question.names if n not in reply.clear]
        how: dict[str, Any] = {"always": always, "answer": True, "where": where}
        await self.choices.add(person.key_id, names, reply.do, **how)
        if reply.clear:
            await self.choices.add(person.key_id, reply.clear, "send", **how)
        return True

    def _name(
        self,
        events: list[dict[str, Any]],
        policy: Any,
        person: GatewayPerson,
        texts: list[str],
        key: bytes,
        level: Any,
    ) -> None:
        """Add to the events the placeholders of what was hidden, to choose about them later.

        Only on a person's own computer (the Activity page): a server keeps the kinds alone.
        """
        found = checks.values_in(
            policy,
            texts,
            key=key,
            known=self.svc.guard.known_secrets,
            own=person.own(),
            level=level,
        )
        for e in events:
            if e["action"] == "tokenized" and e["rule"] != KIND:
                names = [i.token for i in found if checks.control_of(i.kind) == e["control"]]
                e["details"]["names"] = names[:20]

    async def _prepare(
        self,
        out: checks.Checked,
        gw: m.Application,
        person: GatewayPerson,
        provider: str,
        model: str,
        body: dict[str, Any],
        kind: str,
        policy: Any,
        parts: list[str],
        record: Any,
        count: bool,
        surface: str | None,
        view: dict[str, Any],
    ) -> None:
        """What changes a request before it is masked, and what will read its answer.

        A token count is changed as the request it counts, and records nothing.
        """
        owed = self._results.get(str(body.get("previous_response_id") or "")) or []
        if owed and isinstance(body.get("input"), list):
            # The provider asked for actions the tool never saw: it gets why.
            body["input"] = [*owed, *body["input"]]
            out.changed = True
        if any(actions.mode_of(policy, c) != "off" for c in actions.READS):
            texts, stripped = masking.FORMATS[kind].texts(body)
            out.changed = stripped or out.changed
            clean = functools.partial(
                actions.clean,
                body,
                policy,
                texts=texts,
                new=parts,
                record=None if count else record,
                results=gemini.results if kind == gemini.GEMINI else lambda _: [],
            )
            out.changed = (await asyncio.to_thread(clean)) or out.changed
        said = policy.settings.gateway.instructions if policy.settings.gateway else None
        if said:
            out.changed = instructions.add(kind, body, said) or out.changed
        if count:
            return
        loop = asyncio.get_running_loop()

        def note(control: str, rule: str, action: str, details: dict[str, Any]) -> None:
            # The answer may be read in another thread (the proxy of Evokai Desktop).
            rows, add = checks.event_rows(gw.id, person.shown, provider, model)
            add(control, rule, action, {**details, **({"surface": surface} if surface else {})})
            loop.call_soon_threadsafe(lambda: self._later(self.svc.guard.store_events(rows)))

        def say(stop: actions.Stop, action: actions.Action) -> str:
            return Texts(gw).stopped(stop.control, stop.rule, action.name)

        chosen = supervisor.settings_of(policy) if kind in STAGES else None
        out.watch = actions.watch_for(
            policy,
            view,
            record=note,
            say=say,
            known=self.svc.guard.known_secrets,
            supervised=chosen is not None,
            servers=self.blocked_servers.get(tools.tool_of(provider, surface), frozenset()),
            allowed=self.allowed_servers.get(tools.tool_of(provider, surface), frozenset()),
            tool=tools.tool_of(provider, surface),
        )
        if chosen is not None and out.watch is not None:
            supervisor.Supervisor(
                chosen,
                functools.partial(self.ask, gw, person, tools.tool_of(provider, surface)),
                asked=supervisor.last_asked(view),
                language=locale_of(gw),
            ).attach(out.watch, loop)
        if out.watch is not None and kind == "responses":
            out.watch.stopped = self._owe_result

    async def ask(
        self,
        gw: m.Application,
        person: GatewayPerson,
        tool: str,
        model: str,
        prompt: str,
        text: str,
    ) -> str:
        """Ask the supervisor's model about an action.

        Returns:
            Its answer.

        Raises:
            Unavailable: No model is chosen, or it may not be used here.
        """
        if self.judge is not None:
            return await self.judge(tool, model, prompt, text)
        if not model or not self.svc.catalog.allowed(model):
            raise supervisor.Unavailable(model or "no model")
        verdict = protection.model_verdict(gw, model, self.svc.settings.aws_region)
        if verdict is not None and not verdict.allowed:
            raise supervisor.Unavailable(f"{model}: data protection")
        if not await self._supervised_by(gw, person, tool, model, text):
            raise supervisor.Unavailable(f"{model}: a rule on models")
        said, usage = await supervisor.asked(self.svc.catalog.get(model), prompt, text)
        self._later(
            self.svc.store.usage.record(
                Who(gw.id, person.shown),
                ["evokai:supervisor"],
                agent_name="supervisor",
                kind="llm",
                model=bare(model),
                input_tokens=usage.input_tokens or 0,
                output_tokens=usage.output_tokens or 0,
                cost_micro_usd=call_cost_micro_usd(model, usage),
            )
        )
        return said

    async def _supervised_by(
        self, gw: m.Application, person: GatewayPerson, tool: str, model: str, text: str
    ) -> bool:
        """Whether the gateway's rules on models let the supervisor's model read an action.

        Returns:
            True when no rule fits, it passes, or it sends such a request to that same model.
        """
        try:
            every = model_rules.of(gw.gateway)
        except model_rules.Unreadable:
            return False
        if not every:
            return True
        theirs = frozenset(p.id for p in profiles.mine(gw.gateway, person))
        asked = model_rules.Asked(model, tool, person.key_id, [text], False, theirs, bare(model))
        look = functools.partial(
            model_rules.look,
            asked,
            policy=rules.policy(self.svc.guard, gw, person, tool),
            detector=self.svc.guard.detector,
            known=self.svc.guard.known_secrets,
            own=person.own(),
        )
        rule = (await model_rules.decide(every, asked, look)).rule
        return (
            rule is None
            or rule.then == "pass"
            or (rule.then == "send" and normalize(model) in rule.to)
        )

    def _owe_result(self, response: str, result: dict[str, Any]) -> None:
        if response:
            self._results.set(response, [*(self._results.get(response) or []), result])

    def _verdict(
        self, gw: m.Application, provider: str, model: str, login: str = ""
    ) -> protection.Verdict | None:
        """The data protection verdict on the provider's model (cached like the gateway's row).

        Returns:
            The verdict, or None when neither the gateway nor the system policy sets a profile.
        """
        if protection.profile_of(gw).empty:
            return None
        profile = f"{protection.system_profile()!r}:{gw.data_protection!r}"
        key = f"{gw.id}:{provider}:{login}:{model}:{profile}"
        hit = self._verdicts.get(key)
        if hit is None:
            known = f"{CATALOGUE.get(provider, provider)}:{model}"
            hit = protection.model_verdict(gw, known, self.svc.settings.aws_region)
            if login and hit.allowed:  # the account's own terms, which are not the API's
                hit = protection.processor_verdict(gw, f"connection:{login}")
            self._verdicts.set(key, hit)
        return hit

    async def _first_seen(
        self, person: GatewayPerson, found: checks.Checked
    ) -> list[dict[str, Any]]:
        """The events of a request, but those its same request already recorded in the last minutes.

        Returns:
            The events to store.
        """
        if rehearsal.on():
            return []
        out = []
        for e in found.events:
            key = f"gw:event:{person.counted}:{e['control']}:{e['action']}:{found.fingerprint}"
            if await self.svc.shared.set_once(key, "1", EVENT_ONCE_SECONDS):
                out.append(e)
        return out

    async def _rate(
        self, person: GatewayPerson, policy: Any, record: Any, *, counts: bool = False
    ) -> Block | None:
        """The person's requests per minute (``abuse.requests_per_minute``, every instance).

        In monitor the event is recorded once per person and minute. Token counts (``counts``)
        have a limit of their own, ``COUNTS`` times as high, and no event.

        Returns:
            The block, when enforced and over.
        """
        rate = policy.settings.abuse.requests_per_minute if policy.settings.abuse else None
        if not policy.on("abuse.rate") or not rate:
            return None
        rate *= COUNTS if counts else 1
        now = self.svc.guard.clock()  # the guard's windows: one clock for every rate (tests pin it)
        minute = int(now // 60)
        what = "counts" if counts else "rate"
        n = await self.svc.shared.incr(f"gw:{what}:{person.counted}:{minute}", 120)
        if n <= rate:
            return None
        enforce = policy.enforced("abuse.rate")
        if counts and not enforce:
            return None
        first = not counts and await self.svc.shared.set_once(
            f"gw:rate-noted:{person.counted}:{minute}", "1", 90
        )
        if not counts and (enforce or first):
            record(
                "abuse.rate",
                "requests_per_minute",
                "blocked" if enforce else "logged",
                {"count": n, "limit": rate},
            )
        if not enforce:
            return None
        return Block(
            "abuse.rate",
            429,
            "rate_limit",
            f"Evokai gateway: more than {rate} requests in a minute from you (abuse.rate). "
            "Wait a moment.",
            retry_after=max(1, 60 - int(now) % 60),
        )

    async def _caps(
        self, person: GatewayPerson, settings: dict[str, Any], under_way: int = 0
    ) -> tuple[str, Block] | None:
        """The person's token caps on this gateway, per day and per month (UTC), when set.

        Args:
            person: The person.
            settings: The gateway's.
            under_way: What their other requests may still cost.

        Returns:
            The cap's setting and the block, for the first cap reached; or None.
        """
        now = utcnow()
        for field, label, since in (
            ("tokens_per_day", "daily", now.replace(hour=0, minute=0, second=0, microsecond=0)),
            (
                "tokens_per_month",
                "monthly",
                now.replace(day=1, hour=0, minute=0, second=0, microsecond=0),
            ),
        ):
            cap = rules.cap(settings, person, field)
            if not cap:
                continue
            used = await self._used_since(person.counted, field, since)
            if person.unproved:
                # Another login nobody confirmed yet is no way round a cap its person used up.
                used = max(used, await self._used_since(person.key_id, field, since))
            if used + under_way >= cap:
                return field, Block(
                    "gateway.cap",
                    429,
                    "rate_limit",
                    f"Evokai gateway: you have used your {label} token cap on this gateway "
                    f"({cap:,} tokens). Ask your administrator if you need more.",
                    retry_after=3600,
                )
        return None

    async def reserve(
        self,
        gw: m.Application,
        person: GatewayPerson,
        provider: str,
        model: str,
        found: checks.Checked,
        size: int,
    ) -> Block | None:
        """Count a request that is about to go against its person's caps, until ``release``.

        What it really cost is known only when it ends: without this, requests sent together
        would all pass a cap that one of them uses up.

        Args:
            gw: The gateway.
            person: The person.
            provider: The provider.
            model: The model.
            found: What the checks found.
            size: The request's bytes.

        Returns:
            The block, when the requests under way already reach a cap.
        """
        settings = gw.gateway or {}
        caps = ("tokens_per_day", "tokens_per_month")
        if rehearsal.on() or not any(rules.cap(settings, person, f) for f in caps):
            return None
        weight = min(size // CHARS_PER_TOKEN, MAX_ESTIMATE)
        found.holds = new_id()
        under_way = await self.svc.shared.hold(
            f"gw:under-way:{person.counted}", found.holds, weight, HOLD_SECONDS
        )
        over = await self._caps(person, settings, under_way)
        if over is None:
            return None
        await self.release(person, found)
        event = checks.gateway_event(
            gw.id, person.shown, "gateway.cap", over[0], {"provider": provider, "model": model}
        )
        self._later(self.svc.guard.store_events([event]))
        return over[1]

    async def release(self, person: GatewayPerson, found: checks.Checked) -> None:
        """A request ended: what it may have cost stops counting, what it cost is counted."""
        if found.holds:
            await self.svc.shared.drop(f"gw:under-way:{person.counted}", found.holds)
            found.holds = ""
            for key in self._used.keys():
                if key.startswith(f"{person.counted}:"):
                    self._used.pop(key)

    async def over_cap(self, gw: m.Application, person: GatewayPerson) -> bool:
        """Whether a person has used a token cap of theirs.

        Returns:
            True when they have.
        """
        return await self._caps(person, gw.gateway or {}) is not None

    async def _used_since(self, key_id: str, field: str, since: datetime) -> int:
        cache = f"{key_id}:{field}:{since.isoformat()}"
        hit = self._used.get(cache)
        if hit is None:
            hit = await self.svc.store.gateway.tokens_since(key_id, since)
            self._used.set(cache, hit)
        return hit

    # The record

    async def _record(
        self,
        gw: m.Application,
        person: GatewayPerson,
        provider: str,
        model: str,
        outcome: str,
        status: int,
        request_bytes: int,
        t0: float,
        *,
        control: str | None = None,
        usage: Usage | None = None,
        first_byte_ms: int | None = None,
        surface: str | None = None,
    ) -> None:
        """One row for the request: who, what, tokens, timings, outcome (never content)."""
        if rehearsal.on():
            return
        try:
            await self.svc.store.gateway.add(
                application_id=gw.id,
                key_id=person.counted,
                person=person.shown[:120],
                provider=provider,
                model=model[:120],
                outcome=outcome,
                control=control,
                status=status,
                input_tokens=usage.input_tokens if usage else 0,
                output_tokens=usage.output_tokens if usage else 0,
                cache_read_tokens=usage.cache_read if usage else 0,
                cache_write_tokens=usage.cache_write if usage else 0,
                request_bytes=request_bytes,
                response_bytes=usage.bytes if usage else 0,
                first_byte_ms=first_byte_ms,
                duration_ms=elapsed_ms(t0),
                surface=surface,
            )
        except Exception as e:
            log.warning("gateway_not_recorded", extra={"error_type": type(e).__name__})


def _undecided(part: str, asked: frozenset[str]) -> str:
    """What is left to check of a text when the person already decided about their words in it.

    Returns:
        The text without those words: what their tool put beside them stays.
    """
    own = typed.own_part(part)
    return part.replace(own, "").strip() if own and own in asked else part


_BY_RULE = {
    "refused": "a rule of this gateway stops requests like this one",
    "not_movable": "a rule of this gateway sends requests like this one to another model, which "
    "a sign-in with a subscription does not allow (an API key does)",
    "no_model": "a rule of this gateway sends requests like this one to another model, which "
    "cannot answer now. It was sent nowhere else",
    "rule_not_readable": "a rule of this gateway cannot be read by this version of Evokai",
}


def _stopped_by_rule(name: str, why: str) -> Block:
    """The refusal of a rule on models.

    Returns:
        The block.
    """
    rule = f" (rule: {name})" if name else ""
    said = f"Evokai gateway: {_BY_RULE[why]}{rule}. Ask your administrator."
    return Block(model_rules.CONTROL, 400, "invalid_request", said)


CATALOGUE = {GOOGLE: "google-gla"}
"""A provider's name in the catalogue of ``evokai.llm.providers``, where it has another."""
FORMAT_OF = {ANTHROPIC: "anthropic", GOOGLE: gemini.GEMINI, MISTRAL: chat_formats.COMPLETIONS}
ERRORS = {"anthropic": anthropic_error, gemini.GEMINI: gemini_error}
"""The shape of a refusal, by the request's format (OpenAI's for the others)."""


def format_of(provider: str) -> str:
    """The request format a provider's door speaks, for masking.

    Returns:
        ``anthropic`` (Messages), ``gemini``, ``completions`` or ``responses``.
    """
    return FORMAT_OF.get(provider, "responses")


def _key_message(provider: str, code: str) -> str:
    """What a person reads when their gateway key is missing or refused.

    Returns:
        The message.
    """
    how = {
        ANTHROPIC: 'ANTHROPIC_CUSTOM_HEADERS="x-evokai-key: evk_gw_..."',
        OPENAI: 'http_headers = { "x-evokai-key" = "evk_gw_..." } in the Codex provider',
        GOOGLE: 'GEMINI_CLI_CUSTOM_HEADERS="x-evokai-key: evk_gw_..." in Gemini CLI',
    }.get(provider, "the tool's extra or custom headers")
    if code == "gateway":
        return "Evokai gateway: this gateway is not active. Ask your administrator."
    return (
        "Evokai gateway: no valid gateway key. Send your personal key in the x-evokai-key header "
        f"({how}); ask your administrator for one if you have none, or if yours was revoked."
    )


POLICY_STATUS_ANTHROPIC = 451
"""The status of a policy refusal on the Anthropic door.

Claude Code resends a request refused with 400 or 422 several times, stripping features it
suspects the gateway rejects (measured 2026-11-26 with Claude Code 2.1.332: 8 attempts, even with
``x-should-retry: false`` or ``retry-after``), and it prefixes a 401 or 403 with "Failed to
authenticate". With 451 (refused for legal or policy reasons) it sends the request once and shows
the message as it is. Codex sends a 400 once, so the OpenAI door keeps it.
"""


def refusal_for(provider: str, b: Block) -> Block:
    """The block as the provider's tool should receive it (a policy refusal is not retried).

    Returns:
        The block, with the Anthropic door's policy status where it applies.
    """
    if provider == ANTHROPIC and b.status not in (401, 429):
        return dataclasses.replace(b, status=POLICY_STATUS_ANTHROPIC)
    return b


def _refusal_headers(provider: str, b: Block) -> dict[str, str]:
    """Headers of a refusal: whether the tool should retry, and when.

    Returns:
        The headers.
    """
    out: dict[str, str] = {}
    if provider == ANTHROPIC:
        out["x-should-retry"] = "true" if b.status == 429 and b.retry_after else "false"
    if b.retry_after:
        out["retry-after"] = str(b.retry_after)
    return out


def _reason_text(r: protection.Reason) -> str:
    """A data protection reason as a person reads it.

    Returns:
        e.g. ``jurisdiction outside (US)``.
    """
    value = f" ({r.value})" if r.value not in (None, "", []) else ""
    source = " [system policy]" if r.source == "system" else ""
    return f"{r.dimension} {r.code}{value}{source}"
