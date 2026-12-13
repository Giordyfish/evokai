"""Awaiting several things at once, as if one after the other.

With the database or a server some milliseconds away, reads that do not depend on each other
cost the sum of their waits when awaited one by one, and the longest of them when awaited
together. ``together`` keeps the meaning of the sequential code: the results come back in the
order asked, and a failure is raised as itself (not wrapped in an exception group) once the
others have been cancelled, so nothing is left running behind the caller.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable
from typing import Any


async def together(*aws: Awaitable[Any]) -> tuple[Any, ...]:
    """Await all of ``aws`` at once.

    A failure is raised as itself: the first in the order given among those that failed before
    the others were cancelled (and awaited).

    Returns:
        Their results, in the order given.
    """
    tasks = [asyncio.ensure_future(a) for a in aws]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
    except BaseException:
        await cancel(*tasks)
        raise
    for t in tasks:
        error = t.exception() if t.done() and not t.cancelled() else None
        if error is not None:
            await cancel(*tasks)
            raise error
    return tuple(t.result() for t in tasks)


async def all_of(*aws: Awaitable[Any]) -> tuple[Any, ...]:
    """Await all of ``aws`` at once, each to its end whatever the others do.

    For writes that must all happen: one failing does not stop the others, a cancelled caller
    does not stop them either (they finish on their own), and the first failure in the order
    given is raised once all have ended.

    Returns:
        Their results, in the order given.
    """
    results = await asyncio.shield(asyncio.gather(*aws, return_exceptions=True))
    for r in results:
        if isinstance(r, BaseException):
            raise r
    return tuple(results)


async def cancel(*tasks: asyncio.Future[Any] | None) -> None:
    """Cancel tasks that are still running and wait for them to end (their errors are dropped)."""
    running = [t for t in tasks if t is not None and not t.done()]
    for t in running:
        t.cancel()
    for t in tasks:
        if t is None:
            continue
        with contextlib.suppress(BaseException):
            await t


def started(aw: Awaitable[Any]) -> asyncio.Future[Any]:
    """Start an awaitable now, to await its result later (``cancel`` it if it is not needed).

    A failure is kept for whoever awaits the task: nothing is logged in between.

    Returns:
        The task.
    """
    task = asyncio.ensure_future(aw)
    # A task that nobody ends up awaiting (the turn stopped before) must not log "exception was
    # never retrieved": its error is read here, and raised again to whoever awaits it.
    task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
    return task
