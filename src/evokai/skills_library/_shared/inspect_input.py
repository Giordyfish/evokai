"""Print the structure of the input files and the reference paths to use in a build spec.

Run it first when you do not know the shape of a tool's result:
skill_run {script: "scripts/inspect_input.py", args: {} or {"file": "x.json"},
files: [{name, fromTool}]}. It prints, for every file under input/, its keys, types, list
lengths, a sample item and ready references (file:path) for placeholders, tables and charts.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from evokai_docs import Data, DocError, is_number, run

BUDGET = 5_600
"""Characters printed at most (the model gets 6,000)."""


def _type(value: object) -> str:
    if isinstance(value, bool):
        return "bool"
    if is_number(value):
        return "number"
    if isinstance(value, str):
        return "text"
    if value is None:
        return "null"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return f"list[{len(value)}]"
    return type(value).__name__


def _short(value: object, limit: int = 40) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _key(key: str) -> str:
    plain = key and all(ch.isalnum() or ch in "_- " for ch in key) and key.strip() == key
    return key if plain else f'["{key}"]'


def _join(path: str, key: str) -> str:
    k = _key(key)
    if not path or k.startswith("["):
        return f"{path}{k}"
    return f"{path}.{k}"


def describe(name: str, value: object, depth: int) -> list[str]:
    """Lines describing a value and the references into it.

    Args:
        name: The file name.
        value: Its parsed content.
        depth: How deep to go into objects.

    Returns:
        The lines.
    """
    lines: list[str] = []

    def ref(path: str) -> str:
        return f"{name}:{path}" if path else name

    def visit(v: object, path: str, level: int, indent: str) -> None:
        if isinstance(v, dict):
            if level >= depth:
                keys = ", ".join(list(v)[:12])
                lines.append(f"{indent}{ref(path) if path else name}: object {{{keys}}}")
                return
            for k, x in list(v.items())[:40]:
                p = _join(path, str(k))
                if isinstance(x, (dict, list)):
                    lines.append(f"{indent}{ref(p)}: {_type(x)}")
                    visit(x, p, level + 1, indent + "  ")
                else:
                    lines.append(f"{indent}{ref(p)} = {_short(x)} ({_type(x)})")
            if len(v) > 40:
                lines.append(f"{indent}... {len(v) - 40} more keys")
        elif isinstance(v, list):
            items = [x for x in v if isinstance(x, dict)]
            if items and len(items) == len(v):
                keys: dict[str, str] = {}
                for it in items:
                    for k, x in it.items():
                        if k not in keys or keys[k] == "null":
                            keys[k] = _type(x)
                cols = ", ".join(f"{k} ({t})" for k, t in list(keys.items())[:20])
                lines.append(f"{indent}rows of {len(v)}: {cols}")
                lines.append(f"{indent}sample: {_short(items[0], 300)}")
                first = next(iter(keys), "")
                label = next((k for k, t in keys.items() if t == "text"), first)
                num = next((k for k, t in keys.items() if t == "number"), first)
                lines.append(f"{indent}table/chart source: {ref(path)}")
                if label and num and items[0].get(label) is not None:
                    by = items[0].get(label)
                    by = int(by) if is_number(by) and float(by).is_integer() else by
                    lines.append(
                        f"{indent}one value: {ref(path)}[{label}={by}].{_key(num)} "
                        f"or {ref(path)}[0].{_key(num)}; all values: {ref(path)}.{_key(num)}"
                    )
                nested = {k: x for k, x in items[0].items() if isinstance(x, (dict, list))}
                if nested and level < depth:
                    for k, x in list(nested.items())[:5]:
                        p = f"{path}[0].{_key(k)}" if path else f"[0].{_key(k)}"
                        lines.append(f"{indent}{ref(p)}: {_type(x)}")
                        visit(x, p, level + 1, indent + "  ")
            elif v:
                lines.append(f"{indent}values ({_type(v[0])}): {_short(v[:6], 120)}")
                lines.append(f"{indent}first: {ref(path)}[0]; table/chart source: {ref(path)}")
            else:
                lines.append(f"{indent}(empty list)")
        else:
            lines.append(f"{indent}{ref(path)} = {_short(v, 200)} ({_type(v)})")

    visit(value, "", 0, "  ")
    return lines


def main(args: dict[str, object]) -> None:
    """Print the structure of the input files.

    Args:
        args: ``{}`` for every file, or ``{"file": "<name>"}``.

    Raises:
        DocError: No input files, or the named one is missing.
    """
    data = Data()
    names = [str(args["file"])] if args.get("file") else data.names()
    if not names:
        raise DocError(
            'no input files: pass the tool results with files: [{"name": "data.json", '
            '"fromTool": "<tool>"}]'
        )
    out: list[str] = []
    for depth in (4, 3, 2, 1):
        out = []
        for name in names:
            value = data.load(name)
            size = os.path.getsize(os.path.join(data.folder, name))
            kind = "CSV rows" if name.lower().endswith((".csv", ".tsv")) else _type(value)
            out.append(f"{name} ({kind}, {size:,} bytes)")
            out += describe(name, value, depth)
            out.append("")
        if len("\n".join(out)) <= BUDGET:
            break
    text = "\n".join(out).rstrip()
    if len(text) > BUDGET:
        text = (
            text[: BUDGET - 80].rsplit("\n", 1)[0] + '\n... cut: run again with {"file": "<name>"}'
        )
    print(text)
    print(
        "\nUse these as {{file:path|format}} in texts and as source/value in tables, charts and "
        "key figures. [key=value] picks an item of a list."
    )


if __name__ == "__main__":
    run(main)
