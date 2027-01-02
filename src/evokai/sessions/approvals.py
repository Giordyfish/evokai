"""Tool calls that wait for a manager: asked in a conversation, decided by someone else, run once.

```
the agent calls a tool ─▶ a rule says «manager» ─▶ the person confirms they want to ask
  ─▶ the request (this module) ─▶ the conversation goes on
manager: console, Slack, Teams, or the application's own page ─▶ approve or reject, never their own
approved ─▶ the person runs it from the conversation ─▶ judged again ─▶ runs once, as asked
```

The request lives in the approvals queue of the workflows (``WorkflowApproval``, ``kind: tool``).
What holds, whatever the number of instances and whoever clicks twice:

- **the first decision counts**: deciding is one conditional update of a pending, unexpired row;
- **the requester never decides** (``evokai.guard.approvers``), and where nobody can tell, the
  decision is refused;
- **it runs at most once**: taking the call is one conditional update too, and a call that was
  under way when the service stopped is reported as unknown, never run again;
- **exactly what was approved runs**: the arguments are kept encrypted and bound to the request, and
  the call is not written again by a model;
- **as the person**, in a turn of theirs, with their own credentials: someone whose session the
  application no longer opens cannot run it;
- **it is checked again**: the rules, the tool policy and the limits as they are when it runs.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart

from evokai.core.errors import BadRequest, Conflict, Forbidden, NotFound
from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.db.repositories import Who
from evokai.guard.approvers import Decider, Identities, meets, merged, same_person
from evokai.guard.ask import AskMatch
from evokai.i18n import message
from evokai.observability.correlation import get_correlation_id
from evokai.privacy import subject_key

log = logging.getLogger("evokai.approvals")

TOOL = "tool"
KEEP = timedelta(days=90)
"""How long a request is kept once it is over."""
LOST = timedelta(hours=1)
"""After how long a call that never came back is given up as unknown."""
MAX_PENDING = 20
"""Requests one person may have waiting."""
OVER = frozenset({"rejected", "expired", "withdrawn", "done", "failed", "unknown"})
"""States nothing follows."""

ELSEWHERE = (
    "Not run: a rule of this application needs a manager's approval for this call, and it cannot "
    "be asked from here. Do not retry it: tell the person to ask for it in the chat."
)
CHANGED = (
    "Not run: what was approved is not this call, or the rule now needs someone else's approval. "
    "Tell the person to ask again."
)
TAKEN = "Not run: this approval was used already."


def asked_by(ids: frozenset[str], *, own: bool = False, nobody: bool = False) -> dict[str, Any]:
    """Who asked for a workflow's run, as the run keeps it.

    Args:
        ids: Their identities, hashed; none when nobody can tell who it was.
        own: Whether their id is the application's own, so that it compares with another of its ids.
        nobody: No person asked: a schedule started it, for nobody in particular.

    Returns:
        A JSON-able dict.
    """
    return {"ids": sorted(ids), "own": own, "nobody": nobody}


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _iso(at: datetime | None) -> str | None:
    return _aware(at).isoformat() if at is not None else None


def state_of(row: m.WorkflowApproval, now: datetime | None = None) -> str:
    """Where a request stands, in one word.

    Returns:
        ``pending``, ``approved`` (the person may run it), ``rejected``, ``withdrawn``,
        ``running``, ``done``, ``failed``, ``unknown`` or ``expired`` (not decided, or not run, in
        time).
    """
    now = now or utcnow()
    if row.status == "pending":
        return "pending" if _aware(row.expires_at) > now else "expired"
    if row.status == "approved":
        if row.outcome:
            return "running" if row.outcome == "taken" else row.outcome
        return "approved" if row.run_until and _aware(row.run_until) > now else "expired"
    if row.status == "cancelled":
        return "withdrawn"
    return "expired" if row.decided_via == "timeout" else "rejected"


def view(
    row: m.WorkflowApproval, now: datetime | None = None, card: dict[str, Any] | None = None
) -> dict[str, Any]:
    """A request as the person who asked sees it.

    Args:
        row: The request.
        now: The time.
        card: The call's own card (``CallApprovals.card``), when what is kept in clear is masked.

    Returns:
        ``approvalId``, ``status``, ``item`` (what the call does), ``details``, the dates, who
        decided and their comment.
    """
    state = state_of(row, now)
    out: dict[str, Any] = {
        "approvalId": row.id,
        "status": state,
        "tool": row.tool,
        "item": (card or {}).get("label") or (row.summary or [""])[0],
        "createdAt": _iso(row.created_at),
        "expiresAt": _iso(row.run_until if state == "approved" else row.expires_at),
    }
    if fields := (card or {}).get("details") or (row.details or {}).get("fields"):
        out["details"] = fields
    if row.decided_by and row.decided_via not in {None, "timeout"} and state != "withdrawn":
        out.update(decidedBy=row.decided_by, decidedAt=_iso(row.decided_at))
        if row.comment:
            out["comment"] = row.comment
    return out


@dataclass
class Grant:
    """An approved call taken to run: it starts once, or goes back unused."""

    approvals: CallApprovals
    row: m.WorkflowApproval
    call_id: str
    tool: str
    args: dict[str, Any]
    started: bool = False
    ended: bool = False

    @property
    def decider(self) -> Decider:
        """The role and groups of whoever approved it.

        Returns:
            The decider.
        """
        return Decider.read(self.row.decider)

    async def start(self) -> bool:
        """Say that the call is about to run: from here it can never run again.

        Returns:
            False when it ran already.
        """
        if self.started:
            return False
        self.started = await self.approvals.mark(self.row.id, "running", "taken", ran=True)
        if self.started:
            await self.approvals.record(self.row, "run")
        return self.started

    async def finish(self, ok: bool) -> None:
        """The call came back."""
        if self.started and not self.ended:
            self.ended = True
            await self._over("done" if ok else "failed")

    async def _over(self, outcome: str) -> None:
        if await self.approvals.mark(self.row.id, outcome, "running"):
            await self.approvals.record(self.row, "end", outcome=outcome)

    async def close(self) -> None:
        """The turn is over: a call that never started may be tried again, one cut off may not."""
        if self.ended:
            return
        self.ended = True
        if self.started:
            await self._over("unknown")
        else:
            await self.approvals.mark(self.row.id, None, "taken")


@dataclass
class Desk:
    """The approvals of one turn: what its calls need from the conversation to ask."""

    approvals: CallApprovals
    app: m.Application
    agent: str
    who: Who
    session: m.Session
    turn_id: str
    channel: str
    requester: frozenset[str]
    """What is known of the person, hashed."""
    label: Callable[[str, dict[str, Any]], dict[str, Any]]
    fields: Callable[[dict[str, Any]], list[dict[str, str]]]
    """Every argument of a call (``labels.call_fields``), whatever the label shows."""
    emit: Callable[[dict[str, Any]], Any]
    masked: Callable[[dict[str, Any]], dict[str, Any]]
    """What may be kept in clear of a card (``pii.history``)."""
    identify: Callable[[], Awaitable[frozenset[str]]] | None = None
    """Asks the channel who the person is (their e-mail), only when a request is made."""
    own_ids: bool = True
    """Whether the person's id is the application's own (not one of Slack or Teams)."""
    grant: Grant | None = None

    async def ended(self, call_id: str, ok: bool) -> None:
        """A call came back: when it is the approved one, its request says how it ended."""
        if self.grant is not None and self.grant.call_id == call_id:
            await self.grant.finish(ok)

    async def ask(self, name: str, args: dict[str, Any], asked: AskMatch) -> str:
        """Send a confirmed call to whoever may approve it.

        Returns:
            What the agent reads instead of the tool's answer.
        """
        known = self.requester
        if self.identify is not None:
            known |= await self.identify()
        row, new = await self.approvals.create(self, name, args, asked, known)
        if row is None:
            return (
                f"Not run: this person already has {MAX_PENDING} calls waiting for a manager. "
                "Tell them that those must be decided or withdrawn first."
            )
        self.emit({"type": "approval", **view(row, card=self.approvals.card(row))})
        again = "" if new else " It was asked already: nothing was sent twice."
        return (
            "Not run yet: a rule of this application needs a manager's approval, and the request "
            f"was sent.{again} The person sees its state in this conversation and runs the call "
            "from there once it is approved. Do not call the tool again for it. Tell the person "
            "briefly that it waits for approval, and never say that it is done."
        )


class CallApprovals:
    """The requests of every application."""

    def __init__(self, svc: Any) -> None:
        """Hold the services.

        Args:
            svc: Services.
        """
        self.svc = svc
        self.identities = Identities(svc.keyring.hash_key)
        self.now: Callable[[], datetime] = utcnow

    @property
    def db(self) -> Any:
        """The database.

        Returns:
            It.
        """
        return self.svc.db

    # asking

    async def create(
        self,
        desk: Desk,
        name: str,
        args: dict[str, Any],
        asked: AskMatch,
        known: frozenset[str],
    ) -> tuple[m.WorkflowApproval | None, bool]:
        """Keep a request, or find the same one still waiting.

        Returns:
            The request and whether it is new; no request when the person has too many.
        """
        now = self.now()
        a = m.WorkflowApproval
        key = self.svc.keyring
        digest = self.digest(desk.session.id, name, args)
        # Beside the label, which says what its author chose, always every argument.
        card = {"label": desk.label(name, args).get("label"), "details": desk.fields(args)}
        row_id = new_id()
        call = {"id": row_id, "tool": name, "args": args, "card": card}
        kept = desk.masked(card)
        rule_label = asked.label("en")
        async with self.db.session() as s:
            waiting = (
                (
                    await s.execute(
                        sa.select(a).where(
                            a.application_id == desk.app.id,
                            a.kind == TOOL,
                            a.subject == desk.who.subject,
                            a.status == "pending",
                            a.expires_at > now,
                        )
                    )
                )
                .scalars()
                .all()
            )
            if (found := next((x for x in waiting if x.call_digest == digest), None)) is not None:
                return found, False
            if len(waiting) >= MAX_PENDING:
                return None, False
            row = a(
                id=row_id,
                application_id=desk.app.id,
                kind=TOOL,
                run_id="",
                step_id="",
                workflow_name=desk.agent[:80],
                subject=desk.who.subject,
                session_id=desk.session.id,
                turn_id=desk.turn_id,
                tool=name[:200],
                status="pending",
                question=message(desk.app, "approval.question", session=None, agent=desk.agent)[
                    :1000
                ],
                summary=[str(kept.get("label") or name)],
                details={
                    **({"fields": kept["details"]} if kept.get("details") else {}),
                    "rule": asked.rule,
                    **({"why": rule_label} if rule_label else {}),
                },
                approvers=merged(asked.approvers),
                on_timeout="reject",
                expires_at=now + timedelta(hours=asked.wait_hours),
                call_encrypted=key.encrypt(json.dumps(call, ensure_ascii=False)),
                call_digest=digest,
                requester={
                    "ids": sorted(known),
                    "own": desk.own_ids,
                    "channel": desk.channel,
                    "waitHours": asked.wait_hours,
                },
                created_at=now,
            )
            s.add(row)
        log.info("call_approval_asked", extra={"approvalId": row_id, "tool": name})
        await self.record(row, "request", rule=asked.rule, channel=desk.channel)
        self.svc.channels.spawn(self.tell_managers(row_id))
        return row, True

    def card(self, row: m.WorkflowApproval) -> dict[str, Any]:
        """What the call does, whole, while it can still run.

        Returns:
            ``label`` and ``details`` as they were shown to the person; empty once it is over (what
            is kept in clear then is the queue's own copy).
        """
        text = self.svc.keyring.decrypt(row.call_encrypted or "")
        return dict(json.loads(text).get("card") or {}) if text else {}

    async def refreshed(self, ident: str) -> m.WorkflowApproval | None:
        """A request as it is now.

        Returns:
            It, or None when it is gone.
        """
        async with self.db.session() as s:
            return await s.get(m.WorkflowApproval, ident)

    async def record(self, row: m.WorkflowApproval, step: str, **said: Any) -> None:
        """Write what the person did with a request in the audit log, without the arguments.

        The person is a keyed hash there, as everywhere in the log. A failure is logged and never
        stops the call.

        Args:
            row: The request.
            step: ``request``, ``withdraw``, ``run`` or ``end``.
            said: What else to say.
        """
        who = subject_key(self.svc.keyring.hash_key, row.application_id, row.subject or "")[:16]
        try:
            await self.svc.store.audit.add(
                application_id=row.application_id,
                actor=f"subject:{who}",
                actor_kind="subject",
                role=None,
                action=f"call.approval.{step}",
                target=f"{row.workflow_name}/{row.tool}/{row.id}"[:300],
                before=None,
                after=said or None,
                ip="",
                correlation_id=(get_correlation_id() or "")[:64],
            )
        except Exception as e:
            log.warning("audit_not_written", extra={"error": type(e).__name__})

    # reading

    async def of_session(self, who: Who, session_id: str) -> list[m.WorkflowApproval]:
        """The requests of a person's conversation, oldest first.

        Returns:
            The requests.
        """
        a = m.WorkflowApproval
        async with self.db.read() as s:
            q = (
                sa
                .select(a)
                .where(
                    a.session_id == session_id,
                    a.application_id == who.application_id,
                    a.subject == who.subject,
                    a.kind == TOOL,
                )
                .order_by(a.created_at, a.id)
                .limit(200)
            )
            return list((await s.execute(q)).scalars().all())

    async def _mine(self, who: Who, session_id: str, ident: str) -> m.WorkflowApproval | None:
        async with self.db.session() as s:
            row = await s.get(m.WorkflowApproval, ident) if ident else None
        if (
            row is None
            or row.kind != TOOL
            or (row.application_id, row.subject, row.session_id)
            != (who.application_id, who.subject, session_id)
        ):
            return None
        return row

    # deciding

    def blocked(self, row: m.WorkflowApproval, by: Decider) -> Forbidden | None:
        """Why someone may not decide a request.

        Returns:
            The error, or None when they may.
        """
        if not meets((row.approvers or {}).get("all") or [row.approvers or {}], by):
            return Forbidden("You are not one of the approvers of this call.", code="not_approver")
        same = _same(row.requester or {}, by)
        if same:
            return Forbidden(
                "Nobody approves their own request: someone else has to.", code="own_request"
            )
        if same is None:
            return Forbidden(
                "Evokai cannot tell whether you are the person who asked, so you cannot decide "
                "this. Sign in with your own account, and have the application send the person's "
                "email with the session token (or decide through its own page).",
                code="requester_unknown",
            )
        return None

    async def decide(
        self,
        application_id: str,
        approval_id: str,
        *,
        approve: bool,
        comment: str | None,
        by: Decider,
    ) -> m.WorkflowApproval:
        """Approve or reject a request; the first decision counts.

        Returns:
            The decided request.

        Raises:
            NotFound: No such request.
            Conflict: It was decided, withdrawn or expired meanwhile.
        """
        now = self.now()
        a = m.WorkflowApproval
        async with self.db.session() as s:
            row = await s.get(a, approval_id)
        if row is None or row.application_id != application_id or row.kind != TOOL:
            raise NotFound("Unknown approval.", code="unknown_approval")
        if (error := self.blocked(row, by)) is not None:
            raise error
        hours = int((row.requester or {}).get("waitHours") or 24)
        async with self.db.session() as s:
            done = await s.execute(
                sa
                .update(a)
                .where(a.id == row.id, a.status == "pending", a.expires_at > now)
                .values(
                    status="approved" if approve else "rejected",
                    decided_by=by.name[:200],
                    decided_via=by.via,
                    decided_at=now,
                    decider=by.stored(),
                    comment=(comment or "").strip()[:2000] or None,
                    run_until=now + timedelta(hours=hours) if approve else None,
                    **({} if approve else {"call_encrypted": None}),
                )
            )
            won = int(getattr(done, "rowcount", 0) or 0) == 1
        if not won:
            raise Conflict("This approval was already decided, or expired.", code="decided")
        async with self.db.session() as s:
            row = await s.get(a, approval_id)
        assert row is not None  # ruff: ignore[assert] (just updated)
        log.info(
            "call_approval_decided",
            extra={"approvalId": row.id, "decision": row.status, "via": by.via},
        )
        self.svc.channels.spawn(self.tell_person(row.id))
        return row

    # running

    async def take(
        self, who: Who, session_id: str, ident: str
    ) -> Grant | m.WorkflowApproval | None:
        """Take an approved call to run it in a turn of the person who asked.

        Returns:
            The grant; the request itself when it cannot run (its state says why); None when it is
            not one of this conversation's requests.
        """
        row = await self._mine(who, session_id, ident)
        if row is None:
            return None
        now = self.now()
        text = self.svc.keyring.decrypt(row.call_encrypted or "")
        call = json.loads(text) if text else {}
        if state_of(row, now) != "approved" or call.get("id") != row.id:
            return row
        a = m.WorkflowApproval
        async with self.db.session() as s:
            done = await s.execute(
                sa
                .update(a)
                .where(
                    a.id == row.id,
                    a.status == "approved",
                    a.outcome.is_(None),
                    a.run_until > now,
                )
                .values(outcome="taken", ran_at=now)
            )
            if int(getattr(done, "rowcount", 0) or 0) != 1:
                row = await s.get(a, row.id, populate_existing=True)
                assert row is not None  # ruff: ignore[assert] (just read)
                return row
        return Grant(self, row, new_id(), str(call["tool"]), dict(call["args"]))

    async def mark(
        self, ident: str, outcome: str | None, before: str, *, ran: bool = False
    ) -> bool:
        """Move a taken call on, once.

        Returns:
            Whether it was where it should have been.
        """
        a = m.WorkflowApproval
        values: dict[str, Any] = {"outcome": outcome}
        if ran:
            values["ran_at"] = self.now()
        if outcome in OVER:
            values["call_encrypted"] = None
        async with self.db.session() as s:
            done = await s.execute(
                sa.update(a).where(a.id == ident, a.outcome == before).values(**values)
            )
            return int(getattr(done, "rowcount", 0) or 0) == 1

    async def withdraw(self, who: Who, session_id: str, ident: str) -> m.WorkflowApproval | None:
        """The person no longer wants the call: a request that has not run is over.

        Returns:
            The request as it is now, or None when it is not one of this conversation's.
        """
        row = await self._mine(who, session_id, ident)
        if row is None:
            return None
        a = m.WorkflowApproval
        async with self.db.session() as s:
            done = await s.execute(
                sa
                .update(a)
                .where(
                    a.id == row.id,
                    a.status.in_(("pending", "approved")),
                    a.outcome.is_(None),
                )
                .values(status="cancelled", call_encrypted=None)
            )
            now = await s.get(a, row.id, populate_existing=True)
        if int(getattr(done, "rowcount", 0) or 0) == 1:
            await self.record(row, "withdraw")
        return now

    # keeping things tidy

    async def sweep(self) -> int:
        """Expire what nobody decided or ran, give up lost calls, tell who was not told yet.

        Returns:
            How many requests were deleted because they are old.
        """
        now = self.now()
        a = m.WorkflowApproval
        async with self.db.session() as s:
            await s.execute(
                sa
                .update(a)
                .where(a.kind == TOOL, a.status == "pending", a.expires_at <= now)
                .values(
                    status="rejected",
                    decided_via="timeout",
                    decided_by="timeout",
                    decided_at=now,
                    call_encrypted=None,
                )
            )
            await s.execute(
                sa
                .update(a)
                .where(
                    a.kind == TOOL,
                    a.status == "approved",
                    a.outcome.is_(None),
                    a.run_until <= now,
                )
                .values(outcome="expired", call_encrypted=None)
            )
            # Taken by a turn that stopped before the call went out: it may still be run.
            await s.execute(
                sa
                .update(a)
                .where(a.kind == TOOL, a.outcome == "taken", a.ran_at < now - LOST)
                .values(outcome=None)
            )
            await s.execute(
                sa
                .update(a)
                .where(a.kind == TOOL, a.outcome == "running", a.ran_at < now - LOST)
                .values(outcome="unknown", call_encrypted=None)
            )
            gone = await s.execute(
                sa.delete(a).where(
                    a.kind == TOOL, a.status != "pending", a.created_at < now - KEEP - 2 * LOST
                )
            )
            untold = (
                await s.execute(
                    sa.select(a.id, a.status).where(
                        a.kind == TOOL,
                        sa.or_(
                            sa.and_(a.status == "pending", a.asked_at.is_(None)),
                            sa.and_(a.status.in_(("approved", "rejected")), a.told_at.is_(None)),
                        ),
                    )
                )
            ).all()
        for ident, status in untold:
            await (self.tell_managers if status == "pending" else self.tell_person)(ident)
        return int(getattr(gone, "rowcount", 0) or 0)

    # telling

    async def _once(self, ident: str, column: str) -> m.WorkflowApproval | None:
        """The request, for the one instance that tells about it.

        Returns:
            It, or None when another one did.
        """
        a = m.WorkflowApproval
        c = getattr(a, column)
        async with self.db.session() as s:
            done = await s.execute(
                sa.update(a).where(a.id == ident, c.is_(None)).values({column: self.now()})
            )
            if int(getattr(done, "rowcount", 0) or 0) != 1:
                return None
            return await s.get(a, ident, populate_existing=True)

    async def _tell(self, ident: str, column: str, send: Callable[[Any], Awaitable[None]]) -> None:
        row = await self._once(ident, column)
        if row is None:
            return
        try:
            await send(row)
        except Exception as e:  # tried again by the next sweep
            log.warning(
                "call_approval_not_told", extra={"approvalId": ident, "error": type(e).__name__}
            )
            async with self.db.session() as s:
                a = m.WorkflowApproval
                await s.execute(sa.update(a).where(a.id == ident).values({column: None}))

    async def tell_managers(self, ident: str) -> None:
        """Post the request where the application's Slack and Teams channels take approvals."""
        await self._tell(ident, "asked_at", self.svc.channels.approvals.ask)

    async def tell_person(self, ident: str) -> None:
        """Tell the person the decision, when they asked on Slack or Teams."""
        await self._tell(ident, "told_at", self.svc.channels.approvals.tell)

    # the workflows' side

    def digest(self, *call: Any) -> str:
        """What tells a call, with its arguments, from every other.

        Returns:
            Hex digest, keyed.
        """
        key = self.svc.keyring
        text = json.dumps(call, ensure_ascii=False, sort_keys=True, default=str)
        return key.mac(f"evokai-call-approval:{text}", key=key.hash_key)

    def approver_problem(
        self, needed: list[dict[str, Any]], row: Any, run: Any, step: str, digest: str
    ) -> str | None:
        """Why a workflow's approval does not stand for a manager's.

        Args:
            needed: The approvers of each rule that sends the call to a manager.
            row: The approval step's decision, if the step has one.
            run: The run, whose person or starter never approves it.
            step: The tool step.
            digest: The call it is about to make (``digest``): the one that was approved, or none.

        Returns:
            The reason, or None when it does.
        """
        if row is None or row.status != "approved" or row.decided_via in {None, "timeout"}:
            return "it needs an approval step decided by a person"
        if not row.decider or not meets(needed, Decider.read(row.decider)):
            return "whoever approved it is not one of the approvers of the rule"
        by, asked = Decider.read(row.decider), run.requester or {}
        if not by.ids:
            return (
                "nobody can tell who approved it: they sign in to the console with their own "
                "account, or the application says who they are (by.subject)"
            )
        if not asked.get("nobody"):
            same = _same(asked, by)
            if same:
                return "whoever approved it is the person who asked for it"
            if same is None:
                return (
                    "nobody can tell whether whoever approved it is the person who asked for it: "
                    "start the run with their subject and email"
                )
        known = next((c for c in row.calls or [] if c.get("step") == step), None)
        if known is None or not known.get("digest"):
            return (
                "not all its arguments were known when it was approved: put the approval step "
                "after the steps they come from"
            )
        if known["digest"] != digest:
            return "its arguments are not the ones that were approved"
        return None


def _same(asked: dict[str, Any], by: Decider) -> bool | None:
    """Whether whoever decides is the person who asked (``same_person``).

    Returns:
        True or False; None when nobody can tell.
    """
    same = same_person(asked.get("ids") or [], by.ids)
    if same is None and by.via == "api" and asked.get("own"):
        # Both are the application's own ids, and they differ.
        return None if not any(x.startswith("i:") for x in by.ids) else False
    return same


def note(rows: list[m.WorkflowApproval], now: datetime | None = None) -> str:
    """What the agent should know about the conversation's requests.

    Returns:
        A note for its prompt (the states of the latest ones); empty without any.
    """
    if not rows:
        return ""
    says = {
        "pending": "waits for a manager, not run",
        "approved": "approved, not run yet: the person runs it from the chat",
        "rejected": "rejected by the manager, not run",
        "expired": "expired, not run",
        "withdrawn": "withdrawn by the person, not run",
        "running": "running now",
        "done": "approved and run",
        "failed": "approved and run, it ended with an error",
        "unknown": "approved, but it was cut off: nobody knows whether it ran",
    }
    lines = [f"- {x.tool}: {says[state_of(x, now)]}" for x in rows[-5:]]
    return (
        "Calls of this conversation that needed a manager's approval, oldest first (the state is "
        "current, whatever was said before):\n" + "\n".join(lines)
    )


def exact(history: list[ModelMessage], calls: list[dict[str, Any]]) -> list[ModelMessage]:
    """A rebuilt history whose waiting calls are the tool and the arguments that were confirmed.

    The stored conversation may hold them masked (``pii.history``), and a history the client sent
    may name another tool: what runs is what was shown and confirmed.

    Args:
        history: The messages, ending on the answer whose calls waited.
        calls: The calls (``toolUseId``, ``name`` and ``input``).

    Returns:
        The history.
    """
    inputs = {c["toolUseId"]: c for c in calls}
    out: list[ModelMessage] = []
    for msg in history:
        if isinstance(msg, ModelResponse) and any(
            isinstance(p, ToolCallPart) and p.tool_call_id in inputs for p in msg.parts
        ):
            parts = [
                replace(
                    p,
                    args=inputs[p.tool_call_id]["input"],
                    tool_name=inputs[p.tool_call_id].get("name") or p.tool_name,
                )
                if isinstance(p, ToolCallPart) and p.tool_call_id in inputs
                else p
                for p in msg.parts
            ]
            out.append(replace(msg, parts=parts))
        else:
            out.append(msg)
    return out


async def gate(
    st: Any, name: str, args: dict[str, Any], call_id: str, asked: AskMatch | None
) -> str | None:
    """Whether a call the person confirmed may run now, or waits for a manager.

    Args:
        st: The run's state (``RunState``).
        name: The tool.
        args: The arguments the tool would receive.
        call_id: The call.
        asked: The rule that is about it.

    Returns:
        None to run it, else what the agent reads.
    """
    desk: Desk | None = st.approvals
    grant = desk.grant if desk is not None else None
    if grant is not None and grant.call_id == call_id:
        stale = asked is not None and asked.manager and not meets(asked.approvers, grant.decider)
        if stale or grant.tool != name or grant.args != args:
            return CHANGED
        return None if await grant.start() else TAKEN
    if asked is None or not asked.manager:
        return None
    return ELSEWHERE if desk is None else await desk.ask(name, args, asked)


def check_decider(subject: str | None) -> str:
    """The application's id of whoever decides through the API.

    Returns:
        It.

    Raises:
        BadRequest: It is missing (``decider_subject``).
    """
    if not subject or not subject.strip():
        raise BadRequest(
            "Say who decides: by.subject is the application's own id of the person, so that nobody "
            "approves their own request.",
            code="decider_subject",
        )
    return subject.strip()
