"""The people and groups a company's directory provisions, in the database."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterable
from dataclasses import asdict
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from evokai.core.util import new_id, utcnow
from evokai.db import models as m
from evokai.db.engine import once_more_on_conflict
from evokai.identity.scim import Condition, ScimError, User

u, g, w = m.DirectoryUser, m.DirectoryGroup, m.DirectoryMember
CHUNK = 500
"""Ids in one question to the database."""


class Moved(Exception):
    """A person changed since they were read: what was worked out from them is out of date."""


def user_of(row: m.DirectoryUser) -> User:
    """A stored person as the protocol sees them.

    Returns:
        Them.
    """
    said: dict[str, Any] = {**row.profile, "active": row.active}
    return User(**said)


def taken(what: str) -> ScimError:
    """Somebody else has this name.

    Returns:
        The error.
    """
    return ScimError(409, f"Another {what} exists.", "uniqueness")


def mark(hash_key: str, email: str) -> str:
    """What is left of the e-mail of a deleted person.

    Returns:
        A keyed hash.
    """
    said = f"directory:{email.strip().lower()}".encode()
    return hmac.new(hash_key.encode(), said, hashlib.sha256).hexdigest()


class DirectoryRepository:
    """What the directory said last."""

    def __init__(self, db: Any) -> None:
        """Hold the database."""
        self.db = db

    # People

    async def user(self, user_id: str, *, deleted: bool = False) -> m.DirectoryUser | None:
        """A person.

        Args:
            user_id: Their id.
            deleted: Also one the directory deleted.

        Returns:
            Them, or None.
        """
        async with self.db.session() as s:
            row = await s.get(u, user_id)
            return row if row is not None and (deleted or row.deleted_at is None) else None

    async def users(
        self, conditions: list[Condition], first: int, count: int
    ) -> tuple[list[m.DirectoryUser], int]:
        """A page of the people a filter finds, the first provisioned first.

        Returns:
            Them, and how many there are in all.

        Raises:
            ScimError: A condition on something people do not have.
        """
        where: list[Any] = [u.deleted_at.is_(None)]
        for c in conditions:
            if c.path == "username":
                where.append(u.user_key == c.value.casefold())
            elif c.path == "externalid":
                where.append(u.external_id == c.value)
            elif c.path == "id":
                where.append(u.id == c.value)
            elif c.path == "emails.value":
                where.append(u.email == c.value.lower())
            elif c.path == "active":
                where.append(u.active.is_(c.value.lower() == "true"))
            else:
                raise ScimError(400, f"People have no filter on «{c.path}».", "invalidFilter")
        return await self._page(u, where, first, count)

    async def search(
        self, text: str, *, inactive: bool, first: int, count: int
    ) -> tuple[list[m.DirectoryUser], int]:
        """A page of people for the console, by a part of their user name or e-mail.

        Returns:
            Them, and how many there are in all.
        """
        where: list[Any] = [u.deleted_at.is_(None)]
        if inactive:
            where.append(u.active.is_(False))
        if text.strip():
            part = text.strip().lower()
            where.append(
                sa.or_(
                    u.user_key.contains(part, autoescape=True),
                    u.email.contains(part, autoescape=True),
                )
            )
        return await self._page(u, where, first, count)

    async def _page(
        self, table: Any, where: list[Any], first: int, count: int
    ) -> tuple[list[Any], int]:
        async with self.db.session() as s:
            total = await s.scalar(sa.select(sa.func.count()).select_from(table).where(*where))
            if not count:
                return [], int(total or 0)
            q = (
                sa
                .select(table)
                .where(*where)
                .order_by(table.created_at, table.id)
                .offset(first - 1)
                .limit(count)
            )
            return list((await s.execute(q)).scalars().all()), int(total or 0)

    async def put(self, said: User, was: m.DirectoryUser | None = None) -> m.DirectoryUser:
        """Keep a person as the directory says them now.

        Somebody new with the external id of a deleted person is that person again. A directory
        sends requests at once: a change worked out from a state that is not the last one is not
        stored, or a new name would bring back who was deactivated meanwhile.

        Args:
            said: Them.
            was: The person ``said`` was worked out from; None: somebody new.

        Returns:
            Them, as stored.

        Raises:
            ScimError: Somebody else has the external id, or they are not there any more.
            taken: Somebody else has the user name or the external id.
            Moved: They changed since ``was`` was read: read them again.
        """
        user_id = was.id if was is not None else None
        profile = asdict(said)
        profile.pop("active")
        now = utcnow()
        values = {
            "external_id": said.external_id,
            "user_key": said.user_name.casefold(),
            "email": said.email.lower() or None,
            "profile": profile,
            "active": said.active,
            "updated_at": now,
        }
        try:
            async with self.db.session() as s:
                same = []
                if said.external_id:
                    q = sa.select(u).where(u.external_id == said.external_id, u.id != user_id)
                    same = list((await s.execute(q)).scalars().all())
                if any(x.deleted_at is None for x in same):
                    raise ScimError(409, "Another person has this externalId.", "uniqueness")
                if was is not None:
                    row = await s.get(u, user_id)
                    if row is None or row.deleted_at is not None:
                        raise ScimError(404, "User not found.")
                    if row.version != was.version:
                        raise Moved
                    for gone in same:  # the id is this person's now: the e-mails go on refusing
                        gone.external_id = None
                    await s.flush()
                elif same:
                    row = same[0]
                    row.deleted_at, row.marks, row.created_at = None, None, now
                else:
                    row = u(id=new_id(), created_at=now, console_kept=False)
                    s.add(row)
                for k, v in values.items():
                    setattr(row, k, v)
                if said.active:
                    row.console_kept = False
                await s.flush()
                s.expunge(row)
                return row
        except IntegrityError:
            raise taken("person with this userName or externalId") from None
        except StaleDataError:
            raise Moved from None

    async def bury(self, user_id: str, hash_key: str) -> None:
        """The directory deleted a person: only what refuses their sign-ins stays.

        Raises:
            Moved: They changed at the same moment: do it again.
        """
        try:
            async with self.db.session() as s:
                row = await s.get(u, user_id)
                if row is None or row.deleted_at is not None:
                    return
                row.marks = [mark(hash_key, e) for e in sorted(user_of(row).addresses())]
                row.user_key, row.email, row.profile = None, None, {"user_name": ""}
                row.active, row.deleted_at = False, utcnow()
                await s.execute(sa.delete(w).where(w.user_id == user_id))
        except StaleDataError:
            raise Moved from None

    async def keep_console(self, user_id: str) -> None:
        """Leave the console, and nothing else, to a person who was deactivated."""
        async with self.db.session() as s:
            await s.execute(sa.update(u).where(u.id == user_id).values(console_kept=True))

    async def kept(self) -> list[m.DirectoryUser]:
        """Who was left the console though deactivated.

        Returns:
            Them.
        """
        async with self.db.session() as s:
            q = sa.select(u).where(u.console_kept.is_(True), u.active.is_(False))
            return list((await s.execute(q)).scalars().all())

    async def unkeep(self, user_id: str) -> None:
        """Take the console from them too."""
        async with self.db.session() as s:
            await s.execute(sa.update(u).where(u.id == user_id).values(console_kept=False))

    async def known(
        self, external: Iterable[str], email: str | None, hash_key: str
    ) -> m.DirectoryUser | None:
        """The person of the directory somebody who signed in is.

        Args:
            external: The ids the provider gives them. They say who it is for certain.
            email: Their e-mail, only when it is verified: it counts when no id is known.
            hash_key: The key of the deleted people's marks.

        Returns:
            Them, deleted ones included; None when the directory never said them.
        """
        ids = [x for x in external if x]
        async with self.db.session() as s:
            if ids:
                # Known by two ids as two people: the one who may not pass counts.
                q = sa.select(u).where(u.external_id.in_(ids))
                q = q.order_by(u.deleted_at.is_not(None), u.active)
                if (row := (await s.execute(q)).scalars().first()) is not None:
                    return row
            if not email:
                return None
            email = email.strip().lower()
            q = sa.select(u).where(sa.or_(u.email == email, u.user_key == email))
            rows = list((await s.execute(q)).scalars().all())
            if rows:  # two people with one address: only both active may pass
                return min(rows, key=lambda r: r.active)
            said = mark(hash_key, email)
            q = sa.select(u).where(u.deleted_at.is_not(None))
            gone = (await s.execute(q)).scalars().all()
            return next((r for r in gone if said in (r.marks or [])), None)

    async def counts(self) -> dict[str, int]:
        """How many people and groups there are.

        Returns:
            people, inactive, groups.
        """
        async with self.db.session() as s:
            live = u.deleted_at.is_(None)
            people = sa.select(sa.func.count()).select_from(u).where(live)
            return {
                "people": int(await s.scalar(people) or 0),
                "inactive": int(await s.scalar(people.where(u.active.is_(False))) or 0),
                "groups": int(await s.scalar(sa.select(sa.func.count()).select_from(g)) or 0),
            }

    # Groups

    async def group(self, group_id: str) -> m.DirectoryGroup | None:
        """A group.

        Returns:
            It, or None.
        """
        async with self.db.session() as s:
            return await s.get(g, group_id)

    async def groups(
        self, conditions: list[Condition], first: int, count: int
    ) -> tuple[list[m.DirectoryGroup], int]:
        """A page of the groups a filter finds.

        Returns:
            Them, and how many there are in all.

        Raises:
            ScimError: A condition on something groups do not have.
        """
        where: list[Any] = []
        for c in conditions:
            if c.path == "displayname":
                where.append(g.name_key == c.value.casefold())
            elif c.path == "externalid":
                where.append(g.external_id == c.value)
            elif c.path == "id":
                where.append(g.id == c.value)
            elif c.path == "members.value":
                where.append(g.id.in_(sa.select(w.group_id).where(w.user_id == c.value)))
            else:
                raise ScimError(400, f"Groups have no filter on «{c.path}».", "invalidFilter")
        return await self._page(g, where, first, count)

    async def put_group(
        self, group_id: str | None, *, name: str | None = None, external_id: str | None = None
    ) -> m.DirectoryGroup:
        """Create a group, or change its name or external id.

        Args:
            group_id: Which; None: a new one.
            name: Its name; None: as it is.
            external_id: Its external id; None: as it is, empty: none.

        Returns:
            The group.

        Raises:
            ScimError: It is not there.
            taken: Another has the name.
        """
        now = utcnow()
        try:
            async with self.db.session() as s:
                if group_id is None:
                    row = g(id=new_id(), name="", name_key="", created_at=now)
                    s.add(row)
                else:
                    row = await s.get(g, group_id)
                    if row is None:
                        raise ScimError(404, "Group not found.")
                if name is not None:
                    row.name, row.name_key = name, name.casefold()
                if external_id is not None:
                    row.external_id = external_id or None
                    row.external_key = external_id.strip().casefold() or None
                row.updated_at = now
                await s.flush()
                s.expunge(row)
                return row
        except IntegrityError:
            raise taken("group with this displayName") from None

    async def drop_group(self, group_id: str) -> None:
        """Forget a group and who was in it."""
        async with self.db.session() as s:
            await s.execute(sa.delete(w).where(w.group_id == group_id))
            await s.execute(sa.delete(g).where(g.id == group_id))

    async def members(self, group_id: str) -> list[str]:
        """Who is in a group.

        Returns:
            Their ids.
        """
        async with self.db.session() as s:
            q = sa.select(w.user_id).where(w.group_id == group_id).order_by(w.user_id)
            return list((await s.execute(q)).scalars().all())

    async def names(self, ids: list[str]) -> dict[str, str]:
        """The names of some people.

        Returns:
            Id to name, of those who are there.
        """
        out = {}
        async with self.db.session() as s:
            for i in range(0, len(ids), CHUNK):
                q = sa.select(u).where(u.id.in_(ids[i : i + CHUNK]), u.deleted_at.is_(None))
                rows = (await s.execute(q)).scalars().all()
                out.update({r.id: user_of(r).name() for r in rows})
        return out

    async def change_members(self, group_id: str, add: list[str], remove: list[str]) -> None:
        """Put people in a group and take others out (again, if a request at once did the same)."""
        await once_more_on_conflict(lambda: self._change_members(group_id, add, remove))

    async def _change_members(self, group_id: str, add: list[str], remove: list[str]) -> None:
        async with self.db.session() as s:
            for i in range(0, len(remove), CHUNK):
                part = remove[i : i + CHUNK]
                await s.execute(sa.delete(w).where(w.group_id == group_id, w.user_id.in_(part)))
            q = sa.select(w.user_id).where(w.group_id == group_id)
            there = set((await s.execute(q)).scalars().all())
            s.add_all(w(group_id=group_id, user_id=x) for x in dict.fromkeys(add) if x not in there)
            await s.execute(sa.update(g).where(g.id == group_id).values(updated_at=utcnow()))

    async def groups_of(self, user_id: str) -> list[m.DirectoryGroup]:
        """The groups a person is in.

        Returns:
            Them, by name.
        """
        async with self.db.session() as s:
            q = sa.select(g).join(w, w.group_id == g.id).where(w.user_id == user_id)
            return list((await s.execute(q.order_by(g.name_key))).scalars().all())

    async def ids_like(self, names: list[str]) -> dict[str, set[str]]:
        """The groups whose external id reads like one of these names.

        Returns:
            The name in lower case, to the ids of the groups.
        """
        keys = sorted({x.strip().casefold() for x in names})
        out: dict[str, set[str]] = {}
        async with self.db.session() as s:
            for i in range(0, len(keys), CHUNK):
                q = sa.select(g).where(g.external_key.in_(keys[i : i + CHUNK]))
                for row in (await s.execute(q)).scalars():
                    out.setdefault(str(row.external_key), set()).add(row.id)
        return out

    async def called(self, names: list[str]) -> list[str]:
        """The people of the groups with these names.

        Returns:
            Their ids.
        """
        keys = sorted({x.strip().casefold() for x in names if x})
        async with self.db.session() as s:
            q = sa.select(w.user_id).join(g, g.id == w.group_id).where(g.name_key.in_(keys))
            return list((await s.execute(q.distinct())).scalars().all())

    async def has_groups(self) -> bool:
        """Whether the directory provisions groups.

        Returns:
            True once there is one.
        """
        async with self.db.session() as s:
            return (await s.execute(sa.select(g.id).limit(1))).first() is not None

    # Who they are here

    async def allows(self, user_id: str | None) -> bool:
        """Whether the directory lets a console user in.

        Args:
            user_id: The person of the directory they are; None: it does not know them.

        Returns:
            False for who it deactivated, but for the last way in (``console_kept``).
        """
        if user_id is None:
            return True
        async with self.db.session() as s:
            row = await s.get(u, user_id)
            return row is not None and (row.active or row.console_kept)

    async def linked_keys(
        self, *, user_ids: list[str] | None = None, gateway_id: str | None = None
    ) -> list[m.ApiKey]:
        """The live gateway keys of people of the directory.

        Args:
            user_ids: Only of these people.
            gateway_id: Only of this gateway.

        Returns:
            Them.
        """
        k = m.ApiKey
        where: list[Any] = [k.directory_id.is_not(None), k.revoked_at.is_(None)]
        if gateway_id is not None:
            where.append(k.application_id == gateway_id)
        parts = [None]
        if user_ids is not None:
            parts = [user_ids[i : i + CHUNK] for i in range(0, len(user_ids), CHUNK)]
        out: list[m.ApiKey] = []
        async with self.db.session() as s:
            for part in parts:
                mine = [] if part is None else [k.directory_id.in_(part)]
                out += (await s.execute(sa.select(k).where(*where, *mine))).scalars().all()
        return out

    async def forget(self) -> None:
        """Forget the whole directory: nobody is refused for it any more."""
        async with self.db.session() as s:
            k, c = m.ApiKey, m.ConsoleUser
            for key in (await s.execute(sa.select(k).where(k.directory_id.is_not(None)))).scalars():
                key.directory_id = None
                if (key.directory or {}).get("from") == "scim":
                    key.directory = None
            linked = c.directory_id.is_not(None)
            await s.execute(sa.update(c).where(linked).values(directory_id=None))
            for table in (w, g, u):
                await s.execute(sa.delete(table))

    async def link_key(self, key_id: str, user_id: str | None) -> None:
        """Say which person of the directory a gateway person is."""
        k = m.ApiKey
        async with self.db.session() as s:
            await s.execute(sa.update(k).where(k.id == key_id).values(directory_id=user_id))

    async def keys_of(self, user_id: str) -> list[m.ApiKey]:
        """The live gateway keys of a person of the directory.

        Returns:
            Them.
        """
        k = m.ApiKey
        async with self.db.session() as s:
            q = sa.select(k).where(k.directory_id == user_id, k.revoked_at.is_(None))
            return list((await s.execute(q)).scalars().all())

    async def link_console(self, console_user_id: str, user_id: str | None) -> None:
        """Say which person of the directory a console user is."""
        c = m.ConsoleUser
        async with self.db.session() as s:
            await s.execute(
                sa.update(c).where(c.id == console_user_id).values(directory_id=user_id)
            )

    async def console_of(self, row: m.DirectoryUser, issuer: str | None) -> list[m.ConsoleUser]:
        """The console users a person of the directory is.

        By what the provider vouches for only: the external id is their id there, or their
        verified e-mail is one of this person's. An e-mail nobody verified says nothing.

        Args:
            row: The person.
            issuer: The provider of now: another's ids say nothing.

        Returns:
            Them.
        """
        c = m.ConsoleUser
        same: list[Any] = []
        if row.external_id:
            same += [c.sub == row.external_id, c.object_id == row.external_id]
        if row.deleted_at is None and (addresses := user_of(row).addresses()):
            same.append(sa.and_(c.directory_id.is_(None), c.verified_email.in_(sorted(addresses))))
        where = [c.directory_id == row.id]
        if issuer and same:
            where.append(sa.and_(c.issuer == issuer, sa.or_(*same)))
        async with self.db.session() as s:
            return list((await s.execute(sa.select(c).where(sa.or_(*where)))).scalars().all())
