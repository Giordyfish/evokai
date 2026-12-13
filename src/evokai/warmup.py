"""What the first turn after a start would otherwise load: done at start, in the background.

The first turn of a process imported the model providers' modules (``pydantic_ai`` with the
OpenAI SDK, the prices table, the harness capabilities), built the HTTP client's TLS context and
connected to the database: on a small container that was most of a second more than any later
turn. ``warm_up`` does it while the process starts serving; a turn that comes first imports what
it needs as before (Python's import lock makes it wait for an import in progress, never repeat it).
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
from typing import Any

log = logging.getLogger("evokai.warmup")

MODULES = (
    "openai",
    "pydantic_ai.models.openai",
    "pydantic_ai.providers.azure",
    "pydantic_ai.providers.openai",
    "pydantic_ai.models.anthropic",
    "pydantic_ai.providers.anthropic",
    "pydantic_ai.models.bedrock",
    "genai_prices.data",
    "json_repair",
    "pydantic_ai_harness.compaction",
    "pydantic_ai_harness.detect_loops",
    "pydantic_ai_harness.repair_tool_arguments",
    "pydantic_ai_harness.tool_output_limits",
    "pydantic_ai_harness.file_system",
    "evokai.language_names",
    "evokai.locales",
)
"""Modules a turn imports when it first needs them (an extra that is not installed is skipped)."""


def import_ahead() -> int:
    """Import ``MODULES`` and build the models' shared HTTP client (in a worker thread).

    Returns:
        How many modules were imported.
    """
    done = 0
    for name in MODULES:
        # An optional extra that is not installed: the turn that needs it says so.
        with contextlib.suppress(Exception):
            importlib.import_module(name)
            done += 1
    with contextlib.suppress(Exception):
        from evokai.llm.catalog import model_http_client

        model_http_client()
    return done


async def warm_up(svc: Any) -> None:
    """Import ahead and open some database connections (never raises)."""
    try:
        imported, _ = await asyncio.gather(asyncio.to_thread(import_ahead), svc.db.warm())
        log.info("warmed_up", extra={"modules": imported})
    except Exception as e:  # a start never fails on this
        log.warning("warm_up_failed", extra={"error": type(e).__name__})
