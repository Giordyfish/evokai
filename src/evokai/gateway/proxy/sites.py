"""The site list: hosts the PAC sends to the proxy, blocked or passed unread.

An administrator lists sites in the console (the ``sites`` of the ``proxy`` console setting) or in
``EVOKAI_PROXY_SITES``, each with an action:

- ``block``: the PAC sends the host to the proxy, which refuses the ``CONNECT`` (403). The browser
  shows a generic connection error: no page can be shown inside TLS the proxy does not open.
- ``pass``: the PAC sends the host to the proxy (HTTPS only), which tunnels it without opening TLS,
  as the catalogue's static assets. Only the attempt is counted (the site, the day) and logged
  (the host and the PC's address, at most once every few minutes); never content.

A provider of the catalogue (``evokai.gateway.proxy.catalogue``) that no gateway enables can be
blocked like any other site. While a gateway enables it, it is read instead, and the block waits:
it holds again as soon as the provider is turned off. No host of the catalogue can be passed.

Neither action opens TLS, so the CA's Name Constraints (``evokai.gateway.proxy.ca``) do not change.
Reading a new site's content would need an adapter and a new CA: out of scope here.

A site is an exact name (``chat.example.com``) or every subdomain of a domain (``*.example.com``).
As the catalogue's wildcards (``catalogue.Host``) and the PAC's
``dnsDomainIs(host, ".example.com")``, ``*.example.com`` does **not** match ``example.com``
itself: list both when both are used.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from evokai.gateway.proxy import catalogue
from evokai.gateway.proxy.catalogue import Host

log = logging.getLogger("evokai.gateway.proxy")

BLOCK = "block"
PASS = "pass"  # ruff: ignore[hardcoded-password-string] (an action's name)
ACTIONS = (BLOCK, PASS)
MAX_SITES = 500
"""The longest site list (the PAC lists every site: each PC evaluates it on every request)."""

_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")

SECOND_LEVEL = frozenset({
    "ac",
    "co",
    "com",
    "edu",
    "go",
    "gob",
    "gov",
    "mil",
    "ne",
    "net",
    "nic",
    "or",
    "org",
})
"""Second-level labels that, under a two-letter country code, make a public suffix
(``co.uk``, ``com.au``, ``or.jp``): ``*.co.uk`` would block a whole country's companies."""

SHARED_SUFFIXES = frozenset({
    "appspot.com",
    "azurewebsites.net",
    "blogspot.com",
    "cloudfront.net",
    "firebaseapp.com",
    "github.io",
    "herokuapp.com",
    "netlify.app",
    "pages.dev",
    "vercel.app",
    "web.app",
    "workers.dev",
})
"""Hosting domains whose subdomains belong to unrelated owners (a few obvious ones of the Public
Suffix List; the list itself is not a dependency of the API)."""


class SiteError(ValueError):
    """A site the list cannot hold: ``code`` is the API's error code."""

    def __init__(self, code: str, message: str) -> None:
        """Keep the code with the message."""
        super().__init__(message)
        self.code = code
        self.message = message


MAX_SITE_NOTE = 500
"""Characters of a site's description."""


@dataclass(frozen=True)
class Site:
    """A listed site and its action."""

    host: Host
    action: str
    description: str = ""
    """Why it is listed (plain text, the console's note); the proxy never reads it."""

    @property
    def entry(self) -> str:
        """The site as written in the list (``name`` or ``*.name``)."""
        return self.host.entry

    def as_dict(self) -> dict[str, str]:
        """The site as stored.

        Returns:
            ``{"host": ..., "action": ...}``, and ``description`` when it has one.
        """
        out = {"host": self.entry, "action": self.action}
        if self.description:
            out["description"] = self.description
        return out


def public_suffix(name: str) -> bool:
    """Whether a domain is a public suffix (obvious cases: ``com``, ``co.uk``, ``github.io``).

    Returns:
        True when ``*.name`` would cover unrelated owners.
    """
    labels = name.split(".")
    if len(labels) < 2:
        return True
    if name in SHARED_SUFFIXES:
        return True
    return len(labels) == 2 and labels[0] in SECOND_LEVEL and len(labels[1]) == 2


def normalise(raw: str) -> Host:
    """A site as the list keeps it: lowercase, no trailing dot, IDNA (``xn--``) labels.

    Returns:
        The host (``wildcard`` for ``*.name``).

    Raises:
        SiteError: Not a host name (``proxy_site_invalid``), an IP address (``proxy_site_ip``), or a
            wildcard over a public suffix (``proxy_site_suffix``).
    """
    text = (raw or "").strip().lower()
    wildcard = text.startswith("*.")
    if wildcard:
        text = text[2:]
    if text.endswith("."):
        text = text[:-1]
    shown = raw.strip()[:80] if raw else ""
    try:
        ipaddress.ip_address(text.strip("[]"))
    except ValueError:
        pass
    else:
        raise SiteError("proxy_site_ip", f"{shown}: list a host name, not an IP address.")
    try:
        name = text.encode("idna").decode("ascii").lower() if text else ""
    except UnicodeError:
        name = ""
    labels = name.split(".")
    if (
        not name
        or len(name) > 253
        or (len(labels) < 2 and not wildcard)
        or not all(_LABEL.match(label) for label in labels)
        or labels[-1].isdigit()
    ):
        raise SiteError(
            "proxy_site_invalid",
            f"{shown or '(empty)'}: not a host name (write chat.example.com or *.example.com).",
        )
    if wildcard and public_suffix(name):
        raise SiteError(
            "proxy_site_suffix",
            f"{shown}: a wildcard over a public suffix would cover unrelated sites.",
        )
    return Host(name, wildcard=wildcard)


TAKEN = "it covers an AI host the proxy already serves (the catalogue)."
CHECK = (Host(catalogue.CHECK_HOST),)


def in_catalogue(host: Host, providers: Iterable[str] = tuple(catalogue.INTERCEPTED)) -> bool:
    """Whether a site would cover a host of these providers, a tunnelled one or the check host.

    An exact site does when an entry of the catalogue matches it; ``*.name`` does when it matches
    an entry, or when ``name`` is itself under a wildcard of the catalogue.

    Returns:
        True when it would.
    """
    providers = tuple(providers)
    assets = catalogue.TUNNELLED if catalogue.ANTHROPIC in providers else ()
    return _covers(host, (*catalogue.intercepted(providers), *assets, *CHECK))


def _covers(host: Host, entries: Iterable[Host]) -> bool:
    for c in entries:
        if not host.wildcard:
            if c.matches(host.name):
                return True
            continue
        if host.matches(c.name) or (c.wildcard and host.name == c.name):
            return True
        if c.wildcard and c.matches(host.name):
            return True
    return False


def parse(
    items: Any, *, strict: bool, served: Iterable[str] = (), kept: Iterable[str] = ()
) -> list[Site]:
    """The site list from a stored or sent value.

    Args:
        items: ``[{"host": ..., "action": "block"|"pass"}]``.
        strict: Raise on the first bad entry (the console's save); otherwise skip it with a
            warning (the environment and a stored value: the proxy never stops on them).
        served: When strict, the providers read now: blocking them here would do nothing.
        kept: Entries saved before, which stay whatever is read now.

    Returns:
        The sites, in the given order.

    Raises:
        SiteError: When strict, the first problem (``proxy_sites``, ``proxy_site_invalid``,
            ``proxy_site_ip``, ``proxy_site_suffix``, ``proxy_site_action``,
            ``proxy_site_catalogue``, ``proxy_site_duplicate``, ``proxy_sites_too_many``).
    """
    if items is None:
        return []
    if not isinstance(items, list):
        if strict:
            raise SiteError("proxy_sites", "The site list must be a list.")
        log.warning("proxy_sites_ignored", extra={"why": "not a list"})
        return []
    if len(items) > MAX_SITES:
        if strict:
            raise SiteError("proxy_sites_too_many", f"At most {MAX_SITES} sites.")
        log.warning("proxy_sites_truncated", extra={"count": len(items)})
        items = items[:MAX_SITES]
    out: list[Site] = []
    seen: set[tuple[str, bool]] = set()
    served, kept = tuple(served), set(kept)
    for item in items:
        try:
            site = _site(item, seen)
            if (
                strict
                and site.action == BLOCK
                and site.entry not in kept
                and site.entry not in catalogue.IDENTITY_ONLY
                and in_catalogue(site.host, served)
            ):
                raise SiteError("proxy_site_catalogue", f"{site.entry}: {TAKEN}")
            out.append(site)
        except SiteError as e:
            if strict:
                raise
            log.warning("proxy_site_ignored", extra={"code": e.code})
    return out


def _site(item: Any, seen: set[tuple[str, bool]]) -> Site:
    if not isinstance(item, dict):
        raise SiteError("proxy_site_invalid", "Each site is {host, action}.")
    raw = item.get("host")
    host = normalise(raw if isinstance(raw, str) else "")
    action = item.get("action")
    entry = ("*." if host.wildcard else "") + host.name
    if action not in ACTIONS:
        raise SiteError("proxy_site_action", f"{entry}: the action is block or pass.")
    if in_catalogue(host) if action == PASS else _covers(host, CHECK):
        raise SiteError("proxy_site_catalogue", f"{entry}: {TAKEN}")
    key = (host.name, host.wildcard)
    if key in seen:
        raise SiteError("proxy_site_duplicate", f"{entry}: listed twice.")
    seen.add(key)
    note = item.get("description")
    note = " ".join(note.split())[:MAX_SITE_NOTE] if isinstance(note, str) else ""
    return Site(host, action, note)


def effective(settings: Any, stored: Any) -> list[Site]:
    """The sites that apply: the console setting's ``sites`` when it has them, else the environment.

    Args:
        settings: The deployment's settings (``proxy_sites``, ``EVOKAI_PROXY_SITES``).
        stored: The ``proxy`` console setting, or None.

    Returns:
        The sites (bad entries skipped).
    """
    value: Any = getattr(settings, "proxy_sites", None) or []
    if isinstance(stored, dict) and isinstance(stored.get("sites"), list):
        value = stored["sites"]
    return parse(value, strict=False)


class SiteList:
    """The sites, for matching a host: an exact entry first, then the longest wildcard."""

    def __init__(self, sites: Iterable[Site] = ()) -> None:
        """Index the sites."""
        self.sites = tuple(sites)
        self._exact = {s.host.name: s for s in self.sites if not s.host.wildcard}
        self._wild = sorted(
            (s for s in self.sites if s.host.wildcard),
            key=lambda s: len(s.host.name),
            reverse=True,
        )

    def match(self, host: str) -> Site | None:
        """The site a host is.

        Returns:
            The site, or None.
        """
        host = host.lower().rstrip(".")
        hit = self._exact.get(host)
        if hit is not None:
            return hit
        return next((s for s in self._wild if s.host.matches(host)), None)
