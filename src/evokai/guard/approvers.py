"""Who may approve a tool call that a rule sends to a manager, and who never may.

A rule names console roles and groups of the application's users, like a workflow's approval step.
The person who asked can never approve their own call, whatever their roles: what is known of them
(the application's id of them, their e-mail, their id on Slack or Teams) is kept as keyed hashes
with the request and compared with whoever decides. When the two cannot be compared (an application
that never says the person's e-mail and a manager in the console), nobody can tell them apart, so
the decision is refused. Only two addresses that somebody vouches for (the application, the identity
provider, the channel) show that two people differ; every other id can only show that they do not.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import jwt
from pydantic import BaseModel, ConfigDict, Field

from evokai.identity.roles import at_least

CONSOLE_VIAS = frozenset({"console", "slack", "teams"})
"""Where a decision is taken with a console role; ``api`` goes by the user's groups."""
CLAIMS = ("sub", "oid", "email", "upn", "preferred_username", "unique_name")
"""The claims of a forwarded credential that say who the person is."""


def _operator() -> list[Literal["operator", "owner"]]:
    return ["operator"]


class Approvers(BaseModel):
    """Who may approve the calls of a rule."""

    model_config = ConfigDict(extra="forbid")
    roles: list[Literal["operator", "owner"]] = Field(
        default_factory=_operator, min_length=1, max_length=2
    )
    """Console roles (the role or a higher one), in the console, on Slack and on Teams."""
    groups: list[str] = Field(default_factory=list, max_length=50)
    """Groups of the application's users that may approve through the API (any of them); empty: any
    user the application vouches for."""


@dataclass(frozen=True)
class Decider:
    """Whoever decides, as far as the way they decide can tell."""

    name: str
    """How the record names them."""
    via: str
    """``console``, ``slack``, ``teams`` or ``api``."""
    role: str | None = None
    groups: tuple[str, ...] = ()
    ids: frozenset[str] = field(default_factory=frozenset)
    """Their identities, hashed (``Identities.of``)."""

    def stored(self) -> dict[str, Any]:
        """What the approval keeps, to look at it again when the call runs.

        Returns:
            A JSON-able dict (their identities only as hashes).
        """
        return {
            "via": self.via,
            "role": self.role,
            "groups": list(self.groups),
            "ids": sorted(self.ids),
        }

    @classmethod
    def read(cls, raw: Mapping[str, Any] | None) -> Decider:
        """A stored decider (``stored``).

        Returns:
            The decider, without a name.
        """
        raw = raw or {}
        return cls(
            "",
            str(raw.get("via") or ""),
            raw.get("role"),
            tuple(raw.get("groups") or ()),
            frozenset(raw.get("ids") or ()),
        )


def meets(needed: Iterable[Mapping[str, Any]], who: Decider) -> bool:
    """Whether someone may approve: every rule that sent the call must accept them.

    Args:
        needed: Each rule's ``Approvers``, as data.
        who: Whoever decides.

    Returns:
        True when all of them do (False when there is none).
    """
    rules = list(needed)
    for a in rules:
        if who.via in CONSOLE_VIAS:
            if not any(at_least(who.role, r) for r in a.get("roles") or ["operator"]):
                return False
        elif who.via == "api":
            groups = set(a.get("groups") or [])
            if groups and not groups & set(who.groups):
                return False
        else:
            return False
    return bool(rules)


def merged(needed: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The approvers of a call as the queue shows them.

    Returns:
        ``roles`` and ``groups`` of every rule, and each rule's own under ``all``.
    """
    return {
        "roles": sorted({r for a in needed for r in a.get("roles") or ["operator"]}),
        "groups": sorted({g for a in needed for g in a.get("groups") or []}),
        "all": [dict(a) for a in needed],
    }


class Identities:
    """People's identities as keyed hashes: they compare, they do not tell."""

    def __init__(self, hash_key: str) -> None:
        """Configure.

        Args:
            hash_key: The deployment's hash key (``Keyring.hash_key``).
        """
        self.key = hash_key.encode()

    def _one(self, value: str) -> str:
        v = value.strip().lower()
        return hmac.new(self.key, f"evokai-person\n{v}".encode(), hashlib.sha256).hexdigest()[:32]

    def of(self, *ids: str | None, email: str | None = None) -> frozenset[str]:
        """The hashes of what is known of a person.

        Args:
            ids: Their ids, wherever they come from, also when they look like an address: they can
                find that two people are the same one, never that they are not.
            email: Their address as somebody vouches for it.

        Returns:
            ``i:`` (an id) or ``e:`` (the address) and 32 hex digits each; empty values left out.
        """
        out = {f"i:{self._one(v)}" for v in ids if v and v.strip()}
        if email and email.strip():
            name, _, host = email.strip().partition("@")
            out.add(f"{'e' if name and '.' in host else 'i'}:{self._one(email)}")
        return frozenset(out)

    def of_person(self, email: str | None, key_id: str) -> str:
        """Whose the calls of shared tools are, for the limits on a total.

        One person's, whichever key of a gateway they use.

        Returns:
            Their address as a keyed hash, or the key when it has none.
        """
        return f"gateway:{min(self.of(email=email), default=key_id)}"

    def of_credential(self, credential: str | None) -> frozenset[str]:
        """Who a forwarded credential says the person is, when it is a JWT.

        Its signature is not checked, so what it says, an address too, is an id like any other:
        it can only stop an approval, never allow one.

        Returns:
            The hashes (none for an opaque credential).
        """
        if not credential:
            return frozenset()
        try:
            claims = jwt.decode(credential, options={"verify_signature": False})
        except jwt.PyJWTError:
            return frozenset()
        return self.of(*(str(claims[k]) for k in CLAIMS if isinstance(claims.get(k), str)))


def same_person(requester: Iterable[str], decider: Iterable[str]) -> bool | None:
    """Whether whoever decides is the person who asked.

    Returns:
        True or False; None when the two have no kind of identity in common to compare, so nobody
        can tell.
    """
    a, b = set(requester), set(decider)
    if {x[2:] for x in a} & {x[2:] for x in b}:
        return True
    # Two addresses compare. Two other ids say nothing by themselves: they may come from different
    # systems, so only whoever knows they do not says so (two ids of the application's own).
    return False if all(any(x.startswith("e:") for x in ids) for ids in (a, b)) else None
