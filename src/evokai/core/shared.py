"""State every instance of the service must share: counters, short-lived keys, logs and messages.

One small interface, two implementations:

- ``MemoryState`` (the default): this process's memory. Right for one instance; with several, each
  counts on its own and limits multiply by the number of instances.
- ``RedisState`` (``EVOKAI_REDIS_URL``): Redis or Valkey, shared by every instance. Counters are
  atomic (``INCRBY`` with an expiry set once), keys expire on their own.

Redis being down never refuses a request: the operation falls back to the instance's own memory
(fail open, with the per-instance behaviour of a single instance) and a warning is logged at most
every 30 seconds. After a failure Redis is left alone for a few seconds, so a dead server does not
add a timeout to every request.

Keys are opaque strings chosen by the callers; callers hash anything personal (subjects, client
addresses, codes) before it becomes part of a key, and encrypt anything personal they put in a
value (the logs of running answers, the messages between instances: ``evokai.core.bus``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

log = logging.getLogger("evokai.shared")

RETRY_AFTER = 5.0
"""Seconds Redis is left alone after a failure."""
WARN_EVERY = 30.0
ANSWER_WITHIN = 1.0
"""Seconds an operation waits for Redis, everything included, before it goes on without."""
HOLDS_KEPT = 3_600.0
LOG_ENTRIES = 5_000
"""The most entries a log keeps (the oldest go first)."""

Listener = Callable[[str], None]
"""Called with each message of a listened channel."""


class SharedState:
    """Counters and short-lived keys, shared by every instance (or by this one only)."""

    kind = "memory"

    async def incr(self, key: str, ttl_seconds: float, by: int = 1) -> int:
        """Add to a counter; its expiry is set when it is created and never extended.

        Returns:
            The counter after the change.
        """
        raise NotImplementedError

    async def acquire(self, key: str, ttl_seconds: float) -> int:
        """Count one more running thing (its expiry is extended: a crashed holder ages out).

        Returns:
            The count after the change.
        """
        raise NotImplementedError

    async def release(self, key: str) -> int:
        """Count one less running thing (the key goes at zero).

        Returns:
            The count after the change, never below zero.
        """
        raise NotImplementedError

    async def get(self, key: str) -> str | None:
        """Read a value.

        Returns:
            The value, or None when missing or expired.
        """
        raise NotImplementedError

    async def count(self, key: str) -> int:
        """Read a counter.

        Returns:
            Its value, 0 when missing.
        """
        value = await self.get(key)
        try:
            return int(value) if value is not None else 0
        except ValueError:
            return 0

    async def set(self, key: str, value: str, ttl_seconds: float) -> None:
        """Write a value with an expiry."""
        raise NotImplementedError

    async def set_once(self, key: str, value: str, ttl_seconds: float) -> bool:
        """Write a value only when the key is free.

        Returns:
            Whether it was written.
        """
        raise NotImplementedError

    async def take(self, key: str) -> str | None:
        """Read and delete a value in one step (single-use codes).

        Returns:
            The value, or None when missing or expired.
        """
        raise NotImplementedError

    async def delete(self, key: str) -> None:
        """Delete a key if present."""
        raise NotImplementedError

    async def hold(self, key: str, member: str, amount: int, ttl_seconds: float) -> int:
        """Reserve an amount under a key until ``drop`` (or until it ages out: a crashed holder).

        Args:
            key: What the amount is taken from.
            member: Who holds it (a second hold of the same member replaces the first).
            amount: How much.
            ttl_seconds: How long it counts without a ``drop``.

        Returns:
            What the other members hold now.
        """
        raise NotImplementedError

    async def drop(self, key: str, member: str) -> None:
        """Give a reserved amount back."""
        raise NotImplementedError

    async def append(self, key: str, number: int, value: str, ttl_seconds: float) -> None:
        """Add an entry to a log.

        Args:
            key: The log.
            number: The entry's number, higher than the last one's.
            value: The entry.
            ttl_seconds: When the whole log expires, counted again from each entry.
        """
        raise NotImplementedError

    async def entries(self, key: str, after: int) -> list[str]:
        """The entries of a log numbered after ``after``.

        Returns:
            Their values, in order.
        """
        raise NotImplementedError

    async def publish(self, channel: str, message: str) -> int:
        """Send a message to whoever listens to a channel now (it is not kept).

        Returns:
            How many listeners got it.
        """
        raise NotImplementedError

    async def listen(
        self, channels: Sequence[str], fn: Listener, ready: asyncio.Event | None = None
    ) -> None:
        """Call ``fn`` with every message of these channels, until cancelled.

        Args:
            channels: The channels.
            fn: What to call.
            ready: Set each time the subscription is in place.
        """
        raise NotImplementedError

    async def listeners(self, channel: str) -> int:  # ruff: ignore[unused-method-parameter]
        """How many listen to a channel.

        Returns:
            Their number (0 when unknown).
        """
        return 0

    async def ping(self) -> bool:
        """Whether the store answers.

        Returns:
            True when it does.
        """
        return True

    async def close(self) -> None:
        """Release connections."""
        return None


class MemoryState(SharedState):
    """This process's memory: a bounded map with an expiry per key.

    Lock-free: one event loop, and no awaits inside an operation.
    """

    kind = "memory"

    def __init__(self, max_items: int = 200_000) -> None:
        """Create the store.

        Args:
            max_items: Bound on keys (the least recently used go first).
        """
        self.max_items = max_items
        self._items: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._listening: dict[str, list[Listener]] = {}

    def _read(self, key: str) -> Any:
        hit = self._items.get(key)
        if hit is None:
            return None
        expires, value = hit
        if expires < time.monotonic():
            self._items.pop(key, None)
            return None
        self._items.move_to_end(key)
        return value

    def _write(self, key: str, value: Any, expires: float) -> None:
        self._items[key] = (expires, value)
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)

    def _expiry(self, key: str) -> float | None:
        hit = self._items.get(key)
        return hit[0] if hit and hit[0] >= time.monotonic() else None

    async def incr(self, key: str, ttl_seconds: float, by: int = 1) -> int:  # ruff: ignore[undocumented-public-method]
        expires = self._expiry(key) or time.monotonic() + ttl_seconds
        n = int(self._read(key) or 0) + by
        self._write(key, n, expires)
        return n

    async def acquire(self, key: str, ttl_seconds: float) -> int:  # ruff: ignore[undocumented-public-method]
        n = int(self._read(key) or 0) + 1
        self._write(key, n, time.monotonic() + ttl_seconds)
        return n

    async def release(self, key: str) -> int:  # ruff: ignore[undocumented-public-method]
        expires = self._expiry(key)
        n = int(self._read(key) or 0) - 1
        if n <= 0 or expires is None:
            self._items.pop(key, None)
            return 0
        self._write(key, n, expires)
        return n

    async def get(self, key: str) -> str | None:  # ruff: ignore[undocumented-public-method]
        value = self._read(key)
        return None if value is None else str(value)

    async def set(self, key: str, value: str, ttl_seconds: float) -> None:  # ruff: ignore[undocumented-public-method]
        self._write(key, value, time.monotonic() + ttl_seconds)

    async def set_once(self, key: str, value: str, ttl_seconds: float) -> bool:  # ruff: ignore[undocumented-public-method]
        if self._read(key) is not None:
            return False
        self._write(key, value, time.monotonic() + ttl_seconds)
        return True

    async def take(self, key: str) -> str | None:  # ruff: ignore[undocumented-public-method]
        value = self._read(key)
        self._items.pop(key, None)
        return None if value is None else str(value)

    async def delete(self, key: str) -> None:  # ruff: ignore[undocumented-public-method]
        self._items.pop(key, None)

    async def hold(self, key: str, member: str, amount: int, ttl_seconds: float) -> int:  # ruff: ignore[undocumented-public-method]
        now = time.monotonic()
        held = {k: v for k, v in (self._read(key) or {}).items() if v[1] >= now}
        others = sum(v[0] for k, v in held.items() if k != member)
        held[member] = (amount, now + ttl_seconds)
        self._write(key, held, max(e for _, e in held.values()))
        return others

    async def drop(self, key: str, member: str) -> None:  # ruff: ignore[undocumented-public-method]
        held = self._read(key)
        if held is not None:
            held.pop(member, None)
            if not held:
                self._items.pop(key, None)

    async def append(self, key: str, number: int, value: str, ttl_seconds: float) -> None:  # ruff: ignore[undocumented-public-method]
        log_ = [*(self._read(key) or []), (number, value)][-LOG_ENTRIES:]
        self._write(key, log_, time.monotonic() + ttl_seconds)

    async def entries(self, key: str, after: int) -> list[str]:  # ruff: ignore[undocumented-public-method]
        return [v for n, v in self._read(key) or [] if n > after]

    async def publish(self, channel: str, message: str) -> int:  # ruff: ignore[undocumented-public-method]
        fns = list(self._listening.get(channel, []))
        for fn in fns:
            fn(message)
        return len(fns)

    async def listen(  # ruff: ignore[undocumented-public-method]
        self, channels: Sequence[str], fn: Listener, ready: asyncio.Event | None = None
    ) -> None:
        for c in channels:
            self._listening.setdefault(c, []).append(fn)
        if ready is not None:
            ready.set()
        try:
            await asyncio.Event().wait()
        finally:
            for c in channels:
                self._listening[c].remove(fn)

    async def listeners(self, channel: str) -> int:  # ruff: ignore[undocumented-public-method]
        return len(self._listening.get(channel, []))

    def clear(self) -> None:
        """Forget everything (tests)."""
        self._items.clear()


class _Names:
    """Looks the Redis host up on a thread of its own.

    The event loop resolves every name on very few threads (libuv: two at a time). A name server
    that hangs on the Redis host (a container that stopped) would keep them, and the calls to the
    models and to the database would wait behind it. Here the lookups of all connections are one,
    and only this thread waits.
    """

    def __init__(self) -> None:
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="redis-name")
        self._looking: asyncio.Future[Any] | None = None

    async def check(self, host: str, port: int) -> None:
        """Wait until the name resolves (the client's own lookup is then quick)."""
        if self._looking is None or self._looking.done():
            loop = asyncio.get_running_loop()
            self._looking = loop.run_in_executor(self._thread, socket.getaddrinfo, host, port)
            self._looking.add_done_callback(lambda f: f.cancelled() or f.exception())
        await asyncio.shield(self._looking)

    def close(self) -> None:
        """Let the thread go."""
        self._thread.shutdown(wait=False, cancel_futures=True)


def _guard_names(pool: Any, names: _Names) -> None:
    """Make every connection of a pool look its host up through ``names`` first."""
    base = pool.connection_class
    if not pool.connection_kwargs.get("host"):
        return  # a Unix socket

    class Guarded(base):
        async def _connect(self) -> None:
            await names.check(self.host, int(self.port))
            await super()._connect()

    pool.connection_class = Guarded


class RedisState(SharedState):
    """Redis or Valkey, shared by every instance; this instance's memory when it does not answer."""

    kind = "redis"

    def __init__(self, url: str, *, prefix: str = "evokai:", client: Any = None) -> None:
        """Connect lazily.

        Args:
            url: ``redis://`` or ``rediss://`` URL (``EVOKAI_REDIS_URL``).
            prefix: Put before every key, so several deployments can share a server.
            client: A ready ``redis.asyncio`` client (tests pass fakeredis).
        """
        self._names: _Names | None = None
        if client is None:
            from redis import asyncio as aioredis
            from redis.asyncio.retry import Retry
            from redis.backoff import NoBackoff

            client = aioredis.from_url(
                url,
                decode_responses=True,
                socket_timeout=0.5,
                socket_connect_timeout=0.5,
                health_check_interval=30,
                # The client's own ten attempts would hold a request for seconds when Redis is
                # away (and fill the threads that resolve names, for the model calls too).
                retry=Retry(NoBackoff(), 1),
            )
            self._names = _Names()
            _guard_names(client.connection_pool, self._names)
        self.client: Any = client
        self.prefix = prefix
        self.local = MemoryState()
        """Where operations go while Redis does not answer."""
        self._down_until = 0.0
        self._warned_at = 0.0
        self.last_error: str | None = None

    def _k(self, key: str) -> str:
        return f"{self.prefix}{key}"

    def _usable(self) -> bool:
        return time.monotonic() >= self._down_until

    def _failed(self, op: str, e: BaseException, *, down: bool = True) -> None:
        now = time.monotonic()
        if down:
            self._down_until = now + RETRY_AFTER
        self.last_error = type(e).__name__
        if now - self._warned_at >= WARN_EVERY:
            self._warned_at = now
            log.warning(
                "shared_state_unavailable",
                extra={"operation": op, "error": type(e).__name__, "fallback": "memory"},
            )

    async def _run(self, op: str, remote: Any, local: Any) -> Any:
        """Run on Redis, or on this instance's memory when Redis is down.

        Returns:
            What the operation returned.
        """
        if self._usable():
            if self._down_until:
                # It did not answer a while ago: this operation tries it, the others do not wait.
                self._down_until = time.monotonic() + RETRY_AFTER
            try:
                async with asyncio.timeout(ANSWER_WITHIN):
                    out = await remote()
                self._down_until = 0.0
                return out
            except Exception as e:
                self._failed(op, e)
        return await local()

    async def incr(self, key: str, ttl_seconds: float, by: int = 1) -> int:  # ruff: ignore[undocumented-public-method]
        k, ms = self._k(key), max(1, int(ttl_seconds * 1000))

        async def remote() -> int:
            async with self.client.pipeline(transaction=True) as p:
                p.set(k, 0, px=ms, nx=True)
                p.incrby(k, by)
                _, n = await p.execute()
            return int(n)

        return await self._run("incr", remote, lambda: self.local.incr(key, ttl_seconds, by))

    async def acquire(self, key: str, ttl_seconds: float) -> int:  # ruff: ignore[undocumented-public-method]
        k, ms = self._k(key), max(1, int(ttl_seconds * 1000))

        async def remote() -> int:
            async with self.client.pipeline(transaction=True) as p:
                p.incr(k)
                p.pexpire(k, ms)
                n, _ = await p.execute()
            return int(n)

        return await self._run("acquire", remote, lambda: self.local.acquire(key, ttl_seconds))

    async def release(self, key: str) -> int:  # ruff: ignore[undocumented-public-method]
        k = self._k(key)

        async def remote() -> int:
            n = int(await self.client.decr(k))
            if n <= 0:
                await self.client.delete(k)
                return 0
            return n

        return await self._run("release", remote, lambda: self.local.release(key))

    async def get(self, key: str) -> str | None:  # ruff: ignore[undocumented-public-method]
        async def remote() -> str | None:
            value = await self.client.get(self._k(key))
            return None if value is None else str(value)

        return await self._run("get", remote, lambda: self.local.get(key))

    async def set(self, key: str, value: str, ttl_seconds: float) -> None:  # ruff: ignore[undocumented-public-method]
        ms = max(1, int(ttl_seconds * 1000))

        async def remote() -> None:
            await self.client.set(self._k(key), value, px=ms)

        await self._run("set", remote, lambda: self.local.set(key, value, ttl_seconds))

    async def set_once(self, key: str, value: str, ttl_seconds: float) -> bool:  # ruff: ignore[undocumented-public-method]
        ms = max(1, int(ttl_seconds * 1000))

        async def remote() -> bool:
            return bool(await self.client.set(self._k(key), value, px=ms, nx=True))

        return await self._run(
            "set_once", remote, lambda: self.local.set_once(key, value, ttl_seconds)
        )

    async def take(self, key: str) -> str | None:  # ruff: ignore[undocumented-public-method]
        async def remote() -> str | None:
            value = await self.client.getdel(self._k(key))
            return None if value is None else str(value)

        return await self._run("take", remote, lambda: self.local.take(key))

    async def delete(self, key: str) -> None:  # ruff: ignore[undocumented-public-method]
        async def remote() -> None:
            await self.client.delete(self._k(key))

        await self._run("delete", remote, lambda: self.local.delete(key))

    async def hold(self, key: str, member: str, amount: int, ttl_seconds: float) -> int:  # ruff: ignore[undocumented-public-method]
        # Each member has its own deadline: the key's only clears it away when nobody uses it.
        k, ms = self._k(key), int(max(ttl_seconds, HOLDS_KEPT) * 1000)

        async def remote() -> int:
            now = time.time()
            async with self.client.pipeline(transaction=True) as p:
                p.hset(k, member, f"{amount}:{now + ttl_seconds:.3f}")
                p.pexpire(k, ms)
                p.hgetall(k)
                *_, held = await p.execute()
            others, old = 0, []
            for name, value in held.items():
                n, _, until = str(value).partition(":")
                if name == member:
                    continue
                if float(until or 0) < now:
                    old.append(name)
                else:
                    others += int(n)
            if old:
                await self.client.hdel(k, *old)
            return others

        return await self._run(
            "hold", remote, lambda: self.local.hold(key, member, amount, ttl_seconds)
        )

    async def drop(self, key: str, member: str) -> None:  # ruff: ignore[undocumented-public-method]
        async def remote() -> None:
            await self.client.hdel(self._k(key), member)

        await self.local.drop(key, member)  # held here while Redis was away
        await self._run("drop", remote, lambda: self.local.drop(key, member))

    async def append(self, key: str, number: int, value: str, ttl_seconds: float) -> None:  # ruff: ignore[undocumented-public-method]
        k, ms = self._k(key), max(1, int(ttl_seconds * 1000))

        async def remote() -> None:
            async with self.client.pipeline(transaction=True) as p:
                p.xadd(k, {"v": value}, id=f"{number}-1", maxlen=LOG_ENTRIES, approximate=True)
                p.pexpire(k, ms)
                await p.execute()

        # A log is for the other instances: while Redis is away nobody could read one kept here.
        await self._run("append", remote, lambda: asyncio.sleep(0))

    async def entries(self, key: str, after: int) -> list[str]:  # ruff: ignore[undocumented-public-method]
        async def remote() -> list[str]:
            rows = await self.client.xrange(self._k(key), min=f"{after + 1}-0", max="+")
            return [str(fields["v"]) for _, fields in rows]

        return await self._run("entries", remote, lambda: self.local.entries(key, after))

    async def publish(self, channel: str, message: str) -> int:  # ruff: ignore[undocumented-public-method]
        async def remote() -> int:
            return int(await self.client.publish(self._k(channel), message))

        return await self._run("publish", remote, lambda: self.local.publish(channel, message))

    async def listen(  # ruff: ignore[undocumented-public-method]
        self, channels: Sequence[str], fn: Listener, ready: asyncio.Event | None = None
    ) -> None:
        while True:
            pubsub = self.client.pubsub(ignore_subscribe_messages=True)
            try:
                async with asyncio.timeout(ANSWER_WITHIN):
                    await pubsub.subscribe(*(self._k(c) for c in channels))
                self._down_until = 0.0  # Redis answers: no need to wait before using it again
                if ready is not None:
                    ready.set()
                while True:
                    got = await pubsub.get_message(timeout=1.0)
                    if got and got.get("type") == "message":
                        fn(str(got["data"]))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self._failed("listen", e, down=False)
            finally:
                with contextlib.suppress(Exception):
                    await pubsub.unsubscribe()
                with contextlib.suppress(Exception):
                    await pubsub.aclose()
            await asyncio.sleep(2)  # Redis is away: the subscription is made again

    async def listeners(self, channel: str) -> int:  # ruff: ignore[undocumented-public-method]
        async def remote() -> int:
            rows = await self.client.pubsub_numsub(self._k(channel))
            return int(rows[0][1]) if rows else 0

        return await self._run("listeners", remote, lambda: self.local.listeners(channel))

    async def ping(self) -> bool:  # ruff: ignore[undocumented-public-method]
        try:
            ok = bool(await self.client.ping())
        except Exception as e:
            self._failed("ping", e)
            return False
        self._down_until = 0.0
        self.last_error = None
        return ok

    async def close(self) -> None:  # ruff: ignore[undocumented-public-method]
        try:
            await self.client.aclose()
        except Exception as e:
            log.debug("shared_state_close_failed", extra={"error": type(e).__name__})
        if self._names is not None:
            self._names.close()


def build_shared(url: str | None, prefix: str = "evokai:") -> SharedState:
    """The shared state for the deployment's settings.

    Returns:
        Redis when a URL is set, else this process's memory.
    """
    if url:
        return RedisState(url, prefix=prefix)
    return MemoryState()
