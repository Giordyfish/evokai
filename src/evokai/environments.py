"""Environments of an agent: which version answers, for people (``production``) or to try one.

``production`` is the agent's active version: what everybody gets unless told otherwise. ``test``
points to another stored version, so that a change can be tried with the application's own
interface before people get it. Without a version of its own, ``test`` answers with production's.

Who chooses: the application's backend, with its server key, when it mints a session token (a
signed claim, kept with the conversation) or starts a run. A browser cannot: what it sends about
environments is not read.

What carries it: the environment of the request, conversation or run being served is a context
variable. Whatever is recorded meanwhile (usage, traces, conversations) is stamped with it and the
agents it calls answer from it. Every HTTP request starts from production.

Not isolated: an environment is a version of the agent's own definition. Skills, prompt modules,
shared prompts, MCP servers, knowledge bases, memories, grants and caps are the application's.
"""

from __future__ import annotations

import contextlib
from collections.abc import Generator
from contextvars import ContextVar
from typing import Any, Literal

import sqlalchemy as sa

from evokai.core.util import new_id, utcnow
from evokai.db import models as m

Environment = Literal["production", "test"]

PRODUCTION: Environment = "production"
TEST: Environment = "test"

_current: ContextVar[Environment] = ContextVar("evokai_environment", default=PRODUCTION)


def named(value: Any) -> Environment:
    """An environment from what was stored or signed.

    Returns:
        ``test`` only when it says so, else ``production``.
    """
    return TEST if value == TEST else PRODUCTION


def current() -> Environment:
    """The environment being served.

    Returns:
        ``production`` unless something said otherwise.
    """
    return _current.get()


def enter(value: Any) -> None:
    """Serve an environment from here on, in this task and the ones it starts."""
    _current.set(named(value))


@contextlib.contextmanager
def within(value: Any) -> Generator[None]:
    """Serve an environment in a block.

    Yields:
        Nothing.
    """
    token = _current.set(named(value))
    try:
        yield
    finally:
        _current.reset(token)


async def moved(s: Any, application_id: str, agent: str, version: str, by: str | None) -> None:
    """Note, in the caller's transaction, that production is about to answer with ``version``.

    The version in use until now becomes the one a rollback goes back to. Called before the
    active version changes.
    """
    a = m.AgentRecord
    before = (
        await s.execute(
            sa.select(a.version).where(
                a.application_id == application_id, a.name == agent, a.active
            )
        )
    ).scalar()
    if before is None or before == version:
        return
    await put(s, application_id, agent, PRODUCTION, version, by, previous=before)


async def put(
    s: Any,
    application_id: str,
    agent: str,
    environment: Environment,
    version: str,
    by: str | None,
    *,
    previous: str | None = None,
) -> None:
    """Point an environment to a version, in the caller's transaction.

    One statement, so two saves at once of an agent that has no row yet do not collide on it.

    Args:
        s: The caller's session.
        application_id: Owner application.
        agent: The agent's name.
        environment: Which one.
        version: What it answers with from now on.
        by: Who changed it.
        previous: The version before; None: the one the row had.
    """
    if s.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    e = m.AgentEnvironment
    who = (by or "")[:200]
    before = sa.case((e.version != version, e.version), else_=e.previous_version)
    now = utcnow()
    await s.execute(
        insert(e)
        .values(
            id=new_id(),
            application_id=application_id,
            agent_name=agent,
            environment=environment,
            version=version,
            previous_version=previous,
            updated_at=now,
            updated_by=who,
        )
        .on_conflict_do_update(
            index_elements=[e.application_id, e.agent_name, e.environment],
            set_={
                "version": version,
                "previous_version": before if previous is None else previous,
                "updated_at": now,
                "updated_by": who,
            },
        )
    )


async def get(
    s: Any, application_id: str, agent: str, environment: Environment
) -> m.AgentEnvironment | None:
    """Where an environment points to.

    Returns:
        The row, or None.
    """
    e = m.AgentEnvironment
    q = sa.select(e).where(
        e.application_id == application_id, e.agent_name == agent, e.environment == environment
    )
    return (await s.execute(q)).scalar_one_or_none()
