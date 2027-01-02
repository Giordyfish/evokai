"""YAML somebody else wrote: read without letting a few lines become gigabytes.

An alias (``*name``) repeats a value without copying it, so ten short lines can name billions of
items: harmless while nobody walks them, fatal for the first ``str`` or ``json.dumps``. Here the
size a document has once every alias is written out is counted before anything is built.
"""

from __future__ import annotations

from typing import Any

import yaml

MAX_CHARS = 2_000_000
MAX_NODES = 100_000
"""The most values a document holds with its aliases written out."""
MAX_DEPTH = 100


class YamlError(ValueError):
    """A document that is not read. Its text says why, without quoting it."""


def _size(node: yaml.Node, seen: dict[int, int], above: set[int], limit: int) -> int:
    """How many values and thousands of characters a node holds, its aliases written out.

    Returns:
        The count.

    Raises:
        YamlError: It holds itself, or more than the limit.
    """
    at = id(node)
    if at in seen:
        return seen[at]
    if at in above or len(above) > MAX_DEPTH:
        raise YamlError("the YAML holds itself, or is nested too deeply")
    above.add(at)
    total = 1
    if isinstance(node, yaml.ScalarNode):
        total += len(node.value) // 1_000
    else:
        for item in node.value:
            for part in item if isinstance(item, tuple) else (item,):
                total += _size(part, seen, above, limit)
                if total > limit:
                    raise YamlError("the YAML is too large once its aliases are written out")
    above.discard(at)
    seen[at] = total
    return total


def load(text: str | bytes, *, max_chars: int = MAX_CHARS, max_nodes: int = MAX_NODES) -> Any:
    """Read a YAML document with the safe types only.

    Args:
        text: The document.
        max_chars: The longest document read.
        max_nodes: The most values it may hold, its aliases written out.

    Returns:
        Its value (None when it is empty).

    Raises:
        YamlError: It is not YAML, or it is too large.
    """
    if len(text) > max_chars:
        raise YamlError("the YAML is too long")
    loader = yaml.SafeLoader(text)
    try:
        node = loader.get_single_node()
        if node is None:
            return None
        _size(node, {}, set(), max_nodes)
        return loader.construct_document(node)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark is not None else ""
        raise YamlError(f"this is not valid YAML{where}") from e
    except YamlError:
        raise
    except (RecursionError, ValueError, OverflowError) as e:
        raise YamlError("the YAML cannot be read") from e
    finally:
        loader.dispose()
