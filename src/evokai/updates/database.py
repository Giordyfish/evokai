"""The database copy the updater makes before it changes the service, and its way back.

- Postgres in the same Compose project: ``pg_dump`` and ``pg_restore`` run inside its own
  container, so they always match the server. The dump is kept in the updater's own volume. To
  restore, the database the new version touched is set aside under another name, the dump is
  restored under the old one, and only then is the first deleted.
- SQLite on a volume: a helper container (the service's own image, its volumes, no network) copies
  it with SQLite's online backup API, next to the database.

Any other database (a managed Postgres, for instance) has backups of its own, which the updater
cannot make or restore: there the console only says that a version exists.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from evokai.updates.docker import Docker, DockerError, Done

KEEP = 3
"""Copies kept, the newest ones."""
SILENCE = 3_600.0
"""The longest a dump or a restore may go without a byte."""

SQLITE = """
import os, sqlite3, sys
from pathlib import Path

what, db, copy, keep = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])
os.umask(0o077)

def duplicate(source, target):
    part = target.with_name(target.name + ".part")
    part.unlink(missing_ok=True)
    a = sqlite3.connect(source.as_uri() + "?mode=rw", uri=True, timeout=30)
    b = sqlite3.connect(part)
    a.backup(b)
    b.execute("PRAGMA journal_mode=DELETE")
    if b.execute("PRAGMA quick_check").fetchone()[0] != "ok":
        raise SystemExit("the copy is damaged")
    b.close()
    a.close()
    fd = os.open(part, os.O_RDONLY)
    os.fsync(fd)
    os.close(fd)
    return part

if what == "backup":
    copy.parent.mkdir(mode=0o700, exist_ok=True)
    duplicate(db, copy).replace(copy)
    for old in sorted(copy.parent.glob("evokai-*.db"))[:-keep]:
        old.unlink()
else:
    part = duplicate(copy, db)
    for suffix in ("-wal", "-shm"):
        db.with_name(db.name + suffix).unlink(missing_ok=True)
    part.replace(db)
"""


class DatabaseError(Exception):
    """A copy or a restore that did not work."""


class Backup(Protocol):
    """One kind of database."""

    def problem(self) -> bool:
        """Whether the updater cannot copy this database."""
        ...

    def save(self, name: str) -> str:
        """Copy the database (the service is stopped) and say where the copy is."""
        ...

    def restore(self, copy: str, update: str) -> None:
        """Put a copy back (the service is stopped); running it again starts over."""
        ...


def environment(container: dict[str, Any]) -> dict[str, str]:
    """The environment a container was created with.

    Returns:
        Its variables.
    """
    pairs = (str(e).partition("=") for e in container["Config"].get("Env") or [])
    return {k: v for k, _, v in pairs}


def on_volume(container: dict[str, Any], path: str) -> bool:
    """Whether a path of a container outlives it.

    Returns:
        True inside a volume or a folder of the host that it may write.
    """
    where = PurePosixPath(path)
    return any(
        m.get("Type") in {"volume", "bind"} and m.get("RW", True) and where.is_relative_to(dest)
        for m in container.get("Mounts") or []
        if (dest := m.get("Destination"))
    )


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class Postgres:
    """A Postgres in the same Compose project."""

    def __init__(
        self,
        docker: Docker,
        container: Callable[[], str | None],
        database: str,
        user: str,
        folder: Path,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Nothing is called yet.

        Args:
            docker: The engine.
            container: Finds the database's container now.
            database: The database's name.
            user: The server's own superuser (``POSTGRES_USER``).
            folder: Where the dumps go.
            sleep: Waits (tests).
        """
        self.docker, self.container, self.folder = docker, container, folder
        self.database, self.user, self.sleep = database, user, sleep
        self.maintenance = "template1" if database == "postgres" else "postgres"

    def _run(self, command: list[str], **streams: Any) -> Done:
        id_ = self.container()
        if id_ is None:
            raise DatabaseError("the database's container is gone")
        done = self.docker.execute(id_, command, timeout=SILENCE, **streams)
        if done.code != 0:
            raise DatabaseError(f"{command[0]}: {done.output.strip()[-300:]}")
        return done

    def _sql(self, statement: str, database: str | None = None) -> str:
        where = database or self.maintenance
        options = ["-X", "-v", "ON_ERROR_STOP=1", "-U", self.user, "-d", where]
        return self._run(["psql", *options, "-Atqc", statement]).output.strip()

    def problem(self) -> bool:  # ruff: ignore[undocumented-public-method]
        try:
            self._sql("SELECT 1", self.database)
            self._run(["pg_dump", "--version"])
            self._run(["pg_restore", "--version"])
        except (DatabaseError, DockerError):
            return True
        return False

    def save(self, name: str) -> str:  # ruff: ignore[undocumented-public-method]
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.folder / f"{name}.dump"
        part = path.with_name(f"{path.name}.part")
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            self._run(["pg_dump", "-U", self.user, "-Fc", "-d", self.database], stdout=f)
            f.flush()
            os.fsync(f.fileno())
        with part.open("rb") as f:
            self._run(["pg_restore", "--list"], stdin=f, stdout=_Nowhere())
        part.replace(path)
        for old in sorted(self.folder.glob("evokai-*.dump"))[:-KEEP]:
            old.unlink()
        return str(path)

    def _exists(self, database: str) -> bool:
        name = database.replace("'", "''")
        return self._sql(f"SELECT count(*) FROM pg_database WHERE datname = '{name}'") == "1"  # ruff: ignore[suspicious-sql-string-construction] (a quoted name of the deployment's own)

    def _alone(self, statement: str, database: str) -> None:
        """Run a statement that needs nobody connected to a database.

        Raises:
            DatabaseError: It still fails after a few seconds.
        """
        name = database.replace("'", "''")
        for wait in (0.5, 1, 2, 4, None):
            self._sql(
                "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "  # ruff: ignore[suspicious-sql-string-construction] (a quoted name of the deployment's own)
                f"WHERE datname = '{name}' AND pid <> pg_backend_pid()"
            )
            try:
                self._sql(statement)
            except DatabaseError:
                if wait is None:
                    raise
                self.sleep(wait)
            else:
                return

    def restore(self, copy: str, update: str) -> None:  # ruff: ignore[undocumented-public-method]
        aside = f"evokai_failed_{update}"
        now, before = _quoted(self.database), _quoted(aside)
        if not self._exists(aside):
            self._alone(f"ALTER DATABASE {now} RENAME TO {before}", self.database)
        elif self._exists(self.database):  # an earlier restore stopped half way
            self._alone(f"DROP DATABASE {now}", self.database)
        with Path(copy).open("rb") as f:
            options = ["-U", self.user, "--create", "--exit-on-error", "-d", self.maintenance]
            self._run(["pg_restore", *options], stdin=f)
        self._alone(f"DROP DATABASE {before}", aside)


class _Nowhere:
    def write(self, data: bytes) -> int:
        return len(data)


class Sqlite:
    """A SQLite file on a volume of the service."""

    def __init__(self, docker: Docker, service: dict[str, Any], path: str) -> None:
        """Nothing is called yet.

        Args:
            docker: The engine.
            service: The service's container (its image, user and volumes).
            path: The database file inside it.
        """
        self.docker, self.service, self.path = docker, service, path

    def _helper(self, what: str, copy: str) -> None:
        done = self.docker.run(
            {
                "Image": self.service["Image"],
                "User": self.service["Config"].get("User") or "",
                "Entrypoint": ["python", "-I", "-c", SQLITE],
                "Cmd": [what, self.path, copy, str(KEEP)],
                "Healthcheck": {"Test": ["NONE"]},
                "HostConfig": {
                    "VolumesFrom": [self.service["Id"]],
                    "NetworkMode": "none",
                    "ReadonlyRootfs": True,
                    "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges"],
                },
            },
            timeout=SILENCE,
        )
        if done.code != 0:
            raise DatabaseError(f"sqlite {what}: {done.output.strip()[-300:]}")

    def problem(self) -> bool:  # ruff: ignore[undocumented-public-method]
        return not on_volume(self.service, self.path)

    def save(self, name: str) -> str:  # ruff: ignore[undocumented-public-method]
        copy = str(PurePosixPath(self.path).parent / "evokai-backups" / f"{name}.db")
        self._helper("backup", copy)
        return copy

    def restore(self, copy: str, update: str) -> None:  # ruff: ignore[undocumented-public-method, unused-method-parameter]
        self._helper("restore", copy)


def of_service(
    docker: Docker,
    service: dict[str, Any],
    neighbour: Callable[[str], str | None],
    folder: Path,
    sleep: Callable[[float], None] = time.sleep,
) -> Backup | None:
    """How to copy the database a service uses.

    Args:
        docker: The engine.
        service: The service's container.
        neighbour: Finds the running container of a service of the same project, by name.
        folder: Where Postgres dumps go.
        sleep: Waits (tests).

    Returns:
        The way, or None for a database the updater does not handle.
    """
    try:
        url = make_url(environment(service).get("EVOKAI_DATABASE_URL") or "")
    except ArgumentError:
        return None
    kind = url.drivername.partition("+")[0]
    if kind == "sqlite":
        path = url.database or ""
        return Sqlite(docker, service, path) if path.startswith("/") else None
    if kind not in {"postgres", "postgresql"} or not url.host or not url.database:
        return None
    host = url.host
    id_ = neighbour(host)
    server = docker.container(id_) if id_ else None
    if server is None:
        return None
    user = environment(server).get("POSTGRES_USER") or "postgres"
    return Postgres(docker, lambda: neighbour(host), url.database, user, folder, sleep)
