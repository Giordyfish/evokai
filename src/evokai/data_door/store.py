"""The data door's rows: apps, connections, tokens (hashes) and the calls that wait for a yes."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.db.engine import Database

REQUESTS_KEPT = timedelta(days=1)
"""How long a decided or expired call stays listed (who, tool, state; never its arguments)."""
CLIENTS_KEPT = timedelta(days=90)
"""How long an app that no connection uses stays registered."""
NEVER_USED = timedelta(days=1)
"""The same, for an app that registered and never finished a sign-in."""
STUCK = timedelta(minutes=15)
"""A call still running after this died with its process: whether it ran is not known."""

REQUEST_ID = re.compile(r"[0-9a-f-]{32,36}")
"""What the id of a call that waits looks like."""
PENDING, RUNNING, DONE = "pending", "running", "done"
FAILED, REFUSED, EXPIRED = "failed", "refused", "expired"


def _rows(result: object) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


class DataDoorRepository:
    """Apps, connections, tokens and waiting calls."""

    def __init__(self, db: Database) -> None:
        """Hold the database."""
        self.db = db

    # The apps

    async def add_client(self, client_id: str, name: str, info: dict[str, Any]) -> None:
        """Keep an app's registration."""
        now = utcnow()
        async with self.db.session() as s:
            row = m.DataClient(
                id=client_id, name=name[:200], info=info, created_at=now, used_at=now
            )
            s.add(row)

    async def trim_clients(self, keep: int) -> int:
        """Forget the oldest registered apps that nobody ever connected, past a number of them.

        Returns:
            How many went.
        """
        c = m.DataClient
        never = c.used_at == c.created_at
        async with self.db.session() as s:
            q = sa.select(c.created_at).where(never).order_by(c.created_at.desc())
            last = (await s.execute(q.offset(keep).limit(1))).scalar_one_or_none()
            if last is None:
                return 0
            done = await s.execute(sa.delete(c).where(never, c.created_at <= last))
            return int(getattr(done, "rowcount", 0) or 0)

    async def client(self, client_id: str) -> m.DataClient | None:
        """An app by its ``client_id``.

        Returns:
            The row or None.
        """
        async with self.db.session() as s:
            return await s.get(m.DataClient, client_id)

    async def used_client(self, client_id: str) -> None:
        """Note that a person connected with an app: it is kept longer."""
        async with self.db.session() as s:
            c = m.DataClient
            await s.execute(sa.update(c).where(c.id == client_id).values(used_at=utcnow()))

    # Codes and tokens

    async def add_token(
        self,
        digest: str,
        kind: str,
        *,
        gateway_id: str,
        connection_id: str,
        expires_at: datetime,
        details: dict[str, Any] | None = None,
    ) -> None:
        """Keep a code or a token by its hash."""
        async with self.db.session() as s:
            s.add(
                m.DataToken(
                    hash=digest,
                    kind=kind,
                    application_id=gateway_id,
                    connection_id=connection_id,
                    expires_at=expires_at,
                    details=details or {},
                )
            )

    async def token(self, digest: str, kind: str) -> m.DataToken | None:
        """A code or a token by its hash, used or expired included.

        Returns:
            The row or None.
        """
        async with self.db.session() as s:
            row = await s.get(m.DataToken, digest)
            return row if row is not None and row.kind == kind else None

    async def exchange(
        self, digest: str, connection: m.DataConnection | None, tokens: list[m.DataToken]
    ) -> bool:
        """Use a code or a refresh token, once, and keep what it was traded for.

        Args:
            digest: The code's or the refresh token's hash.
            connection: The connection a code makes.
            tokens: The new tokens.

        Returns:
            False when it was used, or gone, already: nothing was written.
        """
        t = m.DataToken
        async with self.db.session() as s:
            q = sa.update(t).where(t.hash == digest, t.used_at.is_(None)).values(used_at=utcnow())
            if _rows(await s.execute(q)) != 1:
                return False
            if connection is not None:
                s.add(connection)
            s.add_all(tokens)
        return True

    # The connections

    async def connection(self, connection_id: str) -> m.DataConnection | None:
        """A connection.

        Returns:
            The row or None.
        """
        async with self.db.session() as s:
            return await s.get(m.DataConnection, connection_id)

    async def connections(
        self, *, gateway_id: str | None = None, key_id: str | None = None
    ) -> list[m.DataConnection]:
        """The connections of a gateway, or of a person.

        Returns:
            Rows, the newest first.
        """
        c = m.DataConnection
        q = sa.select(c).order_by(c.created_at.desc())
        if gateway_id is not None:
            q = q.where(c.application_id == gateway_id)
        if key_id is not None:
            q = q.where(c.key_id == key_id)
        async with self.db.session() as s:
            return list((await s.execute(q)).scalars())

    async def used(self, connection_id: str) -> None:
        """Note that a connection was used (at most once a minute)."""
        c, now = m.DataConnection, utcnow()
        async with self.db.session() as s:
            await s.execute(
                sa
                .update(c)
                .where(
                    c.id == connection_id,
                    sa.or_(c.used_at.is_(None), c.used_at < now - timedelta(minutes=1)),
                )
                .values(used_at=now)
            )

    async def remove(
        self,
        connection_id: str | None = None,
        *,
        gateway_id: str | None = None,
        key_id: str | None = None,
    ) -> int:
        """Remove connections with their tokens, and drop the calls that wait for them.

        Args:
            connection_id: One connection.
            gateway_id: Only of this gateway.
            key_id: Only of this person.

        Returns:
            How many were removed.

        Raises:
            ValueError: Nothing says which.
        """
        c = m.DataConnection
        where = [
            col == value
            for col, value in ((c.id, connection_id), (c.application_id, gateway_id))
            if value is not None
        ]
        if key_id is not None:
            where.append(c.key_id == key_id)
        if not where:
            raise ValueError("which connections?")
        async with self.db.session() as s:
            ids = list((await s.execute(sa.select(c.id).where(*where))).scalars())
            if connection_id is not None and not ids and gateway_id is None and key_id is None:
                ids = [connection_id]  # a code used twice before its connection was read
            if not ids:
                return 0
            t, r = m.DataToken, m.DataRequest
            await s.execute(sa.delete(t).where(t.connection_id.in_(ids)))
            await s.execute(
                sa
                .update(r)
                .where(r.connection_id.in_(ids), r.state == PENDING)
                .values(state=EXPIRED, arguments_encrypted=None, decided_at=utcnow())
            )
            return _rows(await s.execute(sa.delete(c).where(c.id.in_(ids))))

    # The calls that wait

    async def ask(self, row: m.DataRequest, limit: int) -> m.DataRequest | None:
        """Keep a call until a person decides, unless the same one is waiting already.

        Args:
            row: The call.
            limit: How many calls may wait for one person.

        Returns:
            The row that waits (the older one for the same call), or None past the limit.

        Raises:
            IntegrityError: The row could not be written, and no other one waits in its place.
        """
        r, k, now = m.DataRequest, m.ApiKey, utcnow()
        mine = sa.and_(r.key_id == row.key_id, r.state == PENDING)
        try:
            async with self.db.session() as s:
                # A write first: from here on SQLite lets nobody else write. What expired and was
                # not cleaned up yet would hold the place of the same call asked again.
                await s.execute(
                    sa
                    .update(r)
                    .where(mine, r.expires_at <= now)
                    .values(state=EXPIRED, arguments_encrypted=None)
                )
                # One call of a person at a time, so that they are counted one after the other.
                await s.execute(sa.select(k.id).where(k.id == row.key_id).with_for_update())
                waiting = list((await s.execute(sa.select(r).where(mine))).scalars())
                for old in waiting:
                    if old.digest == row.digest:
                        return old
                if len(waiting) >= limit:
                    return None
                s.add(row)
        except IntegrityError:  # the same call, written meanwhile: the index keeps one
            async with self.db.session() as s:
                q = sa.select(r).where(mine, r.digest == row.digest)
                same = (await s.execute(q)).scalars().first()
            if same is None:
                raise
            return same
        return row

    async def request(self, request_id: str) -> m.DataRequest | None:
        """A call that waits, or waited.

        Returns:
            The row or None (also for what is no id of a call).
        """
        if not REQUEST_ID.fullmatch(request_id):
            return None
        async with self.db.session() as s:
            return await s.get(m.DataRequest, request_id)

    async def requests(
        self, *, gateway_id: str | None = None, key_id: str | None = None, limit: int = 100
    ) -> list[m.DataRequest]:
        """The latest calls that wait or waited, of a gateway or of a person.

        Returns:
            Rows, the newest first.
        """
        r = m.DataRequest
        q = sa.select(r).order_by(r.created_at.desc()).limit(limit)
        if gateway_id is not None:
            q = q.where(r.application_id == gateway_id)
        if key_id is not None:
            q = q.where(r.key_id == key_id)
        async with self.db.session() as s:
            return list((await s.execute(q)).scalars())

    async def decide(self, request_id: str, state: str, by: str) -> bool:
        """Decide a waiting call, once: only the first decision, and only before it expires.

        The arguments leave the database here, whatever the decision.

        Returns:
            Whether this decision is the one that counts.
        """
        r, now = m.DataRequest, utcnow()
        async with self.db.session() as s:
            q = (
                sa
                .update(r)
                .where(r.id == request_id, r.state == PENDING, r.expires_at > now)
                .values(state=state, arguments_encrypted=None, decided_at=now, decided_by=by[:200])
            )
            return _rows(await s.execute(q)) == 1

    async def finish(self, request_id: str, state: str) -> None:
        """Note how a confirmed call ended."""
        r = m.DataRequest
        async with self.db.session() as s:
            await s.execute(
                sa.update(r).where(r.id == request_id, r.state == RUNNING).values(state=state)
            )

    # Housekeeping

    async def purge(self, now: datetime | None = None) -> int:
        """Forget what expired: arguments, codes, tokens, connections of revoked keys, unused apps.

        Returns:
            How many rows were deleted.
        """
        now = now or utcnow()
        c, t, r, k, a = m.DataConnection, m.DataToken, m.DataRequest, m.ApiKey, m.DataClient
        n = 0
        async with self.db.session() as s:
            await s.execute(
                sa
                .update(r)
                .where(r.state == PENDING, r.expires_at <= now)
                .values(state=EXPIRED, arguments_encrypted=None)
            )
            await s.execute(
                sa
                .update(r)
                .where(r.state == RUNNING, r.decided_at <= now - STUCK)
                .values(state=FAILED)
            )
            old = sa.and_(r.state != PENDING, r.created_at <= now - REQUESTS_KEPT)
            n += _rows(await s.execute(sa.delete(r).where(old)))
            live = sa.select(k.id).where(k.revoked_at.is_(None))
            gone = sa.select(c.id).where(c.key_id.not_in(live))
            n += _rows(await s.execute(sa.delete(t).where(t.connection_id.in_(gone))))
            n += _rows(await s.execute(sa.delete(c).where(c.key_id.not_in(live))))
            # A used refresh token stays until it expires: that is how a copy of it is noticed.
            n += _rows(await s.execute(sa.delete(t).where(t.expires_at <= now)))
            # A connection whose last refresh token expired is over (a new one always has tokens).
            held = sa.select(t.connection_id)
            n += _rows(await s.execute(sa.delete(c).where(c.id.not_in(held))))
            in_use = sa.select(c.client_id)
            idle = sa.or_(
                a.used_at <= now - CLIENTS_KEPT,
                sa.and_(a.used_at == a.created_at, a.created_at <= now - NEVER_USED),
            )
            n += _rows(await s.execute(sa.delete(a).where(idle, a.id.not_in(in_use))))
        return n


def connection_of(details: dict[str, Any], gateway_id: str, connection_id: str) -> m.DataConnection:
    """The connection a code makes.

    Args:
        details: What the code keeps (``key``, ``client``, ``name``, ``host``, ``resource``).
        gateway_id: The gateway.
        connection_id: The id the code reserved.

    Returns:
        The row, not yet written.
    """
    return m.DataConnection(
        id=connection_id or new_id(),
        application_id=gateway_id,
        key_id=str(details["key"]),
        client_id=str(details["client"]),
        name=str(details.get("name") or "")[:200],
        host=str(details.get("host") or "")[:255],
        resource=str(details["resource"])[:500],
        used_at=utcnow(),
    )


__all__ = ["DataDoorRepository", "connection_of"]
