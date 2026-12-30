"""Settings of a capability saved under an older pydantic-ai-harness, in today's names.

The harness renamed or removed settings at 1.0. An agent keeps its capabilities' settings as they
were saved, so they are converted when a definition is read (``agents.definitions``): agents saved
before, and files or API clients that still send the old names, keep working without a migration.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

RENAMED: dict[str, dict[str, str]] = {
    "exa_search": {"num_results": "max_results"},
    "keenable_search": {"num_results": "max_results"},
    "you_search": {"num_results": "max_results"},
    "file_system": {"protected_patterns": "read_only_patterns"},
    "modal_sandbox": {"workdir": "working_dir"},
    "boxd_sandbox": {"auto_suspend_timeout": "idle_timeout"},
    "e2b_sandbox": {"network": "network_options"},
    "stackone": {"api_key": "auth"},
    "peers": {"handle": "address"},
    "prompt_injection_defender": {"tool_filter": "tools"},
    "tool_output_limits": {"tool_filter": "tools"},
    "warn_on_cache_busts": {"min_prefix_tokens": "min_missed_tokens"},
}
"""Old name to new name, the value unchanged."""

REMOVED: dict[str, frozenset[str]] = {
    "clear_tool_results": frozenset({"preserve_loaded_capabilities"}),
    "sliding_window_compaction": frozenset({"preserve_loaded_capabilities"}),
    "summarizing_compaction": frozenset({
        "preserve_loaded_capabilities",
        "preserve_first_user_message",
    }),
    "relevance_compaction": frozenset({"preserve_loaded_capabilities"}),
    "file_system": frozenset({"cwd"}),
    "shell": frozenset({"cwd"}),
    "macroscope": frozenset({"cwd"}),
    "coder": frozenset({"workspace"}),
    "repo_context": frozenset({"workspace_dir", "traversal_tool_names", "traversal_path_arg"}),
    "planning": frozenset({"cache_ttl"}),
    "system_reminders": frozenset({"cache_ttl"}),
    "warn_on_cache_busts": frozenset({"cache_ttl_seconds"}),
}
"""Settings that no longer exist (most were already ignored before they were removed)."""


def _seconds(milliseconds: Any) -> dict[str, Any]:
    return {"timeout": float(milliseconds) / 1000}


def _idle_seconds(minutes: Any) -> dict[str, Any]:
    return {"idle_timeout": int(minutes) * 60}


def _missed_ratio(collapse: Any) -> dict[str, Any]:
    return {"min_missed_ratio": round(1 - float(collapse), 6)}


def _advisor(mode: Any) -> dict[str, Any]:
    return {"native": {"local": False}, "local": {"native": False}}.get(str(mode), {})


CONVERTED: dict[str, dict[str, Callable[[Any], dict[str, Any]]]] = {
    "exa_agent": {"timeout_ms": _seconds},
    "daytona_sandbox": {"auto_stop_interval": _idle_seconds},
    "warn_on_cache_busts": {"collapse_ratio": _missed_ratio},
    "advisor": {"mode": _advisor},
}
"""Old settings whose value changes too (another unit, or another way to say it)."""


def upgrade(capability: str, config: dict[str, Any]) -> dict[str, Any]:
    """A capability's settings with today's names and units.

    A setting saved with its new name wins over the old one. An old setting without a value (null)
    is left out: it meant the default. A value that cannot be converted is kept as it is, so
    building the capability refuses it by name.

    Args:
        capability: The id.
        config: The settings as saved.

    Returns:
        The settings (the same object when nothing is old).
    """
    renamed = RENAMED.get(capability, {})
    removed = REMOVED.get(capability, frozenset())
    converted = CONVERTED.get(capability, {})
    old = config.keys() & (renamed.keys() | removed | converted.keys())
    if not old:
        return config
    out = {k: v for k, v in config.items() if k not in old}
    for name in sorted(old - removed):
        value = config[name]
        if value is None:
            continue
        if name in renamed:
            new = {renamed[name]: value}
        else:
            try:
                new = converted[name](value)
            except (TypeError, ValueError):
                new = {name: value}
        for k, v in new.items():
            out.setdefault(k, v)
    return out
