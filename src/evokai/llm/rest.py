"""Models and keys in trouble rest, on every instance, and come back one call at a time.

What rests is left to the end of every chain that has something else: the calls start from a model
that works instead of each finding out again. When everything in a chain rests, the chain is tried
in its own order, as if nothing did; an agent with one model is never held.

Two things rest:

- a **model**: throttled (429, at once, for the time its provider asks), failing (the second error,
  timeout or refused connection within ``FAILURE_WINDOW``), or slow to start answering
  (``EVOKAI_MODEL_SLOW_SECONDS``, off by default);
- a **connection**, the endpoint and key several models share: its key is refused or out of quota
  (at once), or ``MODELS_DOWN`` of its models fail together.

When the time is over the call that comes next is a **trial**: it is the only one that goes there,
on any instance, until it is answered. A good answer ends it; a bad one starts a longer rest.

``model_resting`` and ``model_back`` are logged, and ``evokai.model.rests`` counts them, for a
deployment's alerts; the console's health page shows what rests now and what happened lately.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic_ai.exceptions import ModelQuotaExceededError, ModelRateLimitError

from evokai.core.shared import SharedState
from evokai.llm.catalog import normalize, provider_of
from evokai.llm.errors import is_capacity_error

log = logging.getLogger("evokai.models")

REST_SECONDS = 15.0
"""The first rest, when the provider does not say for how long."""
MAX_REST = 60.0
"""The longest rest the provider did not ask for."""
MAX_ASKED = 600.0
"""The longest one it asks for (``Retry-After``) that is taken at its word."""
FAILURES = 2
"""Errors within ``FAILURE_WINDOW`` that make a model rest (a throttled one at once)."""
FAILURE_WINDOW = 30.0
MODELS_DOWN = 2
"""Models of one connection that fail within ``FAILURE_WINDOW`` before the connection rests."""
SLOW_CALLS = 3
"""Slow answers within ``SLOW_WINDOW`` that make a model rest."""
SLOW_WINDOW = 120.0
TRIAL_SECONDS = 60.0
"""How long a trial call may take before another one may try."""
REMEMBERED = 900.0
"""How long after its rest a model with no calls stays to be tried by one call only."""
RECENT = 20

Why = Literal["throttled", "failing", "quota", "key", "slow"]


@dataclass(frozen=True)
class Resting:
    """Something that rests, or waits for its trial."""

    name: str
    """A model (``provider:model``) or a connection (``provider/endpoint``)."""
    scope: Literal["model", "connection"]
    why: Why
    since: float
    until: float
    times: int
    """How many rests in a row."""

    @property
    def trial(self) -> bool:
        """Whether its time is over and one call may try it.

        Returns:
            True then.
        """
        return time.time() >= self.until


def connection_of(model: str) -> str | None:
    """The endpoint and key a model is reached with.

    Returns:
        ``provider/endpoint``, or None for a model that runs inside Evokai.
    """
    from evokai.llm.providers import IN_PROCESS, current

    provider = provider_of(model)
    if provider in IN_PROCESS:
        return None
    endpoint = current().endpoint_of(model)
    return f"{provider}/{endpoint.id}" if endpoint is not None else provider


def refuses_key(error: BaseException) -> bool:
    """Whether a provider refused the deployment's key: every model behind it would.

    Returns:
        True for a 401 or a 402.
    """
    return getattr(error, "status_code", None) in (401, 402)


class ModelRest:
    """What rests, shared by the instances."""

    def __init__(
        self,
        shared: SharedState,
        slow_seconds: float = 0,
        connection: Callable[[str], str | None] = connection_of,
    ) -> None:
        """Create it.

        Args:
            shared: The shared state.
            slow_seconds: A model whose answers start later than this rests too; 0: never.
            connection: What says which connection a model is reached with.
        """
        self.shared = shared
        self.slow_seconds = slow_seconds
        self.connection = connection
        self.known: set[str] = set()
        """The models this instance has called or chosen among."""
        self.recent: deque[dict[str, Any]] = deque(maxlen=RECENT)
        """What this instance put to rest or saw come back, the oldest first."""

    # What happened

    async def failed(self, model: str, error: BaseException) -> None:
        """Note a failed call."""
        model = normalize(model)
        self.known.add(model)
        connection = self.connection(model)
        asked = getattr(error, "retry_after", None)
        seconds = min(MAX_ASKED, max(1.0, float(asked))) if asked else None
        status = getattr(error, "status_code", None)
        if refuses_key(error) or isinstance(error, ModelQuotaExceededError):
            why: Why = "key" if status == 401 else "quota"
            await self._rest(connection or model, why, seconds or MAX_REST, asked=bool(asked))
            return
        if not is_capacity_error(error):
            await self._ask_again(model, connection)
            return
        if status == 429 or isinstance(error, ModelRateLimitError):
            await self._rest(model, "throttled", seconds, asked=bool(asked))
            return
        if connection is not None and await self._several(model, connection):
            await self._rest(connection, "failing", seconds, asked=bool(asked))
        failures = await self.shared.incr(f"model:failed:{model}", FAILURE_WINDOW)
        if asked or failures >= FAILURES or await self._of(model) is not None:
            await self._rest(model, "failing", seconds, asked=bool(asked))

    async def answered(self, model: str, first_ms: int | None = None) -> None:
        """Note an answer: a trial that went well ends the rest.

        Args:
            model: The model.
            first_ms: How long the answer took to start, when it was streamed.
        """
        model = normalize(model)
        self.known.add(model)
        if self.slow_seconds and first_ms is not None and first_ms > self.slow_seconds * 1000:
            slow = await self.shared.incr(f"model:slow:{model}", SLOW_WINDOW)
            if slow >= SLOW_CALLS or await self._of(model) is not None:
                await self._rest(model, "slow", None)
            return
        for name in self._names(model):
            r = await self._of(name)
            # An answer to a call that began before the rest says nothing of what comes after it.
            if r is not None and r.trial:
                await self.shared.delete(f"model:sick:{name}")
                await self.shared.delete(f"model:trial:{name}")
                self._note("model_back", r)

    # Who is called

    async def choose(self, models: Sequence[str]) -> str:
        """The model of a chain to call next: the first that does not rest, or is due a trial.

        Args:
            models: The chain, or what is left of it (at least one).

        Returns:
            Its name; the first when all of them rest.
        """
        if len(models) == 1:
            return models[0]
        names = [normalize(m) for m in models]
        self.known.update(names)
        found = await self._all(names)
        for model, name in zip(models, names, strict=True):
            sick = [r for n in self._names(name) if (r := found.get(n)) is not None]
            if all(r.trial for r in sick) and await self._claim(sick):
                return model
        return models[0]

    async def resting(self, models: Sequence[str]) -> set[str]:
        """Which of these models rest now, by themselves or with their connection.

        Returns:
            Their names.
        """
        found = await self._all([normalize(m) for m in models])
        return {
            m
            for m in models
            if any((r := found.get(n)) and not r.trial for n in self._names(normalize(m)))
        }

    async def view(self) -> dict[str, Any]:
        """What rests now among the models this instance knows, for the console.

        Returns:
            items (name, scope, why, since, until, times, trial) and recent (at, event, name, why).
        """
        found = await self._all(sorted(self.known))
        return {
            "items": [
                {
                    "name": r.name,
                    "scope": r.scope,
                    "why": r.why,
                    "since": r.since,
                    "until": r.until,
                    "times": r.times,
                    "trial": r.trial,
                }
                for r in found.values()
            ],
            "recent": list(reversed(self.recent)),
        }

    # The shared keys

    def _names(self, model: str) -> list[str]:
        connection = self.connection(model)
        return [model] if connection is None or connection == model else [model, connection]

    async def _of(self, name: str) -> Resting | None:
        raw = await self.shared.get(f"model:sick:{name}")
        try:
            return Resting(**json.loads(raw)) if raw else None
        except (ValueError, TypeError):  # written by another version
            return None

    async def _all(self, models: Sequence[str]) -> dict[str, Resting]:
        names = list(dict.fromkeys(n for m in models for n in self._names(m)))
        found = await asyncio.gather(*(self._of(n) for n in names))
        return {n: r for n, r in zip(names, found, strict=True) if r is not None}

    async def _claim(self, sick: list[Resting]) -> bool:
        for i, r in enumerate(sick):
            if not await self.shared.set_once(f"model:trial:{r.name}", "1", TRIAL_SECONDS):
                for mine in sick[:i]:
                    await self.shared.delete(f"model:trial:{mine.name}")
                return False
        return True

    async def _ask_again(self, model: str, connection: str | None) -> None:
        """A trial that failed for its own request says nothing: the next call may try."""
        for name in (model, connection):
            if name is not None:
                await self.shared.delete(f"model:trial:{name}")

    async def _several(self, model: str, connection: str) -> bool:
        """Whether several models of a connection fail together, or its own trial just failed.

        Returns:
            True when the connection is what is in trouble.
        """
        if (r := await self._of(connection)) is not None and r.trial:
            return True
        if not await self.shared.set_once(f"model:down:{connection}:{model}", "1", FAILURE_WINDOW):
            return False
        return await self.shared.incr(f"model:down:{connection}", FAILURE_WINDOW) >= MODELS_DOWN

    async def _rest(
        self, name: str, why: Why, seconds: float | None, *, asked: bool = False
    ) -> None:
        now = time.time()
        before = await self._of(name)
        if before is not None and not before.trial and before.until >= now + (seconds or 0):
            return  # calls that began together fail together: one rest
        times = 1 if before is None else before.times + before.trial
        if seconds is None:
            seconds = min(MAX_REST, REST_SECONDS * 2 ** (times - 1))
        elif not asked:
            seconds = min(MAX_REST, seconds)
        r = Resting(
            name=name,
            scope="model" if ":" in name else "connection",
            why=why,
            since=before.since if before is not None else now,
            until=now + seconds,
            times=times,
        )
        await self.shared.set(f"model:sick:{name}", json.dumps(r.__dict__), seconds + REMEMBERED)
        await self.shared.delete(f"model:trial:{name}")
        self._note("model_resting", r, seconds=round(seconds))

    def _note(self, event: str, r: Resting, **more: Any) -> None:
        from evokai.observability import telemetry

        said = {"model": r.name, "scope": r.scope, "why": r.why, "times": r.times, **more}
        log.log(logging.WARNING if event == "model_resting" else logging.INFO, event, extra=said)
        self.recent.append({"at": time.time(), "event": event, "name": r.name, "why": r.why})
        if event == "model_resting":
            telemetry.record("model_rests", 1, model=r.name, scope=r.scope, why=r.why)
