"""Security alerts: a message when an application's security events reach a threshold.

```
events ──▶ rule: which, how many, in how long ──▶ alert ──▶ webhook, Slack, Teams
```

- An application (or a gateway) writes up to 20 rules: the controls, the least severity, whether
  only what was stopped counts, how many events in how many minutes, and the quiet period after a
  message. None by default: nothing is sent.
- A burst is one message. During the quiet period nothing is sent; what happened meanwhile is in
  the next message, if it reached the threshold too.
- Every copy of the service looks; one of them writes the alert (unique by rule and number), and
  one at a time delivers it. A delivery that fails is tried again for about a day. A copy that
  stops between sending and writing it down sends twice: receivers know a message by its ``id``.
- An alert has counts, controls and times. Never a subject, a snippet, a tool, a value or an
  address of anybody: whoever receives it opens the console to read more.

Webhooks are signed and addressed like the cost alerts (``evokai.costs.alerts``): https only, on a
domain of ``EVOKAI_ALERT_WEBHOOK_ALLOW``, at a public address. On Slack and Teams the message goes
where the channel's configuration says (``alerts``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import IntegrityError

from evokai.core.errors import AppError
from evokai.core.util import new_id, utcnow
from evokai.costs import alerts as webhook
from evokai.db import models as m
from evokai.db.kinds import applications_only, gateways_only
from evokai.guard.config import CONTROL_IDS
from evokai.i18n import message

if TYPE_CHECKING:
    from evokai.services import Services

log = logging.getLogger("evokai.alerts")

EVERY = 20.0
"""Seconds between two looks while some application has rules."""
IDLE = 300.0
"""Seconds between two looks for applications with rules while none has."""
LAG = timedelta(seconds=10)
"""Events newer than this are left for the next look: they may still be being written."""
LEASE = timedelta(seconds=90)
AT_ONCE = 8
"""Alerts sent at the same time."""
SEND_SECONDS = 20.0
"""What one alert may take, from the connection to the end of the answer."""
RETRIES = (1, 5, 15, 60, 180, 360, 720)
"""Minutes to wait after each failed delivery; after the last one it is given up."""
KEEP = timedelta(days=90)
MAX_EVENTS = 20_000
SEVERITIES = ("low", "medium", "high")
RULES_CONTROL = "tools.rules"
GROUPS = frozenset(c.split(".", 1)[0] + "." for c in CONTROL_IDS if "." in c)
WEBHOOK = "webhook"
EVENT = "security_alert"


class AlertRule(BaseModel):
    """When security events become a message."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")
    """Stays the same when the rule is edited: its quiet period follows it."""
    name: str = Field(min_length=1, max_length=80)
    """In the message: what this alert is about."""
    enabled: bool = True
    controls: list[str] = Field(default_factory=list, max_length=60)
    """Control ids, or a group (``tools.``); empty: every one."""
    severity: Literal["low", "medium", "high"] = "medium"
    """The least severity that counts."""
    stopped_only: bool = False
    """Count only what was stopped or changed, not what was only recorded."""
    threshold: int = Field(default=1, ge=1, le=10_000)
    window_minutes: int = Field(default=10, ge=1, le=1_440)
    quiet_minutes: int = Field(default=60, ge=5, le=10_080)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("a rule needs a name")
        return v

    @field_validator("controls")
    @classmethod
    def _controls(cls, v: list[str]) -> list[str]:
        known = CONTROL_IDS | GROUPS | {RULES_CONTROL}
        if bad := [c for c in v if c not in known]:
            raise ValueError(f"unknown security controls: {bad}")
        return list(dict.fromkeys(v))


class AlertSettings(BaseModel):
    """What an application is told about, and where."""

    model_config = ConfigDict(extra="forbid")
    rules: list[AlertRule] = Field(default_factory=list, max_length=20)
    webhook: str | None = Field(default=None, max_length=500)

    @field_validator("rules")
    @classmethod
    def _unique(cls, v: list[AlertRule]) -> list[AlertRule]:
        if len({r.id for r in v}) < len(v):
            raise ValueError("two rules have the same id")
        return v

    @classmethod
    def of(cls, app: m.Application) -> AlertSettings:
        """The settings of an application.

        Returns:
            Them; without rules when it has none.
        """
        raw = dict(app.security_alerts or {})
        raw.pop("secret_encrypted", None)
        return cls.model_validate(raw)


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def reached(times: list[datetime], threshold: int, window: timedelta) -> int | None:
    """Where the first group of ``threshold`` events within the window starts.

    Args:
        times: When each event was recorded, ascending.
        threshold: How many.
        window: In how long.

    Returns:
        The index of its first event, or None.
    """
    for i in range(len(times) - threshold + 1):
        if times[i + threshold - 1] - times[i] <= window:
            return i
    return None


class SecurityAlerts:
    """Looks at the events, writes the alerts, delivers them."""

    def __init__(self, svc: Services) -> None:
        """Bind to the process services."""
        self.svc = svc
        self._awake = asyncio.Event()

    def wake(self) -> None:
        """Look now (the rules changed)."""
        self._awake.set()

    async def run(self) -> None:
        """Look for as long as the service runs."""
        while True:
            busy = True
            try:
                busy = await self.tick()
            except Exception as e:
                log.warning("security_alerts_failed", extra={"error": type(e).__name__})
            try:
                await asyncio.wait_for(self._awake.wait(), EVERY if busy else IDLE)
            except TimeoutError:
                continue
            finally:
                self._awake.clear()

    async def tick(self, now: datetime | None = None) -> bool:
        """One look: new alerts of every application, then the deliveries that are due.

        Returns:
            Whether there is anything to look at again soon.
        """
        now = now or utcnow()
        async with self.svc.db.read() as s:
            told = sa.select(m.Application).where(m.Application.security_alerts.is_not(None))
            apps = [
                *(await s.execute(applications_only(told))).scalars(),
                *(await s.execute(gateways_only(told))).scalars(),
            ]
        for app in apps:
            try:
                rules = AlertSettings.of(app).rules
                for rule in rules:
                    if rule.enabled:
                        await self.evaluate(app, rule, now)
            except Exception as e:  # one application's trouble is not the others'
                log.warning(
                    "security_alert_not_evaluated",
                    extra={"applicationId": app.id, "error": type(e).__name__},
                )
        waiting = await self.deliver_due(now)
        return bool(apps) or waiting

    # what happened

    @staticmethod
    def _matching(app: m.Application, rule: AlertRule, start: datetime, end: datetime) -> list[Any]:
        e = m.SecurityEvent
        where: list[Any] = [
            e.application_id == app.id,
            # The index is on created_at; an event is written at the end of its turn.
            e.created_at >= start - timedelta(days=1),
            e.stored_at > start,
            e.stored_at <= end,
            e.severity.in_(SEVERITIES[SEVERITIES.index(rule.severity) :]),
        ]
        if rule.stopped_only:
            where.append(e.action != "logged")
        if rule.controls:
            where.append(
                sa.or_(
                    *(
                        e.control.startswith(c, autoescape=True)
                        if c.endswith(".")
                        else e.control == c
                        for c in rule.controls
                    )
                )
            )
        return where

    async def evaluate(
        self, app: m.Application, rule: AlertRule, now: datetime
    ) -> m.SecurityAlert | None:
        """Write the alert of a rule whose threshold is reached.

        Returns:
            The alert, or None: not reached, in the quiet period, or another copy wrote it.
        """
        a, e = m.SecurityAlert, m.SecurityEvent
        upto = now - LAG
        window, quiet = (
            timedelta(minutes=rule.window_minutes),
            timedelta(minutes=rule.quiet_minutes),
        )
        async with self.svc.db.read() as s:
            q = (
                sa
                .select(a)
                .where(a.application_id == app.id, a.rule_id == rule.id)
                .order_by(a.number.desc())
                .limit(1)
            )
            last = (await s.execute(q)).scalars().first()
            start = upto - window
            if last is not None:
                if now < _aware(last.created_at) + quiet:
                    return None
                start = max(_aware(last.until), upto - max(window, quiet))
            q = (
                sa
                .select(e.stored_at)
                .where(*self._matching(app, rule, start, upto))
                .order_by(e.stored_at)
                .limit(MAX_EVENTS)
            )
            times = [_aware(t) for t in (await s.execute(q)).scalars().all() if t]
            first = reached(times, rule.threshold, window)
            if first is None:
                return None
            since = times[first]
            counts = (
                await s.execute(
                    sa
                    .select(
                        e.control,
                        sa.func.count(),
                        sa.func.sum(sa.case((e.action != "logged", 1), else_=0)),
                        sa.func.max(e.stored_at),
                    )
                    .where(*self._matching(app, rule, start, upto), e.stored_at >= since)
                    .group_by(e.control)
                )
            ).all()
        row = a(
            id=new_id(),
            application_id=app.id,
            rule_id=rule.id,
            number=(last.number if last else 0) + 1,
            name=rule.name,
            count=sum(n for _, n, _, _ in counts),
            stopped=int(sum(x or 0 for _, _, x, _ in counts)),
            controls={c: n for c, n, _, _ in sorted(counts, key=lambda x: (-x[1], x[0]))},
            first_at=since,
            last_at=max(_aware(t) for *_, t in counts if t),
            until=upto,
            created_at=now,
        )
        places = await self.destinations(app)
        try:
            async with self.svc.db.session() as s:
                s.add(row)
                await s.flush()
                for p in places:
                    s.add(
                        m.SecurityAlertDelivery(
                            id=new_id(),
                            application_id=app.id,
                            alert_id=row.id,
                            kind=p["kind"],
                            place=p["name"],
                            state="pending",
                            next_at=now,
                            created_at=now,
                        )
                    )
        except IntegrityError:
            return None
        log.warning(
            "security_alert",
            extra={"applicationId": app.id, "alertRule": rule.id, "count": row.count},
        )
        return row

    # where it goes

    async def destinations(self, app: m.Application) -> list[dict[str, str]]:
        """Where the application's alerts go now.

        Returns:
            kind (``webhook``, ``slack``, ``teams``) and name (the channel's) of each.
        """
        out = [{"kind": WEBHOOK, "name": ""}] if AlertSettings.of(app).webhook else []
        channels = self.svc.channels
        if channels is None:
            return out
        return out + [
            {"kind": rec.kind, "name": rec.name}
            for rec, cfg in await channels.approvals.configs(app.id)
            if cfg.alerts
        ]

    async def deliver_due(self, now: datetime) -> bool:
        """Send what is due, each by one copy.

        Returns:
            Whether some deliveries still wait.
        """
        d = m.SecurityAlertDelivery
        async with self.svc.db.read() as s:
            q = (
                sa
                .select(d.id, d.next_at, d.lease_until)
                .where(d.state == "pending")
                .order_by(d.next_at)
                .limit(100)
            )
            rows = (await s.execute(q)).all()
        due = [
            i
            for i, at, lease in rows
            if _aware(at) <= now and (lease is None or _aware(lease) <= now)
        ]
        # One slow or broken address keeps nobody else's alerts waiting.
        places = asyncio.Semaphore(AT_ONCE)

        async def one(ident: str) -> None:
            async with places:
                try:
                    await self._deliver(ident, now)
                except Exception as e:
                    log.warning("security_alert_failed", extra={"error": type(e).__name__})

        await asyncio.gather(*(one(ident) for ident in due))
        return bool(rows)

    async def _deliver(self, ident: str, now: datetime) -> None:
        d = m.SecurityAlertDelivery
        async with self.svc.db.session() as s:
            q = (
                sa
                .update(d)
                .where(
                    d.id == ident,
                    d.state == "pending",
                    sa.or_(d.lease_until.is_(None), d.lease_until <= now),
                )
                .values(lease_until=now + LEASE, attempts=d.attempts + 1)
            )
            if not (await s.execute(q)).rowcount:  # ty: ignore[missing-attribute]
                return  # another copy has it
            row = await s.get(d, ident)
            alert = await s.get(m.SecurityAlert, row.alert_id) if row is not None else None
            app = await s.get(m.Application, alert.application_id) if alert is not None else None
        if row is None or alert is None or app is None:
            return
        result: dict[str, Any]
        try:
            async with asyncio.timeout(SEND_SECONDS):
                result = await self.send(app, row.kind, row.place, self.payload(app, alert), alert)
        except Exception as e:
            result = {"ok": False, "status": type(e).__name__, "final": False}
        values: dict[str, Any] = {"lease_until": None, "last_status": result["status"][:120]}
        if result["ok"]:
            values |= {"state": "sent", "sent_at": now}
        elif result["final"] or row.attempts > len(RETRIES):
            values["state"] = "failed"
        else:
            values["next_at"] = now + timedelta(minutes=RETRIES[row.attempts - 1])
        async with self.svc.db.session() as s:
            await s.execute(sa.update(d).where(d.id == ident).values(**values))
        if not result["ok"]:
            log.warning(
                "security_alert_not_delivered",
                extra={
                    "applicationId": app.id,
                    "destination": row.kind,
                    "status": values["last_status"],
                    "attempt": row.attempts,
                    "givenUp": values.get("state") == "failed",
                },
            )

    @staticmethod
    def payload(app: m.Application, alert: m.SecurityAlert) -> dict[str, Any]:
        """The body of the webhook: counts, controls and times.

        Returns:
            JSON.
        """
        return {
            "type": "evokai.security_alert",
            "id": alert.id,
            "application": app.slug,
            "rule": alert.name,
            "count": alert.count,
            "stopped": alert.stopped,
            "controls": alert.controls,
            "firstAt": _aware(alert.first_at).isoformat(),
            "lastAt": _aware(alert.last_at).isoformat(),
        }

    def _lines(self, app: m.Application, alert: m.SecurityAlert | None) -> tuple[str, list[str]]:
        """The message on Slack and Teams, in the application's language.

        Returns:
            Its title and its lines.
        """
        if alert is None:
            return message(app, "alert.test", application=app.name), []

        def at(t: datetime) -> str:
            return _aware(t).astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")

        what = ", ".join(f"{c} ({n})" for c, n in list(alert.controls.items())[:10])
        lines = [
            message(app, "alert.count", count=alert.count, stopped=alert.stopped),
            message(app, "alert.when", first=at(alert.first_at), last=at(alert.last_at)),
            message(app, "alert.what", controls=what),
        ]
        return message(app, "alert.title", rule=alert.name, application=app.name), lines

    async def send(
        self,
        app: m.Application,
        kind: str,
        place: str,
        payload: dict[str, Any],
        alert: m.SecurityAlert | None,
    ) -> dict[str, Any]:
        """Send one message now.

        Args:
            app: The application.
            kind: ``webhook``, ``slack`` or ``teams``.
            place: The channel's name.
            payload: The webhook's body.
            alert: What it is about; None: a test.

        Returns:
            ok, status (short, for the console) and final (trying again would not help).
        """
        if kind == WEBHOOK:
            url = AlertSettings.of(app).webhook
            if not url:
                return {"ok": False, "status": "removed", "final": True}
            enc = (app.security_alerts or {}).get("secret_encrypted")
            r = await webhook.deliver(
                self.svc.http,
                url,
                self.svc.keyring.decrypt(enc) if enc else None,
                payload,
                self.svc.settings.alert_webhook_allow,
                event=EVENT,
            )
            status = r["status"]
            ok = isinstance(status, int) and 200 <= status < 300
            said = f"{status} {r['reason']}" if r.get("reason") else str(status)
            return {"ok": ok, "status": said, "final": status in {"refused", "no_secret"}}
        found = [
            (rec, cfg)
            for rec, cfg in await self.svc.channels.approvals.configs(app.id)
            if rec.kind == kind and rec.name == place and cfg.alerts
        ]
        if not found:
            return {"ok": False, "status": "removed", "final": True}
        title, lines = self._lines(app, alert)
        try:
            await self.svc.channels.approvals.say(found[0][1], found[0][1].alerts, title, lines)
        except AppError as e:
            return {"ok": False, "status": e.code, "final": False}
        except Exception as e:
            return {"ok": False, "status": type(e).__name__, "final": False}
        return {"ok": True, "status": "ok", "final": False}

    async def test(self, app: m.Application) -> list[dict[str, Any]]:
        """Send a test message to every destination, once, now.

        Returns:
            kind, name, ok and status of each.
        """
        out = []
        body = {
            "type": "evokai.security_alert",
            "id": new_id(),
            "application": app.slug,
            "test": True,
        }
        for p in await self.destinations(app):
            r = await self.send(app, p["kind"], p["name"], body, None)
            out.append({**p, "ok": r["ok"], "status": r["status"]})
        return out

    # what is kept

    async def recent(self, application_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """The last alerts of an application, with how their deliveries went.

        Returns:
            Newest first.
        """
        a, d = m.SecurityAlert, m.SecurityAlertDelivery
        async with self.svc.db.read() as s:
            q = (
                sa
                .select(a)
                .where(a.application_id == application_id)
                .order_by(a.created_at.desc(), a.id)
                .limit(limit)
            )
            alerts = list((await s.execute(q)).scalars().all())
            q = sa.select(d).where(d.alert_id.in_([x.id for x in alerts])).order_by(d.kind, d.place)
            sent = list((await s.execute(q)).scalars().all()) if alerts else []
        return [_view(x, (y for y in sent if y.alert_id == x.id)) for x in alerts]

    async def purge(self) -> int:
        """Delete alerts older than 90 days.

        Returns:
            How many.
        """
        a, d = m.SecurityAlert, m.SecurityAlertDelivery
        before = utcnow() - KEEP
        async with self.svc.db.session() as s:
            await s.execute(sa.delete(d).where(d.created_at < before))
            r = await s.execute(sa.delete(a).where(a.created_at < before))
            return int(r.rowcount or 0)  # ty: ignore[missing-attribute]


def _view(x: m.SecurityAlert, sent: Iterable[m.SecurityAlertDelivery]) -> dict[str, Any]:
    return {
        "id": x.id,
        "rule": x.name,
        "ruleId": x.rule_id,
        "at": _aware(x.created_at).isoformat(),
        "count": x.count,
        "stopped": x.stopped,
        "controls": x.controls,
        "firstAt": _aware(x.first_at).isoformat(),
        "lastAt": _aware(x.last_at).isoformat(),
        "deliveries": [
            {
                "kind": y.kind,
                "name": y.place,
                "state": y.state,
                "attempts": y.attempts,
                "status": y.last_status,
                "sentAt": _aware(y.sent_at).isoformat() if y.sent_at else None,
                "nextAt": _aware(y.next_at).isoformat() if y.state == "pending" else None,
            }
            for y in sent
        ],
    }
