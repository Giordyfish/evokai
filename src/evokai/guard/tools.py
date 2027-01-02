"""The tool policy: which tools, with which arguments, how often, to which addresses.

Every check returns a :class:`ToolDecision`; the turn engine turns a refusal into a tool result the
model can read (``Blocked by the security policy: ...``), never into a failed turn, so a model
that tried something it may not do can still answer.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from evokai.core import schemas, webhost
from evokai.guard.config import ToolSettings
from evokai.guard.content import host_allowed

log = logging.getLogger("evokai.guard")

_ADDRESS = re.compile(
    r"(?:https?|wss?|ftp):[^\s\"'<>)\]]+|\b[a-z][a-z0-9+.-]{1,20}://[^\s\"'<>)\]]+", re.I
)
"""An address with its scheme, wherever it is in a text."""
_HOSTLIKE = re.compile(
    r"(?:www\.[^\s/]+|[\\/]{2}[^\s/\\]+"
    r"|(?:[\w-]+\.)+[a-z]{2,24}\.?(?::\d+(?![\w.])|[/?#\\])"
    r"|(?:\d{1,3}\.){3}\d{1,3}(?![\w.])|\[[0-9a-f:.]{2,45}\]|localhost\b)",
    re.I,
)
"""A value that is a host without a scheme: ``www.example.com``, ``example.com/path``,
``example.com:8080``, ``//example.com``, an IP address (not a file name)."""
_A_HOST = re.compile(r"[^\s/@]+(?:\.[^\s/@]+)+\Z")
_NAMES_A_HOST = re.compile(
    r"(?:^|_)(?:url|uri|href|link|host|hostname|domain|endpoint|server|site|webhook|proxy|origin"
    r"|base_url|callback)s?(?:$|_)"
)
"""Arguments whose value is an address even when it reads as a file's name."""
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def matches(name: str, patterns: list[str] | None) -> bool:
    """Whether a tool name matches any glob.

    Returns:
        True on a match.
    """
    return any(fnmatch.fnmatchcase(name, p) for p in patterns or [])


@dataclass(frozen=True)
class ToolDecision:
    """The outcome of a check."""

    allowed: bool
    rule: str = ""
    reason: str = ""
    """English text for the model (and the event)."""
    about: str = ""
    """The reason without the call's values, for the event; empty when ``reason`` has none."""


ALLOW = ToolDecision(True)


def offered(name: str, settings: ToolSettings) -> bool:
    """Whether a tool may be offered at all (allow and deny lists).

    Returns:
        True when allowed.
    """
    if matches(name, settings.deny):
        return False
    return settings.allow is None or matches(name, settings.allow)


def needs_confirmation(name: str, settings: ToolSettings) -> bool:
    """Whether the policy forces a confirmation for this tool.

    Returns:
        True when the tool is in ``confirm``.
    """
    return matches(name, settings.confirm)


def check_args(args: dict[str, Any], schema: dict[str, Any] | None) -> ToolDecision:
    """Validate a call's arguments against the tool's input schema.

    The schema comes from the tool's server: one that cannot be used (invalid, a reference to
    another document, too slow) is not held against the call.

    Returns:
        The decision, with the first errors in the reason.
    """
    if not schema:
        return ALLOW
    try:
        errors = schemas.remote_errors(schema, args)
    except schemas.SchemaError as e:
        log.warning("tool_schema_unusable", extra={"reason": str(e)})
        return ALLOW
    if not errors:
        return ALLOW
    places = [("/".join(map(str, e.path)) or "(root)", e) for e in errors[:5]]
    detail = "; ".join(f"{at}: {e.message}" for at, e in places)
    about = "; ".join(f"{at}: {e.validator}" for at, e in places)
    return ToolDecision(
        False, "invalid_args", f"invalid arguments ({detail[:400]})", about=about[:400]
    )


def addresses(value: Any, name: str = "") -> list[str]:
    """Every network address in the arguments, those inside a longer text too.

    Args:
        value: The arguments, or one of them.
        name: The argument it is the value of.

    Returns:
        The addresses.
    """
    out: list[str] = []
    if isinstance(value, str):
        v = value.strip()
        found = [m[0] for m in _ADDRESS.finditer(v)]
        if not (found and v.startswith(found[0])) and (
            _HOSTLIKE.match(v)
            or (
                _A_HOST.match(v)
                and _NAMES_A_HOST.search(_CAMEL.sub("_", name).lower().replace("-", "_"))
            )
        ):
            out.append(v)
        out += found
    elif isinstance(value, list):
        for x in value:
            out += addresses(x, name)
    elif isinstance(value, dict):
        for k, x in value.items():
            out += addresses(x, str(k))
    return out


def check_egress(name: str, args: dict[str, Any], settings: ToolSettings) -> ToolDecision:
    """Addresses in a call's arguments must be in the egress allow-list (when one is set).

    An address that two programs would read differently is refused like a host not in the list.

    Returns:
        The decision.
    """
    allow = settings.egress_allow
    if allow is None or not matches(name, settings.egress_tools or ["*"]):
        return ALLOW
    for addr in addresses(args):
        host = "" if webhost.odd(addr) else webhost.host_of(addr)
        if not host_allowed(host, allow):
            return ToolDecision(False, "egress", f"the address {host or addr[:60]} is not allowed")
    return ALLOW


def call_key(name: str, args: dict[str, Any]) -> str:
    """A fingerprint of a call (tool and arguments), for loop detection.

    Returns:
        A short hash.
    """
    raw = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(f"{name}\x00{raw}".encode()).hexdigest()[:16]


@dataclass
class TurnCalls:
    """The calls of one turn or run, for loop detection and the per-turn budget."""

    seen: dict[str, int] = field(default_factory=dict)
    count: int = 0
    tokens: int = 0

    def loop(self, name: str, args: dict[str, Any], threshold: int) -> ToolDecision:
        """Count a call; the ``threshold``-th identical one is a loop.

        Returns:
            The decision.
        """
        key = call_key(name, args)
        self.seen[key] = self.seen.get(key, 0) + 1
        if self.seen[key] >= threshold:
            return ToolDecision(
                False,
                "loop",
                f"the same call was made {self.seen[key]} times in this turn; stop repeating it",
            )
        return ALLOW


def rate_for(name: str, settings: ToolSettings) -> tuple[str, int] | None:
    """The rate limit that applies to a tool: the most specific glob wins.

    Returns:
        (glob, calls per minute), or None.
    """
    rates = settings.rate_per_minute or {}
    hits = [(p, n) for p, n in rates.items() if fnmatch.fnmatchcase(name, p)]
    if not hits:
        return None
    return max(hits, key=lambda x: (x[0] != "*", len(x[0])))
