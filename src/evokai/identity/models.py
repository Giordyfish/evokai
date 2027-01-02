"""Who is calling.

Two kinds of callers:

- an **application** with its API key (server-to-server, or admin), from its own backend;
- a **session** with a short-lived token the application minted for one subject, one agent and
  one conversation (the browser holds only this).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from evokai.core.security import SessionClaims
from evokai.db.repositories import Who


@dataclass(frozen=True)
class AppPrincipal:
    """An application authenticated with an API key."""

    application_id: str
    kind: str
    """``srv`` or ``adm``."""
    key_id: str
    console: bool = False
    """Authenticated by a console login (a person's browser): amounts are never sent to it."""
    role: str = "owner"
    """The console role on this application (keys act as its owner)."""
    actor: str = ""
    """Who, for the audit log: ``key:<prefix>``, ``admin-key:<id>``, ``operator-key``,
    ``sso:<e-mail>``, ``assistant:<the console login>``."""
    via: str = ""
    """``assistant`` for the console assistant's delegation token (``evokai.assistant``)."""
    subject: str = ""
    """The person's subject in the console assistant (``console:<login>``) for a console login or
    a delegation; empty for keys. A system application shows each person only this subject's
    conversations (``evokai.assistant.privacy``)."""


@dataclass(frozen=True)
class Directory:
    """A company's directory, authenticated with its token (``evokai.api.scim_routes``)."""

    token_id: str
    prefix: str
    groups: bool
    """Whether it may provision groups too."""


@dataclass(frozen=True)
class GatewayPerson:
    """A person authenticated on a gateway with their gateway key (``evokai.gateway``)."""

    application_id: str
    """The gateway."""
    key_id: str
    label: str
    """The person's name or e-mail, as the key was labelled."""
    email: str | None = None
    """Their work e-mail, when their key has one (lower case)."""
    rules: dict[str, Any] | None = field(default=None, compare=False)
    """What holds for them and not for the whole gateway (``evokai.gateway.rules``)."""
    groups: tuple[str, ...] = field(default=(), compare=False)
    """The groups of the company's directory they are in, among those a profile names
    (``evokai.identity.directory``)."""
    unproved: str = field(default="", compare=False)
    """Set while nobody confirmed that the login naming them is theirs (the gateway proxy): what is
    counted and recorded goes under this name, never under theirs."""

    @property
    def counted(self) -> str:
        """Whose requests, tokens and events these are."""
        return self.unproved or self.key_id

    @property
    def shown(self) -> str:
        """Their name in the records."""
        return f"{self.label[:100]} (unconfirmed)" if self.unproved else self.label

    @classmethod
    def of(cls, key: Any) -> GatewayPerson:
        """The person of a gateway key.

        Args:
            key: Its row.

        Returns:
            Them.
        """
        said = (key.directory or {}).get("groups") or ()
        groups = tuple(g for g in said if isinstance(g, str))
        return cls(key.application_id, key.id, key.label, key.email, key.rules, groups)

    def own(self) -> tuple[str, ...]:
        """The person's own identifiers: never a personal data finding in their own requests.

        Returns:
            The e-mail and the label (at least 3 characters each).
        """
        return tuple(dict.fromkeys(v for v in (self.email, self.label) if v and len(v) >= 3))


@dataclass(frozen=True)
class SessionPrincipal:
    """A browser session for one subject, one agent and one conversation."""

    claims: SessionClaims
    origins: list[str] = field(default_factory=list)
    app: Any = field(default=None, compare=False, repr=False)
    """The application row read when the token was checked, for the rest of that one request
    (it need not be read again). None where the principal outlives a request (a socket): the
    application is read when it is needed."""
    address: str | None = field(default=None, compare=False, repr=False)
    """The network address of that request (the limits of a shared page count it)."""

    @property
    def who(self) -> Who:
        """The data owner.

        Returns:
            Application and subject.
        """
        return Who(application_id=self.claims.application_id, subject=self.claims.subject)
