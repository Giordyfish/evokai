"""The keys somebody made: they go on working when that person leaves.

An application's keys (server and admin) belong to the application, not to who pressed the button:
ending them with the person could stop a service in production. But who made a key read it, and may
still have it. So a key keeps its author, and the console says which live keys a person made, for an
owner to decide.

An author is the id of a console user, the id of the key that made it, ``operator`` (the operator
key) or ``config`` (made at the start, from the settings). A key made with a key somebody made is
theirs too.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa

from evokai.assistant import delegation
from evokai.core.security import GATEWAY_KIND
from evokai.db import models as m
from evokai.identity.console import ConsoleLogin
from evokai.identity.models import AppPrincipal

CONFIG = "config"
OPERATOR = "operator"
CHUNK = 500
SAID = 50
"""Keys named in one audit entry."""


@dataclass
class Made:
    """What somebody made that still works."""

    keys: list[m.ApiKey] = field(default_factory=list)
    """Server and admin keys of the applications, the newest first."""
    gateway: int = 0
    """How many people's personal gateway keys they made: each is its person's."""

    def noted(self) -> dict[str, Any]:
        """For the audit log.

        Returns:
            keysMade (their public prefixes, the first ``SAID``), keysMadeCount and
            gatewayKeysMade, each only when there are some.
        """
        out: dict[str, Any] = {}
        if self.keys:
            out["keysMade"] = [f"evk_{k.kind}_{k.prefix}" for k in self.keys[:SAID]]
            out["keysMadeCount"] = len(self.keys)
        if self.gateway:
            out["gatewayKeysMade"] = self.gateway
        return out


def author_of(who: AppPrincipal | ConsoleLogin) -> str | None:
    """Who a key about to be made is made by.

    Returns:
        The author; None when the login does not say.
    """
    if isinstance(who, ConsoleLogin):
        said = delegation.login_subject(who.kind, who.user_id, who.key_id, who.application_id)
    else:
        said = who.subject or f"console:{who.key_id}"
    name = said.removeprefix("console:")
    return None if name.startswith("admin-app:") else name[:80] or None


async def of(store: Any, user_ids: Iterable[str]) -> dict[str, Made]:
    """What some console users made that still works.

    Returns:
        Each one's (empty for who made nothing).
    """
    k = m.ApiKey
    out = {u: Made() for u in user_ids}
    owner = {u: u for u in out}
    """Who stands behind an author: a revoked key may have made one that still works."""
    asked = list(owner)
    async with store.db.session() as s:
        while asked:
            rows: list[m.ApiKey] = []
            for i in range(0, len(asked), CHUNK):
                q = sa.select(k).where(k.author.in_(asked[i : i + CHUNK]))
                rows += (await s.execute(q)).scalars().all()
            asked = []
            for row in rows:
                if row.id in owner:
                    continue
                owner[row.id] = owner[str(row.author)]
                asked.append(row.id)
                if row.revoked_at is not None:
                    continue
                mine = out[owner[row.id]]
                if row.kind == GATEWAY_KIND:
                    mine.gateway += 1
                else:
                    mine.keys.append(row)
    for made in out.values():
        made.keys.sort(key=lambda x: x.created_at, reverse=True)
    return out


async def unknown(store: Any) -> int:
    """How many live keys of applications nobody knows the author of.

    Returns:
        The count: made before authors were kept, with no trace in the audit log.
    """
    k = m.ApiKey
    async with store.db.session() as s:
        q = sa.select(sa.func.count()).where(
            k.kind != GATEWAY_KIND, k.revoked_at.is_(None), k.author.is_(None)
        )
        return int(await s.scalar(q) or 0)
