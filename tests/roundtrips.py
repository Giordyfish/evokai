"""Counting the database round trips a request makes (Postgres through asyncpg).

On a deployment whose database is some milliseconds away, a request's time is mostly the number of
times it waits for the database: each statement, each BEGIN and COMMIT, each pre-ping. This counts
them where they happen, on asyncpg's connection and prepared statement methods that send a message
and wait for its answer, and remembers which Evokai code made each one.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import traceback
from collections import Counter
from collections.abc import Generator
from dataclasses import dataclass, field
from typing import Any

CONNECTION_METHODS = ("execute", "executemany", "fetch", "fetchrow", "fetchval", "_prepare")
STATEMENT_METHODS = ("fetch", "fetchrow", "fetchval", "executemany")
"""asyncpg methods that are one round trip each (``_prepare`` is what ``prepare`` calls)."""
PREPARE = "PREPARE "
"""How a prepare's SQL starts in ``Trips.calls``."""


@dataclass
class Trips:
    """The round trips counted while ``active``, with the SQL and the Evokai frame of each."""

    active: bool = False
    calls: list[tuple[str, str]] = field(default_factory=list)
    latency: float = 0.0
    """Seconds each counted round trip is delayed (a database in another region), so a test can
    measure what a turn's time would be there, round trips made together counting once."""

    @property
    def count(self) -> int:
        """Round trips, prepares left out (``prepares``)."""
        return len(self.calls) - self.prepares

    @property
    def prepares(self) -> int:
        """Statements prepared: a pooled connection prepares each statement the first time it
        runs it, then keeps it (``db.engine.PREPARED_STATEMENTS``). Counted apart: which of the
        pool's connections a request gets decides them, not the request's code."""
        return sum(1 for sql, _ in self.calls if sql.startswith(PREPARE))

    def reset(self) -> None:
        self.calls.clear()

    def where(self, top: int = 40) -> list[tuple[int, str]]:
        """The call sites that made the most round trips, most first."""
        return [(n, k) for k, n in Counter(f"{w} | {s}" for s, w in self.calls).most_common(top)]


def _site() -> str:
    """The innermost frames of Evokai's own code on the stack (where a round trip comes from)."""
    frames = [
        f"{f.filename.rsplit('/evokai/', 1)[-1]}:{f.lineno} {f.name}"
        for f in traceback.extract_stack()
        if "/src/evokai/" in f.filename
    ]
    return " < ".join(reversed(frames[-3:])) or "?"


def _sql(method: str, args: tuple[Any, ...], self: Any) -> str:
    if method in STATEMENT_METHODS and hasattr(self, "get_query"):
        text = self.get_query()
    else:
        text = args[0] if args and isinstance(args[0], str) else method
    return " ".join(str(text).split())[:90]


@contextlib.contextmanager
def counting() -> Generator[Trips]:
    """Count asyncpg round trips while the block runs (set ``trips.active`` to count).

    Yields:
        The counter: it counts only while ``active`` is true.
    """
    from asyncpg import connection, prepared_stmt

    trips = Trips()
    saved: list[tuple[type, str, Any]] = []

    def wrap(cls: type, name: str) -> None:
        original = getattr(cls, name)

        @functools.wraps(original)
        async def counted(self: Any, *args: Any, **kwargs: Any) -> Any:
            if trips.active:
                mark = PREPARE if name == "_prepare" else ""
                trips.calls.append((mark + _sql(name, args, self), _site()))
                if trips.latency:
                    await asyncio.sleep(trips.latency)
            return await original(self, *args, **kwargs)

        saved.append((cls, name, original))
        setattr(cls, name, counted)

    for name in CONNECTION_METHODS:
        wrap(connection.Connection, name)
    for name in STATEMENT_METHODS:
        wrap(prepared_stmt.PreparedStatement, name)
    try:
        yield trips
    finally:
        for cls, name, original in reversed(saved):
            setattr(cls, name, original)
