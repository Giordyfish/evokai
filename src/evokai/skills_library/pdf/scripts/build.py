"""Build a PDF report from input files: headings, text, tables, key figures, vector charts.

Args on stdin (JSON): {filename, title, subtitle?, locale?, accent?, header?, footer?,
blocks: [heading | paragraph | bullets | numbered | table | kpis | chart | pagebreak]}, the same
blocks as the word skill. Figures come from references to the input files, never from the args.
See references/spec.md.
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
    word,
    write_output,
)
from evokai_tables import (
    ChartData,
    Table,
    build_table,
    chart_data,
    kpi_items,
)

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
MARGIN_CM = 2.0
FONT, BOLD, ITALIC = "Helvetica", "Helvetica-Bold", "Helvetica-Oblique"
FALLBACK = {
    chr(0x2212): "-",
    chr(0x2010): "-",
    chr(0x2011): "-",
    chr(0x2012): "-",
    chr(0x2015): "-",
    chr(0x2192): "->",
    chr(0x2190): "<-",
    chr(0x2264): "<=",
    chr(0x2265): ">=",
    chr(0x2248): "~",
    chr(0x2260): "!=",
    chr(0x00A0): " ",
    chr(0x202F): " ",
    chr(0x2009): " ",
    chr(0x2713): "v",
    chr(0x25B2): "+",
    chr(0x25BC): "-",
}


def plain(text: str) -> str:
    """A text the standard PDF fonts can show (Windows-1252: accents and the euro sign are fine).

    Args:
        text: The text.

    Returns:
        The text with other characters replaced by a close ASCII form or ``?``.
    """
    out = []
    for ch in text:
        ch = FALLBACK.get(ch, ch)
        try:
            ch.encode("cp1252")
        except UnicodeEncodeError:
            ch = "?"
        out.append(ch)
    return "".join(out)


def markup(text: str) -> str:
    """A text as reportlab paragraph markup: escaped, ``**bold**`` as bold, newlines as breaks.

    Args:
        text: The text (placeholders resolved).

    Returns:
        The markup.
    """
    parts = []
    for piece, bold in split_bold(plain(text)):
        esc = piece.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        esc = esc.replace("\n", "<br/>")
        parts.append(f"<b>{esc}</b>" if bold else esc)
    return "".join(parts)


def _color(hex6: str) -> Any:
    from reportlab.lib.colors import HexColor

    return HexColor("#" + hex6)


def make_styles(pal: Palette) -> dict[str, Any]:
    """Paragraph styles.

    Args:
        pal: Colours.

    Returns:
        Styles by name.
    """
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT
    from reportlab.lib.styles import ParagraphStyle

    text, muted, accent = _color(pal.text), _color(pal.muted), _color(pal.accent)
    base = ParagraphStyle(
        "body", fontName=FONT, fontSize=10, leading=14, textColor=text, spaceAfter=6
    )
    return {
        "body": base,
        "title": ParagraphStyle(
            "title", base, fontName=BOLD, fontSize=22, leading=27, textColor=accent, spaceAfter=4
        ),
        "subtitle": ParagraphStyle(
            "subtitle", base, fontSize=12, leading=16, textColor=muted, spaceAfter=4
        ),
        "h1": ParagraphStyle(
            "h1",
            base,
            fontName=BOLD,
            fontSize=15,
            leading=19,
            textColor=accent,
            spaceBefore=14,
            spaceAfter=5,
            keepWithNext=1,
        ),
        "h2": ParagraphStyle(
            "h2",
            base,
            fontName=BOLD,
            fontSize=12.5,
            leading=16,
            textColor=accent,
            spaceBefore=11,
            spaceAfter=4,
            keepWithNext=1,
        ),
        "h3": ParagraphStyle(
            "h3",
            base,
            fontName=BOLD,
            fontSize=11,
            leading=14,
            textColor=text,
            spaceBefore=8,
            spaceAfter=3,
            keepWithNext=1,
        ),
        "item": ParagraphStyle("item", base, spaceAfter=2),
        "caption": ParagraphStyle(
            "caption",
            base,
            fontName=ITALIC,
            fontSize=8.5,
            leading=11,
            textColor=muted,
            spaceBefore=4,
            spaceAfter=10,
        ),
        "chart_title": ParagraphStyle(
            "chart_title",
            base,
            fontName=BOLD,
            fontSize=10,
            leading=13,
            spaceBefore=6,
            spaceAfter=4,
            keepWithNext=1,
        ),
        "cell": ParagraphStyle(
            "cell", base, fontSize=8.5, leading=10.5, spaceAfter=0, alignment=TA_LEFT
        ),
        "cell_r": ParagraphStyle(
            "cell_r", base, fontSize=8.5, leading=10.5, spaceAfter=0, alignment=TA_RIGHT
        ),
        "kpi_label": ParagraphStyle(
            "kpi_label", base, fontSize=8.5, leading=11, textColor=muted, spaceAfter=2
        ),
        "kpi_value": ParagraphStyle(
            "kpi_value",
            base,
            fontName=BOLD,
            fontSize=18,
            leading=22,
            textColor=accent,
            spaceAfter=2,
        ),
        "kpi_delta": ParagraphStyle(
            "kpi_delta", base, fontSize=8.5, leading=11, textColor=muted, spaceAfter=0
        ),
    }


def text_width(page_width: float) -> float:
    """The width of the text frame.

    Args:
        page_width: Points.

    Returns:
        Points.
    """
    from reportlab.lib.units import cm

    return page_width - 2 * MARGIN_CM * cm


def table_flowable(
    table: Table, pal: Palette, styles: dict[str, Any], locale: str, width: float
) -> Any:
    """A table with its header repeated on every page, banded rows and a totals row.

    Args:
        table: The table.
        pal: Colours.
        styles: Paragraph styles.
        locale: For the cell formats.
        width: Points available.

    Returns:
        The flowable.
    """
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, TableStyle
    from reportlab.platypus import Table as RLTable

    heads, body, tot = table.texts(locale)
    cols = table.columns
    size = 8.5 if len(cols) <= 6 else 7.5
    chars = table.widths(locale)
    weights = [max(4, min(c, 40)) for c in chars]
    fixed = [c.width * 28.35 if c.width else None for c in cols]
    free = width - sum(f for f in fixed if f)
    loose = sum(w for w, f in zip(weights, fixed, strict=True) if not f) or 1
    widths = [f if f else max(36.0, free * w / loose) for w, f in zip(weights, fixed, strict=True)]
    scale = width / sum(widths)
    widths = [w * scale for w in widths]

    def style(right: bool, *, bold: bool = False, color: str | None = None) -> Any:
        base = styles["cell_r" if right else "cell"]
        return ParagraphStyle(
            f"c{int(right)}{int(bold)}{color}",
            base,
            fontSize=size,
            leading=size + 2.2,
            fontName=BOLD if bold else FONT,
            textColor=_color(color) if color else base.textColor,
        )

    head_styles = [style(c.right, bold=True, color=pal.white) for c in cols]
    body_styles = [style(c.right) for c in cols]
    rows = [[Paragraph(markup(h), head_styles[i]) for i, h in enumerate(heads)]]
    rows += [[Paragraph(markup(v), body_styles[i]) for i, v in enumerate(r)] for r in body]
    if tot:
        kinds = table.total_kinds or [None] * len(cols)
        rows.append([
            Paragraph(markup(v), style(c.right and kinds[i] != "label", bold=True))
            for i, (v, c) in enumerate(zip(tot, cols, strict=True))
        ])
    t = RLTable(rows, colWidths=widths, repeatRows=1)
    last_body = len(body)
    cmds: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), _color(pal.accent)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    if body:
        cmds += [
            ("ROWBACKGROUNDS", (0, 1), (-1, last_body), [_color(pal.white), _color(pal.band)]),
            ("LINEBELOW", (0, 1), (-1, last_body), 0.4, _color(pal.border)),
        ]
    if tot:
        cmds += [
            ("BACKGROUND", (0, -1), (-1, -1), _color(pal.light)),
            ("LINEABOVE", (0, -1), (-1, -1), 1.2, _color(pal.accent)),
        ]
    t.setStyle(TableStyle(cmds))
    return t


def kpi_flowable(
    items: list[dict[str, Any]], pal: Palette, styles: dict[str, Any], width: float
) -> Any:
    """Key figure cards, up to four per row.

    Args:
        items: Formatted key figures (``kpi_items``).
        pal: Colours.
        styles: Paragraph styles.
        width: Points available.

    Returns:
        The flowable.
    """
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, Spacer, TableStyle
    from reportlab.platypus import Table as RLTable

    per_row = 4 if len(items) in (4, 7, 8) else min(3, len(items))
    gap = 8.0
    card = (width - gap * (per_row - 1)) / per_row
    grid: list[list[Any]] = []
    cmds: list[tuple[Any, ...]] = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]
    for start in range(0, len(items), per_row):
        r = len(grid)
        row: list[Any] = []
        for i in range(per_row):
            if i:
                row.append("")
            col = 2 * i
            if start + i >= len(items):
                row.append("")
                continue
            it = items[start + i]
            value = str(it["value"])
            size = max(11.0, min(20.0, (card - 18) / (0.56 * max(len(value), 1))))
            vstyle = ParagraphStyle(
                f"v{size}", styles["kpi_value"], fontSize=size, leading=size * 1.2
            )
            cell = [
                Paragraph(markup(str(it["label"])), styles["kpi_label"]),
                Paragraph(markup(value), vstyle),
            ]
            if it["delta"]:
                color = {1: pal.positive, -1: pal.negative}.get(int(it["sign"]), pal.muted)
                extra = f" {markup(str(it['deltaLabel']))}" if it["deltaLabel"] else ""
                cell.append(
                    Paragraph(
                        f'<font color="#{color}"><b>{markup(str(it["delta"]))}</b></font>{extra}',
                        styles["kpi_delta"],
                    )
                )
            row.append(cell)
            cmds += [
                ("BACKGROUND", (col, r), (col, r), _color(pal.band)),
                ("LINEBEFORE", (col, r), (col, r), 3, _color(pal.accent)),
            ]
        grid.append(row)
        if start + per_row < len(items):
            grid.append([""] * (2 * per_row - 1))
    widths: list[float] = []
    for i in range(per_row):
        if i:
            widths.append(gap)
        widths.append(card)
    t = RLTable(grid, colWidths=widths, hAlign="LEFT")
    t.setStyle(TableStyle(cmds))
    return [t, Spacer(1, 10)]


def chart_drawing(chart: ChartData, pal: Palette, locale: str, width: float) -> Any:
    """A vector chart drawn with reportlab's graphics.

    Args:
        chart: The data.
        pal: Colours.
        locale: For the numbers.
        width: Points available.

    Returns:
        The drawing.
    """
    from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
    from reportlab.graphics.charts.legends import Legend
    from reportlab.graphics.charts.linecharts import HorizontalLineChart
    from reportlab.graphics.charts.piecharts import Pie
    from reportlab.graphics.shapes import Drawing

    colors = [_color(c) for c in pal.series]
    text, muted, border = _color(pal.text), _color(pal.muted), _color(pal.border)
    axis = {"eur": "eur0", "num": "int", "num1": "int"}.get(chart.format, chart.format)
    label = {"eur": "eur0"}.get(chart.format, chart.format)
    n = len(chart.categories)
    k = len(chart.series)
    cats = [plain(c) for c in chart.categories]
    data = [tuple(v if v is not None else 0 for v in vals) for _, vals in chart.series]

    def legend(x: float, y: float, pairs: list[tuple[Any, str]], columns: int = 6) -> Any:
        lg = Legend()
        lg.x, lg.y = x, y
        lg.alignment = "right"
        lg.fontName, lg.fontSize = FONT, 8
        lg.fillColor = text
        lg.colorNamePairs = pairs
        lg.columnMaximum = max(1, -(-len(pairs) // columns)) if columns else len(pairs)
        lg.dx, lg.dy, lg.deltax, lg.deltay = 8, 8, 70, 11
        lg.strokeWidth = 0
        lg.strokeColor = None
        lg.boxAnchor = "nw"
        return lg

    if chart.type == "pie":
        height = 190.0
        d = Drawing(width, height)
        pie = Pie()
        pie.x, pie.y, pie.width, pie.height = 30, 15, 160, 160
        values = [v or 0 for v in chart.series[0][1]]
        total = sum(values) or 1
        pie.data = values
        pie.labels = None
        pie.startAngle, pie.direction = 90, "clockwise"
        pie.slices.strokeColor = _color(pal.white)
        pie.slices.strokeWidth = 1.2
        for i in range(n):
            pie.slices[i].fillColor = colors[i % len(colors)]
        d.add(pie)
        pairs = [
            (
                colors[i % len(colors)],
                f"{cats[i]}  {plain(fmt(values[i] / total, 'pct100', locale))}",
            )
            for i in range(n)
        ]
        d.add(legend(230, 160, pairs, columns=1 if n <= 12 else 2))
        return d

    if chart.type == "bar":
        height = max(110.0, min(420.0, 40 + n * (14 + 6 * k)))
        bc: Any = HorizontalBarChart()
        bc.x, bc.y = 90, 22
        bc.width, bc.height = width - 150, height - 30
        bc.categoryAxis.reverseDirection = 1
        bc.categoryAxis.labels.boxAnchor = "e"
        bc.categoryAxis.labels.dx = -4
    else:
        height = 200.0
        bc = HorizontalLineChart() if chart.type == "line" else VerticalBarChart()
        bc.x, bc.y = 58, 45 if n > 8 else 28
        bc.width, bc.height = width - 70, height - bc.y - (26 if k > 1 else 12)
        if n > 8 or sum(len(c) for c in cats) > 70:
            bc.categoryAxis.labels.angle = 35
            bc.categoryAxis.labels.boxAnchor = "ne"
            bc.categoryAxis.labels.dx = 4
        else:
            bc.categoryAxis.labels.boxAnchor = "n"
        bc.categoryAxis.labels.dy = -3
    d = Drawing(width, height)
    bc.data = data
    bc.categoryAxis.categoryNames = cats
    bc.categoryAxis.labels.fontName = FONT
    bc.categoryAxis.labels.fontSize = 7.5
    bc.categoryAxis.labels.fillColor = muted
    bc.categoryAxis.strokeColor = border
    if chart.type != "bar":
        bc.categoryAxis.tickDown = 0
    else:
        bc.categoryAxis.tickLeft = 0
    va = bc.valueAxis
    va.labels.fontName, va.labels.fontSize, va.labels.fillColor = FONT, 7.5, muted
    va.labelTextFormat = lambda v: plain(fmt(v, axis, locale))
    va.strokeColor = None if chart.type != "bar" else border
    va.visibleGrid = 1
    va.gridStrokeColor = border
    va.gridStrokeWidth = 0.4
    lows = [v for vals in data for v in vals]
    if chart.type != "line" or min(lows, default=0) >= 0:
        va.valueMin = min(0, min(lows, default=0))
    if chart.type == "line":
        for i in range(k):
            bc.lines[i].strokeColor = colors[i % len(colors)]
            bc.lines[i].strokeWidth = 1.8
        from reportlab.graphics.widgets.markers import makeMarker

        for i in range(k):
            bc.lines[i].symbol = makeMarker(
                "FilledCircle",
                size=3.5,
                fillColor=colors[i % len(colors)],
                strokeColor=colors[i % len(colors)],
            )
        bc.joinedLines = 1
    else:
        for i in range(k):
            bc.bars[i].fillColor = colors[i % len(colors)]
            bc.bars[i].strokeColor = None
        bc.barSpacing = 1.5
        bc.groupSpacing = 8 if chart.type == "column" else 5
        if k == 1 and n <= (8 if chart.type == "column" else 15):
            bc.barLabelFormat = lambda v: plain(fmt(v, label, locale))
            bc.barLabels.fontName, bc.barLabels.fontSize = FONT, 7
            bc.barLabels.fillColor = text
            bc.barLabels.nudge = 7
            if chart.type == "bar":
                bc.barLabels.boxAnchor = "w"
                bc.barLabels.dx = 0
    d.add(bc)
    if k > 1:
        pairs = [(colors[i % len(colors)], plain(name)) for i, (name, _) in enumerate(chart.series)]
        d.add(legend(bc.x, height - 2, pairs, columns=k))
    return d


def page_canvas(title: str, header: str, footer: str, pal: Palette, locale: str) -> Any:
    """A canvas class that draws the header and the footer with ``Pagina X di Y`` on every page.

    Args:
        title: The document's title (header from page 2 when no header is given).
        header: Header text.
        footer: Footer text.
        pal: Colours.
        locale: For the page words.

    Returns:
        The class.
    """
    from reportlab.lib.units import cm
    from reportlab.pdfgen.canvas import Canvas

    class PageCanvas(Canvas):
        def __init__(self, *a: Any, **kw: Any) -> None:
            super().__init__(*a, **kw)
            self._pages: list[dict[str, Any]] = []

        def showPage(self) -> None:
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self.decorate(total)
                super().showPage()
            super().save()

        def decorate(self, total: int) -> None:
            w, h = self._pagesize
            left, right = MARGIN_CM * cm, w - MARGIN_CM * cm
            n = self._pageNumber
            self.saveState()
            self.setFont(FONT, 8)
            self.setFillColor(_color(pal.muted))
            top = header or title
            if n > 1 and top:
                self.drawString(left, h - 1.25 * cm, plain(top)[:110])
                self.setStrokeColor(_color(pal.border))
                self.setLineWidth(0.5)
                self.line(left, h - 1.42 * cm, right, h - 1.42 * cm)
            self.setStrokeColor(_color(pal.border))
            self.setLineWidth(0.5)
            self.line(left, 1.45 * cm, right, 1.45 * cm)
            if footer:
                self.drawString(left, 1.0 * cm, plain(footer)[:110])
            self.drawRightString(right, 1.0 * cm, plain(word(locale, "page", n=n, total=total)))
            self.restoreState()

    return PageCanvas


def build(args: dict[str, Any]) -> None:
    """Build the PDF and save it under output/.

    Args:
        args: The spec.

    Raises:
        DocError: A spec that does not fit the data (every problem listed).
    """
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import cm
    from reportlab.platypus import (
        HRFlowable,
        KeepTogether,
        ListFlowable,
        ListItem,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
    )

    locale = check_locale(args.get("locale"))
    pal = palette(args.get("accent"))
    styles = make_styles(pal)
    data = Data()
    blocks = args.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise DocError(
            '"blocks" must be a list of blocks like {"type": "paragraph", "text": "..."}'
        )
    if len(blocks) > MAX_BLOCKS:
        raise DocError(f"at most {MAX_BLOCKS} blocks")
    title = subtitle = header = footer = ""
    filename = "document.pdf"
    with data.where("title"):
        title = data.text(args.get("title") or "", locale)
    with data.where("subtitle"):
        subtitle = data.text(args.get("subtitle") or "", locale)
    with data.where("header"):
        header = data.text(args.get("header") or "", locale)
    with data.where("footer"):
        footer = data.text(args.get("footer") or "", locale)
    with data.where("filename"):
        filename = safe_filename(data.text(args.get("filename") or title, locale), "pdf", locale)

    width = text_width(A4[0])
    story: list[Any] = []
    if title:
        story.append(Paragraph(markup(title), styles["title"]))
    if subtitle:
        story.append(Paragraph(markup(subtitle), styles["subtitle"]))
    if title or subtitle:
        story.append(
            HRFlowable(
                width="100%", thickness=1.2, color=_color(pal.accent), spaceBefore=4, spaceAfter=14
            )
        )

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
                story.append(
                    Paragraph(markup(data.text(block.get("text"), locale)), styles[f"h{level}"])
                )
            elif kind == "paragraph":
                text = data.text(block.get("text"), locale)
                parts = [p for p in text.split("\n\n") if p.strip()] or [""]
                story += [Paragraph(markup(p.strip()), styles["body"]) for p in parts]
            elif kind in ("bullets", "numbered"):
                items = block.get("items")
                if not isinstance(items, list) or not items:
                    raise DocError('"items" must be a non-empty list of texts')
                paras = [
                    ListItem(Paragraph(markup(data.text(x, locale)), styles["item"])) for x in items
                ]
                opts: dict[str, Any] = {
                    "leftIndent": 16,
                    "bulletFontName": FONT,
                    "bulletFontSize": 9,
                }
                if kind == "bullets":
                    opts |= {
                        "bulletType": "bullet",
                        "start": "•",
                        "bulletColor": _color(pal.accent),
                    }
                else:
                    opts |= {"bulletType": "1", "bulletFormat": "%s."}
                story.append(ListFlowable(paras, spaceAfter=6, **opts))
            elif kind == "table":
                table = build_table(data, block, locale)
                caption = data.text(block.get("caption") or "", locale)
                story.append(table_flowable(table, pal, styles, locale, width))
                story.append(
                    Paragraph(markup(caption), styles["caption"]) if caption else Spacer(1, 10)
                )
                counts["table"] += 1
            elif kind == "kpis":
                story += kpi_flowable(
                    kpi_items(data, block.get("items"), locale), pal, styles, width
                )
                counts["kpis"] += 1
            elif kind == "chart":
                chart = chart_data(data, block.get("chart") or {}, locale)
                drawing: Drawing = chart_drawing(chart, pal, locale, width)
                parts: list[Any] = []
                if chart.title:
                    parts.append(Paragraph(markup(chart.title), styles["chart_title"]))
                parts += [drawing, Spacer(1, 10)]
                story.append(KeepTogether(parts))
                counts["chart"] += 1
            else:
                story.append(PageBreak())
    data.check()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=MARGIN_CM * cm,
        rightMargin=MARGIN_CM * cm,
        topMargin=2.0 * cm,
        bottomMargin=2.0 * cm,
        title=plain(title),
        subject=plain(subtitle),
        author="Evokai",
        creator="Evokai",
        lang="it-IT" if locale == "it" else "en-GB",
    )
    doc.build(story, canvasmaker=page_canvas(title, header, footer, pal, locale))
    path = write_output(filename, buf.getvalue())
    print(
        f"Wrote {path} ({len(buf.getvalue()) // 1024 + 1} KB): {doc.page} page(s), "
        f"{len(blocks)} blocks, {counts['table']} table(s), {counts['kpis']} key figure row(s), "
        f"{counts['chart']} chart(s). "
        f"{data.placeholders} placeholder(s) resolved."
    )


if __name__ == "__main__":
    run(build)
