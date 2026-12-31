"""The texts of the tools a request declares: where a person's own words can be in them.

A tool's definition is written by whoever made the tool, and goes with every request. Personal data
is not looked for in it; the person's own words are, in what it says in words and in the values it
proposes. What a provider or a program matches by its exact spelling stays as it is: the names of
tools and of their fields, a grammar, a pattern, an address.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

_SAID = frozenset({
    "description",
    "title",
    "$comment",
    "server_description",
    "serverdescription",
    "instructions",
})
"""Fields that explain."""
_VALUES = frozenset({"enum", "const", "default", "example", "examples"})
"""Fields with values a call may hold: a placeholder in one is put back in the answer."""
_NAMED = frozenset({
    "properties",
    "patternproperties",
    "$defs",
    "definitions",
    "dependentschemas",
})
"""Fields whose keys are names of the tool's own."""
_WHERE = (
    ("tools",),
    ("functions",),
    ("response_format",),
    ("text", "format"),
    ("output_config", "format"),
    ("output_format",),
    ("generationConfig",),
    ("generation_config",),
)
"""Where each format keeps the tools it declares and the shape of the answer it asks for."""

Ref = tuple[Any, Any]
"""(holder, key) of a text."""


def texts(body: dict[str, Any]) -> list[Ref]:
    """The texts of a request's tools and of the schema of its answer, in any format.

    Returns:
        Where each one is.
    """
    out: list[Ref] = []
    for path in _WHERE:
        value: Any = body
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        out += _in(value)
    return out


def _in(value: Any) -> Iterator[Ref]:
    if isinstance(value, list):
        for v in value:
            yield from _in(v)
    if not isinstance(value, dict):
        return
    for k, v in value.items():
        name = k.lower() if isinstance(k, str) else ""
        if name in _SAID and isinstance(v, str):
            yield value, k
        elif name in _VALUES:
            yield from _every(value, k)
        elif name in _NAMED and isinstance(v, dict):
            for schema in v.values():
                yield from _in(schema)
        else:
            yield from _in(v)


def _every(holder: Any, key: Any) -> Iterator[Ref]:
    value = holder[key]
    if isinstance(value, str):
        yield holder, key
    elif isinstance(value, dict | list):
        for k in value if isinstance(value, dict) else range(len(value)):
            yield from _every(value, k)
