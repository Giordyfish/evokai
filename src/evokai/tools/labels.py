"""What a confirmation card says for a tool call that changes data.

Labels are data in the agent's definition, in the agent's language, written in Handlebars:

```yaml
confirm_labels:
  return_close: "Close the return {{returnId}}"
  order_refund:
    - 'Refund {{count orderIds}} orders as {{map reason "reasons"}}'
    - 'Refund order {{orderId}} as {{map reason "reasons"}}'
confirm_values:
  reasons: {damaged: "Damaged in transit", wrong_item: "Wrong item sent"}
```

The first template whose fields are all present and not empty wins. ``{{field}}`` prints the
argument (lists joined with commas, dotted paths reach inside objects), ``{{count field}}`` the
length of a list, ``{{map field "table"}}`` the argument through a table of ``confirm_values``.
Without a complete template the card names the tool and lists the call's arguments, in the
application's language.

A card never loses what will change (``confirm_card``). A label over ``LABEL_MAX`` characters gets
its long **values** shortened, each saying how many characters are left out, and is never dropped:
short values (a recipient) stay whole. The fields left out go with the card in full (``details``),
and voice says a short form that announces the rest (``spoken``).

Agent versions saved before Handlebars (``template_syntax: legacy``) keep the older grammar,
``{field}``, ``{field|count}`` and ``{field|map:table}``, as do workflow approvals
(``render_label``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from pydantic_handlebars import HandlebarsError, extract_dependencies

from evokai.agents.definitions import AgentDef
from evokai.agents.modules import LABEL_HELPERS, LABEL_TABLES, LABELS
from evokai.agents.templates import refuse_legacy
from evokai.core.errors import BadRequest
from evokai.i18n import message

_FIELD = re.compile(r"\{([A-Za-z0-9_.]+)(?:\|(count|map:[A-Za-z0-9_]+))?\}")
_MAP_TABLE = re.compile(r"(?:\{\{~?|\()\s*map\s+[^\s(){}]+\s+([^\s(){}~]+)")
"""The table argument of each ``map`` call (a mustache or a subexpression)."""
_BARE_HELPER = re.compile(r"\{\{\{?~?\s*(count|map|if|unless|each|with|lookup|log)\s*~?\}?\}\}")
"""A helper's name alone: Handlebars calls the helper, never prints the argument of that name."""
_MAPPED = re.compile(r"map\s+([^\s(){}\"']+)\s+[\"']([^\"']+)[\"']|\{([\w.]+)\|map:(\w+)\}")
"""A field printed through a table, in either grammar."""
LABEL_MAX = 2_000
"""The longest label a card shows; over it the long values are shortened."""
SHORT = 120
"""A value up to this long is never shortened on a card."""
_CAPS = (1_000, 500, 250, SHORT)
"""How long the values may stay, tried in order until the label fits."""
SPOKEN_MAX = 300
"""The longest label said aloud whole."""
_SPOKEN_VALUE = 80
_LOG = re.compile(r"(?:\{\{[#~]?|\()\s*log\b")
"""The ``log`` helper (not available in labels: it would write the arguments to the log)."""


def _value(args: dict[str, Any], path: str) -> Any:
    value: Any = args
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _render(template: str, args: dict[str, Any], tables: dict[str, dict[str, str]]) -> str | None:
    missing = False

    def field(m: re.Match[str]) -> str:
        nonlocal missing
        value = _value(args, m.group(1))
        if value is None or value == "" or value == []:
            missing = True
            return ""
        op = m.group(2) or ""
        if op == "count":
            return str(len(value)) if isinstance(value, list) else "1"
        items = value if isinstance(value, list) else [value]
        if op.startswith("map:"):
            table = tables.get(op[4:], {})
            items = [table.get(str(v), str(v)) for v in items]
        elif isinstance(value, _Items):
            return str(value)
        return ", ".join(str(v) for v in items)

    text = _FIELD.sub(field, template)
    return None if missing else text


class _Items(list):
    """A list argument: printed as its items joined with commas, up to ``cap`` characters.

    The list keeps every item, so ``{{count field}}`` stays true when it is shortened.
    """

    cap: int | None = None
    more: Callable[[int], str] | None = None
    """What says how many items are left out."""

    def __str__(self) -> str:
        shown: list[str] = []
        size = 0
        for i, v in enumerate(self):
            text = str(v)
            if self.cap is not None and self.more is not None and i and size + len(text) > self.cap:
                return ", ".join([*shown, self.more(len(self) - i)])
            shown.append(text)
            size += len(text) + 2
        return ", ".join(shown)


def _present(value: Any) -> Any:
    """The arguments without their empty values (None, "" and []), lists printable.

    Returns:
        The value, its empty fields left out.
    """
    if isinstance(value, dict):
        return {k: _present(v) for k, v in value.items() if not (v is None or v == "" or v == [])}
    if isinstance(value, _Items):
        return value
    if isinstance(value, list):
        return _Items(value)
    return value


class _Texts:
    """The card's own words, in the application's or the session's language."""

    def __init__(self, app: Any = None, session: Any = None) -> None:
        self.app, self.session = app, session

    def __call__(self, key: str, **params: Any) -> str:
        return message(self.app, key, session=self.session, **params)

    def more(self, n: int) -> str:
        return self("confirm.more", n=n)

    def clip(self, text: str, cap: int) -> str:
        """A text cut in its middle, saying how many characters are left out.

        Its end stays too: what matters may be there, and hiding the end is how a card is fooled.

        Returns:
            The text, whole when it is at most ``cap`` characters.
        """
        if len(text) <= cap:
            return text
        head = cap * 2 // 3
        tail = cap - head
        left = self("confirm.left", n=len(text) - cap)
        return f"{text[:head].rstrip()} [... {left} ...] {text[-tail:].lstrip()}"


def clip_text(text: str, cap: int, app: Any = None) -> str:
    """A text for a person, cut in its middle when too long, saying how much is left out.

    Returns:
        The text (a cut one is a little longer than ``cap``: it says so).
    """
    return _Texts(app).clip(text, cap)


def _shorten(value: Any, cap: int, texts: _Texts) -> Any:
    """The arguments with every text over ``cap`` characters shortened (lists keep their length).

    Returns:
        The shortened copy.
    """
    if isinstance(value, str):
        return texts.clip(value, cap)
    if isinstance(value, dict):
        return {k: _shorten(v, cap, texts) for k, v in value.items()}
    if isinstance(value, list):
        items = _Items(_shorten(v, cap, texts) for v in value)
        items.cap, items.more = cap, texts.more
        return items
    return value


def render_handlebars_label(
    template: str, args: dict[str, Any], tables: dict[str, dict[str, str]]
) -> str | None:
    """One Handlebars label template over a call's arguments.

    Rendered strictly over the arguments without their empty values, so a field that is missing
    or empty makes the template incomplete.

    Returns:
        The text, or None when a field it reads is missing or empty.
    """
    context = {**_present(args), LABEL_TABLES: tables}
    try:
        # The arguments are JSON already. The compiled function is called directly because the
        # public render turns every list back into a plain one, and a list must print joined.
        return LABELS._compile_fn(template)(context)
    except HandlebarsError:
        return None


def render_label(
    template: str, args: dict[str, Any], tables: dict[str, dict[str, str]]
) -> str | None:
    """One label template of the older grammar over a call's arguments (workflow approvals).

    Returns:
        The text, or None when a field it needs is missing.
    """
    return _render(template, args, tables)


def _templates(labels: str | list[str]) -> list[str]:
    return [labels] if isinstance(labels, str) else list(labels)


def check_labels(labels: dict[str, str | list[str]], tables: dict[str, dict[str, str]]) -> None:
    """Check an agent's Handlebars label templates when it is saved.

    Each template parses, calls only ``count``, ``map`` and the block helpers, and maps only
    through a table of ``confirm_values`` named in quotes. An old placeholder
    (``{field|count}``...) is 400 ``legacy_syntax``.

    Raises:
        BadRequest: ``label_template``, naming the tool and what is wrong.
    """
    for tool, value in labels.items():
        for template in _templates(value):
            where = f"Confirm label of {tool}"
            refuse_legacy(template, where, labels=True)
            try:
                LABELS.compile(template)
                deps = extract_dependencies(template, helpers=set(LABEL_HELPERS))
            except HandlebarsError as e:
                raise BadRequest(f"{where}: {e}", code="label_template") from e
            if _LOG.search(template):
                raise BadRequest(
                    f"{where}: the log helper is not available.", code="label_template"
                )
            if bare := _BARE_HELPER.search(template):
                name = bare[1]
                raise BadRequest(
                    f"{where}: {{{{{name}}}}} calls a helper; write {{{{this.{name}}}}} for the "
                    f"argument {name}.",
                    code="label_template",
                )
            for name in deps:
                # A name that is no longer a field once known as a helper is only ever called.
                if name not in extract_dependencies(template, helpers={*LABEL_HELPERS, name}):
                    raise BadRequest(
                        f"{where}: unknown helper {name} (count and map are available).",
                        code="label_template",
                    )
            for arg in _MAP_TABLE.findall(template):
                table = arg[1:-1] if len(arg) > 1 and arg[0] == arg[-1] and arg[0] in "\"'" else ""
                if table not in tables:
                    raise BadRequest(
                        f"{where}: map needs a table of confirm_values in quotes, not {arg}.",
                        code="label_template",
                    )


def _printed(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _fields(args: dict[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    """A call's arguments one per line, fields inside objects by their dotted path.

    An empty text or list is kept (it may clear something), an absent value (None) is not.

    Returns:
        (path, value) pairs.
    """
    out: list[tuple[str, Any]] = []
    for name, value in args.items():
        if isinstance(value, dict) and value:
            out += _fields(value, f"{prefix}{name}.")
        elif value is not None:
            out.append((f"{prefix}{name}", value))
    return out


def _tables_of(templates: list[str]) -> dict[str, str]:
    """Which table each field goes through in a tool's templates.

    Returns:
        Field path to table name.
    """
    return {(m[1] or m[3]): (m[2] or m[4]) for t in templates for m in _MAPPED.finditer(t)}


def describe_call(
    tool: str,
    args: dict[str, Any],
    templates: list[str],
    tables: dict[str, dict[str, str]],
    *,
    render: Callable[[str, dict[str, Any], dict[str, dict[str, str]]], str | None],
    app: Any = None,
    session: Any = None,
    hide: Callable[[str], str] | None = None,
    limit: int = LABEL_MAX,
) -> dict[str, Any]:
    """What a person reads before a call runs; never less than what will change.

    Args:
        tool: The tool.
        args: The call's arguments.
        templates: Its label templates, the first complete one wins.
        tables: The tables of ``map``.
        render: The grammar's renderer.
        app: The application (its language and own texts).
        session: The session, whose token may have chosen another language.
        hide: Takes secrets out of the arguments the card lists by itself.
        limit: The longest label.

    Returns:
        ``label``, ``spoken`` when the label is too long to be said, and ``details`` (fields in
        full, ``{name, value}``) when the label leaves something out.
    """
    texts = _Texts(app, session)
    hide = hide or (lambda t: t)
    mapped = _tables_of(templates)

    def shown(name: str, value: Any) -> str:
        table = tables.get(mapped.get(name, ""), {})
        if isinstance(value, list) and not any(isinstance(v, (dict, list)) for v in value):
            words = _Items(table.get(_printed(v), _printed(v)) for v in value)
            return hide(str(words)) if words else texts("confirm.empty")
        text = _printed(value)
        return hide(table.get(text, text)) if text else texts("confirm.empty")

    fields = [(name, shown(name, value)) for name, value in _fields(args)]

    def listed(cap: int | None) -> str:
        # Without a template: the tool and its arguments.
        name = texts("confirm.default", tool=tool)
        parts = [f"{k}: {v if cap is None else texts.clip(v, cap)}" for k, v in fields]
        if cap is not None:
            kept, size = 0, len(name)
            for p in parts:
                size += len(p) + 2
                if kept and size > limit:
                    break
                kept += 1
            if kept < len(parts):
                parts = [*parts[:kept], texts.more(len(parts) - kept)]
        return f"{name} ({', '.join(parts)})" if parts else name

    def written(template: str, cap: int | None) -> str | None:
        return render(template, args if cap is None else _shorten(args, cap, texts), tables)

    chosen: str | None = None
    whole: str | None = None
    for template in templates:
        # A template too long to render whole is complete all the same: its short form says so.
        whole = written(template, None)
        if whole or written(template, SHORT):
            chosen = template
            break
    else:
        whole = listed(None)

    def draw(cap: int) -> str | None:
        return listed(cap) if chosen is None else written(chosen, cap)

    label = whole or ""
    cut = not whole or len(whole) > limit
    if cut:
        for cap in _CAPS:
            label = draw(cap) or label
            if label and len(label) <= limit:
                break
        else:
            label = texts.clip(label, limit)
    card: dict[str, Any] = {"label": label}
    if cut:
        # The fields the label shortened; every one when it is not clear which.
        names = extract_names(chosen) if chosen is not None else set()
        long = [f for f in fields if len(f[1]) > SHORT]
        mine = [f for f in long if f[0] in names or f[0].split(".")[0] in names]
        card["details"] = [{"name": k, "value": v} for k, v in (mine or fields)]
    if len(label) > SPOKEN_MAX:
        brief = draw(_SPOKEN_VALUE) or label
        if len(brief) > SPOKEN_MAX:
            brief = brief[:SPOKEN_MAX].rsplit(" ", 1)[0]
        left = re.sub(r" \[\.\.\. .*? \.\.\.\] ", "... ", brief)
        card["spoken"] = f"{left}, {texts('confirm.spokenMore')}"
    return card


def extract_names(template: str) -> set[str]:
    """The arguments a label template reads, by their first name, in either grammar.

    Returns:
        The names (empty when they cannot be told).
    """
    names = {m[1].split(".")[0] for m in _FIELD.finditer(template)}
    try:
        read = extract_dependencies(template, helpers=set(LABEL_HELPERS))
    except HandlebarsError:
        return names
    return names | {n.split(".")[0] for n in read}


def confirm_card(
    agent: AgentDef,
    tool: str,
    args: dict[str, Any],
    app: Any = None,
    *,
    session: Any = None,
    hide: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """The confirmation card of a tool call (``describe_call`` with the agent's labels).

    Returns:
        ``label``, and ``details`` and ``spoken`` when the label leaves something out.
    """
    return describe_call(
        tool,
        args,
        _templates(agent.confirm_labels.get(tool) or []),
        agent.confirm_values,
        render=_render if agent.template_syntax == "legacy" else render_handlebars_label,
        app=app,
        session=session,
        hide=hide,
    )


def confirm_label(agent: AgentDef, tool: str, args: dict[str, Any], app: Any = None) -> str:
    """The confirmation card text for a tool call.

    Returns:
        The first complete template of the agent for this tool, else the tool and its arguments.
    """
    return confirm_card(agent, tool, args, app)["label"]


def waiting_details(calls: list[dict[str, Any]]) -> dict[str, Any]:
    """The ``details`` of a confirmation: for each item, the fields its label leaves out.

    Returns:
        ``{"details": [[{name, value}], ...]}``, or nothing when every label is whole.
    """
    details = [c.get("details") or [] for c in calls]
    return {"details": details} if any(details) else {}
