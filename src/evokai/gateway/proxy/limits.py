"""What one PC, and all of them, may make the proxy hold in memory (mitmproxy sets no such limit).

mitmproxy keeps what it cannot use yet without an end: the headers of a request until their blank
line, a body until it is whole (even one that was refused at its headers), the pieces of a
WebSocket message, what arrives while a decision is awaited. The classes here are mitmproxy's own
layers with a bound on each, put in place by :class:`Next`; with :mod:`engine` this is the only
module that knows it.

It also holds a connection to a host that is read to the formats that are read: mitmproxy would
relay anything else as it is (a first byte sent alone was enough).
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Callable, Iterator
from typing import Any

from mitmproxy import flow as flows
from mitmproxy.addons import next_layer
from mitmproxy.net.tls import starts_like_tls_record
from mitmproxy.proxy import commands, events
from mitmproxy.proxy import layer as layers
from mitmproxy.proxy.layers import http as http_layers
from mitmproxy.proxy.layers import tls, websocket
from mitmproxy.proxy.layers.http import _events as http_events
from mitmproxy.proxy.layers.http import _http1
from mitmproxy.proxy.layers.http._base import ReceiveHttp
from wsproto import events as ws_events

log = logging.getLogger("evokai.gateway.proxy")

MAX_HEAD = 256 * 1024
"""Bytes of a request that is not understood yet: headers still without their end, the start of TLS.
Cookies and tokens of the apps read take a few tens of kilobytes."""
MAX_WAITING = 8 * 1024 * 1024
"""Bytes of one PC that wait for a decision: over it, nothing more is read from it meanwhile."""
MAX_CONNECTIONS = 20_000
"""Connections open at once: some thousands of PCs keep a few each."""
FIRST_REQUEST_SECONDS = 60
"""How long a new connection may take to say what it wants."""
BODY_SLACK = 4
"""The longest body that arrives at all is this many times the longest that is read: what is over
the latter is left out as it comes, and refused with a readable message. A longer answer is cut."""
BODIES = 16
"""The bodies of ``EVOKAI_PROXY_MAX_BODY_MB`` that all the PCs may have waiting to be decided."""
STRANGERS = 4
"""The part of them that senders nobody knows may take: one in this many."""
MIN_FRAME = 64
"""What a piece of a WebSocket message counts at least: an empty one is held too."""
JOINED = 1 << 20
"""Bytes of a WebSocket message put together at once: byte by byte each would copy the others."""
TOO_LONG = 1009
"""WebSocket's own code for a message that is too long."""

ALLOWED = "evokai_allowed"
"""The longest body of a request that is read, for who sends it: (bytes, whether they are known)."""
OVER = "evokai_over"
"""A body was left out: ``long`` (over what the sender may send) or ``busy`` (all the PCs' together
are)."""


class Held:
    """The bytes of one connection that are kept, and why."""

    def __init__(self) -> None:
        """Start with none."""
        self.bodies: dict[int, tuple[int, bool]] = {}
        """Requests whose body is being read, by their flow: its size so far, and whether the
        sender is known."""
        self.waiting: dict[Bounded, int] = {}
        """Requests that cannot take what arrived yet."""
        self.first: asyncio.TimerHandle | None = None
        """What closes it if it asks for nothing."""

    def queued(self) -> int:
        """What waits for a decision.

        Returns:
            Bytes.
        """
        for stream in [s for s in self.waiting if not s.paused()]:
            del self.waiting[stream]
        return sum(self.waiting.values())


class Guard:
    """The limits of one engine, and what its connections hold."""

    def __init__(self, max_body: int, hard: int, reads: Callable[[str, int], bool]) -> None:
        """Set the limits.

        Args:
            max_body: Bytes of a body that is read.
            hard: Bytes of any body: over it the request ends, even one that is being ignored.
            reads: Whether a host and port are read: only formats that are read go there.
        """
        self.max_body = max_body
        self.hard = hard
        self.reads = reads
        self.total = max_body * BODIES
        self.kept = 0
        """Bytes of the bodies being read now."""
        self.strange = 0
        """Those of senders nobody knows."""
        self.held: dict[str, Held] = {}
        self.close: Callable[[str], None] = lambda _client: None
        """Ends a PC's connection, by its id (set by the engine)."""

    def of(self, client: Any) -> Held:
        """What a connection holds.

        Returns:
            It.
        """
        return self.held.setdefault(client.id, Held())

    # Connections

    def opened(self, client: Any) -> bool:
        """Count a new connection, and give it a time to say what it wants.

        Returns:
            False when there are too many: it must be closed.
        """
        if len(self.held) >= MAX_CONNECTIONS:
            log.warning("proxy_too_many_connections", extra={"open": len(self.held)})
            return False
        late = asyncio.get_running_loop().call_later(FIRST_REQUEST_SECONDS, self._late, client.id)
        self.of(client).first = late
        return True

    def _late(self, client: str) -> None:
        log.info("proxy_first_request_late")
        self.close(client)

    def asked(self, client: Any) -> None:
        """A connection made its first request."""
        held = self.of(client)
        if held.first is not None:
            held.first.cancel()
            held.first = None

    def closed(self, client: Any) -> None:
        """A connection ended: nothing of it is kept."""
        if (held := self.held.get(client.id)) is None:
            return
        for key in list(held.bodies):
            self._let(held, key)
        if held.first is not None:
            held.first.cancel()
        del self.held[client.id]

    def slows(self, handler: Any) -> None:
        """Read no more from a PC while too much of it waits for a decision.

        Args:
            handler: mitmproxy's handler of its connection.
        """
        drain, client = handler.drain_writers, handler.client

        async def both() -> None:
            await drain()
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                # A connection being closed while more of it had arrived: mitmproxy takes this only
                # here, and anywhere else would leave the PC's side open.
                await asyncio.sleep(0)
            io = handler.transports.get(client)
            # The servers' side goes on: what the PC waits for may come from there.
            if io is None or task is not io.handler:
                return
            held = self.held.get(client.id)
            while held is not None and held.queued() > MAX_WAITING:
                await asyncio.sleep(0.02)

        handler.drain_writers = both

    # Bodies

    def take(self, flow: Any, size: int) -> bool:
        """Keep a longer piece of a request's body.

        Args:
            flow: The request.
            size: Bytes of its body so far.

        Returns:
            False when it cannot be kept (``OVER`` says why).
        """
        most, known = flow.metadata.get(ALLOWED, (self.max_body, True))
        held, key = self.of(flow.client_conn), id(flow)
        self._let(held, key)
        if size > most:
            flow.metadata[OVER] = "long"
            return False
        strangers = self.total // STRANGERS
        if self.kept + size > self.total or (not known and self.strange + size > strangers):
            log.warning("proxy_bodies_over_limit", extra={"known": known})
            flow.metadata[OVER] = "busy"
            return False
        held.bodies[key] = (size, known)
        self.kept += size
        self.strange += 0 if known else size
        return True

    def _let(self, held: Held, key: int) -> None:
        size, known = held.bodies.pop(key, (0, True))
        self.kept -= size
        self.strange -= 0 if known else size

    def decided(self, flow: Any) -> None:
        """A request was decided on: its body goes on, or is forgotten."""
        if (held := self.held.get(flow.client_conn.id)) is not None:
            self._let(held, id(flow))


def guard_of(proxy: Any) -> Guard:
    """The limits of a proxy.

    Args:
        proxy: Its decisions (``ProxyService``).

    Returns:
        The guard.
    """
    return Guard(
        proxy.max_body,
        proxy.longest or proxy.max_body * BODY_SLACK,
        lambda host, port: proxy.connect(host, port) == "intercept",
    )


# mitmproxy's layers, with a bound


class _Http1(_http1.Http1Server):
    """A PC's HTTP/1 connection: what it sends before it can be read has an end."""

    def _handle_event(self, event: events.Event) -> layers.CommandGenerator[None]:
        yield from super()._handle_event(event)
        early = self.state in (self.read_headers, self.wait)
        if early and isinstance(event, events.DataReceived) and len(self.buf) > MAX_HEAD:
            log.info("proxy_head_too_long")
            waits = self.state == self.wait
            self.state = self.done
            self.buf = type(self.buf)()
            if not waits:
                said = "The headers of this request are too long."
                yield commands.SendData(self.conn, _http1.make_error_response(431, said))
            yield commands.CloseConnection(self.conn)
            if waits:
                yield ReceiveHttp(
                    http_events.RequestProtocolError(
                        self.stream_id,
                        "more was sent before the answer",
                        http_events.ErrorCode.GENERIC_CLIENT_ERROR,
                    )
                )


class Bounded(http_layers.HttpStream):
    """A request: its body is kept only as far as it will be read."""

    guard: Guard
    size = 0

    def paused(self) -> bool:
        """Whether what arrives for it waits: for a decision, or for its server.

        Returns:
            True while it does.
        """
        at: Any = self
        while at is not None:
            if at._paused is not None:
                return True
            at = at.layer if isinstance(at, layers.NextLayer) else getattr(at, "child_layer", None)
        return False

    def handle_event(self, event: events.Event) -> layers.CommandGenerator[None]:
        """Count what has to wait, and what comes on a WebSocket.

        Returns:
            What mitmproxy does with it.
        """
        if isinstance(event, http_events.RequestData):
            held = self.guard.of(self.context.client)
            if self.paused():
                held.waiting[self] = held.waiting.get(self, 0) + len(event.data)
            else:
                held.waiting.pop(self, None)
            self._child()
        return super().handle_event(event)

    def _child(self) -> None:
        """Bound what this request turned into: a WebSocket, or the start of a tunnel's TLS."""
        child: Any = self.child_layer
        if isinstance(child, websocket.WebsocketLayer):
            ws = getattr(child, "client_ws", None)
            if ws is not None and not hasattr(ws, "evokai_bounded"):
                ws.evokai_bounded = True
                ws.events = bounded(ws.events, self.guard.max_body)
            return
        while child is not None:
            if isinstance(child, tls.ClientTLSLayer):
                if len(child.recv_buffer) > MAX_HEAD:
                    log.info("proxy_head_too_long")
                    self.guard.close(self.context.client.id)
                return
            here = isinstance(child, layers.NextLayer)
            child = child.layer if here else getattr(child, "child_layer", None)

    def _handle_event(self, event: events.Event) -> layers.CommandGenerator[None]:
        if isinstance(event, http_events.RequestData):
            if not event.data:
                # An empty piece is not the end, which has an event of its own: whoever reads the
                # request as it passes would take it for one.
                return
            self.size += len(event.data)
            if self.flow.request.stream is False and self.client_state != self.state_errored:
                if self.size > self.guard.hard:
                    yield from self._too_long()
                    return
                if not self._keeps():
                    return
        yield from super()._handle_event(event)

    def _keeps(self) -> bool:
        """Whether a piece of a body that is read whole is kept.

        Returns:
            False for a request already refused, and for what is over its limit.
        """
        meta = self.flow.metadata
        if (
            self.flow.response is None
            and OVER not in meta
            and self.guard.take(self.flow, self.size)
        ):
            return True
        self.request_body_buf.clear()
        self.guard.decided(self.flow)
        return False

    def _too_long(self) -> layers.CommandGenerator[None]:
        """End a request whose body goes on without an end, though nobody keeps it.

        Yields:
            The error, for the PC.
        """
        said = "The body of this request is too long."
        self.flow.error = flows.Error(said)
        self.client_state = self.state_errored
        yield http_layers.HttpErrorHook(self.flow)
        error = http_events.ErrorCode.REQUEST_TOO_LARGE
        yield http_layers.SendHttp(
            http_events.ResponseProtocolError(self.stream_id, said, error), self.context.client
        )
        self.flow.live = False


class _Http(http_layers.HttpLayer):
    """A PC's HTTP: its requests and its connection are the bounded ones."""

    guard: Guard

    def _handle_event(self, event: events.Event) -> layers.CommandGenerator[None]:
        client = self.context.client
        first = isinstance(event, events.Start) and client not in self.connections
        if first and client.alpn not in (b"h2", b"h3"):
            self.connections[client] = _Http1(self.context.fork())
        yield from super()._handle_event(event)

    def make_stream(self, stream_id: int) -> layers.CommandGenerator[None]:
        """Make a request's layer, a bounded one.

        Yields:
            What it does first.
        """
        stream = Bounded(self.context.fork(), stream_id)
        stream.guard = self.guard
        self.streams[stream_id] = stream
        yield from self.event_to_child(stream, events.Start())


class Next(next_layer.NextLayer):
    """Which layer reads a connection: mitmproxy's choice, bounded, and nothing unread."""

    def __init__(self, guard: Guard) -> None:
        """Keep the limits."""
        self.guard = guard

    def _next_layer(self, context: Any, data_client: bytes, data_server: bytes) -> Any:
        to = context.server.address
        # The first layer is the proxy itself: what a CONNECT opened comes after it.
        if len(context.layers) > 1 and to is not None and self.guard.reads(str(to[0]), int(to[1])):
            opened = context.client.tls_established
            if not opened and len(data_client) < 3:
                raise next_layer.NeedsMoreData  # too little to tell TLS from anything else
            if opened or not starts_like_tls_record(data_client):
                # Anything but HTTP gets an error from the one that reads HTTP, and is closed.
                return self._bound(http_layers.HttpLayer(context, http_layers.HTTPMode.transparent))
        return self._bound(super()._next_layer(context, data_client, data_server))

    def _bound(self, made: Any) -> Any:
        """Put the limits on a layer just made, and on the ones already under it.

        Returns:
            The layer.
        """
        at = made
        while at is not None:
            if type(at) is http_layers.HttpLayer:
                at.__class__ = _Http
                at.guard = self.guard
            at = getattr(at, "child_layer", None)
        return made


def bounded(read: Callable[[], Iterator[Any]], most: int) -> Callable[[], Iterator[Any]]:
    """What a PC sends on a WebSocket, with an end to each message.

    Args:
        read: The events of the connection, as they are parsed.
        most: Bytes of a message: a longer one closes the connection.

    Returns:
        The same events, with the small pieces of a message put together.
    """
    size = held = 0
    parts: list[Any] = []

    def events_() -> Iterator[Any]:
        nonlocal size, held
        for ev in read():
            if not isinstance(ev, ws_events.Message):
                yield ev
                continue
            size += max(len(ev.data), MIN_FRAME)
            if size > most:
                log.info("proxy_message_too_long")
                parts.clear()
                yield ws_events.CloseConnection(TOO_LONG, "message too long")
                return
            parts.append(ev.data)
            held += len(ev.data)
            if not (ev.frame_finished or ev.message_finished) and held < JOINED:
                continue
            joined, held = type(ev.data)().join(parts), 0
            parts.clear()
            if ev.message_finished:
                size = 0
            yield dataclasses.replace(ev, data=joined)

    return events_
