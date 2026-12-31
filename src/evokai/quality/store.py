"""What the quality checks keep."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa

from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.db.engine import Database

if TYPE_CHECKING:
    from evokai.db.repositories import Who


class QualityRepository:
    """The outcomes of the source checks."""

    def __init__(self, db: Database) -> None:
        """Bind to a database."""
        self.db = db

    async def add_check(
        self, who: Who, message_id: str | None, event: dict[str, Any] | None, **fields: Any
    ) -> bool:
        """Keep an outcome, and with ``event`` add it to the stored answer.

        A conversation deleted, or an answer replaced, while it was checked keeps nothing.

        Returns:
            Whether it was kept.
        """
        async with self.db.session() as s:
            session_id = fields.get("session_id")
            if session_id is not None:
                mine = (m.Session.application_id == who.application_id) & (
                    m.Session.subject == who.subject
                )
                q = sa.select(m.Session.id).where(m.Session.id == session_id, mine)
                if (await s.execute(q)).scalar_one_or_none() is None:
                    return False
            if message_id is not None:
                q = sa.select(m.Message).where(
                    m.Message.id == message_id,
                    m.Message.application_id == who.application_id,
                    m.Message.subject == who.subject,
                )
                message = (await s.execute(q)).scalar_one_or_none()
                if message is None:
                    return False
                if event is not None:
                    message.events = [*(message.events or []), event]
            s.add(
                m.AnswerCheck(
                    application_id=who.application_id,
                    subject=who.subject,
                    created_at=utcnow(),
                    **fields,
                )
            )
            return True

    async def checks(
        self, application_id: str, turn_ids: Sequence[str]
    ) -> dict[str, m.AnswerCheck]:
        """The outcomes of some turns.

        Returns:
            Turn id to outcome.
        """
        if not turn_ids:
            return {}
        async with self.db.read() as s:
            q = sa.select(m.AnswerCheck).where(
                m.AnswerCheck.application_id == application_id,
                m.AnswerCheck.id.in_(list(turn_ids)),
            )
            return {r.id: r for r in (await s.execute(q)).scalars()}

    async def check_totals(
        self, application_id: str, agent: str, since: datetime
    ) -> dict[str, dict[str, int]]:
        """How the answers of each version of an agent went.

        Returns:
            Version to answers, notChecked, claims, supported, unsupported, withUnsupported.
        """
        c = m.AnswerCheck
        q = (
            sa
            .select(
                c.agent_version,
                sa.func.count(),
                sa.func.sum(sa.case((c.status == "checked", 0), else_=1)),
                sa.func.sum(c.claims),
                sa.func.sum(c.supported),
                sa.func.sum(c.unsupported),
                sa.func.sum(sa.case((c.unsupported > 0, 1), else_=0)),
            )
            .where(c.application_id == application_id, c.agent_name == agent, c.created_at >= since)
            .group_by(c.agent_version)
        )
        names = ("answers", "notChecked", "claims", "supported", "unsupported", "withUnsupported")
        async with self.db.read() as s:
            rows = (await s.execute(q)).all()
        return {r[0]: dict(zip(names, (int(x or 0) for x in r[1:]), strict=True)) for r in rows}
