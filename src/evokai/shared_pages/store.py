"""Shared pages in the database."""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.db.engine import Database


def _live() -> Any:
    p = m.SharedPage
    return sa.and_(p.revoked_at.is_(None), sa.or_(p.expires_at.is_(None), p.expires_at > utcnow()))


class SharedPageRepository:
    """Queries of shared pages; the console's are scoped by application."""

    def __init__(self, db: Database) -> None:
        """Bind to a database.

        Args:
            db: The database.
        """
        self.db = db

    async def all(self, application_id: str) -> list[m.SharedPage]:
        """An application's pages, the closed ones included.

        Returns:
            Pages, the newest first.
        """
        p = m.SharedPage
        async with self.db.session() as s:
            q = sa.select(p).where(p.application_id == application_id)
            return list((await s.execute(q.order_by(p.created_at.desc()))).scalars().all())

    async def with_sign_in(self) -> list[m.SharedPage]:
        """Every live page that asks its visitors to sign in.

        Returns:
            Pages.
        """
        async with self.db.session() as s:
            q = sa.select(m.SharedPage).where(m.SharedPage.sign_in.is_(True), _live())
            return list((await s.execute(q)).scalars().all())

    async def get(self, application_id: str, page_id: str) -> m.SharedPage | None:
        """One page of an application.

        Returns:
            The page, or None.
        """
        p = m.SharedPage
        async with self.db.session() as s:
            q = sa.select(p).where(p.application_id == application_id, p.id == page_id)
            return (await s.execute(q)).scalar_one_or_none()

    async def live(self, page_id: str) -> m.SharedPage | None:
        """A page whose link works now.

        Returns:
            The page, or None when it is unknown, revoked or expired.
        """
        async with self.db.session() as s:
            q = sa.select(m.SharedPage).where(m.SharedPage.id == page_id, _live())
            return (await s.execute(q)).scalar_one_or_none()

    async def by_secret(self, token_hash: str) -> m.SharedPage | None:
        """The page a link opens now.

        Args:
            token_hash: The hash of the link's secret.

        Returns:
            The page, or None when it is unknown, revoked or expired.
        """
        async with self.db.session() as s:
            q = sa.select(m.SharedPage).where(m.SharedPage.token_hash == token_hash, _live())
            return (await s.execute(q)).scalar_one_or_none()

    async def add(self, page: m.SharedPage) -> m.SharedPage:
        """Keep a new page.

        Returns:
            The page.
        """
        async with self.db.session() as s:
            s.add(page)
            await s.flush()
            return page

    async def update(self, application_id: str, page_id: str, values: dict[str, Any]) -> None:
        """Change a page."""
        p = m.SharedPage
        async with self.db.session() as s:
            q = sa.update(p).where(p.application_id == application_id, p.id == page_id)
            await s.execute(q.values(**values))
