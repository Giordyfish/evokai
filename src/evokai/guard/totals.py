"""What a person's tool calls moved so far, for the ask rules that limit a total.

A limit on one call is easy to go around: five refunds of 400 instead of one of 2,000. A rule with
``amount.per`` compares the person's total instead. Before such a call is judged its amount is
written down and committed, and only then the others are read: two calls at the same moment, on any
two copies of the service, each see the other, so together they never pass a limit that one alone
would respect (at worst both are stopped).

The amount stays when the call is sent, also when the tool then answers with an error: Evokai cannot
know whether the money moved. It goes when the call is not sent (refused, or waiting for a person).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from typing import Any

import sqlalchemy as sa

from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.guard.amounts import DAYS, amounts
from evokai.guard.ask import Placed, wildcard

HELD = timedelta(minutes=5)
"""How long an amount counts without its call being sent (a copy of the service that stopped)."""
KEEP = timedelta(days=max(DAYS.values()) + 1)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class CallTotals:
    """The amounts of the calls that limits over a period are about."""

    def __init__(self, db: Any) -> None:
        """Bind to the database.

        Args:
            db: The database.
        """
        self.db = db

    async def hold(
        self,
        application_id: str,
        subject: str,
        call_id: str,
        tool: str,
        args: dict[str, Any],
        limits: Sequence[Placed],
        now: datetime | None = None,
    ) -> dict[tuple[str, int], Decimal]:
        """Write a call's amounts down and read what the person's other calls moved.

        Args:
            application_id: The application.
            subject: The person (empty: nobody in particular, one total for them all).
            call_id: The call.
            tool: The tool, as the rules name it.
            args: The call's arguments.
            limits: The limits on a total that are about the tool.
            now: The time (tests).

        Returns:
            By rule (``Placed.key``), the total of the other calls in its period.
        """
        now = now or utcnow()
        a = m.CallAmount
        rows: dict[tuple[str, str], Decimal] = {}
        for p in limits:
            limit = p.rule.amount
            assert limit is not None  # ruff: ignore[assert] (``AskRules.totals``)
            got = amounts(limit, args)
            if got.why is None:
                rows[limit.argument, limit.currency or ""] = got.total
        mine = [
            a(
                id=new_id(),
                application_id=application_id,
                subject=subject,
                call_id=call_id[:200],
                tool=tool[:200],
                argument=argument,
                currency=currency,
                amount=format(amount, "f"),
                counted=False,
                at=now,
            )
            for (argument, currency), amount in rows.items()
        ]
        own = {x.id for x in mine}
        async with self.db.session() as s:
            await s.execute(
                sa.delete(a).where(
                    a.application_id == application_id,
                    a.call_id == call_id[:200],
                    a.counted.is_(False),
                )
            )
            s.add_all(mine)
        async with self.db.session() as s:
            q = sa.select(a.id, a.tool, a.argument, a.currency, a.amount, a.at).where(
                a.application_id == application_id,
                a.subject == subject,
                a.at > now - KEEP,
                sa.or_(a.counted.is_(True), a.at > now - HELD),
            )
            known = (await s.execute(q)).all()
        used: dict[tuple[str, int], Decimal] = {}
        with localcontext() as c:
            c.prec = 60
            for p in limits:
                limit = p.rule.amount
                assert limit is not None  # ruff: ignore[assert] (as above)
                since = now - timedelta(days=DAYS[limit.per or "day"])
                used[p.key] = sum(
                    (
                        Decimal(row.amount)
                        for row in known
                        if row.id not in own
                        and row.argument == limit.argument
                        and row.currency == (limit.currency or "")
                        and _aware(row.at) > since
                        and wildcard(p.rule.action, row.tool)
                    ),
                    Decimal(0),
                )
        return used

    async def sent(self, application_id: str, call_id: str) -> None:
        """The call is about to run: its amounts count from now on."""
        a = m.CallAmount
        async with self.db.session() as s:
            await s.execute(
                sa
                .update(a)
                .where(a.application_id == application_id, a.call_id == call_id[:200])
                .values(counted=True)
            )

    async def dropped(self, application_id: str, call_id: str) -> None:
        """The call does not run now: its amounts no longer count."""
        a = m.CallAmount
        async with self.db.session() as s:
            await s.execute(
                sa.delete(a).where(
                    a.application_id == application_id,
                    a.call_id == call_id[:200],
                    a.counted.is_(False),
                )
            )

    async def purge(self, now: datetime | None = None) -> int:
        """Delete the amounts no limit looks at any more.

        Returns:
            How many were deleted.
        """
        now = now or utcnow()
        a = m.CallAmount
        async with self.db.session() as s:
            done = await s.execute(
                sa.delete(a).where(
                    sa.or_(
                        a.at < now - KEEP,
                        sa.and_(a.counted.is_(False), a.at < now - 2 * HELD),
                    )
                )
            )
            return int(getattr(done, "rowcount", 0) or 0)
