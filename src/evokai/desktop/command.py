"""``evokai desktop``: Evokai on one person's computer.

- ``evokai desktop`` starts it and opens its page; with one already running, opens that one.
- ``evokai desktop run`` starts it without a browser and says on its output when it is ready (one
  line of JSON), for the program that shows the window.
- ``evokai desktop link`` prints an address that signs in once.
- ``evokai desktop restore`` puts the tools' settings back, with nothing running.

One instance per person: a lock on a file of the data folder, freed by the system if it dies.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import IO, Any

from evokai.desktop import profile

LOCK = "running.lock"
KEYS = Path("state") / "keys.json"


def add_parser(sub: Any) -> None:
    """Add the command to ``evokai``."""
    p = sub.add_parser("desktop", help="Evokai on this computer: protect Claude Code and Codex")
    p.add_argument(
        "action",
        nargs="?",
        choices=("open", "run", "link", "restore"),
        default="open",
        help="open (default), run without a browser, print a sign-in link, or restore the tools",
    )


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


def link(home: Path) -> str:
    """An address of the running instance that signs in, once, within a minute or so.

    Returns:
        The address.

    Raises:
        RuntimeError: Nothing is running.
    """
    port = profile.read(home).get("port")
    base = f"http://{profile.HOST}:{port}/agent"
    try:
        key = json.loads((home / KEYS).read_text(encoding="utf-8"))["operatorKey"]
        code = _call(f"{base}/v1/console/login-code", key=key, post=True)["code"]
    except (OSError, ValueError, KeyError) as e:
        raise RuntimeError("Evokai Desktop is not running.") from e
    return f"{base}/admin/#/login?code={code}"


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


def restore(home: Path) -> list[str]:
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


def _serve(home: Path, *, browser: bool) -> int:
    from evokai.cli import _migrate

    held = _lock(home)
    if held is None:
        if browser and (url := _ready(home, 20)):
            webbrowser.open(url)
            return 0
        sys.stderr.write("Evokai Desktop is already running.\n")
        return 3
    try:
        import uvicorn

        from evokai.core.state import apply_state
        from evokai.main import create_app
        from evokai.observability.logging import setup_logging

        sock = profile.listen(home)
        port = sock.getsockname()[1]
        profile.write(home, port=port)
        settings = apply_state(profile.settings(home, port)).settings
        _migrate(settings)
        setup_logging()
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(settings),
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
            sys.stdout.write(json.dumps({"ready": True, "port": port, "pid": os.getpid()}) + "\n")
            sys.stdout.flush()
            if browser:
                webbrowser.open(url)

        threading.Thread(target=announce, daemon=True).start()
        server.run(sockets=[sock])
        return 0 if server.started else 1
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
    if args.action == "restore":
        done = restore(home)
        sys.stdout.write(f"restored: {', '.join(done) or 'nothing to restore'}\n")
        return 0
    if args.action == "link":
        try:
            sys.stdout.write(link(home) + "\n")
        except RuntimeError as e:
            sys.stderr.write(f"{e}\n")
            return 1
        return 0
    return _serve(home, browser=args.action == "open")
