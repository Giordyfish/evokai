"""With Evokai closed, a session that was already open goes on: nothing is read or changed."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import sys
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from evokai.desktop import profile, straight

MAIL = "ada" + "@" + "acme-widgets.com"


def _free() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class Provider:
    """What stands for the providers: it keeps what it was sent and answers slowly when asked."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, str], bytes]] = []
        self.port = 0
        self.go_on = asyncio.Event()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
        headers = {k.lower(): v for k, _, v in (x.partition(": ") for x in head[1:] if x)}
        body = await reader.readexactly(int(headers.get("content-length", 0)))
        self.seen.append((head[0], headers, body))
        writer.write(b"HTTP/1.1 200 OK\r\nx-from: provider\r\nconnection: close\r\n\r\nfirst ")
        await writer.drain()
        if b"slowly" in body:
            await self.go_on.wait()
        writer.write(b"last")
        await writer.drain()
        writer.close()


@pytest.fixture
async def provider() -> AsyncIterator[Provider]:
    p = Provider()
    server = await asyncio.start_server(p.handle, "127.0.0.1", 0)
    p.port = server.sockets[0].getsockname()[1]
    yield p
    p.go_on.set()
    server.close()


@pytest.fixture
def home(tmp_path: Path) -> Iterator[Path]:
    yield tmp_path
    straight.end(tmp_path)  # nothing stays behind


async def _until(true: Any, seconds: float = 20) -> None:
    for _ in range(int(seconds * 20)):
        if await asyncio.to_thread(true):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("it did not happen in time")


async def _begin(home: Path, provider: Provider, *tunnels: int) -> str:
    port = _free()
    up = f"http://127.0.0.1:{provider.port}"
    upstreams = {
        "anthropic": up,
        "openai": f"{up}/v1",
        "chatgpt": f"{up}/codex",
        "google": up,
        "mistral": f"{up}/v1",
    }
    straight.begin(home, port, upstreams, list(tunnels))
    await _until(lambda: straight.at_work(home) == port)
    return f"http://127.0.0.1:{port}/agent"


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(trust_env=False, timeout=20)


async def test_everything_goes_on_as_it_is(home: Path, provider: Provider) -> None:
    base = await _begin(home, provider)
    body = {"messages": [{"role": "user", "content": f"Write to {MAIL}"}]}
    claims = base64.urlsafe_b64encode(b'{"https://api.openai.com/auth": {}}').decode().rstrip("=")
    async with _client() as c:
        r = await c.post(
            f"{base}/gw/anthropic/v1/messages?beta=true",
            json=body,
            headers={"x-api-key": "theirs", "x-evokai-key": "ours", "x-evokai-desktop": "1"},
        )
        assert (r.status_code, r.text, r.headers["x-from"]) == (200, "first last", "provider")
        line, headers, sent = provider.seen[-1]
        assert line == "POST /v1/messages?beta=true HTTP/1.1"
        assert json.loads(sent) == body and headers["x-api-key"] == "theirs"
        assert not [k for k in headers if "evokai" in k]
        for path, login, at in (
            ("openai/v1/responses", "Bearer sk-1", "/v1/responses"),
            ("openai/v1/responses", f"Bearer a.{claims}.b", "/codex/responses"),
            ("mistral/v1/chat/completions", "Bearer x", "/v1/chat/completions"),
            ("google/v1beta/models/g:generateContent", "", "/v1beta/models/g:generateContent"),
        ):
            await c.post(f"{base}/gw/{path}", json={}, headers={"authorization": login})
            assert provider.seen[-1][0] == f"POST {at} HTTP/1.1"
        await c.get(f"{base}/gw/openai/v1/models", headers={"authorization": "Bearer sk-1"})
        assert provider.seen[-1][0] == "GET /v1/models HTTP/1.1"


async def test_the_rest_of_evokai_is_not_there(home: Path, provider: Provider) -> None:
    base = await _begin(home, provider)
    async with _client() as c:
        for path in ("gw/marks", "v1/desktop/proof?asked=x", "admin/", "gw/other/v1/messages"):
            assert (await c.get(f"{base}/{path}")).status_code == 404
        pac = await c.get(f"{base}/v1/desktop/proxy.pac?v=1")
        assert "DIRECT" in pac.text and "PROXY" not in pac.text
        named = await c.post(f"{base}/gw/anthropic/v1/messages", headers={"host": "evil.example"})
        assert named.status_code == 403 and not provider.seen


async def test_a_provider_that_does_not_answer(home: Path, provider: Provider) -> None:
    base = await _begin(home, provider)
    straight_note = json.loads((home / straight.NOTE).read_text())
    assert straight_note["port"] == int(base.split(":")[2].split("/")[0])
    provider.port = 0
    straight.end(home)
    straight.begin(home, _free(), {"anthropic": f"http://127.0.0.1:{_free()}"}, [])
    await _until(lambda: straight.at_work(home) is not None)
    async with _client() as c:
        url = f"http://127.0.0.1:{straight.at_work(home)}/agent/gw/anthropic/v1/messages"
        r = await c.post(url, json={})
    assert r.status_code == 502 and r.json()["error"]["type"] == "api_error"


async def test_a_tunnel_is_not_opened(home: Path, provider: Provider) -> None:
    port = _free()
    await _begin(home, provider, port)
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(b"CONNECT 127.0.0.1:%d HTTP/1.1\r\nhost: x\r\n\r\n" % provider.port)
    assert b" 200 " in await reader.readuntil(b"\r\n\r\n")
    writer.write(b"POST /in/a/tunnel HTTP/1.1\r\ncontent-length: 2\r\n\r\nhi")
    assert (await reader.read()).endswith(b"first last")
    assert provider.seen[-1][0] == "POST /in/a/tunnel HTTP/1.1"
    writer.close()
    for asked, said in ((b"GET http://a.example/ HTTP/1.1", b" 501 "), (b"nothing", b"")):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(asked + b"\r\n\r\n")
        assert said in await reader.read()
        writer.close()


async def test_it_leaves_at_once_and_lets_an_answer_finish(home: Path, provider: Provider) -> None:
    tunnel = _free()
    base = await _begin(home, provider, tunnel)
    port = straight.at_work(home)
    assert port is not None
    async with (
        _client() as c,
        c.stream("POST", f"{base}/gw/anthropic/v1/messages", content=b"slowly") as r,
    ):
        parts = r.aiter_text()
        assert await anext(parts) == "first "
        t0 = time.monotonic()
        await asyncio.to_thread(straight.end, home)
        assert time.monotonic() - t0 < 3
        profile.bind(port).close()  # free for Evokai
        profile.bind(tunnel).close()
        provider.go_on.set()
        assert "".join([x async for x in parts]) == "last"
    assert straight.at_work(home) is None and not (home / straight.NOTE).exists()


async def test_it_waits_for_the_port_and_gives_way_to_a_newer_one(
    home: Path, provider: Provider
) -> None:
    held = profile.bind(0)
    held.listen()
    port = held.getsockname()[1]
    upstreams = {"anthropic": f"http://127.0.0.1:{provider.port}"}
    straight.begin(home, port, upstreams, [])
    first = json.loads((home / straight.NOTE).read_text())["name"]
    straight.begin(home, port, upstreams, [])
    await asyncio.sleep(0.5)
    held.close()
    await _until(lambda: straight.at_work(home) == port)
    assert json.loads((home / straight.NOTE).read_text())["name"] != first


async def test_closing_and_opening_evokai(home: Path, provider: Provider) -> None:
    """The real program, twice: a session opened with the first one works all along."""
    port = _free()
    profile.write(home, port=port)
    env = {
        **os.environ,
        "EVOKAI_DESKTOP_DIR": str(home),
        "HOME": str(home / "person"),
        "USERPROFILE": str(home / "person"),
        "EVOKAI_GATEWAY_ANTHROPIC_URL": f"http://127.0.0.1:{provider.port}",
        "XDG_CONFIG_HOME": str(home / "person" / ".config"),
    }
    for name in ("DBUS_SESSION_BUS_ADDRESS", "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        env.pop(name, None)  # nothing of whoever runs the tests
    (home / "person").mkdir()
    url = f"http://127.0.0.1:{port}/agent"

    async def start() -> asyncio.subprocess.Process:
        run = await asyncio.create_subprocess_exec(
            *(sys.executable, "-m", "evokai.cli", "desktop", "run", "--window"),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=env,
        )
        assert run.stdout is not None
        async with asyncio.timeout(60):
            while json.loads(await run.stdout.readline() or b'{"event": "ended"}')["event"] not in {
                "ready",
                "ended",
            }:
                pass
        return run

    async def close(run: asyncio.subprocess.Process) -> None:
        assert run.stdin is not None
        run.stdin.close()
        async with asyncio.timeout(30):
            await run.communicate()

    async def asks() -> int:
        async with _client() as c:
            headers = {"x-evokai-key": str(profile.read(home)["key"]), "x-api-key": "k"}
            body = {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "hi"}]}
            r = await c.post(f"{url}/gw/anthropic/v1/messages", json=body, headers=headers)
        return r.status_code

    run = await start()
    assert await asks() == 200 and straight.at_work(home) is None
    await close(run)
    await _until(lambda: straight.at_work(home) == port)
    assert await asks() == 200 and "x-evokai-key" not in provider.seen[-1][1]
    run = await start()
    try:
        assert await asks() == 200 and straight.at_work(home) is None
        assert profile.read(home)["port"] == port
    finally:
        await close(run)
    assert len(provider.seen) == 3
