"""The examples a person can start a workflow from.

An example is a YAML file in ``examples/``, data and no code: what it is, the agents it needs, the
connectors it needs and a workflow. Any value may be written per language as ``{en: ..., it: ...}``.
In the workflow, ``server`` names one of the example's ``needs``: who creates it picks a server for
each. The workflow is created turned off, and from then on it is a workflow like any other.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

HERE = Path(__file__).parent / "examples"
LANGUAGES = ("en", "it")
Language = Literal["en", "it"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Need(_Model):
    """A connector the example works with."""

    id: str
    title: Any
    connectors: list[str]
    """The kinds of connector that fit."""
    tools: list[str]
    """The tools its steps call."""


class Example(_Model):
    """An example file."""

    id: str
    order: int = 0
    title: Any
    description: Any
    needs: list[Need] = Field(default_factory=list)
    agents: list[dict[str, Any]] = Field(default_factory=list)
    workflow: dict[str, Any]


def in_language(value: Any, language: Language) -> Any:
    """A value with every ``{en: ..., it: ...}`` replaced by the text of one language.

    Returns:
        A copy.
    """
    if isinstance(value, list):
        return [in_language(x, language) for x in value]
    if isinstance(value, dict):
        if set(value) == set(LANGUAGES):
            return in_language(value[language], language)
        return {k: in_language(v, language) for k, v in value.items()}
    return value


@lru_cache
def examples() -> dict[str, Example]:
    """The examples that ship with Evokai, in the order they are shown.

    Returns:
        By id.
    """
    found = [
        Example.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")))
        for p in sorted(HERE.glob("*.yaml"))
    ]
    return {x.id: x for x in sorted(found, key=lambda x: (x.order, x.id))}


def _nested(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for s in steps:
        out.append(s)
        for branch in s.get("branches") or []:
            out += _nested(branch.get("steps") or [])
    return out


def build(
    example: Example,
    language: Language,
    *,
    name: str,
    agents: dict[str, str],
    servers: dict[str, str],
    folders: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The agents and the workflow of an example, with the names and servers of who creates it.

    Args:
        example: The example.
        language: The language of its texts.
        name: The workflow's name.
        agents: From the example's name of an agent to the one it gets.
        servers: From a need to the MCP server picked for it.
        folders: From a need to the mailbox folder its mail triggers watch.

    Returns:
        The agents' fields, and the workflow's definition (turned off).
    """
    made = [{**in_language(a, language), "name": agents[a["name"]]} for a in example.agents]
    raw = in_language(example.workflow, language)
    raw |= {"name": name, "enabled": False}
    for step in _nested(raw["steps"]):
        if step["kind"] == "agent":
            step["agent"] = agents.get(step["agent"], step["agent"])
        if step["kind"] == "tool":
            step["server"] = servers.get(step["server"], step["server"])
    for t in raw.get("triggers") or []:
        if t["kind"] == "event" and t.get("agent"):
            t["agent"] = agents.get(t["agent"], t["agent"])
        if t["kind"] == "mail":
            need = t["server"]
            t.setdefault("folder", folders.get(need))
            t["server"] = servers.get(need, need)
    return made, raw
