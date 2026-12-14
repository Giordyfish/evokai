"""The reasoning efforts a model takes, and the settings that ask for one (an ``efforts`` run).

An agent's eval cases run on its own model at each chosen reasoning effort, to see what each one
gains or loses: pass rate, mean score of the graded rubrics, latency, output tokens and the share
of the eval budget it used. Only the efforts the model takes are run; the others are listed with
the reason:

- ``no_reasoning``: the model does not reason, or takes no effort setting;
- ``not_accepted``: the model does not take this effort;
- ``chat_tools``: the model is called over Chat Completions, which refuses reasoning together with
  function tools on GPT-5.4, GPT-5.6 and GPT-6 (on Azure OpenAI, the agent's
  ``azure_api: responses`` calls it over the Responses API, which takes both).

The facts come from the model's pydantic-ai profile. OpenAI and Azure OpenAI models get the effort
as ``openai_reasoning_effort`` (sent as it is); the others as pydantic-ai's unified ``thinking``
(``False`` for ``none``), which each provider maps to its own setting.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from evokai.llm.catalog import bare

Effort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]
EFFORTS: tuple[str, ...] = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
"""Every effort, from the least reasoning to the most."""

REASONING_KEYS = (
    "thinking",
    "openai_reasoning_effort",
    "anthropic_thinking",
    "anthropic_effort",
    "google_thinking_config",
)
"""An agent's own reasoning settings, replaced by the effort under test."""

CHAT_TOOLS_PREFIXES = ("gpt-5.4", "gpt-5.6", "gpt-6")
"""Models whose Chat Completions refuse function tools while they reason (``gpt-5.4-pro`` is not
served there): pydantic-ai's ``openai_chat_function_tools_require_reasoning_off``, which its Azure
profile does not set."""


@dataclass(frozen=True)
class Facts:
    """What decides which efforts a model takes and how they are asked for."""

    model: str
    family: Literal["openai", "other"]
    """``openai``: OpenAI and Azure OpenAI models (``openai_reasoning_effort``)."""
    api: Literal["chat", "responses"] | None
    """OpenAI's API the model is called with (None for other families)."""
    profile: dict[str, Any]


def facts_of(name: str, model: Any, api: str) -> Facts:
    """The facts of a model object (``ModelCatalog.get``).

    Args:
        name: ``provider:model``.
        model: The pydantic-ai model.
        api: The agent's ``azure_api`` (for ``azure:`` models).

    Returns:
        The facts.
    """
    profile = dict(getattr(model, "profile", None) or {})
    if "openai_supports_reasoning" not in profile:
        return Facts(name, "other", None, profile)
    kind = type(model).__name__
    responses = kind == "OpenAIResponsesModel" or (name.startswith("azure:") and api == "responses")
    return Facts(name, "openai", "responses" if responses else "chat", profile)


def _chat_refuses_tools(facts: Facts) -> bool:
    if facts.family != "openai" or facts.api != "chat":
        return False
    if facts.profile.get("openai_chat_function_tools_require_reasoning_off"):
        return True
    name = bare(facts.model)
    return name.startswith(CHAT_TOOLS_PREFIXES) and not name.startswith("gpt-5.4-pro")


def accepted(facts: Facts) -> tuple[list[str], dict[str, str]]:
    """The efforts a model takes, and why each other one is left out.

    Returns:
        (efforts in order, {effort: reason}) with reasons ``no_reasoning``, ``not_accepted`` and
        ``chat_tools``.
    """
    p = facts.profile
    if not p.get("supports_thinking") and not p.get("openai_supports_reasoning"):
        return [], dict.fromkeys(EFFORTS, "no_reasoning")
    always = bool(p.get("thinking_always_enabled"))
    if facts.family == "openai":
        pinned = p.get("openai_reasoning_efforts")
        if pinned is not None:
            takes = set(pinned)
        else:
            takes = {"low", "medium", "high", "xhigh"}
            if p.get("openai_supports_reasoning_effort_none"):
                takes.add("none")
            if p.get("openai_supports_minimal_reasoning_effort", True):
                takes.add("minimal")
            if facts.api == "responses" or p.get("openai_chat_supports_max_reasoning_effort"):
                takes.add("max")
        if not takes:
            return [], dict.fromkeys(EFFORTS, "no_reasoning")
    elif p.get("anthropic_supports_effort"):
        takes = {"low", "medium", "high"}
        if p.get("anthropic_supports_xhigh_effort"):
            takes.add("xhigh")
        if p.get("anthropic_supports_max_effort", True):
            takes.add("max")
        if not always:
            takes.add("none")
    else:
        takes = {"low", "medium", "high"} | (set() if always else {"none"})
    efforts, skipped = [], {}
    refuses = _chat_refuses_tools(facts)
    for effort in EFFORTS:
        if effort not in takes:
            skipped[effort] = "not_accepted"
        elif refuses and effort != "none":
            skipped[effort] = "chat_tools"
        else:
            efforts.append(effort)
    return efforts, skipped


def settings_for(base: dict[str, Any], effort: str, facts: Facts) -> dict[str, Any]:
    """The agent's model settings with its own reasoning settings replaced by one effort.

    Returns:
        The settings.
    """
    out = {k: v for k, v in base.items() if k not in REASONING_KEYS}
    if effort == "none":
        out.pop("openai_reasoning_summary", None)  # nothing to summarize
    if facts.family == "openai":
        out["openai_reasoning_effort"] = effort
    else:
        out["thinking"] = False if effort == "none" else effort
    return out


def current_effort(settings: dict[str, Any]) -> str | None:
    """The effort an agent's settings ask for, if one of the named ones.

    Returns:
        The effort, or None (the model's default).
    """
    for key in ("openai_reasoning_effort", "anthropic_effort", "thinking"):
        value = settings.get(key)
        if value is False:
            return "none"
        if isinstance(value, str) and value in EFFORTS:
            return value
    return None


SKIP_NOTES = {
    "no_reasoning": "the model does not reason, or takes no effort setting",
    "not_accepted": "the model does not take this effort",
    "chat_tools": (
        "the model is called over Chat Completions, which refuses reasoning together with tools: "
        "set the agent's azure_api: responses to compare its efforts"
    ),
}
"""Why an effort is left out, for API messages (the console has its own texts)."""
