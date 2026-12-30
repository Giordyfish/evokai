"""When a compaction strategy of the harness runs: past the size the agent's settings give.

A strategy says how older messages are reduced, not when. ``CompactPast`` is the when, one per
strategy, so two strategies of an agent keep their own thresholds. It compacts the run's history
before Evokai builds what the model sees from it (``RunState.view``), so what is left is protected
and marked like any history. The strategy itself is not one of the agent's capabilities:
pydantic-ai would compact Evokai's view, whose messages are rebuilt at every request, and could not
tell which of them were kept.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from pydantic_ai import RunContext
from pydantic_ai._token_estimate import estimate_context_tokens
from pydantic_ai.capabilities import (
    AbstractCapability,
    CompactionModelRequest,
    CompactionRequest,
)
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import ModelRequestParameters

from evokai.capabilities.catalog import THRESHOLD_FRACTION, THRESHOLD_WINDOW


@dataclass
class CompactPast(AbstractCapability[Any]):
    """One strategy, run when the conversation is past its threshold."""

    strategy: AbstractCapability[Any]
    max_messages: int | None = None
    max_tokens: int | None = None
    max_fraction: float | None = None
    context_window: int | None = None
    fallback_context_window: int = THRESHOLD_WINDOW

    def __post_init__(self) -> None:
        """Check the settings.

        Raises:
            ValueError: Two token thresholds, or one out of range.
        """
        if self.max_tokens is not None and self.max_fraction is not None:
            raise ValueError("set max_tokens or max_fraction, not both")
        if self.max_fraction is not None and not 0 < self.max_fraction <= 1:
            raise ValueError("max_fraction must be greater than 0 and at most 1")
        for name in ("max_messages", "max_tokens", "context_window", "fallback_context_window"):
            value = getattr(self, name)
            if value is not None and value < 1:
                raise ValueError(f"{name} must be positive")
        if self.max_messages is None and self.max_tokens is None and self.max_fraction is None:
            self.max_fraction = THRESHOLD_FRACTION

    async def process_history(
        self, ctx: RunContext[Any], messages: list[ModelMessage]
    ) -> list[ModelMessage]:
        """Reduce the history when it is past the threshold.

        Returns:
            The history the run goes on with: the same one when it is short enough, the strategy
            had nothing to reduce, or Evokai already compacted it after a too-long error.
        """
        extra = getattr(ctx.deps, "extra", None) or {}
        if "fold" in extra or not self._past(ctx, messages):
            return messages
        request = CompactionRequest(
            reason="threshold",
            messages=list(messages),
            conversation_request=CompactionModelRequest(
                model=cast(Any, ctx.model),
                settings=cast(Any, ctx.model_settings),
                parameters=ctx.model_request_parameters or ModelRequestParameters(),
            ),
        )
        result = await self.strategy.compact_history(ctx, request)
        return messages if result is None else list(result.messages)

    def _past(self, ctx: RunContext[Any], messages: list[ModelMessage]) -> bool:
        if self.max_messages is not None and len(messages) > self.max_messages:
            return True
        limit = self.max_tokens
        if self.max_fraction is not None:
            window = self.context_window or ctx.model.context_window or self.fallback_context_window
            limit = max(1, int(window * self.max_fraction))
        return limit is not None and (
            estimate_context_tokens(messages, model_request_parameters=ctx.model_request_parameters)
            > limit
        )
