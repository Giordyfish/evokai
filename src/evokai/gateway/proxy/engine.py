"""The network engine: mitmproxy (MIT), used as a library, behind this one module.

mitmproxy does CONNECT, the per-host certificates, HTTP/1.1 and HTTP/2 on both sides, WebSocket
and streaming. This module turns its flows into neutral ``adapters.Request`` values for
``ProxyService`` and applies what the service decides; nothing else in Evokai imports mitmproxy
(but ``limits``, this module's guards), so another engine can take its place behind the same
adapters.

It fails closed: an error in a hook is an answer of its own, or the end of the connection. mitmproxy
only logs it, and would let the request go on.

What it sets:

- ``connection_strategy = lazy``: nothing connects upstream before a request needs it (a refused
  host, the check host and a synthetic answer never reach a server);
- ``upstream_cert = False``: a leaf names only the host the PC asked for, never the upstream
  certificate's other names (they could fall outside the CA's Name Constraints);
- responses are streamed as they arrive (a buffered SSE stream hung Cowork in the probe), but the
  small answers that name an account, which are read whole;
- request bodies are read whole only on the paths an adapter inspects, up to
  ``EVOKAI_PROXY_MAX_BODY_MB`` (over it: refused; far less for a sender nobody knows); every other
  body streams through, and the body of a request refused at its headers is not kept;
- what a PC may make the proxy hold has an end (``limits``): headers, bodies, WebSocket messages,
  what waits for a decision, connections;
- on a host that is read only TLS with HTTP inside passes, and the three names of a connection (the
  ``CONNECT``'s, TLS's and the request's) must be one: what is decided on is where it goes;
- the upstream's certificate is verified against the public roots (certifi);
- on a WebSocket an adapter reads, the app's messages are checked one by one, a refusal may answer
  the app with messages of the server's own format (injected), and a model request is recorded when
  the server's message that ends it passes; only the newest message of a WebSocket is kept in
  memory (a Codex session sends 100 KB requests for hours);
- ``stop`` drains: the proxy stops accepting connections at once, the open ones (tunnels, streams,
  WebSockets) may finish for ``drain_seconds``, then it exits (a second ``stop``: at once);
- with OpenTelemetry metrics on: requests and messages by outcome (``evokai.proxy.verdicts``),
  refusals by reason (``evokai.proxy.refusals``), the time to the provider's answer headers
  (``evokai.proxy.upstream_first_byte_ms``) and the connections open
  (``evokai.proxy.open_connections``).
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography import x509
from mitmproxy import certs, http, options
from mitmproxy.addons import core, disable_h2c, errorcheck, proxyserver, tlsconfig
from mitmproxy.addons import dns_resolver as dns_addon
from mitmproxy.master import Master

from evokai.core.inflate import InflateError, TooLarge, inflate
from evokai.gateway import masking, wire
from evokai.gateway.proxy import catalogue, identity, limits, sites
from evokai.gateway.proxy.adapters import Answer, Request, Rewrite, anything
from evokai.gateway.proxy.adapters import claude as claude_adapters
from evokai.gateway.proxy.adapters import copilot as copilot_adapters
from evokai.gateway.proxy.adapters import openai as openai_adapters
from evokai.gateway.proxy.ca import Authority
from evokai.gateway.proxy.catalogue import Host
from evokai.gateway.proxy.service import WS_STATUS, Pending, ProxyService
from evokai.gateway.relay import elapsed_ms
from evokai.observability import telemetry

log = logging.getLogger("evokai.gateway.proxy")

_CERT_OPTIONS = {"certs", "confdir", "key_size", "cert_passphrase", "emudhra", "emudhra_old"}
WS_OPEN = "evokai_ws_open"
"""A WebSocket's model requests whose answer has not ended yet (in order)."""
CUT = "evokai_cut"
"""The person's key a running request ends with (``evokai.gateway.ending.Running``)."""
CHANGE = "evokai_change"
"""An answer's transform."""
HELD = "evokai_held"
"""An answer read whole: its transform and its token reader."""
WS_RESTORE = "evokai_ws_restore"
"""A WebSocket's masked placeholders, put back in the server's messages."""

WS_JOINER = "evokai_ws_joiner"
"""What puts the values back in a generic WebSocket's messages."""
WS_LATE = "evokai_ws_late"
WS_ASKED = "evokai_ws_asked"
"""The last message of the app that is decided aside: the ones after it wait for it."""
STOPPED = "evokai_stopped"
OWN = "evokai_own"
"""The answer is the proxy's own: it says nothing of who the sender is."""
PROVED = "evokai_proved"
"""A WebSocket whose server answered to the login it was opened with."""
JOIN_SECONDS = 1.0
"""How long a message waits for the rest of a placeholder before it goes on as it is."""


async def _leads_here(host: str) -> bool:
    """Whether a name is this computer.

    Returns:
        True when one of its addresses is; False when it has none.
    """
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, None)
    except OSError:
        return False
    for row in found:
        a = ipaddress.ip_address(str(row[4][0]).partition("%")[0])
        a = getattr(a, "ipv4_mapped", None) or a
        if a.is_loopback or a.is_unspecified:
            return True
    return False


@dataclass
class _Open:
    """A model request on a WebSocket, waiting for the server's end of its answer."""

    pending: Pending
    t0: float
    first_byte: int | None = None
    bytes: int = 0


class _Certificates(tlsconfig.TlsConfig):
    """mitmproxy's TLS addon, with our intermediate instead of a CA in a config directory."""

    def __init__(
        self, store: certs.CertStore, apart: Callable[[str], certs.CertStore | None]
    ) -> None:
        """Serve the leaves of a store.

        Args:
            store: It.
            apart: The store of a host that has an intermediate of its own (None: it has not).
        """
        super().__init__()
        self._store = store
        self._apart = apart
        self.certstore = store

    def get_cert(self, conn_context: Any) -> certs.CertStoreEntry:
        other = self._apart(conn_context.client.sni or "")
        if other is None:
            return super().get_cert(conn_context)
        name = x509.DNSName(conn_context.client.sni)
        return other.get_cert(conn_context.client.sni, [name], None, None)

    def configure(self, updated: Any) -> None:
        super().configure(set(updated) - _CERT_OPTIONS)
        self.certstore = self._store

    def running(self) -> None:
        self.certstore = self._store


def certstore(authority: Authority, workdir: Path) -> certs.CertStore:
    """A certificate store that mints leaves with the intermediate (cached in memory).

    Returns:
        The store.
    """
    dh = workdir / "dhparam.pem"
    dh.write_bytes(certs.DEFAULT_DHPARAM)
    inter = certs.Cert(authority.cert)
    store = certs.CertStore(
        authority.key,
        inter,
        None,
        certs.dummy_crl(authority.key, authority.cert),
        certs.CertStore.load_dhparam(dh),
    )
    store.default_chain_certs = [certs.Cert(c) for c in authority.chain]
    return store


_SIZE = re.compile(r"(?i)^(?!content-length$).*(?:size|length)$")
_DIGEST = re.compile(r"(?i)^content-md5$|digest$|^x-goog-hash$|^x-amz-checksum-")


def _resized(response: http.Response, was: bytes, opened: int) -> None:
    """Make an answer read whole say its new size: a page may compare the two (claude.ai does).

    Args:
        response: The answer, already changed.
        was: What came.
        opened: How long it was without its compression, when that is known.
    """
    now = response.raw_content or b""
    if now == was:
        return
    sizes = {str(len(was)), str(opened)}
    for name, value in list(response.headers.items()):
        if _SIZE.search(name) and value in sizes:
            response.headers[name] = str(len(now))
        elif _DIGEST.search(name):
            response.headers.pop(name, None)


def _request(flow: http.HTTPFlow, body: bytes = b"", sent: bytes = b"") -> Request:
    r = flow.request
    path, _, query = r.path.partition("?")
    headers = [(k.decode("latin-1").lower(), v.decode("latin-1")) for k, v in r.headers.fields]
    peer = flow.client_conn.peername
    return Request(
        method=r.method,
        host=catalogue.canonical_host(r.host),
        path=catalogue.canonical_path(path) or path,
        query=query,
        headers=headers,
        body=body,
        client=str(peer[0]),
        sent=sent,
    )


def _response(a: Answer) -> http.Response:
    return http.Response.make(a.status, a.body, a.headers)


def _plain(status: int, text: str, **headers: str) -> http.Response:
    # A name the client wrote may hold anything, even what no encoding can write.
    return http.Response.make(
        status,
        f"Evokai gateway proxy: {text}\n".encode("utf-8", "replace"),
        {"content-type": "text/plain; charset=utf-8", **headers},
    )


def _refused(host: str, *, blocked: bool = False) -> http.Response:
    why = (
        "is blocked by the company's policy"
        if blocked
        else "is not one of the AI hosts this proxy serves"
    )
    return _plain(403, f"{host} {why}.")


def _name(value: bytes | str) -> str:
    """A host name as it is compared, out of a header that may have a port.

    Returns:
        The name.
    """
    text = value.decode("latin-1") if isinstance(value, bytes) else value
    name, _, port = text.strip().rpartition(":")
    return catalogue.canonical_host(name if name and port.isdigit() else text.strip())


def _names(flow: http.HTTPFlow) -> set[str]:
    """Every name a request and its connection give to where it goes.

    Returns:
        The names.
    """
    r = flow.request
    named: list[bytes | str] = [v for k, v in r.headers.fields if k.lower() == b"host"]
    named += [x for x in (r.data.authority, flow.client_conn.sni) if x]
    return {_name(x) for x in named}


def _a_websocket(flow: http.HTTPFlow) -> bool:
    """Whether an upgrade is a WebSocket whose messages can be read.

    mitmproxy relays any other one as it comes, and so a WebSocket with its version said twice.

    Returns:
        True for a plain one.
    """
    h = flow.request.headers
    kinds = [v.strip().lower() for v in h.get_all("upgrade")]
    return kinds == ["websocket"] and h.get_all("sec-websocket-version") == ["13"]


class EvokaiAddon:
    """The mitmproxy addon: the hooks call ``ProxyService`` and apply its decisions."""

    def __init__(
        self,
        proxy: ProxyService,
        overrides: dict[str, tuple[str, int]] | None = None,
        guard: limits.Guard | None = None,
    ) -> None:
        """Wire the addon.

        Args:
            proxy: The decisions.
            guard: The limits, shared with the layers that hold to them.
            overrides: Host to (address, port) to connect to instead (tests and the sizing run's
                local fake upstream; never set by configuration).
        """
        self.proxy = proxy
        self.guard = guard or limits.guard_of(proxy)
        self.slows: Callable[[Any], None] = lambda _client: None
        """Makes a PC wait while too much of it does (set by the engine)."""
        self.overrides = overrides or {}
        self.inject: Callable[[http.HTTPFlow, bytes], None] | None = None
        """Sends a message to the app on a WebSocket (set by the engine)."""
        self.send: Callable[[http.HTTPFlow, bytes, bool], None] | None = None
        """Sends a message to the server on a WebSocket: what it is, and whether it is a text."""
        self.hang_up: Callable[[http.HTTPFlow], None] | None = None
        """Closes the connection to a request's provider: the app sees its request fail."""
        self.port: Callable[[], int] = int
        """The port this proxy listens on (set by the engine, 0 before)."""

    # Connections

    def client_connected(self, client: Any) -> None:
        """A PC connected (counted while open), if it may."""
        telemetry.record("proxy_connections", 1)
        try:
            if not self.proxy.admits(str(client.peername[0])):
                log.info("proxy_client_refused")
                self.proxy.refused("client")
                client.error = "this address may not use the proxy"
            elif self.proxy.strange(client.peername[1], client.sockname[1]):
                log.info("proxy_client_refused")
                self.proxy.refused("client")
                client.error = "this connection comes from another account of the computer"
            elif not self.guard.opened(client):
                client.error = "too many connections"
            else:
                self.slows(client)
        except Exception as e:
            log.exception("proxy_connection_failed", extra={"error_type": type(e).__name__})
            client.error = "the connection could not be checked"

    def client_disconnected(self, client: Any) -> None:
        """A PC's connection closed."""
        telemetry.record("proxy_connections", -1)
        self.guard.closed(client)

    def _failed(self, flow: http.HTTPFlow, error: Exception, adapter: Any = None) -> None:
        """Refuse what could not be decided (fail closed)."""
        log.error(
            "proxy_decision_failed", extra={"error_type": type(error).__name__}, exc_info=error
        )
        self.proxy.refused("error", adapter.name if adapter is not None else "")
        said = "the policy could not be checked. Try again."
        flow.request.stream = False
        flow.metadata["evokai_done"] = True
        try:
            own = adapter.failed(_request(flow), f"Evokai gateway proxy: {said}")
            self._answer(flow, _response(own))
        except Exception:  # no adapter, or one that cannot even say so
            self._answer(flow, _plain(502, said))

    @staticmethod
    def _answer(flow: http.HTTPFlow, response: http.Response) -> None:
        """Answer a request here: nothing of it goes to the provider."""
        flow.metadata[OWN] = True
        flow.response = response

    @staticmethod
    def _from_provider(flow: http.HTTPFlow) -> bool:
        """Whether an answer came from the host the request was for.

        The only answers that tell who a login belongs to: not one of the proxy's own, which the
        engine hands over as any other, nor one of a server that did not prove its name.

        Returns:
            True when it did.
        """
        return OWN not in flow.metadata and bool(flow.server_conn.tls_established)

    def http_connect(self, flow: http.HTTPFlow) -> None:
        """A ``CONNECT``: the catalogue's hosts, the check host and the sites listed to pass."""
        try:
            self.guard.asked(flow.client_conn)
            # Everything after this reads the name from here: one spelling, decided on once.
            host = flow.request.host = catalogue.canonical_host(flow.request.host)
            port = flow.request.port
            action = self.proxy.note_site(host, str(flow.client_conn.peername[0]))
            if self.proxy.connect(host, port) is None:
                log.info("proxy_connect_refused", extra={"port": port})
                self.proxy.refused("blocked_site" if action == sites.BLOCK else "host")
                self._answer(flow, _refused(host, blocked=action == sites.BLOCK))
        except Exception as e:
            self._failed(flow, e)

    def tls_clienthello(self, data: Any) -> None:
        """Tunnelled hosts pass without opening TLS.

        The name the client asks for (SNI) and the ``CONNECT``'s host must both be tunnelled: a
        ``CONNECT`` to a host that is read cannot be turned into a tunnel by naming another host.
        """
        sni = catalogue.canonical_host(data.client_hello.sni or "")
        server = data.context.server.address
        if not sni and self.proxy.lets_go and server is not None:
            sni = str(server[0])  # a server called by its number has no name to ask for
        if not sni or self.proxy.connect(sni, 443) != "tunnel":
            return
        if server is not None and self.proxy.connect(str(server[0]), 443) != "tunnel":
            log.info("proxy_tunnel_mismatch")
            return
        data.ignore_connection = True

    def tls_failed_client(self, data: Any) -> None:
        """A program did not take the certificate of a host that is read."""
        self.proxy.distrusted(data.context.client.sni or "", str(data.conn.error or ""))

    async def server_connect(self, data: Any) -> None:
        """Never connect to this proxy itself, nor to a host no request may go to.

        The last check, whatever let the request come this far. Elsewhere for an overridden host
        (tests only).
        """
        if data.server.address is None:
            return
        host, port = str(data.server.address[0]), int(data.server.address[1])
        try:
            role = self.proxy.connect(host, port)
        except Exception:
            role = None
        if role not in ("intercept", "tunnel"):
            log.warning("proxy_connection_stopped")
            self.proxy.refused("host")
            data.server.error = "this host is not served"
            return
        if self.proxy.lets_go and data.server.address[1] == self.port():
            # Any name may lead here: each turn would open another, until none is left.
            if await _leads_here(str(data.server.address[0])):
                data.server.error = "this is the proxy itself"
                return
        if not self.overrides:
            return
        target = self.overrides.get(str(data.server.address[0]).lower())
        if target is not None:
            data.server.address = target

    # Requests

    async def requestheaders(self, flow: http.HTTPFlow) -> None:
        """Route a request: the check host, a refused host, an inspected path, or a stream."""
        try:
            self.guard.asked(flow.client_conn)
            await self._route(flow)
        except Exception as e:
            self._failed(flow, e, flow.metadata.get("evokai_adapter"))

    async def _route(self, flow: http.HTTPFlow) -> None:
        r = flow.request
        tls = bool(flow.client_conn.tls_established)
        # Where it goes, never what its Host header says.
        host = catalogue.canonical_host(r.host)
        role = self.proxy.connect(host, r.port if tls else 443)
        if role == "check":
            page = await self.proxy.check_page(_request(flow), tls=tls)
            self._answer(flow, _response(page))
            return
        action = None if tls else self.proxy.note_site(host, str(flow.client_conn.peername[0]))
        if not tls and self.proxy.lets_go and role == "tunnel":
            # Both names: the one it connects to, and the one it says it wants.
            if self.proxy.connect(r.pretty_host, 443) == "tunnel":
                r.stream = True
                return
        if tls and self._unread_now(host):
            r.stream = True  # opened before a pause: what it sends now passes unread
            return
        if role != "intercept" or not tls:
            self._answer(flow, _refused(host, blocked=action == sites.BLOCK))
            return
        if _names(flow) - {host}:
            log.info("proxy_names_differ", extra={"host": host})
            self.proxy.refused("names")
            said = f"this connection was opened for {host}, and its request names another host."
            self._answer(flow, _plain(421, said))
            return
        if identity.two_logins(head := _request(flow)):
            # Which one the provider takes cannot be known, so neither can whose it is.
            self.proxy.refused("two_logins")
            self._answer(flow, _plain(400, "this request carries two different logins."))
            return
        if self.proxy.leaves(head):
            r.stream = True
            return
        raw = r.path.partition("?")[0]
        path = catalogue.canonical_path(raw)
        plain = path == raw
        adapter = self.proxy.adapter(r.method, host, path) if path is not None else None
        if path is not None and not plain and path == catalogue.one_slash(raw):
            if self.proxy.adapter(r.method, host, raw) is not adapter:
                # A base address that ends in «/»: what is checked is what is sent.
                r.path = path + r.path[len(raw) :]
                raw, plain = path, True
        if path is None or (not plain and self.proxy.adapter(r.method, host, raw) is not adapter):
            # A server may read it as one path or as the other: what is checked would not be it.
            log.info("proxy_path_refused", extra={"host": host})
            self.proxy.refused("path")
            self._answer(flow, _plain(400, "the path of this request is not written plainly."))
            return
        log.debug("proxy_request", extra={"method": r.method, "host": host, "path": path})
        if self.proxy.shut(r.method, host, path):
            self.proxy.refused("blocked_site")
            self._answer(flow, _refused(host, blocked=True))
            return
        learn = self.proxy.learns(r.method, host, path) if plain else None
        if learn:
            flow.metadata["evokai_learn"] = learn
        if plain and self.proxy.confirms(host, path):
            flow.metadata["evokai_confirm"] = True
        if host == claude_adapters.HOST and claude_adapters.session_of(path):
            flow.metadata["evokai_session"] = True
        if self.proxy.rereads(r.method, host, path):
            flow.metadata["evokai_reread"] = True
            r.headers["accept-encoding"] = "gzip"
            if r.headers.get("sec-fetch-dest", "") not in ("video", "audio"):
                r.headers.pop("range", None)  # a piece of a file cannot be changed
        if host == openai_adapters.CHATGPT:
            r.headers.pop(openai_adapters.CHATGPT_ENCODING, None)
        if "upgrade" in r.headers:
            socket = adapter is None and copilot_adapters.unread_socket(host, path)
            if socket or not _a_websocket(flow):
                own = http.Response.make(
                    426, b"", {"connection": "close", "sec-websocket-version": "13"}
                )
                self._answer(flow, own)
                return
            # Compressed, a message of a few bytes could open to any size before it is seen.
            r.headers.pop("sec-websocket-extensions", None)
        if "?" in r.path and (query := await self.proxy.typed_in(head)) is not None:
            r.path = f"{raw}?{query}"
        if adapter is None:
            r.stream = True
            return
        await self._inspected(flow, adapter)

    async def _inspected(self, flow: http.HTTPFlow, adapter: Any) -> None:
        """A request an adapter reads: how it is read, and how much of it."""
        r = flow.request
        flow.metadata["evokai_adapter"] = adapter
        flow.metadata["evokai_t0"] = time.perf_counter()
        head = _request(flow)
        if r.is_http2 and adapter.streams and anything.streams(head):
            if not r.headers.get("content-encoding"):
                # The answer may begin before the request ends: each message is read as it passes.
                await self._stream(flow, adapter, head)
                return
        most, known = await self.proxy.allowance(head, adapter)
        flow.metadata[limits.ALLOWED] = (most, known)
        length = r.headers.get("content-length", "")
        if length.isdigit() and int(length) > most:
            flow.metadata["evokai_done"] = True
            if not known:
                self._answer(flow, _response(self.proxy.stranger(adapter, head)))
                return
            refusal = await self.proxy.too_long(head, adapter, int(length))
            if refusal is None:
                r.stream = True
            else:
                self._answer(flow, _response(refusal))
            return
        r.stream = False

    def _unread_now(self, host: str) -> bool:
        """Whether a connection opened here is to a host that is not read any more.

        The port is not asked about: a host that is read is not let go on another one.

        Returns:
            True in a pause of Evokai Desktop, for what is not blocked.
        """
        return self.proxy.lets_go and self.proxy.connect(host, 443) == "tunnel"

    async def _stream(self, flow: http.HTTPFlow, adapter: Any, head: Request) -> None:
        """A request that is a stream of messages, read one by one.

        A message that must not go ends the request: the app sees the connection close, and the
        reason is in the security events.
        """
        stream = await self.proxy.stream(head, adapter)
        if isinstance(stream, Answer):
            self._answer(flow, _response(stream))
            flow.metadata["evokai_done"] = True
            return
        flow.metadata["evokai_done"] = True
        if stream is None:
            flow.request.stream = True
            return
        if stream.pending is not None:
            flow.metadata["evokai_pending"] = stream.pending
            self._hold(flow, stream.pending.person.key_id)

        def tap(chunk: bytes) -> bytes | list[bytes]:
            try:
                out = stream.feed(chunk) if chunk else stream.finish()
            except Exception as e:  # nothing else would end the request
                log.exception("proxy_decision_failed", extra={"error_type": type(e).__name__})
                stream.stopped, out = True, b""
            if stream.stopped:
                if not flow.metadata.get(STOPPED):
                    flow.metadata[STOPPED] = True
                    self.proxy.refused("stream", adapter.name)
                    if self.hang_up is not None:
                        self.hang_up(flow)
                return []
            return out or []

        flow.request.stream = tap

    async def request(self, flow: http.HTTPFlow) -> None:
        """Decide on a request an adapter inspects, now that its body is here."""
        adapter = flow.metadata.get("evokai_adapter")
        if adapter is None or flow.response is not None or flow.metadata.get("evokai_done"):
            return
        try:
            await self._decided(flow, adapter)
        except Exception as e:  # a bug or a database outage never lets it through
            self._failed(flow, e, adapter)
        finally:
            self.guard.decided(flow)

    async def _decided(self, flow: http.HTTPFlow, adapter: Any) -> None:
        raw = flow.request.raw_content or b""
        most, known = flow.metadata.get(limits.ALLOWED, (self.proxy.max_body, True))
        over = flow.metadata.get(limits.OVER) or ("long" if len(raw) > most else "")
        body, unreadable = raw, ""
        encoding = ",".join(flow.request.headers.get_all("content-encoding"))
        if encoding and raw and not over:
            try:
                body = await asyncio.to_thread(inflate, raw, encoding, most)
            except TooLarge:
                over = "long"
            except InflateError:
                body, unreadable = b"", "encoding"  # ``input.unread`` says what happens to it
        if over:
            head = _request(flow)
            refusal = (
                self.proxy.busy(adapter, head)
                if over == "busy"
                else self.proxy.too_large(adapter, head)
                if known
                else self.proxy.stranger(adapter, head)
            )
            self._answer(flow, _response(refusal))
            return
        request = _request(flow, body, raw if unreadable else b"")
        decision = await self.proxy.decide(request, adapter, unreadable)
        outcome = (
            "answered"
            if isinstance(decision.verdict, Answer)
            else "rewritten"
            if isinstance(decision.verdict, Rewrite)
            else "forwarded"
        )
        telemetry.record("proxy_verdicts", 1, adapter=adapter.name, outcome=outcome)
        if isinstance(decision.verdict, Answer):
            self._answer(flow, _response(decision.verdict))
        elif isinstance(decision.verdict, Rewrite):
            try:
                flow.request.content = decision.verdict.body
            except ValueError:  # compressed twice, or in a way it cannot write
                flow.request.headers.pop("content-encoding", None)
                flow.request.content = decision.verdict.body
            for name, value in decision.verdict.headers.items():
                flow.request.headers[name] = value
        if decision.pending is not None:
            flow.metadata["evokai_pending"] = decision.pending
            self._hold(flow, decision.pending.person.key_id)

    def _hold(self, flow: http.HTTPFlow, key_id: str) -> None:
        """While a request runs, revoking the person's key closes it."""

        def stop() -> None:
            if self.hang_up is not None:
                self.hang_up(flow)

        flow.metadata[CUT] = (key_id, stop)
        self.proxy.gws.running.add(key_id, stop)

    def _let(self, flow: http.HTTPFlow) -> None:
        """A request ended by itself."""
        if (held := flow.metadata.pop(CUT, None)) is not None:
            self.proxy.gws.running.remove(*held)

    # Responses

    def responseheaders(self, flow: http.HTTPFlow) -> None:
        """Stream every answer as it arrives (but the small ones that name an account)."""
        if flow.response is None:
            return
        theirs = self._from_provider(flow)
        ok = theirs and 200 <= flow.response.status_code < 300
        if flow.metadata.get("evokai_session") and ok:
            # claude.ai accepted the session cookie on this Cowork session: the bridge, which
            # carries no credential of its own, is attributed to the cookie's person (at the
            # headers: the session's event stream never ends).
            self.proxy.gws._later(self.proxy.session_accepted(_request(flow)))
        if theirs and flow.metadata.get("evokai_learn") and flow.response.status_code == 200:
            flow.response.stream = False
            return
        pending: Pending | None = flow.metadata.get("evokai_pending")
        if pending is None:
            again = None
            reads = flow.metadata.get("evokai_reread") and not self.proxy.foreign(_request(flow))
            if reads and flow.response.status_code < 400:
                h = flow.response.headers
                again = self.proxy.reread(
                    h.get("content-type", ""),
                    h.get("content-encoding", ""),
                    flow.request.host,
                    flow.request.path.partition("?")[0],
                    flow.request.path.partition("?")[2],
                )
            if again is None:
                flow.response.stream = True
                return
            change = self._read(flow, again)
            waits = getattr(again, "may_wait", False)
            flow.response.stream = False if waits else change
            if waits:
                flow.metadata[HELD] = (again, None)
            return
        t0 = flow.metadata.get("evokai_t0", time.perf_counter())
        flow.metadata["evokai_first_byte"] = elapsed_ms(t0)
        telemetry.record(
            "proxy_upstream_ms", flow.metadata["evokai_first_byte"], surface=pending.surface or None
        )
        headers = flow.response.headers
        content_type = headers.get("content-type", "")
        encoding = headers.get("content-encoding", "")
        usage = self.proxy.usage(pending, content_type, encoding)
        inner = headers.get("connect-content-encoding", "") or headers.get("grpc-encoding", "")
        transform = self.proxy.transform(
            pending, flow.response.status_code, content_type, encoding, inner
        )
        flow.metadata[CHANGE] = transform
        if usage is None and transform is None:
            flow.response.stream = True
            return
        if usage is not None:
            flow.metadata["evokai_usage"] = usage
        change = None if transform is None else self._read(flow, transform)
        if transform is not None and transform.may_wait:
            # Nothing can be awaited while an answer streams here: the supervisor reads it whole,
            # and the tool gets it at the end (``response``).
            flow.metadata[HELD] = (transform, usage)
            flow.response.stream = False
            return

        def tap(chunk: bytes) -> bytes | list[bytes]:
            if chunk and usage is not None:
                usage.feed(chunk)
            return chunk if change is None else change(chunk)

        flow.response.stream = tap

    def _read(self, flow: http.HTTPFlow, transform: Any) -> Callable[[bytes], bytes | list[bytes]]:
        """Pass an answer through a transform that may want to know first how long it is.

        Returns:
            The stream callback, for one that does not wait for the whole answer.
        """
        headers = flow.response.headers if flow.response is not None else {}
        if (expects := getattr(transform, "expects", None)) is not None:
            expects(headers.get("content-length", ""), headers.get("content-type", ""))
        return self._changed(flow, transform)

    @staticmethod
    def _changed(flow: http.HTTPFlow, transform: Any) -> Callable[[bytes], bytes | list[bytes]]:
        """Pass an answer through a transform: its length changes, and it is decompressed.

        Returns:
            The stream callback.
        """
        headers = flow.response.headers if flow.response is not None else {}
        headers.pop("content-length", None)
        if transform.decompresses:
            headers.pop("content-encoding", None)

        def change(chunk: bytes) -> bytes | list[bytes]:
            out = transform.feed(chunk) if chunk else transform.finish()
            # Never an empty chunk: on HTTP/1.1 it would end the chunked body.
            return out if out else []

        return change

    async def response(self, flow: http.HTTPFlow) -> None:
        """An answer ended: learn an account, record a model request."""
        if flow.response is None:
            return
        switched = flow.response.status_code == 101 and flow.websocket is None
        if switched and flow.client_conn.tls_established:
            # Not the WebSocket that was asked for: what follows could not be read.
            log.warning("proxy_upgrade_not_read")
            flow.kill()
            return
        if held := flow.metadata.pop(HELD, None):
            try:
                await self._judged(flow, *held)
            except Exception as e:  # what was not judged is not handed over
                self._failed(flow, e, flow.metadata.get("evokai_adapter"))
        theirs = self._from_provider(flow)
        learn = flow.metadata.get("evokai_learn")
        if theirs and learn and flow.response.status_code == 200 and not flow.response.stream:
            try:
                body = flow.response.get_content(strict=False) or b""
            except ValueError:
                body = b""
            await self.proxy.learn(learn, _request(flow), 200, body)
        if theirs and flow.metadata.get("evokai_confirm") and flow.response.status_code // 100 == 2:
            # The provider accepted the login: its claims may now be bound to it.
            try:
                await self.proxy.confirm(_request(flow))
            except Exception as e:
                log.warning("proxy_identity_not_bound", extra={"error_type": type(e).__name__})
            else:
                if (pending := flow.metadata.get("evokai_pending")) is not None:
                    pending.proved()
        await self._finish(
            flow, "forwarded" if flow.response.status_code < 400 else "upstream_error"
        )

    @staticmethod
    async def _judged(flow: http.HTTPFlow, transform: Any, usage: Any) -> None:
        """An answer read whole: what it becomes, once it was judged."""
        if flow.response is None:
            return
        raw = flow.response.raw_content or b""
        if usage is not None:
            usage.feed(raw)
        out = transform.feed(raw) + await transform.judged()
        flow.response.content = out + transform.finish() + await transform.judged()
        _resized(flow.response, raw, getattr(transform, "size", 0))

    async def error(self, flow: http.HTTPFlow) -> None:
        """A forwarded request failed (the upstream, or the PC went away)."""
        msg = flow.error.msg if flow.error else ""
        outcome = "cancelled" if "client disconnect" in msg.lower() else "failed"
        await self._finish(flow, outcome)

    async def _finish(self, flow: http.HTTPFlow, outcome: str) -> None:
        self._let(flow)
        self.guard.decided(flow)
        pending: Pending | None = flow.metadata.pop("evokai_pending", None)
        if pending is None:
            return
        usage = flow.metadata.get("evokai_usage")
        if usage is not None:
            usage.finish()
            if outcome in ("cancelled", "failed") and usage.complete:
                outcome = "forwarded"
        status = flow.response.status_code if flow.response is not None else 502
        kind = flow.response.headers.get("content-type", "") if flow.response is not None else ""
        self.proxy.unsaid(pending, flow.metadata.pop(CHANGE, None), kind, outcome)
        self.proxy.done(pending, status, usage, outcome, flow.metadata.get("evokai_first_byte"))

    # WebSocket

    async def websocket_message(self, flow: http.HTTPFlow) -> None:
        """A message on a WebSocket an adapter reads.

        The app's are checked; the server's end model requests.
        """
        if flow.websocket is None:
            return
        msg = flow.websocket.messages[-1]
        # Only the newest message is kept: the engine relays it, nothing reads the older ones.
        del flow.websocket.messages[:-1]
        if msg.injected:
            return
        adapter = self.proxy.frame_adapter(_request(flow).host, _request(flow).path)
        if adapter is None:
            return
        if msg.from_client and self._unread_now(flow.request.host.lower()):
            return  # opened before a pause
        if not msg.from_client:
            content = msg.content
            await self._proved(flow, adapter, content)
            restore: masking.SocketRestore | None = flow.metadata.get(WS_RESTORE)
            if restore is not None:
                try:
                    new = await restore.judged(content)
                except Exception as e:  # what was not judged is not handed over
                    log.exception("proxy_decision_failed", extra={"error_type": type(e).__name__})
                    self.proxy.refused("error", adapter.name)
                    new = None
                if new is None:
                    msg.drop()
                elif new is not content:
                    msg.content = new
            elif (joiner := self._joiner(flow, adapter)) is not None:
                self._joined(flow, msg, joiner)
            self._server_message(flow, adapter, content)
            return
        content = msg.content
        if adapter.alive(content):
            return
        before: asyncio.Task[None] | None = flow.metadata.get(WS_ASKED)
        if before is not None and before.done():
            before = None
        if self.proxy.asks and (before is not None or adapter.typed(content)):
            # Nothing else passes on a connection while a message is waited for here, not even what
            # keeps it alive, and the person may take a minute: it goes on by itself afterwards.
            msg.drop()
            aside = self._aside(flow, adapter, content, before, text=msg.is_text)
            flow.metadata[WS_ASKED] = asyncio.ensure_future(aside)
            return
        new = await self._checked(flow, adapter, content)
        if new is None:
            msg.drop()
        elif new is not content:
            msg.content = new

    async def _proved(self, flow: http.HTTPFlow, adapter: Any, content: bytes) -> None:
        """The server answers the login a WebSocket was opened with: it is known from now on."""
        if PROVED in flow.metadata or not self._from_provider(flow):
            return
        upgrade = _request(flow)
        if not adapter.proves(upgrade, content):
            return
        flow.metadata[PROVED] = True
        try:
            await self.proxy.proved(upgrade, adapter)
        except Exception as e:
            log.warning("proxy_identity_not_bound", extra={"error_type": type(e).__name__})
            return
        for waiting in flow.metadata.get(WS_OPEN) or []:
            waiting.pending.proved()

    async def _aside(
        self,
        flow: http.HTTPFlow,
        adapter: Any,
        content: bytes,
        before: asyncio.Task[None] | None,
        *,
        text: bool,
    ) -> None:
        """A message the person may be asked about, and the ones after it, in their order."""
        if before is not None:
            await asyncio.wait({before})
        new = await self._checked(flow, adapter, content)
        ended = flow.websocket is None or flow.websocket.timestamp_end is not None
        if new is not None and self.send is not None and not ended:
            self.send(flow, new, text)
        elif ended:
            await self.websocket_end(flow)  # it ended before this one: no answer will come

    async def _checked(self, flow: http.HTTPFlow, adapter: Any, content: bytes) -> bytes | None:
        """A message of the app, as it goes.

        Returns:
            It, or None when it does not go.
        """
        try:
            verdict = await self.proxy.frame(_request(flow), adapter, content)
        except Exception as e:
            log.exception("proxy_decision_failed", extra={"error_type": type(e).__name__})
            self.proxy.refused("error", adapter.name)
            return None
        if verdict.drop or verdict.replace is not None or verdict.pending is not None:
            outcome = (
                "answered"
                if verdict.drop
                else "rewritten"
                if verdict.replace is not None and verdict.restore is None
                else "forwarded"
            )
            telemetry.record("proxy_verdicts", 1, adapter=adapter.name, outcome=outcome)
        if verdict.restore is not None:
            restore = flow.metadata.get(WS_RESTORE)
            if restore is None:
                restore = flow.metadata[WS_RESTORE] = masking.SocketRestore()
            restore.add(*verdict.restore)
        if verdict.reply and self.inject is not None:
            for reply in verdict.reply:
                self.inject(flow, reply)
        if verdict.pending is not None:
            flow.metadata.setdefault(WS_OPEN, []).append(
                _Open(verdict.pending, time.perf_counter())
            )
            if CUT not in flow.metadata:
                self._hold(flow, verdict.pending.person.key_id)
        if verdict.drop:
            return None
        return content if verdict.replace is None else verdict.replace

    def _joiner(self, flow: http.HTTPFlow, adapter: Any) -> wire.Joiner | None:
        if WS_JOINER not in flow.metadata:
            own = not self.proxy.foreign(_request(flow))
            flow.metadata[WS_JOINER] = self.proxy.joiner(adapter) if own else None
        return flow.metadata[WS_JOINER]

    def _joined(self, flow: http.HTTPFlow, msg: Any, joiner: wire.Joiner) -> None:
        """A message of a generic WebSocket: the ones that can go now, in their order."""
        late: asyncio.Task[None] | None = flow.metadata.pop(WS_LATE, None)
        if late is not None:
            late.cancel()
        out = joiner.push(msg.content, lambda reader, data: reader.body(data))
        if joiner.waiting:
            flow.metadata[WS_LATE] = asyncio.ensure_future(self._let_go(flow, joiner))
        if not out:
            msg.drop()
            return
        if out[0] != msg.content:
            msg.content = out[0]
        for more in out[1:]:
            if self.inject is not None:
                self.inject(flow, more)

    async def _let_go(self, flow: http.HTTPFlow, joiner: wire.Joiner) -> None:
        """What waits for the rest of a placeholder goes on when the rest does not come."""
        await asyncio.sleep(JOIN_SECONDS)
        for message in joiner.finish():
            if self.inject is not None:
                self.inject(flow, message)

    def _server_message(self, flow: http.HTTPFlow, adapter: Any, content: bytes) -> None:
        """A server message: the first byte of the open request, or the end of its answer."""
        waiting: list[_Open] = flow.metadata.get(WS_OPEN) or []
        if not waiting:
            return
        head = waiting[0]
        if head.first_byte is None:
            head.first_byte = elapsed_ms(head.t0)
        head.bytes += len(content)
        outcome = adapter.ends(content)
        if outcome is None:
            return
        waiting.pop(0)
        usage = self.proxy.usage(head.pending, "application/json", "")
        if usage is not None:
            usage.feed(content)
            usage.finish()
            usage.bytes = head.bytes
        self.proxy.done(head.pending, WS_STATUS, usage, outcome, head.first_byte)

    async def websocket_end(self, flow: http.HTTPFlow) -> None:
        """A WebSocket closed: the requests still waiting for their answer were cancelled."""
        self._let(flow)
        for left in flow.metadata.pop(WS_OPEN, None) or []:
            self.proxy.done(left.pending, WS_STATUS, None, "cancelled", left.first_byte)


class Engine:
    """``evokai proxy``'s server: mitmproxy's master with the minimum of its addons and ours."""

    def __init__(
        self,
        proxy: ProxyService,
        authority: Authority,
        *,
        host: str,
        port: int,
        trusted_ca: str | None = None,
        overrides: dict[str, tuple[str, int]] | None = None,
        drain_seconds: float = 0,
        exits: bool = True,
    ) -> None:
        """Set up (nothing listens until ``run``).

        Args:
            proxy: The decisions.
            authority: The intermediate CA.
            host: The address to bind.
            port: The port (0: any free one, read ``port`` after ``started``).
            trusted_ca: A PEM file of the upstreams' CA instead of the public roots (tests and
                the sizing run).
            overrides: Host to (address, port) to connect to instead (tests and the sizing run).
            exits: Whether an error while starting ends the process (``evokai proxy``); False
                inside another service, where ``run`` raises instead.
            drain_seconds: How long ``stop`` lets open connections finish (0: stop at once).
        """
        self.proxy = proxy
        self.authority = authority
        self.host = host
        self.port = port
        self.trusted_ca = trusted_ca
        self.overrides = overrides
        self.master: Master | None = None
        self.started = asyncio.Event()
        self.drain_seconds = drain_seconds
        self.exits = exits
        self.apart: tuple[Host, Authority] | None = None
        """Hosts with an intermediate of their own, and it: it may change while this runs."""
        self._store: tuple[Authority, certs.CertStore] | None = None
        self.draining = False
        self._drain: asyncio.Task[None] | None = None
        self._tmp = tempfile.TemporaryDirectory(prefix="evokai-proxy-")

    def _store_apart(self, host: str) -> certs.CertStore | None:
        apart = self.apart
        if apart is None or not apart[0].matches(host):
            return None
        if self._store is None or self._store[0] is not apart[1]:
            self._store = (apart[1], certstore(apart[1], Path(self._tmp.name)))
        return self._store[1]

    async def run(self) -> None:
        """Serve until ``stop``."""
        workdir = Path(self._tmp.name)
        guard = limits.guard_of(self.proxy)
        opts = options.Options(
            listen_host=self.host,
            listen_port=self.port,
            mode=["regular"],
            confdir=str(workdir),
        )
        master = Master(opts, with_termlog=False)
        server = proxyserver.Proxyserver()
        addon = EvokaiAddon(self.proxy, self.overrides, guard)

        def inject(flow: http.HTTPFlow, message: bytes) -> None:
            server.inject_websocket(flow, True, message)

        def send(flow: http.HTTPFlow, message: bytes, text: bool) -> None:
            server.inject_websocket(flow, False, message, text)

        def hang_up(flow: http.HTTPFlow) -> None:
            # mitmproxy cannot kill a request whose body is passing (its issue 4711).
            handler = server.connections.get(flow.client_conn.id)
            io = handler.transports.get(flow.server_conn) if handler is not None else None
            if io is not None and io.writer is not None:
                io.writer.close()

        def slows(client: Any) -> None:
            if (handler := server.connections.get(client.id)) is not None:
                guard.slows(handler)

        def close(client: str) -> None:
            handler = server.connections.get(client)
            io = handler.transports.get(handler.client) if handler is not None else None
            if io is not None and io.handler is not None:
                io.handler.cancel("closed by the proxy")

        guard.close = close
        addon.slows = slows
        addon.inject = inject
        addon.send = send
        addon.hang_up = hang_up
        addon.port = lambda: self.port
        master.addons.add(
            core.Core(),
            server,
            dns_addon.DnsResolver(),
            limits.Next(guard),
            _Certificates(certstore(self.authority, workdir), self._store_apart),
            disable_h2c.DisableH2C(),
            addon,
        )
        if self.exits:
            master.addons.add(errorcheck.ErrorCheck())
        update: dict[str, Any] = {
            "connection_strategy": "lazy",
            "upstream_cert": False,
            "body_size_limit": f"{guard.hard}b",
            "http3": False,
        }
        if self.trusted_ca:
            update["ssl_verify_upstream_trusted_ca"] = self.trusted_ca
        opts.update(**update)
        self.master = master
        task = asyncio.create_task(master.run())
        try:
            await self._wait_listening(master, task)
            self.started.set()
            await task
        finally:
            if not self.started.is_set():
                master.shutdown()
            self._tmp.cleanup()

    async def _wait_listening(self, master: Master, task: asyncio.Task[None]) -> None:
        ps = master.addons.get("proxyserver")
        for _ in range(500):
            if task.done():
                task.result()
                raise RuntimeError("the proxy stopped while starting")
            addrs = ps.listen_addrs()
            if addrs:
                self.port = int(addrs[0][1])
                return
            await asyncio.sleep(0.01)
        raise RuntimeError("the proxy did not start listening")

    @property
    def connections(self) -> int:
        """The PCs' connections open now (tunnels and WebSockets included).

        Returns:
            The count.
        """
        if self.master is None:
            return 0
        return int(self.master.addons.get("proxyserver").active_connections())

    def state(self) -> tuple[str, int]:
        """This instance's state for its heartbeat, and its open connections.

        Returns:
            (``running`` or ``draining``, connections).
        """
        return ("draining" if self.draining else "running"), self.connections

    def stop(self) -> None:
        """Stop serving: drain first (``drain_seconds``), at once when called again."""
        if self.master is None:
            return
        if self.draining or self.drain_seconds <= 0:
            self.master.shutdown()
            return
        self.draining = True
        self._drain = asyncio.get_running_loop().create_task(self._drained())

    async def _drained(self) -> None:
        """Stop accepting connections, wait for the open ones (at most ``drain_seconds``), exit."""
        master = self.master
        if master is None:
            return
        server = master.addons.get("proxyserver")
        try:
            # Closing the listening socket keeps the connections already accepted.
            await server.servers.update([])
        except Exception as e:
            log.warning("proxy_drain_failed", extra={"error_type": type(e).__name__})
        log.info("proxy_draining", extra={"connections": self.connections})
        deadline = time.monotonic() + self.drain_seconds
        while self.connections > 0 and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        log.info("proxy_drained", extra={"left": self.connections})
        master.shutdown()
