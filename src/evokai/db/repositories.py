"""Query layer: one repository per entity.

Every query on conversation data is scoped by application and subject; ids alone are never trusted.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
import sqlalchemy.orm
from sqlalchemy.exc import IntegrityError

from evokai import environments
from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.db.engine import Database
from evokai.db.kinds import APPLICATION, GATEWAY, applications_only, gateways_only
from evokai.inheritance import column_of

log = logging.getLogger("evokai.db")

DEFAULT_TITLE = "Conversation"
"""Title of a conversation until its first message names it."""


@dataclass(frozen=True)
class Who:
    """The owner of conversation data: an application and its opaque subject."""

    application_id: str
    subject: str


def _rowcount(result: object) -> int:
    """Rows touched by an UPDATE or DELETE.

    Returns:
        The count (0 when the driver does not report it).
    """
    return int(getattr(result, "rowcount", 0) or 0)


def tags_key(tags: list[str]) -> str:
    """Encode tags for LIKE matching.

    Args:
        tags: Tags of a session.

    Returns:
        ",a,b," (sorted, deduplicated) or "" when there are none.
    """
    clean = sorted({t.strip().replace(",", " ") for t in tags if t and t.strip()})
    return f",{','.join(clean)}," if clean else ""


def _tags(key: str | None) -> list[str]:
    """Decode tags stored by ``tags_key``.

    Returns:
        The tags.
    """
    return [t for t in (key or "").split(",") if t]


@dataclass
class _Repo:
    db: Database


POLICY_FIELDS = frozenset({"security", "data_protection", "settings"})
"""The application fields that make up its policy (each save of them is a new version)."""


def policy_content(security: Any, data_protection: Any, settings: Any = None) -> dict[str, Any]:
    """A policy's content as a version keeps it.

    Returns:
        ``{"security": ..., "data_protection": ...}`` (None for what is not set), and
        ``settings`` when the policy has any.
    """
    out = {"security": security or None, "data_protection": data_protection or None}
    return {**out, "settings": settings} if settings else out


async def _add_version(
    s: Any, owner_id: str, content: dict[str, Any], by: str, note: str | None
) -> m.PolicyVersion | None:
    """Write a new version of a policy in a session, unless the content is the latest's.

    Returns:
        The new version, or None when nothing changed.
    """
    q = (
        sa
        .select(m.PolicyVersion)
        .where(m.PolicyVersion.owner_id == owner_id)
        .order_by(m.PolicyVersion.number.desc())
        .limit(1)
    )
    latest = (await s.execute(q)).scalar_one_or_none()
    if latest is not None and latest.content == content:
        return None
    row = m.PolicyVersion(
        id=new_id(),
        owner_id=owner_id,
        number=(latest.number if latest else 0) + 1,
        content=content,
        created_at=utcnow(),
        created_by=by[:200],
        note=note[:500] if note else None,
    )
    s.add(row)
    await s.flush()
    return row


class ApplicationRepository(_Repo):
    """Applications and their keys."""

    async def all(self, kind: str | None = APPLICATION) -> list[m.Application]:
        """Every application (operator view), never a gateway unless asked.

        Rows of a module that is off are left out (``evokai.db.kinds``).

        Args:
            kind: ``agents`` (the default: applications only), ``gateway``, or None for both
                (only the core places that must see both: ``tests/test_modules_separation.py``).

        Returns:
            Applications by name.
        """
        async with self.db.session() as s:
            q = sa.select(m.Application).order_by(m.Application.name)
            if kind == GATEWAY:
                q = gateways_only(q)
            elif kind is not None:
                q = applications_only(q)
            return list((await s.execute(q)).scalars().all())

    async def by_slug(self, slug: str, kind: str | None = APPLICATION) -> m.Application | None:
        """Find an application by slug (a gateway only when asked: slugs are shared).

        Args:
            slug: The slug.
            kind: ``agents`` (the default), ``gateway``, or None for either (core places only).

        Returns:
            The application or None.
        """
        async with self.db.session() as s:
            q = sa.select(m.Application).where(m.Application.slug == slug)
            if kind == GATEWAY:
                q = gateways_only(q)
            elif kind is not None:
                q = applications_only(q)
            return (await s.execute(q)).scalar_one_or_none()

    async def one(self, ref: str, kind: str) -> m.Application | None:
        """A row of one kind by id or slug.

        Args:
            ref: The id or the slug.
            kind: ``agents`` or ``gateway``.

        Returns:
            The row, or None (unknown, of the other kind, or of a module that is off).
        """
        async with self.db.session() as s:
            q = sa.select(m.Application).where(
                sa.or_(m.Application.id == ref, m.Application.slug == ref)
            )
            q = gateways_only(q) if kind == GATEWAY else applications_only(q)
            rows = list((await s.execute(q)).scalars().all())
            return next((r for r in rows if r.id == ref), rows[0] if rows else None)

    async def get(self, application_id: str) -> m.Application | None:
        """Find an application by id.

        Returns:
            The application or None.
        """
        async with self.db.read() as s:
            return await s.get(m.Application, application_id)

    async def create(
        self, slug: str, name: str, *, by: str = "evokai", **fields: Any
    ) -> m.Application:
        """Create an application, with version 1 of its policy.

        Returns:
            The new application.
        """
        async with self.db.session() as s:
            app = m.Application(id=new_id(), slug=slug, name=name, **fields)
            s.add(app)
            content = policy_content(
                fields.get("security"), fields.get("data_protection"), fields.get("settings")
            )
            await _add_version(s, app.id, content, by, None)
            return app

    async def update(
        self, application_id: str, *, by: str = "evokai", note: str | None = None, **fields: Any
    ) -> m.PolicyVersion | None:
        """Change an application's settings (caps, origins, models).

        A change of its policy (``security``, ``data_protection``, ``settings``) that makes it
        differ from its latest version writes a new version, in the same transaction, whatever
        the path.

        Args:
            application_id: The application.
            by: Who changes it (the audit log's actor), for the policy version.
            note: The policy version's note.
            fields: The columns to set.

        Returns:
            The new policy version, or None when the policy did not change.
        """
        async with self.db.session() as s:
            q = sa.update(m.Application).where(m.Application.id == application_id)
            await s.execute(q.values(**fields))
            if not POLICY_FIELDS & set(fields):
                return None
            row = (
                await s.execute(
                    sa.select(
                        m.Application.security,
                        m.Application.data_protection,
                        m.Application.settings,
                    ).where(m.Application.id == application_id)
                )
            ).one_or_none()
            if row is None:
                return None
            return await _add_version(s, application_id, policy_content(*row), by, note)

    async def add_key(
        self,
        application_id: str,
        kind: str,
        prefix: str,
        secret_hash: str,
        label: str = "",
        email: str | None = None,
        description: str = "",
        author: str | None = None,
    ) -> str:
        """Store a key's hash (``author``: ``evokai.identity.made_keys.author_of``).

        Returns:
            The key id.
        """
        async with self.db.session() as s:
            key = m.ApiKey(
                id=new_id(),
                application_id=application_id,
                kind=kind,
                prefix=prefix,
                secret_hash=secret_hash,
                label=label,
                email=email,
                description=description,
                author=author,
            )
            s.add(key)
            return key.id

    async def gateway_keys_by_email(self, email: str) -> list[m.ApiKey]:
        """The live gateway keys of an e-mail (their ``email`` field, else a label that is it).

        Returns:
            The rows (one, unless labels repeat an e-mail no key has in its own field).
        """
        email = email.strip().lower()
        k = m.ApiKey
        async with self.db.session() as s:
            q = sa.select(k).where(k.kind == "gateway", k.revoked_at.is_(None), k.email == email)
            rows = list((await s.execute(q)).scalars().all())
            if rows:
                return rows
            q = sa.select(k).where(
                k.kind == "gateway",
                k.revoked_at.is_(None),
                k.email.is_(None),
                sa.func.lower(k.label) == email,
            )
            return list((await s.execute(q)).scalars().all())

    async def gateway_keys_at(
        self, email: str, *, gateway_id: str | None = None, live: bool = True
    ) -> list[m.ApiKey]:
        """Every gateway key known by an address: its e-mail, or its label when it has none.

        Args:
            email: The address.
            gateway_id: Only the keys of this gateway.
            live: Leave the revoked ones out.

        Returns:
            The rows, the oldest first.
        """
        email = email.strip().lower()
        k = m.ApiKey
        labelled = sa.and_(
            sa.or_(k.email.is_(None), k.email == ""), sa.func.lower(sa.func.trim(k.label)) == email
        )
        q = sa.select(k).where(k.kind == "gateway", sa.or_(k.email == email, labelled))
        if gateway_id is not None:
            q = q.where(k.application_id == gateway_id)
        if live:
            q = q.where(k.revoked_at.is_(None))
        async with self.db.session() as s:
            return list((await s.execute(q.order_by(k.created_at, k.id))).scalars().all())

    async def key_by_prefix(self, prefix: str) -> m.ApiKey | None:
        """Find a live key by its public prefix.

        Returns:
            The key row, or None if unknown or revoked.
        """
        async with self.db.session() as s:
            q = sa.select(m.ApiKey).where(m.ApiKey.prefix == prefix, m.ApiKey.revoked_at.is_(None))
            return (await s.execute(q)).scalar_one_or_none()

    async def touch_key(self, key_id: str) -> None:
        """Record a key's last use."""
        async with self.db.session() as s:
            q = sa.update(m.ApiKey).where(m.ApiKey.id == key_id)
            await s.execute(q.values(last_used_at=utcnow()))

    async def keys(self, application_id: str) -> list[m.ApiKey]:
        """List an application's keys (hashes never leave the service).

        Returns:
            Key rows, newest first.
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.ApiKey)
                .where(m.ApiKey.application_id == application_id)
                .order_by(m.ApiKey.created_at.desc())
            )
            return list((await s.execute(q)).scalars().all())

    async def key(self, key_id: str) -> m.ApiKey | None:
        """A key by id, revoked or not.

        Returns:
            The key row or None.
        """
        async with self.db.read() as s:
            return await s.get(m.ApiKey, key_id)

    async def update_key(self, key_id: str, *, label: str, email: str | None) -> None:
        """Change a key's label and e-mail (a gateway person's)."""
        async with self.db.session() as s:
            await s.execute(
                sa.update(m.ApiKey).where(m.ApiKey.id == key_id).values(label=label, email=email)
            )

    async def rule_key(self, key_id: str, rules: dict[str, Any] | None) -> None:
        """Change what holds for one gateway person (``evokai.gateway.rules``)."""
        async with self.db.session() as s:
            await s.execute(sa.update(m.ApiKey).where(m.ApiKey.id == key_id).values(rules=rules))

    async def place_key(self, key_id: str, directory: dict[str, Any] | None) -> None:
        """Keep what the directory says of a gateway person (``evokai.identity.directory``)."""
        k = m.ApiKey
        async with self.db.session() as s:
            await s.execute(sa.update(k).where(k.id == key_id).values(directory=directory))

    async def describe_key(self, key_id: str, description: str) -> None:
        """Change a key's description."""
        async with self.db.session() as s:
            await s.execute(
                sa.update(m.ApiKey).where(m.ApiKey.id == key_id).values(description=description)
            )

    async def revoke_key(self, application_id: str, key_id: str) -> bool:
        """Revoke a key.

        Returns:
            Whether a live key was revoked.
        """
        async with self.db.session() as s:
            q = sa.update(m.ApiKey).where(
                m.ApiKey.id == key_id,
                m.ApiKey.application_id == application_id,
                m.ApiKey.revoked_at.is_(None),
            )
            return (_rowcount(await s.execute(q.values(revoked_at=utcnow())))) > 0


class AgentRepository(_Repo):
    """Versioned agent definitions of an application."""

    async def put(
        self,
        application_id: str,
        name: str,
        version: str,
        definition: dict,
        created_by: str | None = None,
        *,
        activate: bool = True,
        state: str = "pending",
    ) -> bool:
        """Store a definition version and make it the active one (no-op if unchanged).

        An older version saved again becomes the active one (a restore). With ``activate=False``
        the active version stays, and a new one is stored in ``state``: ``pending`` (the red team
        gate publishes it later) or ``draft`` (kept aside to be tried: it never passed the gate).

        Returns:
            Whether a new version was stored.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            same = (a.application_id == application_id, a.name == name)
            exists = await s.execute(sa.select(a.id).where(*same, a.version == version))
            if activate:
                await environments.moved(s, application_id, name, version, created_by)
            if exists.scalar_one_or_none():
                if activate:
                    await s.execute(sa.update(a).where(*same).values(active=a.version == version))
                    await s.execute(
                        sa.update(a).where(*same, a.version == version).values(publish_state=None)
                    )
                elif state == "pending":
                    await s.execute(
                        sa
                        .update(a)
                        .where(*same, a.version == version, a.publish_state == "draft")
                        .values(publish_state=state)
                    )
                return False
            if activate:
                await s.execute(sa.update(a).where(*same).values(active=False))
            # Every version of an agent shares its stable id and its description.
            known = (
                await s.execute(
                    sa.select(a.agent_id, a.description).where(*same).order_by(a.created_at.desc())
                )
            ).first()
            s.add(
                a(
                    id=new_id(),
                    application_id=application_id,
                    agent_id=(known[0] if known and known[0] else new_id()),
                    description=(known[1] if known else "") or "",
                    name=name,
                    version=version,
                    definition=definition,
                    created_by=created_by,
                    active=activate,
                    publish_state=None if activate else state,
                )
            )
            return True

    async def name_of(self, application_id: str, ref: str) -> str | None:
        """The current name of an agent given its name or its stable id.

        Returns:
            The name, or None when no version has that name or id.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            mine = a.application_id == application_id
            for column in (a.name, a.agent_id):
                q = sa.select(a.name).where(mine, column == ref).limit(1)
                found = (await s.execute(q)).scalar_one_or_none()
                if found:
                    return found
            return None

    async def set_description(self, application_id: str, name: str, description: str) -> bool:
        """Set the description of an agent (on every version: it is not part of a version).

        Returns:
            Whether the agent exists.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            q = sa.update(a).where(a.application_id == application_id, a.name == name)
            return _rowcount(await s.execute(q.values(description=description))) > 0

    async def publish(
        self, application_id: str, name: str, version: str, by: str | None = None
    ) -> bool:
        """Make a stored version the active one (a version the red team gate let through).

        Returns:
            Whether the version exists.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            same = (a.application_id == application_id, a.name == name)
            exists = await s.execute(sa.select(a.id).where(*same, a.version == version))
            if exists.scalar_one_or_none() is None:
                return False
            await environments.moved(s, application_id, name, version, by)
            await s.execute(sa.update(a).where(*same).values(active=a.version == version))
            await s.execute(
                sa.update(a).where(*same, a.version == version).values(publish_state=None)
            )
            return True

    async def set_publish_state(
        self, application_id: str, name: str, version: str, state: str | None
    ) -> None:
        """Mark a version ``pending``, ``blocked`` or published as usual (None)."""
        async with self.db.session() as s:
            a = m.AgentRecord
            await s.execute(
                sa
                .update(a)
                .where(a.application_id == application_id, a.name == name, a.version == version)
                .values(publish_state=state)
            )

    async def active(self, application_id: str, name: str) -> m.AgentRecord | None:
        """The active version of an agent.

        Returns:
            The record or None.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            q = sa.select(a).where(a.application_id == application_id, a.name == name, a.active)
            return (await s.execute(q)).scalar_one_or_none()

    async def version(self, application_id: str, name: str, version: str) -> m.AgentRecord | None:
        """A specific version (for conversations pinned to it).

        Returns:
            The record or None.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            q = sa.select(a).where(
                a.application_id == application_id, a.name == name, a.version == version
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def active_all(self, application_id: str) -> list[m.AgentRecord]:
        """Active agents of an application.

        Returns:
            Records.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            q = sa.select(a).where(a.application_id == application_id, a.active).order_by(a.name)
            return list((await s.execute(q)).scalars().all())

    async def versions(self, application_id: str, name: str) -> list[m.AgentRecord]:
        """Every version of an agent, newest first.

        Returns:
            Records.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            q = (
                sa
                .select(a)
                .where(a.application_id == application_id, a.name == name)
                .order_by(a.created_at.desc())
            )
            return list((await s.execute(q)).scalars().all())

    async def history(self, application_id: str, limit: int = 30) -> list[m.AgentRecord]:
        """The latest versions saved across the application's agents, newest first.

        Returns:
            Records.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            q = (
                sa
                .select(a)
                .where(a.application_id == application_id)
                .order_by(a.created_at.desc())
                .limit(limit)
            )
            return list((await s.execute(q)).scalars().all())

    async def deactivate(self, application_id: str, name: str) -> bool:
        """Retire an agent (its versions stay for pinned conversations).

        Returns:
            Whether an active agent was retired.
        """
        async with self.db.session() as s:
            a = m.AgentRecord
            q = sa.update(a).where(a.application_id == application_id, a.name == name, a.active)
            retired = _rowcount(await s.execute(q.values(active=False))) > 0
            if retired:
                e = m.AgentEnvironment
                await s.execute(
                    sa.delete(e).where(e.application_id == application_id, e.agent_name == name)
                )
            return retired

    async def environment(
        self, application_id: str, name: str, environment: environments.Environment
    ) -> m.AgentEnvironment | None:
        """Where an environment of an agent points to.

        Returns:
            The row, or None.
        """
        async with self.db.read() as s:
            return await environments.get(s, application_id, name, environment)

    async def in_test(self, application_id: str, ref: str) -> m.AgentRecord | None:
        """The version an agent's ``test`` environment points to.

        Args:
            application_id: Owner application.
            ref: The agent's name, or its stable id.

        Returns:
            The version's row, or None when test has none (or the agent is retired).
        """
        a, e, live = m.AgentRecord, m.AgentEnvironment, sqlalchemy.orm.aliased(m.AgentRecord)
        q = (
            sa
            .select(a)
            .join(
                e,
                sa.and_(
                    e.application_id == a.application_id,
                    e.agent_name == a.name,
                    e.version == a.version,
                ),
            )
            .join(
                live,
                sa.and_(live.application_id == a.application_id, live.name == a.name, live.active),
            )
            .where(
                a.application_id == application_id,
                e.environment == environments.TEST,
                sa.or_(a.name == ref, a.agent_id == ref),
            )
            .limit(1)
        )
        async with self.db.read() as s:
            return (await s.execute(q)).scalars().first()

    async def set_test(
        self, application_id: str, name: str, version: str | None, by: str | None
    ) -> None:
        """Point an agent's ``test`` environment to a stored version, or empty it (None)."""
        async with self.db.session() as s:
            if version is not None:
                await environments.put(s, application_id, name, environments.TEST, version, by)
                return
            e = m.AgentEnvironment
            await s.execute(
                sa.delete(e).where(
                    e.application_id == application_id,
                    e.agent_name == name,
                    e.environment == environments.TEST,
                )
            )


class McpServerRepository(_Repo):
    """MCP servers registered by an application."""

    async def put(self, application_id: str, name: str, **fields: Any) -> None:
        """Create or replace a server by name (what was last seen of it is kept)."""
        async with self.db.session() as s:
            r = m.McpServerRecord
            same = (r.application_id == application_id, r.name == name)
            row = (await s.execute(sa.select(r.id).where(*same))).scalar_one_or_none()
            if row is None:
                s.add(r(id=new_id(), application_id=application_id, name=name, **fields))
            else:
                await s.execute(sa.update(r).where(r.id == row).values(**fields))

    async def describe(self, server_id: str, description: str) -> None:
        """Change a server's description."""
        async with self.db.session() as s:
            r = m.McpServerRecord
            await s.execute(sa.update(r).where(r.id == server_id).values(description=description))

    async def seen(
        self,
        server_id: str,
        *,
        status: str,
        latency_ms: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        error: str | None = None,
    ) -> None:
        """Record a listing or a test of a server: its status, latency and tools."""
        values: dict[str, Any] = {
            "status": status,
            "latency_ms": latency_ms,
            "checked_at": utcnow(),
            "last_error": (error or "")[:300] or None,
        }
        if tools is not None:
            values["tools"] = tools
        async with self.db.session() as s:
            r = m.McpServerRecord
            await s.execute(sa.update(r).where(r.id == server_id).values(**values))

    async def all(self, application_id: str) -> list[m.McpServerRecord]:
        """Servers of an application.

        Returns:
            Records ordered by name.
        """
        async with self.db.read() as s:
            r = m.McpServerRecord
            q = sa.select(r).where(r.application_id == application_id).order_by(r.name)
            return list((await s.execute(q)).scalars().all())

    async def delete(self, application_id: str, name: str) -> bool:
        """Remove a server.

        Returns:
            Whether it existed.
        """
        async with self.db.session() as s:
            r, v = m.McpServerRecord, m.McpToolVersion
            same = (r.application_id == application_id, r.name == name)
            ids = sa.select(r.id).where(*same).scalar_subquery()
            await s.execute(
                sa
                .delete(v)
                .where(v.server_id.in_(ids))
                .execution_options(synchronize_session=False)
            )
            return (_rowcount(await s.execute(sa.delete(r).where(*same)))) > 0


class McpToolRepository(_Repo):
    """The versions of the MCP servers' tools and which are approved (``evokai.mcp.changes``)."""

    MAX_WAITING = 5
    """Versions of one tool that wait at the same time: the oldest gives way."""
    MAX_VERSIONS = 2_000
    """Versions kept of one server's tools: past it a new one waits without being written."""

    async def states(self, server_id: str) -> dict[tuple[str, str], str]:
        """The state of every known version.

        Returns:
            (tool, fingerprint) to ``approved``, ``waiting`` or ``replaced``.
        """
        v = m.McpToolVersion
        async with self.db.read() as s:
            rows = await s.execute(
                sa.select(v.tool, v.fingerprint, v.state).where(v.server_id == server_id)
            )
            return {(t, f): state for t, f, state in rows}

    async def note(
        self,
        application_id: str,
        server_id: str,
        rows: list[dict[str, Any]],
        *,
        first_ok: bool,
    ) -> tuple[list[dict[str, Any]], dict[tuple[str, str], str]]:
        """Write down versions never seen, or seen again after another took their place.

        Args:
            application_id: The application.
            server_id: The server.
            rows: tool, fingerprint, definition and findings of each.
            first_ok: When nothing is known of the server yet, what it lists is its approved
                version (but for a tool with findings).

        Returns:
            Those that now wait because of this call (with ``before``, the definition they
            differ from), once whoever sees them first, and the state of every version.
        """
        for _ in range(3):
            try:
                return await self._note(application_id, server_id, rows, first_ok)
            except IntegrityError:  # another copy wrote the same version: read again
                continue
        return await self._note(application_id, server_id, rows, first_ok)

    async def _note(
        self, application_id: str, server_id: str, rows: list[dict[str, Any]], first_ok: bool
    ) -> tuple[list[dict[str, Any]], dict[tuple[str, str], str]]:
        v = m.McpToolVersion
        async with self.db.session() as s:
            q = sa.select(v).where(v.server_id == server_id)
            known = {(r.tool, r.fingerprint): r for r in (await s.execute(q)).scalars()}
            baseline = first_ok and not known
            versions = list(known.values())
            fresh: list[dict[str, Any]] = []
            states = {k: r.state for k, r in known.items()}
            for row in rows:
                k = (row["tool"], row["fingerprint"])
                if states.get(k) in ("approved", "waiting"):
                    continue
                state = "approved" if baseline and not row["findings"] else "waiting"
                states[k] = state
                mine = [r for r in versions if r.tool == row["tool"]]
                if state == "waiting":
                    last = max(
                        (r for r in mine if r.state != "waiting"),
                        key=lambda r: (r.state == "approved", r.decided_at or r.seen_at),
                        default=None,
                    )
                    fresh.append({**row, "before": last.definition if last else None})
                    waiting = sorted(
                        (r for r in mine if r.state == "waiting"), key=lambda r: r.seen_at
                    )
                    for old in waiting[: max(0, len(waiting) - self.MAX_WAITING + 1)]:
                        await s.delete(old)
                        versions.remove(old)
                        states.pop((old.tool, old.fingerprint), None)
                if (held := known.get(k)) is not None:
                    held.state, held.seen_at = "waiting", utcnow()
                    held.findings = row["findings"]
                    continue
                if len(versions) >= self.MAX_VERSIONS:
                    log.warning("mcp_tool_versions_full", extra={"server_id": server_id})
                    continue
                new = v(
                    id=new_id(),
                    application_id=application_id,
                    server_id=server_id,
                    state=state,
                    seen_at=utcnow(),
                    **row,
                )
                s.add(new)
                versions.append(new)
            await s.flush()
            return fresh, states

    async def of_server(self, server_id: str) -> list[m.McpToolVersion]:
        """Every version of a server's tools.

        Returns:
            Rows by tool.
        """
        v = m.McpToolVersion
        async with self.db.read() as s:
            q = sa.select(v).where(v.server_id == server_id).order_by(v.tool, v.seen_at)
            return list((await s.execute(q)).scalars().all())

    async def waiting(self, application_id: str) -> dict[str, int]:
        """How many tools of each server wait for somebody.

        Returns:
            Server id to its tools (servers with none are left out).
        """
        v = m.McpToolVersion
        async with self.db.read() as s:
            q = (
                sa
                .select(v.server_id, sa.func.count(sa.distinct(v.tool)))
                .where(v.application_id == application_id, v.state == "waiting")
                .group_by(v.server_id)
            )
            return {row[0]: row[1] for row in await s.execute(q)}

    async def decide(
        self, server_id: str, picks: list[tuple[str, str]], *, approve: bool, by: str
    ) -> list[tuple[str, str]]:
        """Approve exact versions of tools, or take their approval back, all or none.

        Args:
            server_id: The server.
            picks: (tool, fingerprint) of each.
            approve: Approve (the version approved until now is replaced) or hold again.
            by: Who decides.

        Returns:
            The versions that are not there any more; when there is one, nothing changed.
        """
        v, server = m.McpToolVersion, m.McpServerRecord
        async with self.db.session() as s:
            # A write of the server's row first: two decisions on it wait for each other, on SQLite
            # too, so a tool never ends with two approved versions.
            hold = sa.update(server).where(server.id == server_id).values(name=server.name)
            await s.execute(hold.execution_options(synchronize_session=False))
            q = (
                sa
                .select(v)
                .where(v.server_id == server_id, v.tool.in_({t for t, _ in picks}))
                .order_by(v.id)
            )
            rows = list((await s.execute(q)).scalars().all())
            known = {(r.tool, r.fingerprint): r for r in rows}
            wanted = ("waiting", "approved")
            if gone := [k for k in picks if k not in known or known[k].state not in wanted]:
                return gone
            now = utcnow()
            for tool, fingerprint in picks:
                row = known[tool, fingerprint]
                if approve and row.state != "approved":
                    for other in rows:
                        if other.tool == tool and other.state == "approved":
                            other.state = "replaced"
                    row.state, row.decided_at, row.decided_by = "approved", now, by[:200]
                elif not approve and row.state == "approved":
                    row.state, row.decided_at, row.decided_by = "waiting", None, None
            return []


class SkillRepository(_Repo):
    """Skills of an application, with their files (references, data, scripts)."""

    async def put(
        self,
        application_id: str,
        name: str,
        description: str,
        body: str,
        files: list[tuple[str, str]] | None = None,
    ) -> bool:
        """Create or replace a skill by name (nothing is written when it is unchanged).

        Args:
            application_id: The application.
            name: The skill.
            description: Its description (the caller checked the limits).
            body: The body of SKILL.md.
            files: (path, text) of all its files, replacing the stored ones; None keeps them.

        Returns:
            Whether anything changed.
        """
        changed = False
        async with self.db.session() as s:
            r = m.SkillRecord
            same = (r.application_id == application_id, r.name == name)
            row = (await s.execute(sa.select(r).where(*same))).scalar_one_or_none()
            if row is None:
                changed = True
                s.add(
                    r(
                        id=new_id(),
                        application_id=application_id,
                        name=name,
                        description=description,
                        body=body,
                    )
                )
            elif row.description != description or row.body != body:
                # Changed in place: the row's id is the skill's stable id.
                changed = True
                row.description, row.body = description, body
            if files is not None:
                f = m.SkillFileRecord
                mine = (f.application_id == application_id, f.skill_name == name)
                found = await s.execute(sa.select(f.path, f.content).where(*mine))
                old = dict(found.all())
                if old != dict(files):
                    changed = True
                    await s.execute(sa.delete(f).where(*mine))
                    s.add_all(_file_rows(application_id, name, files))
        return changed

    async def all(self, application_id: str) -> list[m.SkillRecord]:
        """Skills of an application.

        Returns:
            Records ordered by name.
        """
        async with self.db.read() as s:
            r = m.SkillRecord
            q = sa.select(r).where(r.application_id == application_id).order_by(r.name)
            return list((await s.execute(q)).scalars().all())

    async def describe(self, skill_id: str, description: str) -> None:
        """Change a skill's description (the caller checked its limits)."""
        async with self.db.session() as s:
            r = m.SkillRecord
            await s.execute(sa.update(r).where(r.id == skill_id).values(description=description))

    async def file_index(self, application_id: str) -> dict[str, list[tuple[str, int, str]]]:
        """The files of every skill, without their texts.

        Returns:
            Skill name to (path, size, title), by path.
        """
        out: dict[str, list[tuple[str, int, str]]] = {}
        async with self.db.read() as s:
            f = m.SkillFileRecord
            q = (
                sa
                .select(f.skill_name, f.path, f.size, f.title)
                .where(f.application_id == application_id)
                .order_by(f.skill_name, f.path)
            )
            for skill, path, size, title in await s.execute(q):
                out.setdefault(skill, []).append((path, int(size), title or ""))
        return out

    async def files(self, application_id: str, name: str) -> list[tuple[str, str]]:
        """A skill's files with their texts.

        Returns:
            (path, text), by path.
        """
        async with self.db.session() as s:
            f = m.SkillFileRecord
            q = (
                sa
                .select(f.path, f.content)
                .where(f.application_id == application_id, f.skill_name == name)
                .order_by(f.path)
            )
            return [(p, c) for p, c in await s.execute(q)]

    async def file(self, application_id: str, name: str, path: str) -> str | None:
        """The text of one file of a skill.

        Returns:
            The text, or None.
        """
        async with self.db.session() as s:
            f = m.SkillFileRecord
            q = sa.select(f.content).where(
                f.application_id == application_id, f.skill_name == name, f.path == path
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def put_file(self, application_id: str, name: str, path: str, content: str) -> None:
        """Create or replace one file of a skill (the caller checked the limits)."""
        async with self.db.session() as s:
            f = m.SkillFileRecord
            await s.execute(
                sa.delete(f).where(
                    f.application_id == application_id, f.skill_name == name, f.path == path
                )
            )
            s.add_all(_file_rows(application_id, name, [(path, content)]))

    async def delete_file(self, application_id: str, name: str, path: str) -> bool:
        """Remove one file of a skill.

        Returns:
            Whether it existed.
        """
        async with self.db.session() as s:
            f = m.SkillFileRecord
            q = sa.delete(f).where(
                f.application_id == application_id, f.skill_name == name, f.path == path
            )
            return (_rowcount(await s.execute(q))) > 0

    async def delete(self, application_id: str, name: str) -> bool:
        """Remove a skill and its files.

        Returns:
            Whether it existed.
        """
        async with self.db.session() as s:
            r = m.SkillRecord
            f = m.SkillFileRecord
            await s.execute(
                sa.delete(f).where(f.application_id == application_id, f.skill_name == name)
            )
            q = sa.delete(r).where(r.application_id == application_id, r.name == name)
            return (_rowcount(await s.execute(q))) > 0


def _file_rows(
    application_id: str, name: str, files: list[tuple[str, str]]
) -> list[m.SkillFileRecord]:
    from evokai.agents.skills import title_of

    return [
        m.SkillFileRecord(
            id=new_id(),
            application_id=application_id,
            skill_name=name,
            path=path,
            content=content,
            size=len(content),
            title=title_of(path, content),
        )
        for path, content in files
    ]


class CredentialRepository(_Repo):
    """End-user credentials for forward_user MCP servers, encrypted, for a token's lifetime."""

    async def put(
        self, token_id: str, application_id: str, encrypted: str, expires_at: datetime
    ) -> None:
        """Store a credential (one statement)."""
        async with self.db.write() as s:
            s.add(
                m.SessionCredential(
                    token_id=token_id,
                    application_id=application_id,
                    encrypted=encrypted,
                    expires_at=expires_at,
                )
            )

    async def get(self, token_id: str, application_id: str) -> str | None:
        """A live credential.

        Returns:
            The encrypted value, or None if missing or expired.
        """
        async with self.db.read() as s:
            c = m.SessionCredential
            q = sa.select(c.encrypted).where(
                c.token_id == token_id, c.application_id == application_id, c.expires_at > utcnow()
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def purge(self) -> int:
        """Delete expired credentials.

        Returns:
            How many were deleted.
        """
        async with self.db.session() as s:
            q = sa.delete(m.SessionCredential).where(m.SessionCredential.expires_at <= utcnow())
            return _rowcount(await s.execute(q))


def _row(obj: Any) -> dict[str, Any]:
    """The values the ORM would insert for a new object, its Python defaults filled in.

    The columns set on the object (None included: a JSON column then stores JSON null, as the
    ORM does), and the columns with a Python default, which is also set on the object. A column
    neither set nor with such a default is left out (the database's default or NULL).

    Returns:
        By attribute name, the value to insert.
    """
    state = obj.__dict__
    row: dict[str, Any] = {}
    for attr in sa.inspect(type(obj)).column_attrs:
        col = attr.columns[0]
        if attr.key in state:
            row[attr.key] = state[attr.key]
        elif col.default is not None and (col.default.is_scalar or col.default.is_callable):
            value = col.default.arg if col.default.is_scalar else col.default.arg(None)
            setattr(obj, attr.key, value)
            row[attr.key] = value
    return row


class SessionRepository(_Repo):
    """Conversations and their threads."""

    async def last_tags(self, w: Who) -> list[str] | None:
        """The tags of the person's most recent conversation.

        Returns:
            Them, or None when they have no conversation.
        """
        x = m.Session
        q = (
            sa
            .select(x.tags)
            .where(x.application_id == w.application_id, x.subject == w.subject)
            .order_by(x.created_at.desc())
            .limit(1)
        )
        async with self.db.read() as s:
            row = (await s.execute(q)).first()
        return None if row is None else [str(t) for t in row.tags or []]

    async def get(self, w: Who, session_id: str) -> m.Session | None:
        """A conversation of this owner.

        Returns:
            The session or None.
        """
        a = m.Application
        async with self.db.read() as s:
            # The application's time to live comes with the row: one round trip, not two.
            q = (
                sa
                .select(m.Session, a.conversation_ttl_days, a.storage_mode)
                .outerjoin(a, a.id == m.Session.application_id)
                .where(
                    m.Session.id == session_id,
                    m.Session.application_id == w.application_id,
                    m.Session.subject == w.subject,
                )
            )
            row = (await s.execute(q)).first()
            if row is None:
                return None
            sess = row[0]
            cutoff, app_mode = _cutoff_of(row[1], row[2])
            expired = (
                cutoff is not None
                and (sess.storage_mode or app_mode) == "evokai"
                and _aware(sess.updated_at) <= cutoff
            )
            return None if expired else sess

    async def opening(self, w: Who, session_id: str) -> tuple[m.Session | None, int, str | None]:
        """What a turn's opening reads of its conversation, in one round trip.

        Returns:
            The conversation as ``get`` returns it (None when missing or expired), how many turns
            it has had, and its thread's id (None when it has none).
        """
        a = m.Application
        turns = (
            sa
            .select(sa.func.count())
            .select_from(m.Turn)
            .where(m.Turn.session_id == m.Session.id)
            .scalar_subquery()
        )
        thread = sa.select(m.Thread.id).where(m.Thread.session_id == m.Session.id).scalar_subquery()
        async with self.db.read() as s:
            q = (
                sa
                .select(m.Session, a.conversation_ttl_days, a.storage_mode, turns, thread)
                .outerjoin(a, a.id == m.Session.application_id)
                .where(
                    m.Session.id == session_id,
                    m.Session.application_id == w.application_id,
                    m.Session.subject == w.subject,
                )
            )
            row = (await s.execute(q)).first()
        if row is None:
            return None, 0, None
        sess = row[0]
        cutoff, app_mode = _cutoff_of(row[1], row[2])
        expired = (
            cutoff is not None
            and (sess.storage_mode or app_mode) == "evokai"
            and _aware(sess.updated_at) <= cutoff
        )
        return (None, 0, None) if expired else (sess, int(row[3] or 0), row[4])

    async def exists(self, session_id: str) -> bool:
        """Whether a conversation row exists at all (expired ones included).

        Returns:
            True if the id is taken.
        """
        async with self.db.read() as s:
            q = sa.select(m.Session.id).where(m.Session.id == session_id)
            return (await s.execute(q)).scalar_one_or_none() is not None

    async def purge_expired(
        self, now: datetime | None = None, *, end_sandboxes: SandboxEnder | None = None
    ) -> int:
        """Delete conversations past their application's time to live, for good.

        The time to live counts from the last message, and for a system application from the
        conversation's start.

        Messages, attachments, summaries, events, turns, pending actions, threads and the
        conversation go; usage records stay (budgets keep counting) without their link to the
        conversation or turn; bug reports lose the link too, and go themselves once older than the
        time to live. ``end_sandboxes`` ends the kept sandbox sessions of the deleted conversations
        that used one (after each batch is gone).

        Returns:
            How many conversations were deleted.
        """
        now = now or utcnow()
        deleted = 0
        async with self.db.session() as s:
            apps = (
                await s.execute(
                    sa.select(
                        m.Application.id,
                        m.Application.conversation_ttl_days,
                        m.Application.storage_mode,
                        m.Application.system,
                    )
                )
            ).all()
        used: list[tuple[str, str, str]] = []
        for app_id, own_ttl, app_mode, system in apps:
            if not (ttl := column_of("conversation_ttl_days", own_ttl)):
                continue
            cutoff = now - timedelta(days=int(ttl))
            # A system application's conversations (the console assistant's) go that many days
            # after they started, however long they are resumed: what was said is kept no longer.
            since = m.Session.created_at if system else m.Session.updated_at
            while True:
                async with self.db.session() as s:
                    ids = list(
                        (
                            await s.execute(
                                sa
                                .select(m.Session.id)
                                .where(
                                    m.Session.application_id == app_id,
                                    since <= cutoff,
                                    _stored_here(str(app_mode or "evokai")),
                                )
                                .limit(500)
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if not ids:
                        break
                    if end_sandboxes is not None:
                        used += await sandboxed_conversations(
                            s, sessions=ids, applications=[app_id], now=now
                        )
                    await _forget_sessions(s, ids)
                    deleted += len(ids)
            # Bug reports carry what the person wrote and the client's context: they go with the
            # conversations' time to live (GDPR art. 5(1)(e)).
            async with self.db.session() as s:
                await s.execute(
                    sa.delete(m.BugReport).where(
                        m.BugReport.application_id == app_id, m.BugReport.created_at <= cutoff
                    )
                )
        if used and end_sandboxes is not None:
            await end_bounded(end_sandboxes, used)
        return deleted

    async def create(
        self,
        w: Who,
        agent_name: str,
        agent_version: str,
        title: str,
        tags: list[str],
        session_id: str | None = None,
        consent: dict[str, Any] | None = None,
        exit_code_hash: str | None = None,
        voice_engine: str = "browser",
        storage_mode: str | None = None,
        prompt_options: dict[str, Any] | None = None,
        client_tools: list[dict[str, Any]] | None = None,
        environment: str | None = None,
    ) -> tuple[m.Session, m.Thread]:
        """Create a conversation and its thread, in the environment being served by default.

        Returns:
            The session and its thread.
        """
        sess = m.Session(
            id=session_id or new_id(),
            application_id=w.application_id,
            subject=w.subject,
            tags=tags,
            agent_name=agent_name,
            agent_version=agent_version,
            title=(title or DEFAULT_TITLE)[:120],
            consent=consent,
            exit_code_hash=exit_code_hash,
            voice_engine=voice_engine,
            storage_mode=storage_mode,
            prompt_options=prompt_options,
            client_tools=client_tools,
            environment=environment or environments.current(),
        )
        thread = m.Thread(id=new_id(), session_id=sess.id)
        if self.db.engine.dialect.name == "postgresql":
            # One statement, the session's insert a CTE of the thread's: one round trip
            # instead of four (BEGIN, two INSERTs, COMMIT), as atomic as the transaction.
            new_session = sa.insert(m.Session).values(_row(sess)).cte("new_session")
            async with self.db.write() as s:
                await s.execute(sa.insert(m.Thread).values(_row(thread)).add_cte(new_session))
            return sess, thread
        async with self.db.session() as s:
            s.add_all([sess, thread])
            return sess, thread

    async def set_prompt_options(self, session_id: str, options: dict[str, Any]) -> None:
        """Replace the prompt modules and locale chosen for the session."""
        async with self.db.session() as s:
            await s.execute(
                sa
                .update(m.Session)
                .where(m.Session.id == session_id)
                .values(prompt_options=options)
            )

    async def pin_module_versions(
        self, session_id: str, pins: dict[str, tuple[dict[str, Any], int]]
    ) -> dict[str, Any] | None:
        """Pin module versions on the session's stored choice, keeping whatever else it holds now.

        The choice is read again in the same transaction (locked on Postgres): a mint that replaced
        it while the turn ran keeps its modules, values and locale, and a version another turn
        pinned first stays.

        Args:
            session_id: The conversation.
            pins: Module name to (its entry when the choice has none, the version to pin).

        Returns:
            The stored choice after pinning, or None when the conversation is gone.
        """
        async with self.db.session() as s:
            q = sa.select(m.Session.prompt_options).where(m.Session.id == session_id)
            found = (await s.execute(q.with_for_update())).first()
            if found is None:
                return None
            options = dict(found[0] or {"modules": {}, "locale": None})
            modules = dict(options.get("modules") or {})
            for name, (fallback, version) in pins.items():
                entry = modules.get(name)
                if entry is None:
                    modules[name] = {**fallback, "version": version}
                elif entry.get("version") is None:
                    modules[name] = {**entry, "version": version}
            options["modules"] = modules
            await s.execute(
                sa
                .update(m.Session)
                .where(m.Session.id == session_id)
                .values(prompt_options=options)
            )
            return options

    async def set_client_tools(self, session_id: str, tools: list[dict[str, Any]] | None) -> None:
        """Replace the custom client tools the session token declared."""
        async with self.db.session() as s:
            await s.execute(
                sa.update(m.Session).where(m.Session.id == session_id).values(client_tools=tools)
            )

    async def open_components(self, session_id: str, group: str) -> None:
        """Keep that the agent opened a group of interface components."""
        async with self.db.session() as s:
            q = sa.select(m.Session.components).where(m.Session.id == session_id)
            found = (await s.execute(q.with_for_update())).first()
            if found is None or group in (found[0] or []):
                return
            await s.execute(
                sa
                .update(m.Session)
                .where(m.Session.id == session_id)
                .values(components=[*(found[0] or []), group])
            )

    async def set_voice_engine(self, session_id: str, engine: str) -> None:
        """Record who does speech for the session from now on."""
        async with self.db.session() as s:
            await s.execute(
                sa.update(m.Session).where(m.Session.id == session_id).values(voice_engine=engine)
            )

    async def set_agent(self, session_id: str, name: str, version: str) -> None:
        """Hand the conversation to another agent (a handoff): it answers from the next turn."""
        async with self.db.session() as s:
            await s.execute(
                sa
                .update(m.Session)
                .where(m.Session.id == session_id)
                .values(agent_name=name, agent_version=version)
            )

    async def thread(self, session_id: str) -> m.Thread:
        """The thread of a session.

        Returns:
            The thread.
        """
        async with self.db.read() as s:
            q = sa.select(m.Thread).where(m.Thread.session_id == session_id)
            return (await s.execute(q)).scalar_one()

    async def recent(self, w: Who, limit: int = 30) -> list[dict[str, Any]]:
        """Recent conversations of a subject.

        Returns:
            id, title, agent and updatedAt of each.
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.Session.id, m.Session.title, m.Session.agent_name, m.Session.updated_at)
                .where(m.Session.application_id == w.application_id, m.Session.subject == w.subject)
                .order_by(m.Session.updated_at.desc())
                .limit(limit)
            )
            q = q.where(_alive(*await _cutoff(s, w.application_id)))
            rows = (await s.execute(q)).all()
        return [
            {
                "id": r.id,
                "title": r.title,
                "agent": r.agent_name,
                "updatedAt": r.updated_at.isoformat(),
            }
            for r in rows
        ]

    async def across(
        self, application_id: str, subject: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Recent conversations of an application, of every subject or one (admin view).

        Returns:
            id, subject, title, agent, status, voiceEngine and updatedAt of each.
        """
        async with self.db.session() as s:
            q = sa.select(m.Session).where(m.Session.application_id == application_id)
            if subject:
                q = q.where(m.Session.subject == subject)
            q = q.where(_alive(*await _cutoff(s, application_id)))
            q = q.order_by(m.Session.updated_at.desc()).limit(limit)
            rows = (await s.execute(q)).scalars().all()
        return [
            {
                "id": r.id,
                "subject": r.subject,
                "title": r.title,
                "agent": r.agent_name,
                "agentVersion": r.agent_version,
                "environment": r.environment,
                "status": r.status,
                "voiceEngine": r.voice_engine,
                "storageMode": r.storage_mode,
                "updatedAt": r.updated_at.isoformat(),
            }
            for r in rows
        ]

    async def review(
        self,
        application_id: str,
        *,
        subject: str | None = None,
        agent: str | None = None,
        feedback: str | None = None,
        noted: bool | None = None,
        before: datetime | None = None,
        limit: int = 50,
        conversation_id: str | None = None,
        environment: str | None = None,
    ) -> list[dict[str, Any]]:
        """Conversations stored in Evokai, newest first, with their counts (console review).

        Args:
            application_id: The application.
            subject: Only this subject's.
            agent: Only this agent's.
            feedback: ``up`` or ``down``: only conversations with such a thumbs; ``any`` with one.
            noted: Only conversations with a reviewer's note.
            before: Last activity before this time (the next page).
            limit: At most this many.
            conversation_id: Only this conversation.
            environment: Only this environment's.

        Returns:
            id, subject, title, agent, agentVersion, environment, status, voiceEngine,
            storageMode, updatedAt, turns, thumbsUp, thumbsDown, notes.
        """
        sess, msg = m.Session, m.Message
        async with self.db.session() as s:
            cutoff, app_mode = await _cutoff(s, application_id)
            q = sa.select(sess).where(
                sess.application_id == application_id,
                _stored_here(app_mode),
                _alive(cutoff, app_mode),
            )
            if subject:
                q = q.where(sess.subject == subject)
            if conversation_id:
                q = q.where(sess.id == conversation_id)
            if agent:
                q = q.where(sess.agent_name == agent)
            if environment:
                q = q.where(sess.environment == environment)
            if before is not None:
                q = q.where(sess.updated_at < before)
            thumbs = {"up": msg.feedback > 0, "down": msg.feedback < 0}.get(
                feedback or "", msg.feedback.is_not(None) if feedback == "any" else None
            )
            if thumbs is not None:
                q = q.where(
                    sess.id.in_(
                        sa.select(msg.session_id).where(
                            msg.application_id == application_id, thumbs
                        )
                    )
                )
            if noted:
                q = q.where(
                    sess.id.in_(
                        sa.select(m.ReviewNote.session_id).where(
                            m.ReviewNote.application_id == application_id
                        )
                    )
                )
            rows = (
                (await s.execute(q.order_by(sess.updated_at.desc()).limit(limit))).scalars().all()
            )
            ids = [r.id for r in rows]
            counts: dict[str, dict[str, int]] = {i: {} for i in ids}
            if ids:
                for sid, up, down in (
                    await s.execute(
                        sa
                        .select(
                            msg.session_id,
                            sa.func.sum(sa.case((msg.feedback > 0, 1), else_=0)),
                            sa.func.sum(sa.case((msg.feedback < 0, 1), else_=0)),
                        )
                        .where(msg.session_id.in_(ids))
                        .group_by(msg.session_id)
                    )
                ).all():
                    counts[sid].update(thumbsUp=int(up or 0), thumbsDown=int(down or 0))
                for sid, n in (
                    await s.execute(
                        sa
                        .select(m.Turn.session_id, sa.func.count())
                        .where(m.Turn.session_id.in_(ids))
                        .group_by(m.Turn.session_id)
                    )
                ).all():
                    counts[sid]["turns"] = int(n)
                for sid, n in (
                    await s.execute(
                        sa
                        .select(m.ReviewNote.session_id, sa.func.count())
                        .where(m.ReviewNote.session_id.in_(ids))
                        .group_by(m.ReviewNote.session_id)
                    )
                ).all():
                    counts[sid]["notes"] = int(n)
        return [
            {
                "id": r.id,
                "subject": r.subject,
                "title": r.title,
                "agent": r.agent_name,
                "agentVersion": r.agent_version,
                "environment": r.environment,
                "status": r.status,
                "voiceEngine": r.voice_engine,
                "storageMode": r.storage_mode,
                "updatedAt": r.updated_at.isoformat(),
                "turns": counts[r.id].get("turns", 0),
                "thumbsUp": counts[r.id].get("thumbsUp", 0),
                "thumbsDown": counts[r.id].get("thumbsDown", 0),
                "notes": counts[r.id].get("notes", 0),
            }
            for r in rows
        ]

    async def set_title(self, session_id: str, title: str) -> None:
        """Rename a conversation (its first message)."""
        async with self.db.write() as s:
            q = sa.update(m.Session).where(
                m.Session.id == session_id, m.Session.title == DEFAULT_TITLE
            )
            await s.execute(q.values(title=title[:120]))

    async def delete(self, w: Who, session_id: str) -> bool:
        """Delete a conversation and everything in it.

        Returns:
            Whether it existed for this owner.
        """
        async with self.db.session() as s:
            q = sa.select(m.Session.id).where(
                m.Session.id == session_id,
                m.Session.application_id == w.application_id,
                m.Session.subject == w.subject,
            )
            if not (await s.execute(q)).scalar_one_or_none():
                return False
            for model in (
                m.Event,
                m.PendingAction,
                m.Message,
                m.Attachment,
                m.ConversationSummary,
                m.CapabilityRecord,
                m.Turn,
                m.Thread,
                m.Trace,
                m.ReviewNote,
                m.AnswerCheck,
                m.UnansweredQuestion,
                m.WorkflowApproval,
            ):
                await s.execute(sa.delete(model).where(model.session_id == session_id))
            await _forget_proposals(s, [session_id])
            await s.execute(sa.delete(m.Session).where(m.Session.id == session_id))
            return True

    async def take_exit_attempt(self, session_id: str, limit: int) -> bool:
        """Count an exit attempt before its code is compared, so that attempts sent together count.

        Returns:
            False when there were ``limit`` already.
        """
        t = m.Session
        async with self.db.session() as s:
            r = await s.execute(
                sa
                .update(t)
                .where(t.id == session_id, t.exit_attempts < limit)
                .values(exit_attempts=t.exit_attempts + 1)
            )
            return _rowcount(r) == 1

    async def close_by_code(self, session_id: str) -> None:
        """Close a session whose exit code was right."""
        async with self.db.session() as s:
            await s.execute(
                sa.update(m.Session).where(m.Session.id == session_id).values(status="closed")
            )


class AttachmentRepository(_Repo):
    """Files attached to chat messages (``evokai.attachments``), by owner and conversation."""

    async def add(self, w: Who, session_id: str, message_id: str | None, items: list[Any]) -> None:
        """Keep prepared attachments (``evokai.attachments.Prepared``) with their message."""
        if not items:
            return
        async with self.db.session() as s:
            for p in items:
                s.add(
                    m.Attachment(
                        id=p.id,
                        application_id=w.application_id,
                        subject=w.subject,
                        session_id=session_id,
                        message_id=message_id,
                        name=p.name,
                        media_type=p.media_type,
                        size=p.size,
                        sha256=p.sha256,
                        data=p.data,
                    )
                )

    def _owned(self, w: Who, session_id: str, origin: str | None = "person") -> list[Any]:
        a = m.Attachment
        mine = [
            a.application_id == w.application_id,
            a.subject == w.subject,
            a.session_id == session_id,
        ]
        return mine if origin is None else [*mine, a.origin == origin]

    async def get(self, w: Who, session_id: str, attachment_id: str) -> m.Attachment | None:
        """One attachment of this owner's conversation (a file the person attached).

        Returns:
            The row, or None (another conversation's id, or a file the agent made, included).
        """
        async with self.db.session() as s:
            q = sa.select(m.Attachment).where(
                m.Attachment.id == attachment_id, *self._owned(w, session_id)
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def names(self, w: Who, session_id: str) -> list[tuple[str, str]]:
        """The files the person attached to a conversation, the latest first.

        Returns:
            (id, name) of each.
        """
        a = m.Attachment
        async with self.db.session() as s:
            q = (
                sa
                .select(a.id, a.name)
                .where(*self._owned(w, session_id))
                .order_by(a.created_at.desc(), a.id)
            )
            return [(i, n) for i, n in (await s.execute(q)).all()]

    async def data_of(self, w: Who, session_id: str, ids: list[str]) -> dict[str, bytes]:
        """The bytes of some attachments of this owner's conversation.

        Returns:
            id to bytes (unknown ids are left out).
        """
        if not ids:
            return {}
        async with self.db.session() as s:
            q = sa.select(m.Attachment.id, m.Attachment.data).where(
                m.Attachment.id.in_(ids), *self._owned(w, session_id)
            )
            return {i: bytes(d) for i, d in (await s.execute(q)).all()}

    async def add_made(
        self, w: Who, session_id: str, items: list[tuple[str, str, str, bytes]]
    ) -> None:
        """Keep files the agent made for the person (``evokai.sandbox.files``).

        Args:
            w: The conversation's owner.
            session_id: The conversation.
            items: (id, name, media type, bytes) of each.
        """
        if not items:
            return
        async with self.db.session() as s:
            for file_id, name, media, data in items:
                s.add(
                    m.Attachment(
                        id=file_id,
                        application_id=w.application_id,
                        subject=w.subject,
                        session_id=session_id,
                        message_id=None,
                        name=name,
                        media_type=media,
                        size=len(data),
                        sha256=hashlib.sha256(data).hexdigest(),
                        data=data,
                        origin="agent",
                    )
                )

    async def made(self, file_id: str) -> m.Attachment | None:
        """A file the agent made, by its id alone, for its signed link (without its bytes).

        The link's signature covers the owner: the caller checks it against the row's
        application, subject and conversation before reading the bytes (``made_data``).

        Returns:
            The row, or None (a person's attachment included).
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.Attachment)
                .options(sa.orm.defer(m.Attachment.data, raiseload=True))
                .where(m.Attachment.id == file_id, m.Attachment.origin == "agent")
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def made_data(self, file_id: str) -> bytes | None:
        """The bytes of a file the agent made, once its link was checked (``made``).

        Returns:
            The bytes, or None.
        """
        async with self.db.session() as s:
            q = sa.select(m.Attachment.data).where(
                m.Attachment.id == file_id, m.Attachment.origin == "agent"
            )
            data = (await s.execute(q)).scalar_one_or_none()
            return None if data is None else bytes(data)

    async def made_in(self, w: Who, session_id: str, file_id: str) -> m.Attachment | None:
        """A file the agent made in this owner's conversation (without its bytes).

        Returns:
            The row, or None (another conversation's or person's id included).
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.Attachment)
                .options(sa.orm.defer(m.Attachment.data, raiseload=True))
                .where(m.Attachment.id == file_id, *self._owned(w, session_id, "agent"))
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def total(self, w: Who, session_id: str) -> int:
        """Bytes kept for a conversation.

        Returns:
            The sum of the sizes.
        """
        async with self.db.session() as s:
            q = sa.select(sa.func.coalesce(sa.func.sum(m.Attachment.size), 0)).where(
                *self._owned(w, session_id, None)
            )
            return int((await s.execute(q)).scalar_one())

    async def relink(self, w: Who, session_id: str, ids: list[str], message_id: str | None) -> None:
        """Move attachments to another message (a rewritten question keeps them)."""
        if not ids or message_id is None:
            return
        async with self.db.session() as s:
            q = sa.update(m.Attachment).where(m.Attachment.id.in_(ids), *self._owned(w, session_id))
            await s.execute(q.values(message_id=message_id))

    async def delete(self, w: Who, session_id: str, ids: list[str]) -> int:
        """Delete attachments of a conversation (a rewritten question that was never replaced).

        Returns:
            How many were deleted.
        """
        if not ids:
            return 0
        async with self.db.session() as s:
            q = sa.delete(m.Attachment).where(m.Attachment.id.in_(ids), *self._owned(w, session_id))
            return _rowcount(await s.execute(q))


class MessageRepository(_Repo):
    """Messages of a thread."""

    async def add(
        self,
        w: Who,
        session_id: str,
        thread_id: str,
        *,
        role: str,
        content: list[Any],
        text: str = "",
        events: list[Any] | None = None,
        turn_id: str | None = None,
        interrupted: bool = False,
        message_id: str | None = None,
        created_at: datetime | None = None,
    ) -> str:
        """Append a message (under ``message_id`` and at ``created_at`` when given).

        On Postgres one statement (one round trip): the insert takes the next position and the
        conversation's ``updated_at`` is touched in a ``WITH`` of the same statement. Elsewhere
        the two in one transaction.

        Returns:
            The message id.
        """
        msg_id = message_id or new_id()
        at = created_at or utcnow()
        if self.db.engine.dialect.name == "postgresql":
            touched = (
                sa
                .update(m.Session)
                .where(m.Session.id == session_id)
                .values(updated_at=at)
                .returning(m.Session.id)
                .cte("touched")
            )
            nxt = (
                sa
                .select(sa.func.coalesce(sa.func.max(m.Message.position), 0) + 1)
                .where(m.Message.thread_id == thread_id)
                .scalar_subquery()
            )
            row: dict[str, Any] = {
                "id": msg_id,
                "thread_id": thread_id,
                "session_id": session_id,
                "application_id": w.application_id,
                "subject": w.subject,
                "turn_id": turn_id,
                "position": nxt,
                "role": role,
                "content": content,
                "text": text,
                "events": events or None,
                "interrupted": interrupted,
                "created_at": at,
            }
            async with self.db.write() as s:
                await s.execute(sa.insert(m.Message).values(row).add_cte(touched))
            return msg_id
        async with self.db.session() as s:
            q = sa.select(sa.func.coalesce(sa.func.max(m.Message.position), 0)).where(
                m.Message.thread_id == thread_id
            )
            pos = (await s.execute(q)).scalar_one()
            msg = m.Message(
                id=msg_id,
                thread_id=thread_id,
                session_id=session_id,
                application_id=w.application_id,
                subject=w.subject,
                turn_id=turn_id,
                position=pos + 1,
                role=role,
                content=content,
                text=text,
                events=events or None,
                interrupted=interrupted,
                created_at=at,
            )
            s.add(msg)
            q2 = sa.update(m.Session).where(m.Session.id == session_id).values(updated_at=at)
            await s.execute(q2)
            return msg.id

    async def recent(self, w: Who, thread_id: str, limit: int = 200) -> list[m.Message]:
        """The last messages of a thread, oldest first.

        Returns:
            Messages.
        """
        async with self.db.read() as s:
            q = (
                sa
                .select(m.Message)
                .where(
                    m.Message.thread_id == thread_id,
                    m.Message.application_id == w.application_id,
                    m.Message.subject == w.subject,
                )
                .order_by(m.Message.position.desc())
                .limit(limit)
            )
            rows = (await s.execute(q)).scalars().all()
        return list(reversed(rows))

    async def since(
        self, w: Who, thread_id: str, after_position: int, limit: int = 400
    ) -> list[m.Message]:
        """The messages after a position (the latest ``limit`` of them), oldest first.

        Returns:
            Messages.
        """
        async with self.db.read() as s:
            q = (
                sa
                .select(m.Message)
                .where(
                    m.Message.thread_id == thread_id,
                    m.Message.application_id == w.application_id,
                    m.Message.subject == w.subject,
                    m.Message.position > after_position,
                )
                .order_by(m.Message.position.desc())
                .limit(limit)
            )
            rows = (await s.execute(q)).scalars().all()
        return list(reversed(rows))

    async def after_summary(
        self, w: Who, thread_id: str, session_id: str, limit: int = 400
    ) -> list[m.Message]:
        """``since`` the position the conversation's summary covers (0 without one).

        The summary's position is read in the same statement: one round trip, so it can be read
        together with the summary itself instead of after it.

        Returns:
            Messages, oldest first.
        """
        cs = m.ConversationSummary
        up_to = sa.func.coalesce(
            sa
            .select(cs.up_to_position)
            .where(
                cs.session_id == session_id,
                cs.application_id == w.application_id,
                cs.subject == w.subject,
            )
            .scalar_subquery(),
            0,
        )
        async with self.db.read() as s:
            q = (
                sa
                .select(m.Message)
                .where(
                    m.Message.thread_id == thread_id,
                    m.Message.application_id == w.application_id,
                    m.Message.subject == w.subject,
                    m.Message.position > up_to,
                )
                .order_by(m.Message.position.desc())
                .limit(limit)
            )
            rows = (await s.execute(q)).scalars().all()
        return list(reversed(rows))

    async def append_events(self, w: Who, message_id: str, events: list[Any]) -> None:
        """Add what was shown after a message was stored to its parts (``sessions.parts``)."""
        if not events:
            return
        async with self.db.session() as s:
            q = sa.select(m.Message).where(
                m.Message.id == message_id,
                m.Message.application_id == w.application_id,
                m.Message.subject == w.subject,
            )
            row = (await s.execute(q)).scalar_one_or_none()
            if row is not None:
                row.events = [*(row.events or []), *events]

    async def set_feedback(self, w: Who, message_id: str, value: int | None) -> bool:
        """Thumbs up/down on a message.

        Returns:
            Whether the message exists for this owner.
        """
        async with self.db.session() as s:
            q = sa.update(m.Message).where(
                m.Message.id == message_id,
                m.Message.application_id == w.application_id,
                m.Message.subject == w.subject,
            )
            return (_rowcount(await s.execute(q.values(feedback=value)))) > 0


class SummaryRepository(_Repo):
    """The summaries that stand in for conversations' older messages (context compaction)."""

    async def get(self, w: Who, session_id: str) -> m.ConversationSummary | None:
        """A conversation's summary.

        Returns:
            The row, or None.
        """
        async with self.db.read() as s:
            q = sa.select(m.ConversationSummary).where(
                m.ConversationSummary.session_id == session_id,
                m.ConversationSummary.application_id == w.application_id,
                m.ConversationSummary.subject == w.subject,
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def save(
        self,
        w: Who,
        session_id: str,
        thread_id: str,
        *,
        up_to_position: int,
        up_to_message_id: str,
        summary: str,
        messages: int,
        model: str,
    ) -> bool:
        """Write or move forward a conversation's summary.

        A summary never goes back: when another compaction already covers this position (another
        instance, a background one), nothing changes.

        Args:
            w: The owner.
            session_id: The conversation.
            thread_id: Its thread.
            up_to_position: The position of the last message the summary covers.
            up_to_message_id: That message's id.
            summary: The text.
            messages: How many messages this compaction folded in (added to the total).
            model: The model that wrote it.

        Returns:
            Whether it was written.
        """
        now = utcnow()
        async with self.db.session() as s:
            q = sa.select(m.ConversationSummary).where(
                m.ConversationSummary.session_id == session_id
            )
            row = (await s.execute(q)).scalar_one_or_none()
            if row is None:
                s.add(
                    m.ConversationSummary(
                        session_id=session_id,
                        thread_id=thread_id,
                        application_id=w.application_id,
                        subject=w.subject,
                        up_to_position=up_to_position,
                        up_to_message_id=up_to_message_id,
                        summary=summary,
                        messages=messages,
                        compactions=1,
                        model=model[:200],
                        created_at=now,
                        updated_at=now,
                    )
                )
                return True
            if row.application_id != w.application_id or row.subject != w.subject:
                return False
            if row.up_to_position >= up_to_position:
                return False
            row.up_to_position = up_to_position
            row.up_to_message_id = up_to_message_id
            row.summary = summary
            row.messages = (row.messages or 0) + messages
            row.compactions = (row.compactions or 0) + 1
            row.model = model[:200]
            row.updated_at = now
            return True


class TurnRepository(_Repo):
    """Turns and their timings."""

    async def start(self, w: Who, session_id: str, mode: str, turn_id: str) -> None:
        """Record a turn start."""
        async with self.db.write() as s:
            s.add(
                m.Turn(
                    id=turn_id,
                    session_id=session_id,
                    application_id=w.application_id,
                    subject=w.subject,
                    mode=mode,
                )
            )

    async def count(self, session_id: str) -> int:
        """How many turns a conversation has had.

        Returns:
            The count.
        """
        async with self.db.read() as s:
            q = (
                sa
                .select(sa.func.count())
                .select_from(m.Turn)
                .where(m.Turn.session_id == session_id)
            )
            return int((await s.execute(q)).scalar_one())

    async def finish(self, turn_id: str, status: str, reason: str | None, timings: dict) -> None:
        """Record a turn's outcome."""
        async with self.db.write() as s:
            q = sa.update(m.Turn).where(m.Turn.id == turn_id)
            await s.execute(
                q.values(status=status, reason=reason, timings=timings, ended_at=utcnow())
            )

    async def stats(
        self,
        application_id: str,
        *,
        start: datetime,
        end: datetime,
        tag: str | None = None,
        agent: str | None = None,
        environment: str | None = environments.PRODUCTION,
        limit: int = 20_000,
    ) -> dict[str, Any]:
        """Turns of a period.

        How many, how many a fallback model answered, and the median time to the first word.

        Returns:
            turns, fallbackTurns, medianFirstTokenMs (None without data).
        """
        t, sess = m.Turn, m.Session
        q = (
            sa
            .select(t.timings, sess.tags)
            .join(sess, sess.id == t.session_id, isouter=True)
            .where(t.application_id == application_id, t.started_at >= start, t.started_at < end)
            .order_by(t.started_at.desc())
            .limit(limit)
        )
        if agent:
            q = q.where(sess.agent_name == agent)
        if environment:
            q = q.where(sa.func.coalesce(sess.environment, environments.PRODUCTION) == environment)
        async with self.db.session() as s:
            rows = (await s.execute(q)).all()
        if tag:
            rows = [r for r in rows if tag in (r[1] or [])]
        firsts = sorted(
            int(r[0]["firstTokenMs"])
            for r in rows
            if isinstance((r[0] or {}).get("firstTokenMs"), int)
        )
        median = firsts[len(firsts) // 2] if firsts else None
        return {
            "turns": len(rows),
            "fallbackTurns": sum(1 for r in rows if (r[0] or {}).get("fallback")),
            "medianFirstTokenMs": median,
        }

    async def add_timing(self, turn_id: str, key: str, value: Any) -> None:
        """Add a timing reported later (e.g. first audio played by the client)."""
        async with self.db.session() as s:
            t = await s.get(m.Turn, turn_id)
            if t:
                t.timings = {**(t.timings or {}), key: value}


class EventRepository(_Repo):
    """Persisted events, for replay."""

    async def append(self, session_id: str, rows: list[dict[str, Any]]) -> None:
        """Store events and record the last one's number on the session, in one transaction."""
        if not rows:
            return
        async with self.db.session() as s:
            q = sa.update(m.Session).where(m.Session.id == session_id)
            await s.execute(q.values(last_seq=rows[-1]["seq"], updated_at=utcnow()))
            s.add_all([
                m.Event(
                    session_id=session_id,
                    turn_id=r.get("turnId"),
                    seq=r["seq"],
                    type=r["type"],
                    payload=r,
                )
                for r in rows
            ])

    async def after(self, session_id: str, seq: int, limit: int = 2000) -> list[dict[str, Any]]:
        """Events after a sequence number.

        Returns:
            Event payloads in order.
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.Event.payload)
                .where(m.Event.session_id == session_id, m.Event.seq > seq)
                .order_by(m.Event.seq)
                .limit(limit)
            )
            return list((await s.execute(q)).scalars().all())

    async def before_turn(self, session_id: str, turn_id: str) -> int | None:
        """The last event number before a turn's first stored event.

        Returns:
            It, or None when the turn has no stored event yet.
        """
        async with self.db.read() as s:
            q = sa.select(sa.func.min(m.Event.seq)).where(
                m.Event.session_id == session_id, m.Event.turn_id == turn_id
            )
            first = (await s.execute(q)).scalar_one()
        return None if first is None else int(first) - 1

    async def max_seq(self, session_id: str) -> int:
        """The last event number of a session.

        Returns:
            0 when there are none.
        """
        async with self.db.read() as s:
            q = sa.select(sa.func.coalesce(sa.func.max(m.Event.seq), 0)).where(
                m.Event.session_id == session_id
            )
            return int((await s.execute(q)).scalar_one())


class PendingRepository(_Repo):
    """Confirmations waiting for the user."""

    async def open(self, w: Who, session_id: str) -> m.PendingAction | None:
        """The open confirmation of a conversation, if any.

        Returns:
            The pending action or None.
        """
        async with self.db.read() as s:
            p = m.PendingAction
            q = (
                sa
                .select(p)
                .where(
                    p.session_id == session_id,
                    p.application_id == w.application_id,
                    p.subject == w.subject,
                    p.status == "open",
                    sa.or_(p.expires_at.is_(None), p.expires_at > utcnow()),
                )
                .order_by(p.created_at.desc())
                .limit(1)
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def create(
        self, w: Who, session_id: str, state: dict[str, Any], ttl_seconds: int | None = None
    ) -> str:
        """Open a confirmation (short-lived when the application keeps conversations itself).

        Returns:
            Its id (the action id the client confirms).
        """
        async with self.db.session() as s:
            p = m.PendingAction(
                id=new_id(),
                session_id=session_id,
                application_id=w.application_id,
                subject=w.subject,
                state=state,
                expires_at=utcnow() + timedelta(seconds=ttl_seconds) if ttl_seconds else None,
            )
            s.add(p)
            return p.id

    async def purge(self) -> int:
        """Delete expired or closed short-lived confirmations.

        Returns:
            How many were deleted.
        """
        async with self.db.session() as s:
            p = m.PendingAction
            q = sa.delete(p).where(
                p.expires_at.is_not(None), sa.or_(p.expires_at <= utcnow(), p.status != "open")
            )
            return _rowcount(await s.execute(q))

    async def take(self, w: Who, pending_id: str, status: str) -> bool:
        """Close an open, unexpired confirmation once (approved, rejected, superseded).

        Returns:
            False when it was already closed, expired or not this subject's: nothing may run.
        """
        async with self.db.session() as s:
            p = m.PendingAction
            q = sa.update(p).where(
                p.id == pending_id,
                p.application_id == w.application_id,
                p.subject == w.subject,
                p.status == "open",
                sa.or_(p.expires_at.is_(None), p.expires_at > utcnow()),
            )
            return _rowcount(await s.execute(q.values(status=status))) == 1


class UsageRepository(_Repo):
    """Usage records: what was spent, by whom, on what."""

    async def record(self, w: Who, tags: list[str], **fields: Any) -> bool:
        """Record a cost, under the environment being served.

        With ``dedup_key`` in the fields, a record with the same key already written means this
        call was recorded before (a durable step's replay): nothing is written.

        Returns:
            Whether a record was written.
        """
        key = fields.get("dedup_key")
        # Without a key the record is one INSERT: one round trip, with no transaction around it.
        async with self.db.session() if key is not None else self.db.write() as s:
            if key is not None:
                q = sa.select(m.UsageRecord.id).where(m.UsageRecord.dedup_key == key)
                if (await s.execute(q)).scalar_one_or_none() is not None:
                    return False
            s.add(
                m.UsageRecord(
                    id=new_id(),
                    application_id=w.application_id,
                    subject=w.subject,
                    tags=tags_key(tags),
                    **{"environment": environments.current(), **fields},
                )
            )
            return True

    async def code_calls(self, w: Who, since: datetime) -> int:
        """Sandbox calls (usage of kind ``code``) of a subject since a time.

        Returns:
            How many.
        """
        u = m.UsageRecord
        where = [
            u.application_id == w.application_id,
            u.subject == w.subject,
            u.kind == "code",
            u.created_at >= since,
        ]
        async with self.db.session() as s:
            q = sa.select(sa.func.count()).select_from(u).where(*where)
            return int((await s.execute(q)).scalar_one())

    async def code_conversations(
        self,
        w: Who,
        since: datetime,
        *,
        model: str,
        before: datetime,
        besides: str | None = None,
    ) -> list[str]:
        """A subject's conversations that used the sandbox since a time, least recently first.

        Sandbox calls are usage of kind ``code`` with the sandbox's model. Left out: ``besides``
        (the conversation asking) and the conversations whose last use is ``before`` or later.

        Returns:
            Conversation ids.
        """
        u = m.UsageRecord
        last = sa.func.max(u.created_at)
        q = (
            sa
            .select(u.session_id)
            .where(
                u.application_id == w.application_id,
                u.subject == w.subject,
                u.kind == "code",
                u.model == model,
                u.created_at >= since,
                u.session_id.is_not(None),
                *([u.session_id != besides] if besides else []),
            )
            .group_by(u.session_id)
            .having(last < before)
            .order_by(last, u.session_id)
            .limit(50)
        )
        async with self.db.session() as s:
            return [str(r) for r in (await s.execute(q)).scalars()]

    async def spend(self, w: Who, now: datetime) -> dict[str, float]:
        """Spend in USD this UTC month and today, for the application and for the subject.

        Returns:
            appMonthUsd, appDayUsd, subjectMonthUsd, subjectDayUsd.
        """
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        u = m.UsageRecord
        mine = u.subject == w.subject
        today = u.created_at >= day
        zero = sa.literal(0)
        cols = (
            sa.func.coalesce(sa.func.sum(u.cost_micro_usd), 0),
            sa.func.coalesce(sa.func.sum(sa.case((today, u.cost_micro_usd), else_=zero)), 0),
            sa.func.coalesce(sa.func.sum(sa.case((mine, u.cost_micro_usd), else_=zero)), 0),
            sa.func.coalesce(
                sa.func.sum(sa.case((sa.and_(mine, today), u.cost_micro_usd), else_=zero)), 0
            ),
        )
        async with self.db.session() as s:
            # Evals are capped by the application's eval budget, never by the caps of its users.
            q = sa.select(*cols).where(
                u.application_id == w.application_id, u.created_at >= month, u.kind != "eval"
            )
            row = (await s.execute(q)).one()
        keys = ("appMonthUsd", "appDayUsd", "subjectMonthUsd", "subjectDayUsd")
        return {k: int(v) / 1e6 for k, v in zip(keys, row, strict=True)}

    async def window_spend(
        self, w: Who, windows: dict[str, tuple[datetime, bool]]
    ) -> dict[str, float]:
        """Spend in USD since each window's start, for the application or for the subject.

        Args:
            w: The application and the subject.
            windows: Name to (start, subject only). Evals are left out: they have their own
                budget.

        Returns:
            Name to USD.
        """
        if not windows:
            return {}
        u = m.UsageRecord
        mine = u.subject == w.subject
        zero = sa.literal(0)
        names = list(windows)
        cols = []
        for name in names:
            start, own = windows[name]
            cond = sa.and_(mine, u.created_at >= start) if own else u.created_at >= start
            cols.append(
                sa.func.coalesce(sa.func.sum(sa.case((cond, u.cost_micro_usd), else_=zero)), 0)
            )
        first = min(start for start, _ in windows.values())
        async with self.db.read() as s:
            q = sa.select(*cols).where(
                u.application_id == w.application_id, u.created_at >= first, u.kind != "eval"
            )
            row = (await s.execute(q)).one()
        return {k: int(v) / 1e6 for k, v in zip(names, row, strict=True)}

    async def top_subject_spend(
        self, application_id: str, start: datetime, exclude: tuple[str, ...] = ()
    ) -> float:
        """The most any one subject spent since ``start``, in USD (evals and prefixes left out).

        Returns:
            USD, 0 when nobody spent anything.
        """
        u = m.UsageRecord
        total = sa.func.sum(u.cost_micro_usd)
        q = sa.select(total).where(
            u.application_id == application_id, u.created_at >= start, u.kind != "eval"
        )
        for prefix in exclude:
            q = q.where(sa.not_(u.subject.startswith(prefix)))
        q = q.group_by(u.subject).order_by(total.desc()).limit(1)
        async with self.db.session() as s:
            value = (await s.execute(q)).scalar()
        return int(value or 0) / 1e6

    async def eval_spend(self, application_id: str, now: datetime) -> float:
        """What the application's evals spent this UTC month, in USD.

        Returns:
            The spend.
        """
        month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        u = m.UsageRecord
        async with self.db.session() as s:
            q = sa.select(sa.func.coalesce(sa.func.sum(u.cost_micro_usd), 0)).where(
                u.application_id == application_id, u.created_at >= month, u.kind == "eval"
            )
            return int((await s.execute(q)).scalar_one()) / 1e6

    async def report(
        self,
        application_id: str,
        *,
        start: datetime,
        end: datetime,
        group_by: list[str],
        subject: str | None = None,
        tag: str | None = None,
        agent: str | None = None,
        environment: str | None = environments.PRODUCTION,
    ) -> list[dict[str, Any]]:
        """Usage grouped by subject, agent, kind, model and/or day (tags are filters).

        ``environment`` None counts them all.

        Returns:
            One row per group: the group keys, costUsd, inputTokens (cached ones included),
            outputTokens, cacheReadTokens, cacheWriteTokens, characters, audioMs, textUnits (the
            injection classifier's billed text units, usage kind ``guard``), calls.
        """
        u = m.UsageRecord
        guard = u.kind == "guard"
        zero = sa.literal(0)
        keys: dict[str, Any] = {
            "subject": u.subject,
            "agent": u.agent_name,
            "kind": u.kind,
            "model": u.model,
            "day": sa.func.substring(sa.cast(u.created_at, sa.String(40)), 1, 10),
            "tags": u.tags,
        }
        groups = [(g, keys[g]) for g in group_by if g in keys]
        q = sa.select(
            *[col.label(g) for g, col in groups],
            sa.func.coalesce(sa.func.sum(u.cost_micro_usd), 0).label("cost"),
            # A guard record's input_tokens are text units, not tokens.
            sa.func.coalesce(sa.func.sum(sa.case((guard, zero), else_=u.input_tokens)), 0).label(
                "input_tokens"
            ),
            sa.func.coalesce(sa.func.sum(sa.case((guard, u.input_tokens), else_=zero)), 0).label(
                "text_units"
            ),
            sa.func.coalesce(sa.func.sum(u.output_tokens), 0).label("output_tokens"),
            sa.func.coalesce(sa.func.sum(u.cache_read_tokens), 0).label("cache_read_tokens"),
            sa.func.coalesce(sa.func.sum(u.cache_write_tokens), 0).label("cache_write_tokens"),
            sa.func.coalesce(sa.func.sum(u.characters), 0).label("characters"),
            sa.func.coalesce(sa.func.sum(u.audio_ms), 0).label("audio_ms"),
            sa.func.count().label("calls"),
        ).where(u.application_id == application_id, u.created_at >= start, u.created_at < end)
        if subject:
            q = q.where(u.subject == subject)
        if agent:
            q = q.where(u.agent_name == agent)
        if tag:
            q = q.where(u.tags.like(f"%,{tag.replace(',', ' ')},%"))
        if environment:
            q = q.where(u.environment == environment)
        if groups:
            q = q.group_by(*[col for _, col in groups]).order_by(*[col for _, col in groups])
        async with self.db.session() as s:
            rows = (await s.execute(q)).mappings().all()
        return [
            {
                **{g: _tags(r[g]) if g == "tags" else r[g] for g, _ in groups},
                "costUsd": int(r["cost"]) / 1e6,
                "inputTokens": int(r["input_tokens"]),
                "outputTokens": int(r["output_tokens"]),
                "cacheReadTokens": int(r["cache_read_tokens"]),
                "cacheWriteTokens": int(r["cache_write_tokens"]),
                "characters": int(r["characters"]),
                "audioMs": int(r["audio_ms"]),
                "textUnits": int(r["text_units"]),
                "calls": int(r["calls"]),
            }
            for r in rows
        ]

    async def count_test(self, application_id: str, start: datetime, end: datetime) -> int:
        """An application's calls in ``test`` in a period.

        Returns:
            How many.
        """
        u = m.UsageRecord
        q = sa.select(sa.func.count()).where(
            u.application_id == application_id,
            u.environment == environments.TEST,
            u.created_at >= start,
            u.created_at < end,
        )
        async with self.db.read() as s:
            return int((await s.execute(q)).scalar_one())

    async def subjects_and_tags(
        self,
        application_id: str,
        *,
        start: datetime,
        end: datetime,
        tag: str | None = None,
        agent: str | None = None,
        environment: str | None = environments.PRODUCTION,
    ) -> tuple[int, list[str]]:
        """How many subjects spent in a period, and every tag seen in it.

        Returns:
            (subjects, sorted tags).
        """
        u = m.UsageRecord
        where = [u.application_id == application_id, u.created_at >= start, u.created_at < end]
        if agent:
            where.append(u.agent_name == agent)
        if environment:
            where.append(u.environment == environment)
        tagged = [*where, u.tags.like(f"%,{tag.replace(',', ' ')},%")] if tag else where
        async with self.db.session() as s:
            subjects = (
                await s.execute(sa.select(sa.func.count(sa.distinct(u.subject))).where(*tagged))
            ).scalar_one()
            keys = (await s.execute(sa.select(u.tags).where(*where).distinct())).scalars().all()
        return int(subjects or 0), sorted({t for k in keys for t in _tags(k)})


class PromptRepository(_Repo):
    """Versioned prompts of an application."""

    async def put(
        self,
        application_id: str,
        name: str,
        text: str,
        *,
        parameters: dict[str, Any] | None = None,
        description: str = "",
        data: dict[str, Any] | None = None,
        template_syntax: str = "handlebars",
    ) -> int:
        """Store a new version of a prompt (no-op when nothing changed).

        Args:
            application_id: Owner application.
            name: Prompt name.
            text: The text (a template for a module).
            parameters: A module's parameter schema; None for a plain prompt.
            description: What the prompt is for.
            data: A module's static lookup table.
            template_syntax: The text's syntax (``legacy`` only for versions saved before
                Handlebars).

        Returns:
            The version number.
        """
        async with self.db.session() as s:
            p = m.PromptRecord
            q = (
                sa
                .select(p)
                .where(p.application_id == application_id, p.name == name)
                .order_by(p.version.desc())
                .limit(1)
            )
            last = (await s.execute(q)).scalar_one_or_none()
            if (
                last
                and last.text == text
                and last.parameters == parameters
                and (last.description or "") == description
                and last.data == data
                and last.template_syntax == template_syntax
            ):
                return last.version
            version = (last.version if last else 0) + 1
            s.add(
                p(
                    id=new_id(),
                    application_id=application_id,
                    prompt_id=(last.prompt_id if last and last.prompt_id else new_id()),
                    name=name,
                    version=version,
                    text=text,
                    parameters=parameters,
                    description=description,
                    data=data,
                    template_syntax=template_syntax,
                )
            )
            return version

    async def get(
        self, application_id: str, name: str, version: int | None = None
    ) -> m.PromptRecord | None:
        """A prompt version (the latest when version is None).

        Returns:
            The record or None.
        """
        async with self.db.session() as s:
            p = m.PromptRecord
            q = sa.select(p).where(p.application_id == application_id, p.name == name)
            q = q.where(p.version == version) if version else q.order_by(p.version.desc()).limit(1)
            return (await s.execute(q)).scalar_one_or_none()

    async def name_of(self, application_id: str, ref: str) -> str | None:
        """The current name of a prompt given its name or its stable id.

        Returns:
            The name, or None.
        """
        async with self.db.session() as s:
            p = m.PromptRecord
            for column in (p.name, p.prompt_id):
                q = sa.select(p.name).where(p.application_id == application_id, column == ref)
                found = (await s.execute(q.limit(1))).scalar_one_or_none()
                if found:
                    return found
            return None

    async def all(self, application_id: str) -> list[m.PromptRecord]:
        """Every version of every prompt.

        Returns:
            Records by name and version.
        """
        async with self.db.session() as s:
            p = m.PromptRecord
            q = sa.select(p).where(p.application_id == application_id).order_by(p.name, p.version)
            return list((await s.execute(q)).scalars().all())

    async def delete(self, application_id: str, name: str) -> int:
        """Delete a prompt with every version (a system application's reset).

        Returns:
            How many versions were deleted.
        """
        async with self.db.session() as s:
            p = m.PromptRecord
            q = sa.delete(p).where(p.application_id == application_id, p.name == name)
            return _rowcount(await s.execute(q))


class VoiceRepository(_Repo):
    """The deployment's text-to-speech voice catalog."""

    async def put(self, provider: str, voice_id: str, **fields: Any) -> None:
        """Create or replace a voice."""
        async with self.db.session() as s:
            v = m.VoiceRecord
            await s.execute(sa.delete(v).where(v.provider == provider, v.voice_id == voice_id))
            s.add(v(id=new_id(), provider=provider, voice_id=voice_id, **fields))

    async def get(self, provider: str, voice_id: str) -> m.VoiceRecord | None:
        """One voice of the catalogue.

        Returns:
            The record, or None.
        """
        async with self.db.session() as s:
            v = m.VoiceRecord
            q = sa.select(v).where(v.provider == provider, v.voice_id == voice_id)
            return (await s.execute(q)).scalars().first()

    async def all(self, language: str | None = None) -> list[m.VoiceRecord]:
        """Voices, optionally for one language.

        Returns:
            Records by provider and name.
        """
        async with self.db.session() as s:
            v = m.VoiceRecord
            q = sa.select(v).order_by(v.provider, v.name)
            if language:
                q = q.where(v.language == language)
            return list((await s.execute(q)).scalars().all())


class BugReportRepository(_Repo):
    """Problems reported from sessions."""

    async def add(
        self, w: Who, session_id: str | None, description: str, context: dict[str, Any]
    ) -> str:
        """Store a report.

        Returns:
            Its id.
        """
        async with self.db.session() as s:
            r = m.BugReport(
                id=new_id(),
                application_id=w.application_id,
                subject=w.subject,
                session_id=session_id,
                description=description,
                context=context,
            )
            s.add(r)
            return r.id

    async def all(self, application_id: str, limit: int = 100) -> list[m.BugReport]:
        """Recent reports of an application.

        Returns:
            Records, newest first.
        """
        async with self.db.session() as s:
            r = m.BugReport
            q = (
                sa
                .select(r)
                .where(r.application_id == application_id)
                .order_by(r.created_at.desc())
                .limit(limit)
            )
            return list((await s.execute(q)).scalars().all())


class GrantRepository(_Repo):
    """Explicit grants and revocations of an application (everything else follows defaults)."""

    async def all(self, application_id: str) -> list[m.Grant]:
        """The application's overrides.

        Returns:
            Rows by kind and name.
        """
        async with self.db.read() as s:
            g = m.Grant
            q = sa.select(g).where(g.application_id == application_id).order_by(g.kind, g.name)
            return list((await s.execute(q)).scalars().all())

    async def change(
        self, application_id: str, changes: list[tuple[str, str, Any]], by: str = ""
    ) -> None:
        """Set overrides, or reset them to the default (value None), in one transaction."""
        async with self.db.session() as s:
            g = m.Grant
            for kind, name, value in changes:
                same = (g.application_id == application_id, g.kind == kind, g.name == name)
                await s.execute(sa.delete(g).where(*same))
                if value is not None:
                    s.add(
                        g(
                            id=new_id(),
                            application_id=application_id,
                            kind=kind,
                            name=name,
                            value=value,
                            updated_at=utcnow(),
                            updated_by=by[:80],
                        )
                    )
                await s.flush()

    async def replace(
        self, application_id: str, overrides: dict[tuple[str, str], Any], by: str = ""
    ) -> bool:
        """Make the overrides exactly these (the config file's ``grants:``).

        Returns:
            Whether anything changed.
        """
        current = {(r.kind, r.name): r.value for r in await self.all(application_id)}
        if current == overrides:
            return False
        changes = [(k, n, None) for (k, n) in current if (k, n) not in overrides]
        changes += [(k, n, v) for (k, n), v in overrides.items() if current.get((k, n)) != v]
        await self.change(application_id, changes, by)
        return True


class SecurityEventRepository(_Repo):
    """Security events of the guard (``evokai.guard``)."""

    async def add_many(self, rows: list[dict[str, Any]]) -> None:
        """Store events."""
        if not rows:
            return
        async with self.db.session() as s:
            s.add_all([m.SecurityEvent(**r) for r in rows])

    @staticmethod
    def _filters(
        application_id: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        control: str | None = None,
        rule: str | None = None,
        action: str | None = None,
        severity: str | None = None,
        agent: str | None = None,
        subject: str | None = None,
    ) -> list[Any]:
        e = m.SecurityEvent
        where: list[Any] = [e.application_id == application_id]
        if start is not None:
            where.append(e.created_at >= start)
        if end is not None:
            where.append(e.created_at < end)
        if control:
            where.append(
                e.control.like(f"{control}%") if control.endswith(".") else e.control == control
            )
        if rule:
            where.append(e.rule == rule)
        if action:
            where.append(e.action == action)
        if severity:
            where.append(e.severity == severity)
        if agent:
            where.append(e.agent_name == agent)
        if subject:
            where.append(e.subject == subject)
        return where

    async def query(
        self,
        application_id: str,
        *,
        limit: int = 100,
        before: datetime | None = None,
        **filters: Any,
    ) -> list[m.SecurityEvent]:
        """Events of an application, newest first.

        Returns:
            Events.
        """
        e = m.SecurityEvent
        where = self._filters(application_id, **filters)
        if before is not None:
            where.append(e.created_at < before)
        async with self.db.session() as s:
            q = sa.select(e).where(*where).order_by(e.created_at.desc(), e.id).limit(limit)
            return list((await s.execute(q)).scalars().all())

    async def summary(self, application_id: str, **filters: Any) -> dict[str, Any]:
        """Counts of a period by rule, control, action and severity.

        Returns:
            total, byRule (control, rule, count, blocked), byControl, byAction, bySeverity.
        """
        e = m.SecurityEvent
        where = self._filters(application_id, **filters)
        blocked = sa.func.sum(sa.case((e.action != "logged", 1), else_=0))
        async with self.db.session() as s:
            rows = (
                await s.execute(
                    sa
                    .select(e.control, e.rule, e.action, e.severity, sa.func.count(), blocked)
                    .where(*where)
                    .group_by(e.control, e.rule, e.action, e.severity)
                )
            ).all()
        by_rule: dict[tuple[str, str], dict[str, Any]] = {}
        by_control: dict[str, int] = {}
        by_action: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        total = 0
        for control, rule, action, severity, n, acted in rows:
            n, acted = int(n), int(acted or 0)
            total += n
            item = by_rule.setdefault(
                (control, rule), {"control": control, "rule": rule, "count": 0, "acted": 0}
            )
            item["count"] += n
            item["acted"] += acted
            by_control[control] = by_control.get(control, 0) + n
            by_action[action] = by_action.get(action, 0) + n
            by_severity[severity] = by_severity.get(severity, 0) + n
        return {
            "total": total,
            "byRule": sorted(by_rule.values(), key=lambda x: -x["count"]),
            "byControl": by_control,
            "byAction": by_action,
            "bySeverity": by_severity,
        }

    async def purge(self, default_ttl_days: int | None, now: datetime | None = None) -> int:
        """Delete events past their application's time to live (or the deployment default).

        Returns:
            How many were deleted.
        """
        now = now or utcnow()
        e = m.SecurityEvent
        deleted = 0
        async with self.db.session() as s:
            apps = (
                await s.execute(sa.select(m.Application.id, m.Application.security_event_ttl_days))
            ).all()
            for app_id, ttl in apps:
                days = column_of("security_event_ttl_days", ttl) or default_ttl_days
                if not days:
                    continue
                r = await s.execute(
                    sa.delete(e).where(
                        e.application_id == app_id, e.created_at < now - timedelta(days=int(days))
                    )
                )
                deleted += _rowcount(r)
        return deleted

    async def for_subject(self, w: Who) -> list[m.SecurityEvent]:
        """A subject's events (export).

        Returns:
            Events, oldest first.
        """
        e = m.SecurityEvent
        async with self.db.session() as s:
            q = sa.select(e).where(e.application_id == w.application_id, e.subject == w.subject)
            return list((await s.execute(q.order_by(e.created_at))).scalars().all())

    async def forget_subject(self, w: Who) -> int:
        """De-identify a subject's events (right to be forgotten): counts stay, the person goes.

        Returns:
            How many events were changed.
        """
        e = m.SecurityEvent
        async with self.db.session() as s:
            r = await s.execute(
                sa
                .update(e)
                .where(e.application_id == w.application_id, e.subject == w.subject)
                .values(subject=None, session_id=None, turn_id=None, snippet="", details={})
            )
            return _rowcount(r)


SYSTEM_AUDIT_MIN_DAYS = 30
"""The shortest a system application keeps its audit log: no less than its conversations at most
(``evokai.assistant.privacy.MAX_TTL_DAYS``)."""


class AuditRepository(_Repo):
    """The audit log of changes."""

    keys: Any = None
    """The keys of the hash chain (``evokai.audit_chain.Keys``), set by the services."""

    async def add(self, **fields: Any) -> None:
        """Write an entry, at the end of its application's hash chain.

        Raises:
            IntegrityError: Other copies began the same chain at every attempt.
        """
        from evokai import audit_chain

        if self.keys is None:
            async with self.db.session() as s:
                s.add(m.AuditEntry(id=new_id(), at=utcnow(), **fields))
            return
        for attempt in range(4):
            try:
                async with self.db.session() as s:
                    await audit_chain.append(s, self.keys, fields)
                return
            except IntegrityError:  # another copy began the same chain at the same moment
                if attempt == 3:
                    raise

    async def verify(self, application_id: str | None, expect: str | None = None) -> Any:
        """Check an application's hash chain (None: the deployment's).

        Returns:
            The report (``evokai.audit_chain.Report``).
        """
        from evokai import audit_chain

        return await audit_chain.verify(self.db, self.keys, application_id, expect)

    async def forget(self, actor: str, by: str) -> int:
        """Erase who made some changes and from where; what was changed stays.

        Returns:
            How many entries.
        """
        from evokai import audit_chain

        chains = await audit_chain.chains_of(self.db, actor)
        async with self.db.session() as s:
            return await audit_chain.forget(s, self.keys, chains, actor, by)

    async def query(
        self,
        application_id: str | None,
        *,
        everything: bool = False,
        action: str | None = None,
        actor: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        before: datetime | None = None,
        limit: int = 100,
        target: str | None = None,
    ) -> list[m.AuditEntry]:
        """Entries, newest first: of one application, or every entry (``everything``).

        ``action`` ending in ``.`` is a prefix (``agent.``); ``actor`` and ``target`` match a part
        of it.

        Returns:
            Entries.
        """
        a = m.AuditEntry
        where: list[Any] = []
        if not everything:
            where.append(a.application_id == application_id)
        elif application_id:
            where.append(a.application_id == application_id)
        if action:
            where.append(
                a.action.like(f"{action}%") if action.endswith(".") else a.action == action
            )
        if actor:
            where.append(a.actor.like(f"%{actor}%"))
        if target:
            where.append(a.target.like(f"%{target}%"))
        if start is not None:
            where.append(a.at >= start)
        if end is not None:
            where.append(a.at < end)
        if before is not None:
            where.append(a.at < before)
        async with self.db.session() as s:
            q = sa.select(a).where(*where).order_by(a.at.desc(), a.id).limit(limit)
            return list((await s.execute(q)).scalars().all())

    async def purge(self, default_ttl_days: int | None, now: datetime | None = None) -> int:
        """Delete entries past their application's time to live (deployment entries: the default).

        A system application keeps its entries ``SYSTEM_AUDIT_MIN_DAYS`` at least, whatever the
        deployment's default: its owners' inspections of people's conversations live there, and
        their authors must see them as long as the conversations exist.

        Returns:
            How many were deleted.
        """
        from evokai import audit_chain

        now = now or utcnow()
        a = m.AuditEntry
        deleted = 0
        async with self.db.read() as s:
            apps = (
                await s.execute(
                    sa.select(m.Application.id, m.Application.audit_ttl_days, m.Application.system)
                )
            ).all()
        for app_id, ttl, system in [*apps, (None, None, False)]:
            days = (app_id and column_of("audit_ttl_days", ttl)) or default_ttl_days
            if not days:
                continue
            if system:
                days = max(int(days), SYSTEM_AUDIT_MIN_DAYS)
            cutoff = now - timedelta(days=int(days))
            # A transaction for each: a chain is held only while its own entries are deleted.
            if self.keys is not None:
                if await audit_chain.outlived(self.db, app_id, cutoff):
                    async with self.db.session() as s:
                        deleted += await audit_chain.trim(s, self.keys, app_id, cutoff)
                continue
            owner = a.application_id.is_(None) if app_id is None else a.application_id == app_id
            async with self.db.session() as s:
                old = (owner, a.at < cutoff, a.chain_seq.is_(None))
                deleted += _rowcount(await s.execute(sa.delete(a).where(*old)))
        return deleted


class ConsoleUserRepository(_Repo):
    """People who signed in to the console with single sign-on."""

    async def by_subject(self, issuer: str, sub: str) -> m.ConsoleUser | None:
        """Who a provider's id is.

        Returns:
            The user, or None when they never signed in.
        """
        u = m.ConsoleUser
        async with self.db.session() as s:
            q = sa.select(u).where(u.issuer == issuer, u.sub == sub)
            return (await s.execute(q)).scalar_one_or_none()

    async def signed_in(
        self,
        issuer: str,
        sub: str,
        email: str,
        name: str,
        roles: dict[str, str],
        *,
        object_id: str | None = None,
        verified_email: str | None = None,
    ) -> m.ConsoleUser:
        """Record a sign-in (creating the user the first time).

        Args:
            issuer: The provider.
            sub: Who they are for it.
            email: Their e-mail, verified or not.
            name: Their name.
            roles: The roles of this sign-in.
            object_id: Microsoft's id of the person, when it says one.
            verified_email: The e-mail, when the provider says it is verified.

        Returns:
            The user.
        """
        async with self.db.session() as s:
            q = sa.select(m.ConsoleUser).where(
                m.ConsoleUser.issuer == issuer, m.ConsoleUser.sub == sub
            )
            user = (await s.execute(q)).scalar_one_or_none()
            if user is None:
                user = m.ConsoleUser(id=new_id(), issuer=issuer, sub=sub, created_at=utcnow())
                s.add(user)
            user.email, user.name, user.roles = email[:320], name[:200], roles
            user.object_id, user.verified_email = object_id, verified_email
            user.last_login_at = utcnow()
            await s.flush()
            s.expunge(user)
            return user

    async def no_roles(self, user_id: str) -> None:
        """Take the roles of their last sign-in away from a user."""
        u = m.ConsoleUser
        async with self.db.session() as s:
            await s.execute(sa.update(u).where(u.id == user_id).values(roles={}))

    async def get(self, user_id: str) -> m.ConsoleUser | None:
        """A user.

        Returns:
            The user or None.
        """
        async with self.db.session() as s:
            return await s.get(m.ConsoleUser, user_id)

    async def all(self) -> list[m.ConsoleUser]:
        """Every user, most recent sign-in first.

        Returns:
            Users.
        """
        async with self.db.session() as s:
            q = sa.select(m.ConsoleUser).order_by(m.ConsoleUser.last_login_at.desc())
            return list((await s.execute(q)).scalars().all())

    async def set_disabled(self, user_id: str, disabled: bool) -> bool:
        """Disable or enable a user.

        Returns:
            Whether the user exists.
        """
        async with self.db.session() as s:
            r = await s.execute(
                sa
                .update(m.ConsoleUser)
                .where(m.ConsoleUser.id == user_id)
                .values(disabled=disabled)
            )
            return _rowcount(r) > 0


class ConsoleSettingRepository(_Repo):
    """Deployment settings changed from the console."""

    async def get(self, key: str) -> dict[str, Any] | None:
        """A setting.

        Returns:
            Its value, or None when not set.
        """
        async with self.db.session() as s:
            row = await s.get(m.ConsoleSetting, key)
            return dict(row.value) if row else None

    async def put(self, key: str, value: dict[str, Any], by: str) -> None:
        """Set a setting."""
        async with self.db.session() as s:
            row = await s.get(m.ConsoleSetting, key)
            if row is None:
                s.add(
                    m.ConsoleSetting(key=key, value=value, updated_at=utcnow(), updated_by=by[:200])
                )
            else:
                row.value, row.updated_at, row.updated_by = value, utcnow(), by[:200]

    async def delete(self, key: str) -> bool:
        """Remove a setting.

        Returns:
            Whether it was set.
        """
        async with self.db.session() as s:
            r = await s.execute(sa.delete(m.ConsoleSetting).where(m.ConsoleSetting.key == key))
            return _rowcount(r) > 0

    async def turn(self, key: str, every: timedelta) -> bool:
        """Take the turn of a job that one instance runs, at most once per interval.

        The row's date is when the turn was last taken; of several instances that ask together
        one gets it.

        Returns:
            Whether this instance runs the job now.
        """
        c, now = m.ConsoleSetting, utcnow()
        async with self.db.session() as s:
            r = await s.execute(
                sa
                .update(c)
                .where(
                    c.key == key,
                    # A date in the future was written by a clock that was wrong.
                    sa.or_(c.updated_at <= now - every, c.updated_at > now + every),
                )
                .values(updated_at=now)
            )
            if _rowcount(r):
                return True
            if await s.get(c, key) is not None:
                return False
        try:
            async with self.db.session() as s:
                s.add(c(key=key, value={}, updated_at=now))
        except IntegrityError:
            return False
        return True


class PolicyRepository(_Repo):
    """Versions and tests of policies.

    The owner is ``system`` for the system policy, else the application's id.
    """

    async def add_version(
        self, owner_id: str, content: dict[str, Any], by: str, note: str | None = None
    ) -> m.PolicyVersion | None:
        """Write a new version (the system policy's; an application's is written by its update).

        Returns:
            The new version, or None when the content is the latest's.
        """
        async with self.db.session() as s:
            return await _add_version(s, owner_id, content, by, note)

    async def latest(self, owner_id: str) -> m.PolicyVersion | None:
        """The latest version of a policy.

        Returns:
            The version, or None when it has none.
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.PolicyVersion)
                .where(m.PolicyVersion.owner_id == owner_id)
                .order_by(m.PolicyVersion.number.desc())
                .limit(1)
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def versions(self, owner_id: str, limit: int = 200) -> list[m.PolicyVersion]:
        """A policy's versions, newest first.

        Returns:
            Versions.
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.PolicyVersion)
                .where(m.PolicyVersion.owner_id == owner_id)
                .order_by(m.PolicyVersion.number.desc())
                .limit(limit)
            )
            return list((await s.execute(q)).scalars().all())

    async def version(self, owner_id: str, number: int) -> m.PolicyVersion | None:
        """One version of a policy.

        Returns:
            The version or None.
        """
        async with self.db.session() as s:
            q = sa.select(m.PolicyVersion).where(
                m.PolicyVersion.owner_id == owner_id, m.PolicyVersion.number == number
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def tests(self, owner_id: str) -> list[m.PolicyTest]:
        """A policy's tests, by name.

        Returns:
            Tests.
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.PolicyTest)
                .where(m.PolicyTest.owner_id == owner_id)
                .order_by(m.PolicyTest.name)
            )
            return list((await s.execute(q)).scalars().all())

    async def test(self, owner_id: str, test_id: str) -> m.PolicyTest | None:
        """One test of a policy.

        Returns:
            The test or None.
        """
        async with self.db.session() as s:
            row = await s.get(m.PolicyTest, test_id)
            return row if row is not None and row.owner_id == owner_id else None

    async def by_name(self, owner_id: str, name: str) -> m.PolicyTest | None:
        """A test of a policy by name.

        Returns:
            The test or None.
        """
        async with self.db.session() as s:
            q = sa.select(m.PolicyTest).where(
                m.PolicyTest.owner_id == owner_id, m.PolicyTest.name == name
            )
            return (await s.execute(q)).scalar_one_or_none()

    async def put_test(self, owner_id: str, test_id: str | None, **fields: Any) -> m.PolicyTest:
        """Create a test (no id) or replace one.

        Returns:
            The test.
        """
        async with self.db.session() as s:
            row = await s.get(m.PolicyTest, test_id) if test_id else None
            if row is None or row.owner_id != owner_id:
                row = m.PolicyTest(id=new_id(), owner_id=owner_id, created_at=utcnow())
                s.add(row)
            for k, v in fields.items():
                setattr(row, k, v)
            row.updated_at = utcnow()
            await s.flush()
            return row

    async def delete_test(self, owner_id: str, test_id: str) -> bool:
        """Remove a test.

        Returns:
            Whether it existed.
        """
        async with self.db.session() as s:
            r = await s.execute(
                sa.delete(m.PolicyTest).where(
                    m.PolicyTest.id == test_id, m.PolicyTest.owner_id == owner_id
                )
            )
            return _rowcount(r) > 0


class ConsolePreferenceRepository(_Repo):
    """The console preferences of each console identity."""

    async def get(self, identity: str) -> m.ConsolePreferences | None:
        """The stored preferences of an identity.

        Returns:
            The row, or None when the identity never saved any.
        """
        async with self.db.session() as s:
            return await s.get(m.ConsolePreferences, identity)

    async def put(self, identity: str, value: dict[str, Any]) -> m.ConsolePreferences:
        """Store the preferences of an identity (replacing what it had).

        Returns:
            The row.
        """
        async with self.db.session() as s:
            row = await s.get(m.ConsolePreferences, identity)
            if row is None:
                row = m.ConsolePreferences(identity=identity, value=value, updated_at=utcnow())
                s.add(row)
            else:
                row.value, row.updated_at = value, utcnow()
            return row

    async def delete(self, identity: str) -> bool:
        """Forget the preferences of an identity.

        Returns:
            Whether it had any.
        """
        async with self.db.session() as s:
            r = await s.execute(
                sa.delete(m.ConsolePreferences).where(m.ConsolePreferences.identity == identity)
            )
            return _rowcount(r) > 0


class EvalRepository(_Repo):
    """Eval cases, runs and results of an application's agents."""

    async def cases(self, application_id: str, agent: str) -> list[m.EvalCase]:
        """The cases of an agent, by name.

        Returns:
            Cases.
        """
        async with self.db.session() as s:
            c = m.EvalCase
            q = (
                sa
                .select(c)
                .where(c.application_id == application_id, c.agent_name == agent)
                .order_by(c.name)
            )
            return list((await s.execute(q)).scalars().all())

    async def put_case(self, application_id: str, agent: str, name: str, **fields: Any) -> str:
        """Create or replace a case.

        Returns:
            Its id.
        """
        async with self.db.session() as s:
            c = m.EvalCase
            same = (c.application_id == application_id, c.agent_name == agent, c.name == name)
            row = (await s.execute(sa.select(c.id).where(*same))).scalar_one_or_none()
            if row:
                await s.execute(
                    sa.update(c).where(c.id == row).values(updated_at=utcnow(), **fields)
                )
                return row
            case_id = new_id()
            s.add(
                c(id=case_id, application_id=application_id, agent_name=agent, name=name, **fields)
            )
            return case_id

    async def describe_case(self, case_id: str, description: str) -> None:
        """Change a case's description."""
        async with self.db.session() as s:
            c = m.EvalCase
            await s.execute(sa.update(c).where(c.id == case_id).values(description=description))

    async def delete_case(self, application_id: str, agent: str, name: str) -> bool:
        """Remove a case (its past results stay with their runs).

        Returns:
            Whether it existed.
        """
        async with self.db.session() as s:
            c = m.EvalCase
            res = await s.execute(
                sa.delete(c).where(
                    c.application_id == application_id, c.agent_name == agent, c.name == name
                )
            )
            return _rowcount(res) > 0

    async def start_run(self, application_id: str, agent: str, **fields: Any) -> m.EvalRun:
        """Record a run that starts now.

        Returns:
            The run.
        """
        run = m.EvalRun(
            id=new_id(), application_id=application_id, agent_name=agent, status="running", **fields
        )
        async with self.db.session() as s:
            s.add(run)
        return run

    async def finish_run(self, run_id: str, status: str, summary: dict[str, Any]) -> None:
        """Close a run with its outcome."""
        async with self.db.session() as s:
            await s.execute(
                sa
                .update(m.EvalRun)
                .where(m.EvalRun.id == run_id)
                .values(status=status, summary=summary, ended_at=utcnow())
            )

    async def running(
        self, application_id: str, agent: str, suite: str = "cases"
    ) -> m.EvalRun | None:
        """The agent's run of a suite in progress, if any.

        Returns:
            The run or None.
        """
        async with self.db.session() as s:
            r = m.EvalRun
            q = sa.select(r).where(
                r.application_id == application_id,
                r.agent_name == agent,
                r.status == "running",
                r.suite == suite,
            )
            return (await s.execute(q)).scalars().first()

    async def interrupt_stale(self, before: datetime) -> int:
        """Mark runs left running by a stopped process as interrupted.

        Returns:
            How many.
        """
        async with self.db.session() as s:
            r = m.EvalRun
            res = await s.execute(
                sa
                .update(r)
                .where(r.status == "running", r.started_at < before)
                .values(status="interrupted", ended_at=utcnow())
            )
            return _rowcount(res)

    async def runs(
        self, application_id: str, agent: str, limit: int = 30, suite: str = "cases"
    ) -> list[m.EvalRun]:
        """An agent's runs of a suite, newest first.

        Returns:
            Runs.
        """
        async with self.db.session() as s:
            r = m.EvalRun
            q = (
                sa
                .select(r)
                .where(r.application_id == application_id, r.agent_name == agent, r.suite == suite)
                .order_by(r.started_at.desc())
                .limit(limit)
            )
            return list((await s.execute(q)).scalars().all())

    async def run(self, application_id: str, run_id: str) -> m.EvalRun | None:
        """One run of the application.

        Returns:
            The run or None.
        """
        async with self.db.session() as s:
            r = m.EvalRun
            q = sa.select(r).where(r.id == run_id, r.application_id == application_id)
            return (await s.execute(q)).scalar_one_or_none()

    async def add_result(self, run_id: str, **fields: Any) -> None:
        """Store a case's result."""
        async with self.db.session() as s:
            s.add(m.EvalResult(id=new_id(), run_id=run_id, **fields))

    async def results(self, run_id: str) -> list[m.EvalResult]:
        """A run's results in the order they were made.

        Returns:
            Results.
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.EvalResult)
                .where(m.EvalResult.run_id == run_id)
                .order_by(m.EvalResult.created_at, m.EvalResult.case_name)
            )
            return list((await s.execute(q)).scalars().all())


class TraceRepository(_Repo):
    """Traces of turns and server runs (``evokai.observability.tracing``)."""

    SUMMARY = (
        m.Trace.id,
        m.Trace.kind,
        m.Trace.session_id,
        m.Trace.subject_key,
        m.Trace.agent_name,
        m.Trace.agent_version,
        m.Trace.mode,
        m.Trace.status,
        m.Trace.reason,
        m.Trace.started_at,
        m.Trace.duration_ms,
        m.Trace.first_token_ms,
        m.Trace.model,
        m.Trace.fallback,
        m.Trace.input_tokens,
        m.Trace.output_tokens,
        m.Trace.cache_read_tokens,
        m.Trace.cache_write_tokens,
        m.Trace.model_calls,
        m.Trace.tool_calls,
        m.Trace.tool_errors,
        m.Trace.guard_events,
        m.Trace.error,
        m.Trace.feedback,
        m.Trace.cost_micro_usd,
        m.Trace.content,
        m.Trace.environment,
    )
    """The columns of a list (everything but the spans)."""

    async def add(self, row: dict[str, Any]) -> None:
        """Store a finished trace (a feedback given meanwhile is kept)."""
        async with self.db.session() as s:
            existing = await s.get(m.Trace, row["id"])
            if existing is not None:
                for k, v in row.items():
                    if k != "feedback" or v is not None:
                        setattr(existing, k, v)
                return
            s.add(m.Trace(**row))

    async def get(self, application_id: str, trace_id: str) -> m.Trace | None:
        """A trace of the application.

        Returns:
            The trace, or None.
        """
        async with self.db.session() as s:
            q = sa.select(m.Trace).where(
                m.Trace.id == trace_id, m.Trace.application_id == application_id
            )
            return (await s.execute(q)).scalar_one_or_none()

    @staticmethod
    def _filters(
        application_id: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        agent: str | None = None,
        version: str | None = None,
        subject_key: str | None = None,
        outcome: str | None = None,
        kind: str | None = None,
        guard: bool | None = None,
        feedback: str | None = None,
        min_ms: int | None = None,
        errors: bool | None = None,
        session_id: str | None = None,
        environment: str | None = None,
    ) -> list[Any]:
        t = m.Trace
        where: list[Any] = [t.application_id == application_id]
        if start is not None:
            where.append(t.started_at >= start)
        if end is not None:
            where.append(t.started_at < end)
        if agent:
            where.append(t.agent_name == agent)
        if version:
            where.append(t.agent_version == version)
        if subject_key:
            where.append(t.subject_key == subject_key[:16])
        if outcome:
            where.append(sa.or_(t.status == outcome, t.reason == outcome))
        if kind:
            where.append(t.kind == kind)
        if guard:
            where.append(t.guard_events > 0)
        if feedback == "down":
            where.append(t.feedback < 0)
        elif feedback == "up":
            where.append(t.feedback > 0)
        elif feedback == "any":
            where.append(t.feedback.is_not(None))
        if min_ms:
            where.append(t.duration_ms >= min_ms)
        if errors:
            where.append(t.error.is_(True))
        if session_id:
            where.append(t.session_id == session_id)
        if environment:
            where.append(t.environment == environment)
        return where

    async def query(
        self,
        application_id: str,
        *,
        limit: int = 50,
        before: datetime | None = None,
        **filters: Any,
    ) -> list[Any]:
        """Traces of an application, newest first, without their spans.

        Returns:
            Rows with the ``SUMMARY`` columns.
        """
        t = m.Trace
        where = self._filters(application_id, **filters)
        if before is not None:
            where.append(t.started_at < before)
        q = sa.select(*self.SUMMARY).where(*where).order_by(t.started_at.desc(), t.id).limit(limit)
        async with self.db.session() as s:
            return list((await s.execute(q)).all())

    async def for_session(self, application_id: str, session_id: str) -> list[Any]:
        """The traces of a conversation, oldest first, without their spans.

        Returns:
            Rows with the ``SUMMARY`` columns.
        """
        t = m.Trace
        q = (
            sa
            .select(*self.SUMMARY)
            .where(t.application_id == application_id, t.session_id == session_id)
            .order_by(t.started_at)
        )
        async with self.db.session() as s:
            return list((await s.execute(q)).all())

    async def for_versions(
        self,
        application_id: str,
        agent: str,
        start: datetime,
        end: datetime,
        limit: int = 50_000,
        *,
        environment: str | None = environments.PRODUCTION,
    ) -> list[Any]:
        """What the version comparison reads of an agent's turns in a period.

        Returns:
            Rows: version, status, reason, duration, first token, tool calls and errors, guard
            events, feedback, cost (server side), error.
        """
        t = m.Trace
        q = (
            sa
            .select(
                t.agent_version,
                t.status,
                t.reason,
                t.duration_ms,
                t.first_token_ms,
                t.tool_calls,
                t.tool_errors,
                t.guard_events,
                t.feedback,
                t.cost_micro_usd,
                t.error,
                t.input_tokens,
                t.output_tokens,
            )
            .where(
                t.application_id == application_id,
                t.agent_name == agent,
                t.kind != "eval",
                *([t.environment == environment] if environment else []),
                t.started_at >= start,
                t.started_at < end,
            )
            .order_by(t.started_at.desc())
            .limit(limit)
        )
        async with self.db.session() as s:
            return list((await s.execute(q)).all())

    async def count_test(
        self, application_id: str, agent: str, start: datetime, end: datetime
    ) -> int:
        """An agent's turns in ``test`` in a period.

        Returns:
            How many.
        """
        t = m.Trace
        q = sa.select(sa.func.count()).where(
            t.application_id == application_id,
            t.agent_name == agent,
            t.environment == environments.TEST,
            t.started_at >= start,
            t.started_at < end,
        )
        async with self.db.read() as s:
            return int((await s.execute(q)).scalar_one())

    async def feedback(self, w: Who, message_id: str, value: int | None) -> None:
        """Put a thumbs given on a message on the trace of its turn."""
        async with self.db.session() as s:
            q = sa.select(m.Message.turn_id).where(
                m.Message.id == message_id,
                m.Message.application_id == w.application_id,
                m.Message.subject == w.subject,
            )
            turn_id = (await s.execute(q)).scalar_one_or_none()
            if turn_id:
                await s.execute(
                    sa
                    .update(m.Trace)
                    .where(m.Trace.id == turn_id, m.Trace.application_id == w.application_id)
                    .values(feedback=value)
                )

    async def for_subject(self, w: Who) -> list[m.Trace]:
        """Every trace of a subject (their data export).

        Returns:
            Traces, oldest first.
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.Trace)
                .where(m.Trace.application_id == w.application_id, m.Trace.subject == w.subject)
                .order_by(m.Trace.started_at)
            )
            return list((await s.execute(q)).scalars().all())

    async def purge(self, now: datetime | None = None) -> int:
        """Delete traces older than their application's ``conversation_ttl_days``.

        Every trace follows it, server runs and external storage included (a trace is the
        record of a turn).

        Returns:
            How many were deleted.
        """
        now = now or utcnow()
        deleted = 0
        async with self.db.session() as s:
            apps = (
                await s.execute(sa.select(m.Application.id, m.Application.conversation_ttl_days))
            ).all()
            for app_id, own_ttl in apps:
                if not (ttl := column_of("conversation_ttl_days", own_ttl)):
                    continue
                cutoff = now - timedelta(days=int(ttl))
                r = await s.execute(
                    sa.delete(m.Trace).where(
                        m.Trace.application_id == app_id, m.Trace.started_at <= cutoff
                    )
                )
                deleted += _rowcount(r)
        return deleted


class ReviewNoteRepository(_Repo):
    """Reviewers' notes and labels on conversations."""

    async def add(self, **fields: Any) -> m.ReviewNote:
        """Store a note.

        Returns:
            The note.
        """
        row = m.ReviewNote(id=new_id(), created_at=utcnow(), **fields)
        async with self.db.session() as s:
            s.add(row)
        return row

    async def for_session(self, application_id: str, session_id: str) -> list[m.ReviewNote]:
        """The notes of a conversation, oldest first.

        Returns:
            Notes.
        """
        async with self.db.session() as s:
            q = (
                sa
                .select(m.ReviewNote)
                .where(
                    m.ReviewNote.application_id == application_id,
                    m.ReviewNote.session_id == session_id,
                )
                .order_by(m.ReviewNote.created_at)
            )
            return list((await s.execute(q)).scalars().all())

    async def delete(
        self, application_id: str, session_id: str, note_id: str
    ) -> m.ReviewNote | None:
        """Delete a note.

        Returns:
            The deleted note, or None when there was none.
        """
        async with self.db.session() as s:
            q = sa.select(m.ReviewNote).where(
                m.ReviewNote.id == note_id,
                m.ReviewNote.application_id == application_id,
                m.ReviewNote.session_id == session_id,
            )
            row = (await s.execute(q)).scalar_one_or_none()
            if row is not None:
                await s.delete(row)
            return row


class Store:
    """All repositories over one database."""

    def __init__(self, db: Database) -> None:
        """Bind the repositories to a database.

        Args:
            db: The database.
        """
        self.db = db
        self.applications = ApplicationRepository(db)
        self.agents = AgentRepository(db)
        self.mcp_servers = McpServerRepository(db)
        self.mcp_tools = McpToolRepository(db)
        self.skills = SkillRepository(db)
        self.credentials = CredentialRepository(db)
        self.sessions = SessionRepository(db)
        self.messages = MessageRepository(db)
        self.attachments = AttachmentRepository(db)
        self.summaries = SummaryRepository(db)
        self.turns = TurnRepository(db)
        self.events = EventRepository(db)
        self.pending = PendingRepository(db)
        from evokai.memory.store import MemoryRepository

        self.memories = MemoryRepository(db)
        self.usage = UsageRepository(db)
        self.prompts = PromptRepository(db)
        self.voices = VoiceRepository(db)
        self.bug_reports = BugReportRepository(db)
        self.grants = GrantRepository(db)
        self.security_events = SecurityEventRepository(db)
        self.audit = AuditRepository(db)
        self.console_users = ConsoleUserRepository(db)
        self.console_settings = ConsoleSettingRepository(db)
        from evokai.identity.directory_store import DirectoryRepository

        self.directory = DirectoryRepository(db)
        self.console_preferences = ConsolePreferenceRepository(db)
        self.policies = PolicyRepository(db)
        self.evals = EvalRepository(db)
        self.traces = TraceRepository(db)
        self.review_notes = ReviewNoteRepository(db)
        from evokai.quality.store import QualityRepository

        self.quality = QualityRepository(db)
        from evokai.knowledge.store import KnowledgeRepository

        self.knowledge = KnowledgeRepository(db)
        from evokai.workflows.store import WorkflowRepository

        self.workflows = WorkflowRepository(db)
        from evokai.connections.store import ConnectionRepository

        self.connections = ConnectionRepository(db)
        from evokai.channels.store import ChannelRepository

        self.channels = ChannelRepository(db)
        from evokai.shared_pages.store import SharedPageRepository

        self.shared_pages = SharedPageRepository(db)
        from evokai.mailbox.store import MailRepository

        self.mail = MailRepository(db)
        from evokai.capabilities.store import (
            CapabilityCredentialRepository,
            CapabilityRecordRepository,
        )

        self.capabilities = CapabilityRecordRepository(db)
        self.capability_credentials = CapabilityCredentialRepository(db)
        from evokai.gateway.store import GatewayRepository

        self.gateway = GatewayRepository(db)
        from evokai.gateway.desktops import Desktops
        from evokai.gateway.mcp_servers import McpServers
        from evokai.gateway.skills import CompanySkills

        self.desktops = Desktops(db)
        self.mcp_seen = McpServers(db)
        self.company_skills = CompanySkills(db)
        from evokai.data_door.store import DataDoorRepository

        self.door = DataDoorRepository(db)


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes; every stored time is UTC.

    Returns:
        The time, aware.
    """
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def _cutoff(s: Any, application_id: str) -> tuple[datetime | None, str]:
    """The oldest last-message time still alive for an application, if it has a time to live.

    The time to live applies to conversations stored in Evokai (a conversation's own storage mode,
    else the application's).

    Returns:
        The cutoff (None without a time to live) and the application's storage mode.
    """
    q = sa.select(m.Application.conversation_ttl_days, m.Application.storage_mode).where(
        m.Application.id == application_id
    )
    row = (await s.execute(q)).first()
    if row is None:
        return None, "evokai"
    return _cutoff_of(row[0], row[1])


def _cutoff_of(ttl_days: int | None, storage_mode: str | None) -> tuple[datetime | None, str]:
    """``_cutoff`` from the application's two columns, read with another row.

    Returns:
        The cutoff (None without a time to live) and the application's storage mode.
    """
    mode = str(storage_mode or "evokai")
    ttl_days = column_of("conversation_ttl_days", ttl_days)
    if not ttl_days:
        return None, mode
    return utcnow() - timedelta(days=int(ttl_days)), mode


def _stored_here(app_mode: str) -> Any:
    """A condition: the conversation is stored in Evokai (its own mode, else the application's).

    Returns:
        The SQL expression.
    """
    return sa.func.coalesce(m.Session.storage_mode, app_mode) == "evokai"


def _alive(cutoff: datetime | None, app_mode: str) -> Any:
    """A condition: the conversation has not passed the time to live.

    Returns:
        The SQL expression (always true without a cutoff).
    """
    if cutoff is None:
        return sa.true()
    return sa.or_(m.Session.updated_at > cutoff, sa.not_(_stored_here(app_mode)))


SandboxEnder = Callable[[list[tuple[str, str, str]]], Awaitable[None]]
"""Ends the kept sandbox sessions of deleted conversations: (application, subject, conversation)."""


SANDBOX_END_SECONDS = 120.0
"""The most a purge waits for the sandbox pool to end sessions: past it the cooldown ends them."""


async def end_bounded(end: SandboxEnder, used: list[tuple[str, str, str]]) -> None:
    """End sandbox sessions within ``SANDBOX_END_SECONDS``, best effort (logged, never raised)."""
    import asyncio

    try:
        async with asyncio.timeout(SANDBOX_END_SECONDS):
            await end(used)
    except Exception:  # the pool's cooldown ends them anyway
        log.warning("sandbox_end_failed", extra={"conversations": len(used)}, exc_info=True)


SANDBOX_SESSION_WINDOW = timedelta(days=1)
"""How far back a sandbox call may have left a session alive: a pool ends an idle session after
its cooldown (minutes), so older calls have nothing left to end."""


async def sandboxed_conversations(
    s: Any,
    *,
    sessions: list[str] | None = None,
    applications: list[str] | None = None,
    now: datetime | None = None,
) -> list[tuple[str, str, str]]:
    """The conversations that used the sandbox recently, read before they are deleted.

    Usage of kind ``code`` within ``SANDBOX_SESSION_WINDOW``, of the given applications (by their
    time index) and conversations.

    Returns:
        (application, subject, conversation), without repeats.
    """
    u = m.UsageRecord
    since = (now or utcnow()) - SANDBOX_SESSION_WINDOW
    q = sa.select(u.application_id, u.subject, u.session_id).where(
        u.kind == "code", u.session_id.is_not(None), u.created_at >= since
    )
    if sessions is not None:
        q = q.where(u.session_id.in_(sessions))
    if applications is not None:
        q = q.where(u.application_id.in_(applications))
    rows = (await s.execute(q.distinct())).all()
    return [(str(a), str(sub), str(c)) for a, sub, c in rows]


async def _forget_proposals(s: Any, ids: list[str]) -> None:
    from evokai.quality.store import forget_improvements

    await forget_improvements(s, ids)


async def _forget_sessions(s: Any, ids: list[str]) -> None:
    """Delete everything a conversation holds; keep usage and bug reports, unlinked."""
    await s.execute(
        sa
        .update(m.UsageRecord)
        .where(m.UsageRecord.session_id.in_(ids))
        .values(session_id=None, turn_id=None)
    )
    await s.execute(
        sa.update(m.BugReport).where(m.BugReport.session_id.in_(ids)).values(session_id=None)
    )
    for model in (
        m.Event,
        m.Message,
        m.Attachment,
        m.ConversationSummary,
        m.CapabilityRecord,
        m.PendingAction,
        m.Turn,
        m.Thread,
        m.Trace,
        m.ReviewNote,
        m.AnswerCheck,
        m.UnansweredQuestion,
        m.WorkflowApproval,
    ):
        await s.execute(sa.delete(model).where(model.session_id.in_(ids)))
    await _forget_proposals(s, ids)
    await s.execute(sa.delete(m.Session).where(m.Session.id.in_(ids)))
