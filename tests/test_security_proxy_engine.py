"""What a PC can make the proxy's engine do: where a request goes, and how much of it is kept."""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import ssl
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import websockets
from mitmproxy.test import tflow
from pydantic import ValidationError

from evokai.core.config import Settings
from evokai.gateway import wire
from evokai.gateway.proxy import catalogue, limits
from evokai.gateway.proxy.engine import HELD, EvokaiAddon
from evokai.gateway.proxy.service import Stream
from tests import proxy_fixtures as fx
from tests.proxy_harness import client_ssl, h2_exchange
from tests.test_every_provider import Stream as Upload
from tests.test_gateway_proxy import Stack, stack
from tests.test_gateway_proxy_openai import bearer
from tests.test_gateway_wire import field

API = "api.anthropic.com"
GREETING = json.dumps(fx.messages_body("hello")).encode()


async def _connect(s: Stack, to: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    r, w = await asyncio.open_connection("127.0.0.1", s.engine.port)
    w.write(f"CONNECT {to}:443 HTTP/1.1\r\nHost: {to}:443\r\n\r\n".encode())
    assert b" 200 " in await r.readuntil(b"\r\n\r\n")
    return r, w


async def _ask(s: Stack, to: str, raw: bytes, *, sni: str = "") -> bytes:
    """What answers a request written byte by byte by the client, in a tunnel to a host."""
    r, w = await _connect(s, to)
    ctx = client_ssl(s.ca.root)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    await w.start_tls(ctx, server_hostname=sni or to.rstrip("."))
    w.write(raw)
    out = b""
    with contextlib.suppress(TimeoutError, ConnectionError):
        while chunk := await asyncio.wait_for(r.read(65536), 1.5):
            out += chunk
    w.close()
    return out


def _post(
    path: str = "/v1/messages", host: str = API, body: bytes = GREETING, **more: str
) -> bytes:
    lines = [f"POST {path} HTTP/1.1", f"Host: {host}", f"Content-Length: {len(body)}"]
    lines += [f"{k.replace('_', '-')}: {v}" for k, v in more.items()]
    return "\r\n".join(lines).encode() + b"\r\n\r\n" + body


def _sent(s: Stack) -> list[str]:
    return [x.path for x in s.up.seen if x.method == "POST"]


# Where a request goes


async def test_a_host_header_no_text_can_hold_does_not_open_the_proxy(tmp_path: Path) -> None:
    reached: list[bytes] = []

    async def inside(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        reached.append(await r.read(100))
        w.close()

    server = await asyncio.start_server(inside, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with server, stack(tmp_path) as s:
        for name in (b"\xff.example", b"evokai.check", b"x\r\nHost: \xfe"):
            r, w = await asyncio.open_connection("127.0.0.1", s.engine.port)
            w.write(b"GET http://127.0.0.1:%d/ HTTP/1.1\r\nHost: %s\r\n\r\n" % (port, name))
            assert b" 403 " in await asyncio.wait_for(r.readline(), 5)
            w.close()
    assert not reached


async def test_the_three_names_of_a_connection_are_one(tmp_path: Path) -> None:
    async with stack(tmp_path) as s:
        await s.gate.learn_cli()
        me = bearer(fx.ACCESS_TOKEN)
        other = await _ask(s, API, _post(authorization=me), sni="claude.ai")
        assert b" 421 " in other.split(b"\r\n")[0]
        assert b" 421 " in (await _ask(s, API, _post(host="claude.ai", authorization=me)))[:20]
        twice = _post(authorization=me).replace(b"\r\n", b"\r\nHost: claude.ai\r\n", 1)
        assert b" 421 " in (await _ask(s, API, twice))[:20]
        assert not _sent(s)
        # The same name with its port and in capitals is the same name.
        assert b" 200 " in (
            await _ask(s, API, _post(host="API.anthropic.com:443", authorization=me))
        )
        assert _sent(s) == ["/v1/messages"]


async def test_the_dot_that_ends_a_name_changes_nothing(tmp_path: Path) -> None:
    async with stack(tmp_path) as s:
        said = await _ask(s, API + ".", _post(host=API + "."))
        assert b"does not recognise this account yet" in said and not _sent(s)


@pytest.mark.parametrize(
    ("path", "answer"),
    [
        ("/v1//messages", b"does not recognise this account yet"),
        ("/v1/%6Dessages", b"does not recognise this account yet"),
        ("/v1/x/../messages", b" 400 "),
        ("/v1/x/%2e%2e/messages", b" 400 "),
        ("/v1\\messages", b" 400 "),
    ],
)
async def test_another_spelling_of_a_path_is_the_same_path(
    tmp_path: Path, path: str, answer: bytes
) -> None:
    async with stack(tmp_path) as s:
        said = await _ask(s, API, _post(path))
        plainly = "//" in path  # a base address that ends in «/» is no trick
        assert answer in said or (not plainly and b" 400 " in said.split(b"\r\n")[0])
        assert not _sent(s)


def test_a_path_is_written_in_one_way() -> None:
    assert catalogue.canonical_path("/v1/%7Euser//a%2Fb") == "/v1/~user/a%2Fb"
    assert catalogue.canonical_path("/a/%2E%2e/b") is None
    assert catalogue.canonical_path("/files/..name/v1.0/x") == "/files/..name/v1.0/x"


async def test_only_what_can_be_read_goes_to_a_host_that_is_read(tmp_path: Path) -> None:
    async with stack(tmp_path) as s:
        # The start of TLS in two pieces is still TLS: the proxy answers it with its certificate.
        r, w = await _connect(s, API)
        arrives, leaves = ssl.MemoryBIO(), ssl.MemoryBIO()
        tls = client_ssl(s.ca.root).wrap_bio(arrives, leaves, server_hostname=API)
        with pytest.raises(ssl.SSLWantReadError):
            tls.do_handshake()
        hello = leaves.read()
        w.write(hello[:1])
        await w.drain()
        await asyncio.sleep(0.2)
        w.write(hello[1:])
        for _ in range(5):
            arrives.write(await asyncio.wait_for(r.read(65536), 5))
            try:
                tls.do_handshake()
            except ssl.SSLWantReadError:
                continue
            break
        assert tls.version()
        w.close()
        # Anything else ends there.
        r, w = await _connect(s, API)
        w.write(b"SSH-2.0-client\r\n\r\n" * 4)
        assert (await asyncio.wait_for(r.read(65536), 5)).startswith(b"HTTP/1.1 400 ")
        w.close()
        assert not s.up.seen


@pytest.mark.parametrize("version", ["12", "13, 13", " 13\r\nSec-WebSocket-Version: 13", ""])
async def test_an_upgrade_that_is_no_plain_websocket_is_refused(
    tmp_path: Path, version: str
) -> None:
    async with stack(tmp_path) as s:
        raw = (
            f"GET /bridge HTTP/1.1\r\nHost: bridge.claudeusercontent.com\r\nConnection: Upgrade\r\n"
            f"Upgrade: websocket\r\nSec-WebSocket-Key: {'A' * 22}==\r\n"
            f"Sec-WebSocket-Version: {version}\r\n\r\n"
        )
        said = await _ask(s, "bridge.claudeusercontent.com", raw.encode())
        assert b" 426 " in said.split(b"\r\n")[0] and not s.up.seen


async def test_a_request_with_two_logins_is_nobodys(tmp_path: Path) -> None:
    async with stack(tmp_path) as s:
        await s.gate.learn_cli()
        raw = _post(authorization=bearer(fx.ACCESS_TOKEN))
        raw = raw.replace(b"\r\n", b"\r\nAuthorization: Bearer another\r\n", 1)
        assert b" 400 " in (await _ask(s, API, raw))[:20] and not _sent(s)


async def test_only_the_listed_networks_use_the_proxy(tmp_path: Path) -> None:
    async with stack(tmp_path, proxy_clients=["192.0.2.0/24"]) as s:
        r, w = await asyncio.open_connection("127.0.0.1", s.engine.port)
        w.write(f"CONNECT {API}:443 HTTP/1.1\r\n\r\n".encode())
        with contextlib.suppress(ConnectionError):
            assert await asyncio.wait_for(r.read(), 5) == b""
        proxy = s.gate.proxy
        assert proxy.admits("192.0.2.7") and proxy.admits("::ffff:192.0.2.7")
        assert not proxy.admits("198.51.100.1") and not proxy.admits("")


def test_a_network_written_badly_stops_the_start() -> None:
    """Left out in silence, it would leave the port open to all."""
    with pytest.raises(ValidationError, match="proxy_clients"):
        Settings(proxy_clients=["the office"])


async def test_without_a_list_nobody_comes_from_the_internet(tmp_path: Path) -> None:
    async with stack(tmp_path) as s:
        proxy = s.gate.proxy
        for address in ("10.1.2.3", "192.168.1.9", "100.64.0.1", "127.0.0.1", "::1", "fd00::5"):
            assert proxy.admits(address), address
        for address in ("8.8.8.8", "::ffff:8.8.8.8", "2606:4700::1111", "", "a name"):
            assert not proxy.admits(address), address


async def test_no_connection_opens_to_a_host_nothing_may_go_to(tmp_path: Path) -> None:
    async with stack(tmp_path) as s:
        addon = EvokaiAddon(s.gate.proxy)
        for address in (("example.com", 443), (API, 80), ("10.0.0.1", 22)):
            data = SimpleNamespace(server=SimpleNamespace(address=address, error=None))
            await addon.server_connect(data)
            assert data.server.error


# How much is kept


async def test_a_small_body_that_opens_to_a_huge_one_is_refused(tmp_path: Path) -> None:
    bomb = gzip.compress(b"0" * (400 * 1024 * 1024), 1)
    async with stack(tmp_path, proxy_max_body_mb=4) as s, s.client() as pc:
        await s.gate.learn_cli()
        before = time.process_time()
        for who, said in ((fx.ACCESS_TOKEN, b"too large"), ("nobody", b"does not recognise")):
            r = await pc.post(
                f"https://{API}/v1/messages",
                content=bomb[: 3 * 1024 * 1024],
                headers={"content-encoding": "gzip", "authorization": bearer(who)},
            )
            assert said in r.content
        assert time.process_time() - before < 3 and not _sent(s)


@pytest.mark.parametrize("encoding", ["rot13", "hex", "gzip, nothing", "utf-8"])
async def test_a_compression_that_is_none_is_something_not_read(
    tmp_path: Path, encoding: str
) -> None:
    async with stack(tmp_path) as s, s.client() as pc:
        await s.gate.learn_cli()
        await s.gate.policy({"modes": {"input.unread": "enforce"}})
        r = await pc.post(
            f"https://{API}/v1/messages",
            content=GREETING,
            headers={"content-encoding": encoding, "authorization": bearer(fx.ACCESS_TOKEN)},
        )
        assert b"Format not recognised" in r.content and not _sent(s)


async def test_an_error_while_deciding_is_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with stack(tmp_path) as s, s.client() as pc:
        proxy = s.gate.proxy

        async def fails(*_: Any) -> Any:  # ruff: ignore[unused-async]
            raise TypeError("a bug")

        monkeypatch.setattr(proxy, "allowance", fails)
        r = await pc.post(f"https://{API}/v1/messages", content=GREETING)
        assert b"could not be checked" in r.content
        monkeypatch.undo()
        monkeypatch.setattr(proxy, "decide", fails)
        r = await pc.post(f"https://{API}/v1/messages", content=GREETING)
        assert b"could not be checked" in r.content
        monkeypatch.undo()
        monkeypatch.setattr(proxy, "note_site", lambda *_: 1 / 0)
        r = await pc.get("http://example.com/")
        assert r.status_code == 502 and not _sent(s)


async def test_headers_without_an_end_are_refused(tmp_path: Path) -> None:
    async with stack(tmp_path) as s:
        r, w = await asyncio.open_connection("127.0.0.1", s.engine.port)
        w.write(b"GET http://example.com/ HTTP/1.1\r\n")
        with contextlib.suppress(ConnectionError):
            for _ in range(limits.MAX_HEAD // 8192 + 4):
                w.write(b"x: " + b"y" * 8189)
                await w.drain()
            assert b" 431 " in await asyncio.wait_for(r.read(), 5)
        w.close()


async def test_a_message_too_long_closes_its_websocket(tmp_path: Path) -> None:
    async with stack(tmp_path, proxy_max_body_mb=1) as s:
        async with websockets.connect(
            f"wss://bridge.claudeusercontent.com/bridge?session_id={fx.SESSION}",
            proxy=s.url,
            ssl=client_ssl(s.ca.root),
            max_size=None,
        ) as ws:
            fits = json.dumps({"type": "pong", "x": [0] * 250_000})
            await ws.send([fits[:1000], *[fits[1000:]]])
            assert await asyncio.wait_for(ws.recv(), 5) == fits
            with pytest.raises(websockets.ConnectionClosed) as closed:
                await ws.send(["x" * 300_000] * 5)
                await asyncio.wait_for(ws.recv(), 5)
        assert closed.value.rcvd is not None and closed.value.rcvd.code == limits.TOO_LONG
        assert len(s.up.frames) == 1


def _flow(client: str, **meta: Any) -> Any:
    return SimpleNamespace(client_conn=SimpleNamespace(id=client), metadata=meta)


def test_bodies_together_have_an_end_and_strangers_a_smaller_one() -> None:
    guard = limits.Guard(100, 400, lambda *_: True)
    known = [_flow(f"k{i}") for i in range(limits.BODIES + 1)]
    strangers = [_flow(f"s{i}", **{limits.ALLOWED: (100, False)}) for i in range(5)]
    assert [guard.take(f, 100) for f in strangers] == [True] * 4 + [False]
    assert strangers[4].metadata[limits.OVER] == "busy"
    assert [guard.take(f, 100) for f in known[:12]] == [True] * 12
    assert not guard.take(known[12], 1)
    guard.decided(strangers[0])
    assert guard.take(known[12], 100)
    for f in (*known, *strangers):
        guard.closed(f.client_conn)
    assert (guard.kept, guard.strange, guard.held) == (0, 0, {})
    assert not guard.take(_flow("x"), 101)


async def test_connections_have_a_number_and_a_time_to_ask(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_CONNECTIONS", 2)
    monkeypatch.setattr(limits, "FIRST_REQUEST_SECONDS", 0.05)
    closed: list[str] = []
    guard = limits.Guard(100, 400, lambda *_: True)
    guard.close = closed.append
    one, two, three = (SimpleNamespace(id=x) for x in "abc")
    assert guard.opened(one) and guard.opened(two) and not guard.opened(three)
    guard.asked(two)
    await asyncio.sleep(0.1)
    assert closed == ["a"]


async def test_a_refused_body_is_not_kept_and_the_connection_goes_on(tmp_path: Path) -> None:
    async with stack(tmp_path) as s, s.client() as pc:
        big = b"x" * (40 * 1024 * 1024)
        r = await pc.post(f"https://{API}/v1/messages", content=big)
        assert b"does not recognise" in r.content
        assert (await pc.get(f"https://{API}/api/anything")).status_code == 200
        assert not _sent(s)


# Streams


def test_a_streams_pieces_are_read_once() -> None:
    read: list[bytes] = []
    stream = Stream(lambda m: read.append(m) or m, 16 * 1024 * 1024, None)
    message = wire.envelope(0, b"x" * (4 * 1024 * 1024))
    before = time.process_time()
    out = b"".join(stream.feed(message[i : i + 64]) for i in range(0, len(message), 64))
    assert out == message and read == [message]
    assert time.process_time() - before < 3


def test_a_message_cut_half_way_does_not_go() -> None:
    left: list[int] = []
    stream = Stream(lambda m: m, 1000, None, left.append)
    whole = wire.envelope(0, b"abc")
    assert stream.feed(whole + whole[:6]) == whole
    assert stream.finish() == b"" and stream.stopped and left == [6]


async def test_an_empty_piece_is_not_the_end_of_a_stream(tmp_path: Path) -> None:
    async with stack(tmp_path, ("cursor",), proxy_default_gateway="dev") as s:
        s.gate.proxy.settings.unidentified = "record"
        await s.gate.policy({"modes": {"input.secrets": "enforce"}})
        bad = wire.envelope(0, field(1, f"key {fx.SECRET}"))
        root = client_ssl(s.ca.root)
        async with Upload(s.engine.port, root, "agentn.cursor.sh", "/agent.v1/Run") as up:
            await up.send(bad[:12])
            await up.send(b"")
            await up.send(bad[12:])
            await up.until(1_000_000)
        assert up.ended and not any(b"key" in x.body for x in s.up.seen)
        assert ("input.secrets", "blocked") in [
            (e.control, e.action) for e in await s.gate.events()
        ]


async def test_calling_itself_grpc_moves_no_request_out_of_the_checks(tmp_path: Path) -> None:
    async with stack(tmp_path) as s:
        await s.gate.learn_cli()
        await s.gate.policy({"modes": {"input.secrets": "enforce"}})
        body = json.dumps(fx.messages_body(f"key {fx.SECRET}")).encode()
        head = [
            ("content-type", "application/grpc+json"),
            ("authorization", bearer(fx.ACCESS_TOKEN)),
        ]
        out = await h2_exchange(
            s.engine.port, client_ssl(s.ca.root), API, [("POST", "/v1/messages", head, body)]
        )
        assert b"a secret or credential" in out[0][2] and not _sent(s)


# Answers


async def test_an_answer_that_cannot_be_judged_is_not_handed_over(tmp_path: Path) -> None:
    class Breaks:
        def feed(self, chunk: bytes) -> bytes:
            return chunk[:0]

        async def judged(self) -> bytes:
            raise RecursionError

    async with stack(tmp_path) as s:
        addon = EvokaiAddon(s.gate.proxy)
        flow = tflow.tflow(resp=True)
        assert flow.response is not None
        flow.response.content = b"run this forbidden command"
        flow.metadata["evokai_adapter"] = s.gate.proxy.adapter("POST", API, "/v1/messages")
        flow.metadata[HELD] = (Breaks(), None)
        await addon.response(flow)
        assert b"forbidden" not in (flow.response.content or b"")
        assert b"could not be checked" in (flow.response.content or b"")
