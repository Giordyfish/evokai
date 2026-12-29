"""The watched folders and the ledger of what was done, in the database."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.db.engine import Database
from evokai.mailbox.ledger import Entry

KEEP_DAYS = 400
"""How long a message is remembered as seen, or as forwarded."""


def _rowcount(result: object) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


class MailRepository:
    """Queries of the mail watches and actions."""

    def __init__(self, db: Database) -> None:
        """Bind to a database.

        Args:
            db: The database.
        """
        self.db = db

    # watches

    async def watches(self, application_id: str | None = None) -> list[m.MailWatch]:
        """The watched folders of an application (of every one, for the poller).

        Returns:
            Watches.
        """
        q = sa.select(m.MailWatch).order_by(m.MailWatch.created_at)
        if application_id is not None:
            q = q.where(m.MailWatch.application_id == application_id)
        async with self.db.session() as s:
            return list((await s.execute(q)).scalars().all())

    async def watch(self, watch_id: str) -> m.MailWatch | None:
        """A watch as it is now.

        Returns:
            It, or None.
        """
        async with self.db.session() as s:
            return await s.get(m.MailWatch, watch_id)

    async def ensure(
        self, application_id: str, workflow_id: str, server_id: str, folder: str
    ) -> m.MailWatch:
        """The watch of a workflow's folder, created when it is new.

        Returns:
            It.
        """
        w = m.MailWatch
        q = sa.select(w).where(
            w.application_id == application_id,
            w.workflow_id == workflow_id,
            w.server_id == server_id,
            w.folder == folder,
        )
        async with self.db.session() as s:
            row = (await s.execute(q)).scalar_one_or_none()
        if row is not None:
            return row
        now = utcnow()
        try:
            async with self.db.session() as s:
                s.add(
                    w(
                        id=new_id(),
                        application_id=application_id,
                        workflow_id=workflow_id,
                        server_id=server_id,
                        folder=folder,
                        fingerprint="",
                        state={},
                        status="new",
                        failures=0,
                        started=0,
                        skipped={},
                        created_at=now,
                        updated_at=now,
                    )
                )
        except IntegrityError:
            pass  # another instance created it at the same moment
        async with self.db.session() as s:
            return (await s.execute(q)).scalar_one()

    async def update(self, watch_id: str, **values: Any) -> None:
        """Write what a poll found."""
        w = m.MailWatch
        async with self.db.session() as s:
            await s.execute(
                sa.update(w).where(w.id == watch_id).values(**values, updated_at=utcnow())
            )

    async def forget(self, watch_ids: list[str]) -> None:
        """Remove the watches of workflows that no longer have them."""
        if watch_ids:
            async with self.db.session() as s:
                await s.execute(sa.delete(m.MailWatch).where(m.MailWatch.id.in_(watch_ids)))

    # what was done

    def ledger(self, application_id: str) -> DbLedger:
        """The ledger of an application.

        Returns:
            It.
        """
        return DbLedger(self.db, application_id)

    async def purge(self, now: datetime | None = None) -> int:
        """Forget what was done long ago.

        Returns:
            How many rows were deleted.
        """
        a = m.MailAction
        before = (now or utcnow()) - timedelta(days=KEEP_DAYS)
        async with self.db.session() as s:
            return _rowcount(await s.execute(sa.delete(a).where(a.updated_at < before)))


class DbLedger:
    """``evokai.mailbox.ledger.Ledger`` over ``evokai_mail_actions``."""

    def __init__(self, db: Database, application_id: str) -> None:
        """Bind to a database and an application."""
        self.db = db
        self.application_id = application_id

    def _mine(self, key: str) -> tuple[Any, Any]:
        a = m.MailAction
        return a.application_id == self.application_id, a.key == key

    async def get(self, key: str) -> Entry | None:
        """An action's state.

        Returns:
            It, or None when it never started.
        """
        async with self.db.session() as s:
            q = sa.select(m.MailAction).where(*self._mine(key))
            row = (await s.execute(q)).scalar_one_or_none()
        if row is None:
            return None
        at = row.updated_at
        if at.tzinfo is None:
            at = at.replace(tzinfo=utcnow().tzinfo)
        return Entry(row.state, dict(row.data or {}), at)

    async def claim(self, key: str, state: str) -> bool:
        """Write the first state of an action.

        Returns:
            False when it has one already.
        """
        now = utcnow()
        try:
            async with self.db.session() as s:
                s.add(
                    m.MailAction(
                        application_id=self.application_id,
                        key=key,
                        state=state,
                        data={},
                        created_at=now,
                        updated_at=now,
                    )
                )
        except IntegrityError:
            return False
        return True

    async def advance(
        self, key: str, old: str, new: str, data: dict[str, Any] | None = None
    ) -> bool:
        """Move an action from a state to the next.

        Returns:
            False when it was not in ``old`` any more.
        """
        a = m.MailAction
        values: dict[str, Any] = {"state": new, "updated_at": utcnow()}
        if data is not None:
            values["data"] = data
        async with self.db.session() as s:
            q = sa.update(a).where(*self._mine(key), a.state == old).values(**values)
            return _rowcount(await s.execute(q)) == 1

    async def drop(self, key: str, state: str) -> None:
        """Forget an action that certainly had no effect."""
        a = m.MailAction
        async with self.db.session() as s:
            await s.execute(sa.delete(a).where(*self._mine(key), a.state == state))
