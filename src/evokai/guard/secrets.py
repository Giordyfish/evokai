"""Secrets and credentials in a text: API keys, tokens, private keys, passwords in URLs.

Formats with a recognisable shape only (no entropy guessing, which flags every id and hash), plus
the deployment's own secrets given literally (signing key, encryption key, operator key, MCP
secrets): if one of those ever appears in a model's output it is a leak by definition.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from evokai.guard import source
from evokai.guard.written import Span, escaped, gather

_JWT_PART = r"(?:(?!-eyJ)[A-Za-z0-9_-]){8,}+"
"""A part of a token: it stops where another could begin, so that a row of them is read once."""
RULES: list[tuple[str, re.Pattern[str]]] = [
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|$)")),
    ("evokai_key", re.compile(r"\bevk_(?:srv|adm|gw|pc)_[A-Za-z0-9]{6,24}_[A-Za-z0-9_-]{16,}")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}\b")),
    ("aws_secret_key", re.compile(r"(?i)aws.{0,20}?(?:secret|private).{0,20}?[:=]\s*['\"]?[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])"
        r"|\bsecret_?access_?key\\{0,3}['\"]?\s{0,8}[:=]\s{0,8}\\{0,3}['\"]?[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])"
        r"|\bsession_?token\\{0,3}['\"]?\s{0,8}[:=]\s{0,8}\\{0,3}['\"]?[A-Za-z0-9/+]{100,}=*")),
    ("jwt", re.compile(rf"\beyJ{_JWT_PART}\.eyJ{_JWT_PART}\.[A-Za-z0-9_-]{{8,}}")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("openai_key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{32,}")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("stripe_key", re.compile(r"\b(?:sk|rk|whsec)_(?:live|test)?_?[A-Za-z0-9]{20,}")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{24,}=*")),
    ("url_password", re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,20}://[^\s:/@\"<>\]\\]{0,64}:[^\s/@]{3,128}@")),
    ("assigned_secret", re.compile(r"(?i)(?<![A-Za-z0-9])(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|client[_-]?secret|private[_-]?key)(?:[_-]?\d{1,3}|[_-](?:prod|production|staging|stage|test|dev|live))?\b\\{0,3}['\"]?\s{0,20}[:=]\s{0,20}\\{0,3}['\"]?([^\s'\"<>]{8,})")),
]  # fmt: skip
"""(rule, pattern): the rule names a security event."""
ASSIGNED = "assigned_secret"
"""The rule told by a name alone: its group is the value, which in a program is often no secret
(:mod:`evokai.guard.source`)."""

LEAST = 12
"""Characters a secret of the deployment must have to be looked for."""


@dataclass(frozen=True)
class Found:
    """A secret in a text."""

    start: int
    end: int
    rule: str


def find(text: str, known: tuple[str, ...] = (), *, unfinished: bool = False) -> list[Found]:
    r"""Every secret in a text, without overlaps.

    In JSON a key may come right after an escape (``\nAKIA...``) and a secret of the deployment may
    be written with some: both are found (:mod:`evokai.guard.written`).

    Args:
        text: The text.
        known: Literal secrets of the deployment (at least 12 characters to count).
        unfinished: More of the text may come (an answer while it streams).

    Returns:
        What was found, in text order.
    """
    ways = escaped(text, as_is=True)
    if not ways:
        return _find(text, known, unfinished)

    def split(t: str) -> tuple[list[Span], list[Span]]:
        return [Span(f.start, f.end, f.rule, "") for f in _find(t, known, unfinished)], []

    return [Found(s.start, s.end, s.type) for s in gather(text, ways, split)[0]]


def _find(text: str, known: tuple[str, ...], unfinished: bool) -> list[Found]:
    found: list[Found] = []
    for rule, pattern in RULES:
        if rule == ASSIGNED:
            found += _assigned(text, pattern, unfinished)
            continue
        found += [Found(m.start(), m.end(), rule) for m in pattern.finditer(text)]
    for secret in known:
        if len(secret) < LEAST:
            continue
        at = text.find(secret)
        while at >= 0:
            found.append(Found(at, at + len(secret), "deployment_secret"))
            at = text.find(secret, at + 1)
    found.sort(key=lambda f: (f.start, -(f.end - f.start)))
    out: list[Found] = []
    for f in found:
        if out and f.start < out[-1].end:
            continue
        out.append(f)
    return out


def _assigned(text: str, pattern: re.Pattern[str], unfinished: bool) -> list[Found]:
    out: list[Found] = []
    at = 0
    while m := pattern.search(text, at):
        if source.is_code(text, m.start(1), unfinished=unfinished):
            at = m.start(1)  # what is written against it may hold another one
            continue
        out.append(Found(m.start(), m.end(), ASSIGNED))
        at = m.end()
    return out


def redact(text: str, found: list[Found] | None = None, known: tuple[str, ...] = ()) -> str:
    """Replace secrets with ``[SECRET]``.

    Returns:
        The text without them.
    """
    found = find(text, known) if found is None else found
    if not found:
        return text
    out, at = [], 0
    for f in found:
        out += [text[at : f.start], "[SECRET]"]
        at = f.end
    out.append(text[at:])
    return "".join(out)
