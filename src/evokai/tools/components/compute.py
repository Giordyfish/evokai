"""What the components compute instead of trusting the model: amounts, totals, changes, lateness.

Money is counted with decimals and rounded half up to the currency's minor unit, line by line, then
summed: the totals are always the sum of what the person reads.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from evokai.tools.components import fields as f

MINOR = {
    **dict.fromkeys(
        (
            "BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "PYG", "RWF", "UGX", "VND",
            "VUV", "XAF", "XOF", "XPF",
        ),
        0,
    ),
    **dict.fromkeys(("BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"), 3),
}  # fmt: skip
"""Decimals of the currencies that do not have two."""


@dataclass(frozen=True)
class Now:
    """The day it is for the application."""

    today: date


def minor(currency: str) -> int:
    """The decimals of a currency.

    Returns:
        2 for most.
    """
    return MINOR.get(currency, 2)


def _out(d: Decimal) -> int | float:
    return int(d) if d == d.to_integral_value() else float(d)


def document(p: dict[str, Any], _now: Now) -> dict[str, Any]:
    """A document's amounts: each line, the discount, the tax by rate and the total.

    The document's discount lowers the base of each tax rate in proportion (the last one takes the
    rounding); the shipping is not discounted and is taxed at the document's own rate.

    Returns:
        The data with ``amount`` per line, ``subtotal``, ``discount``, ``taxes`` and ``total``.
    """
    cents = Decimal(1).scaleb(-minor(p["currency"]))

    def money(x: Any) -> Decimal:
        return Decimal(str(x)).quantize(cents, ROUND_HALF_UP)

    bases: dict[Decimal, Decimal] = {}
    lines, subtotal = [], Decimal(0)
    for line in p["lines"]:
        gross = Decimal(str(line["quantity"])) * Decimal(str(line["unit_price"]))
        off = Decimal(str(line.get("discount_percent") or 0))
        amount = money(gross * (100 - off) / 100)
        lines.append({**line, "amount": _out(amount)})
        subtotal += amount
        rate = line.get("tax_percent")
        rate = p.get("tax_percent") if rate is None else rate
        if rate is not None:
            key = Decimal(str(rate))
            bases[key] = bases.get(key, Decimal(0)) + amount
    percent = Decimal(str(p.get("discount_percent") or 0))
    discount = money(subtotal * percent / 100)
    taxed = sum(bases.values(), Decimal(0))
    left = money(taxed * percent / 100) if taxed != subtotal else discount
    rates = sorted(bases, reverse=True)
    for n, rate in enumerate(rates):
        part = left if n == len(rates) - 1 else money(bases[rate] * percent / 100)
        bases[rate] -= part
        left -= part
    shipping = money(p.get("shipping") or 0)
    if shipping and p.get("tax_percent") is not None:
        key = Decimal(str(p["tax_percent"]))
        bases[key] = bases.get(key, Decimal(0)) + shipping
    taxes = [
        {"percent": _out(r), "base": _out(bases[r]), "amount": _out(money(bases[r] * r / 100))}
        for r in sorted(bases, reverse=True)
    ]
    tax = sum((money(bases[r] * r / 100) for r in bases), Decimal(0))
    return {
        **p,
        "lines": lines,
        "subtotal": _out(subtotal),
        "discount": _out(discount),
        "taxes": taxes,
        "total": _out(subtotal - discount + shipping + tax),
    }


def due_dates(p: dict[str, Any], now: Now) -> dict[str, Any]:
    """Due dates in three groups (overdue, within a week, later), each with its total.

    Returns:
        The data with ``groups`` instead of ``items``.
    """
    cents = Decimal(1).scaleb(-minor(p["currency"]))
    week = (now.today + timedelta(days=7)).isoformat()
    today = now.today.isoformat()
    groups: dict[str, list[dict[str, Any]]] = {"overdue": [], "week": [], "later": []}
    for item in sorted(p["items"], key=lambda x: x["date"]):
        d = item["date"]
        groups["overdue" if d < today else "week" if d <= week else "later"].append(item)
    out = [
        {
            "when": k,
            "total": _out(
                sum((Decimal(str(x["amount"])) for x in v), Decimal(0)).quantize(
                    cents, ROUND_HALF_UP
                )
            ),
            "items": v,
        }
        for k, v in groups.items()
        if v
    ]
    return {**{k: v for k, v in p.items() if k != "items"}, "groups": out}


def percent(first: Any, last: Any) -> int | float | None:
    """How much a figure changed, in percent, to one decimal.

    Returns:
        The change, or None from zero.
    """
    a, b = Decimal(str(first)), Decimal(str(last))
    if a == 0:
        return None
    return _out(((b - a) / abs(a) * 100).quantize(Decimal("0.1"), ROUND_HALF_UP))


def sparkline(p: dict[str, Any], _now: Now) -> dict[str, Any]:
    """Each trend's change, first to last, in percent.

    Returns:
        The data with ``change`` per item (None from zero).
    """
    return {
        **p,
        "items": [
            {**i, "change": percent(i["values"][0], i["values"][-1]), "computed": True}
            for i in p["items"]
        ],
    }


def figure(p: dict[str, Any], _now: Now) -> dict[str, Any]:
    """A figure's change from its previous value, when it was given.

    Returns:
        The data, its ``change`` computed.
    """
    if p.get("previous") is None:
        return p
    change = percent(p["previous"], p["value"])
    return {**p, "change": change, "change_unit": "%", "computed": True}


def indicators(p: dict[str, Any], now: Now) -> dict[str, Any]:
    """The change of each figure.

    Returns:
        The data.
    """
    return {**p, "items": [figure(i, now) for i in p["items"]]}


def rating(p: dict[str, Any], _now: Now) -> dict[str, Any]:
    """The average and the number of votes of a distribution.

    Returns:
        The data, computed when there is a distribution (every number of stars listed).
    """
    votes = {d["stars"]: d["count"] for d in p.get("distribution") or []}
    total = sum(votes.values())
    if not total:
        return {**p, "distribution": []}
    average = Decimal(sum(k * v for k, v in votes.items())) / total
    return {
        **p,
        "distribution": [{"stars": s, "count": votes.get(s, 0)} for s in (5, 4, 3, 2, 1)],
        "count": total,
        "average": _out(average.quantize(Decimal("0.1"), ROUND_HALF_UP)),
    }


def timeline(p: dict[str, Any], _now: Now) -> dict[str, Any]:
    """The events, latest first.

    Returns:
        The data, sorted.
    """
    return {**p, "events": sorted(p["events"], key=lambda e: e["when"], reverse=True)}


def cell(v: Any, kind: str, row: int, key: str) -> Any:
    """A cell of a table, as its column's type.

    Returns:
        A text, a number, a date, a state or None.

    Raises:
        ValueError: Not a value of that type; the message says which cell.
    """
    if v is None or v == "":
        return None
    try:
        if kind in {"number", "change"}:
            return f._number(v)
        if kind == "date":
            return f._when(v)
        if kind == "status":
            return f.StatusData.model_validate(f._status(v)).model_dump()
    except ValueError as e:
        why = "not a state" if kind == "status" else str(e)
        raise ValueError(f"row {row}, {key}: {why}") from None
    if isinstance(v, (list, tuple)):
        v = ", ".join(str(x) for x in v)
    if isinstance(v, bool):
        v = str(v).lower()
    return f._line(300)(v if isinstance(v, (str, int, float)) else str(v))


def field_value(v: Any, kind: str, options: list[str]) -> Any:
    """What a field starts with: a value that does not fit is left out, the person fills it in.

    Returns:
        The value, or None.
    """
    if v is None or v == "":
        return None
    try:
        if kind == "number":
            return f._number(v)
        if kind == "date":
            return f._day(v)
        if kind == "time":
            return f._clock(v)
        if kind == "datetime":
            return f._when(v) if "T" in f._when(v) else None
    except ValueError:
        return None
    if kind == "checkbox":
        return v is True or (isinstance(v, str) and v.lower() == "true")
    if kind == "choices":
        given = [str(x) for x in v] if isinstance(v, list) else [str(v)]
        return [x for x in options if x in given]
    if isinstance(v, (dict, list)):
        return None
    if kind == "choice":
        return str(v) if str(v) in options else None
    return f._paragraphs(6_000)(v) if kind == "long_text" else f._line(300)(v)


def bound(v: Any, kind: str) -> Any:
    """The least or the most a field takes; one that does not fit its type is ignored.

    Returns:
        The bound, or None.
    """
    return field_value(v, kind, []) if kind in {"number", "date", "time", "datetime"} else None
