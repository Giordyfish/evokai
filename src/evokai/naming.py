"""Names, stable ids and descriptions of the resources a person names in the console.

Every resource has a stable id (a uuid) that never changes, and a name a person can change
(``evokai.renames``). Agents, prompts and workflows are stored as one row per version: their
stable id is ``agent_id``, ``prompt_id`` and ``workflow_id``, the same on every version. The
others are one row each and their row id is the stable id.

Every resource also has an optional description: plain text, at most ``MAX_DESCRIPTION``
characters (a skill's is longer, it goes into prompts).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from evokai.core.errors import BadRequest

MAX_DESCRIPTION = 1000
"""Characters of a description."""

_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def is_id(ref: str) -> bool:
    """Whether a reference is shaped like a stable id (a uuid) rather than a name.

    Returns:
        True for a lower-case uuid.
    """
    return bool(_ID.match(ref or ""))


@dataclass(frozen=True)
class NameRule:
    """What a kind's name may be."""

    pattern: re.Pattern[str] | None
    """None: any text without control characters."""
    max_length: int
    hint: str
    """What the rule is, for the error message."""


_HANDLE = "letters, digits, - and _"
RULES: dict[str, NameRule] = {
    "agent": NameRule(re.compile(r"^[A-Za-z0-9_-]+$"), 80, _HANDLE),
    "mcp_server": NameRule(re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$"), 80, _HANDLE),
    "skill": NameRule(
        re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"), 80, "letters, digits, ., - and _"
    ),
    "prompt": NameRule(
        re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"), 80, "letters, digits, ., - and _"
    ),
    "knowledge_base": NameRule(re.compile(r"^[a-z0-9][a-z0-9_-]*$"), 80, "lower-case " + _HANDLE),
    "workflow": NameRule(re.compile(r"^[a-z0-9][a-z0-9_-]*$"), 80, "lower-case " + _HANDLE),
    "channel": NameRule(re.compile(r"^[A-Za-z0-9_-]+$"), 80, _HANDLE),
    "eval_case": NameRule(None, 120, "a short text"),
    "policy_test": NameRule(None, 120, "a short text"),
    "application": NameRule(None, 200, "a short text"),
    "gateway": NameRule(None, 120, "a short text"),
    "key": NameRule(None, 120, "a short text"),
    "voice": NameRule(None, 120, "a short text"),
}
"""The name rule of each kind: handles (names other configuration and callers use) are
restricted, labels are any short text."""

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def check_name(kind: str, name: str) -> str:
    """Check a new name of a resource.

    Args:
        kind: A key of ``RULES``.
        name: The name asked for.

    Returns:
        The name, trimmed.

    Raises:
        BadRequest: 400 ``invalid_name``, saying what the kind's names may be.
    """
    rule = RULES[kind]
    clean = (name or "").strip()
    ok = bool(clean) and len(clean) <= rule.max_length and not _CONTROL.search(clean)
    if ok and rule.pattern is not None:
        ok = bool(rule.pattern.match(clean))
    if not ok:
        raise BadRequest(
            f"A {kind.replace('_', ' ')} name is {rule.hint}, 1 to {rule.max_length} characters.",
            code="invalid_name",
        )
    return clean


def clean_description(value: str | None, limit: int = MAX_DESCRIPTION) -> str:
    """A description as it is kept: plain text, trimmed, line breaks kept.

    Args:
        value: The text (None: empty).
        limit: The most characters.

    Returns:
        The text.

    Raises:
        BadRequest: 400 ``description_too_long``.
    """
    text = _CONTROL.sub(lambda m: m.group(0) if m.group(0) in "\n\t" else "", value or "").strip()
    if len(text) > limit:
        raise BadRequest(
            f"A description has {limit:,} characters at most.", code="description_too_long"
        )
    return text
