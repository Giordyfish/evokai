"""A Postgres connection whose network path died fails in seconds, when the deployment asks.

Without a reset from the network such a connection looks open: what is sent on it (a statement,
the pool's ping of an idle connection) waits until the kernel stops retransmitting, about 15
minutes on Linux. ``EVOKAI_DATABASE_CONNECT_TIMEOUT_SECONDS``, ``_TCP_USER_TIMEOUT_SECONDS`` and
``_KEEPALIVES_*`` bound that (``evokai.db.engine.dead_connection_args``); they are off by default.
These check that the defaults change nothing, that the options reach asyncpg (the service's pool,
the migrations, the ``sql`` connector) and that asyncpg's own connect builds the connection that
sets them on its socket. The last test does it on a real connection when
``EVOKAI_TEST_DATABASE_URL`` names a Postgres database.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import struct
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError

from evokai.connectors.sql import SqlConfig, SqlConnector
from evokai.core.config import Settings
from evokai.db import engine as db_engine
from evokai.db.engine import Database

LINUX = pytest.mark.skipif(
    not hasattr(socket, "TCP_USER_TIMEOUT"), reason="TCP_USER_TIMEOUT is Linux's"
)
PG = os.environ.get("EVOKAI_TEST_DATABASE_URL")
postgres_only = pytest.mark.skipif(not PG, reason="needs EVOKAI_TEST_DATABASE_URL")
URL = "postgresql+asyncpg://evokai_app@db.internal:5432/evokai"
ROOT = Path(__file__).resolve().parents[1]

#: The values the docs suggest: 10 s to connect, 15 s unacknowledged, probes after 30 s idle.
ON = {
    "database_connect_timeout_seconds": 10,
    "database_tcp_user_timeout_seconds": 15,
    "database_keepalives_idle_seconds": 30,
    "database_keepalives_interval_seconds": 10,
    "database_keepalives_count": 3,
}


def _settings(**values: Any) -> Settings:
    """Settings from ``values`` and the environment only: no ``.env`` of the working directory."""
    return Settings(_env_file=None, **values)


class Refused(Exception):
    """What the fake ``asyncpg.connect`` raises once it has seen its arguments."""


@pytest.fixture
def connect_seen(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """``asyncpg.connect``, recording its arguments and connecting nowhere.

    Returns:
        The keyword arguments of the last call.
    """
    seen: dict[str, Any] = {}

    async def connect(*_args: Any, **kwargs: Any) -> None:  # ruff: ignore[unused-async]
        seen.clear()
        seen.update(kwargs)
        raise Refused

    monkeypatch.setattr(asyncpg, "connect", connect)
    return seen


async def _connect(db: Database) -> None:
    try:
        with pytest.raises(Refused):
            async with db.engine.connect():
                pass
    finally:
        await db.close()


# ------------------------------------------------------------ off by default


def test_the_defaults_are_off() -> None:
    s = _settings()
    assert s.database_connect_timeout_seconds == 0
    assert s.database_tcp_user_timeout_seconds == 0
    assert s.database_keepalives_idle_seconds == 0
    assert db_engine.database_dead_connection_args(s) == {}
    assert db_engine.socket_options() == ()


async def test_by_default_the_pool_connects_as_before(connect_seen: dict[str, Any]) -> None:
    await _connect(Database(_settings(database_url=URL)))
    assert connect_seen["host"] == "db.internal"
    assert "timeout" not in connect_seen  # asyncpg's own 60 s
    assert "connection_class" not in connect_seen


# ------------------------------------------------------------ on


@LINUX
def test_the_suggested_values_bound_a_dead_socket_and_probe_an_idle_one() -> None:
    args = db_engine.database_dead_connection_args(_settings(**ON))
    assert args["timeout"] == 10
    assert issubclass(args["connection_class"], asyncpg.Connection)
    assert db_engine.socket_options(tcp_user_timeout_seconds=15, keepalives_idle_seconds=30) == (
        (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),
        (socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 30),
        (socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 10),
        (socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3),
        (socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 15000),
    )


@LINUX
def test_the_environment_sets_them_one_by_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVOKAI_DATABASE_TCP_USER_TIMEOUT_SECONDS", "7.5")
    monkeypatch.setenv("EVOKAI_DATABASE_KEEPALIVES_IDLE_SECONDS", "45")
    s = _settings()
    args = db_engine.database_dead_connection_args(s)
    assert "timeout" not in args  # the connect timeout stays the driver's
    options = db_engine.socket_options(
        tcp_user_timeout_seconds=s.database_tcp_user_timeout_seconds,
        keepalives_idle_seconds=s.database_keepalives_idle_seconds,
    )
    assert (socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 7500) in options
    assert (socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 45) in options
    assert args["connection_class"] is db_engine.connection_class(options)

    monkeypatch.setenv("EVOKAI_DATABASE_CONNECT_TIMEOUT_SECONDS", "4")
    monkeypatch.delenv("EVOKAI_DATABASE_TCP_USER_TIMEOUT_SECONDS")
    monkeypatch.delenv("EVOKAI_DATABASE_KEEPALIVES_IDLE_SECONDS")
    assert db_engine.database_dead_connection_args(_settings()) == {"timeout": 4}


def test_the_values_stay_within_what_the_kernel_takes() -> None:
    for name, value in (
        ("database_connect_timeout_seconds", -1),
        ("database_connect_timeout_seconds", 301),
        ("database_tcp_user_timeout_seconds", 3601),
        ("database_tcp_user_timeout_seconds", 0.015),  # milliseconds written as seconds
        ("database_keepalives_idle_seconds", 32768),
        ("database_keepalives_interval_seconds", 0),
        ("database_keepalives_count", 128),
    ):
        with pytest.raises(ValidationError):
            _settings(**{name: value})
    with pytest.raises(ValidationError):
        SqlConfig(dsn_env="CRM_DATABASE_URL", tables=["t"], tcp_user_timeout_seconds=0.5)
    assert _settings(database_tcp_user_timeout_seconds=1).database_tcp_user_timeout_seconds == 1


async def test_the_pool_connects_with_them(connect_seen: dict[str, Any]) -> None:
    s = _settings(database_url=URL, **ON)
    await _connect(Database(s))
    assert connect_seen["timeout"] == 10
    assert (
        connect_seen["connection_class"]
        is db_engine.database_dead_connection_args(s)["connection_class"]
    )
    # What the engine passed before is still passed.
    assert connect_seen["server_settings"]["timezone"] == "UTC"


def test_the_migrations_connect_with_them(connect_seen: dict[str, Any]) -> None:
    cfg = Config()  # no file: the tests' logging stays as it is
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["settings"] = _settings(database_url=URL, **ON)
    with pytest.raises(Refused):
        command.upgrade(cfg, "head")
    assert connect_seen["timeout"] == 10
    assert issubclass(connect_seen["connection_class"], asyncpg.Connection)


async def test_the_sql_connector_connects_with_its_own(
    monkeypatch: pytest.MonkeyPatch, connect_seen: dict[str, Any]
) -> None:
    monkeypatch.setenv("CRM_DATABASE_URL", "postgres://reader@crm.internal:5432/crm")
    dsn, tables = "CRM_DATABASE_URL", ["public.customers"]

    off = SqlConnector("crm", SqlConfig(dsn_env=dsn, tables=tables))
    with pytest.raises(Refused):
        async with off.engine().connect():
            pass
    await off.close()
    assert connect_seen["host"] == "crm.internal"
    assert "timeout" not in connect_seen
    assert "connection_class" not in connect_seen

    on = SqlConnector(
        "crm",
        SqlConfig(
            dsn_env=dsn,
            tables=tables,
            connect_timeout_seconds=5,
            tcp_user_timeout_seconds=15,
            keepalives_idle_seconds=30,
        ),
    )
    with pytest.raises(Refused):
        async with on.engine().connect():
            pass
    await on.close()
    assert connect_seen["timeout"] == 5
    assert issubclass(connect_seen["connection_class"], asyncpg.Connection)


# ------------------------------------------------------------ on the socket


class Transport:
    def __init__(self, sock: Any) -> None:
        self.sock = sock

    def get_extra_info(self, name: str, default: Any = None) -> Any:
        return self.sock if name == "socket" else default


@LINUX
def test_they_are_set_on_the_socket() -> None:
    options = db_engine.socket_options(tcp_user_timeout_seconds=15, keepalives_idle_seconds=30)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        db_engine._tune(Transport(sock), options)
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) == 1
        assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE) == 30
        assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL) == 10
        assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT) == 3
        assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT) == 15000


def test_a_unix_socket_or_none_is_left_alone(caplog: pytest.LogCaptureFixture) -> None:
    options = ((socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),)
    with caplog.at_level(logging.DEBUG, logger="evokai.db"):
        db_engine._tune(Transport(None), options)
        left, right = socket.socketpair(socket.AF_UNIX)
        with left, right:
            db_engine._tune(Transport(left), options)
            assert left.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) == 0
    assert caplog.records == []  # not tried, so not refused either


def test_a_refused_option_is_logged_and_the_connection_kept(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Stubborn:
        family = socket.AF_INET

        def setsockopt(self, *_args: Any) -> None:
            raise OSError(22, "Invalid argument")

    with caplog.at_level(logging.WARNING, logger="evokai.db"):
        db_engine._tune(Transport(Stubborn()), ((socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),))
    assert "not set on a database connection" in caplog.text


async def _stub_postgres(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Just enough of a server for asyncpg to open a connection: trust, then idle."""
    (length,) = struct.unpack("!i", await reader.readexactly(4))
    await reader.readexactly(length - 4)  # the startup message

    def message(kind: bytes, body: bytes) -> bytes:
        return kind + struct.pack("!i", len(body) + 4) + body

    writer.write(
        message(b"R", struct.pack("!i", 0))  # AuthenticationOk
        + message(b"S", b"server_version\x0017.0\x00")
        + message(b"S", b"client_encoding\x00UTF8\x00")
        + message(b"S", b"integer_datetimes\x00on\x00")
        + message(b"K", struct.pack("!ii", 1, 2))
        + message(b"Z", b"I")  # ReadyForQuery
    )
    await writer.drain()
    with contextlib.suppress(Exception):
        while await reader.read(1024):
            pass
    writer.close()


def _options_of(connection: Any) -> tuple[int, int, int]:
    sock = connection._transport.get_extra_info("socket")
    return (
        sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE),
        sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE),
        sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT),
    )


@LINUX
async def test_asyncpg_builds_the_tuned_connection_on_a_real_socket() -> None:
    """asyncpg's own connect, through the class's constructor, onto a loopback socket."""
    server = await asyncio.start_server(_stub_postgres, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        connection = await asyncpg.connect(
            host="127.0.0.1",
            port=port,
            user="u",
            database="db",
            ssl=False,
            **db_engine.database_dead_connection_args(_settings(**ON)),
        )
        try:
            assert type(connection).__name__ == "TunedConnection"
            assert _options_of(connection) == (1, 30, 15000)
        finally:
            connection.terminate()
    finally:
        server.close()
        await server.wait_closed()


@postgres_only
@LINUX
async def test_a_real_pooled_connection_carries_them() -> None:
    db = Database(_settings(database_url=PG, **ON))
    try:
        async with db.engine.connect() as conn:
            raw = await conn.get_raw_connection()
            if raw.driver_connection is None or not hasattr(raw.driver_connection, "_transport"):
                pytest.skip("not asyncpg")
            sock = raw.driver_connection._transport.get_extra_info("socket")
            if sock.family not in (socket.AF_INET, socket.AF_INET6):
                pytest.skip("a Unix socket has no TCP to tune")
            assert _options_of(raw.driver_connection) == (1, 30, 15000)
    finally:
        await db.close()
