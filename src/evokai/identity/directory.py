"""The groups of the company's directory a gateway person is in.

They give a person the profiles of their role or department (``evokai.gateway.profiles``). The
sign-in with the work account says them each time a person signs in to a gateway's pages or joins
with Evokai Desktop: in between, a change in the directory is not seen, unless the directory
provisions its groups (``evokai.identity.provisioning``).

Only the groups a profile of the person's gateway names are kept: the others say things about a
person nobody here needs.
"""

from __future__ import annotations

import logging
from typing import Any

from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.gateway import profiles
from evokai.identity.sso import SsoConfig

log = logging.getLogger("evokai.directory")

MAX_GROUPS = 50
"""The most groups kept of a person."""


def of_claims(cfg: SsoConfig, claims: dict[str, Any]) -> list[str] | None:
    """The groups an ID token says.

    Returns:
        Them (empty when it names none); None when the provider says there are too many to list
        them, as Microsoft Entra ID does past 200: nobody knows which.
    """
    elsewhere = claims.get("_claim_names")
    if claims.get("hasgroups") or (isinstance(elsewhere, dict) and cfg.role_claim in elsewhere):
        return None
    said = claims.get(cfg.role_claim)
    rows = said if isinstance(said, list) else [said] if said else []
    return [str(x) for x in rows if isinstance(x, str | int)]


def kept(gw: m.Application, groups: list[str]) -> list[str]:
    """The groups worth remembering.

    Returns:
        Those a profile of the gateway names.
    """
    named = profiles.named(gw.gateway)
    return [g[:300] for g in dict.fromkeys(groups) if profiles.known(g) in named][:MAX_GROUPS]


def said(groups: list[str], source: str) -> dict[str, Any]:
    """What is kept of a person's groups (``ApiKey.directory``).

    Returns:
        The groups, who said them and when.
    """
    return {"groups": groups, "from": source, "at": utcnow().isoformat()}


async def signed_in(
    svc: Any, cfg: SsoConfig, claims: dict[str, Any], key: m.ApiKey, gw: m.Application
) -> None:
    """Remember the groups of somebody who just signed in with their work account.

    Not for a person whose groups the directory provisions: it says them, also between sign-ins.
    """
    if key.directory_id is not None and await svc.store.directory.has_groups():
        return
    groups = of_claims(cfg, claims)
    if groups is None:
        log.warning("directory_groups_not_listed", extra={"gateway": gw.slug})
        return
    mine = kept(gw, groups)
    if mine != list((key.directory or {}).get("groups") or []):
        await remember(svc, key.id, mine, "sign_in")


async def remember(svc: Any, key_id: str, groups: list[str], source: str) -> None:
    """Keep a person's groups, on every instance at once.

    Args:
        svc: Services.
        key_id: Their gateway key.
        groups: The groups (``kept``).
        source: Who said them: ``sign_in``, or ``scim`` (``evokai.identity.provisioning``).
    """
    await svc.store.applications.place_key(key_id, said(groups, source))
    await svc.auth.forget_cached_keys()
