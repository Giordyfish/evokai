"""How the service and the updater talk: two folders, one for each direction.

``EVOKAI_UPDATES_DIR`` holds

- ``requests/``: written by the service, mounted read-only in the updater. One file,
  ``request.json``: ``{"id", "version", "at"}``. It is the only thing the service can say: which
  version. Not an image, not a command, not an address.
- ``status/``: written by the updater, mounted read-only in the service. ``updater.json`` says
  that the updater is there and whether it can update this install; ``state.json`` is the update
  in progress or the last one, and the updater's own journal (``evokai.updates.updater``).

Nothing listens on a port and there is no secret to steal: who may write in a folder is decided by
the volume mounts. Every file is replaced whole (a reader never sees half of one), read without
following links and up to a small size.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evokai.updates.releases import number

PROTOCOL = 1
MAX_FILE = 64_000
REQUEST_VALID = 600.0
"""Seconds a request waits for the updater; an older one is never run (nobody expects it)."""
ANSWERING = 120.0
"""Seconds after the last sign of life of the updater until it counts as stopped."""

_ID = re.compile(r"[0-9a-f]{16}\Z")


@dataclass(frozen=True)
class Request:
    """What the console asks for."""

    id: str
    version: str
    at: float

    def fresh(self, now: float | None = None) -> bool:
        """Whether it was made just now (a clock a little off counts as now).

        Returns:
            True while the updater may still run it.
        """
        return abs((time.time() if now is None else now) - self.at) < REQUEST_VALID


def write(path: Path, data: dict[str, Any], *, mode: int = 0o644) -> None:
    """Replace a file with JSON, whole or not at all, even if the machine stops half way."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def read(path: Path) -> dict[str, Any] | None:
    """Read a JSON object the other side wrote.

    Returns:
        The object, or None when there is none that can be read.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        with os.fdopen(fd, "rb", closefd=False) as f:
            raw = f.read(MAX_FILE + 1)
        data = json.loads(raw) if len(raw) <= MAX_FILE else None
    except (OSError, ValueError, RecursionError):
        return None
    finally:
        os.close(fd)
    return data if isinstance(data, dict) else None


class Channel:
    """The two folders."""

    def __init__(self, folder: str | Path) -> None:
        """Name them.

        Args:
            folder: ``EVOKAI_UPDATES_DIR``.
        """
        self.request_file = Path(folder) / "requests" / "request.json"
        self.updater_file = Path(folder) / "status" / "updater.json"
        self.state_file = Path(folder) / "status" / "state.json"

    # The service's side

    def ask(self, version: str) -> Request:
        """Ask the updater to install a version.

        Args:
            version: ``X.Y.Z``, already checked against the published releases.

        Returns:
            The request (``OSError`` when the folder cannot be written).
        """
        request = Request(secrets.token_hex(8), version, time.time())
        write(self.request_file, {"id": request.id, "version": request.version, "at": request.at})
        return request

    def updater(self) -> dict[str, Any] | None:
        """What the updater says of itself, while it runs.

        Returns:
            ``protocol``, ``version``, ``at`` and ``problem``, or None when it does not answer.
        """
        data = read(self.updater_file)
        at = data.get("at") if data else None
        if not isinstance(at, int | float) or abs(time.time() - at) > ANSWERING:
            return None
        return data

    # Both sides

    def state(self) -> dict[str, Any] | None:
        """The update in progress, or the last one.

        Returns:
            The updater's journal.
        """
        return read(self.state_file)

    def request(self) -> Request | None:
        """The last request.

        Returns:
            The request, or None when there is none that reads as one.
        """
        data = read(self.request_file) or {}
        id_, version, at = data.get("id"), number(data.get("version")), data.get("at")
        if not isinstance(id_, str) or not _ID.match(id_) or version is None:
            return None
        return Request(id_, version, float(at)) if isinstance(at, int | float) else None
