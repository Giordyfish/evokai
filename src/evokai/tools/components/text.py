"""A component in words: what a client that draws nothing shows (a channel, an older interface).

It is sent with every component, so an application that does not know one still has something to
show. Plain lines, no Markdown tables: Slack, Teams and an e-mail read them alike.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from evokai.i18n import pack
from evokai.tools.components.compute import minor

MAX_CHARS = 6_000
MAX_ROWS = 20
SIGNS = {"EUR": "€", "USD": "$", "GBP": "£"}
_MARKS = {
    "en": (",", "."),
    "it": (".", ","),
    "de": (".", ","),
    "es": (".", ","),
    "ro": (".", ","),
    "fr": ("\u202f", ","),
    "sv": ("\u00a0", ","),
}
"""Thousands and decimals, by language."""


class Words:
    """Numbers, dates and the few words of the text form, in one language."""

    def __init__(self, language: str = "en") -> None:
        """Args: language: a pack's language (``evokai.i18n.locale_of``)."""
        self.language = language
        found = pack(language)
        self.messages: dict[str, str] = found["messages"]
        self.months: list[str] = found.get("calendar", {}).get("months") or []

    def say(self, key: str, **values: Any) -> str:
        """A word or a sentence.

        Returns:
            The text.
        """
        text = self.messages[f"component.{key}"]
        for name, value in values.items():
            text = text.replace("{" + name + "}", str(value))
        return text

    def number(self, v: float, digits: int | None = None) -> str:
        """A figure with the language's separators.

        Returns:
            The figure.
        """
        thousands, point = _MARKS.get(self.language, _MARKS["en"])
        s = f"{abs(v):,.{digits}f}" if digits is not None else f"{abs(v):,.4f}".rstrip("0")
        whole, _, rest = s.rstrip(".").partition(".")
        out = whole.replace(",", thousands) + (point + rest if rest else "")
        return f"-{out}" if v < 0 and out.strip("0.,") else out

    def amount(self, v: float | None, unit: str | None = None) -> str:
        """A figure with its unit: money for a currency, else the unit after it.

        Returns:
            e.g. ``€1,234.50``, ``1.234,50 €``, ``12%``, ``40 pieces``.
        """
        if v is None:
            return "-"
        if unit and len(unit) == 3 and unit.isalpha() and unit.isupper():
            s, sign = self.number(v, minor(unit)), SIGNS.get(unit, unit)
            if self.language == "en":
                gap = "" if len(sign) == 1 else "\u00a0"
                return f"-{sign}{gap}{s[1:]}" if s.startswith("-") else f"{sign}{gap}{s}"
            return f"{s}\u00a0{sign}"
        if unit == "%":
            return f"{self.number(v)}%"
        return f"{self.number(v)}\u00a0{unit}" if unit else self.number(v)

    def day(self, v: str | None) -> str:
        """A date, with its time when it has one.

        Returns:
            e.g. ``8 January 2027, 09:00``.
        """
        try:
            d = date.fromisoformat(str(v)[:10])
        except ValueError:
            return str(v or "")
        month = self.months[d.month - 1] if len(self.months) == 12 else f"{d:%B}"
        return f"{d.day} {month} {d.year}" + (f", {str(v)[11:16]}" if len(str(v)) > 10 else "")

    def change(self, v: float | None, unit: str = "%") -> str:
        """A change with its sign.

        Returns:
            e.g. ``+10%``.
        """
        if v is None:
            return ""
        return ("+" if v > 0 else "") + self.amount(v, unit)


def _state(s: dict[str, Any] | None) -> str:
    return s["label"] if s else ""


def _pair(label: str, *values: str) -> str:
    said = ", ".join(v for v in values if v)
    return f"{label}: {said}" if said else label


def _facts(p: dict[str, Any]) -> list[str]:
    return [f"{x['label']}: {x['value']}" for x in p.get("fields") or []]


def _links(p: dict[str, Any]) -> list[str]:
    return [f"{a['label']}: {a['url']}" for a in p.get("actions") or [] if a.get("url")]


def _parts(p: dict[str, Any], w: Words) -> list[str]:
    return [text_of(c["component"], c["props"], w) for c in p.get("children") or []]


def _more(items: list[Any], w: Words) -> list[str]:
    return [w.say("more", n=len(items) - MAX_ROWS)] if len(items) > MAX_ROWS else []


def _figure(p: dict[str, Any], w: Words) -> str:
    return _pair(
        p["label"],
        w.amount(p["value"], p.get("unit")),
        w.change(p.get("change"), p.get("change_unit") or "%"),
        p.get("note") or "",
    )


def _cell(v: Any, column: dict[str, Any], w: Words) -> str:
    if v is None:
        return "-"
    kind = column["type"]
    if kind == "number":
        return w.amount(v, column.get("unit"))
    if kind == "change":
        return w.change(v, column.get("unit") or "%")
    if kind == "date":
        return w.day(v)
    return _state(v) if kind == "status" else str(v)


def _table(p: dict[str, Any], w: Words) -> list[str]:
    first, *others = p["columns"]
    return [
        _pair(
            _cell(row.get(first["key"]), first, w),
            *(f"{c['label']} {_cell(row.get(c['key']), c, w)}" for c in others),
        )
        for row in p["rows"][:MAX_ROWS]
    ] + _more(p["rows"], w)


def _form(p: dict[str, Any], w: Words) -> list[str]:
    return [
        _pair(
            f["label"],
            ", ".join(f["options"]) if f.get("options") else "",
            w.say("filled", value=_value(f["value"], w)) if f.get("value") is not None else "",
        )
        for f in p["fields"]
    ]


def _value(v: Any, w: Words) -> str:
    if isinstance(v, bool):
        return w.say("yes" if v else "no")
    return ", ".join(map(str, v)) if isinstance(v, list) else str(v)


def _options(p: dict[str, Any], _w: Words) -> list[str]:
    return [_pair(o["label"], o.get("detail") or "", o.get("note") or "") for o in p["options"]]


def _chart(p: dict[str, Any], w: Words) -> list[str]:
    unit = {"eur": "EUR", "pct": "%", "ms": "ms"}.get(str(p.get("unit")))
    return [_pair(x["label"], w.amount(x["value"], unit)) for x in p["points"]]


def _document(p: dict[str, Any], w: Words) -> list[str]:
    cur = p["currency"]
    out = [
        _pair(
            x["description"],
            f"{w.amount(x['quantity'], x.get('unit'))} × {w.amount(x['unit_price'], cur)}",
            w.change(-x["discount_percent"]) if x.get("discount_percent") else "",
        )
        + f" = {w.amount(x['amount'], cur)}"
        for x in p["lines"][:MAX_ROWS]
    ] + _more(p["lines"], w)
    out.append(_pair(w.say("subtotal"), w.amount(p["subtotal"], cur)))
    if p["discount"]:
        percent = w.amount(p["discount_percent"], "%")
        out.append(_pair(f"{w.say('discount')} {percent}", w.amount(-p["discount"], cur)))
    if p.get("shipping"):
        out.append(_pair(w.say("shipping"), w.amount(p["shipping"], cur)))
    name = p.get("tax_name") or w.say("tax")
    out += [
        _pair(f"{name} {w.amount(t['percent'], '%')}", w.amount(t["amount"], cur))
        for t in p["taxes"]
    ]
    out.append(_pair(w.say("total"), w.amount(p["total"], cur)))
    return out + ([p["notes"]] if p.get("notes") else [])


def _dues(p: dict[str, Any], w: Words) -> list[str]:
    out = []
    for g in p["groups"]:
        out.append(_pair(w.say(g["when"]), w.amount(g["total"], p["currency"])))
        out += [
            "- " + _pair(
                w.day(x["date"]), x["title"], x.get("detail") or "",
                w.amount(x["amount"], p["currency"]),
            )
            for x in g["items"]
        ]  # fmt: skip
    return out


def _member(m: dict[str, Any], depth: int = 0) -> list[str]:
    own = "  " * depth + "- " + _pair(m["name"], m.get("role") or "")
    return [own, *(line for x in m.get("team") or [] for line in _member(x, depth + 1))]


def _step(x: dict[str, Any], w: Words) -> str:
    return "- " + _pair(x["label"], w.say(x["state"]), x.get("note") or "")


def _list(p: dict[str, Any], _w: Words) -> list[str]:
    return [
        "- " + _pair(
            x["title"], x.get("detail") or "", x.get("value") or "", _state(x.get("status")),
            x.get("url") or "",
        )
        for x in p["items"]
    ]  # fmt: skip


def _one(p: dict[str, Any], *keys: str) -> list[str]:
    return [str(p[k]) for k in keys if p.get(k)]


def _rating(p: dict[str, Any], w: Words) -> list[str]:
    out = []
    if p.get("average") is not None:
        out.append(w.say("stars", n=w.number(p["average"]), count=p.get("count") or "-"))
    return out + _one(p, "ask")


_BODY: dict[str, Callable[[dict[str, Any], Words], list[str]]] = {
    "text": lambda p, _w: [p["text"]],
    "box": lambda p, w: [*_one(p, "text"), *_parts(p, w), *_one(p, "note")],
    "grid": _parts,
    "tabs": lambda p, w: [
        "\n".join([x["label"].upper(), *_one(x, "text"), *_parts(x, w)]) for x in p["tabs"]
    ],
    "carousel": lambda p, w: [
        "- " + _pair(
            x["title"], x.get("text") or "",
            w.amount(x["value"], x.get("unit")) if x.get("value") is not None else "",
            x.get("url") or "",
        )
        for x in p["items"]
    ],
    "dialog": lambda p, w: [*_one(p, "text"), *_parts(p, w)],
    "divider": lambda p, _w: [p.get("label") or "---"],
    "table": _table,
    "list": _list,
    "chart": _chart,
    "map": lambda p, _w: [
        f"{n}. " + _pair(x["label"], x.get("detail") or "", x.get("time") or "")
        for n, x in enumerate(p["points"], 1)
    ],
    "card": lambda p, _w: [*_facts(p), *_links(p)],
    "status": lambda p, _w: ["- " + _pair(x["label"], _state(x["status"])) for x in p["items"]],
    "form": _form,
    "text_field": lambda p, w: _single(p, w, "value"),
    "long_text": lambda p, w: _single(p, w, "value"),
    "single_choice": _options,
    "multiple_choice": _options,
    "slider": lambda p, w: [
        f"{w.amount(p['min'], p.get('unit'))} - {w.amount(p['max'], p.get('unit'))}"
    ],
    "date_time": lambda p, _w: [", ".join(s["time"] for s in p["slots"] if not s["taken"])],
    "button": lambda p, _w: [
        "- " + _pair(a["label"], a.get("url") or "", a.get("copy_text") or "") for a in p["actions"]
    ],
    "image": lambda p, _w: _one(p, "alt", "caption", "url"),
    "gallery": lambda p, _w: ["- " + _pair(x["alt"], x.get("url") or "") for x in p["images"]],
    "video": lambda p, _w: _one(p, "caption", "url"),
    "audio": lambda p, _w: _one(p, "transcript", "url"),
    "figure": lambda p, w: [_figure(p, w)],
    "indicators": lambda p, w: [_figure(x, w) for x in p["items"]],
    "goal": lambda p, w: [
        w.say(
            "goal",
            value=w.amount(p["value"], p.get("unit")),
            target=w.amount(p["target"], p.get("unit")),
            percent=w.amount(round(p["value"] / p["target"] * 100, 1), "%"),
        )
    ],
    "sparkline": lambda p, w: [
        _pair(
            x["label"],
            " → ".join(w.amount(v, p.get("unit")) for v in (x["values"][0], x["values"][-1])),
            w.change(x.get("change")),
        )
        for x in p["items"]
    ],
    "traffic_light": lambda p, _w: [
        "- " + _pair(x["label"], x["note"], x.get("detail") or "") for x in p["items"]
    ],
    "comparison": lambda p, w: [
        _pair(
            r["label"],
            *(
                f"{c} {v}" + (f" ({w.say('best')})" if r.get("best") == c else "")
                for c, v in zip(p["columns"], r["values"], strict=True)
            ),
        )
        for r in p["rows"]
    ],
    "before_after": lambda p, _w: [
        *(f"{c['label']}: {c['before']} → {c['after']}" for c in p["changes"]),
        *_one(p, "alt"),
    ],
    "pros_cons": lambda p, _w: [*(f"+ {x}" for x in p["pros"]), *(f"- {x}" for x in p["cons"])],
    "ranking": lambda p, w: [
        f"{n}. "
        + _pair(
            x["label"],
            *(w.amount(v, m.get("unit")) for v, m in zip(x["values"], p["measures"], strict=True)),
        )
        for n, x in enumerate(sorted(p["items"], key=lambda x: -x["values"][0]), 1)
    ],
    "rating": _rating,
    "steps": lambda p, w: [_step(x, w) for x in p["steps"]],
    "timeline": lambda p, w: [
        "- " + _pair(w.day(x["when"]), x["title"], x.get("detail") or "") for x in p["events"]
    ],
    "calendar": lambda p, w: [
        "- " + _pair(w.day(x["date"]), x.get("time") or "", x["title"], x.get("detail") or "")
        for x in sorted(p["events"], key=lambda x: (x["date"], x.get("time") or ""))
    ],
    "gantt": lambda p, w: [
        "- "
        + _pair(
            x["label"],
            w.day(x["start"])
            if x["start"] == x["end"]
            else f"{w.day(x['start'])} - {w.day(x['end'])}",
            x.get("note") or "",
        )
        for x in p["tasks"]
    ],
    "kanban": lambda p, _w: [
        _pair(
            c["title"],
            "; ".join(
                " ".join(v for v in (x["title"], x.get("detail"), x.get("value")) if v)
                for x in c["cards"]
            )
            or "-",
        )
        for c in p["columns"]
    ],
    "document": _document,
    "customer": lambda p, _w: [
        *_facts(p),
        *([_pair(p["last_order"], _state(p.get("status")))] if p.get("last_order") else []),
        *_links(p),
    ],
    "product": lambda p, w: [
        *_one(p, "detail"),
        *([w.amount(p["price"], p.get("currency"))] if p.get("price") is not None else []),
        *(
            [_pair(p["variants"]["label"], ", ".join(p["variants"]["options"]))]
            if p.get("variants")
            else []
        ),
    ],
    "order": lambda p, w: [
        *_one(p, "summary"),
        *(
            [_pair(w.say("total"), w.amount(p["total"], p.get("currency")))]
            if p.get("total") is not None
            else []
        ),
        *_facts(p),
        *_links(p),
    ],
    "shipment": lambda p, w: [*(_step(x, w) for x in p["steps"]), *_one(p, "arrival"), *_links(p)],
    "due_dates": _dues,
    "person": lambda p, _w: [*_one(p, "until"), *_facts(p), *_links(p)],
    "org_chart": lambda p, _w: _member(p["top"]),
    "document_preview": lambda p, _w: [
        *_one(p, "info", "url"),
        *("\n".join(_one(x, "title", "text")) for x in p["pages"]),
    ],
    "checklist": lambda p, _w: [
        f"[{'x' if x['done'] else ' '}] " + _pair(x["label"], x.get("detail") or "")
        for x in p["items"]
    ],
    "file_upload": lambda p, _w: _one(p, "hint"),
}  # fmt: skip


def _single(p: dict[str, Any], w: Words, key: str) -> list[str]:
    value = [w.say("filled", value=p[key])] if p.get(key) else []
    return [*_one(p, "hint"), *value]


def _heading(p: dict[str, Any]) -> str:
    title = p.get("title") or p.get("name") or p.get("number") or p.get("label")
    said = _pair(str(title), p.get("subtitle") or p.get("role") or "") if title else ""
    state = _state(p.get("status")) if "last_order" not in p else ""
    return f"{said} ({state})" if said and state else said


def readable(value: Any, depth: int = 0) -> str:
    """Any data as lines, for a component nobody knows or whose data could not be checked.

    Returns:
        ``name: value`` lines; nested data is indented, up to a few levels.
    """
    pad = "  " * depth
    if depth > 4:
        return ""
    if isinstance(value, dict):
        lines = []
        for k, v in list(value.items())[:60]:
            if v is None or v in ("", [], {}):
                continue
            name = str(k).replace("_", " ")[:60]
            inner = readable(v, depth + 1) if isinstance(v, (dict, list)) else ""
            if isinstance(v, (dict, list)):
                lines += [f"{pad}{name}:", inner] if inner else []
            else:
                lines.append(f"{pad}{name}: {str(v)[:1_000]}")
        return "\n".join(lines)
    if isinstance(value, list):
        lines = []
        for v in value[:60]:
            if isinstance(v, dict):
                said = ", ".join(
                    f"{k}: {x}" if not isinstance(x, (dict, list)) else readable({k: x}, 0)
                    for k, x in v.items()
                    if x is not None
                )
                lines.append(f"{pad}- {said}")
            elif not isinstance(v, list):
                lines.append(f"{pad}- {v}")
        return "\n".join(lines)
    return f"{pad}{value}"


def text_of(name: str, props: dict[str, Any], words: Words) -> str:
    """A component in words.

    Args:
        name: The component (``text`` for a plain part).
        props: Its data, already checked.
        words: The language's words and figures.

    Returns:
        The text, never empty.
    """
    body = _BODY.get(name)
    if body is None:
        said = readable(props)
    else:
        heading = "" if name in {"figure", "divider"} else _heading(props)
        said = "\n".join(x for x in (heading, *body(props, words)) if x)
    return (said or name)[:MAX_CHARS]
