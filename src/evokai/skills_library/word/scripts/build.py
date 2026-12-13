"""Build a Word document (.docx) from input files: headings, text, tables, key figures, charts.

Args on stdin (JSON): {filename, title, subtitle?, locale?, accent?, header?, footer?,
blocks: [heading | paragraph | bullets | numbered | table | kpis | chart | pagebreak]}.
Figures come from references to the input files, never from the args. See references/spec.md.
"""

from __future__ import annotations

import io
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from evokai_docs import (
    Data,
    DocError,
    Palette,
    check_locale,
    fmt,
    palette,
    run,
    safe_filename,
    split_bold,
    write_output,
)
from evokai_tables import (
    ChartData,
    Table,
    build_table,
    chart_data,
    kpi_items,
)

FONT = "Calibri"
TEXT_WIDTH_CM = 16.6
BLOCK_TYPES = (
    "heading",
    "paragraph",
    "bullets",
    "numbered",
    "table",
    "kpis",
    "chart",
    "pagebreak",
)
MAX_BLOCKS = 300


def _rgb(hex6: str) -> Any:
    from docx.shared import RGBColor

    return RGBColor.from_string(hex6)


def _qn(tag: str) -> str:
    from docx.oxml.ns import qn

    return qn(tag)


def _el(tag: str, **attrs: str) -> Any:
    from docx.oxml import OxmlElement

    e = OxmlElement(tag)
    for k, v in attrs.items():
        e.set(_qn(f"w:{k}"), v)
    return e


def set_style(
    style: Any, size: float, color: str, *, bold: bool = False, italic: bool = False
) -> None:
    """Give a style a plain font (no theme font or colour), a size and a colour.

    Args:
        style: A python-docx style.
        size: Points.
        color: ``RRGGBB``.
        bold: Bold.
        italic: Italic.
    """
    from docx.shared import Pt

    font = style.font
    font.name = FONT
    font.size = Pt(size)
    font.bold = bold
    font.italic = italic
    font.color.rgb = _rgb(color)
    rpr = style.element.get_or_add_rPr()
    fonts = rpr.find(_qn("w:rFonts"))
    if fonts is not None:
        for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(_qn(f"w:{attr}"), None)
        fonts.set(_qn("w:eastAsia"), FONT)
        fonts.set(_qn("w:cs"), FONT)
    col = rpr.find(_qn("w:color"))
    if col is not None:
        for attr in ("themeColor", "themeShade", "themeTint"):
            col.attrib.pop(_qn(f"w:{attr}"), None)


def setup(doc: Any, pal: Palette, locale: str) -> None:
    """Page size, margins and styles.

    Args:
        doc: The document.
        pal: Colours.
        locale: For the proofing language.
    """
    from docx.shared import Cm, Pt

    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.2)
    sec.top_margin, sec.bottom_margin = Cm(2.4), Cm(2.2)
    sec.header_distance, sec.footer_distance = Cm(1.1), Cm(1.0)
    styles = doc.styles
    normal = styles["Normal"]
    set_style(normal, 10.5, pal.text)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.15
    lang = _el("w:lang", val="it-IT" if locale == "it" else "en-GB")
    normal.element.get_or_add_rPr().append(lang)
    title = styles["Title"]
    set_style(title, 24, pal.accent, bold=True)
    ppr = title.element.get_or_add_pPr()
    for b in ppr.findall(_qn("w:pBdr")):
        ppr.remove(b)
    title.paragraph_format.space_after = Pt(4)
    sub = styles["Subtitle"]
    set_style(sub, 13, pal.muted)
    sub.paragraph_format.space_after = Pt(2)
    for level, size, before in ((1, 16, 18), (2, 13, 14), (3, 11.5, 10)):
        h = styles[f"Heading {level}"]
        set_style(h, size, pal.accent if level < 3 else pal.text, bold=True)
        h.paragraph_format.space_before = Pt(before)
        h.paragraph_format.space_after = Pt(4)
        h.paragraph_format.keep_with_next = True
    for name in ("Header", "Footer"):
        styles[name].paragraph_format.tab_stops.clear_all()
    for name in ("List Bullet", "List Number"):
        styles[name].paragraph_format.space_after = Pt(3)


def add_runs(par: Any, text: str, *, size: float | None = None, color: str | None = None) -> None:
    """Add a text with ``**bold**`` parts and line breaks to a paragraph.

    Args:
        par: The paragraph.
        text: The text (placeholders already resolved).
        size: Points, or the style's.
        color: ``RRGGBB``, or the style's.
    """
    from docx.shared import Pt

    for piece, bold in split_bold(text):
        lines = piece.split("\n")
        for i, line in enumerate(lines):
            run_ = par.add_run(line)
            run_.bold = bold or None
            if size:
                run_.font.size = Pt(size)
            if color:
                run_.font.color.rgb = _rgb(color)
            if i < len(lines) - 1:
                run_.add_break()


def add_field(par: Any, code: str, *, size: float, color: str) -> None:
    """Add a field (PAGE, NUMPAGES) to a paragraph.

    Args:
        par: The paragraph.
        code: The field code.
        size: Points.
        color: ``RRGGBB``.
    """
    from docx.shared import Pt

    def run_with(*children: Any) -> None:
        r = par.add_run()
        r.font.size = Pt(size)
        r.font.color.rgb = _rgb(color)
        for c in children:
            r._r.append(c)

    run_with(_el("w:fldChar", fldCharType="begin"))
    instr = _el("w:instrText")
    instr.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    instr.text = f" {code} "
    run_with(instr)
    run_with(_el("w:fldChar", fldCharType="separate"))
    r = par.add_run("1")
    r.font.size = Pt(size)
    r.font.color.rgb = _rgb(color)
    run_with(_el("w:fldChar", fldCharType="end"))


def header_footer(doc: Any, header: str, footer: str, pal: Palette, locale: str) -> None:
    """Header (from page 2) and footer with ``Pagina X di Y``.

    Args:
        doc: The document.
        header: Header text.
        footer: Footer text (left).
        pal: Colours.
        locale: For the page words.
    """
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
    from docx.shared import Cm, Pt

    sec = doc.sections[0]
    sec.different_first_page_header_footer = True
    if header:
        p = sec.header.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        add_runs(p, header, size=8.5, color=pal.muted)
    before, _, after = (
        "Pagina {n} di {total}" if locale == "it" else "Page {n} of {total}"
    ).partition("{n}")
    middle, _, end = after.partition("{total}")
    for foot in (sec.footer, sec.first_page_footer):
        p = foot.paragraphs[0]
        p.paragraph_format.tab_stops.add_tab_stop(Cm(TEXT_WIDTH_CM), WD_TAB_ALIGNMENT.RIGHT)
        if footer:
            add_runs(p, footer, size=8.5, color=pal.muted)
        r = p.add_run("\t" + before)
        r.font.size = Pt(8.5)
        r.font.color.rgb = _rgb(pal.muted)
        add_field(p, "PAGE", size=8.5, color=pal.muted)
        r = p.add_run(middle)
        r.font.size = Pt(8.5)
        r.font.color.rgb = _rgb(pal.muted)
        add_field(p, "NUMPAGES", size=8.5, color=pal.muted)
        if end:
            p.add_run(end)


def rule(doc: Any, color: str) -> None:
    """A thin horizontal line in the accent colour (a paragraph's bottom border).

    Args:
        doc: The document.
        color: ``RRGGBB``.
    """
    from docx.shared import Pt

    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(14)
    bdr = _el("w:pBdr")
    bdr.append(_el("w:bottom", val="single", sz="12", space="1", color=color))
    p._p.get_or_add_pPr().append(bdr)


def shade(cell: Any, color: str) -> None:
    """Fill a table cell.

    Args:
        cell: The cell.
        color: ``RRGGBB``.
    """
    tcpr = cell._tc.get_or_add_tcPr()
    tcpr.append(_el("w:shd", val="clear", color="auto", fill=color))


def cell_borders(cell: Any, **sides: tuple[str, int]) -> None:
    """Set some borders of a cell: ``top=(color, eighths of a point)``.

    Args:
        cell: The cell.
        sides: Side to (colour, size); size 0 removes it.
    """
    tcpr = cell._tc.get_or_add_tcPr()
    borders = tcpr.find(_qn("w:tcBorders"))
    if borders is None:
        borders = _el("w:tcBorders")
        tcpr.append(borders)
    for side, (color, size) in sides.items():
        val = "single" if size else "nil"
        borders.append(_el(f"w:{side}", val=val, sz=str(size), space="0", color=color))


def table_borders(table: Any, color: str) -> None:
    """Light horizontal lines only.

    Args:
        table: The table.
        color: ``RRGGBB``.
    """
    tblpr = table._tbl.tblPr
    borders = _el("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideV"):
        borders.append(_el(f"w:{side}", val="nil"))
    borders.append(_el("w:insideH", val="single", sz="4", space="0", color=color))
    borders.append(_el("w:bottom", val="single", sz="4", space="0", color=color))
    tblpr.append(borders)


def cell_text(cell: Any, text: str, *, size: float, color: str, bold: bool, align: Any) -> None:
    """Write a cell's single paragraph.

    Args:
        cell: The cell.
        text: Its text.
        size: Points.
        color: ``RRGGBB``.
        bold: Bold.
        align: Paragraph alignment.
    """
    from docx.shared import Pt

    p = cell.paragraphs[0]
    p.alignment = align
    p.paragraph_format.space_before = Pt(2.5)
    p.paragraph_format.space_after = Pt(2.5)
    p.paragraph_format.line_spacing = 1.0
    r = p.add_run(text)
    r.font.size = Pt(size)
    r.font.bold = bold or None
    r.font.color.rgb = _rgb(color)


def column_widths(chars: list[int], total_cm: float, fixed: list[float | None]) -> list[float]:
    """Column widths in cm, in proportion to their content (fixed ones kept).

    Args:
        chars: Longest text per column.
        total_cm: The width to fill.
        fixed: Widths given in the spec (cm), or None.

    Returns:
        Widths in cm.
    """
    weights = [max(4, min(c, 40)) for c in chars]
    free = total_cm - sum(f for f in fixed if f)
    loose = sum(w for w, f in zip(weights, fixed, strict=True) if not f) or 1
    return [f if f else max(1.4, free * w / loose) for w, f in zip(weights, fixed, strict=True)]


def add_table(doc: Any, table: Table, pal: Palette, locale: str) -> None:
    """A styled table: shaded header repeated on every page, banded rows, totals row.

    Args:
        doc: The document.
        table: The table.
        pal: Colours.
        locale: For the cell formats.
    """
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm

    heads, body, tot = table.texts(locale)
    cols = table.columns
    size = 9 if len(cols) <= 6 else 8
    widths = column_widths(table.widths(locale), TEXT_WIDTH_CM, [c.width for c in cols])
    n = 1 + len(body) + (1 if tot else 0)
    t = doc.add_table(rows=n, cols=len(cols))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    table_borders(t, pal.border)
    right, left = WD_ALIGN_PARAGRAPH.RIGHT, WD_ALIGN_PARAGRAPH.LEFT
    rows = t.rows
    trpr = rows[0]._tr.get_or_add_trPr()
    trpr.append(_el("w:tblHeader"))
    for ci, col in enumerate(cols):
        cell = rows[0].cells[ci]
        shade(cell, pal.accent)
        cell_text(
            cell,
            heads[ci],
            size=size,
            color=pal.white,
            bold=True,
            align=right if col.right else left,
        )
    for ri, values in enumerate(body, 1):
        rows[ri]._tr.get_or_add_trPr().append(_el("w:cantSplit"))
        for ci, col in enumerate(cols):
            cell = rows[ri].cells[ci]
            if ri % 2 == 0:
                shade(cell, pal.band)
            cell_text(
                cell,
                values[ci],
                size=size,
                color=pal.text,
                bold=False,
                align=right if col.right else left,
            )
    if tot:
        r = rows[-1]
        for ci, col in enumerate(cols):
            cell = r.cells[ci]
            shade(cell, pal.light)
            cell_borders(cell, top=(pal.accent, 12))
            kind = table.total_kinds[ci] if table.total_kinds else None
            align = right if col.right and kind != "label" else left
            cell_text(cell, tot[ci], size=size, color=pal.text, bold=True, align=align)
    for row in rows:
        for ci, cell in enumerate(row.cells):
            cell.width = Cm(widths[ci])


def add_kpis(doc: Any, items: list[dict[str, Any]], pal: Palette) -> None:
    """A row (or rows) of key figure cards.

    Args:
        doc: The document.
        items: Formatted key figures (``kpi_items``).
        pal: Colours.
    """
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    per_row = 4 if len(items) in (4, 7, 8) else min(3, len(items))
    for start in range(0, len(items), per_row):
        chunk = items[start : start + per_row]
        t = doc.add_table(rows=1, cols=per_row)
        t.autofit = False
        width = TEXT_WIDTH_CM / per_row
        for ci in range(per_row):
            cell = t.rows[0].cells[ci]
            cell.width = Cm(width)
            white = (pal.white, 24)
            if ci >= len(chunk):
                cell_borders(cell, top=white, bottom=white, left=white, right=white)
                continue
            it = chunk[ci]
            shade(cell, pal.band)
            cell_borders(cell, top=white, bottom=white, right=white, left=(pal.accent, 24))
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(5)
            p.paragraph_format.space_after = Pt(1)
            add_runs(p, str(it["label"]), size=8.5, color=pal.muted)
            value = str(it["value"])
            room_pt = width * 28.35 - 14
            size = max(11.0, min(20.0, room_pt / (0.56 * max(len(value), 1))))
            p = cell.add_paragraph()
            p.paragraph_format.space_after = Pt(1 if it["delta"] else 6)
            r = p.add_run(value)
            r.font.size = Pt(size)
            r.font.bold = True
            r.font.color.rgb = _rgb(pal.accent)
            if it["delta"]:
                p = cell.add_paragraph()
                p.paragraph_format.space_after = Pt(5)
                color = {1: pal.positive, -1: pal.negative}.get(int(it["sign"]), pal.muted)
                r = p.add_run(str(it["delta"]))
                r.font.size = Pt(8.5)
                r.font.bold = True
                r.font.color.rgb = _rgb(color)
                if it["deltaLabel"]:
                    r = p.add_run(" " + str(it["deltaLabel"]))
                    r.font.size = Pt(8.5)
                    r.font.color.rgb = _rgb(pal.muted)
            for par in cell.paragraphs:
                par.alignment = WD_ALIGN_PARAGRAPH.LEFT
                par.paragraph_format.left_indent = Cm(0.25)
        doc.add_paragraph().paragraph_format.space_after = Pt(2)


def chart_png(chart: ChartData, pal: Palette, locale: str) -> bytes:
    """Draw a chart with matplotlib as a PNG.

    Args:
        chart: The data.
        pal: Colours.
        locale: For the numbers.

    Returns:
        PNG bytes.

    Raises:
        DocError: matplotlib is not installed.
    """
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.ticker import FuncFormatter
    except ImportError:
        raise DocError("matplotlib is not available here: leave out chart blocks") from None

    plt.rcParams.update({
        "font.size": 8.5,
        "font.family": "DejaVu Sans",
        "axes.edgecolor": "#" + pal.border,
        "axes.labelcolor": "#" + pal.text,
        "xtick.color": "#" + pal.muted,
        "ytick.color": "#" + pal.muted,
    })
    colors = ["#" + c for c in pal.series]
    axis = {"eur": "eur0", "num": "int", "num1": "int"}.get(chart.format, chart.format)
    label = {"eur": "eur0"}.get(chart.format, chart.format)
    n = len(chart.categories)
    height = 3.2 if chart.type != "bar" else max(2.4, min(7.0, 0.8 + 0.32 * n))
    fig, ax = plt.subplots(figsize=(7.0 if chart.type != "pie" else 6.0, height), dpi=200)
    nan = float("nan")
    try:
        if chart.type == "pie":
            values = [v or 0 for v in chart.series[0][1]]
            total = sum(values) or 1
            wedges, _ = ax.pie(
                values,
                colors=[colors[i % len(colors)] for i in range(n)],
                startangle=90,
                counterclock=False,
                wedgeprops={"linewidth": 1.5, "edgecolor": "white", "width": 0.42},
            )
            labels = [
                f"{c}  {fmt(v / total, 'pct100', locale)}"
                for c, v in zip(chart.categories, values, strict=True)
            ]
            ax.legend(wedges, labels, loc="center left", bbox_to_anchor=(1.0, 0.5), frameon=False)
            ax.set_aspect("equal")
        else:
            series = [
                (name, [nan if v is None else v for v in vals]) for name, vals in chart.series
            ]
            k = len(series)
            xs = list(range(n))
            formatter = FuncFormatter(lambda v, _pos: fmt(v, axis, locale))
            if chart.type == "line":
                for i, (name, vals) in enumerate(series):
                    ax.plot(
                        xs,
                        vals,
                        marker="o",
                        markersize=3.5,
                        linewidth=2,
                        color=colors[i % len(colors)],
                        label=name,
                    )
                ax.yaxis.set_major_formatter(formatter)
                ax.grid(axis="y", color="#" + pal.border, linewidth=0.6)
                ax.set_xticks(xs, chart.categories)
            elif chart.type == "column":
                width = 0.8 / k
                for i, (name, vals) in enumerate(series):
                    pos = [x - 0.4 + width * (i + 0.5) for x in xs]
                    bars = ax.bar(
                        pos, vals, width=width * 0.92, color=colors[i % len(colors)], label=name
                    )
                    if k == 1 and n <= 8:
                        ax.bar_label(
                            bars,
                            labels=[fmt(v, label, locale) if v == v else "" for v in vals],
                            padding=2,
                            fontsize=7,
                            color="#" + pal.text,
                        )
                ax.yaxis.set_major_formatter(formatter)
                ax.grid(axis="y", color="#" + pal.border, linewidth=0.6)
                ax.set_xticks(xs, chart.categories)
            else:
                width = 0.8 / k
                for i, (name, vals) in enumerate(series):
                    pos = [x - 0.4 + width * (i + 0.5) for x in xs]
                    bars = ax.barh(
                        pos, vals, height=width * 0.92, color=colors[i % len(colors)], label=name
                    )
                    if k == 1 and n <= 15:
                        ax.bar_label(
                            bars,
                            labels=[fmt(v, label, locale) if v == v else "" for v in vals],
                            padding=3,
                            fontsize=7,
                            color="#" + pal.text,
                        )
                ax.xaxis.set_major_formatter(formatter)
                ax.grid(axis="x", color="#" + pal.border, linewidth=0.6)
                ax.set_yticks(xs, chart.categories)
                ax.invert_yaxis()
                ax.margins(x=0.15)
            ax.set_axisbelow(True)
            for side in ("top", "right", "left" if chart.type != "bar" else "bottom"):
                ax.spines[side].set_visible(False)
            ax.tick_params(length=0)
            longest = max((len(c) for c in chart.categories), default=0)
            if chart.type != "bar" and (n > 8 or longest * n > 70):
                plt.setp(ax.get_xticklabels(), rotation=35, ha="right")
            if k > 1:
                ax.legend(frameon=False, loc="upper left", bbox_to_anchor=(0, 1.12), ncol=k)
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", bbox_inches="tight", facecolor="white")
        return buf.getvalue()
    finally:
        plt.close(fig)


def picture_width(png: bytes, max_height_cm: float = 8.5) -> float:
    """The width to place a PNG at: the text width, or less so it is at most so tall.

    Args:
        png: The image.
        max_height_cm: The tallest it may be.

    Returns:
        Centimetres.
    """
    width = int.from_bytes(png[16:20], "big")
    height = int.from_bytes(png[20:24], "big")
    if not width or not height:
        return TEXT_WIDTH_CM
    return min(TEXT_WIDTH_CM, max_height_cm * width / height)


def numbered_list(doc: Any) -> int | None:
    """A fresh numbering (restarting at 1) for the List Number style.

    Args:
        doc: The document.

    Returns:
        Its numId, or None when the template has no numbering for the style.
    """
    try:
        style = doc.styles["List Number"]
        num_id = style.element.pPr.numPr.numId.val
        numbering = doc.part.numbering_part.element
        num = numbering.num_having_numId(num_id)
        abstract = num.abstractNumId.val
        new = numbering.add_num(abstract)
        new.add_lvlOverride(ilvl=0).add_startOverride(1)
        return new.numId
    except (AttributeError, KeyError, NotImplementedError):
        return None


def build(args: dict[str, Any]) -> None:
    """Build the document and save it under output/.

    Args:
        args: The spec.

    Raises:
        DocError: A spec that does not fit the data (every problem listed).
    """
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    locale = check_locale(args.get("locale"))
    pal = palette(args.get("accent"))
    data = Data()
    blocks = args.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise DocError(
            '"blocks" must be a list of blocks like {"type": "paragraph", "text": "..."}'
        )
    if len(blocks) > MAX_BLOCKS:
        raise DocError(f"at most {MAX_BLOCKS} blocks")
    title = subtitle = header = footer = ""
    filename = "document.docx"
    with data.where("title"):
        title = data.text(args.get("title") or "", locale)
    with data.where("subtitle"):
        subtitle = data.text(args.get("subtitle") or "", locale)
    with data.where("header"):
        header = data.text(args.get("header") if args.get("header") is not None else title, locale)
    with data.where("footer"):
        footer = data.text(args.get("footer") or "", locale)
    with data.where("filename"):
        filename = safe_filename(data.text(args.get("filename") or title, locale), "docx", locale)

    doc = docx.Document()
    setup(doc, pal, locale)
    header_footer(doc, header, footer, pal, locale)
    if title:
        doc.add_paragraph(title, style="Title")
    if subtitle:
        doc.add_paragraph(subtitle, style="Subtitle")
    if title or subtitle:
        rule(doc, pal.accent)

    counts = {"table": 0, "chart": 0, "kpis": 0}
    for bi, block in enumerate(blocks):
        kind = block.get("type") if isinstance(block, dict) else None
        label = f"blocks[{bi}] ({kind or '?'})"
        if kind not in BLOCK_TYPES:
            data.problems.append(f"{label}: type must be one of {', '.join(BLOCK_TYPES)}")
            continue
        with data.where(label):
            if kind == "heading":
                level = int(block.get("level") or 1)
                if level not in (1, 2, 3):
                    raise DocError("level is 1, 2 or 3")
                doc.add_heading(data.text(block.get("text"), locale), level=level)
            elif kind == "paragraph":
                text = data.text(block.get("text"), locale)
                for part in [p for p in text.split("\n\n") if p.strip()] or [""]:
                    add_runs(doc.add_paragraph(), part.strip())
            elif kind in ("bullets", "numbered"):
                items = block.get("items")
                if not isinstance(items, list) or not items:
                    raise DocError('"items" must be a non-empty list of texts')
                texts = [data.text(x, locale) for x in items]
                num_id = numbered_list(doc) if kind == "numbered" else None
                for text in texts:
                    p = doc.add_paragraph(
                        style="List Bullet" if kind == "bullets" else "List Number"
                    )
                    if num_id is not None:
                        p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = num_id
                    add_runs(p, text)
            elif kind == "table":
                table = build_table(data, block, locale)
                caption = data.text(block.get("caption") or "", locale)
                add_table(doc, table, pal, locale)
                p = doc.add_paragraph()
                p.paragraph_format.space_before = Pt(4)
                p.paragraph_format.space_after = Pt(10)
                if caption:
                    add_runs(p, caption, size=8.5, color=pal.muted)
                    for r in p.runs:
                        r.italic = True
                counts["table"] += 1
            elif kind == "kpis":
                add_kpis(doc, kpi_items(data, block.get("items"), locale), pal)
                counts["kpis"] += 1
            elif kind == "chart":
                chart = chart_data(data, block.get("chart") or {}, locale)
                png = chart_png(chart, pal, locale)
                if chart.title:
                    p = doc.add_paragraph()
                    p.paragraph_format.keep_with_next = True
                    p.paragraph_format.space_before = Pt(6)
                    p.paragraph_format.space_after = Pt(2)
                    r = p.add_run(chart.title)
                    r.bold = True
                    r.font.size = Pt(10)
                    r.font.color.rgb = _rgb(pal.text)
                doc.add_picture(io.BytesIO(png), width=Cm(picture_width(png)))
                doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
                counts["chart"] += 1
            else:
                doc.add_page_break()
    data.check()

    props = doc.core_properties
    props.title = title
    props.subject = subtitle
    props.author = "Evokai"
    props.language = "it-IT" if locale == "it" else "en-GB"
    buf = io.BytesIO()
    doc.save(buf)
    path = write_output(filename, buf.getvalue())
    print(
        f"Wrote {path} ({len(buf.getvalue()) // 1024 + 1} KB): {len(blocks)} blocks, "
        f"{counts['table']} table(s), {counts['kpis']} key figure row(s), "
        f"{counts['chart']} chart(s). "
        f"{data.placeholders} placeholder(s) resolved."
    )


if __name__ == "__main__":
    run(build)
