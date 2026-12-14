"""Tables, charts and key figures of the standard document skills, built from references.

A sibling of ``evokai_docs`` (copied with it next to each skill's build.py): a table, a chart or
a row of key figures is read from the input files through references, and every derived value
(totals, shares, changes, the "others" row) is computed here, never typed by the model.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from evokai_docs import (
    FORMATS,
    NUMERIC_FORMATS,
    SUMMABLE_FORMATS,
    Data,
    DocError,
    auto_format,
    change_pct,
    fmt,
    is_number,
    listed,
    parse_path,
    to_number,
    word,
)

# Tables


@dataclass
class Column:
    """A column of a table."""

    key: str
    header: str
    format: str
    compute: tuple[str, ...] | None = None
    width: float | None = None
    named: str = ""
    """The key as the spec wrote it, when it reads another (``name`` for ``_key``)."""

    @property
    def numeric(self) -> bool:
        """Whether the column holds numbers (right-aligned)."""
        return self.format in NUMERIC_FORMATS

    @property
    def right(self) -> bool:
        """Whether the column is right-aligned (numbers and dates, not month names)."""
        return self.numeric or self.format == "date"


@dataclass
class Table:
    """A table ready to render: columns, raw row values and the totals row."""

    columns: list[Column]
    rows: list[list[Any]]
    total: list[Any] | None = None
    total_kinds: list[str | None] = field(default_factory=list)
    """Per column: ``label``, ``sum``, ``share_of``, ``change_pct``, ``diff`` or None."""
    complete: bool = True
    """Whether every source row is in the table (no limit cut without ``others``)."""
    others: bool = False
    """Whether the last data row aggregates the rows cut by ``limit``."""

    def cell(self, value: Any, col: Column, locale: str) -> str:
        """A cell as text.

        Returns:
            The formatted value (``n.d.`` / ``n/a`` for null).
        """
        if value is None:
            return word(locale, "na")
        if isinstance(value, str) and col.numeric:
            return value
        return fmt(value, col.format, locale)

    def texts(self, locale: str) -> tuple[list[str], list[list[str]], list[str] | None]:
        """Every cell as text.

        Returns:
            Headers, rows, totals row (or None).
        """
        heads = [c.header for c in self.columns]
        body = [
            [self.cell(v, c, locale) for v, c in zip(r, self.columns, strict=True)]
            for r in self.rows
        ]
        tot = None
        if self.total is not None:
            tot = [
                "" if v is None else (v if isinstance(v, str) else self.cell(v, c, locale))
                for v, c in zip(self.total, self.columns, strict=True)
            ]
        return heads, body, tot

    def widths(self, locale: str) -> list[int]:
        """The longest text of each column (header words count less: headers wrap).

        Returns:
            Characters per column.
        """
        heads, body, tot = self.texts(locale)
        out = []
        for i, h in enumerate(heads):
            cells = [r[i] for r in body] + ([tot[i]] if tot else [])
            longest_word = max((len(w) for w in h.split()), default=0)
            out.append(max([min(len(h), max(longest_word, 10))] + [len(c) for c in cells]))
        return out


def _parse_compute(spec: Any, key: str) -> tuple[str, ...] | None:
    if not spec:
        return None
    name, _, rest = str(spec).partition(":")
    name = name.strip()
    parts = tuple(p.strip() for p in rest.split(",") if p.strip())
    if name == "share_of" and len(parts) == 1:
        return ("share_of", *parts)
    if name in ("change_pct", "diff") and len(parts) == 2:
        return (name, *parts)
    raise DocError(
        f"column {key!r}: compute must be share_of:<key>, change_pct:<current>,<previous> or "
        f"diff:<a>,<b>, not {spec!r}"
    )


def _get(row: dict[str, Any], key: str) -> Any:
    if key in row:
        return row[key]
    steps = parse_path(key)
    value: Any = row
    for s in steps:
        if s.kind == "key" and isinstance(value, dict):
            value = value.get(s.key)
        elif s.kind == "index" and isinstance(value, list) and -len(value) <= s.index < len(value):
            value = value[s.index]
        else:
            return None
    return value


def _has(rows: list[dict[str, Any]], key: str) -> bool:
    return any(key in r for r in rows) or any(_get(r, key) is not None for r in rows)


KEY_NAMES = frozenset({
    "key",
    "name",
    "label",
    "category",
    "nome",
    "chiave",
    "voce",
    "etichetta",
    "categoria",
})
"""What a model calls ``_key`` (the key of a row made from an object) when it guesses."""

VALUE_NAMES = frozenset({
    "count",
    "amount",
    "total",
    "number",
    "valore",
    "numero",
    "conteggio",
    "totale",
    "quantita",
})
"""What it calls ``value`` (the value of a row made from an object of plain values)."""


def key_aliases(rows: list[dict[str, Any]]) -> Callable[[str], str]:
    """How to read the plain names a model guesses for ``_key`` and ``value``, for these rows.

    Rows made from an object carry its keys under ``_key`` (and plain values under ``value``):
    ``key``, ``name``, ``category`` and the like read ``_key``; ``count``, ``total`` and the
    like read ``value``. Only when the rows have no such key of their own. Taken from the rows
    as they were read, before any computed column is added to them.

    Returns:
        ``(key) -> the key to read``: the key itself, or the one it stands for.
    """
    keyed = bool(rows) and all("_key" in r for r in rows)
    plain = keyed and all(set(r) == {"_key", "value"} for r in rows)
    own = {k for r in rows for k in r}

    def resolve(key: str) -> str:
        if not keyed or key in own or _has(rows, key):
            return key
        name = key.strip().lower()
        if name in KEY_NAMES:
            return "_key"
        if plain and name in VALUE_NAMES:
            return "value"
        return key

    return resolve


def _sum(values: list[Any], where: str) -> float | None:
    nums = [to_number(v, where) for v in values]
    nums = [float(n) for n in nums if n is not None]
    return math.fsum(nums) if nums else None


def pretty(key: str) -> str:
    """A header from a key: ``unit_price`` becomes ``Unit price``.

    Returns:
        The header.
    """
    text = key.rsplit(".", 1)[-1].replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else key


def _column_key(cols: list[Column], key: str) -> str:
    """A column's key from the name a spec gives it: its key, or the name it was written with.

    Returns:
        The column's key (the name itself when no column has it).
    """
    return next((c.key for c in cols if key in (c.key, c.named)), key)


def column_key(table: Table, key: str) -> str:
    """A table column's key from the name a spec gives it (``name`` for ``_key``).

    Returns:
        The column's key (the name itself when no column has it).
    """
    return _column_key(table.columns, key)


def build_table(data: Data, spec: dict[str, Any], locale: str) -> Table:
    """A table from a spec: source, columns, sort, limit, others, total.

    Args:
        data: The inputs.
        spec: ``{"source", "columns": [{"key", "header", "format", "compute"?, "width"?}],
            "sort": {"key", "desc"}?, "limit"?, "others"?, "total": true | [keys]?,
            "totalLabel"?}``.
        locale: ``it`` or ``en``.

    Returns:
        The table.

    Raises:
        DocError: A source, column, compute or sort that does not fit the data.
    """
    if not isinstance(spec, dict) or not spec.get("source"):
        raise DocError('a table needs "source": a reference to a list, like sales.json:regions')
    source = str(spec["source"])
    rows = [dict(r) for r in data.rows(source)]
    if not rows:
        raise DocError(f"{source} is an empty list: there is nothing to put in the table")
    keys: list[str] = []
    for r in rows:
        keys += [k for k in r if k not in keys]
    resolve = key_aliases(rows)
    raw_cols = spec.get("columns")
    if raw_cols is None:
        raw_cols = [{"key": k} for k in keys[:8]]
    if not isinstance(raw_cols, list) or not raw_cols:
        raise DocError('"columns" must be a list of {"key", "header", "format"}')
    cols: list[Column] = []
    for c in raw_cols:
        if isinstance(c, str):
            c = {"key": c}
        if not isinstance(c, dict) or not c.get("key"):
            raise DocError('each column needs a "key"')
        named = str(c["key"])
        compute = _parse_compute(c.get("compute"), named)
        if compute:
            # A computed column keeps its own name (it is written into the rows); its operands
            # are read like any column.
            key = named
            compute = (compute[0], *(resolve(k) for k in compute[1:]))
        else:
            key = resolve(named)
        needed = list(compute[1:]) if compute else [key]
        for k in needed:
            if not _has(rows, k):
                raise DocError(
                    f"column {key!r}: the rows of {source} have no key {k!r} (keys: {listed(keys)})"
                )
        form = c.get("format")
        if form is None:
            if compute and compute[0] in ("share_of", "change_pct"):
                form = "pct"
            else:
                sample = next(
                    (_get(r, needed[0]) for r in rows if _get(r, needed[0]) is not None), None
                )
                form = auto_format(sample, key)
        form = str(form)
        if form not in FORMATS:
            raise DocError(
                f"column {key!r}: unknown format {form!r}; formats: {', '.join(FORMATS)}"
            )
        width = c.get("width")
        header = data.text(c.get("header") or pretty(named), locale)
        cols.append(
            Column(
                key,
                header,
                form,
                compute,
                float(width) if is_number(width) else None,
                named if named != key else "",
            )
        )

    grand: dict[str, float | None] = {}
    for col in cols:
        if col.compute and col.compute[0] == "share_of":
            k = col.compute[1]
            grand[k] = _sum([_get(r, k) for r in rows], f"{source} {k}")

    def computed(row: dict[str, Any], col: Column) -> Any:
        name, *ks = col.compute or ("",)
        if name == "share_of":
            v, tot = to_number(_get(row, ks[0]), ks[0]), grand.get(ks[0])
            return None if v is None or not tot else v / tot * 100
        a, b = (to_number(_get(row, k), k) for k in ks)
        if name == "change_pct":
            return change_pct(a, b)
        return None if a is None or b is None else a - b

    for r in rows:
        for col in cols:
            if col.compute:
                r[col.key] = computed(r, col)

    sort = spec.get("sort")
    if sort:
        if isinstance(sort, str):
            sort = {"key": sort}
        skey = str(sort.get("key") or "")
        if not any(c.key == skey for c in cols):
            skey = resolve(skey)
        if not skey or not (_has(rows, skey) or any(c.key == skey for c in cols)):
            raise DocError(f"sort: no key {skey!r} in the rows (keys: {listed(keys)})")
        desc = bool(sort.get("desc"))

        def order(r: dict[str, Any]) -> tuple[int, Any]:
            v = _get(r, skey)
            if v is None:
                return (1, 0)
            n = v if is_number(v) else None
            key = n if n is not None else str(v).lower()
            return (0, -key if (desc and n is not None) else key)

        rows.sort(key=order, reverse=False)
        if desc and not all(is_number(_get(r, skey)) or _get(r, skey) is None for r in rows):
            present = [r for r in rows if _get(r, skey) is not None][::-1]
            rows = present + [r for r in rows if _get(r, skey) is None]

    limit = spec.get("limit")
    others = bool(spec.get("others"))
    complete = True
    rest: list[dict[str, Any]] = []
    if limit is not None:
        if not is_number(limit) or int(limit) < 1:
            raise DocError('"limit" must be a positive number of rows')
        if len(rows) > int(limit):
            rows, rest = rows[: int(limit)], rows[int(limit) :]
            complete = others
    summable = [c for c in cols if not c.compute and c.format in SUMMABLE_FORMATS]
    if rest and others:
        agg: dict[str, Any] = {}
        for col in cols:
            if col.compute:
                continue
            if col in summable:
                agg[col.key] = _sum([_get(r, col.key) for r in rest], col.key)
        for col in cols:
            for k in col.compute[1:] if col.compute else ():
                agg.setdefault(k, _sum([_get(r, k) for r in rest], k))
        for col in cols:
            if col.compute:
                agg[col.key] = computed(agg, col)
        label_col = next((c for c in cols if c not in summable and not c.compute), None)
        if label_col is not None:
            agg[label_col.key] = word(locale, "others", n=len(rest))
        rows.append(agg)

    table = Table(
        columns=cols,
        rows=[[_get(r, c.key) for c in cols] for r in rows],
        complete=complete,
        others=bool(rest and others),
    )

    total = spec.get("total")
    if total:
        wanted = (
            {c.key for c in summable}
            if total is True
            else {_column_key(cols, str(k)) for k in total}
            if isinstance(total, list)
            else None
        )
        if wanted is None:
            raise DocError('"total" is true or a list of column keys')
        unknown = wanted - {c.key for c in cols}
        if unknown:
            raise DocError(f"total: {', '.join(sorted(unknown))} not among the columns")
        sums: dict[str, float | None] = {}
        for k in {k for c in cols if c.compute for k in c.compute[1:]} | {c.key for c in cols}:
            if not any(c.key == k and c.compute for c in cols):
                vals = [_get(r, k) for r in rows]
                try:
                    sums[k] = _sum(vals, k)
                except DocError:
                    sums[k] = None
        row: list[Any] = []
        kinds: list[str | None] = []
        for col in cols:
            if col.compute and (total is True or col.key in wanted):
                name, *ks = col.compute
                if name == "share_of":
                    shares = [r[col.key] for r in rows if r.get(col.key) is not None]
                    row.append(math.fsum(shares) if shares else None)
                elif name == "change_pct":
                    row.append(change_pct(sums.get(ks[0]), sums.get(ks[1])))
                else:
                    a, b = sums.get(ks[0]), sums.get(ks[1])
                    row.append(None if a is None or b is None else a - b)
                kinds.append(name)
            elif col.key in wanted:
                if col.format not in NUMERIC_FORMATS:
                    raise DocError(
                        f"total: column {col.key!r} has format {col.format}, not a number"
                    )
                row.append(sums.get(col.key))
                kinds.append("sum")
            else:
                row.append(None)
                kinds.append(None)
        label = data.text(spec.get("totalLabel") or word(locale, "total"), locale)
        for i, k in enumerate(kinds):
            if k is None:
                row[i] = label
                kinds[i] = "label"
                break
        table.total = row
        table.total_kinds = kinds
    return table


# Charts


CHART_TYPES = ("column", "bar", "line", "pie")


@dataclass
class ChartData:
    """A chart's data, read from a source list."""

    type: str
    title: str
    categories: list[str]
    raw_categories: list[Any]
    series: list[tuple[str, list[float | None]]]
    format: str


def chart_data(data: Data, spec: dict[str, Any], locale: str) -> ChartData:
    """A chart from a spec: type, source, category, values, labels, title, format.

    Args:
        data: The inputs.
        spec: ``{"type": column|bar|line|pie, "source", "category", "values": [keys],
            "labels"?: [names], "title"?, "format"?, "categoryFormat"?, "sort"?, "limit"?}``.
        locale: ``it`` or ``en``.

    Returns:
        The chart's data.

    Raises:
        DocError: A spec that does not fit the data.
    """
    if not isinstance(spec, dict):
        raise DocError("chart must be an object")
    kind = str(spec.get("type") or "column")
    if kind not in CHART_TYPES:
        raise DocError(f"chart type must be one of {', '.join(CHART_TYPES)}, not {kind!r}")
    cat = spec.get("category")
    values = spec.get("values")
    if isinstance(values, str):
        values = [values]
    if not cat or not values or not isinstance(values, list):
        raise DocError('a chart needs "category" (the label key) and "values" (a list of keys)')
    if kind == "pie" and len(values) != 1:
        raise DocError("a pie chart shows one value key: give values with one key")
    if len(values) > 6:
        raise DocError("a chart shows at most 6 value keys")
    form = str(spec.get("format") or "num")
    cat_form = spec.get("categoryFormat")
    tspec = {
        "source": spec.get("source"),
        "columns": [{"key": cat, "format": cat_form or "text"}]
        + [{"key": v, "format": form} for v in values],
        "sort": spec.get("sort"),
        "limit": spec.get("limit"),
    }
    table = build_table(data, tspec, locale)
    if len(table.rows) > 60:
        raise DocError(f"{len(table.rows)} categories are too many for a chart: use limit (max 60)")
    labels = spec.get("labels") or [pretty(str(v)) for v in values]
    if not isinstance(labels, list) or len(labels) != len(values):
        raise DocError('"labels" must be a list with one name per value key')
    series = []
    for i, v in enumerate(values):
        nums = []
        for r in table.rows:
            n = to_number(r[i + 1], f"{spec.get('source')} {v}")
            nums.append(None if n is None else float(n))
        series.append((data.text(labels[i], locale), nums))
    cats = [table.cell(r[0], table.columns[0], locale) for r in table.rows]
    return ChartData(
        type=kind,
        title=data.text(spec.get("title") or "", locale),
        categories=cats,
        raw_categories=[r[0] for r in table.rows],
        series=series,
        format=form,
    )


def kpi_items(data: Data, items: Any, locale: str) -> list[dict[str, str | int]]:
    """Key figures: label, value and optional change, formatted.

    Args:
        data: The inputs.
        items: ``[{"label", "value": <ref>, "format", "delta"?: <ref>, "deltaFormat"?,
            "deltaLabel"?}]`` (1 to 8).
        locale: ``it`` or ``en``.

    Returns:
        ``{"label", "value", "delta", "deltaLabel", "sign"}`` per item (sign: 1, -1 or 0).

    Raises:
        DocError: Not a list of items with label and value.
    """
    if not isinstance(items, list) or not 1 <= len(items) <= 8:
        raise DocError('"items" must be a list of 1 to 8 {"label", "value", "format"}')
    out: list[dict[str, str | int]] = []
    for it in items:
        if not isinstance(it, dict) or not it.get("value"):
            raise DocError('each key figure needs "label" and "value" (a reference)')
        value = data.value(it["value"])
        key = str(it["value"]).rsplit(".", 1)[-1]
        text = fmt(value, it.get("format") or auto_format(value, key), locale)
        delta, sign = "", 0
        if it.get("delta"):
            d = to_number(data.value(it["delta"]), str(it["delta"]))
            delta = fmt(d, it.get("deltaFormat") or "pct", locale, signed=True)
            sign = 0 if d is None or d == 0 else (1 if d > 0 else -1)
        out.append({
            "label": data.text(it.get("label") or "", locale),
            "value": text,
            "delta": delta,
            "deltaLabel": data.text(it.get("deltaLabel") or "", locale),
            "sign": sign,
        })
    return out
