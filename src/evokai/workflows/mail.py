"""Mail triggers: a new message in a mailbox starts a run.

A trigger names an MCP server that is a mailbox connector (``imap``, ``microsoft_mail``) and one of
the folders it shares. The poller asks the connector for what is new since the position kept in
``evokai_mail_watches``, and starts one run per message. What keeps it exact:

- **from now on**: the first poll only notes where the folder is, so old mail starts nothing;
- **once**: a message is known by its Message-ID (the provider's id when it has none). The run's
  ``trigger_key`` is unique, and the message is also remembered as seen for longer than runs are
  kept, so one that a person moves away and back, or a mailbox read again, starts nothing;
- **none lost**: the position moves on only after every message before it has its run. A process
  that stops half way reads the same page again, and the messages already seen start nothing;
- **one reader**: an instance takes a folder's lock before reading it (``shared``), and without
  shared state the two rules above still hold;
- **a mailbox that is down** is tried again, each time a little later, and says so in the console;
- **no loops**: the mailbox's own mail, Evokai's, automatic answers and delivery reports never
  start a run; lists, bulk mail and no-reply senders only with ``include_automatic``;
- **no floods**: over ``max_per_hour`` the messages wait their turn in the mailbox.

Logs carry counts and reasons, never an address, a subject or a text.
"""

from __future__ import annotations

import asyncio
import hashlib
import imaplib
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx

from evokai.channels.mapping import ChannelUser, Mapper
from evokai.connectors.mailbox import Batch, Incoming, MailboxConnector, digest
from evokai.core.errors import AppError, ConfigError
from evokai.db import models as m
from evokai.grants import grants_of
from evokai.mailbox.message import Inbound, automatic_reason

if TYPE_CHECKING:
    from evokai.workflows.definitions import Trigger, WorkflowDef
    from evokai.workflows.engine import WorkflowService

log = logging.getLogger("evokai.workflows.mail")

EVERY = 5.0
"""Seconds between two looks at which folders are due."""
PAGE = 20
TOGETHER = 5
"""Mailboxes read at the same time."""
EACH = 2
"""Mailboxes of one application read at the same time."""
LOCK_SECONDS = 300
POLL_SECONDS = 270
"""The longest one reading may take: less than its lock lasts."""
MAX_BACKOFF = 900
HELD_FOR = timedelta(minutes=5)
ALWAYS_SKIPPED = frozenset({"own", "auto_submitted", "autoreply", "report", "bounce"})
"""Mail no trigger lets in: an answer to it could come back for ever."""


class Unhealthy(Exception):
    """A folder that cannot be read now."""

    def __init__(self, code: str, text: str) -> None:
        """Say why.

        Args:
            code: ``grant``, ``config``, ``login``, ``folder``, ``network`` or ``other``.
            text: The technical reason, without anything of a message.
        """
        super().__init__(text)
        self.code = code
        self.text = text[:300]


def diagnose(e: Exception) -> Unhealthy:
    """What a failed poll means for whoever has to fix it.

    Returns:
        The reason.
    """
    if isinstance(e, Unhealthy):
        return e
    name = type(e).__name__
    text = str(getattr(e, "message", None) or e)[:250]
    if isinstance(e, AppError) and isinstance(e.__cause__, OSError):
        return Unhealthy("network", text)  # the name of the server did not resolve
    if isinstance(e, ConfigError):
        return Unhealthy("config", text)
    if isinstance(e, (PermissionError, imaplib.IMAP4.error)) and not isinstance(
        e, imaplib.IMAP4.abort
    ):
        return Unhealthy("login", text if isinstance(e, PermissionError) else "login refused")
    if isinstance(e, LookupError):
        return Unhealthy("folder", text)
    if isinstance(e, (OSError, TimeoutError, httpx.HTTPError, imaplib.IMAP4.abort)):
        return Unhealthy("network", f"no answer ({name})")
    if isinstance(e, AppError):
        return Unhealthy("config", text)
    return Unhealthy("other", text if isinstance(e, ValueError) else name)


def payload(m_: Inbound, incoming: Incoming, mailbox: str, folder: str) -> dict[str, Any]:
    """What a run knows of the message that started it.

    Returns:
        The trigger's payload, also the run's input when the trigger has no ``input``.
    """
    others = [a for a in m_.reply_to if a != m_.sender]
    return {
        "ref": incoming.ref,
        "id": incoming.id[:998],
        "from": m_.sender,
        "fromName": m_.sender_name[:200],
        "replyTo": others[0] if others else None,
        "verified": incoming.verified,
        "to": m_.to[:50],
        "subject": m_.subject,
        "date": m_.date,
        "text": m_.text,
        "truncated": m_.truncated,
        "attachments": [name[:200] for name, _, _ in m_.attachments[:50]],
        "mailbox": mailbox,
        "folder": folder,
    }


class MailTriggers:
    """Watches the mailbox folders the active workflows name."""

    def __init__(self, workflows: WorkflowService) -> None:
        """Wire the poller.

        Args:
            workflows: The workflow service.
        """
        self.workflows = workflows
        self.svc = workflows.svc
        self.repo = workflows.svc.store.mail
        self.mapper = Mapper(self.svc.http, self.svc.keyring.hash_key)
        self._reading: dict[str, asyncio.Task[int]] = {}
        """The folders being read, by watch."""
        self._gate = asyncio.Semaphore(TOGETHER)
        self._gates: dict[str, asyncio.Semaphore] = {}
        """The same for each application, so that one never takes every place."""

    async def run(self) -> None:
        """Poll for ever."""
        try:
            while True:
                try:
                    await self.look()
                except Exception as e:
                    log.warning("mail_triggers_failed", extra={"error": type(e).__name__})
                await asyncio.sleep(EVERY)
        finally:
            for task in self._reading.values():
                task.cancel()

    async def tick(self, now: datetime | None = None) -> int:
        """Read the folders that are due, and wait for them.

        Returns:
            How many runs were started.
        """
        return sum(await asyncio.gather(*await self.look(now)))

    async def look(self, now: datetime | None = None) -> list[asyncio.Task[int]]:
        """Start to read the folders that are due, each on its own: none waits for a slow one.

        Returns:
            The readings started.
        """
        now = now or self.workflows.now()
        wanted: set[str] = set()
        due: list[tuple[m.WorkflowRecord, WorkflowDef, Trigger, m.MailWatch]] = []
        servers: dict[str, dict[str, str]] = {}
        known = await self.repo.watches()
        for rec in await self.workflows.repo.active_all():
            try:
                defn = self.workflows.definition(rec)
            except ValueError:
                continue
            if not defn.enabled:
                continue  # its watches are forgotten: turned on again, it starts from then
            for trig in defn.triggers:
                if trig.kind != "mail":
                    continue
                app_id = rec.application_id
                if app_id not in servers:
                    rows = await self.svc.store.mcp_servers.all(app_id)
                    servers[app_id] = {s.name: s.id for s in rows}
                server_id = servers[app_id].get(trig.server or "")
                if server_id is None:
                    continue
                watch = await self.repo.ensure(
                    app_id, rec.workflow_id, server_id, trig.folder or ""
                )
                wanted.add(watch.id)
                if _aware(watch.next_at) is None or (_aware(watch.next_at) or now) <= now:
                    due.append((rec, defn, trig, watch))
        await self.repo.forget([w.id for w in known if w.id not in wanted])
        started = []
        for item in due:
            watch_id = item[3].id
            if watch_id in self._reading:
                continue
            task = asyncio.create_task(self._one(*item, now))
            self._reading[watch_id] = task
            task.add_done_callback(lambda _, at=watch_id: self._reading.pop(at, None))
            started.append(task)
        return started

    async def _one(
        self,
        rec: m.WorkflowRecord,
        defn: WorkflowDef,
        trig: Trigger,
        watch: m.MailWatch,
        now: datetime,
    ) -> int:
        """Read one folder when there is a place for it.

        Returns:
            How many runs were started.
        """
        own = self._gates.setdefault(rec.application_id, asyncio.Semaphore(EACH))
        try:
            async with own, self._gate:
                return await self._locked(rec, defn, trig, watch, now)
        except Exception as e:
            log.warning("mail_triggers_failed", extra={"error": type(e).__name__})
            return 0

    async def _locked(
        self,
        rec: m.WorkflowRecord,
        defn: WorkflowDef,
        trig: Trigger,
        watch: m.MailWatch,
        now: datetime,
    ) -> int:
        """Read one folder, if no other instance is reading it.

        Returns:
            How many runs were started.
        """
        lock = f"workflow:mail:{watch.id}"
        if not await self.svc.shared.set_once(lock, self.workflows.owner, LOCK_SECONDS):
            return 0
        try:
            fresh = await self.repo.watch(watch.id)
            if fresh is None or ((at := _aware(fresh.next_at)) is not None and at > now):
                return 0
            return await asyncio.wait_for(self._poll(rec, defn, trig, fresh, now), POLL_SECONDS)
        except Exception as e:
            await self._failed(watch.id, trig, diagnose(e), now)
            return 0
        finally:
            await self.svc.shared.delete(lock)

    async def _failed(self, watch_id: str, trig: Trigger, why: Unhealthy, now: datetime) -> None:
        watch = await self.repo.watch(watch_id)
        if watch is None:
            return
        failures = (watch.failures or 0) + 1
        wait = min(MAX_BACKOFF, trig.poll_seconds * 2 ** min(failures, 6))
        await self.repo.update(
            watch_id,
            status="error",
            error_code=why.code,
            last_error=why.text,
            failures=failures,
            failing_since=watch.failing_since or now,
            next_at=now + timedelta(seconds=wait),
        )
        log.warning(
            "mail_trigger_failed",
            extra={"watchId": watch_id, "code": why.code, "failures": failures},
        )

    async def connector(self, app: m.Application, trig: Trigger) -> MailboxConnector:
        """The mailbox a trigger watches, when it still may.

        Returns:
            The connector.

        Raises:
            Unhealthy: Not granted, not a mailbox any more, or a folder it no longer shares.
        """
        grants = await grants_of(self.svc.store, app)
        if not grants.workflow():
            raise Unhealthy("grant", "workflows are not granted to this application")
        rows = await self.svc.store.mcp_servers.all(app.id)
        server = next((s for s in rows if s.name == trig.server), None)
        if server is None or not grants.mcp(server.name):
            raise Unhealthy("grant", f"MCP server {trig.server} is unknown or not granted")
        source, _ = self.svc.mcp.client_for(server, None)
        if not isinstance(source, MailboxConnector):
            raise Unhealthy("config", f"MCP server {trig.server} is not a mailbox")
        if trig.folder not in source.mail.folders:
            raise Unhealthy("folder", f"{trig.server} does not share the folder {trig.folder}")
        return source

    async def _poll(
        self,
        rec: m.WorkflowRecord,
        defn: WorkflowDef,
        trig: Trigger,
        watch: m.MailWatch,
        now: datetime,
    ) -> int:
        app = await self.svc.store.applications.get(rec.application_id)
        if app is None or app.status != "active":
            return 0
        source = await self.connector(app, trig)
        folder = trig.folder or ""
        fingerprint = hashlib.sha256(f"{source.identity}\n{folder}".encode()).hexdigest()
        state = dict(watch.state or {}) if watch.fingerprint == fingerprint else {}
        batch = await source.poll(folder, state, PAGE)
        room = trig.max_per_hour - await self.workflows.repo.started_since(
            app.id, defn.name, "mail", now - timedelta(hours=1)
        )
        started, held, skipped = await self._deal(app, rec, defn, trig, source, batch, room)
        await self._keep(watch, trig, batch, fingerprint, started, held, skipped, now)
        if started or skipped:
            log.info(
                "mail_trigger_read",
                extra={
                    "watchId": watch.id,
                    "workflow": defn.name,
                    "started": started,
                    "skipped": sum(skipped.values()),
                    "held": held,
                },
            )
        return started

    async def _deal(
        self,
        app: m.Application,
        rec: m.WorkflowRecord,
        defn: WorkflowDef,
        trig: Trigger,
        source: MailboxConnector,
        batch: Batch,
        room: int,
    ) -> tuple[int, bool, dict[str, int]]:
        """Start the runs of a page of messages.

        Returns:
            How many started, whether some must wait, and how many were skipped by reason.
        """
        ledger = self.repo.ledger(app.id)
        started = 0
        skipped: dict[str, int] = {}
        for incoming in batch.messages:
            msg = incoming.message
            reason = "unreadable" if msg is None else automatic_reason(msg, source.own)
            if reason and trig.include_automatic and reason not in {*ALWAYS_SKIPPED, "unreadable"}:
                reason = None
            if msg is None or reason is not None:
                skipped[reason or "unreadable"] = skipped.get(reason or "unreadable", 0) + 1
                continue
            seen = digest("seen", rec.workflow_id, incoming.id)
            if await ledger.get(seen) is not None:
                continue
            if started >= room:
                return started, True, skipped
            _, created = await self._start(app, defn, trig, source, incoming, msg)
            await ledger.claim(seen, "seen")
            started += int(created)
        return started, False, skipped

    async def _start(
        self,
        app: m.Application,
        defn: WorkflowDef,
        trig: Trigger,
        source: MailboxConnector,
        incoming: Incoming,
        msg: Inbound,
    ) -> tuple[m.WorkflowRun, bool]:
        data = payload(msg, incoming, source.mail.own_address() or "", trig.folder or "")
        return await self.workflows._fire(
            app,
            defn,
            trig,
            data,
            kind="mail",
            key=f"mail:{digest(incoming.id)}",
            default_input=data,
            # The text is in the run's input; twice would be twice to protect.
            context={k: v for k, v in data.items() if k != "text"},
            subject=self.mapper.hashed(app.id, ChannelUser("email", msg.sender)),
            sender=msg.sender,
        )

    async def _keep(
        self,
        watch: m.MailWatch,
        trig: Trigger,
        batch: Batch,
        fingerprint: str,
        started: int,
        held: bool,
        skipped: dict[str, int],
        now: datetime,
    ) -> None:
        values: dict[str, Any] = {
            "status": "held" if held else "ok",
            "error_code": None,
            "last_error": None,
            "failures": 0,
            "failing_since": None,
            "checked_at": now,
            "started": (watch.started or 0) + started,
        }
        if batch.messages:
            values["last_message_at"] = now
        if batch.notice == "restarted":
            values.update(notice=batch.notice, notice_at=now)
        if held:
            # The position stays: the messages that wait are read again.
            values["next_at"] = now + HELD_FOR
        else:
            total = dict(watch.skipped or {})
            for reason, n in skipped.items():
                total[reason] = int(total.get(reason) or 0) + n
            values.update(
                state=batch.state,
                fingerprint=fingerprint,
                skipped=total,
                next_at=now if batch.more else now + timedelta(seconds=trig.poll_seconds),
            )
        await self.repo.update(watch.id, **values)


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def watch_view(watch: m.MailWatch) -> dict[str, Any]:
    """How a watched folder is, for the console.

    Returns:
        status, errorCode, error, failingSince, checkedAt, lastMessageAt, nextAt, started,
        skipped, notice, noticeAt, since.
    """

    def iso(value: datetime | None) -> str | None:
        at = _aware(value)
        return at.isoformat() if at else None

    return {
        "status": watch.status,
        "errorCode": watch.error_code,
        "error": watch.last_error,
        "failingSince": iso(watch.failing_since),
        "checkedAt": iso(watch.checked_at),
        "lastMessageAt": iso(watch.last_message_at),
        "nextAt": iso(watch.next_at),
        "started": watch.started or 0,
        "skipped": watch.skipped or {},
        "notice": watch.notice,
        "noticeAt": iso(watch.notice_at),
        "since": iso(watch.created_at),
    }
