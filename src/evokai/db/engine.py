"""Async engine and sessions.

Short transactions per repository call; no global locks, no process-wide caches of rows.

The database may be tens of milliseconds away (another region): a request's time is then mostly
its round trips. A pooled connection is checked only when it has been idle long enough to have
been dropped (``ping_when_idle``), and a read that needs no transaction makes one round trip
(``Database.read``) instead of three (``BEGIN``, the statement, ``COMMIT``).
"""

from __future__ import annotations

import ssl
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import event, exc
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from evokai.core.config import Settings

_ASYNC_DRIVERS = {
    "postgres": "postgresql+asyncpg",
    "postgresql": "postgresql+asyncpg",
    "mysql": "mysql+aiomysql",
    "mariadb": "mysql+aiomysql",
    "sqlite": "sqlite+aiosqlite",
    "mssql": "mssql+aioodbc",
}


def async_url(url: str) -> str:
    """Pick the async driver for a URL (plain postgres://… URLs are accepted too).

    Returns:
        The URL with an async driver.
    """
    scheme, sep, rest = url.partition("://")
    if not sep or "+" in scheme:
        return url
    return f"{_ASYNC_DRIVERS.get(scheme, scheme)}://{rest}"


_TLS_PARAMS = ("sslmode", "sslrootcert", "ssl")


def postgres_tls(url: str, settings: Settings) -> tuple[str, ssl.SSLContext | bool | str | None]:
    """TLS for asyncpg from a libpq-style URL (``?sslmode=verify-full``) and the CA file setting.

    ``verify-full`` checks the chain and the host name, ``verify-ca`` the chain only, ``require``
    encrypts without checking, ``prefer``/``allow`` are passed to the driver, ``disable`` turns TLS
    off. The CA comes from ``sslrootcert`` in the
    URL or ``EVOKAI_DB_CA_FILE`` (else the system store).

    Returns:
        The URL without the libpq parameters asyncpg does not take, and the ``ssl`` argument
        (None = the driver's default).
    """
    if not url.startswith("postgresql+asyncpg"):
        return url, None
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    mode = query.get("sslmode") or ("verify-full" if settings.database_ssl else None)
    ca = query.get("sslrootcert") or settings.db_ca_file
    clean = urlunsplit(parts._replace(query=urlencode({
        k: v for k, v in query.items() if k not in _TLS_PARAMS
    })))  # fmt: skip
    if mode is None:
        return clean, None
    if mode == "disable":
        return clean, False
    if mode in {"prefer", "allow"}:
        return clean, mode
    ctx = ssl.create_default_context(cafile=ca)
    if mode == "require":
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    elif mode == "verify-ca":
        ctx.check_hostname = False
    return clean, ctx


SQLITE_BUSY_SECONDS = 30
"""How long a SQLite write waits for the one in progress before it fails."""


def _sqlite_pragmas(conn: Any, _record: Any) -> None:
    """Every SQLite connection: write-ahead log, so a read never waits for a write.

    In SQLite's default journal mode a read waits while another connection commits, and gives up
    with "database is locked" after the busy timeout: under concurrent turns (a red team run, a
    busy single-node deployment) a page that reads while results are written failed. With the
    write-ahead log readers and the one writer go on together; writers still take turns, each
    waiting up to ``SQLITE_BUSY_SECONDS``. An in-memory database keeps its own mode.
    """
    cur = conn.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_SECONDS * 1000}")
    finally:
        cur.close()


_IDLE_SINCE = "evokai_idle_since"


def ping_when_idle(engine: AsyncEngine, seconds: float) -> None:
    """Check a pooled connection before use only when it has been idle for over ``seconds``.

    The pool's ``pre_ping`` checks every connection at every checkout, and on asyncpg a check is
    three round trips (``BEGIN``, a ping, ``ROLLBACK``): with one checkout per repository call it
    was most of a request's waiting. What the check is for is a connection that went stale while
    it sat in the pool (the server or a NAT on the way closed it after minutes of silence, or the
    server restarted): those are checked as before, and replaced when the check fails (the pool
    retries the checkout with a new connection). A connection used in the last ``seconds`` is
    handed out as it is; if the server went away in between, the statement fails with a
    disconnect, the pool drops every connection older than that moment, and the next checkout
    connects afresh (as with ``pre_ping``, a request already running when the server goes away
    fails either way).
    """

    def checkin(_dbapi: Any, record: Any) -> None:
        record.info[_IDLE_SINCE] = time.monotonic()

    def checkout(dbapi: Any, record: Any, _proxy: Any) -> None:
        since = record.info.pop(_IDLE_SINCE, None)
        if since is None or time.monotonic() - since <= seconds:
            return
        try:
            alive = engine.dialect.do_ping(dbapi)
        except Exception as e:
            raise exc.DisconnectionError(f"stale pooled connection: {type(e).__name__}") from e
        if alive is False:
            raise exc.DisconnectionError("stale pooled connection")

    event.listen(engine.sync_engine, "checkin", checkin)
    event.listen(engine.sync_engine, "checkout", checkout)


def _refuse_flush(*_: Any) -> None:
    raise RuntimeError("Database.read() is for reads: write in Database.session().")


def _refuse_writes(state: Any) -> None:
    if state.is_insert or state.is_update or state.is_delete:
        _refuse_flush()


class Database:
    """The async engine and session factory."""

    def __init__(self, settings: Settings) -> None:
        """Create the engine.

        Args:
            settings: Deployment settings (URL, schema, TLS).
        """
        url, tls = postgres_tls(async_url(settings.database_url), settings)
        connect_args: dict = {}
        idle = settings.database_ping_after_idle_seconds
        kwargs: dict = {"pool_pre_ping": idle <= 0}
        if url.startswith("postgresql+asyncpg"):
            if tls is not None:
                connect_args["ssl"] = tls
            # Every session speaks UTC, whatever the server's or the role's time zone: the usage
            # series groups by the text of a timestamp and reads it as UTC (costs.service.daily).
            server_settings = {"timezone": "UTC"}
            if settings.database_schema:
                server_settings["search_path"] = settings.database_schema
            connect_args["server_settings"] = server_settings
        if url.startswith("sqlite"):
            kwargs = {}
            # How long a write waits for another one before "database is locked" (seconds).
            connect_args["timeout"] = SQLITE_BUSY_SECONDS
        if settings.database_schema:
            kwargs["execution_options"] = {"schema_translate_map": {None: settings.database_schema}}
        self.engine: AsyncEngine = create_async_engine(url, connect_args=connect_args, **kwargs)
        if url.startswith("sqlite"):
            event.listen(self.engine.sync_engine, "connect", _sqlite_pragmas)
        elif idle > 0:
            ping_when_idle(self.engine, idle)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession]:
        """A session in a transaction, committed on exit.

        Yields:
            The session.
        """
        async with self.sessions() as s, s.begin():
            yield s

    @asynccontextmanager
    async def read(self) -> AsyncGenerator[AsyncSession]:
        """A session for reads only, without a transaction: each statement is one round trip.

        ``session()`` wraps its statements in ``BEGIN`` and ``COMMIT``, two more round trips. A
        read needs neither: under Postgres's default isolation (read committed) every statement
        of a transaction sees the data committed when that statement starts, exactly as it does
        on its own. Not for ``SELECT ... FOR UPDATE`` (its lock lasts only for its statement here)
        nor for anything that writes: a flush or an insert, update or delete fails.

        Yields:
            The session.
        """
        async with self.engine.connect() as conn:
            auto = await conn.execution_options(isolation_level="AUTOCOMMIT")
            async with AsyncSession(bind=auto, expire_on_commit=False) as s:
                event.listen(s.sync_session, "before_flush", _refuse_flush)
                event.listen(s.sync_session, "do_orm_execute", _refuse_writes)
                yield s

    async def create_all(self) -> None:
        """For tests and SQLite dev; production uses the Alembic migrations."""
        from evokai.db.models import Base

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def close(self) -> None:
        """Dispose of the pool."""
        await self.engine.dispose()
