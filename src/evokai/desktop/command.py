"""``evokai desktop``: Evokai on one person's computer.

- ``evokai desktop`` starts it and opens its page; with one already running, opens that one.
- ``evokai desktop run`` starts it without a browser and says when it is ready (one line of JSON).
  With ``--window`` it belongs to the program that shows the window (``evokai.desktop.window``).
- ``evokai desktop link`` prints an address that signs in once.
- ``evokai desktop check`` says what would reach the AI providers now, with invented data and no
  provider called. It exits with 1 when something is not protected; ``--json`` for a script.
- ``evokai desktop restore`` puts the tools' settings back, with nothing running.
- ``evokai desktop straight`` lets the sessions that are still open reach their providers without
  Evokai (``evokai.desktop.straight``). Closing Evokai does it by itself.

One instance per person: a lock on a file of the data folder, freed by the system if it dies.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hmac
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from evokai.desktop import data, profile, straight, system
from evokai.desktop.window import Window, take_output
from evokai.observability.logging import LogSettings
from evokai.version import __version__

LOCK = "running.lock"


def add_parser(sub: Any) -> None:
    """Add the command to ``evokai``."""
    p = sub.add_parser("desktop", help="Evokai on this computer: protect Claude Code and Codex")
    p.add_argument(
        "action",
        nargs="?",
        choices=("open", "run", "link", "check", "restore", "straight"),
        default="open",
        help="open (default), run without a browser, print a sign-in link, check what would reach "
        "the AI providers, restore the tools, or let the open sessions go straight to them",
    )
    p.add_argument("--json", action="store_true", help="the result of check as JSON")
    p.add_argument("--window", action="store_true", help=argparse.SUPPRESS)


def _lock(home: Path) -> IO[str] | None:
    """Take the instance lock.

    Returns:
        The open file (keep it), or None when another instance holds it.
    """
    f = (home / LOCK).open("a+", encoding="utf-8")
    try:
        if sys.platform == "win32":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def _call(url: str, *, key: str = "", post: bool = False, timeout: float = 5) -> dict[str, Any]:
    headers = {"authorization": f"Bearer {key}"} if key else {}
    request = urllib.request.Request(  # ruff: ignore[suspicious-url-open-usage] (this computer)
        url, method="POST" if post else "GET", headers=headers
    )
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with direct.open(request, timeout=timeout) as r:
        return json.loads(r.read())


def _found(home: Path) -> tuple[str, str]:
    """The running instance, once it has proved to be this person's.

    Returns:
        Its address, and the key to its administration.

    Raises:
        RuntimeError: Another program answers in its place.
    """
    port = int(profile.read(home).get("port") or 0)
    base = f"http://{profile.HOST}:{port}/agent"
    key = profile.operator_key(home)
    asked = secrets.token_hex(16)
    said = str(_call(f"{base}/v1/desktop/proof?asked={asked}").get("proof"))
    if not hmac.compare_digest(said.encode(), profile.proof(key, asked, port).encode()):
        raise RuntimeError("Another program answers on Evokai Desktop's port.")
    return base, key


def link(home: Path) -> str:
    """An address of the running instance that signs in, once, within a minute or so.

    Returns:
        The address.

    Raises:
        RuntimeError: Nothing is running.
    """
    try:
        base, key = _found(home)
        code = _call(f"{base}/v1/console/login-code", key=key, post=True)["code"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise RuntimeError("Evokai Desktop is not running.") from e
    return f"{base}/admin/#/login?code={code}"


def check(home: Path, *, as_json: bool) -> int:
    """Say what would reach the AI providers from this computer now.

    Returns:
        The exit code: 0 when everything found is protected, else 1.
    """
    from evokai.desktop.check import text

    try:
        base, key = _found(home)
    except (OSError, ValueError, KeyError, TypeError):
        said: dict[str, Any] = {"ok": False, "running": False}
    except RuntimeError as e:
        sys.stderr.write(f"{e}\n")
        said = {"ok": False, "running": False}
    else:
        try:
            said = _call(f"{base}/v1/desktop/check", key=key, post=True, timeout=300)
        except (OSError, ValueError) as e:
            said = {"ok": False, "running": True, "error": str(e)[:300]}
    out = json.dumps(said, ensure_ascii=False, indent=2) + "\n" if as_json else text(said)
    sys.stdout.write(out)
    return 0 if said["ok"] else 1


def _ready(home: Path, wait: float) -> str | None:
    """The sign-in address once the service answers.

    Returns:
        The address, or None after ``wait`` seconds.
    """
    until = time.monotonic() + wait
    while time.monotonic() < until:
        try:
            return link(home)
        except RuntimeError:
            time.sleep(0.1)
    return None


def _tools_back(home: Path) -> list[str]:
    """Put the tools' settings back as they were.

    Returns:
        The tools changed.
    """
    from evokai.desktop.tools import ToolError, tools

    done = []
    for tool in tools().values():
        with contextlib.suppress(ToolError, OSError):
            if tool.disconnect(home / "backups"):
                done.append(tool.id)
    return done


def restore(home: Path) -> list[str]:
    """Put the tools' settings, and the computer's network settings, back as they were.

    Returns:
        The tools changed.
    """
    from evokai.desktop.company_skills import Skills
    from evokai.desktop.mcp_servers import Keeper

    done = _tools_back(home)
    Keeper(home).restore()
    with contextlib.suppress(OSError):
        Skills(home).restore()
    with contextlib.suppress(system.NotPossible):
        system.network().clear()
    return done


def _straight(home: Path, hold: socket.socket | None = None) -> Callable[[], None] | None:
    """Let the sessions still open reach their providers with Evokai closed.

    Returns:
        What says that ``hold`` is answered no more (``straight.begin``), when one starts now.
    """
    known = profile.read(home)
    port = known.get("port")
    if not isinstance(port, int):
        return None  # it never ran here
    if hold is None and straight.at_work(home) == port:
        return None  # one that left the port to another would leave it to anybody
    upstreams = profile.settings(home, port)
    tunnels = [p for k in ("chats_port", "blocked_port") if isinstance(p := known.get(k), int)]
    return straight.begin(
        home,
        port,
        {
            x: str(getattr(upstreams, f"gateway_{x}_url"))
            for x in ("anthropic", "openai", "chatgpt", "google", "mistral")
        },
        tunnels,
        hold,
    )


def _log_to_file(home: Path) -> LogSettings:
    """Logs in the data folder, a week of them: nobody reads the output of a window's service.

    Returns:
        The settings.
    """
    return LogSettings(
        format="json",
        dir=str(home / "logs"),
        enable_file_logging=True,
        rotation_interval="midnight",
        keep_files=7,
    )


def _serve(home: Path, *, browser: bool, window: Window) -> int:
    from evokai.cli import _migrate

    held = _lock(home)
    if held is None:
        if browser and (url := _ready(home, 20)):
            webbrowser.open(url)
            return 0
        sys.stderr.write("Evokai Desktop is already running.\n")
        window.say("failed", reason="running")
        return 3
    _tools_back(home)  # left by a power cut: what answers at their address is not known
    leaving = threading.Event()
    sock: socket.socket | None = None
    away: list[Callable[[], None]] = []

    def leave() -> None:
        """Have somebody ready to answer on this port the moment this service does no more."""
        if not leaving.is_set():
            try:
                if said := _straight(home, sock if sock and sock.fileno() >= 0 else None):
                    leaving.set()  # not before: one that stood in until now may still be there
                    away.append(said)
            except Exception:
                logging.getLogger("evokai.desktop").exception("sessions_left_without_a_way")

    try:
        import uvicorn

        from evokai.core.state import apply_state
        from evokai.main import create_app
        from evokai.observability.logging import setup_logging

        # Whoever stands in keeps the open sessions going until this service is about to answer.
        port = straight.at_work(home)
        if port is None:
            straight.end(home)
            sock = profile.listen(home)
            port = sock.getsockname()[1]
        profile.write(home, port=port)
        settings = apply_state(profile.settings(home, port)).settings
        setup_logging(_log_to_file(home) if window.there else None)
        data.prepare(home)
        _migrate(settings)
        app = create_app(settings)
        app.state.window = window

        class Server(uvicorn.Server):
            """One that leaves its port to who comes after it, never free."""

            async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
                # A session that starts now finds the person's own settings.
                await asyncio.to_thread(_tools_back, home)
                await asyncio.to_thread(leave)
                for one in (*self.servers, *(sockets or [])):
                    one.close()
                while away:
                    away.pop()()
                await super().shutdown(sockets)

        server = Server(
            uvicorn.Config(
                app,
                log_config=None,
                access_log=False,
                proxy_headers=False,
                timeout_graceful_shutdown=5,
            )
        )

        def announce() -> None:
            url = _ready(home, 60)
            if url is None:
                return
            data.settled(home)
            if window.there:
                window.say("ready", url=url, version=__version__, language=profile.language())
            else:
                ready = {"ready": True, "port": port, "pid": os.getpid()}
                sys.stdout.write(json.dumps(ready) + "\n")
                sys.stdout.flush()
            if browser:
                webbrowser.open(url)

        def hear(message: dict[str, Any]) -> None:
            if message.get("do") == "link":
                with contextlib.suppress(RuntimeError):
                    window.say("link", url=link(home), to=message.get("to"))
            elif message.get("do") == "used":
                used = getattr(app.state, "used_at", None)
                quiet = None if used is None else int(time.monotonic() - used)
                window.say("used", secondsAgo=quiet)
            elif (desktop := getattr(app.state, "desktop", None)) is not None:
                desktop.hear(message)

        def stop() -> None:
            leave()
            server.should_exit = True

        if window.there:
            # Its own reader: the interpreter's, still waiting at exit, would stop the exit.
            window.listen(open(0, encoding="utf-8", closefd=False), hear, stop)
        threading.Thread(target=announce, daemon=True).start()
        if sock is None and (sock := straight.take(home, port)) is None:
            straight.end(home)
            sock = profile.bind(port)
        server.run(sockets=[sock])
        leave()
        return 0 if server.started else 1
    except Exception as e:
        logging.getLogger("evokai.desktop").exception("not_started")
        window.say("failed", reason=f"{type(e).__name__}: {e}"[:300])
        leave()
        if not window.there:
            raise
        return 1
    finally:
        # Whatever ended it, the tools must not be left pointing at a service that is not there.
        restore(home)
        held.close()


def run(args: argparse.Namespace) -> int:
    """Run ``evokai desktop``.

    Returns:
        The exit code.
    """
    home = profile.folder()
    home.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        home.chmod(0o700)
    if args.action == "straight":
        _straight(home)
        return 0
    if args.action == "restore":
        from evokai.desktop.service import forget_certificate

        straight.end(home)
        done = restore(home)
        forget_certificate(home)
        sys.stdout.write(f"restored: {', '.join(done) or 'nothing to restore'}\n")
        return 0
    if args.action == "check":
        return check(home, as_json=args.json)
    if args.action == "link":
        try:
            sys.stdout.write(link(home) + "\n")
        except RuntimeError as e:
            sys.stderr.write(f"{e}\n")
            return 1
        return 0
    window = Window(take_output() if args.window else None)
    return _serve(home, browser=args.action == "open" and not args.window, window=window)
