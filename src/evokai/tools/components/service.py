"""Showing components: the two tools, what a group says once opened, and the checks of the data.

The agent always has the same two tools, so the cached part of a request does not change while a
conversation opens groups: ``ui_components`` opens a group (its description is the whole index, one
line per group) and answers with the full description of its components; ``ui_show`` shows one. The
groups an agent always has open are in its instructions, like its preloaded skills.

What the agent opened is kept with the conversation. Its description stays in the history as the
tool's answer; when the history no longer holds it (an old message left the window, a summary took
its place) ``recall`` puts it back, once, at the start of what the model reads.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from evokai.core import schemas
from evokai.guard import pii
from evokai.tools import visuals
from evokai.tools.components import catalog as c
from evokai.tools.components import text as words
from evokai.tools.components.compute import Now
from evokai.tools.components.fields import _paragraphs

if TYPE_CHECKING:
    from evokai.agents.definitions import AgentDef, ComponentDef
    from evokai.guard.engine import TurnGuard

OPEN = "ui_components"
SHOW = "ui_show"
APP_GROUP = "app"
"""The group of the components an application adds."""
MAX_DEPTH = 3
MAX_PARTS = 40
MAX_BYTES = 65_536
"""The largest component, as compact JSON."""

_SCHEMES = ("https://", "http://", "mailto:", "tel:")
_MEDIA_COMPONENTS = frozenset({"image", "gallery", "video", "audio"})
_MEDIA_KEYS = frozenset({"image", "poster", "before_image", "after_image", "images"})
_REQUIRED = frozenset({"url"})
_FIGURES = frozenset({
    "value", "values", "previous", "change", "target", "minimum", "amount", "unit_price", "price",
    "total", "average", "shipping", "count",
})  # fmt: skip
"""Fields that hold a figure of the data (``chart_from_tools`` checks them)."""
_PARTS = re.compile(r"\b(fact|status|action|part|unit)\b")
_BIDI = _paragraphs(6_000)


class Refused(ValueError):
    """Data that cannot be shown; the message is for the model."""


@dataclass
class Checks:
    """What a component's text and addresses go through before the person sees them."""

    link: Callable[[str], bool]
    clean: Callable[[str], str]
    now: Now
    others: str = "Other"
    figures: set[float] | None = None
    """What the tools returned in this turn, when every figure must come from them."""
    uploads: bool = False
    """The person may attach files to this agent."""
    dropped: list[str] = field(default_factory=list)
    """Optional addresses left out."""
    parts: int = 0


def allowed(agent: AgentDef) -> list[str]:
    """The groups the agent may use, in the catalog's order, then the application's own.

    Returns:
        Names; empty when components are off.
    """
    d = agent.client_tools.components
    if not d.enabled:
        return []
    names: list[str] = [g for g in c.GROUP_NAMES if g in d.groups]
    return [*names, APP_GROUP] if d.custom else names


def always_open(agent: AgentDef) -> list[str]:
    """The groups whose description is in the agent's instructions.

    Returns:
        Names (never one the agent may not use).
    """
    return [g for g in allowed(agent) if g in agent.client_tools.components.open]


def _on_demand(agent: AgentDef) -> list[str]:
    always = always_open(agent)
    return [g for g in allowed(agent) if g not in always]


def tools(agent: AgentDef) -> list[dict[str, Any]]:
    """``ui_components`` and ``ui_show``, the same for the whole conversation.

    Returns:
        Tool definitions (name, description, schema); none when components are off, and no
        ``ui_components`` when every group is always open.
    """
    if not allowed(agent):
        return []
    out = []
    if groups := _on_demand(agent):
        use = {g.name: g.use for g in c.GROUPS}
        own = ", ".join(x.name for x in agent.client_tools.components.custom)
        use[APP_GROUP] = f"this application's own: {own}"
        index = "\n".join(f"- {g}: {use[g]}" for g in groups)
        out.append({
            "name": OPEN,
            "description": (
                "Open a group of interface parts to show in your answers with ui_show. A group "
                "stays open for the whole conversation: open it once, when a part says it better "
                f"than text.\n{index}"
            ),
            "schema": {
                "type": "object",
                "properties": {"group": {"type": "string", "enum": groups}},
                "required": ["group"],
            },
        })
    out.append({
        "name": SHOW,
        "description": (
            "Show an interface part in your answer, where you call it: use the names and fields "
            "of an open group, and data you have, never invented. Then do not repeat in words "
            "what it shows. At most two or three in one answer."
        ),
        "schema": {
            "type": "object",
            "properties": {
                "component": {"type": "string"},
                "props": {"type": "object", "description": "Its fields"},
            },
            "required": ["component", "props"],
        },
    })
    return out


def _custom(agent: AgentDef) -> dict[str, ComponentDef]:
    return {x.name: x for x in agent.client_tools.components.custom}


def describe_group(agent: AgentDef, group: str, *, uploads: bool = False) -> str:
    """The full description of a group's components.

    Args:
        agent: The agent (its application's own components are in its definition).
        group: The group.
        uploads: The person may attach files (else ``file_upload`` is left out).

    Returns:
        A heading, one line per component, the shared shapes and the group's rules.
    """
    if group == APP_GROUP:
        lines = [
            f"- {x.name}: {x.description} {json.dumps(x.parameters, separators=(',', ':'))}"
            for x in agent.client_tools.components.custom
        ]
        return "\n".join([f"Components: {group}", *lines])
    mine = [x for x in c.COMPONENTS.values() if x.group == group]
    if not uploads:
        mine = [x for x in mine if x.name != "file_upload"]
    lines = [f"- {x.name}: {x.use}. {x.shape}" for x in mine]
    return "\n".join([
        f"Components: {group}",
        *lines,
        _legend(" ".join(x.shape for x in mine)),
        *([c.NOTES[group]] if group in c.NOTES else []),
    ])


def _legend(shapes: str) -> str:
    used = set(_PARTS.findall(shapes))
    return " ".join([*(f"{k} = {v}." for k, v in c.LEGEND.items() if k in used), c.VALUES])


def instructions(agent: AgentDef, *, uploads: bool = False) -> str:
    """What the agent's instructions hold of its always open groups.

    Returns:
        Their descriptions, or an empty text.
    """
    groups = always_open(agent)
    if not groups:
        return ""
    return "\n\n".join([
        "Interface parts you can show with ui_show:",
        *(describe_group(agent, g, uploads=uploads) for g in groups),
    ])


def recall(messages: Sequence[Any], agent: AgentDef, opened: Iterable[str], uploads: bool) -> Any:
    """What the model reads, with the description of each open group it no longer holds.

    Args:
        messages: The history as the model gets it (``evokai.sessions.history.Stored``).
        agent: The agent.
        opened: The groups the conversation opened.
        uploads: The person may attach files.

    Returns:
        The same messages, or a copy whose first question starts with the missing descriptions.
    """
    always = always_open(agent)
    wanted = [g for g in allowed(agent) if g in set(opened) and g not in always]
    if not wanted or not messages:
        return messages
    held = {
        g
        for x in messages
        for b in x.content
        if isinstance(b, dict) and (r := b.get("toolResult")) and r.get("name") == OPEN
        for g in wanted
        if f"Components: {g}\n" in str(r.get("text") or "")
    }
    missing = [describe_group(agent, g, uploads=uploads) for g in wanted if g not in held]
    first = next((n for n, x in enumerate(messages) if x.role == "user"), None)
    if not missing or first is None:
        return messages
    note = "[Interface parts already open in this conversation]\n" + "\n\n".join(missing)
    out = list(messages)
    out[first] = replace(out[first], content=[{"text": note}, *out[first].content])
    return out


def _why(e: ValidationError) -> str:
    said = []
    for x in e.errors(include_url=False)[:4]:
        where = ".".join(str(y + 1) if isinstance(y, int) else str(y) for y in x["loc"])
        msg = str(x["msg"]).removeprefix("Value error, ")
        said.append(f"{where}: {msg}" if where else msg)
    return "; ".join(said)


def _signature(agent: AgentDef, name: str) -> str:
    if name in (own := _custom(agent)):
        return f"{name}: {json.dumps(own[name].parameters, separators=(',', ':'))}"
    x = c.COMPONENTS[name]
    return f"{name}: {x.shape}\n{_legend(x.shape)}"


def available(agent: AgentDef, *, uploads: bool = False) -> list[str]:
    """The components the agent may show.

    Returns:
        Their names, the application's own last.
    """
    groups = allowed(agent)
    return [
        *(
            x.name
            for x in c.COMPONENTS.values()
            if x.group in groups and (uploads or x.name != "file_upload")
        ),
        *_custom(agent),
    ]


def _address(url: str, checks: Checks, *, media: bool) -> bool:
    low = url.lower()
    path = low.startswith("/") and not low.startswith(("//", "/\\"))
    if "\\" in url or not (path or low.startswith("https://" if media else _SCHEMES)):
        return False
    try:
        if not path and low.startswith("http") and not urlsplit(url).hostname:
            return False
    except ValueError:
        return False
    return checks.link(url)


def _scrub(value: Any, checks: Checks, *, component: str = "", key: str = "") -> Any:
    """Check the addresses and clean the texts of checked data (nested parts did theirs).

    Returns:
        The data as the person may see it.

    Raises:
        Refused: An address the component needs is not allowed.
    """
    if isinstance(value, dict):
        if "component" in value and "props" in value and set(value) == {"component", "props"}:
            return value
        out = {}
        for k, v in value.items():
            if isinstance(v, str) and (k == "url" or k in _MEDIA_KEYS):
                media = k in _MEDIA_KEYS or component in _MEDIA_COMPONENTS
                if _address(v, checks, media=media):
                    out[k] = v
                    continue
                if component in _MEDIA_COMPONENTS and k in _REQUIRED:
                    raise Refused(f"the address {v[:120]} is not allowed by this application")
                checks.dropped.append(v[:120])
                out[k] = None
            else:
                # A table's cells are texts, whatever their columns are called.
                cells = component == "table" and k == "rows"
                out[k] = (
                    pii.transform_any(v, checks.clean)
                    if cells
                    else _scrub(v, checks, component=component, key=k)
                )
        return out
    if isinstance(value, list):
        if key in _MEDIA_KEYS and all(isinstance(x, str) for x in value):
            good = [x for x in value if _address(x, checks, media=True)]
            checks.dropped += [x[:120] for x in value if x not in good]
            return good
        return [_scrub(x, checks, component=component, key=key) for x in value]
    return checks.clean(value) if isinstance(value, str) else value


def _figures(value: Any, columns: Any = None) -> list[float]:
    """The figures in a component's data (nested parts are checked on their own).

    Returns:
        Them, in order.
    """
    out: list[float] = []
    if isinstance(value, dict):
        if set(value) == {"component", "props"}:
            return out
        for k, v in value.items():
            if k == "rows" and columns:
                keys = {x["key"] for x in columns if x["type"] in {"number", "change"}}
                out += [float(r[x]) for r in v for x in keys if r.get(x) is not None]
            elif k in _FIGURES and isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(float(v))
            elif k in _FIGURES and isinstance(v, list):
                out += [float(x) for x in v if isinstance(x, (int, float))]
            elif isinstance(v, (dict, list)):
                out += _figures(v)
    elif isinstance(value, list):
        for v in value:
            out += _figures(v)
    return out


def _grounded(component: str, data: dict[str, Any], checks: Checks) -> None:
    group = c.COMPONENTS[component].group if component in c.COMPONENTS else ""
    if checks.figures is None or group in {"forms", ""}:
        return
    if component == "chart":
        loose = visuals.ungrounded(data, checks.figures)
    else:
        given = _figures(data, data.get("columns") if component == "table" else None)
        loose = [v for v in given if not visuals.found(v, checks.figures)]
    if loose:
        shown = ", ".join(f"{v:g}" for v in loose[:6])
        raise Refused(
            f"no tool returned {shown} in this turn: read the data with the tools, then show the "
            "values as they are"
        )


def _children(data: dict[str, Any], one: Callable[[Any], dict[str, Any]]) -> dict[str, Any]:
    out = dict(data)
    if isinstance(out.get("children"), list):
        out["children"] = [one(x) for x in out["children"]]
    if isinstance(out.get("tabs"), list):
        out["tabs"] = [_children(x, one) for x in out["tabs"]]
    return out


def as_text(props: Any, checks: Checks) -> dict[str, Any]:
    """Data that cannot be drawn, as a readable text.

    Returns:
        A ``text`` component.
    """
    said = words.readable(props) or "-"
    return {"component": "text", "props": {"text": checks.clean(_BIDI(said))}}


def check(
    agent: AgentDef,
    name: str,
    props: dict[str, Any],
    checks: Checks,
    *,
    lenient: bool = False,
    depth: int = 1,
) -> dict[str, Any]:
    """Check a component and everything in it.

    Args:
        agent: The agent.
        name: The component.
        props: Its data as the model wrote it.
        checks: What texts and addresses go through.
        lenient: A part that cannot be shown becomes its text instead of refusing the whole.
        depth: How deep this one is.

    Returns:
        ``{component, props}``, checked, completed and cleaned.

    Raises:
        Refused: Not a component of the agent, or data that does not fit.
    """
    checks.parts += 1
    if checks.parts > MAX_PARTS:
        raise Refused(f"at most {MAX_PARTS} parts in one component")
    if depth > MAX_DEPTH:
        raise Refused(f"parts inside parts go at most {MAX_DEPTH} levels deep")
    if name == "text":
        try:
            data = c.Text.model_validate(props).model_dump()
        except ValidationError as e:
            raise Refused(_why(e)) from None
        return {"component": name, "props": {"text": checks.clean(data["text"])}}
    if name not in available(agent, uploads=checks.uploads):
        raise Refused(f"there is no component {name[:60]!r} for this agent")

    def part(x: dict[str, Any]) -> dict[str, Any]:
        try:
            return check(
                agent, x["component"], x["props"], checks, lenient=lenient, depth=depth + 1
            )
        except Refused as e:
            if lenient:
                return as_text(x["props"], checks)
            raise Refused(f"{x['component'][:60]}: {e}") from None

    if own := _custom(agent).get(name):
        try:
            errors = schemas.errors(own.parameters, props)
        except schemas.SchemaError as e:
            raise Refused(f"its schema cannot be applied: {str(e)[:200]}") from None
        if errors:
            first = errors[0]
            where = ".".join(str(x) for x in first.absolute_path)
            said = str(first.message)[:200]
            raise Refused(f"{where}: {said}" if where else said)
        return {"component": name, "props": _scrub_own(props, checks)}
    spec = c.COMPONENTS[name]
    if spec.model is None:
        drawn = visuals.to_chart(props, checks.others) if props.get("type") != "kpi" else None
        if drawn is None:
            raise Refused("points need a label and a number (donut and stacked at least 2)")
        data = drawn
    else:
        try:
            data = spec.model.model_validate(props).model_dump()
        except ValidationError as e:
            raise Refused(_why(e)) from None
    _grounded(name, data, checks)
    if spec.finish is not None:
        data = spec.finish(data, checks.now)
    data = _scrub(_children(data, part), checks, component=name)
    return {"component": name, "props": _without_none(data)}


def _scrub_own(value: Any, checks: Checks) -> Any:
    if isinstance(value, dict):
        return {str(k): _scrub_own(v, checks) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_own(v, checks) for v in value]
    if not isinstance(value, str):
        return value
    # Any text that is an address, whatever its field is called.
    if re.match(r"\s*(?:[a-z][a-z0-9+.-]*:|//)\S+\s*$", value, re.I) and not re.match(
        r"\s*\d{1,2}:\d{2}", value
    ):
        if _address(value.strip(), checks, media=False):
            return value.strip()
        checks.dropped.append(value[:120])
        return ""
    return checks.clean(value)


def _without_none(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: v if k == "rows" else _without_none(v) for k, v in value.items() if v is not None
        }
    return [_without_none(v) for v in value] if isinstance(value, list) else value


@dataclass
class Shown:
    """The outcome of ``ui_show``: the event for the client and what the model is told."""

    ok: bool
    text: str
    event: dict[str, Any] | None = None


def _event(call_id: str, part: dict[str, Any], w: words.Words) -> dict[str, Any]:
    return {
        "type": "component",
        "id": f"cmp_{call_id}",
        "component": part["component"],
        "props": part["props"],
        "text": words.text_of(part["component"], part["props"], w),
    }


def _told(part: dict[str, Any], checks: Checks) -> str:
    """What the model gets back: that it is shown, and what was computed.

    Returns:
        A short text.
    """
    out = ["Shown."]
    found: list[tuple[str, dict[str, Any]]] = []

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            if isinstance(x.get("component"), str) and isinstance(x.get("props"), dict):
                found.append((x["component"], x["props"]))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(part)
    for name, p in found:
        if name == "document":
            taxes = "".join(f", tax {t['percent']}% {t['amount']}" for t in p["taxes"])
            off = f", discount {p['discount']}" if p["discount"] else ""
            out.append(
                f"Computed: subtotal {p['subtotal']}{off}{taxes}, total {p['total']} "
                f"{p['currency']}."
            )
        elif name == "due_dates":
            groups = ", ".join(f"{g['when']} {g['total']}" for g in p["groups"])
            out.append(f"Computed: {groups} {p['currency']}.")
        elif name == "rating" and p.get("average") is not None:
            out.append(f"Average {p['average']}.")
        elif name in {"sparkline", "indicators", "figure"}:
            items = p.get("items") or [p]
            said = [
                f"{i['label']} {i['change']}%" for i in items if i.get("computed") and "change" in i
            ]
            if said:
                out.append(f"Changes: {', '.join(said)}.")
    if any(name in c.ANSWERED for name, _ in found):
        out.append("What the person sends will come as their next message: do not answer for them.")
    if checks.dropped:
        out.append(f"Left out, not allowed here: {', '.join(checks.dropped[:3])}.")
    return " ".join(out)


def show(
    agent: AgentDef,
    args: Mapping[str, Any],
    call_id: str,
    checks: Checks,
    w: words.Words,
    failures: dict[str, int],
) -> Shown:
    """Run ``ui_show``.

    The first time a component's data does not fit, the model gets the reason and the fields, and
    writes it again; the second time the person sees the data as text, so nothing is lost.

    Args:
        agent: The agent.
        args: The call's arguments: ``component`` and ``props`` (its fields beside ``component``
            are read too).
        call_id: The call.
        checks: What texts and addresses go through.
        w: The language's words, for the text form.
        failures: How many times each component failed in this turn (kept by the caller).

    Returns:
        What the model is told, and the event when something is shown.
    """
    name = str(args.get("component") or "").strip()
    props = args.get("props")
    if isinstance(props, str):
        try:
            props = json.loads(props)
        except ValueError:
            props = None
    if not isinstance(props, dict):
        props = {k: v for k, v in args.items() if k not in ("component", "props", "id")}
    if len(json.dumps(props, separators=(",", ":"), default=str)) > MAX_BYTES:
        return Shown(False, "Not shown: too much data for one component. Show less of it.")
    again = failures.get(name, 0) > 0
    try:
        part = check(agent, name, props, checks, lenient=again)
    except Refused as e:
        failures[name] = failures.get(name, 0) + 1
        ungrounded = str(e).startswith("no tool returned")
        if again and props and not ungrounded:
            part = as_text(props, checks)
            return Shown(True, f"Shown as plain text ({e}).", _event(call_id, part, w))
        known = name in available(agent, uploads=checks.uploads)
        hint = (
            ""
            if ungrounded
            else _signature(agent, name)
            if known
            else "Components: " + ", ".join(available(agent, uploads=checks.uploads))
        )
        return Shown(False, f"Not shown: {e}.\n{hint}".strip())
    return Shown(True, _told(part, checks), _event(call_id, part, w))


def checks_for(
    guard: TurnGuard | None, now: Now, *, others: str, uploads: bool, figures: set[float] | None
) -> Checks:
    """The checks of a turn: its guard's link policy, secrets and personal data.

    Returns:
        The checks.
    """

    def clean(text: str) -> str:
        if guard is None:
            return text
        text = guard.hide_secrets(text)
        mask = guard.card_mask
        return mask(text) if mask is not None else text

    def link(url: str) -> bool:
        return guard is None or (guard.link_allowed(url) and guard.hide_secrets(url) == url)

    return Checks(link=link, clean=clean, now=now, others=others, uploads=uploads, figures=figures)
