"""The hosts the proxy serves, per provider, and the PAC file that sends PCs to it.

Three sets:

- **intercepted**: TLS is opened and the adapters read the traffic. Only the hosts of providers
  enabled on some gateway and served by at least one adapter in this build: a provider without
  adapters is refused rather than tunnelled unread (fail closed).
- **tunnelled**: static assets and updates of the same apps, passed without opening TLS when a PC
  sends them anyway (Claude Code with ``HTTPS_PROXY`` sends everything). The PAC never lists them.
- the **check host** ``evokai.check``: the proxy answers it itself (is this PC going through the
  proxy, and as whom).

Any other host is refused with 403: the proxy is never an open proxy. An administrator may add
sites to block or to pass unread (``evokai.gateway.proxy.sites``) and block AI services
(``evokai.gateway.ai_services``); none of it opens TLS. The CA's Name Constraints
(``evokai.gateway.proxy.ca``) cover every provider's domains here plus the check host, so turning a
provider on later needs no new CA.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

CHECK_HOST = "evokai.check"
"""Not a real domain: the PAC lists it and the proxy answers it."""

ANTHROPIC = "anthropic"
OPENAI = "openai"
GITHUB = "github"
GOOGLE = "google"
MISTRAL = "mistral"
MICROSOFT = "microsoft"
XAI = "xai"
CURSOR = "cursor"
WINDSURF = "windsurf"
AMP = "amp"
KIRO = "kiro"


_ESCAPED = re.compile(r"%([0-9A-Fa-f]{2})")
_PLAIN = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
"""The characters that mean the same written as they are or as ``%XX`` (RFC 3986, unreserved)."""
_SLASHES = re.compile(r"/{2,}")


def canonical_host(host: str) -> str:
    """The one way a host name is written: lower case, without the dot that ends a full name.

    Returns:
        The name.
    """
    return host.lower().removesuffix(".")


def one_slash(path: str) -> str:
    """A path with each row of slashes written as one.

    Returns:
        It.
    """
    return _SLASHES.sub("/", path)


def canonical_path(path: str) -> str | None:
    """The one way a path is written, as the server that gets it may read it.

    Args:
        path: The path as the client wrote it, without its query.

    Returns:
        It, without needless escapes and repeated slashes; None for one with a segment that goes
        back or nowhere (``..``), or with a backslash: no app sends them, and servers read them in
        different ways.
    """

    def plain(found: re.Match[str]) -> str:
        char = chr(int(found[1], 16))
        return char if char in _PLAIN else found[0]

    said = _SLASHES.sub("/", _ESCAPED.sub(plain, path))
    back = "\\" in said or any(s in (".", "..") for s in said.split("/"))
    return None if back else said


@dataclass(frozen=True)
class Host:
    """A host of the catalogue: an exact name, or every subdomain of a domain (``*.name``)."""

    name: str
    wildcard: bool = False
    joint: str = "."
    """What is between a wildcard and its domain: ``-my.`` keeps only the names that end so."""

    @property
    def ending(self) -> str:
        """How every host of a wildcard ends."""
        return self.joint + self.name

    @property
    def entry(self) -> str:
        """The host as it is written (``name`` or ``*.name``)."""
        return f"*{self.ending}" if self.wildcard else self.name

    def matches(self, host: str) -> bool:
        """Whether a host name is this entry.

        Returns:
            True when it is.
        """
        host = canonical_host(host)
        if self.wildcard:
            return host.endswith(self.ending)
        return host == self.name


INTERCEPTED: dict[str, tuple[Host, ...]] = {
    ANTHROPIC: (
        Host("api.anthropic.com"),
        Host("claude.ai"),
        Host("claudeusercontent.com", wildcard=True),
        Host("claude.com"),
        Host("platform.claude.com"),
    ),
    OPENAI: (Host("chatgpt.com"), Host("api.openai.com")),
    GITHUB: (
        Host("githubcopilot.com", wildcard=True),
        Host("copilot-proxy.githubusercontent.com"),
        Host("api.github.com"),
    ),
    GOOGLE: (
        Host("gemini.google.com"),
        Host("geminiweb-pa.clients6.google.com"),
        Host("push.clients6.google.com"),
        Host("content-push.googleapis.com"),
    ),
    MISTRAL: (Host("chat.mistral.ai"),),
    MICROSOFT: (
        Host("m365.cloud.microsoft"),
        Host("copilot.cloud.microsoft"),
        Host("copilot.microsoft.com"),
        Host("copilot.com"),
        Host("copilot.com", wildcard=True),
        Host("substrate.office.com"),
    ),
    XAI: (Host("grok.com"),),
    CURSOR: (Host("cursor.com"), Host("cursor.sh", wildcard=True)),
    WINDSURF: (
        Host("windsurf.com"),
        Host("windsurf.com", wildcard=True),
        Host("codeium.com", wildcard=True),
    ),
    AMP: (Host("ampcode.com"), Host("ampcode.com", wildcard=True)),
    KIRO: (
        Host("kiro.dev", wildcard=True),
        Host("q.us-east-1.amazonaws.com"),
        Host("q.eu-central-1.amazonaws.com"),
        Host("codewhisperer.us-east-1.amazonaws.com"),
    ),
}
"""Per provider, the hosts whose traffic is read. Only the first two were measured: the others
publish no format, and are read by what their requests are made of (``evokai.gateway.wire``)."""

GENERIC = frozenset({GOOGLE, MISTRAL, MICROSOFT, XAI, CURSOR, WINDSURF, AMP, KIRO})
"""Providers whose every write is read by ``adapters.anything``."""

ONLY = {"substrate.office.com": re.compile(r"(?i)^/[^?]*copilot")}
"""Hosts an AI app shares with other apps: only these paths are read. Outlook and Teams use
Microsoft's substrate too, and a hidden value in an e-mail would stay hidden there."""

SIGN_IN = ("platform.claude.com", "/v1/oauth/token")
"""Claude Code's OAuth token endpoint (``TOKEN_URL`` in the Claude Code 2.1.332 bundle)."""

IDENTITY_ONLY = frozenset({"platform.claude.com", "api.github.com"})
"""Hosts opened only to read who signed in: Claude Code's OAuth token answer (``SIGN_IN`` names the
account and its organisation), and GitHub's user and Copilot token answers
(``GET api.github.com/user``, ``/copilot_internal/user``, ``/copilot_internal/v2/token``). Any
other write to Anthropic's console is read as on its other hosts; the rest of GitHub's API is no
AI, and no adapter reads it. An administrator may block the host: only those requests then pass.
No token is ever logged or kept."""

_CLAUDE_MODELS = re.compile(r"^/v\d+/(?:messages|complete|chat|responses|embeddings)(?:/|$)")
_COPILOT_MODELS = re.compile(r"/(?:chat|completions|responses|messages|embeddings|engines)(?:/|$)")


def asks_model(host: str, path: str) -> bool:
    """Whether a write goes to a model, on the hosts that are a provider's API and no page.

    Args:
        host: The host.
        path: The path, as ``canonical_path`` writes it.

    Returns:
        True for every write to OpenAI's API, and for the model endpoints of Anthropic's (Claude
        Code's own channels are on the same host) and of Copilot's (its tools and telemetry are).
    """
    if host == "api.openai.com":
        return True
    if host == "api.anthropic.com":
        return _CLAUDE_MODELS.search(path) is not None
    if host.endswith(".githubcopilot.com") or host == "copilot-proxy.githubusercontent.com":
        return not path.startswith("/mcp") and _COPILOT_MODELS.search(path) is not None
    return False


TUNNELLED: tuple[Host, ...] = (
    Host("downloads.claude.ai"),
    Host("s-cdn.anthropic.com"),
    Host("assets-proxy.anthropic.com"),
)
"""Static assets and updates: passed without opening TLS when a PC sends them."""

NAME_CONSTRAINTS: tuple[str, ...] = (
    "api.anthropic.com",
    "claude.ai",
    "claudeusercontent.com",
    "claude.com",
    "chatgpt.com",
    "api.openai.com",
    "githubcopilot.com",
    "copilot-proxy.githubusercontent.com",
    "api.github.com",
    "gemini.google.com",
    "geminiweb-pa.clients6.google.com",
    "push.clients6.google.com",
    "content-push.googleapis.com",
    "chat.mistral.ai",
    "m365.cloud.microsoft",
    "copilot.cloud.microsoft",
    "copilot.microsoft.com",
    "copilot.com",
    "substrate.office.com",
    "grok.com",
    "cursor.com",
    "cursor.sh",
    "windsurf.com",
    "codeium.com",
    "ampcode.com",
    "kiro.dev",
    "q.us-east-1.amazonaws.com",
    "q.eu-central-1.amazonaws.com",
    "codewhisperer.us-east-1.amazonaws.com",
    CHECK_HOST,
)
"""The DNS subtrees the intermediate CA may sign for (each covers its subdomains too)."""

GATEWAY_PROVIDER = {p: p for p in INTERCEPTED}
"""The gateway provider whose switch turns a catalogue provider on. Most have no base URL door:
only the proxy serves them."""


def intercepted(providers: Iterable[str]) -> tuple[Host, ...]:
    """The hosts read for these catalogue providers.

    Returns:
        The hosts.
    """
    return tuple(h for p in providers for h in INTERCEPTED.get(p, ()))


def served(enabled: Iterable[str], with_adapters: Iterable[str]) -> list[str]:
    """The catalogue providers the proxy serves.

    Args:
        enabled: Gateway providers enabled on at least one active gateway.
        with_adapters: Catalogue providers at least one adapter of this build handles.

    Returns:
        Catalogue providers, in catalogue order.
    """
    on = set(enabled)
    have = set(with_adapters)
    return [p for p in INTERCEPTED if p in have and GATEWAY_PROVIDER[p] in on]


def provider_of(host: str) -> str | None:
    """The catalogue provider a host belongs to.

    Returns:
        The provider, or None.
    """
    return next(
        (p for p, hosts in INTERCEPTED.items() if any(h.matches(host) for h in hosts)), None
    )


def is_tunnelled(host: str) -> bool:
    """Whether a host is passed without opening TLS.

    Returns:
        True when it is.
    """
    return any(h.matches(host) for h in TUNNELLED)


def pac(
    hosts: Iterable[Host],
    address: str,
    *,
    fallback: str = "block",
    blocked: Iterable[Host] = (),
    passed: Iterable[Host] = (),
    services: Mapping[str, bool] | None = None,
    refuser: str = "",
) -> str:
    """The PAC file: the catalogue's hosts, the listed sites and the check host go to the proxy.

    Exact names are tested first, then domains from the longest, so an exact site wins over a
    wildcard as it does in the proxy (``sites.SiteList``). A passed site goes to the proxy over
    HTTPS only (the proxy tunnels port 443 alone): plain HTTP to it stays direct. A blocked site
    names only the proxy whatever the fallback: an unreachable proxy never opens it. The domains of
    the AI services come last, in one table looked up by the host's name and those above it: the
    list is long, and every request of the PC goes through here.

    Args:
        hosts: The intercepted hosts.
        address: The proxy's ``host:port`` as PCs reach it.
        fallback: ``block`` (only the proxy) or ``direct`` (direct when it cannot be reached).
        blocked: The sites the proxy refuses (``sites.BLOCK``).
        passed: The sites the proxy tunnels unread (``sites.PASS``).
        services: The domains of blocked AI services (``ai_services.Blocks.domains``): True is
            refused, False goes direct though a domain above it is refused.
        refuser: What refuses those domains (default: the proxy).

    Returns:
        The JavaScript of the PAC file.
    """
    target = f"PROXY {address}" + ("; DIRECT" if fallback == "direct" else "")
    to_proxy = f'"{target}"'
    only_proxy = f'"PROXY {address}"'
    https_only = f'(https ? "{target}" : "DIRECT")'
    rules: dict[tuple[str, bool], str] = {}
    for h in passed:
        rules[_key(h)] = https_only
    for h in blocked:
        rules[_key(h)] = only_proxy
    for h in hosts:
        rules[_key(h)] = to_proxy
    if address:
        rules[CHECK_HOST, False] = to_proxy
    exact = sorted((name, r) for (name, wild), r in rules.items() if not wild)
    domains = sorted(
        ((name, r) for (name, wild), r in rules.items() if wild),
        key=lambda x: (-len(x[0]), x[0]),
    )
    lines = [
        "// Evokai gateway proxy: AI hosts and listed sites go through the company proxy,",
        "// everything else direct.",
        *_table(services),
        "function FindProxyForURL(url, host) {",
        # The dot that ends a full name is not a way around the proxy.
        '  host = host.toLowerCase().replace(/\\.$/, "");',
    ]
    if any(r == https_only for _, r in exact + domains):
        lines.append('  var https = shExpMatch(url, "https:*");')
    lines += [f'  if (host == "{name}") return {r};' for name, r in exact]
    lines += [f'  if (dnsDomainIs(host, "{name}")) return {r};' for name, r in domains]
    if services:
        lines += [
            "  for (var name = host; name; ) {",
            f'    if (ais[name] === 1) return "PROXY {refuser or address}";',
            "    if (ais[name] === 0) break;",
            '    var dot = name.indexOf(".");',
            '    name = dot < 0 ? "" : name.substring(dot + 1);',
            "  }",
        ]
    lines += ['  return "DIRECT";', "}", ""]
    return "\n".join(lines)


def _key(h: Host) -> tuple[str, bool]:
    return (h.ending if h.wildcard else h.name), h.wildcard


def _table(services: Mapping[str, bool] | None) -> list[str]:
    if not services:
        return []
    names = ", ".join(f'"{d}": {int(refused)}' for d, refused in sorted(services.items()))
    return [f"var ais = {{{names}}};"]
