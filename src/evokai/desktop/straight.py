"""The way straight to the AI providers while Evokai is closed.

A tool reads its settings when it starts. Closing Evokai puts the settings back, but a session that
was already open goes on calling the address it read, where nobody answers any more. So a small
program takes Evokai's place on the same ports and passes everything on as it is: it reads,
hides, stops and records nothing, and needs no key. New sessions do not come here: their settings
are already the person's own.

- On the service's port: the model calls, each to its provider (``evokai.gateway.relay``, as in a
  pause), and a PAC file that sends every host directly.
- On the chats' and the refusals' ports: tunnels, never opened. The Claude Code inside Claude
  Desktop keeps the proxy it was started with.

The service's port is handed over open, in both directions, and never free: another account of the
computer could take it, and get what the open sessions send. Not on Windows, where each one waits
for the other to leave it.

It leaves when Evokai starts again (``end``: what it is passing at that moment is let finish), when
its data folder is removed, and after a week without a request. The note in the data folder says who
is at work: one that finds another's name in it, or none, goes away.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import select
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import] (this program, again)
import sys
import tempfile
import time
import urllib.request
from collections.abc import Awaitable, Callable, Generator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

HOST = "127.0.0.1"
NOTE = "straight.json"
WHO = "/agent/straight"
"""Where it says its name: another program may have taken the port meanwhile."""
IDLE_SECONDS = 7 * 24 * 3600
LOOK_SECONDS = 0.2
TAKE_SECONDS = 60
"""How long it waits for the ports of the service that is closing."""
LAST_ANSWERS_SECONDS = 600
_HANDS = sys.platform != "win32"
HEAD_BYTES = 16 * 1024
DIRECT = 'function FindProxyForURL(url, host) {\n  return "DIRECT";\n}\n'


def _read(home: Path) -> dict[str, Any]:
    try:
        note = json.loads((home / NOTE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return note if isinstance(note, dict) else {}


# Seen from Evokai


def begin(
    home: Path,
    port: int,
    upstreams: dict[str, str],
    tunnels: list[int],
    hold: socket.socket | None = None,
) -> Callable[[], None]:
    """Start it: it takes the ports as soon as the service that is closing leaves them.

    Args:
        home: The data folder.
        port: The service's port.
        upstreams: Each provider's address (``anthropic``, ``openai``, ``chatgpt``, ``google``,
            ``mistral``).
        tunnels: The ports of the chats' proxy and of the refusals.
        hold: The service's own listening socket, handed over.

    Returns:
        What says that the service answers no more on ``hold``. Its end says it too.
    """
    name = secrets.token_hex(16)
    note = {"name": name, "port": port, "upstreams": upstreams, "tunnels": tunnels}
    part = home / f"{NOTE}.tmp"
    part.write_text(json.dumps(note), encoding="utf-8")
    part.replace(home / NOTE)
    own: dict[str, Any] = {"start_new_session": True}
    if sys.platform == "win32":
        own = {
            "creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        }
    given: list[str] = []
    wait = go = -1
    if hold is not None and sys.platform != "win32":
        wait, go = os.pipe()
        own["pass_fds"] = (hold.fileno(), wait)
        given = [str(hold.fileno()), str(wait)]
    subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] (this program, again)
        [sys.executable, "-I", "-m", "evokai.desktop.straight", str(home), name, *given],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=Path.home(),
        close_fds=True,
        **own,
    )
    left = [go] if given else []
    if given:
        os.close(wait)

    def away() -> None:
        while left:
            os.close(left.pop())

    return away


def at_work(home: Path) -> int | None:
    """The port it holds now.

    Returns:
        It, or None when it is not there.
    """
    note = _read(home)
    port = note.get("port")
    if not isinstance(port, int) or not note.get("name"):
        return None
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with direct.open(f"http://{HOST}:{port}{WHO}", timeout=2) as answer:
            said = answer.read(200).decode("utf-8", "replace")
    except (OSError, ValueError):
        return None
    return port if said == note["name"] else None


@contextlib.contextmanager
def _door(home: Path, name: str) -> Generator[str]:
    """Where it hands its socket over: in the data folder, which only the person can open.

    Yields:
        The address, through a short link: a system takes about a hundred letters.
    """
    with tempfile.TemporaryDirectory() as t:
        link = Path(t) / "h"
        link.symlink_to(home.resolve())
        yield str(link / f"straight-{name[:8]}.sock")


def take(home: Path, port: int) -> socket.socket | None:
    """Take its listening socket, and send it away.

    Returns:
        The socket; None when it is not there, or is of a version that does not give it.
    """
    name = _read(home).get("name")
    if sys.platform == "win32" or not isinstance(name, str):
        return None
    try:
        with _door(home, name) as at, socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(at)
            _, fds, _, _ = socket.recv_fds(s, 1, 1)
    except OSError:
        return None
    if not fds:
        return None
    got = socket.socket(fileno=fds[0])
    if got.getsockname()[1] != port:
        got.close()
        return None
    with contextlib.suppress(OSError):
        (home / NOTE).unlink(missing_ok=True)
    return got


def end(home: Path, wait: float = 5) -> None:
    """Send it away, and wait until its port is free."""
    port = at_work(home)
    with contextlib.suppress(OSError):
        (home / NOTE).unlink(missing_ok=True)
    until = time.monotonic() + wait
    while port is not None and time.monotonic() < until:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            if s.connect_ex((HOST, port)) != 0:
                return
        time.sleep(0.05)


# At work


class Straight:
    """What answers on the service's port, and what tunnels."""

    def __init__(self, name: str, upstreams: dict[str, str], client: Any) -> None:
        """Hold the providers' addresses.

        Args:
            name: Its own, as in the note.
            upstreams: Each provider's address.
            client: The HTTP client.
        """
        self.name = name
        self.client = client
        self.upstreams = upstreams
        self.used = time.monotonic()
        self.open: set[asyncio.Task[Any]] = set()

    def where(self, path: str, login: str) -> tuple[str, str]:
        """The provider's address for a path of the service.

        Args:
            path: As it was asked, still encoded.
            login: The request's ``authorization``, which says where Codex's calls go.

        Returns:
            The provider and the address; two empty texts for any other path.
        """
        from evokai.gateway.relay import openai_login

        for door in ("anthropic", "openai/v1", "mistral/v1", "google"):
            if path.startswith(before := f"/agent/gw/{door}/"):
                provider = door.partition("/")[0]
                to = (openai_login(login) or "openai") if provider == "openai" else provider
                return provider, f"{self.upstreams[to].rstrip('/')}/{path[len(before) :]}"
        return "", ""

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[Any]],
        send: Callable[[Any], Awaitable[None]],
    ) -> None:
        """Answer a request (an ASGI application)."""
        from starlette.requests import Request

        if scope["type"] != "http":
            return
        answer = await self._answer(Request(scope, receive))
        await answer(scope, receive, send)

    async def _answer(self, request: Any) -> Any:
        import httpx
        from starlette.responses import PlainTextResponse, Response

        from evokai.gateway import relay

        asked = request.scope.get("raw_path") or request.scope["path"].encode()
        path = asked.partition(b"?")[0].decode("latin-1")
        if urlsplit(f"//{request.headers.get('host', '')}").hostname not in (HOST, "localhost"):
            return PlainTextResponse("not here", 403)  # a page that gave this computer a name
        if path == WHO:
            return PlainTextResponse(self.name)
        if path == "/agent/v1/desktop/proxy.pac":
            return Response(DIRECT, media_type="application/x-ns-proxy-autoconfig")
        provider, url = self.where(path, request.headers.get("authorization", ""))
        if not url:
            return PlainTextResponse("Evokai is closed.", 404)
        self.used = time.monotonic()
        if query := request.scope.get("query_string"):
            url += f"?{query.decode('latin-1')}"
        body = await request.body()
        out = relay.build_request(
            self.client, url, request.headers.raw, body, method=request.method
        )
        try:
            answer = await self.client.send(out, stream=True)
        except httpx.HTTPError as e:
            error = {"anthropic": relay.anthropic_error, "google": relay.gemini_error}.get(
                provider, relay.openai_error
            )
            host = urlsplit(url).hostname
            return error(502, "api", f"{host} could not be reached ({type(e).__name__}).")

        async def done(_outcome: str) -> None:  # ruff: ignore[unused-async] (no record)
            self.used = time.monotonic()

        return relay.Relay(answer, relay.Usage(provider, "text/plain"), done)

    # The tunnels

    async def tunnel(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Pass a proxy's ``CONNECT`` on, unopened."""
        task = asyncio.current_task()
        if task is not None:
            self.open.add(task)
            task.add_done_callback(self.open.discard)
        theirs: asyncio.StreamWriter | None = None
        with contextlib.suppress(
            OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError
        ):
            async with asyncio.timeout(20):
                head = await reader.readuntil(b"\r\n\r\n")
                method, target, _ = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
                to = urlsplit(f"//{target}")
                said = b"501 Not Implemented"
                if method == "CONNECT" and to.hostname and to.port:
                    said = b"502 Bad Gateway"
                    with contextlib.suppress(OSError):
                        back, theirs = await asyncio.open_connection(to.hostname, to.port)
                        said = b"200 Connection established"
                writer.write(b"HTTP/1.1 %s\r\n\r\n" % said)
                await writer.drain()
            if theirs is not None:
                await asyncio.gather(self._pass(reader, theirs), self._pass(back, writer))
        for w in (writer, theirs):
            if w is not None:
                w.close()

    async def _pass(self, source: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(OSError):
            while data := await source.read(65536):
                self.used = time.monotonic()
                writer.write(data)
                await writer.drain()
            if writer.can_write_eof():
                writer.write_eof()
                return
        writer.close()


async def _take(port: int, mine: Callable[[], bool]) -> socket.socket | None:
    """A port, once the service that is closing leaves it.

    Returns:
        The bound socket; None when it stayed taken, or when this program is not wanted any more.
    """
    until = time.monotonic() + TAKE_SECONDS
    while mine() and time.monotonic() < until:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform != "win32":  # there it would let two programs share the port
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, port))
            s.listen(256)
        except OSError:
            s.close()
            await asyncio.sleep(0.05)
            continue
        s.setblocking(False)
        return s
    return None


async def _given(hold: int, wait: int, mine: Callable[[], bool]) -> socket.socket | None:
    """The socket of the service that is closing, once it answers no more.

    Args:
        hold: The socket, listening.
        wait: A pipe that ends then.
        mine: Whether this program is still wanted.

    Returns:
        The socket; None when this program is not wanted any more.
    """
    s = socket.socket(fileno=hold)
    s.setblocking(False)
    while mine() and not select.select([wait], [], [], 0)[0]:
        await asyncio.sleep(0.02)
    os.close(wait)
    if mine():
        return s
    s.close()
    return None


async def _gives(home: Path, name: str, sock: socket.socket) -> None:
    """Hand the listening socket to Evokai when it starts again."""
    loop = asyncio.get_running_loop()
    with _door(home, name) as at, socket.socket(socket.AF_UNIX) as s:
        s.setblocking(False)
        s.bind(at)
        try:
            os.chmod(at, 0o600)
            s.listen(1)
            one, _ = await loop.sock_accept(s)
            with one:
                socket.send_fds(one, [b"1"], [sock.fileno()])
        finally:
            with contextlib.suppress(OSError):
                os.unlink(at)


async def _live(home: Path, name: str, given: tuple[int, int] | None = None) -> None:
    import httpx
    import uvicorn

    note = _read(home)

    def mine() -> bool:
        return _read(home).get("name") == name

    if note.get("name") != name:
        return
    timeout = httpx.Timeout(connect=10, read=600, write=120, pool=60)
    limits = httpx.Limits(max_connections=None, max_keepalive_connections=20)
    async with httpx.AsyncClient(timeout=timeout, limits=limits, follow_redirects=False) as client:
        app = Straight(name, note["upstreams"], client)
        servers: list[asyncio.Server] = []

        async def tunnels(port: int) -> None:
            if (s := await _take(port, mine)) is not None:
                servers.append(await asyncio.start_server(app.tunnel, sock=s, limit=HEAD_BYTES))

        opening = [asyncio.create_task(tunnels(p)) for p in dict.fromkeys(note["tunnels"])]
        sock = await (_given(*given, mine) if given else _take(note["port"], mine))
        if sock is not None:
            copy = sock.dup()
            giving = asyncio.create_task(_gives(home, name, copy)) if _HANDS else None
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    lifespan="off",
                    log_config=None,
                    access_log=False,
                    proxy_headers=False,
                    server_header=False,
                    date_header=False,
                    timeout_graceful_shutdown=LAST_ANSWERS_SECONDS,
                )
            )
            serving = asyncio.create_task(server.serve(sockets=[sock]))
            while not serving.done() and mine() and time.monotonic() - app.used < IDLE_SECONDS:
                if giving is not None and giving.done():
                    if giving.exception() is None:
                        break
                    giving = None  # no such socket here: Evokai waits for the port instead
                await asyncio.sleep(LOOK_SECONDS)
            if giving is not None:
                giving.cancel()
                await asyncio.gather(giving, return_exceptions=True)
            copy.close()
            for s in servers:
                s.close()  # the ports first: Evokai is waiting for them
            server.should_exit = True
            await serving
        for t in opening:
            t.cancel()
        if app.open and sock is not None:
            await asyncio.wait(app.open, timeout=LAST_ANSWERS_SECONDS)
    if mine():
        with contextlib.suppress(OSError):
            (home / NOTE).unlink(missing_ok=True)


def main() -> None:
    """Run it: the data folder, its own name and what ``begin`` hands over are the arguments."""
    home, name, *given = sys.argv[1:]
    fds = (int(given[0]), int(given[1])) if given else None
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_live(Path(home), name, fds))


if __name__ == "__main__":
    main()
