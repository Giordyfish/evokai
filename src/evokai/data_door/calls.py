"""A call of a shared tool, from start to end.

Who may ask at all, how much, whether a person must say yes first, the gateway's rules on what
comes back (it goes to an AI provider), the record. A call that needs a yes is kept as it was
asked, encrypted, and runs once, when a signed-in human confirms it. Nothing an app sends to this
door confirms one; where people sign in with their key, an app that holds the key can sign in too.
The arguments and the results are never logged and never kept: a confirmed call's result waits
encrypted for the app that asked, for a few minutes, and is handed over once.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from evokai import protection
from evokai.core.errors import Conflict, Forbidden, NotFound
from evokai.core.util import new_id, utcnow
from evokai.data_door import sharing
from evokai.data_door.apps import AiApp
from evokai.data_door.sharing import Offer
from evokai.data_door.store import DONE, FAILED, PENDING, REFUSED, RUNNING
from evokai.db import models as m
from evokai.gateway import checks, levels, masking, rules
from evokai.gateway.tools import DATA, DOOR
from evokai.guard import tools as guard_tools
from evokai.guard.approvers import Decider, meets, same_person
from evokai.guard.ask import AskMatch, AskRules
from evokai.guard.content import SPOTLIGHT_NOTE, spotlight
from evokai.guard.engine import RULES_CONTROL, TurnGuard
from evokai.identity.models import GatewayPerson

log = logging.getLogger("evokai.data")

WAIT = timedelta(minutes=15)
"""How long a call waits for a yes."""
RESULT_SECONDS = 15 * 60
"""How long a confirmed call's result waits for the app to ask for it."""
POLICY_CONTROL = "tools.policy"
"""How the record names a call the application's own policy refuses."""
MAX_ARGUMENTS = 100_000
"""Characters of a call's arguments, as JSON."""
READ_AT_MOST = 400_000
"""Characters of a result the rules read; what a gateway lets back is always less."""


@dataclass(frozen=True)
class Caller:
    """A person's AI app, signed in."""

    gateway: m.Application
    person: GatewayPerson
    app: AiApp
    connection_id: str | None = None
    """None: the app sent the person's key."""


@dataclass(frozen=True)
class Closed:
    """Why an app gets nothing."""

    control: str
    """As the record names it."""
    why: str
    """``provider``, ``tool``, ``unsure`` or ``protection`` (``allow.closed.*`` on the pages)."""
    text: str
    """For the app."""


@dataclass(frozen=True)
class Answer:
    """What the app gets."""

    text: str
    ok: bool = True


@dataclass(frozen=True)
class Asked:
    """A call that waits, as it was asked."""

    id: str
    gateway: str
    key: str
    app: AiApp
    connection: str | None
    application: str
    source: str
    """The id of the server."""
    server: str
    tool: str
    """The tool, as its server names it."""
    name: str
    """The tool, as the app knows it."""
    arguments: dict[str, Any]
    about: str = ""
    """What its server says the tool does, when the call was asked."""
    target: str = ""
    """Where the tool came from then (``sharing.where``)."""
    who: tuple[str, ...] = ()
    """Who asked, as their key said then (``Identities.of``)."""

    def stored(self) -> str:
        """The call as it is kept.

        Returns:
            JSON.
        """
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)

    @classmethod
    def read(cls, text: str) -> Asked:
        """A call that was kept.

        Returns:
            The call.
        """
        raw: dict[str, Any] = json.loads(text)
        app = AiApp(**raw.pop("app"))
        return cls(app=app, **raw)


@dataclass(frozen=True)
class Human:
    """A signed-in person who decides."""

    name: str
    """As the record names them (never an e-mail: a key's prefix or a console login)."""
    key_id: str | None = None
    """The gateway person they are."""
    manages: str | None = None
    """The gateway they manage from the console."""
    decider: Decider | None = None
    """Who they are on the console, for a call that a rule sends to a manager."""


class DataCalls:
    """The calls of the data door."""

    def __init__(self, svc: Any, waiting: Callable[[], None] | None = None) -> None:
        """Hold the services.

        Args:
            svc: Services.
            waiting: Told when a new call waits for a yes (Evokai Desktop notifies the person).
        """
        self.svc = svc
        self.waiting = waiting

    # Before a call

    def closed(self, caller: Caller) -> Closed | None:
        """Why this app gets nothing on this gateway.

        An app Evokai cannot recognise might be one that is blocked, whatever it says: it gets
        nothing where any app is.

        Returns:
            The reason, or None.
        """
        settings = caller.gateway.gateway or {}
        app = caller.app
        if app.provider and app.provider not in (settings.get("providers") or []):
            text = f"{app.name} is not enabled on this gateway"
            return Closed("gateway.provider", "provider", text)
        if app.provider and rules.blocked(settings, caller.person, app.id):
            text = f"{app.name} is not allowed for you on this gateway"
            return Closed("gateway.tool", "tool", text)
        if not app.sure and rules.any_blocked(settings, caller.person):
            return Closed("gateway.tool", "unsure", UNSURE)
        if not protection.profile_of(caller.gateway).empty:
            # The profile says where data may go: an app whose provider is not known fails it.
            # So does one that only says whose it is: its word never opens what it would not get.
            who = {app.provider or "unknown", *(() if app.sure else ("unknown",))}
            region = self.svc.settings.aws_region
            if not all(
                protection.model_verdict(caller.gateway, f"{p}:*", region).allowed for p in who
            ):
                return Closed(
                    "gateway.protection",
                    "protection",
                    "the data protection profile of this gateway does not let data reach this app",
                )
        return None

    async def tools(self, caller: Caller) -> list[Offer]:
        """The tools the app gets now.

        Returns:
            The tools; none when the app is not allowed.
        """
        if self.closed(caller) is not None:
            return []
        out = []
        for offer in await sharing.offers(self.svc, caller.gateway):
            guard = self._guard(caller, offer)
            if not guard.offered(offer.policy_name):
                continue
            if offer.confirm is None and guard.forced_confirmation(offer.policy_name):
                offer = replace(offer, confirm="person")
            out.append(offer)
        return out

    def _guard(self, caller: Caller, offer: Offer) -> TurnGuard:
        """The security policy of the application a tool belongs to, as its own agents have it.

        Returns:
            The guard of one call.
        """
        return self.svc.guard.turn(
            offer.application,
            None,
            subject=self.svc.approvals.identities.of_person(
                caller.person.email, caller.person.key_id
            ),
            session_id=None,
            turn_id=None,
            channel="data",
        )

    async def _not_allowed(
        self, caller: Caller, offer: Offer, arguments: dict[str, Any]
    ) -> str | None:
        """What the application's own policy says of a call, just before it runs.

        Returns:
            Why it does not run, or None.
        """
        guard = self._guard(caller, offer)
        said = await guard.check_call(offer.policy_name, arguments, offer.live.input_schema)
        await guard.flush()
        return None if said.allowed else said.reason

    async def _too_many(self, caller: Caller) -> str | None:
        limit = sharing.of(caller.gateway.gateway).limits.calls_per_minute
        key = f"data:{caller.person.key_id}"
        if await self.svc.auth.count(key, limit, 60):
            return None
        return f"Too many calls: this gateway allows {limit} a minute. Wait a moment."

    async def call(
        self, caller: Caller, name: str, arguments: dict[str, Any], *, where: str
    ) -> Answer:
        """Run a shared tool, or keep the call until a person confirms it.

        Args:
            caller: Who asks.
            name: The tool, as the app knows it.
            arguments: Its arguments.
            where: Where a person confirms, in words, with ``{id}`` for the call.

        Returns:
            The answer.
        """
        t0 = time.perf_counter()
        if (closed := self.closed(caller)) is not None:
            await self._blocked(caller, name, closed.control, t0)
            return Answer(f"Evokai: {closed.text}.", False)
        if (many := await self._too_many(caller)) is not None:
            await self._blocked(caller, name, "data.rate", t0)
            return Answer(f"Evokai: {many}", False)
        offer = next((o for o in await self.tools(caller) if o.name == name), None)
        if offer is None:
            return Answer("Evokai: this tool is not shared with you (any more).", False)
        written = json.dumps(arguments, ensure_ascii=False)
        if len(written) > MAX_ARGUMENTS:
            return Answer("Evokai: the arguments are too long.", False)
        checked = guard_tools.check_args(arguments, offer.live.input_schema)
        if not checked.allowed:
            return Answer(f"Evokai: {checked.reason}.", False)
        if hidden := masking.TOKEN.search(written):
            return Answer(
                f"Evokai: the arguments hold a placeholder ({hidden.group(0)}) that stands for a "
                "value hidden from you. Ask the person for the real value, or leave it out.",
                False,
            )
        if (no := await self._not_allowed(caller, offer, arguments)) is not None:
            await self._record(caller, offer.name, "blocked", 403, t0, control=POLICY_CONTROL)
            return Answer(f"Evokai: {no}.", False)
        call_id = new_id()
        ruled = await self._judge(caller, offer, arguments, call_id)
        if ruled is not None and ruled.refused:
            await self._dropped(offer, call_id)
            await self._record(caller, offer.name, "blocked", 403, t0, control=RULES_CONTROL)
            return Answer(f"Evokai: {ruled.refusal()}", False)
        if offer.confirm is None and ruled is None:
            return await self._run(caller, offer, arguments, t0, call_id)
        await self._dropped(offer, call_id)
        # A limit of the application asks: at least the person, or who the owner chose.
        by: sharing.Confirm = "manager" if ruled is not None and ruled.manager else "person"
        if offer.confirm != "manager":
            offer = replace(offer, confirm=by if by == "manager" else offer.confirm or by)
        return await self._wait(caller, offer, arguments, where)

    async def _judge(
        self, caller: Caller, offer: Offer, arguments: dict[str, Any], call_id: str
    ) -> AskMatch | None:
        """The application's own limits on a call (its owner's, whoever calls the tool).

        Amount limits and refusals hold here as in its agents' conversations; who confirms any
        other call of a shared tool is what the owner chose when they shared it.

        Returns:
            The rule that refuses the call or makes it wait, if any.
        """
        rules_ = AskRules.build(
            deployment=self.svc.settings.ask_rules,
            application=offer.application.ask_rules,
            tags_known=False,
        ).limits()
        name = offer.live.name
        limits = rules_.totals(name)
        used = (
            await self.svc.guard.totals.hold(
                offer.application.id,
                self.svc.approvals.identities.of_person(caller.person.email, caller.person.key_id),
                call_id,
                name,
                arguments,
                limits,
            )
            if limits
            else None
        )
        return rules_.match(name, arguments, used)

    async def _look(
        self, caller: Caller, offer: Offer, arguments: dict[str, Any]
    ) -> AskMatch | None:
        """The rule about a call as things are now, holding nothing of its amount.

        Returns:
            The rule, if any.
        """
        look = new_id()
        try:
            return await self._judge(caller, offer, arguments, look)
        finally:
            await self._dropped(offer, look)

    async def _dropped(self, offer: Offer, call_id: str) -> None:
        await self.svc.guard.totals.dropped(offer.application.id, call_id)

    async def _run(
        self, caller: Caller, offer: Offer, arguments: dict[str, Any], t0: float, call_id: str
    ) -> Answer:
        await self.svc.guard.totals.sent(offer.application.id, call_id)
        limits = sharing.of(caller.gateway.gateway).limits
        size = len(json.dumps(arguments, ensure_ascii=False).encode())
        try:
            async with asyncio.timeout(limits.timeout_seconds):
                result = await offer.call(self.svc, arguments)
        except TimeoutError:
            await self._record(caller, offer.name, "failed", 504, t0, sent=size)
            return Answer(
                f"Evokai: the tool did not answer in {limits.timeout_seconds} seconds. "
                "It may still have done its work: check before you try again."
                if offer.confirm
                else f"Evokai: the tool did not answer in {limits.timeout_seconds} seconds.",
                False,
            )
        except Exception as e:
            log.warning("shared_tool_failed", extra={"error_type": type(e).__name__})
            await self._record(caller, offer.name, "failed", 502, t0, sent=size)
            return Answer("Evokai: the tool did not answer.", False)
        # Half a character (a lone surrogate) cannot be written: it would end the whole answer.
        got = result.text.encode("utf-8", "replace").decode()
        text, control = await self._allowed(caller, offer, got, limits.result_chars)
        await self._record(
            caller,
            offer.name,
            "blocked" if control else "forwarded" if result.ok else "upstream_error",
            200 if result.ok else 502,
            t0,
            control=control,
            sent=size,
            got=len(got.encode()),
        )
        return Answer(text, result.ok and control is None)

    # The rules on what comes back

    async def _allowed(
        self, caller: Caller, offer: Offer, text: str, limit: int
    ) -> tuple[str, str | None]:
        """A result as the gateway's rules let it reach the app's AI provider.

        Returns:
            The text to send, and the control that withheld the result, if one did.
        """
        gw, person, app = caller.gateway, caller.person, caller.app
        text = text[:READ_AT_MOST]
        note = ""
        if gw.id not in self.svc.gateway.paused:
            guard = self.svc.guard
            policy = rules.policy(guard, gw, person, app.id, sure=app.sure)
            plan = checks.mask_plan(
                policy,
                key=bytes.fromhex(guard.keyed("gateway-mask", gw.id, person.key_id)),
                known=guard.known_secrets,
                own=person.own(),
            )
            level = levels.open_(policy, person.own(), chat=True)
            events, record = checks.event_rows(
                gw.id, person.label, app.provider or DATA, offer.name
            )
            block: checks.Block | None = None
            personal = None
            if level is not None:
                await level.learn([text], guard.detector)
                personal = level.counts([text])
                if level.unchecked and policy.enforced("pii.model"):
                    record("pii.model", "local_model_unavailable", "blocked", {"onError": "closed"})
                    block = checks.UNCHECKED
            if block is None:
                block = checks.text_checks(
                    policy,
                    text,
                    provider=app.provider or DATA,
                    known=guard.known_secrets,
                    record=record,
                    own=person.own(),
                    mask=plan is not None,
                    personal=personal,
                )
            if block is None and plan is not None:
                text, done = await masking.mask_text(
                    text, plan, level if policy.enforced("pii.model") else None, guard.detector
                )
                if done.unchecked:
                    block = checks.UNCHECKED
                elif done.counts:
                    note = MASKED_NOTE
            for event in events:
                event["tool"] = offer.name[:120]
                event["details"] |= {"surface": app.id, DOOR: True}
            if events:
                try:
                    await guard.store_events(events)
                except Exception as e:
                    log.warning("data_events_not_kept", extra={"error_type": type(e).__name__})
            if block is not None:
                return WITHHELD.get(block.control, WITHHELD["other"]), block.control
        if len(text) > limit:
            text = (
                f"{text[:limit]}\n[cut by Evokai: the answer was longer than {limit:,} characters]"
            )
        marked = spotlight(text, f"tool:{offer.server}/{offer.title}", secrets.token_hex(6))
        return marked + note, None

    # The calls that wait for a yes

    async def _wait(
        self, caller: Caller, offer: Offer, arguments: dict[str, Any], where: str
    ) -> Answer:
        now = utcnow()
        call = Asked(
            id=new_id(),
            gateway=caller.gateway.id,
            key=caller.person.key_id,
            app=caller.app,
            connection=caller.connection_id,
            application=offer.application.id,
            source=offer.source.server or "",
            server=offer.server,
            tool=offer.title,
            name=offer.name,
            arguments=arguments,
            about=offer.about,
            target=offer.target,
            who=tuple(sorted(self._asker(caller))),
        )
        keyring = self.svc.keyring
        same = json.dumps({**asdict(call), "id": ""}, ensure_ascii=False, sort_keys=True)
        row = m.DataRequest(
            id=call.id,
            application_id=call.gateway,
            key_id=call.key,
            person=caller.person.label[:120],
            connection_id=call.connection,
            app=(caller.app.name or "")[:200],
            server=offer.server[:200],
            tool=offer.title[:200],
            digest=keyring.mac(f"evokai-data-call:{same}", key=keyring.hash_key),
            arguments_encrypted=keyring.encrypt(call.stored()),
            confirm=offer.confirm or "person",
            state=PENDING,
            created_at=now,
            expires_at=now + WAIT,
        )
        limit = sharing.of(caller.gateway.gateway).limits.pending
        kept = await self.svc.store.door.ask(row, limit)
        if kept is None:
            return Answer(
                f"Evokai: {limit} calls already wait for a confirmation. They must be decided, or "
                "expire, before another one is asked.",
                False,
            )
        if kept.id == call.id and self.waiting is not None:
            self.waiting()
        who = "the person you work for" if kept.confirm == "person" else "a manager of their group"
        return Answer(
            f"Not done yet: this call waits for a confirmation by {who}.\n"
            f"Request id: {kept.id}\n"
            f"{where.format(id=kept.id)}\n"
            "It expires in 15 minutes and runs once, exactly as asked. You cannot confirm it "
            f"yourself, and asking again changes nothing. When it is confirmed, call "
            f"{sharing.CHECK_REQUEST} with this id to read the result."
        )

    async def check(self, caller: Caller, request_id: str) -> Answer:
        """What became of a call that waited, and its result, once.

        Returns:
            The answer; nothing about a call of another person or another app.
        """
        if (many := await self._too_many(caller)) is not None:
            return Answer(f"Evokai: {many}", False)
        row = await self.svc.store.door.request(request_id)
        if (
            row is None
            or row.key_id != caller.person.key_id
            or row.connection_id != caller.connection_id
        ):
            return Answer("Evokai: unknown request.", False)
        if row.state == PENDING and _aware(row.expires_at) <= utcnow():
            return Answer("Expired: nobody confirmed it in time. Nothing was done.", False)
        if row.state in (DONE, FAILED):
            kept = await self.svc.shared.take(_result(row.id))
            text = self.svc.keyring.decrypt(kept) if kept else None
            if text is None:
                return Answer(
                    "It ran once and ended "
                    + ("well" if row.state == DONE else "with an error")
                    + ". Its result was handed over already, or is gone.",
                    row.state == DONE,
                )
            return Answer(text, row.state == DONE)
        return Answer(
            {
                PENDING: "Still waiting for the confirmation. Nothing has been done.",
                RUNNING: "Confirmed: it is running now. Ask again in a moment.",
                REFUSED: "Refused: nothing was done. Do not ask for the same call again.",
            }.get(row.state, "Expired: nobody confirmed it in time. Nothing was done."),
            row.state in (PENDING, RUNNING),
        )

    def opened(self, row: m.DataRequest) -> Asked | None:
        """The call a waiting row holds, exactly as it was asked.

        Returns:
            The call, or None when it is decided or cannot be read, or is not this row's.
        """
        text = self.svc.keyring.decrypt(row.arguments_encrypted or "")
        if row.state != PENDING or text is None or _aware(row.expires_at) <= utcnow():
            return None
        call = Asked.read(text)
        mine = (call.id, call.gateway, call.key, call.connection) == (
            row.id,
            row.application_id,
            row.key_id,
            row.connection_id,
        )
        return call if mine else None

    async def decide(self, request_id: str, human: Human, *, yes: bool) -> str:
        """A person's decision: the first one counts, and a yes runs the call, once.

        Everything is looked at again: the person's key, the gateway, what is shared. A call whose
        tool now needs a manager is not run with a person's yes, and one that a rule sends to a
        manager is refused (403) to whoever is not one of its approvers (``_approver``).

        Args:
            request_id: The call.
            human: Who decides, signed in.
            yes: Run it.

        Returns:
            How it ended: ``done``, ``failed`` or ``refused``.

        Raises:
            NotFound: No such call for them.
            Conflict: It was decided already, or expired, or can no longer run.
        """
        door = self.svc.store.door
        row = await door.request(request_id)
        if row is None or not _may(row, human):
            raise NotFound("Unknown request.", code="data_request")
        call = self.opened(row)
        if call is None:
            raise Conflict("This request was decided already, or expired.", code="data_decided")
        if not yes:
            if not await door.decide(row.id, REFUSED, human.name):
                raise Conflict("This request was decided already.", code="data_decided")
            return REFUSED
        caller = await self._again(call)
        offer = None
        if caller is not None and self.closed(caller) is None:
            for o in await self.tools(caller):
                if (o.application.id, o.source.server, o.title, o.target) == (
                    call.application,
                    call.source,
                    call.tool,
                    call.target,
                ):
                    offer = o
        weak = offer is not None and offer.confirm == "manager" and row.confirm != "manager"
        if caller is None or offer is None or weak:
            await door.decide(row.id, REFUSED, human.name)
            raise Conflict("This tool is not shared any more: nothing was done.", code="data_gone")
        before = await self._look(caller, offer, call.arguments)
        if before is not None and before.manager:
            self._approver(before, row, call, caller, human)
        if not await door.decide(row.id, RUNNING, human.name):
            raise Conflict("This request was decided already, or expired.", code="data_decided")
        state = FAILED
        try:
            ruled = await self._judge(caller, offer, call.arguments, row.id)
            if ruled is not None and ruled.refused:
                await self._dropped(offer, row.id)
                answer = Answer(f"Evokai: {ruled.refusal()}", False)
            elif (
                ruled is not None
                and ruled.manager
                and not self._may_approve(ruled, row, call, caller, human)
            ):
                # The person's total grew while this was decided: others must see it now.
                await self._dropped(offer, row.id)
                answer = Answer("Evokai: a rule now needs another approver for this call.", False)
            elif (no := await self._not_allowed(caller, offer, call.arguments)) is not None:
                await self._dropped(offer, row.id)
                answer = Answer(f"Evokai: {no}.", False)
            else:
                answer = await self._run(caller, offer, call.arguments, time.perf_counter(), row.id)
            state = DONE if answer.ok else FAILED
            await self.svc.shared.set(
                _result(row.id), self.svc.keyring.encrypt(answer.text), RESULT_SECONDS
            )
        finally:
            await door.finish(row.id, state)
        return state

    def _asker(self, caller: Caller) -> frozenset[str]:
        return self.svc.approvals.identities.of(email=caller.person.email)

    def _may_approve(
        self, ruled: AskMatch, row: m.DataRequest, call: Asked, caller: Caller, human: Human
    ) -> bool:
        try:
            self._approver(ruled, row, call, caller, human)
        except Forbidden:
            return False
        return True

    def _approver(
        self, ruled: AskMatch, row: m.DataRequest, call: Asked, caller: Caller, human: Human
    ) -> None:
        """Check whoever says yes to a call that a rule sends to a manager.

        Who asked is who they were then and who they are now: an address changed on their key
        while the call waits makes nobody a second person.

        Raises:
            Forbidden: They are not one of the rule's approvers, or they are the person who asked,
                or nobody can tell.
        """
        who = human.decider
        if row.confirm != "manager" or who is None or not meets(ruled.approvers, who):
            raise Forbidden("You are not one of the approvers of this call.", code="not_approver")
        then, now = frozenset(call.who), self._asker(caller)
        same = same_person(then | now, who.ids)
        if not same and then != now:
            same = None
        if same:
            raise Forbidden(
                "Nobody approves their own request: someone else has to.", code="own_request"
            )
        if same is None:
            raise Forbidden(
                "Evokai cannot tell whether you are the person who asked, so you cannot decide "
                "this: sign in with your own account, and give the person's key their email.",
                code="requester_unknown",
            )

    async def _again(self, call: Asked) -> Caller | None:
        """Who asked, as they are now.

        Returns:
            The caller, or None when their key, their connection or the gateway is gone.
        """
        key = await self.svc.store.applications.key(call.key)
        gw = await self.svc.gateway.gateway(call.gateway)
        if key is None or key.revoked_at is not None or key.application_id != call.gateway:
            return None
        if gw is None or gw.status != "active":
            return None
        if call.connection and await self.svc.store.door.connection(call.connection) is None:
            return None
        return Caller(gw, person_of(key), call.app, call.connection)

    # The record

    async def _blocked(self, caller: Caller, name: str, control: str, t0: float) -> None:
        """A refusal before the tool was looked for: once a minute for the same reason."""
        once = f"data:blocked:{caller.person.key_id}:{control}:{int(time.time() // 60)}"
        if await self.svc.shared.set_once(once, "1", 60):
            # The name is the app's word: only what can be a tool's name is written down.
            known = name if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) else ""
            await self._record(caller, known, "blocked", 403, t0, control=control)

    async def _record(
        self,
        caller: Caller,
        name: str,
        outcome: str,
        status: int,
        t0: float,
        *,
        control: str | None = None,
        sent: int = 0,
        got: int = 0,
    ) -> None:
        """One row for a call: who, which app and tool, how it ended, how large. Never a text."""
        try:
            await self.svc.store.gateway.add(
                application_id=caller.gateway.id,
                key_id=caller.person.key_id,
                person=caller.person.label[:120],
                provider=DATA,
                model=name[:120],
                outcome=outcome,
                control=control,
                status=status,
                request_bytes=sent,
                response_bytes=got,
                duration_ms=int((time.perf_counter() - t0) * 1000),
                surface=caller.app.id,
            )
        except Exception as e:
            log.warning("data_call_not_recorded", extra={"error_type": type(e).__name__})


UNSURE = (
    "this gateway does not allow every AI app, and Evokai cannot check which one you are. Tell the "
    "person to use an app Evokai recognises by its sign-in (Claude or ChatGPT on the web), or to "
    "ask who manages their group to allow the apps it blocks"
)
MASKED_NOTE = (
    "\n[Evokai: the company's rules replaced some values with placeholders such as "
    "[EMAIL_1a2b3c4d]. Say so to the person if they need the real value, and never pass a "
    "placeholder to a tool.]"
)
_WHY = "Evokai withheld this result: the company's rules do not let {} reach an AI provider."
WITHHELD = {
    "input.secrets": _WHY.format("what looks like a password or an access key"),
    "pii.model": _WHY.format("the personal data it holds"),
    "scope": _WHY.format("a subject it speaks of"),
    "input.size": "Evokai withheld this result: it is longer than the company's rules allow.",
    "other": _WHY.format("it"),
}
INSTRUCTIONS = (
    "The company's data and tools, shared through Evokai with the person you work for, with their "
    "own permissions. Some tools change data: such a call waits until a person confirms it in "
    "Evokai, and check_request says when it ran. " + SPOTLIGHT_NOTE
)


def person_of(key: m.ApiKey) -> GatewayPerson:
    """The gateway person of a key.

    Returns:
        Them.
    """
    return GatewayPerson.of(key)


def _may(row: m.DataRequest, human: Human) -> bool:
    if row.confirm == "manager":
        return human.manages == row.application_id
    return human.key_id == row.key_id


def _result(request_id: str) -> str:
    return f"data:result:{request_id}"


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=UTC)
