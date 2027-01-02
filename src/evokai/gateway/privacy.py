"""Data protection for a gateway's people: what a gateway keeps about a person, exported or erased.

A gateway person is not an application subject: they are known by their gateway key (its label,
their name or e-mail, and their work e-mail) and, through the gateway proxy, by the company
account the providers' answers named. What a gateway keeps about them:

- **their keys** on the gateway (label, e-mail, dates; never the secret);
- **request rows** (``evokai_gateway_requests``): their key, or, for a request the proxy let
  through unidentified on the default gateway, the person ``unidentified <e-mail>``; never content;
- **the AI apps they connected** to the company's data (``evokai_data_connections``) and the calls
  that wait, or waited, for a confirmation (``evokai_data_requests``: who, which tool, how it
  ended; their arguments are encrypted and gone once decided, or after 15 minutes);
- **security events** of the gateway, which name the person by the key's label (or the account's
  e-mail when unidentified);
- **proxy identity bindings** (``evokai_gateway_proxy_identities``): a digest of a credential with
  the account's e-mail, account and organisation ids. They belong to the deployment, not to one
  gateway, so a gateway's operators reach those of their own people's e-mails; a deployment owner
  reaches those of any e-mail.

**Export** returns all of it. **Erase** revokes the person's keys on the gateway and blanks their
label and e-mail, deletes their connected apps and waiting calls, replaces the person on their
request rows with a random ``erased:`` pseudonym (tokens, models and outcomes stay for the gateway's
totals), takes the person out of its security events and deletes their identity bindings (the proxy
forgets its cached copy within minutes).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import sqlalchemy as sa

from evokai.core.security import GATEWAY_KIND
from evokai.core.util import new_id, utcnow
from evokai.db import models as m

UNIDENTIFIED = "unidentified "
"""How a request let through unidentified names its person (``proxy.service``)."""
ERASED_LABEL = "erased"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _is_email(value: str) -> bool:
    local, at, domain = value.partition("@")
    return bool(at and local and "." in domain and " " not in value)


@dataclass
class Person:
    """Everything that identifies one person on one gateway."""

    keys: list[m.ApiKey] = field(default_factory=list)
    emails: set[str] = field(default_factory=set)
    """E-mails whose proxy identity bindings the caller may reach."""
    labels: set[str] = field(default_factory=set)
    """How the gateway's security events name the person."""
    unidentified: set[str] = field(default_factory=set)
    """How request rows let through unidentified name the person."""
    totals: set[str] = field(default_factory=set)
    """How the amounts of their calls of shared tools name them (``Identities.of_person``)."""
    bound: dict[str, datetime | None] = field(default_factory=dict)
    """The addresses whose proxy bindings are reached, each from when (None: always)."""
    whole: bool = False
    """Also what other gateways and applications keep of their address (a deployment owner)."""

    @property
    def key_ids(self) -> list[str]:
        """The ids of their keys."""
        return [k.id for k in self.keys]

    @property
    def found(self) -> bool:
        """Whether anything identifies the person."""
        return bool(self.keys or self.emails or self.labels)


async def find(
    db: Any, gateway_id: str, *, key_id: str | None, email: str | None, deployment: bool
) -> Person:
    """The person a request names, by their key or their e-mail.

    Args:
        db: The database.
        gateway_id: The gateway.
        key_id: One of their keys on the gateway, revoked or not.
        email: Their work e-mail (their keys on the gateway with that e-mail, or that label).
        deployment: The caller is a deployment owner. Only they reach what is kept for an address
            by the whole deployment: whoever runs one gateway writes the addresses of its keys,
            so an address there proves nothing about whose it is.

    Returns:
        The person (``found`` False when nothing matches, or a key and an e-mail given together
        are not the same person's).
    """
    email = (email or "").strip().lower() or None
    k = m.ApiKey
    conds = []
    if key_id:
        conds.append(k.id == key_id)
    if email:
        conds += [sa.func.lower(k.email) == email, sa.func.lower(k.label) == email]
    keys: list[m.ApiKey] = []
    if conds:
        async with db.session() as s:
            keys = list(
                (
                    await s.execute(
                        sa
                        .select(k)
                        .where(k.application_id == gateway_id, k.kind == GATEWAY_KIND)
                        .where(sa.or_(*conds))
                        .order_by(k.created_at)
                    )
                )
                .scalars()
                .all()
            )
    if key_id and email and not deployment:
        named = next((x for x in keys if x.id == key_id), None)
        if named is None or email not in {(named.email or "").lower(), named.label.strip().lower()}:
            return Person()
    p = Person(keys=keys, whole=deployment)
    for key in keys:
        if key.label:
            p.labels.add(key.label)
        for value in (key.email, key.label):
            if value and _is_email(value.lower()):
                p.emails.add(value.lower())
    if email and deployment:
        p.emails.add(email)
    p.bound = dict.fromkeys(p.emails) if deployment else await _bound(db, gateway_id, keys)
    if email:
        # An account the proxy let through, or refused, unidentified on this gateway.
        p.labels.add(email)
    p.unidentified = {f"{UNIDENTIFIED}{e}"[:120] for e in {*p.emails, *([email] if email else [])}}
    p.labels |= {x[:200] for x in p.unidentified}
    return p


async def _bound(db: Any, gateway_id: str, keys: list[m.ApiKey]) -> dict[str, datetime | None]:
    """The addresses of a gateway's own people whose proxy bindings belong with them.

    Returns:
        Each address no other gateway has a live key for, and when it came here.
    """
    k, out = m.ApiKey, {}
    for key in keys:
        address = (key.email or key.label).strip().lower()
        if not _is_email(address):
            continue
        q = sa.select(k.id).where(
            k.kind == GATEWAY_KIND,
            k.application_id != gateway_id,
            k.revoked_at.is_(None),
            sa.or_(
                k.email == address,
                sa.and_(k.email.is_(None), sa.func.lower(sa.func.trim(k.label)) == address),
            ),
        )
        async with db.session() as s:
            if (await s.execute(q.limit(1))).first() is None:
                out[address] = min(key.created_at, out.get(address) or key.created_at)
    return out


def _requests(gateway_id: str, p: Person) -> Any:
    r = m.GatewayRequest
    who = []
    if p.key_ids:
        who.append(r.key_id.in_(p.key_ids))
    if p.unidentified:
        who.append(r.person.in_(sorted(p.unidentified)))
    return sa.and_(r.application_id == gateway_id, sa.or_(*who) if who else sa.false())


def _events(gateway_id: str, p: Person) -> Any:
    e = m.SecurityEvent
    return sa.and_(
        e.application_id == gateway_id,
        e.subject.in_(sorted(p.labels)) if p.labels else sa.false(),
    )


def _identities(p: Person) -> Any:
    i = m.ProxyIdentity
    return sa.or_(
        sa.false(),
        *(
            i.email == email if since is None else sa.and_(i.email == email, i.last_seen >= since)
            for email, since in sorted(p.bound.items())
        ),
    )


def _mine(table: Any, gateway_id: str, p: Person) -> Any:
    return sa.and_(table.application_id == gateway_id, table.key_id.in_(p.key_ids))


async def export_person(db: Any, gateway: m.Application, p: Person) -> dict[str, Any]:
    """Everything the gateway keeps about the person.

    Returns:
        gateway, people (their keys, never the secret), requests, securityEvents, computers
        (with Evokai Desktop), mcpServers (of their AI tools), computerKeys (of those
        joined by signing in, never the secret),
        companyDirectory (what the company's directory says of them; only for a deployment owner,
        as the totals other gateways count for the same address),
        dataConnections, dataRequests, limitedCalls, proxyIdentities (never the credential's
        digest).
    """
    async with db.session() as s:
        r, e, i = m.GatewayRequest, m.SecurityEvent, m.ProxyIdentity
        requests = (
            (await s.execute(sa.select(r).where(_requests(gateway.id, p)).order_by(r.created_at)))
            .scalars()
            .all()
        )
        events = (
            (await s.execute(sa.select(e).where(_events(gateway.id, p)).order_by(e.created_at)))
            .scalars()
            .all()
        )
        identities = (
            (await s.execute(sa.select(i).where(_identities(p)).order_by(i.first_seen)))
            .scalars()
            .all()
        )
        c = m.DesktopComputer
        q = sa.select(c).where(c.key_id.in_(p.key_ids)).order_by(c.created_at)
        computers = (await s.execute(q)).scalars().all() if p.key_ids else []
        g = m.DesktopLogin
        q = sa.select(g).where(g.key_id.in_(p.key_ids)).order_by(g.created_at)
        logins = (await s.execute(q)).scalars().all() if p.key_ids else []
        n, w = m.DataConnection, m.DataRequest
        q = sa.select(n).where(_mine(n, gateway.id, p)).order_by(n.created_at)
        connections = (await s.execute(q)).scalars().all()
        q = sa.select(w).where(_mine(w, gateway.id, p)).order_by(w.created_at)
        waiting = (await s.execute(q)).scalars().all()
        a = m.CallAmount
        q = sa.select(a).where(a.subject.in_(sorted(p.totals))).order_by(a.at)
        moved = (await s.execute(q)).scalars().all()
        v = m.DesktopMcpServer
        q = sa.select(v).where(_mine(v, gateway.id, p)).order_by(v.first_seen)
        servers = (await s.execute(q)).scalars().all()
        u, dg, dm = m.DirectoryUser, m.DirectoryGroup, m.DirectoryMember
        ids = [k.directory_id for k in p.keys if k.directory_id] if p.whole else []
        theirs = (await s.execute(sa.select(u).where(u.id.in_(ids)))).scalars().all()
        q = sa.select(dm.user_id, dg.name).join(dg, dg.id == dm.group_id).where(dm.user_id.in_(ids))
        in_groups = (await s.execute(q.order_by(dg.name))).all()
    return {
        "gateway": gateway.slug,
        "people": [
            {
                "id": k.id,
                "label": k.label,
                "email": k.email,
                "prefix": f"evk_gw_{k.prefix}",
                "createdAt": _iso(k.created_at),
                "lastUsedAt": _iso(k.last_used_at),
                "revokedAt": _iso(k.revoked_at),
                "rules": k.rules or {},
                "directory": k.directory or {},
            }
            for k in p.keys
        ],
        "companyDirectory": [
            {
                "externalId": x.external_id,
                **(x.profile or {}),
                "active": x.active,
                "groups": [name for user_id, name in in_groups if user_id == x.id],
                "createdAt": _iso(x.created_at),
                "updatedAt": _iso(x.updated_at),
            }
            for x in theirs
        ],
        "requests": [
            {
                "at": _iso(x.created_at),
                "person": x.person,
                "provider": x.provider,
                "model": x.model,
                "surface": x.surface,
                "outcome": x.outcome,
                "control": x.control,
                "status": x.status,
                "inputTokens": x.input_tokens,
                "outputTokens": x.output_tokens,
                "cacheReadTokens": x.cache_read_tokens,
                "cacheWriteTokens": x.cache_write_tokens,
                "requestBytes": x.request_bytes,
                "responseBytes": x.response_bytes,
                "firstByteMs": x.first_byte_ms,
                "durationMs": x.duration_ms,
            }
            for x in requests
        ],
        "securityEvents": [
            {
                "at": _iso(x.created_at),
                "control": x.control,
                "rule": x.rule,
                "action": x.action,
                "mode": x.mode,
                "severity": x.severity,
                "direction": x.direction,
                "details": x.details or {},
            }
            for x in events
        ],
        "computers": [
            {
                "version": x.version,
                "system": x.system,
                "state": x.state or {},
                "joinedAt": _iso(x.created_at),
                "lastSeen": _iso(x.seen_at),
            }
            for x in computers
        ],
        "mcpServers": [
            {
                "tool": x.tool,
                "name": x.name,
                "kind": x.kind,
                "target": x.target,
                "state": x.state,
                "firstSeen": _iso(x.first_seen),
                "lastSeen": _iso(x.last_seen),
            }
            for x in servers
        ],
        "computerKeys": [
            {"prefix": f"evk_pc_{x.prefix}", "createdAt": _iso(x.created_at)} for x in logins
        ],
        "dataConnections": [
            {
                "app": x.name,
                "goesBackTo": x.host,
                "connectedAt": _iso(x.created_at),
                "lastUsedAt": _iso(x.used_at),
            }
            for x in connections
        ],
        "dataRequests": [
            {
                "at": _iso(x.created_at),
                "app": x.app,
                "server": x.server,
                "tool": x.tool,
                "confirm": x.confirm,
                "state": x.state,
                "decidedAt": _iso(x.decided_at),
            }
            for x in waiting
        ],
        "limitedCalls": [
            {
                "tool": x.tool,
                "argument": x.argument,
                "value": x.amount,
                "currency": x.currency or None,
                "at": _iso(x.at),
            }
            for x in moved
        ],
        "proxyIdentities": [
            {
                "provider": x.provider,
                "email": x.email,
                "accountId": x.account_id,
                "orgId": x.org_id,
                "firstSeen": _iso(x.first_seen),
                "lastSeen": _iso(x.last_seen),
                "expiresAt": _iso(x.expires_at),
            }
            for x in identities
        ],
    }


async def erase_person(db: Any, gateway: m.Application, p: Person) -> dict[str, int]:
    """Erase the person from the gateway (idempotent).

    Returns:
        How many rows of each kind were revoked, de-identified or deleted: people, requests,
        securityEvents, proxyIdentities.
    """
    pseudonym = f"erased:{new_id()[:8]}"
    async with db.session() as s:
        r, e, i, k, c, g, n, t, w, v, a = (
            m.GatewayRequest,
            m.SecurityEvent,
            m.ProxyIdentity,
            m.ApiKey,
            m.DesktopComputer,
            m.DesktopLogin,
            m.DataConnection,
            m.DataToken,
            m.DataRequest,
            m.DesktopMcpServer,
            m.CallAmount,
        )
        people = 0
        if p.key_ids:
            mine = sa.and_(k.application_id == gateway.id, k.id.in_(p.key_ids))
            await s.execute(
                sa.update(k).where(mine, k.revoked_at.is_(None)).values(revoked_at=utcnow())
            )
            res = await s.execute(
                sa
                .update(k)
                .where(mine)
                .values(label=ERASED_LABEL, email=None, directory=None, directory_id=None)
            )
            people = int(getattr(res, "rowcount", 0) or 0)
            await s.execute(sa.delete(c).where(c.key_id.in_(p.key_ids)))
            await s.execute(sa.delete(g).where(g.key_id.in_(p.key_ids)))
            await s.execute(sa.delete(v).where(_mine(v, gateway.id, p)))
            ids = sa.select(n.id).where(_mine(n, gateway.id, p))
            await s.execute(sa.delete(t).where(t.connection_id.in_(ids)))
            await s.execute(sa.delete(n).where(_mine(n, gateway.id, p)))
            await s.execute(sa.delete(w).where(_mine(w, gateway.id, p)))
        # What their calls of shared tools moved, kept for the applications' own limits.
        await s.execute(sa.delete(a).where(a.subject.in_(sorted(p.totals))))
        res = await s.execute(
            sa
            .update(r)
            .where(_requests(gateway.id, p))
            .values(person=pseudonym, key_id=None)
            .execution_options(synchronize_session=False)
        )
        requests = int(getattr(res, "rowcount", 0) or 0)
        res = await s.execute(
            sa
            .update(e)
            .where(_events(gateway.id, p))
            .values(subject=None)
            .execution_options(synchronize_session=False)
        )
        events = int(getattr(res, "rowcount", 0) or 0)
        res = await s.execute(
            sa.delete(i).where(_identities(p)).execution_options(synchronize_session=False)
        )
        identities = int(getattr(res, "rowcount", 0) or 0)
    return {
        "people": people,
        "requests": requests,
        "securityEvents": events,
        "proxyIdentities": identities,
    }
