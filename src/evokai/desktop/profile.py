"""Where Evokai Desktop keeps its data, and the settings of a single-person install.

One folder of the person's, readable by them only: the database, the generated keys, copies of the
tools' settings, the local model when they turn it on, the log. ``EVOKAI_DESKTOP_DIR`` moves it.
The deployment's environment variables and a ``.env`` in the current folder are not read: what a
developer sets for a server must not change the program on their computer.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import locale
import os
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import] (one fixed command)
import sys
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

from evokai.core.config import Settings

HOST = "127.0.0.1"
PORT = 18787
"""The usual port: not the server's, which may run on the same computer."""
FILE = "desktop.json"
SESSION_SECONDS = 30 * 24 * 3600

UPSTREAMS = tuple(
    f"gateway_{x}_url" for x in ("anthropic", "openai", "chatgpt", "google", "mistral")
)


def folder(env: Mapping[str, str] | None = None, platform: str = sys.platform) -> Path:
    """The person's Evokai Desktop folder.

    Returns:
        The path (not created).
    """
    env = os.environ if env is None else env
    if own := env.get("EVOKAI_DESKTOP_DIR"):
        return Path(own)
    if platform == "win32":
        base = env.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "Evokai" / "Desktop"
    if platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Evokai Desktop"
    base = env.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "evokai-desktop"


def read(home: Path) -> dict[str, Any]:
    """What this install remembers outside its database: its port and the person's gateway key.

    Returns:
        The values ({} on a first start, or when the file is damaged).
    """
    try:
        value = json.loads((home / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def write(home: Path, **values: Any) -> None:
    """Remember values, in a file only its owner reads."""
    data = {**read(home), **values}
    tmp = home / f"{FILE}.tmp"
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(home / FILE)


def operator_key(home: Path) -> str:
    """The service's own key, made at the first start.

    Returns:
        The key.
    """
    keys = json.loads((home / "state" / "keys.json").read_text(encoding="utf-8"))
    return str(keys["operatorKey"])


def proof(key: str, asked: str, port: int) -> str:
    """What only this person's service can answer on its port, without showing its key.

    Returns:
        A digest of the question.
    """
    return hmac.new(key.encode(), f"evokai-desktop:{port}:{asked}".encode(), "sha256").hexdigest()


_chosen: list[str] = []


def speak(chosen: str) -> None:
    """Take the language the person chose in the console (``auto``: their computer's)."""
    _chosen[:] = [chosen] if chosen in ("en", "it") else []


def language() -> str:
    """The language of what Evokai writes in the person's tools and windows.

    Returns:
        ``it`` or ``en``: the one chosen in the console, else the computer's.
    """
    return _chosen[0] if _chosen else _computers()


@cache
def _computers() -> str:
    name = next((v for k in ("LC_ALL", "LC_MESSAGES", "LANG") if (v := os.environ.get(k))), "")
    if not name:
        with contextlib.suppress(ValueError):
            name = locale.getlocale()[0] or ""
    if not name and sys.platform == "win32":
        import ctypes

        name = locale.windows_locale.get(
            ctypes.windll.kernel32.GetUserDefaultUILanguage(),
            "",
        )
    if not name and sys.platform == "darwin":
        name = _mac_language()
    return "it" if name.lower().startswith("it") else "en"


def _mac_language() -> str:
    try:
        run = subprocess.run(  # an app opened from the Finder has no LANG
            ["/usr/bin/defaults", "read", "-g", "AppleLocale"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return run.stdout.strip()


def listen(home: Path) -> socket.socket:
    """Take a port of this computer: the last one used, the usual one, else any free one.

    The tools' settings name the port, so it changes only when something else holds it.

    Returns:
        The listening socket (loopback only).

    Raises:
        OSError: The computer has no free port.
    """
    last = read(home).get("port")
    for port in [p for p in (last, PORT) if isinstance(p, int) and 0 < p < 65536] + [0]:
        with contextlib.suppress(OSError):
            return bind(port)
    raise OSError("no free port on this computer")


BACKLOG = 256


def bind(port: int) -> socket.socket:
    """Take one port of this computer (0: any free one).

    It listens from now on, whenever it is answered: until then, another account of this computer
    could take the port too, and get what the tools send.

    Returns:
        The listening socket (loopback only).

    Raises:
        OSError: Something else holds it.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform != "win32":  # there it would let two programs share the port
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((HOST, port))
        s.listen(BACKLOG)
    except OSError:
        s.close()
        raise
    return s


def settings(home: Path, port: int) -> Settings:
    """The settings of the service on a person's computer.

    Returns:
        The settings (the keys come from the state directory, as on a server).
    """
    kept = {k: os.environ.pop(k) for k in list(os.environ) if k.startswith("EVOKAI_")}
    try:
        made = Settings(
            _env_file=None,
            desktop=True,
            desktop_dir=str(home),
            port=port,
            state_dir=str(home / "state"),
            database_url=f"sqlite+aiosqlite:///{(home / 'evokai.db').as_posix()}",
            public_url=f"http://{HOST}:{port}/agent",
            internal_url=f"http://{HOST}:{port}/agent",
            console_session_ttl=SESSION_SECONDS,
            admin_dist_dir=kept.get("EVOKAI_ADMIN_DIST_DIR"),
        )
    finally:
        os.environ.update(kept)
    # The upstreams are what a test replaces; anything else is the program's.
    upstreams = {name: kept[key] for name in UPSTREAMS if (key := f"EVOKAI_{name.upper()}") in kept}
    return made.model_copy(update=upstreams)
