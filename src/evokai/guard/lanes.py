"""One text at a time for each person, before a model that reads for everybody.

A local model has one thread. Whoever asks for many texts at once would fill its queue, and
everybody else's would come too late: each person has one place in it, and the rest of what they ask
waits behind their own.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Generator
from contextvars import ContextVar
from weakref import WeakValueDictionary

_asking: ContextVar[str] = ContextVar("evokai_guard_asking", default="")


@contextlib.contextmanager
def asking(who: str) -> Generator[None]:
    """Say who the texts read inside are for (an application and its person, a key).

    Yields:
        Nothing.
    """
    token = _asking.set(who)
    try:
        yield
    finally:
        _asking.reset(token)


class Lanes:
    """A lane for each person in front of a model."""

    def __init__(self) -> None:
        """No lane yet."""
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    @contextlib.asynccontextmanager
    async def turn(self, wait: float) -> AsyncGenerator[None]:
        """Wait for the person's own earlier texts, or raise ``TimeoutError`` after some seconds.

        Yields:
            Nothing.
        """
        who = _asking.get()
        lock = self._locks.get(who)
        if lock is None:
            self._locks[who] = lock = asyncio.Lock()
        async with asyncio.timeout(max(0.0, wait)):
            await lock.acquire()
        try:
            yield
        finally:
            lock.release()
