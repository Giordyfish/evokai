"""How the models answered lately: for the console, and to leave a struggling one alone.

Nothing is called to find out: every model call of a turn or a run is noted (success or failure
and its latency), and the console reads the last ones of this process (``ModelHealth``).

A model that refuses calls for lack of capacity rests for a few seconds (``ModelRest``): meanwhile
the agents with a fallback start from it, instead of each waiting for the same refusal first. The
instances sharing a Redis rest a model together. When every model of a chain rests, the chain is
tried in its own order, as if none did.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from pydantic_ai.exceptions import ModelQuotaExceededError, ModelRateLimitError

from evokai.core.shared import SharedState
from evokai.llm.errors import is_capacity_error

log = logging.getLogger("evokai.models")

KEEP = 50
REST_SECONDS = 15.0
"""How long a model rests when its provider does not say."""
MAX_REST = 60.0
FAILURES = 2
"""Capacity errors within ``FAILURE_WINDOW`` that make a model rest (a throttled one at once)."""
FAILURE_WINDOW = 30.0


@dataclass
class _Call:
    at: float
    ok: bool
    latency_ms: int
    error: str = ""


@dataclass
class ModelHealth:
    """The last calls of every model."""

    calls: dict[str, deque[_Call]] = field(default_factory=dict)

    def record(self, model: str, *, ok: bool, latency_ms: int = 0, error: str = "") -> None:
        """Note a call."""
        self.calls.setdefault(model, deque(maxlen=KEEP)).append(
            _Call(time.time(), ok, latency_ms, error)
        )

    def snapshot(self) -> list[dict[str, Any]]:
        """Per model: calls kept, failures, median latency, last success and failure.

        Returns:
            One row per model, by name.
        """
        out = []
        for model, calls in sorted(self.calls.items()):
            ok = sorted(c.latency_ms for c in calls if c.ok)
            failed = [c for c in calls if not c.ok]
            last_ok = max((c.at for c in calls if c.ok), default=None)
            last_failed = failed[-1] if failed else None
            out.append({
                "model": model,
                "calls": len(calls),
                "failures": len(failed),
                "p50Ms": ok[len(ok) // 2] if ok else None,
                "lastOkAt": last_ok,
                "lastErrorAt": last_failed.at if last_failed else None,
                "lastError": last_failed.error if last_failed else None,
            })
        return out


class ModelRest:
    """The models that are resting, shared by the instances."""

    def __init__(self, shared: SharedState) -> None:
        """Create it.

        Args:
            shared: The shared state.
        """
        self.shared = shared

    async def failed(self, model: str, error: BaseException) -> None:
        """Note a failed call: a throttled model rests at once, a failing one at the second time."""
        if not is_capacity_error(error):
            return
        asked = getattr(error, "retry_after", None)
        throttled = getattr(error, "status_code", None) == 429 or isinstance(
            error, ModelRateLimitError
        )
        if isinstance(error, ModelQuotaExceededError):
            seconds = MAX_REST
        elif throttled or asked:
            seconds = min(MAX_REST, max(1.0, float(asked or REST_SECONDS)))
        elif await self.shared.incr(f"model:failed:{model}", FAILURE_WINDOW) >= FAILURES:
            seconds = REST_SECONDS
        else:
            return
        await self.shared.set(f"model:rest:{model}", "1", seconds)
        log.warning("model_resting", extra={"model": model, "seconds": round(seconds)})

    async def resting(self, models: list[str]) -> set[str]:
        """Which of these models rest now.

        Returns:
            Their names.
        """
        found = await asyncio.gather(*(self.shared.get(f"model:rest:{m}") for m in models))
        return {m for m, v in zip(models, found, strict=True) if v is not None}
