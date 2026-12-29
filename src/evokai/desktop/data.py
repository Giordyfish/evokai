"""The person's data across versions: a copy before a new version touches it, and the way back.

A version that starts on data another one wrote copies the database first (``backups/data-<their
version>.db``), then migrates it. If it never gets to answer, the program goes back to the
previous version, which finds its own copy and puts it back.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from pathlib import Path

from evokai.desktop import profile
from evokai.version import __version__

log = logging.getLogger("evokai.desktop")

DATABASE = "evokai.db"
KEEP = 3
"""Copies kept: the newest ones."""


def _copy(source: Path, target: Path) -> None:
    """A consistent copy, with what the write-ahead log still holds."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with (
        closing(sqlite3.connect(source)) as a,
        closing(sqlite3.connect(tmp)) as b,
    ):
        a.backup(b)
    tmp.chmod(0o600)
    tmp.replace(target)


def _backup(home: Path, version: str) -> Path:
    return home / "backups" / f"data-{version}.db"


def prepare(home: Path, version: str = __version__) -> str:
    """Make the data ready for this version, before its migrations run.

    Returns:
        ``same``, ``new`` (a first start), ``copied`` (another version's data, copied first) or
        ``restored`` (this version's own copy is back: a newer one did not work out).
    """
    database = home / DATABASE
    state = profile.read(home)
    wrote = state.get("data_version")
    if not database.exists():
        profile.write(home, data_version=version, data_pending=True)
        return "new"
    if wrote == version:
        return "same"
    mine = _backup(home, version)
    result = "copied"
    if wrote:
        _copy(database, _backup(home, str(wrote)))
        if mine.exists() and _newer(str(wrote), version):
            for part in ("", "-wal", "-shm"):
                (home / f"{DATABASE}{part}").unlink(missing_ok=True)
            _copy(mine, database)
            result = "restored"
    profile.write(home, data_version=version, data_pending=True)
    log.info("data", extra={"was": str(wrote), "now": version, "result": result})
    return result


def settled(home: Path) -> None:
    """This version answers on this data: older copies past the newest ones go."""
    if profile.read(home).get("data_pending"):
        profile.write(home, data_pending=False)
    copies = sorted((home / "backups").glob("data-*.db"), key=lambda p: p.stat().st_mtime)
    for old in copies[:-KEEP]:
        old.unlink(missing_ok=True)


def _newer(a: str, b: str) -> bool:
    def key(v: str) -> tuple[tuple[int, ...], bool]:
        numbers, _, pre = v.partition("-")
        return tuple(int(x) if x.isdigit() else 0 for x in numbers.split(".")), not pre

    return key(a) > key(b)
