"""Apps that an administrator sends through another proxy, whatever this computer's settings say.

Claude Desktop has two managed settings, ``egressProxyPacUrl`` and ``egressProxyUrl``. With one of
them the app ignores the computer's proxy, so Evokai never sees its messages, while claude.ai in a
browser is read as usual. The app takes the setting once, when it is opened, and keeps it until it
is closed: also after the setting was taken away.

Nothing here changes a setting (``evokai.desktop.repair`` does, when the person says so).
"""

from __future__ import annotations

import contextlib
import getpass
import json
import os
import plistlib
import re
import stat
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from xml.parsers.expat import ExpatError

from evokai.desktop.system import ours

KEYS = ("egressProxyPacUrl", "egressProxyUrl")
"""The app takes the first one when both are there."""
LINUX = Path("/etc/claude-desktop/managed-settings.json")
MAC = Path("/Library/Managed Preferences")
PLIST = "com.anthropic.claudefordesktop.plist"
REGISTRY = r"SOFTWARE\Policies\Claude"
PROCESS = "claude-desktop"
PROC = Path("/proc")
MAX_BYTES = 1_000_000


@dataclass(frozen=True)
class Bypass:
    """Why the messages of an app are not seen."""

    why: str
    """``managed``: an administrator's setting sends it elsewhere. ``setting``: one of the app's
    own, that the person can change. ``company``: to the company's own Evokai.
    ``restart``: it was opened before such a setting was taken away, and still follows it."""
    key: str = ""
    where: str = ""
    """The file, or the registry key, that holds the setting."""
    proxy: str = ""
    """The host it goes through (nothing else of the address, which may hold a password), or the
    file that says it."""

    def view(self) -> dict[str, str]:
        """As the Protection page gets it.

        Returns:
            why, key, where, proxy.
        """
        return {"why": self.why, "key": self.key, "where": self.where, "proxy": self.proxy}


def claude(platform: str = sys.platform, *, port: int = 0, company: str = "") -> Bypass | None:
    """Whether a setting of an administrator's sends Claude Desktop elsewhere.

    Args:
        platform: The system.
        port: Where this Evokai's own proxy listens.
        company: The host of the company's Evokai, when there is one.

    Returns:
        Why, or None when it follows the computer's proxy, or comes here all the same.
    """
    for where, settings in _settings(platform):
        for key in KEYS:
            url = _find(settings, key)
            if url:
                if here(url, port):
                    return None
                host = host_of(url)
                why = "company" if company and host == company.lower() else "managed"
                return Bypass(why, key, where, host or _file(url) or key)
    return None


def here(url: str, port: int) -> bool:
    """Whether an address set by hand is Evokai's own.

    Returns:
        True when it is.
    """
    if host_of(url) not in ("127.0.0.1", "localhost"):
        return False
    try:
        same = bool(port) and urlsplit(_whole(url)).port == port
    except ValueError:
        return False
    return same or ours(re.sub(r"(?i)^http://localhost:", "http://127.0.0.1:", url))


def changed() -> float:
    """When the managed settings last changed on Linux: removing the file changes its folder.

    Returns:
        Seconds since 1970; now, where that is not known.
    """
    found = 0.0
    for one in (LINUX, LINUX.parent):
        with contextlib.suppress(OSError):
            found = max(found, one.stat().st_mtime)
    return found or time.time()


def opened_before(moment: float) -> bool:
    """Whether Claude Desktop runs since before a moment (known on Linux only).

    Returns:
        True when it does.
    """
    started = _started(PROCESS)
    return started is not None and started < moment


def _settings(platform: str) -> Iterator[tuple[str, dict[str, Any]]]:
    if platform == "darwin":
        for path in (MAC / getpass.getuser() / PLIST, MAC / PLIST):
            with contextlib.suppress(OSError, ValueError, ExpatError):
                found = plistlib.loads(path.read_bytes())
                if isinstance(found, dict):
                    yield str(path), found
    elif platform == "win32":
        yield from _registry()
    elif administrators(LINUX) and administrators(LINUX.parent):
        with contextlib.suppress(OSError, ValueError):
            if LINUX.stat().st_size <= MAX_BYTES:
                found = json.loads(LINUX.read_text(encoding="utf-8-sig"))
                if isinstance(found, dict):
                    yield str(LINUX), found


def _registry() -> Iterator[tuple[str, dict[str, Any]]]:
    import winreg as reg  # Windows only

    api: Any = reg
    access = api.KEY_READ | api.KEY_WOW64_64KEY
    for name, hive in (("HKLM", api.HKEY_LOCAL_MACHINE), ("HKCU", api.HKEY_CURRENT_USER)):
        found: dict[str, Any] = {}
        with contextlib.suppress(OSError), api.OpenKey(hive, REGISTRY, 0, access) as opened:
            for i in range(api.QueryInfoKey(opened)[1]):
                key, value, _ = api.EnumValue(opened, i)
                found[key] = value
        if found:
            yield rf"{name}\{REGISTRY}", found
            return  # what the computer says stops what the user's key says


def administrators(path: Path) -> bool:
    """Whether only an administrator can write here: the app ignores the setting otherwise.

    Returns:
        True when it is so.
    """
    try:
        info = os.lstat(path)
    except OSError:
        return False
    writable = info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    return info.st_uid == 0 and not writable and not stat.S_ISLNK(info.st_mode)


def _find(settings: Any, key: str) -> str:
    """A setting, alone or in the groups of the newer format.

    Returns:
        Its text, or an empty one.
    """
    if not isinstance(settings, dict):
        return ""
    if isinstance(found := settings.get(key), str) and found.strip():
        return found.strip()
    if "$schemaVersion" not in settings:
        return ""
    return next((v for one in settings.values() if (v := _inside(one, key))), "")


def _inside(value: Any, key: str) -> str:
    if not isinstance(value, dict):
        return ""
    if isinstance(found := value.get(key), str) and found.strip():
        return found.strip()
    return next((v for one in value.values() if (v := _inside(one, key))), "")


def _whole(url: str) -> str:
    return url if "://" in url or url.lower().startswith("file:") else f"//{url}"


def host_of(url: str) -> str:
    """The host of an address, and nothing else of it (it may hold a password).

    Returns:
        The host, or an empty text.
    """
    try:
        return urlsplit(_whole(url)).hostname or ""
    except ValueError:
        return ""


def _file(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return unquote(parts.path) if parts.scheme.lower() == "file" else ""


def _started(name: str) -> float | None:
    """When the oldest process of an app started.

    Returns:
        Seconds since 1970, or None when it does not run.
    """
    try:
        lines = (PROC / "stat").read_text().splitlines()
        boot = next(float(x.split()[1]) for x in lines if x.startswith("btime "))
        tick = os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, StopIteration, AttributeError):
        return None
    found: list[float] = []
    for entry in PROC.iterdir():
        if entry.name.isdigit():
            with contextlib.suppress(OSError, ValueError, IndexError):
                # The name is in parentheses, and may hold spaces.
                head, _, rest = (entry / "stat").read_text().rpartition(")")
                if head.partition("(")[2] == name[:15]:
                    found.append(boot + int(rest.split()[19]) / tick)
    return min(found, default=None)
