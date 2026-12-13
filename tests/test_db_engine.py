"""The engine's round trips: reads without a transaction, one-statement writes without one, a
ping (one round trip) only for an idle connection, the pool's last used connection first."""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

from evokai.core.config import Settings
from evokai.db.engine import Database
from tests.roundtrips import counting

PG = os.environ.get("EVOKAI_TEST_DATABASE_URL")
postgres_only = pytest.mark.skipif(not PG, reason="needs EVOKAI_TEST_DATABASE_URL")


def _db(tmp_path: Path, ping_after_idle: float = 30.0) -> Database:
    url = PG or f"sqlite+aiosqlite:///{tmp_path / 'engine.db'}"
    return Database(Settings(database_url=url, database_ping_after_idle_seconds=ping_after_idle))


async def _table(db: Database) -> sa.Table:
    """A throw-away table with one row."""
    t = sa.Table(f"t_{uuid.uuid4().hex[:10]}", sa.MetaData(), sa.Column("x", sa.Integer))
    async with db.engine.begin() as c:
        await c.run_sync(t.create)
        await c.execute(t.insert().values(x=1))
    return t


async def _drop(db: Database, t: sa.Table) -> None:
    async with db.engine.begin() as c:
        await c.run_sync(t.drop)
    await db.close()


async def test_a_read_sees_committed_data_and_refuses_to_write(tmp_path: Path) -> None:
    from evokai.db import models as m

    db = _db(tmp_path)
    t = await _table(db)
    try:
        async with db.read() as s:
            assert (await s.execute(sa.select(t.c.x))).scalar() == 1
        with pytest.raises(RuntimeError, match="for reads"):
            async with db.read() as s:
                s.add(m.ConsoleSetting(key="k", value={}))
                await s.flush()
        with pytest.raises(RuntimeError, match="for reads"):
            async with db.read() as s:
                await s.execute(sa.delete(m.ConsoleSetting))
    finally:
        await _drop(db, t)


@postgres_only
async def test_a_read_is_one_round_trip_and_a_session_three(tmp_path: Path) -> None:
    db = _db(tmp_path)
    t = await _table(db)
    try:
        with counting() as trips:
            # Warm: the pool's connection exists and its statements are prepared.
            for _ in range(2):
                trips.reset()
                trips.active = True
                async with db.read() as s:
                    await s.execute(sa.select(t.c.x))
                read = trips.count
                trips.reset()
                async with db.session() as s:
                    await s.execute(sa.select(t.c.x))
                session = trips.count
                trips.active = False
        assert (read, session) == (1, 3)  # the SELECT; BEGIN, the SELECT, COMMIT
    finally:
        await _drop(db, t)


@postgres_only
async def test_a_connection_used_recently_is_not_pinged_an_idle_one_is(tmp_path: Path) -> None:
    db = _db(tmp_path, ping_after_idle=0.2)
    try:
        async with db.read() as s:
            await s.execute(sa.text("SELECT 1"))
        with counting() as trips:
            trips.active = True
            async with db.read() as s:
                await s.execute(sa.text("SELECT 1"))
            recent = [sql for sql, _ in trips.calls]
            await asyncio.sleep(0.3)
            trips.reset()
            async with db.read() as s:
                await s.execute(sa.text("SELECT 1"))
            idle = [sql for sql, _ in trips.calls]
        assert recent == ["SELECT 1"]
        assert idle == [";", "SELECT 1"]  # the ping is one round trip, no BEGIN and ROLLBACK
    finally:
        await db.close()


@postgres_only
async def test_an_idle_connection_the_server_closed_is_replaced_before_use(
    tmp_path: Path,
) -> None:
    # What the check is for: the server (a restart, an idle timeout, a NAT on the way) closed
    # a connection while it sat in the pool. The checkout finds it and connects again.
    db = _db(tmp_path, ping_after_idle=0.1)
    try:
        async with db.read() as s:
            pid = (await s.execute(sa.text("SELECT pg_backend_pid()"))).scalar()
        other = Database(Settings(database_url=str(PG)))
        async with other.engine.connect() as c:
            await c.execute(sa.text("SELECT pg_terminate_backend(:p)"), {"p": pid})
        await other.close()
        await asyncio.sleep(0.2)
        async with db.read() as s:
            again = (await s.execute(sa.text("SELECT pg_backend_pid()"))).scalar()
        assert again != pid
    finally:
        await db.close()


async def test_zero_checks_every_connection_as_before() -> None:
    url = "postgresql://u:p@db/x"
    db = Database(Settings(database_url=url, database_ping_after_idle_seconds=0))
    assert db.engine.pool._pre_ping is True
    await db.close()
    db = Database(Settings(database_url=url))
    assert db.engine.pool._pre_ping is False
    await db.close()


@postgres_only
async def test_a_write_of_one_statement_is_one_round_trip_and_commits(tmp_path: Path) -> None:
    db = _db(tmp_path)
    t = await _table(db)
    try:
        with counting() as trips:
            for _ in range(2):  # the second time, the statement is prepared
                trips.reset()
                trips.active = True
                async with db.write() as s:
                    await s.execute(t.insert().values(x=2))
                trips.active = False
            assert trips.count == 1
        async with db.read() as s:
            assert sorted((await s.execute(sa.select(t.c.x))).scalars()) == [1, 2, 2]
        with pytest.raises(RuntimeError):
            async with db.write() as s:
                await s.execute(t.insert().values(x=3))
                raise RuntimeError("after the statement")
        async with db.read() as s:
            # One statement commits as it runs (what ``write`` is for: a single statement).
            assert 3 in set((await s.execute(sa.select(t.c.x))).scalars())
    finally:
        await _drop(db, t)


async def test_the_pool_hands_out_its_last_used_connection_and_keeps_statements() -> None:
    db = Database(Settings(database_url="postgresql://u:p@db/x"))
    pool = db.engine.pool
    assert pool._pool.use_lifo is True  # type: ignore[attr-defined]
    assert (pool.size(), pool._max_overflow) == (10, 10)  # type: ignore[attr-defined]
    await db.close()
    db = Database(
        Settings(
            database_url="postgresql://u:p@db/x",
            database_pool_size=3,
            database_max_overflow=1,
        )
    )
    assert (db.engine.pool.size(), db.engine.pool._max_overflow) == (3, 1)  # type: ignore[attr-defined]
    await db.close()
