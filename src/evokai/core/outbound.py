"""Requests to addresses an application or an admin chose: no server-side request forgery.

MCP servers' URLs, the OpenAPI connector's document and API, the IMAP connector's host and the
console's SSO provider are chosen by whoever configures them, so every request to them goes
through here:

- only ``http`` and ``https``, and no credentials in the address;
- the host name is resolved and every address it resolves to must be a public one: loopback,
  private, link-local, shared, multicast and reserved addresses are refused, unless the operator
  allows the host (a domain allows its subdomains) or a network containing the address in
  ``EVOKAI_OUTBOUND_PRIVATE_ALLOW`` (an internal MCP server, an Azure Container Apps environment's
  internal addresses); this service's own admin MCP server (``EVOKAI_INTERNAL_URL``) is always
  allowed;
- the cloud metadata services (``169.254.169.254``, ``169.254.170.2``, ``fd00:ec2::254``, Azure's
  ``168.63.129.16``, ...) are refused whatever the allow-list says;
- the request then goes to the checked address itself (the TLS name and the ``Host`` header stay
  the host's), so a second, different DNS answer cannot redirect it; redirects are never followed.

``EVOKAI_OUTBOUND_PRIVATE_ALLOW=["*"]`` turns the address check off (a development machine whose
servers all run on ``localhost``); metadata addresses written as such are still refused.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from evokai.core.errors import BadRequest
from evokai.core.inflate import InflateError, TooLarge, inflate

Resolver = Callable[[str, int], Awaitable[list[str]]]
Address = ipaddress.IPv4Address | ipaddress.IPv6Address
Network = ipaddress.IPv4Network | ipaddress.IPv6Network

METADATA: frozenset[Address] = frozenset(
    ipaddress.ip_address(a)
    for a in (
        "169.254.169.254",  # AWS, Azure, GCP, OpenStack, DigitalOcean, Oracle
        "169.254.169.253",  # AWS DNS
        "169.254.169.123",  # AWS time
        "169.254.170.2",  # ECS task metadata and credentials
        "169.254.170.23",  # EKS Pod Identity
        "168.63.129.16",  # Azure WireServer
        "100.100.100.200",  # Alibaba Cloud
        "192.0.0.192",  # Oracle Cloud
        "fd00:ec2::254",  # AWS (IPv6)
        "fd00:ec2::23",  # EKS Pod Identity (IPv6)
    )
)
"""Cloud metadata and credential services: never reached, whatever the allow-list says."""


MAX_ANSWER = 32 * 1024 * 1024
"""The longest answer read from an address an application chose, once open."""
MAX_SECONDS = 600.0
"""The longest such an answer may take in all: a client's own timeout starts again at each byte."""


class AnswerTooLong(httpx.RequestError):
    """A server that sent more than is read."""


class OutboundRefused(BadRequest):
    """An address that may not be called."""

    def __init__(self, message: str) -> None:
        """Create the error.

        Args:
            message: Why, for the person who configured the address.
        """
        super().__init__(message, code="outbound_address")


async def resolve(host: str, port: int) -> list[str]:
    """The addresses a host name resolves to, IPv4 first.

    Returns:
        IP addresses.
    """
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    found = {str(i[4][0]) for i in infos}
    return sorted(found, key=lambda a: (":" in a, a))


_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
"""NAT64 prefixes (RFC 6052 well-known, RFC 8215 local use): the last 32 bits are an IPv4 address
a NAT64 gateway connects to."""


def _ip(text: str) -> Address | None:
    """An address, with an IPv4 address carried inside an IPv6 one taken out.

    IPv4-mapped (``::ffff:a.b.c.d``), IPv4-compatible (``::a.b.c.d``), NAT64 (``64:ff9b::a.b.c.d``),
    6to4 and Teredo addresses reach the IPv4 address they carry, where a network routes them:
    that address is the one judged (Python calls most of these forms global).

    Returns:
        The address, or None when the text is not one.
    """
    try:
        addr = ipaddress.ip_address(text.split("%", 1)[0].strip("[]"))
    except ValueError:
        return None
    if not isinstance(addr, ipaddress.IPv6Address):
        return addr
    if addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    raw = int(addr)
    if raw >> 32 == 0 and raw > 1:
        return ipaddress.IPv4Address(raw & 0xFFFFFFFF)
    if any(addr in n for n in _NAT64):
        return ipaddress.IPv4Address(raw & 0xFFFFFFFF)
    if addr.sixtofour is not None:
        return addr.sixtofour
    if addr.teredo is not None:
        return addr.teredo[1]
    return addr


def metadata(ip: str) -> bool:
    """Whether an address is a cloud metadata service.

    Returns:
        True for the addresses in ``METADATA`` (IPv4 mapped into IPv6 included).
    """
    addr = _ip(ip)
    return addr is not None and addr in METADATA


def is_public(ip: str) -> bool:
    """Whether an address is a public one, whatever form carries it (``_ip``).

    Returns:
        False for loopback, private, link-local, shared, multicast, reserved and unspecified
        addresses, for the metadata services and for what is not an address.
    """
    addr = _ip(ip)
    return addr is not None and addr not in METADATA and addr.is_global and not addr.is_multicast


@dataclass(frozen=True)
class Policy:
    """Which private hosts and networks the operator allows."""

    hosts: tuple[str, ...] = ()
    networks: tuple[Network, ...] = ()
    everything: bool = False
    """``*``: no address check (development)."""
    own: tuple[str, ...] = ()
    """Address prefixes of this service itself (the built-in assistant calls its admin MCP server
    on this machine): always allowed."""

    @classmethod
    def of(cls, allow: list[str] | tuple[str, ...], own: tuple[str, ...] = ()) -> Policy:
        """Read the operator's list.

        Args:
            allow: Host names (``mcp.internal``, ``*.internal.example``: a domain allows its
                subdomains), networks (``10.0.0.0/16``) and addresses (``10.1.2.3``), or ``*``.
            own: Address prefixes of this service itself.

        Returns:
            The policy.
        """
        hosts: list[str] = []
        nets: list[Network] = []
        everything = False
        for raw in allow:
            item = str(raw).strip().lower()
            if not item:
                continue
            if item == "*":
                everything = True
                continue
            try:
                nets.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                hosts.append(item.removeprefix("*.").rstrip("."))
        return cls(tuple(hosts), tuple(nets), everything, own)

    def host_allowed(self, host: str) -> bool:
        """Whether the operator allows a host name (a domain allows its subdomains).

        Returns:
            True when listed.
        """
        host = host.lower().rstrip(".")
        return any(host == d or host.endswith("." + d) for d in self.hosts)

    def address_allowed(self, ip: str, host: str) -> bool:
        """Whether a resolved address may be called for a host.

        Returns:
            False for a metadata service; True for a public address, or one in an allowed
            network, or one an allowed host resolves to.
        """
        addr = _ip(ip)
        if addr is None or addr in METADATA:
            return False
        if addr.is_global and not addr.is_multicast:
            return True
        return any(addr in n for n in self.networks) or self.host_allowed(host)


_policy: Policy | None = None
_resolver: Resolver = resolve
"""DNS resolution (tests replace it)."""


def _of(settings: Any) -> Policy:
    own = f"{str(settings.internal_base).rstrip('/')}/mcp/"
    return Policy.of(settings.outbound_private_allow, own=(own,))


def configure(settings: Any) -> None:
    """Set the process's policy from the settings (the services do).

    Args:
        settings: ``evokai.core.config.Settings``.
    """
    global _policy
    _policy = _of(settings)


def policy() -> Policy:
    """The process's policy (from the environment's settings when the services did not set it).

    Returns:
        The policy.
    """
    if _policy is None:
        from evokai.core.config import get_settings

        return _of(get_settings())
    return _policy


def check_syntax(url: str, what: str = "The address") -> None:
    """What can be told without resolving: scheme, credentials, a metadata address.

    Raises:
        OutboundRefused: Not http(s), credentials in it, no host, or a metadata address.
    """
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise OutboundRefused(f"{what} must be an http or https URL.")
    if parts.username or parts.password:
        raise OutboundRefused(f"{what} may not carry credentials.")
    if metadata(parts.hostname):
        raise OutboundRefused(f"{what} points at a cloud metadata service.")


async def check_host(host: str, port: int, what: str = "The address") -> list[str]:
    """Resolve a host and check every address it resolves to.

    Returns:
        The addresses (none when the policy allows everything: nothing was resolved).

    Raises:
        OutboundRefused: It does not resolve, or one of its addresses is not allowed.
    """
    p = policy()
    if metadata(host):
        raise OutboundRefused(f"{what} points at a cloud metadata service.")
    if p.everything:
        return []
    literal = _ip(host)
    if literal is not None:
        ips = [str(literal)]
    else:
        try:
            ips = await _resolver(host, port)
        except OSError as e:
            raise OutboundRefused(f"{what}: the host {host} could not be resolved.") from e
    if not ips:
        raise OutboundRefused(f"{what}: the host {host} could not be resolved.")
    for ip in ips:
        if metadata(ip):
            raise OutboundRefused(f"{what}: the host {host} is a cloud metadata service.")
        if not p.address_allowed(ip, host):
            raise OutboundRefused(
                f"{what}: the host {host} resolves to a private address; the operator can allow "
                "it with EVOKAI_OUTBOUND_PRIVATE_ALLOW."
            )
    return ips


def _own(url: str) -> bool:
    return any(url.strip().startswith(p) for p in policy().own)


def _port(url: str) -> int:
    parts = urlsplit(url.strip())
    return parts.port or (443 if parts.scheme == "https" else 80)


async def check(url: str, what: str = "The address") -> None:
    """Check an address before it is stored or called (``OutboundRefused`` when it may not be)."""
    check_syntax(url, what)
    if not _own(url):
        await check_host(urlsplit(url.strip()).hostname or "", _port(url), what)


async def read(
    http: httpx.AsyncClient,
    request: httpx.Request,
    *,
    max_bytes: int = MAX_ANSWER,
    seconds: float = MAX_SECONDS,
    **kwargs: Any,
) -> httpx.Response:
    """Send a request and read its answer, never past a size (as sent, and once open) or a time.

    Args:
        http: The client.
        request: The request.
        max_bytes: The longest answer.
        seconds: The longest it may take in all.
        **kwargs: As ``httpx.AsyncClient.send``.

    Returns:
        The response, read and open.

    Raises:
        AnswerTooLong: It is longer.
        httpx.ReadTimeout: It takes longer.
        httpx.DecodingError: Its compression cannot be read.
    """
    try:
        async with asyncio.timeout(seconds):
            res = await http.send(request, stream=True, **kwargs)
            try:
                if res.is_stream_consumed:
                    if len(res.content) > max_bytes:
                        raise AnswerTooLong("the answer is too long", request=request)
                    return res
                declared = res.headers.get("content-length", "")
                large = declared.isdigit() and int(declared) > max_bytes
                if large and request.method != "HEAD":
                    raise AnswerTooLong("the answer is too long", request=request)
                raw = bytearray()
                async for part in res.aiter_raw():
                    raw += part
                    if len(raw) > max_bytes:
                        raise AnswerTooLong("the answer is too long", request=request)
            finally:
                await res.aclose()
    except TimeoutError as e:
        raise httpx.ReadTimeout("the answer takes too long", request=request) from e
    try:
        body = inflate(bytes(raw), res.headers.get("content-encoding", ""), max_bytes)
    except TooLarge as e:
        raise AnswerTooLong("the answer is too long", request=request) from e
    except InflateError as e:
        raise httpx.DecodingError(str(e), request=request) from e
    gone = {"content-encoding", "content-length", "transfer-encoding"}
    return httpx.Response(
        res.status_code,
        headers=[(k, v) for k, v in res.headers.multi_items() if k.lower() not in gone],
        content=body,
        request=res.request,
        extensions={k: v for k, v in res.extensions.items() if k != "network_stream"},
        history=res.history,
    )


async def request(
    http: httpx.AsyncClient,
    method: str,
    url: str | httpx.URL,
    *,
    what: str = "The address",
    max_bytes: int = MAX_ANSWER,
    **kwargs: Any,
) -> httpx.Response:
    """Send a request to a checked address, pinned to it, never following a redirect.

    Args:
        http: The client.
        method: The method.
        url: The address (its query is kept; ``params`` are added as usual).
        what: Names the address in a refusal.
        max_bytes: The longest answer that is read (``AnswerTooLong`` past it).
        **kwargs: As ``httpx.AsyncClient.request`` (``follow_redirects`` is always off).

    Returns:
        The response (``OutboundRefused`` is raised when the address may not be called).
    """
    text = str(url)
    parts = urlsplit(text.strip())
    kwargs.pop("follow_redirects", None)
    auth = kwargs.pop("auth", httpx.USE_CLIENT_DEFAULT)

    async def plain() -> httpx.Response:
        req = http.build_request(method, text, **kwargs)
        return await read(http, req, max_bytes=max_bytes, auth=auth, follow_redirects=False)

    if not parts.scheme and not parts.netloc:
        # A path on the client's own base URL (set in code, never by an application).
        return await plain()
    check_syntax(text, what)
    host = parts.hostname or ""
    ips = [] if _own(text) else await check_host(host, _port(text), what)
    if not ips or _ip(host) is not None:
        return await plain()
    return await pinned(http, method, text, ips[0], max_bytes=max_bytes, auth=auth, **kwargs)


async def pinned(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    ip: str,
    *,
    max_bytes: int = MAX_ANSWER,
    **kwargs: Any,
) -> httpx.Response:
    """Send a request to an address already checked, connecting to that IP (no second lookup).

    The host name stays in ``Host`` and in the TLS server name, so certificates are checked as
    usual; a name that resolves elsewhere a moment later is never reached.

    Args:
        http: The client.
        method: The method.
        url: The address.
        ip: One of the addresses its host resolved to, checked.
        max_bytes: The longest answer that is read (``AnswerTooLong`` past it).
        **kwargs: As ``httpx.AsyncClient.request`` (``follow_redirects`` is always off).

    Returns:
        The response.
    """
    parts = urlsplit(url.strip())
    kwargs.pop("follow_redirects", None)
    netloc = f"[{ip}]" if ":" in ip else ip
    if parts.port:
        netloc += f":{parts.port}"
    target = urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))
    headers = httpx.Headers(kwargs.pop("headers", None))
    headers["Host"] = parts.netloc.rsplit("@", 1)[-1]
    extensions = dict(kwargs.pop("extensions", None) or {})
    extensions["sni_hostname"] = parts.hostname or ""
    auth = kwargs.pop("auth", httpx.USE_CLIENT_DEFAULT)
    req = http.build_request(method, target, headers=headers, extensions=extensions, **kwargs)
    return await read(http, req, max_bytes=max_bytes, auth=auth, follow_redirects=False)
