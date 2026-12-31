"""Agents of each application, from the database, cached per version (versions never change).

What ``active`` and ``pinned`` return is the **effective** definition: the stored version with what
it inherits from its application and the system, under their locks (``evokai.inheritance``). The
cache holds the stored one and the inheritance is applied on each call, so a pinned conversation
keeps its version while a change above holds from the next turn. Whoever edits, exports or compares
a definition reads the stored row instead.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from evokai import environments
from evokai.agents.definitions import AgentDef
from evokai.core.errors import NotFound
from evokai.core.util import TtlCache
from evokai.db.repositories import Store
from evokai.inheritance import Level, of_application, resolve_agent
from evokai.naming import is_id


@dataclass(frozen=True)
class EffectiveAgent:
    """An agent as it runs."""

    name: str
    definition: dict[str, Any]


def _forget(cache: TtlCache[Any, Any], application_id: str) -> None:
    for key in cache.keys():
        if key[0] == application_id:
            cache.pop(key)


class AgentRegistry:
    """Resolves the active or a pinned version of an application's agent."""

    def __init__(self, store: Store) -> None:
        """Create the registry.

        Args:
            store: Repositories.
        """
        self.store = store
        self._versions: TtlCache[tuple[str, str, str], AgentDef] = TtlCache(500, 3600)
        self._active: TtlCache[tuple[str, str], str] = TtlCache(500, 10)
        self._test: TtlCache[tuple[str, str], AgentDef | bool] = TtlCache(500, 10)
        """What answers in ``test`` (False: the agent has no version there)."""
        self._levels: TtlCache[str, Level] = TtlCache(500, 10)
        self.announce: Callable[[str], None] | None = None
        """Tells the other instances that an application's agents changed."""

    async def level(self, application_id: str) -> Level:
        """What an application sets for its agents (re-read every few seconds, or on a change).

        Returns:
            The level.
        """
        hit = self._levels.get(application_id)
        if hit is None:
            hit = of_application(await self.store.applications.get(application_id))
            self._levels.set(application_id, hit)
        return hit

    async def effective(self, application_id: str, record: Any) -> AgentDef:
        """The effective definition of a stored version.

        Args:
            application_id: Owner application.
            record: The agent's row (``definition`` and ``version``).

        Returns:
            The definition.
        """
        agent = AgentDef.model_validate({**record.definition, "version": record.version})
        return resolve_agent(agent, await self.level(application_id))

    async def effective_all(self, application_id: str) -> list[EffectiveAgent]:
        """The active agents as they run, for the pages that say what uses what.

        Returns:
            Name and effective definition (a dict) of each.
        """
        out = []
        for record in await self.store.agents.active_all(application_id):
            agent = await self.effective(application_id, record)
            out.append(EffectiveAgent(record.name, agent.model_dump(mode="json")))
        return out

    async def active(
        self, application_id: str, name: str, environment: environments.Environment | None = None
    ) -> AgentDef:
        """The version of the agent that answers in an environment, with what it inherits.

        Args:
            application_id: Owner application.
            name: Agent name, or its stable id.
            environment: The environment; None for the one being served, which is ``production``
                (the active version) unless something said otherwise.

        Returns:
            The effective definition.
        """
        agent = None
        if (environment or environments.current()) == environments.TEST:
            agent = await self._test_stored(application_id, name)
        if agent is None:
            agent = await self._active_stored(application_id, name)
        return resolve_agent(agent, await self.level(application_id))

    async def _test_stored(self, application_id: str, name: str) -> AgentDef | None:
        """The version in the agent's ``test`` environment (re-checked every few seconds).

        Returns:
            The definition, or None when test has none of its own.
        """
        hit = self._test.get((application_id, name))
        if hit is None:
            row = await self.store.agents.in_test(application_id, name)
            # A version kept aside keeps the name it was saved with; a rename moves the row's.
            hit = row is not None and AgentDef.model_validate({
                **row.definition,
                "name": row.name,
                "version": row.version,
            })
            self._test.set((application_id, name), hit)
        return hit if isinstance(hit, AgentDef) else None

    async def _active_stored(self, application_id: str, name: str) -> AgentDef:
        """The agent's active version as stored (re-checked every few seconds).

        Args:
            application_id: Owner application.
            name: Agent name, or the agent's stable id (``evokai.naming``): callers may address
                an agent by its id, which a rename keeps.

        Returns:
            The definition.

        Raises:
            NotFound: No such active agent.
        """
        version = self._active.get((application_id, name))
        if version:
            hit = self._versions.get((application_id, name, version))
            if hit:
                return hit
        row = await self.store.agents.active(application_id, name)
        if not row and is_id(name):
            known = await self.store.agents.name_of(application_id, name)
            row = await self.store.agents.active(application_id, known) if known else None
        if not row:
            raise NotFound("Agente sconosciuto.", code="unknown_agent")
        agent = AgentDef.model_validate({**row.definition, "version": row.version})
        self._active.set((application_id, name), row.version)
        self._versions.set((application_id, name, row.version), agent)
        self._versions.set((application_id, row.name, row.version), agent)
        return agent

    def invalidate(self, application_id: str, name: str) -> None:  # ruff: ignore[unused-method-parameter]
        """Forget which version is active, on every instance (after an admin change)."""
        self.drop(application_id)
        if self.announce is not None:
            self.announce(application_id)

    def drop(self, application_id: str) -> None:
        """Forget which versions of an application's agents are active, on this instance.

        An agent is cached under each name it was asked by (its name, its id), so all of them go.
        """
        self._levels.pop(application_id)
        # The versions too: a rename changes in place those not in use.
        for cache in (self._active, self._test, self._versions):
            _forget(cache, application_id)

    async def pinned(self, application_id: str, name: str, version: str) -> AgentDef:
        """A specific version, or the active one if it no longer exists, with what it inherits.

        Args:
            application_id: Owner application.
            name: Agent name.
            version: Pinned version.

        Returns:
            The definition.
        """
        above = await self.level(application_id)
        hit = self._versions.get((application_id, name, version))
        if hit:
            return resolve_agent(hit, above)
        row = await self.store.agents.version(application_id, name, version)
        if not row:
            return await self.active(application_id, name)
        agent = AgentDef.model_validate({**row.definition, "version": row.version})
        self._versions.set((application_id, name, version), agent)
        return resolve_agent(agent, above)
