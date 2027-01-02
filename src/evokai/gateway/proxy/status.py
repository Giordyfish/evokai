"""The proxy's status for the console: what the running process reports, the last day's figures.

``evokai proxy`` and the API are separate processes. Each proxy instance (each replica: its host
name) writes a heartbeat every ``HEARTBEAT_SECONDS`` into the console settings table (key
``proxy.status:<instance>``): when it wrote, its state (``running``, ``draining`` after SIGTERM,
``stopped`` as it exits), the connections open, the providers it serves, its port, how many PCs
(network addresses with a recognised person, only with ``EVOKAI_PROXY_ADDRESS_IDENTITY=on``) it
saw in the last 24 hours, and the attempts on each listed site per day over the last 7 days
(``SiteCounts``: counted in memory, so a burst of ``CONNECT`` writes no row). An instance silent
for ``STALE_SECONDS`` is not running. Rows of instances gone for good (a replica's name changes at
every restart) are pruned once their site counts are older than the 7 days they report. The API
reads the heartbeats and counts the rest from the records the proxy writes anyway (usage rows
with a ``surface``, ``proxy.*`` security events, identity bindings). Nothing here holds content.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa

from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.gateway.tools import DATA

log = logging.getLogger("evokai.gateway.proxy")

HEARTBEAT_KEY = "proxy.status:"
"""The prefix of each instance's heartbeat in the console settings table."""
HEARTBEAT_SECONDS = 10
STALE_SECONDS = 30
"""A heartbeat older than this means the instance is not running."""
LISTED_SECONDS = 3600
"""An instance that stopped or went silent is listed in the console this long."""
PRUNE_SECONDS = 600
"""How often an instance prunes the heartbeats of instances gone for good."""
RUNNING, DRAINING, STOPPED, SILENT = "running", "draining", "stopped", "silent"
DAY = 24 * 3600
MAX_ADDRESSES = 100_000
SITE_DAYS = 7
"""Days of attempts on listed sites an instance keeps and reports."""
MAX_SITE_KEYS = 2_000
"""Bound on the sites counted per day (the list holds at most 500; a changed list adds more)."""

FORMAT_UNKNOWN = "proxy.format_unknown"
UNREAD = "input.unread"
UNREAD_CONTENT = "unread_content"
"""The rule of a picture or a file in a request that was read: no format alert."""
ORG_REFUSED = "proxy.org_refused"
UNIDENTIFIED = "proxy.unidentified"
UNIDENTIFIED_PREFIX = "unidentified "
"""How a request recorded in ``record`` mode names its person (``service.ProxyService``)."""


class Addresses:
    """The PCs' addresses seen with a recognised person, over the last day (in memory)."""

    def __init__(self) -> None:
        """Start empty."""
        self._seen: dict[str, float] = {}

    def note(self, address: str, now: float | None = None) -> None:
        """Note a PC's address."""
        if not address:
            return
        self._seen[address] = time.time() if now is None else now
        if len(self._seen) > MAX_ADDRESSES:
            self.prune()
            while len(self._seen) > MAX_ADDRESSES:
                self._seen.pop(next(iter(self._seen)))

    def prune(self, now: float | None = None) -> None:
        """Forget addresses not seen for a day."""
        cut = (time.time() if now is None else now) - DAY
        self._seen = {a: t for a, t in self._seen.items() if t >= cut}

    def count(self, now: float | None = None) -> int:
        """How many addresses were seen in the last day.

        Returns:
            The count.
        """
        self.prune(now)
        return len(self._seen)


class SiteCounts:
    """Attempts on listed sites, per UTC day, site entry and action (in memory, last 7 days).

    Keyed on the list's entry (``*.example.com``, not each subdomain), so it stays as small as
    the list. Written into the instance's heartbeat; read back at start so a restart keeps them.
    """

    def __init__(self) -> None:
        """Start empty."""
        self._days: dict[str, dict[str, dict[str, int]]] = {}

    @staticmethod
    def _day(now: float) -> str:
        return datetime.fromtimestamp(now, UTC).date().isoformat()

    def note(self, entry: str, action: str, now: float | None = None) -> None:
        """Count one attempt."""
        day = self._days.setdefault(self._day(time.time() if now is None else now), {})
        if entry not in day and len(day) >= MAX_SITE_KEYS:
            return
        per = day.setdefault(entry, {})
        per[action] = per.get(action, 0) + 1

    def prune(self, now: float | None = None) -> None:
        """Forget days older than ``SITE_DAYS``."""
        cut = self._day((time.time() if now is None else now) - (SITE_DAYS - 1) * DAY)
        self._days = {d: v for d, v in self._days.items() if d >= cut}

    def snapshot(self, now: float | None = None) -> dict[str, dict[str, dict[str, int]]]:
        """The counts to write (the last ``SITE_DAYS`` days).

        Returns:
            ``{day: {entry: {action: count}}}``.
        """
        self.prune(now)
        return {d: {e: dict(a) for e, a in v.items()} for d, v in self._days.items()}

    def load(self, value: Any, now: float | None = None) -> None:
        """Add counts written earlier (this instance's last heartbeat)."""
        if not isinstance(value, dict):
            return
        for day, entries in value.items():
            if not isinstance(entries, dict):
                continue
            for entry, actions in entries.items():
                if not isinstance(actions, dict):
                    continue
                per = self._days.setdefault(str(day), {}).setdefault(str(entry), {})
                for action, n in actions.items():
                    if isinstance(n, int) and n > 0:
                        per[str(action)] = per.get(str(action), 0) + n
        self.prune(now)


def instance_name() -> str:
    """This instance's name in its heartbeat key (the host name: a container's own).

    Returns:
        The name, at most 60 characters.
    """
    return (socket.gethostname() or "proxy")[:60]


async def beat(
    svc: Any,
    proxy: Any,
    port: int,
    instance: str | None = None,
    *,
    state: str = RUNNING,
    connections: int | None = None,
) -> None:
    """Write one heartbeat of this instance."""
    value = {
        "at": utcnow().isoformat(),
        "state": state,
        "connections": connections,
        "providers": list(proxy.providers),
        "port": int(port),
        "pcs24h": proxy.book.addresses.count() if proxy.book.by_address else None,
        "commit": getattr(svc.settings, "build_commit", "") or "",
        "sites": proxy.site_counts.snapshot(),
    }
    await svc.store.console_settings.put(
        HEARTBEAT_KEY + (instance or instance_name()), value, "proxy"
    )


async def run_heartbeat(
    svc: Any,
    proxy: Any,
    port: int,
    state: Callable[[], tuple[str, int | None]] | None = None,
    instance: str | None = None,
) -> None:
    """Write a heartbeat now and every ``HEARTBEAT_SECONDS``, prune the dead (a background task).

    Args:
        svc: Services.
        proxy: The proxy's service (its providers, identity book, site counts).
        port: The port it listens on.
        state: This instance's state and open connections now (the engine's).
        instance: The heartbeat's name (default: the host name).
    """
    instance = instance or instance_name()
    try:
        last = await svc.store.console_settings.get(HEARTBEAT_KEY + instance)
        if isinstance(last, dict):
            proxy.site_counts.load(last.get("sites"))
    except Exception as e:
        log.warning("proxy_site_counts_not_read", extra={"error_type": type(e).__name__})
    last_prune = 0.0
    while True:
        try:
            now_state, connections = state() if state is not None else (RUNNING, None)
            await beat(svc, proxy, port, instance, state=now_state, connections=connections)
            if time.monotonic() - last_prune >= PRUNE_SECONDS:
                last_prune = time.monotonic()
                await prune(svc.db)
        except Exception as e:
            log.warning("proxy_heartbeat_failed", extra={"error_type": type(e).__name__})
        await asyncio.sleep(HEARTBEAT_SECONDS)


def _has_sites(value: dict[str, Any], cut: str) -> bool:
    days = value.get("sites")
    return isinstance(days, dict) and any(str(d) >= cut and v for d, v in days.items())


async def prune(db: Any, now: datetime | None = None) -> int:
    """Delete the heartbeats of instances gone for good.

    A row goes once it is older than ``SITE_DAYS`` (its site counts are too), or once the instance
    has been silent or stopped for ``LISTED_SECONDS`` with no site counts in the last
    ``SITE_DAYS`` days.

    Returns:
        How many rows were deleted.
    """
    now = now or utcnow()
    cut = (now.astimezone(UTC).date() - timedelta(days=SITE_DAYS - 1)).isoformat()
    c = m.ConsoleSetting
    gone: list[str] = []
    async with db.session() as s:
        rows = (
            (await s.execute(sa.select(c).where(c.key.like(f"{HEARTBEAT_KEY}%")))).scalars().all()
        )
        for row in rows:
            v = dict(row.value or {})
            try:
                at = _aware(datetime.fromisoformat(str(v.get("at"))))
            except ValueError:
                gone.append(row.key)
                continue
            age = (now - at).total_seconds()
            if age > SITE_DAYS * DAY or (age > LISTED_SECONDS and not _has_sites(v, cut)):
                gone.append(row.key)
        if gone:
            await s.execute(sa.delete(c).where(c.key.in_(gone)))
    if gone:
        log.info("proxy_heartbeats_pruned", extra={"count": len(gone)})
    return len(gone)


def _aware(t: datetime) -> datetime:
    return t if t.tzinfo else t.replace(tzinfo=UTC)


async def heartbeats(db: Any, now: datetime | None = None) -> list[dict[str, Any]]:
    """The instances' heartbeats, newest first, each with whether it is fresh.

    Returns:
        instance, at, state (``running``, ``draining``, ``stopped``, ``silent``), running (fresh
        and not stopped), listed (running, or gone for less than ``LISTED_SECONDS``),
        connections, providers, port, pcs24h (None when PCs are not counted), sites (attempts
        per day, entry, action).
    """
    now = now or utcnow()
    c = m.ConsoleSetting
    async with db.session() as s:
        rows = (
            (await s.execute(sa.select(c).where(c.key.like(f"{HEARTBEAT_KEY}%")))).scalars().all()
        )
    out = []
    for row in rows:
        v = dict(row.value or {})
        try:
            at = _aware(datetime.fromisoformat(str(v.get("at"))))
        except ValueError:
            continue
        if now - at > timedelta(days=SITE_DAYS):
            continue
        age = (now - at).total_seconds()
        said = str(v.get("state") or RUNNING)
        if said == STOPPED:
            state = STOPPED
        elif age > STALE_SECONDS:
            state = SILENT
        else:
            state = DRAINING if said == DRAINING else RUNNING
        pcs = v.get("pcs24h", 0)
        conns = v.get("connections")
        out.append({
            "instance": row.key[len(HEARTBEAT_KEY) :],
            "at": at.isoformat(),
            "state": state,
            "running": state in (RUNNING, DRAINING),
            "listed": state in (RUNNING, DRAINING) or age <= LISTED_SECONDS,
            "connections": int(conns) if isinstance(conns, int) else None,
            "providers": [str(p) for p in v.get("providers") or []],
            "port": v.get("port"),
            "pcs24h": int(pcs) if isinstance(pcs, int) else None,
            "sites": v.get("sites") if isinstance(v.get("sites"), dict) else {},
        })
    return sorted(out, key=lambda h: h["at"], reverse=True)


def site_attempts(
    beats: list[dict[str, Any]], now: datetime | None = None
) -> dict[str, dict[str, int]]:
    """The attempts on each listed site over the last 7 days, summed over the instances.

    Args:
        beats: The heartbeats (``heartbeats``), each with its ``sites``.
        now: The day to count back from.

    Returns:
        ``{entry: {action: count}}``.
    """
    today = (now or utcnow()).astimezone(UTC).date()
    cut = (today - timedelta(days=SITE_DAYS - 1)).isoformat()
    out: dict[str, dict[str, int]] = {}
    for b in beats:
        days = b.get("sites")
        if not isinstance(days, dict):
            continue
        for day, entries in days.items():
            if str(day) < cut or not isinstance(entries, dict):
                continue
            for entry, actions in entries.items():
                if not isinstance(actions, dict):
                    continue
                per = out.setdefault(str(entry), {})
                for action, n in actions.items():
                    if isinstance(n, int) and n > 0:
                        per[str(action)] = per.get(str(action), 0) + n
    return out


async def last_day(db: Any, gateway_names: dict[str, str], now: datetime | None = None) -> dict:
    """The proxy's figures of the last 24 hours, and its alerts of the last 7 days.

    Args:
        db: The database.
        gateway_names: Gateway id to name (events are a gateway's).
        now: The time to count from.

    Returns:
        requests, people (identified people with requests), accounts (accounts seen),
        unidentifiedRecorded, unidentifiedRefused, surfaces, formatAlerts, refusedOrgs.
    """
    now = now or utcnow()
    since = now - timedelta(days=1)
    week = now - timedelta(days=7)
    r = m.GatewayRequest
    e = m.SecurityEvent
    i = m.ProxyIdentity
    # A computer's own word (``desktops.take``) is not what this proxy saw.
    ours = sa.func.coalesce(e.details["desktop"].as_boolean(), sa.false()).is_(sa.false())
    async with db.session() as s:
        proxied = sa.and_(r.surface.is_not(None), r.provider != DATA, r.created_at >= since)
        requests = (await s.execute(sa.select(sa.func.count()).where(proxied))).scalar() or 0
        unidentified = sa.and_(proxied, r.person.like(f"{UNIDENTIFIED_PREFIX}%"))
        recorded = (await s.execute(sa.select(sa.func.count()).where(unidentified))).scalar() or 0
        people = (
            await s.execute(
                sa.select(sa.func.count(sa.distinct(r.key_id))).where(
                    proxied,
                    r.key_id.is_not(None),
                    sa.not_(r.person.like(f"{UNIDENTIFIED_PREFIX}%")),
                )
            )
        ).scalar() or 0
        surfaces = {
            str(name): int(n)
            for name, n in (
                await s.execute(
                    sa.select(r.surface, sa.func.count()).where(proxied).group_by(r.surface)
                )
            ).all()
        }
        accounts = (
            await s.execute(
                sa.select(sa.func.count(sa.distinct(i.email))).where(
                    i.last_seen >= since, i.email.is_not(None)
                )
            )
        ).scalar() or 0
        refused = (
            await s.execute(
                sa.select(sa.func.count()).where(
                    e.control == UNIDENTIFIED, e.created_at >= since, ours
                )
            )
        ).scalar() or 0
        alerts = (
            (
                await s.execute(
                    sa
                    .select(e)
                    .where(
                        sa.or_(
                            e.control == FORMAT_UNKNOWN,
                            sa.and_(
                                e.control == UNREAD,
                                e.direction == "gateway",
                                e.rule != UNREAD_CONTENT,
                            ),
                        ),
                        e.created_at >= week,
                        ours,
                    )
                    .order_by(e.created_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        orgs = (
            (
                await s.execute(
                    sa
                    .select(e)
                    .where(e.control == ORG_REFUSED, e.created_at >= week)
                    .order_by(e.created_at.desc())
                    .limit(500)
                )
            )
            .scalars()
            .all()
        )
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for ev in orgs:
        org = str((ev.details or {}).get("org") or "")
        g = grouped.setdefault(
            (ev.rule, org),
            {"provider": ev.rule, "org": org, "events": 0, "people": set(), "lastAt": None},
        )
        g["events"] += 1
        if ev.subject:
            g["people"].add(ev.subject)
        at = _aware(ev.created_at).isoformat()
        g["lastAt"] = max(g["lastAt"] or at, at)
    return {
        "requests": int(requests),
        "people": int(people),
        "accounts": int(accounts),
        "unidentifiedRecorded": int(recorded),
        "unidentifiedRefused": int(refused),
        "surfaces": surfaces,
        "formatAlerts": [
            {
                "at": _aware(ev.created_at).isoformat(),
                "gateway": gateway_names.get(ev.application_id, ""),
                "adapter": ev.rule,
                "action": ev.action,
                "why": str((ev.details or {}).get("why") or "")[:200],
                "host": str((ev.details or {}).get("host") or "")[:120],
            }
            for ev in alerts
        ],
        "refusedOrgs": [
            {**g, "people": len(g["people"])}
            for g in sorted(grouped.values(), key=lambda g: g["lastAt"] or "", reverse=True)
        ],
    }
