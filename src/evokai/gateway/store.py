"""The gateway's request records: one row per request, never its content.

The calls of the tools a gateway shares (``evokai.data_door``) are rows too, with ``data`` as
provider: they are no model request, so every count of the AI tools leaves them out.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa

from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.db.engine import Database
from evokai.db.kinds import gateways_only
from evokai.gateway.tools import DATA
from evokai.inheritance import column_of

COUNTED = "counted"
"""The outcome of a request past its retention of which only the tokens are left."""
EACH = 5_000
"""Events of one person that the counts of what was hidden read."""


def _rowcount(result: object) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


class GatewayRepository:
    """Requests through the gateways: usage per person and model, outcomes, timings."""

    def __init__(self, db: Database) -> None:
        """Hold the database."""
        self.db = db

    async def add(self, **fields: Any) -> None:
        """Record one request."""
        async with self.db.session() as s:
            s.add(m.GatewayRequest(id=new_id(), created_at=utcnow(), **fields))

    async def tokens_since(self, key_id: str, since: datetime) -> int:
        """Input and output tokens of a person's key since a moment (their token caps).

        Returns:
            The sum.
        """
        r = m.GatewayRequest
        async with self.db.session() as s:
            q = sa.select(
                sa.func.coalesce(sa.func.sum(r.input_tokens), 0)
                + sa.func.coalesce(sa.func.sum(r.output_tokens), 0)
            ).where(r.key_id == key_id, r.created_at >= since)
            return int((await s.execute(q)).scalar_one())

    async def usage(self, gateway_id: str, since: datetime) -> dict[str, Any]:
        """A gateway's usage since a moment, per person and per model, and by outcome.

        Returns:
            ``people``, ``models`` (requests and tokens each) and ``outcomes`` (outcome to count).
        """
        r = m.GatewayRequest
        tokens = [
            sa.func.count().label("requests"),
            sa.func.coalesce(sa.func.sum(r.input_tokens), 0).label("input"),
            sa.func.coalesce(sa.func.sum(r.output_tokens), 0).label("output"),
            sa.func.coalesce(sa.func.sum(r.cache_read_tokens), 0).label("cache_read"),
            sa.func.coalesce(sa.func.sum(r.cache_write_tokens), 0).label("cache_write"),
            sa.func.sum(sa.case((r.outcome == "blocked", 1), else_=0)).label("blocked"),
        ]
        where = (r.application_id == gateway_id, r.created_at >= since, r.provider != DATA)

        def rows(res: Any, *keys: str) -> list[dict[str, Any]]:
            return [
                {
                    **{k: row[i] for i, k in enumerate(keys)},
                    "requests": int(row.requests),
                    "inputTokens": int(row.input),
                    "outputTokens": int(row.output),
                    "cacheReadTokens": int(row.cache_read),
                    "cacheWriteTokens": int(row.cache_write),
                    "blocked": int(row.blocked or 0),
                }
                for row in res
            ]

        async with self.db.session() as s:
            people = await s.execute(
                sa
                .select(r.key_id, sa.func.max(r.person).label("person"), *tokens)
                .where(*where)
                .group_by(r.key_id)
                .order_by(sa.desc("output"))
            )
            models = await s.execute(
                sa
                .select(r.provider, r.model, *tokens)
                .where(*where)
                .group_by(r.provider, r.model)
                .order_by(sa.desc("output"))
            )
            outcomes = await s.execute(
                sa.select(r.outcome, sa.func.count()).where(*where).group_by(r.outcome)
            )
            return {
                "people": rows(people, "keyId", "person"),
                "models": rows(models, "provider", "model"),
                "outcomes": {o: int(n) for o, n in outcomes},
            }

    async def overview(self, gateway_ids: list[str], since: datetime) -> list[dict[str, Any]]:
        """Every gateway's requests, by gateway, person, provider and surface.

        Returns:
            gateway, key, person, provider, surface, requests, tokens, blocked, last.
        """
        if not gateway_ids:
            return []
        r = m.GatewayRequest
        async with self.db.session() as s:
            q = (
                sa
                .select(
                    r.application_id,
                    r.key_id,
                    r.provider,
                    r.surface,
                    sa.func.max(r.person).label("person"),
                    sa.func.count().label("requests"),
                    (
                        sa.func.coalesce(sa.func.sum(r.input_tokens), 0)
                        + sa.func.coalesce(sa.func.sum(r.output_tokens), 0)
                    ).label("tokens"),
                    sa.func.sum(sa.case((r.outcome == "blocked", 1), else_=0)).label("blocked"),
                    sa.func.max(r.created_at).label("last"),
                )
                .where(r.application_id.in_(gateway_ids), r.created_at >= since, r.provider != DATA)
                .group_by(r.application_id, r.key_id, r.provider, r.surface)
            )
            return [
                {
                    "gateway": x.application_id,
                    "key": x.key_id,
                    "person": x.person,
                    "provider": x.provider,
                    "surface": x.surface,
                    "requests": int(x.requests),
                    "tokens": int(x.tokens),
                    "blocked": int(x.blocked or 0),
                    "last": x.last,
                }
                for x in await s.execute(q)
            ]

    async def hidden(
        self, gateway_ids: list[str], since: datetime, limit: int = 50_000
    ) -> list[tuple[str, str | None, dict[str, Any]]]:
        """What the rules hid through the gateways, for the counts by kind.

        Returns:
            (gateway, person, the event's details), the newest ``limit``, and of each person the
            newest ``EACH``: nobody's events push out everybody else's.
        """
        if not gateway_ids:
            return []
        e = m.SecurityEvent
        async with self.db.session() as s:
            nth = sa.func.row_number().over(
                partition_by=(e.application_id, e.subject), order_by=e.created_at.desc()
            )
            each = (
                sa
                .select(e.application_id, e.subject, e.details, e.created_at, nth.label("nth"))
                .where(
                    e.application_id.in_(gateway_ids),
                    e.created_at >= since,
                    e.action.in_(("tokenized", "redacted")),
                )
                .subquery()
            )
            q = (
                sa
                .select(each.c.application_id, each.c.subject, each.c.details)
                .where(each.c.nth <= EACH)
                .order_by(each.c.created_at.desc())
                .limit(limit)
            )
            return [(x[0], x[1], x[2] or {}) for x in await s.execute(q)]

    async def agents(self, application_ids: list[str], since: datetime) -> list[dict[str, Any]]:
        """The agents' model calls of some applications, by agent.

        Returns:
            application, agent, requests, tokens, people, last.
        """
        if not application_ids:
            return []
        u = m.UsageRecord
        async with self.db.session() as s:
            q = (
                sa
                .select(
                    u.application_id,
                    u.agent_name,
                    sa.func.count().label("requests"),
                    (
                        sa.func.coalesce(sa.func.sum(u.input_tokens), 0)
                        + sa.func.coalesce(sa.func.sum(u.output_tokens), 0)
                    ).label("tokens"),
                    sa.func.count(sa.distinct(u.subject)).label("people"),
                    sa.func.max(u.created_at).label("last"),
                )
                .where(
                    u.application_id.in_(application_ids), u.created_at >= since, u.kind == "llm"
                )
                .group_by(u.application_id, u.agent_name)
            )
            return [
                {
                    "application": x.application_id,
                    "agent": x.agent_name,
                    "requests": int(x.requests),
                    "tokens": int(x.tokens),
                    "people": int(x.people),
                    "last": x.last,
                }
                for x in await s.execute(q)
            ]

    async def recent(
        self, gateway_id: str, limit: int = 50, *, data: bool = False
    ) -> list[m.GatewayRequest]:
        """A gateway's latest requests, or the latest calls of the tools it shares (``data``).

        Returns:
            Rows, newest first.
        """
        r = m.GatewayRequest
        async with self.db.session() as s:
            q = (
                sa
                .select(r)
                .where(
                    r.application_id == gateway_id,
                    r.provider == DATA if data else r.provider != DATA,
                    r.outcome != COUNTED,
                )
                .order_by(r.created_at.desc())
                .limit(limit)
            )
            return list((await s.execute(q)).scalars().all())

    async def since(
        self, gateway_id: str, start: datetime, limit: int = 100_000
    ) -> list[m.GatewayRequest]:
        """A gateway's requests since a moment.

        Returns:
            Rows, newest first.
        """
        r = m.GatewayRequest
        async with self.db.session() as s:
            q = (
                sa
                .select(r)
                .where(
                    r.application_id == gateway_id,
                    r.created_at >= start,
                    r.provider != DATA,
                    r.outcome != COUNTED,
                )
                .order_by(r.created_at.desc())
                .limit(limit)
            )
            return list((await s.execute(q)).scalars().all())

    async def clear(self, gateway_id: str) -> int:
        """Delete every request and security event of a gateway.

        Returns:
            How many rows were deleted.
        """
        async with self.db.session() as s:
            n = 0
            for table in (m.GatewayRequest, m.SecurityEvent):
                q = sa.delete(table).where(table.application_id == gateway_id)
                n += _rowcount(await s.execute(q))
            return n

    async def purge(self, ttl_days: int | None, now: datetime | None = None) -> int:
        """Delete records past their gateway's time to live.

        A gateway keeps its requests as long as its security events (its own setting, else the
        deployment's). Of this month's model requests the tokens stay until the month is over,
        without the person's name, the model or anything else: the monthly caps are their sum.

        Returns:
            How many were deleted.
        """
        now = now or utcnow()
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        r = m.GatewayRequest
        deleted = 0
        async with self.db.session() as s:
            gateways = (
                await s.execute(
                    # Retention runs while the gateway module is off too.
                    gateways_only(
                        sa.select(m.Application.id, m.Application.security_event_ttl_days),
                        even_off=True,
                    )
                )
            ).all()
            for gateway_id, ttl in gateways:
                days = column_of("security_event_ttl_days", ttl) or ttl_days
                if not days:
                    continue
                past = sa.and_(
                    r.application_id == gateway_id, r.created_at < now - timedelta(days=int(days))
                )
                counted = sa.and_(
                    r.created_at >= month, r.provider != DATA, r.input_tokens + r.output_tokens > 0
                )
                q = sa.delete(r).where(past, sa.not_(counted))
                deleted += _rowcount(await s.execute(q))
                bare = (
                    sa
                    .update(r)
                    .where(past, r.outcome != COUNTED)
                    .values(
                        person="",
                        model="",
                        outcome=COUNTED,
                        control=None,
                        surface=None,
                        request_bytes=0,
                        response_bytes=0,
                        first_byte_ms=None,
                        duration_ms=0,
                    )
                )
                await s.execute(bare)
                v = m.DesktopMcpServer
                old = v.last_seen < now - timedelta(days=int(days))
                await s.execute(sa.delete(v).where(v.application_id == gateway_id, old))
        return deleted
