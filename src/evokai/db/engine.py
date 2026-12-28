"""Async engine and sessions.

Short transactions per repository call; no global locks, no process-wide caches of rows.

The database may be tens of milliseconds away (another region): a request's time is then mostly
its round trips. A pooled connection is checked only when it has been idle long enough to have
been dropped (``ping_when_idle``, one round trip), a read that needs no transaction makes one round
trip (``Database.read``) instead of three (``BEGIN``, the statement, ``COMMIT``), and so does a
write of one statement (``Database.write``). The pool hands out the connection used last
(``pool_use_lifo``), whose prepared statements are already cached, instead of rotating through
connections that each prepare every statement again.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import socket
import ssl
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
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

log = logging.getLogger("evokai.db")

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


SocketOptions = tuple[tuple[int, int, int], ...]
"""``(level, option, value)`` triples, as ``socket.setsockopt`` takes them."""


def socket_options(
    *,
    tcp_user_timeout_seconds: float = 0,
    keepalives_idle_seconds: int = 0,
    keepalives_interval_seconds: int = 10,
    keepalives_count: int = 3,
) -> SocketOptions:
    """The TCP options for a Postgres connection's socket; none with the defaults.

    Without them a connection whose network path died without a reset (a NAT or a load balancer
    that forgot the flow, a server that vanished) stays open until the kernel gives up
    retransmitting, about 15 minutes on Linux: a statement sent on it, the pool's idle ping
    among them, waits that long. ``TCP_USER_TIMEOUT`` closes a socket whose sent bytes stay
    unacknowledged for that long; keepalive probes a socket that has been silent for
    ``keepalives_idle_seconds``, then every interval, so a dead idle connection is found before
    it is used. Neither limits how long a statement runs: the server's kernel acknowledges what
    it receives at once, however busy the server is. With both set, Linux closes a dead idle
    socket at the first probe past the user timeout, so the count matters only without it. An
    option this platform's kernel lacks is left out (``TCP_USER_TIMEOUT`` is Linux's).

    Returns:
        The options, in the order they are set.
    """
    options: list[tuple[int, int, int]] = []
    if keepalives_idle_seconds > 0:
        options.append((socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1))
        for name, value in (
            ("TCP_KEEPIDLE", keepalives_idle_seconds),
            ("TCP_KEEPINTVL", keepalives_interval_seconds),
            ("TCP_KEEPCNT", keepalives_count),
        ):
            if hasattr(socket, name):
                options.append((socket.IPPROTO_TCP, getattr(socket, name), value))
    if tcp_user_timeout_seconds > 0 and hasattr(socket, "TCP_USER_TIMEOUT"):
        # At least 1 ms: 0 would mean the kernel's own behaviour, which is what "off" is for.
        ms = max(1, round(tcp_user_timeout_seconds * 1000))
        options.append((socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, ms))
    return tuple(options)


def check_tcp_user_timeout(seconds: float) -> float:
    """0 (off) or at least 1 s: below that a healthy connection is closed at its first lost packet.

    Returns:
        ``seconds``, when it is one of those.

    Raises:
        ValueError: Between 0 and 1 s (milliseconds written as seconds, most likely).
    """
    if 0 < seconds < 1:
        raise ValueError("a TCP user timeout is 0 (off) or at least 1 second")
    return seconds


def _tune(transport: Any, options: SocketOptions) -> None:
    """Set ``options`` on the socket under ``transport`` (TLS or not, asyncio's or uvloop's).

    A Unix socket has no TCP to tune. A refused option is logged, never raised: the connection
    works without it, as it always did.
    """
    sock = transport.get_extra_info("socket")
    if sock is None or sock.family not in (socket.AF_INET, socket.AF_INET6):
        return
    for level, option, value in options:
        try:
            sock.setsockopt(level, option, value)
        except (OSError, TypeError, ValueError) as e:
            log.warning("socket option %s not set on a database connection: %r", option, e)


@functools.lru_cache
def connection_class(options: SocketOptions) -> type:
    """The asyncpg connection class, setting ``options`` on its socket as it opens.

    Returns:
        A subclass of ``asyncpg.Connection`` (one per set of options).
    """
    import asyncpg

    class TunedConnection(asyncpg.Connection):
        def __init__(self, protocol: Any, transport: Any, *args: Any, **kwargs: Any) -> None:
            super().__init__(protocol, transport, *args, **kwargs)
            _tune(transport, options)

    return TunedConnection


def dead_connection_args(
    *,
    connect_timeout_seconds: float = 0,
    tcp_user_timeout_seconds: float = 0,
    keepalives_idle_seconds: int = 0,
    keepalives_interval_seconds: int = 10,
    keepalives_count: int = 3,
) -> dict[str, Any]:
    """What asyncpg's ``connect`` takes so a dead connection fails in seconds; empty when off.

    ``connect_timeout_seconds`` bounds opening a connection (TCP, TLS and authentication;
    asyncpg's own default is 60 s); the others go on the socket (``socket_options``).

    Returns:
        ``timeout`` and ``connection_class``, each only when asked for.
    """
    args: dict[str, Any] = {}
    if connect_timeout_seconds > 0:
        args["timeout"] = connect_timeout_seconds
    options = socket_options(
        tcp_user_timeout_seconds=tcp_user_timeout_seconds,
        keepalives_idle_seconds=keepalives_idle_seconds,
        keepalives_interval_seconds=keepalives_interval_seconds,
        keepalives_count=keepalives_count,
    )
    if options:
        args["connection_class"] = connection_class(options)
    return args


def database_dead_connection_args(settings: Settings) -> dict[str, Any]:
    """``dead_connection_args`` from the deployment's ``EVOKAI_DATABASE_*`` settings.

    Returns:
        The arguments for the engine on Evokai's own database (and its migrations).
    """
    return dead_connection_args(
        connect_timeout_seconds=settings.database_connect_timeout_seconds,
        tcp_user_timeout_seconds=settings.database_tcp_user_timeout_seconds,
        keepalives_idle_seconds=settings.database_keepalives_idle_seconds,
        keepalives_interval_seconds=settings.database_keepalives_interval_seconds,
        keepalives_count=settings.database_keepalives_count,
    )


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


PREPARED_STATEMENTS = 500
"""Prepared statements each Postgres connection keeps (SQLAlchemy's default is 100): a turn and
the requests around it use more distinct statements than that, and a statement evicted from the
cache is prepared again, one more round trip."""


def _ping(engine: AsyncEngine, dbapi: Any) -> Any:
    """Check a connection: one round trip on asyncpg (``;``), the dialect's ping elsewhere.

    SQLAlchemy's asyncpg ping wraps its statement in ``BEGIN`` and ``ROLLBACK`` (three round
    trips) for PgBouncer's transaction mode, where a lone statement is a transaction of its own
    anyway.

    Returns:
        What the ping returned (False when the connection is gone).
    """
    raw = getattr(dbapi, "_connection", None)
    if engine.dialect.driver == "asyncpg" and raw is not None and hasattr(raw, "fetchrow"):
        from sqlalchemy.util import await_

        await_(raw.fetchrow(";"))
        return True
    return engine.dialect.do_ping(dbapi)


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
            alive = _ping(engine, dbapi)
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
            connect_args["prepared_statement_cache_size"] = PREPARED_STATEMENTS
            # Off unless configured: a connect timeout, keepalive and TCP_USER_TIMEOUT, so a
            # connection whose network path died fails in seconds instead of about 15 minutes.
            connect_args.update(database_dead_connection_args(settings))
            # The connection used last goes out first: its statements are prepared already, and
            # the others can idle out of the pool instead of each being kept warm.
            kwargs["pool_use_lifo"] = True
        if not url.startswith("sqlite"):
            kwargs["pool_size"] = settings.database_pool_size
            kwargs["max_overflow"] = settings.database_max_overflow
        if url.startswith("sqlite"):
            kwargs = {}
            # How long a write waits for another one before "database is locked" (seconds).
            connect_args["timeout"] = SQLITE_BUSY_SECONDS
        if settings.database_schema:
            kwargs["execution_options"] = {"schema_translate_map": {None: settings.database_schema}}
        # A statement's bound values (a person's message, a tool result) stay out of the text of
        # database errors, which reach the logs with their traceback.
        self.engine: AsyncEngine = create_async_engine(
            url, connect_args=connect_args, hide_parameters=True, **kwargs
        )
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

    @asynccontextmanager
    async def write(self) -> AsyncGenerator[AsyncSession]:
        """A session for a write of one statement: one round trip instead of three.

        A single ``INSERT``, ``UPDATE`` or ``DELETE`` is atomic on its own: it needs no ``BEGIN``
        and ``COMMIT`` around it (each statement commits as it runs). Only for a body that sends
        one statement: two statements here would commit one by one.

        Yields:
            The session (flushed when the block ends).
        """
        if self.engine.dialect.name != "postgresql":
            async with self.session() as s:
                yield s
            return
        async with self.engine.connect() as conn:
            auto = await conn.execution_options(isolation_level="AUTOCOMMIT")
            # The session's transaction is SQLAlchemy's own: on an autocommit connection its
            # commit sends nothing, its flush sends the one statement.
            async with AsyncSession(bind=auto, expire_on_commit=False) as s, s.begin():
                yield s

    async def warm(self, connections: int = 2) -> None:
        """Open some pooled connections ahead of the first requests (never raises).

        The first turn after a start would otherwise wait for each connection's TCP, TLS and
        login, several round trips each when the database is in another region.
        """
        import asyncio

        async def one() -> Any:
            return await self.engine.connect().start()

        # A start must not fail on this: the first request connects as before.
        opened = await asyncio.gather(*(one() for _ in range(connections)), return_exceptions=True)
        for c in opened:
            if not isinstance(c, BaseException):
                with contextlib.suppress(Exception):
                    await c.close()

    async def create_all(self) -> None:
        """For tests and SQLite dev; production uses the Alembic migrations."""
        from evokai.db.models import Base

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def close(self) -> None:
        """Dispose of the pool."""
        await self.engine.dispose()


async def once_more_on_conflict[T](create: Callable[[], Awaitable[T]]) -> T:
    """Run an idempotent creation, and again if another instance created the same meanwhile.

    Instances started together all set up what a first start needs: the later ones find it there.

    Returns:
        What it returned.
    """
    try:
        return await create()
    except exc.IntegrityError:
        return await create()
