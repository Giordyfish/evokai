"""Build an Excel workbook (.xlsx) from input files: formatted tables, totals, native charts.

Args on stdin (JSON): {filename, title?, subtitle?, locale?, accent?, notes?: [text],
sheets: [{name, title?, subtitle?, source, columns, sort?, limit?, others?, total?, totalLabel?,
chart?: {type, category, values, title?}, notes?}]}. Figures come from references to the input
files, never from the args. See references/spec.md.
"""

from __future__ import annotations

import io
import os
import re
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from evokai_docs import (
    Data,
    DocError,
    Palette,
    check_locale,
    excel_format,
    is_number,
    palette,
    run,
    safe_filename,
    to_date,
    word,
    write_output,
)
from evokai_tables import (
    Column,
    Table,
    build_table,
    column_key,
)

MAX_SHEETS = 20
MAX_ROWS = 50_000


def sheet_name(name: str, taken: set[str], index: int, locale: str) -> str:
    r"""A valid, unique sheet name: at most 31 characters, none of ``[]:*?/\\``.

    Args:
        name: The wanted name.
        taken: Names already used (lower case).
        index: The sheet's position, for a default name.
        locale: For the default name.

    Returns:
        The name.
    """
    text = re.sub(r"[\[\]:*?/\\]", " ", str(name or "")).strip().strip("'").strip()
    text = re.sub(r"\s+", " ", text)[:31].strip() or f"{word(locale, 'sheet')}{index}"
    base, n = text, 2
    while text.lower() in taken:
        suffix = f" ({n})"
        text = base[: 31 - len(suffix)].rstrip() + suffix
        n += 1
    taken.add(text.lower())
    return text


def cell_value(value: object, col: Column, locale: str) -> object:
    """A table value as an Excel cell value: numbers stay numbers, dates become dates.

    Args:
        value: The raw value.
        col: Its column.
        locale: For ``n.d.``.

    Returns:
        The value to store.
    """
    if value is None:
        return word(locale, "na")
    if col.format in ("pct",) and is_number(value):
        return value / 100
    if col.format in ("date", "month", "mon") and not (col.format != "date" and is_number(value)):
        d = to_date(value, col.key)
        return d if d is not None else word(locale, "na")
    if col.format == "text":
        if is_number(value):
            return int(value) if float(value).is_integer() else value
        return str(value)
    if col.numeric and isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return value
    return value


def exact_numbers() -> None:
    """Write numbers as Python reads them: ``987654.32``, not openpyxl's ``987654.3199999999``.

    openpyxl writes a float with 16 significant digits, which shows the binary rounding of many
    amounts in the file; ``repr`` is the shortest text that reads back to the same float.
    """
    import math

    from openpyxl.cell import _writer

    plain = _writer.safe_string

    def safe_string(value: object) -> str:
        if isinstance(value, float) and math.isfinite(value):
            return float.__repr__(value)  # a numpy float's own repr names its type
        return plain(value)

    _writer.safe_string = safe_string


def build(args: dict[str, object]) -> None:
    """Build the workbook and save it under output/.

    Args:
        args: The spec.

    Raises:
        DocError: A spec that does not fit the data (every problem listed).
    """
    from openpyxl import Workbook

    exact_numbers()
    locale = check_locale(args.get("locale"))
    pal = palette(args.get("accent"))
    data = Data()
    sheets = args.get("sheets")
    if not isinstance(sheets, list) or not sheets:
        raise DocError('"sheets" must be a list of at least one sheet {name, source, columns}')
    if len(sheets) > MAX_SHEETS:
        raise DocError(f"at most {MAX_SHEETS} sheets")

    title = subtitle = ""
    filename = "workbook.xlsx"
    with data.where("title"):
        title = data.text(args.get("title") or "", locale)
    with data.where("subtitle"):
        subtitle = data.text(args.get("subtitle") or "", locale)
    with data.where("filename"):
        filename = safe_filename(data.text(args.get("filename") or title, locale), "xlsx", locale)

    wb = Workbook()
    wb.remove(wb.active)
    taken: set[str] = set()
    summary: list[str] = []

    for si, spec in enumerate(sheets):
        label = f"sheets[{si}]"
        if not isinstance(spec, dict):
            data.problems.append(f"{label}: a sheet is an object {{name, source, columns}}")
            continue
        with data.where(label):
            name = sheet_name(data.text(spec.get("name") or "", locale), taken, si + 1, locale)
            stitle = data.text(spec.get("title") or (title if si == 0 else ""), locale)
            ssub = data.text(spec.get("subtitle") or (subtitle if si == 0 else ""), locale)
            table = build_table(data, spec, locale)
            if len(table.rows) > MAX_ROWS:
                raise DocError(f"{len(table.rows)} rows: at most {MAX_ROWS:,} per sheet")
            notes = list(spec.get("notes") or [])
            if si == 0:
                notes += list(args.get("notes") or [])
            notes = [data.text(n, locale) for n in notes]
            ws = wb.create_sheet(name)
            info = write_sheet(ws, table, stitle, ssub, notes, locale, pal)
            chart = spec.get("chart")
            if chart:
                add_chart(ws, table, info, chart, data, locale, pal)
            rows = f"{len(table.rows)} rows" + (" + total" if table.total else "")
            summary.append(
                f"{name}: {rows}" + (f", {chart.get('type', 'column')} chart" if chart else "")
            )
    data.check()
    if not wb.worksheets:
        raise DocError("no sheet was built")

    wb.properties.title = title or None
    wb.properties.subject = subtitle or None
    wb.properties.creator = "Evokai"
    wb.properties.language = "it-IT" if locale == "it" else "en-GB"
    buf = io.BytesIO()
    wb.save(buf)
    path = write_output(filename, buf.getvalue())
    print(
        f"Wrote {path} ({len(buf.getvalue()) // 1024 + 1} KB): {len(wb.worksheets)} sheet(s): "
        + "; ".join(summary)
        + f". {data.placeholders} placeholder(s) resolved."
    )


def write_sheet(
    ws: Any, table: Table, title: str, subtitle: str, notes: list[str], locale: str, pal: Palette
) -> dict[str, Any]:
    """Write a table with its title, header, rows, totals and notes.

    Returns:
        Positions: ``header``, ``first``, ``last`` (data rows) and ``total`` (or None) rows.
    """
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.properties import PageSetupProperties

    thin = Side(style="thin", color=pal.border)
    strong = Side(style="medium", color=pal.accent)
    row = 1
    if title:
        ws.cell(row=1, column=1, value=title).font = Font(bold=True, size=14, color=pal.accent)
        ws.row_dimensions[1].height = 22
        row = 2
    if subtitle:
        ws.cell(row=row, column=1, value=subtitle).font = Font(
            italic=True, size=10, color=pal.muted
        )
        row += 1
    if title or subtitle:
        row += 1
    header = row
    cols = table.columns
    for ci, col in enumerate(cols, 1):
        c = ws.cell(row=header, column=ci, value=col.header)
        c.font = Font(bold=True, color=pal.white, size=10)
        c.fill = PatternFill("solid", fgColor=pal.accent)
        c.alignment = Alignment(
            horizontal="right" if col.right else "left",
            vertical="center",
            wrap_text=True,
            indent=1,
        )
        c.border = Border(bottom=thin)
    ws.row_dimensions[header].height = 30
    first = header + 1
    last = header + len(table.rows)
    total_row = last + 1 if table.total is not None else None
    letters = {col.key: get_column_letter(i) for i, col in enumerate(cols, 1)}
    kinds = table.total_kinds or [None] * len(cols)
    sum_cols = {cols[i].key for i, k in enumerate(kinds) if k == "sum"}
    band = PatternFill("solid", fgColor=pal.band)
    for ri, values in enumerate(table.rows):
        r = first + ri
        for ci, (value, col) in enumerate(zip(values, cols, strict=True), 1):
            v = cell_value(value, col, locale)
            formula = _formula(col, r, letters, total_row, table, sum_cols)
            c = ws.cell(row=r, column=ci)
            if formula and value is not None:
                c.value = formula
            else:
                c.value = v
                if isinstance(v, str) and v.startswith("="):
                    c.data_type = "s"
            c.number_format = _number_format(col, value, locale)
            c.alignment = Alignment(
                horizontal="right" if col.right else "left", vertical="top", indent=1
            )
            c.border = Border(bottom=thin)
            c.font = Font(size=10, color=pal.text)
            if ri % 2 == 1:
                c.fill = band
    if total_row is not None and table.total is not None:
        for ci, (value, col, kind) in enumerate(zip(table.total, cols, kinds, strict=True), 1):
            c = ws.cell(row=total_row, column=ci)
            letter = letters[col.key]
            if kind == "label":
                c.value = value
            elif kind in ("sum", "share_of") or (kind == "diff" and not _both(col, letters)):
                c.value = f"=SUM({letter}{first}:{letter}{last})"
            elif kind == "diff":
                a, b = col.compute[1:]
                c.value = f'=IFERROR({letters[a]}{total_row}-{letters[b]}{total_row},"")'
            elif kind == "change_pct":
                if _both(col, letters) and all(k in sum_cols for k in col.compute[1:]):
                    a, b = col.compute[1:]
                    ca, cb = f"{letters[a]}{total_row}", f"{letters[b]}{total_row}"
                    c.value = f'=IFERROR(({ca}-{cb})/ABS({cb}),"{word(locale, "na")}")'
                else:
                    c.value = cell_value(value, col, locale) if value is not None else None
            c.number_format = excel_format(col.format, locale) if kind != "label" else "General"
            c.font = Font(bold=True, size=10, color=pal.text)
            c.fill = PatternFill("solid", fgColor=pal.light)
            c.border = Border(top=strong, bottom=thin)
            c.alignment = Alignment(
                horizontal="right" if col.right and kind != "label" else "left", indent=1
            )
    widths = table.widths(locale)
    for ci, col in enumerate(cols, 1):
        w = col.width or min(max(widths[ci - 1] + 4, 10), 60)
        ws.column_dimensions[get_column_letter(ci)].width = w
    if title and ws.column_dimensions["A"].width < 12:
        ws.column_dimensions["A"].width = 12
    ws.freeze_panes = ws.cell(row=first, column=1)
    if table.rows:
        ws.auto_filter.ref = f"A{header}:{get_column_letter(len(cols))}{last}"
    end = total_row or last
    for i, note in enumerate(notes):
        c = ws.cell(row=end + 2 + i, column=1, value=note)
        c.font = Font(italic=True, size=9, color=pal.muted)
        if note.startswith("="):
            c.data_type = "s"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "landscape" if sum(widths) > 90 else "portrait"
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = f"{header}:{header}"
    ws.sheet_view.showGridLines = False
    return {"header": header, "first": first, "last": last, "total": total_row}


def _both(col: Column, letters: dict[str, str]) -> bool:
    return bool(col.compute) and all(k in letters for k in col.compute[1:])


def _number_format(col: Column, value: object, locale: str) -> str:
    if col.format == "text":
        return "General"
    if col.format in ("month", "mon") and is_number(value):
        return "General"
    return excel_format(col.format, locale)


def _formula(
    col: Column,
    r: int,
    letters: dict[str, str],
    total_row: int | None,
    table: Table,
    sum_cols: set[str],
) -> str | None:
    """A formula for a computed cell when the cells it uses are in the sheet.

    Returns:
        The formula, or None to store the computed value.
    """
    if not col.compute:
        return None
    name, *ks = col.compute
    if name == "share_of":
        k = ks[0]
        if total_row is None or not table.complete or k not in sum_cols:
            return None
        cell, tot = f"{letters[k]}{r}", f"{letters[k]}${total_row}"
        return f'=IFERROR({cell}/{tot},"")'
    if not all(k in letters for k in ks):
        return None
    a, b = (f"{letters[k]}{r}" for k in ks)
    if name == "change_pct":
        return f'=IFERROR(({a}-{b})/ABS({b}),"")'
    return f'=IFERROR({a}-{b},"")'


def add_chart(
    ws: Any, table: Table, info: dict[str, Any], spec: object, data: Data, locale: str, pal: Palette
) -> None:
    """Add a native chart of the table's columns next to it.

    Raises:
        DocError: A chart spec that does not fit the table.
    """
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.series import DataPoint
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.drawing.line import LineProperties
    from openpyxl.utils import get_column_letter

    if not isinstance(spec, dict):
        raise DocError("chart must be an object {type, category, values}")
    kind = str(spec.get("type") or "column")
    keys = [c.key for c in table.columns]
    cat = str(spec.get("category") or table.columns[0].key)
    values = spec.get("values")
    if isinstance(values, str):
        values = [values]
    if not values:
        values = [c.key for c in table.columns if c.numeric][:1]
    # The names the columns were written with (`name` for `_key`) name them here too.
    cat = column_key(table, cat)
    values = [column_key(table, str(v)) for v in values]
    missing = [k for k in [cat, *values] if k not in keys]
    if missing:
        raise DocError(
            f"chart: {', '.join(missing)} not among this sheet's columns ({', '.join(keys)})"
        )
    if kind not in ("column", "bar", "line", "pie"):
        raise DocError(f"chart type must be column, bar, line or pie, not {kind!r}")
    if kind == "pie" and len(values) != 1:
        raise DocError("a pie chart shows one value column")
    first, last, header = info["first"], info["last"], info["header"]
    n = last - first + 1
    if kind == "pie":
        chart = PieChart()
    elif kind == "line":
        chart = LineChart()
    else:
        chart = BarChart()
        chart.type = "bar" if kind == "bar" else "col"
        chart.gapWidth = 60
        chart.overlap = -10 if len(values) > 1 else 0
    cat_col = keys.index(cat) + 1
    cats = Reference(ws, min_col=cat_col, min_row=first, max_row=last)
    fmt_col = table.columns[keys.index(values[0])]
    for v in values:
        ci = keys.index(v) + 1
        ref = Reference(ws, min_col=ci, min_row=header, max_row=last)
        chart.add_data(ref, titles_from_data=True)
    chart.set_categories(cats)
    colors = pal.series
    for i, s in enumerate(chart.series):
        color = colors[i % len(colors)]
        if kind == "line":
            s.graphicalProperties.line.solidFill = color
            s.graphicalProperties.line.width = 28000
            s.marker.symbol = "circle"
            s.marker.size = 6
            s.marker.graphicalProperties = GraphicalProperties(solidFill=color)
            s.marker.graphicalProperties.line = LineProperties(solidFill=color)
            s.smooth = False
        elif kind == "pie":
            for p in range(n):
                pt = DataPoint(idx=p)
                pt.graphicalProperties = GraphicalProperties(solidFill=colors[p % len(colors)])
                pt.graphicalProperties.line = LineProperties(solidFill="FFFFFF")
                s.dPt.append(pt)
        else:
            s.graphicalProperties = GraphicalProperties(solidFill=color)
            s.graphicalProperties.line = LineProperties(solidFill=color)
    number = excel_format(fmt_col.format, locale)
    if kind == "pie":
        chart.dataLabels = DataLabelList()
        chart.dataLabels.showPercent = True
        chart.dataLabels.showVal = False
        chart.dataLabels.showCatName = False
        chart.dataLabels.showSerName = False
        chart.dataLabels.showLegendKey = False
        chart.legend.position = "r"
    else:
        axis = {"eur": "eur0", "num": "int", "num1": "int"}.get(fmt_col.format, fmt_col.format)
        chart.y_axis.number_format = excel_format(axis, locale)
        chart.y_axis.majorGridlines.spPr = GraphicalProperties(
            ln=LineProperties(solidFill=pal.border)
        )
        chart.x_axis.delete = False
        chart.y_axis.delete = False
        cat_format = table.columns[cat_col - 1].format
        if cat_format in ("date", "month", "mon"):
            short = "mon" if cat_format == "month" else cat_format
            chart.x_axis.number_format = excel_format(short, locale)
        if len(values) == 1:
            chart.legend = None
        else:
            chart.legend.position = "b"
        if len(values) == 1 and n <= 12 and kind != "line":
            chart.dataLabels = DataLabelList()
            chart.dataLabels.showVal = True
            chart.dataLabels.showSerName = False
            chart.dataLabels.showCatName = False
            chart.dataLabels.showLegendKey = False
            chart.dataLabels.numFmt = number
    title = data.text(spec.get("title") or "", locale)
    if title:
        chart.title = title
    chart.width = 18 if kind != "bar" else 16
    chart.height = max(8, min(16, 4 + 0.55 * n)) if kind == "bar" else 9
    anchor_col = get_column_letter(len(table.columns) + 2)
    ws.add_chart(chart, f"{anchor_col}{header}")


if __name__ == "__main__":
    run(build)
