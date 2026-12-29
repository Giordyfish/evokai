"""Write the table of settings of ``docs/inheritance.md`` from the registry (``--check``: compare).

uv run python scripts/inheritance_docs.py           # write it
uv run python scripts/inheritance_docs.py --check   # exit 1 when it is stale
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from evokai.inheritance import Setting, settings

PAGE = Path(__file__).resolve().parents[1] / "docs" / "inheritance.md"
START, END = "<!-- settings:start -->", "<!-- settings:end -->"
TITLES = (("agent", "What an agent inherits"), ("application", "What an application inherits"))


def _default(s: Setting) -> str:
    if s.env:
        name = "EVOKAI_WAIT_*" if s.env == "wait_phrases" else f"EVOKAI_{s.env.upper()}"
        return f"`{name}`"
    if s.default is None:
        return "none"
    text = s.default if isinstance(s.default, str) else json.dumps(s.default)
    if s.options and s.default == list(s.options):
        return "all"
    if len(text) > 40:
        return "Evokai's text"
    return f"`{text}`" if text else "empty"


def _takes(s: Setting) -> str:
    if s.options:
        return ", ".join(f"`{x}`" for x in s.options)
    limits = f" {s.min:g} to {s.max:g}" if s.min is not None and s.max is not None else ""
    return s.kind + limits + (f" ({s.unit})" if s.unit else "")


def table() -> str:
    """The tables, one per scope.

    Returns:
        Markdown.
    """
    out = []
    for scope, title in TITLES:
        rows = [
            f"| `{s.id}` | {_takes(s)} | {_default(s)} | {s.lock} |"
            for s in settings().values()
            if s.scope == scope and s.group != "capabilities"
        ]
        if scope == "agent":
            rows.append("| `capabilities.<id>` | `{enabled, config}` | off | fixed |")
        else:
            rows.append("| `grants.<kind>:<name>` | bool, or a model's level | see below | lower |")
        head = "| Setting | Takes | Starts from | Lock |\n| --- | --- | --- | --- |"
        out.append(f"### {title}\n\n{head}\n" + "\n".join(rows))
    return "\n\n".join(out)


def rendered() -> str:
    """The page with the current tables.

    Returns:
        Markdown.
    """
    text = PAGE.read_text(encoding="utf-8")
    before, _, rest = text.partition(START)
    return f"{before}{START}\n\n{table()}\n\n{END}{rest.partition(END)[2]}"


def current() -> bool:
    """Whether the page matches the registry.

    Returns:
        True when it does.
    """
    return PAGE.read_text(encoding="utf-8") == rendered()


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(
            0 if current() else "docs/inheritance.md is stale: run scripts/inheritance_docs.py"
        )
    PAGE.write_text(rendered(), encoding="utf-8")
