"""The port the coding tools call is never free for another account of the computer."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from evokai.desktop import command, profile, straight, tools
from tests.test_desktop_straight import (  # ruff: ignore[unused-import] (fixtures)
    Provider,
    _client,
    _free,
    _until,
    home,
    provider,
)
from tests.test_desktop_tools import DOOR

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="there the port is waited for")


class Other:
    """Another account's program, which wants the port and never stops asking."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.got = self.tries = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        while not self.stop.is_set():
            with socket.socket() as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self.tries += 1
                try:
                    s.bind(("127.0.0.1", self.port))
                    s.listen()
                except OSError:
                    continue
                self.got += 1

    def ends(self) -> None:
        self.stop.set()
        self.thread.join(5)


@pytest.fixture
def held() -> Iterator[socket.socket]:
    s = profile.bind(0)
    yield s
    s.close()


def test_a_port_is_taken_from_the_first_moment(held: socket.socket) -> None:
    other = Other(held.getsockname()[1])
    while other.tries < 200:
        pass
    other.ends()
    assert other.got == 0


async def test_the_port_changes_hands_without_being_free(
    home: Path,  # ruff: ignore[redefined-while-unused]
    provider: Provider,  # ruff: ignore[redefined-while-unused]
    held: socket.socket,
) -> None:
    port = held.getsockname()[1]
    other = Other(port)
    url = f"http://127.0.0.1:{port}/agent/gw/anthropic/v1/messages"
    try:
        up = {"anthropic": f"http://127.0.0.1:{provider.port}"}
        away = straight.begin(home, port, up, [], held)
        async with _client() as c:
            # A session's request, while nobody answers: it waits, and is not lost.
            asked = asyncio.create_task(c.post(url, json={}))
            await asyncio.sleep(0.5)
            assert not asked.done()
            held.close()
            away()
            assert (await asked).text == "first last"
        await _until(lambda: straight.at_work(home) == port)
        back = await asyncio.to_thread(straight.take, home, port)
        assert back is not None and back.getsockname()[1] == port
        with back:
            await asyncio.sleep(0.6)  # the one that stood in goes
            async with _client() as c:
                asked = asyncio.create_task(c.post(url, json={}))
                back.setblocking(False)
                one, _ = await asyncio.wait_for(
                    asyncio.get_running_loop().sock_accept(back), timeout=5
                )
                one.close()
                with pytest.raises(Exception):  # ruff: ignore[assert-raises-exception-or-base-exception] (closed without an answer)
                    await asked
            other.ends()
        assert not (home / straight.NOTE).exists() and not list(home.glob("*.sock"))
    finally:
        other.ends()
    assert other.tries > 100 and other.got == 0


def test_nobody_to_take_it_from(home: Path) -> None:  # ruff: ignore[redefined-while-unused]
    assert straight.take(home, _free()) is None


def test_what_a_power_cut_left_is_put_back_first(
    home: Path,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(home / "codex"))
    monkeypatch.setattr(Path, "home", lambda: home)
    claude = tools.tools()["claude_code"]
    claude.path.parent.mkdir()
    claude.path.write_text('{"model": "opus"}')
    claude.connect(DOOR, home / "backups")
    assert DOOR.key in claude.path.read_text()
    seen = []

    def looks(_: Path) -> int:
        seen.append(json.loads(claude.path.read_text()))
        raise OSError("enough")

    with monkeypatch.context() as m:
        m.setattr(straight, "at_work", looks)
        m.setattr(command, "restore", lambda _: [])  # the computer's own settings stay out
        with pytest.raises(OSError, match="enough"):
            command._serve(home, browser=False, window=command.Window(None))
    assert seen == [{"model": "opus"}]


async def test_closing_the_real_program(
    home: Path,  # ruff: ignore[redefined-while-unused]
    provider: Provider,  # ruff: ignore[redefined-while-unused]
) -> None:
    """The settings go back before its port changes hands, and nobody else ever gets the port."""
    port = _free()
    profile.write(home, port=port)
    person = home / "person"
    settings = person / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"model": "opus"}')
    env = {
        **os.environ,
        "EVOKAI_DESKTOP_DIR": str(home),
        "HOME": str(person),
        "XDG_CONFIG_HOME": str(person / ".config"),
        "EVOKAI_GATEWAY_ANTHROPIC_URL": f"http://127.0.0.1:{provider.port}",
    }
    for name in ("DBUS_SESSION_BUS_ADDRESS", "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        env.pop(name, None)  # nothing of whoever runs the tests
    run = await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "evokai.cli", "desktop", "run", "--window"),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=env,
    )
    assert run.stdout is not None and run.stdin is not None
    async with asyncio.timeout(60):
        while json.loads(await run.stdout.readline())["event"] != "ready":
            pass
    await _until(lambda: str(port) in settings.read_text())
    other = Other(port)
    url = f"http://127.0.0.1:{port}/agent/gw/anthropic/v1/messages"
    headers = {"x-evokai-key": str(profile.read(home)["key"]), "x-api-key": "k"}
    body = {
        "model": "claude-sonnet-4-5",
        "stream": True,
        "messages": [{"role": "user", "content": "slowly"}],
    }
    try:
        # An answer under way keeps it from leaving at once.
        async with _client() as c, c.stream("POST", url, json=body, headers=headers):
            run.stdin.close()
            await _until(lambda: straight.at_work(home) == port)
            assert run.returncode is None
            assert json.loads(settings.read_text()) == {"model": "opus"}
            provider.go_on.set()
        async with asyncio.timeout(30):
            await run.communicate()
    finally:
        other.ends()
    assert other.tries > 100 and other.got == 0
