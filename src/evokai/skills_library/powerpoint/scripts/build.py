"""Build a PowerPoint deck (.pptx) from input files: bullets, key figures, tables, native charts.

Args on stdin (JSON): {filename, title, subtitle?, locale?, accent?, slideCount?, slides: [title |
section | bullets | kpis | table | chart | text]}. With slideCount the deck must have exactly that
many slides, the title slide included, or nothing is written. Figures come from references to
the input files, never from the args. See references/spec.md.
"""

from __future__ import annotations

import io
import math
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from evokai_docs import (
    Data,
    DocError,
    Palette,
    check_locale,
    excel_format,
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
SLIDE_W, SLIDE_H = 13.333, 7.5
MARGIN = 0.6
CONTENT_TOP, CONTENT_BOTTOM = 1.45, 6.75
SLIDE_TYPES = ("title", "section", "bullets", "kpis", "table", "chart", "text")
MAX_SLIDES = 80
ROWS_PER_SLIDE = 12


def _in(x: float) -> Any:
    from pptx.util import Inches

    return Inches(x)


def _rgb(hex6: str) -> Any:
    from pptx.dml.color import RGBColor

    return RGBColor.from_string(hex6)


def box(
    slide: Any, x: float, y: float, w: float, h: float, color: str, *, shape: str = "rect"
) -> Any:
    """A filled shape without outline.

    Args:
        slide: The slide.
        x: Left (inches).
        y: Top (inches).
        w: Width (inches).
        h: Height (inches).
        color: ``RRGGBB``.
        shape: ``rect`` or ``round``.

    Returns:
        The shape.
    """
    from pptx.enum.shapes import MSO_SHAPE

    kind = MSO_SHAPE.ROUNDED_RECTANGLE if shape == "round" else MSO_SHAPE.RECTANGLE
    s = slide.shapes.add_shape(kind, _in(x), _in(y), _in(w), _in(h))
    s.fill.solid()
    s.fill.fore_color.rgb = _rgb(color)
    s.line.fill.background()
    s.shadow.inherit = False
    if shape == "round":
        s.adjustments[0] = 0.06
    return s


def text(
    slide: Any,
    x: float,
    y: float,
    w: float,
    h: float,
    content: str,
    *,
    size: float,
    color: str,
    bold: bool = False,
    align: str = "left",
    anchor: str = "top",
) -> Any:
    """A text box with one paragraph (``**bold**`` parts allowed).

    Args:
        slide: The slide.
        x: Left (inches).
        y: Top (inches).
        w: Width (inches).
        h: Height (inches).
        content: The text.
        size: Points.
        color: ``RRGGBB``.
        bold: Bold.
        align: ``left``, ``center`` or ``right``.
        anchor: ``top``, ``middle`` or ``bottom``.

    Returns:
        The text box.
    """
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN

    tb = slide.shapes.add_textbox(_in(x), _in(y), _in(w), _in(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = _in(0)
    tf.margin_top = tf.margin_bottom = _in(0.02)
    tf.vertical_anchor = {
        "top": MSO_ANCHOR.TOP,
        "middle": MSO_ANCHOR.MIDDLE,
        "bottom": MSO_ANCHOR.BOTTOM,
    }[anchor]
    p = tf.paragraphs[0]
    p.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}[align]
    runs(p, content, size=size, color=color, bold=bold)
    return tb


def runs(p: Any, content: str, *, size: float, color: str, bold: bool = False) -> None:
    """Add a text with ``**bold**`` parts to a paragraph.

    Args:
        p: The paragraph.
        content: The text.
        size: Points.
        color: ``RRGGBB``.
        bold: Bold for every part.
    """
    from pptx.util import Pt

    for piece, strong in split_bold(content) or [("", False)]:
        r = p.add_run()
        r.text = piece.replace("\n", "\v")
        r.font.name = FONT
        r.font.size = Pt(size)
        r.font.bold = bold or strong
        r.font.color.rgb = _rgb(color)


def bullet(p: Any, char: str, color: str, indent_in: float) -> None:
    """Make a paragraph a bullet item (a hanging indent and a bullet character).

    Args:
        p: The paragraph.
        char: The bullet, like ``•`` or ``1.``.
        color: ``RRGGBB`` of the bullet.
        indent_in: Indent (inches).
    """
    from pptx.oxml.xmlchemy import OxmlElement

    ppr = p._p.get_or_add_pPr()
    emu = int(indent_in * 914400)
    ppr.set("marL", str(emu))
    ppr.set("indent", str(-emu))
    clr = OxmlElement("a:buClr")
    srgb = OxmlElement("a:srgbClr")
    srgb.set("val", color)
    clr.append(srgb)
    ppr.append(clr)
    if char.endswith("."):
        auto = OxmlElement("a:buAutoNum")
        auto.set("type", "arabicPeriod")
        ppr.append(auto)
    else:
        font = OxmlElement("a:buFont")
        font.set("typeface", "Arial")
        ppr.append(font)
        bu = OxmlElement("a:buChar")
        bu.set("char", char)
        ppr.append(bu)


def fit_size(
    texts: list[str], width_in: float, height_in: float, sizes: tuple[int, ...]
) -> int | None:
    """The largest font size at which the texts fit a box (an estimate from their length).

    Args:
        texts: One paragraph each.
        width_in: Box width.
        height_in: Box height.
        sizes: Sizes to try, largest first.

    Returns:
        The size, or None when even the smallest is too big.
    """
    for size in sizes:
        per_line = max(1, int(width_in * 72 / (size * 0.5)))
        lines = sum(max(1, math.ceil(len(t) / per_line)) + t.count("\n") for t in texts)
        height = lines * size * 1.2 / 72 + len(texts) * size * 0.5 / 72
        if height <= height_in:
            return size
    return None


class Deck:
    """The presentation being built, with its consistent drawn layout."""

    def __init__(self, title: str, pal: Palette, locale: str) -> None:
        """Start an empty 16:9 deck.

        Args:
            title: Deck title (footer).
            pal: Colours.
            locale: ``it`` or ``en``.
        """
        from pptx import Presentation

        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = _in(SLIDE_W), _in(SLIDE_H)
        self.blank = self.prs.slide_layouts[6]
        self.title = title
        self.pal = pal
        self.locale = locale
        self.footed: list[Any] = []

    def slide(self, heading: str | None = None, *, footer: bool = True) -> Any:
        """A new slide; with a heading, the title bar layout.

        Args:
            heading: The slide's title.
            footer: Whether it gets the footer and number.

        Returns:
            The slide.
        """
        s = self.prs.slides.add_slide(self.blank)
        pal = self.pal
        if heading is not None:
            box(s, MARGIN, 0.42, 0.9, 0.06, pal.accent)
            size = fit_size([heading], SLIDE_W - 2 * MARGIN, 0.7, (28, 24, 22, 20)) or 18
            text(
                s,
                MARGIN,
                0.55,
                SLIDE_W - 2 * MARGIN,
                0.75,
                heading,
                size=size,
                color=pal.text,
                bold=True,
                anchor="middle",
            )
        if footer:
            self.footed.append(s)
        return s

    def finish(self) -> None:
        """Draw footers and slide numbers."""
        pal = self.pal
        for s in self.footed:
            n = list(self.prs.slides).index(s) + 1
            if self.title:
                text(s, MARGIN, 7.02, 9, 0.3, self.title, size=9, color=pal.muted)
            text(
                s,
                SLIDE_W - MARGIN - 1.5,
                7.02,
                1.5,
                0.3,
                str(n),
                size=9,
                color=pal.muted,
                align="right",
            )


def title_slide(deck: Deck, title: str, subtitle: str) -> None:
    """The opening slide.

    Args:
        deck: The deck.
        title: Title.
        subtitle: Subtitle.
    """
    pal = deck.pal
    s = deck.slide(footer=False)
    box(s, 0, 0, 0.28, SLIDE_H, pal.accent)
    box(s, 0.95, 2.55, 1.2, 0.08, pal.accent)
    size = fit_size([title], 11.2, 1.9, (44, 40, 36, 32, 28)) or 24
    lines = max(1, math.ceil(len(title) / max(1, int(11.2 * 72 / (size * 0.5)))))
    height = lines * size * 1.2 / 72 + 0.1
    text(s, 0.95, 2.8, 11.4, height, title, size=size, color=pal.text, bold=True)
    if subtitle:
        text(s, 0.95, 2.8 + height + 0.2, 11.4, 1.0, subtitle, size=20, color=pal.muted)


def section_slide(deck: Deck, title: str) -> None:
    """A section divider on the accent colour.

    Args:
        deck: The deck.
        title: The section's title.
    """
    pal = deck.pal
    s = deck.slide(footer=False)
    box(s, 0, 0, SLIDE_W, SLIDE_H, pal.accent)
    box(s, 0.95, 3.0, 1.2, 0.07, pal.white)
    size = fit_size([title], 11.2, 2.0, (40, 36, 32, 28)) or 24
    text(s, 0.95, 3.25, 11.4, 2.2, title, size=size, color=pal.white, bold=True)


def bullets_slide(deck: Deck, title: str, items: list[str], *, numbered: bool = False) -> Any:
    """A slide of bullet points.

    Args:
        deck: The deck.
        title: Its title.
        items: The points.
        numbered: Numbers instead of bullets.

    Returns:
        The slide.

    Raises:
        DocError: Too many points or too much text for one slide.
    """
    from pptx.util import Pt

    if len(items) > 10:
        raise DocError(f"{len(items)} points: at most 10 per slide, split them into two slides")
    width, height = SLIDE_W - 2 * MARGIN - 0.5, CONTENT_BOTTOM - CONTENT_TOP - 0.2
    size = fit_size(items, width - 0.5, height, (24, 22, 20, 18, 16))
    if size is None:
        raise DocError("too much text for one slide: shorten the points or split the slide")
    s = deck.slide(title)
    tb = s.shapes.add_textbox(_in(MARGIN + 0.1), _in(CONTENT_TOP + 0.15), _in(width), _in(height))
    tf = tb.text_frame
    tf.word_wrap = True
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        bullet(p, "1." if numbered else "•", deck.pal.accent, 0.38)
        p.space_after = Pt(size * 0.55)
        runs(p, item, size=size, color=deck.pal.text)
    return s


def text_slide(deck: Deck, title: str, body: str) -> Any:
    """A slide of plain text paragraphs.

    Args:
        deck: The deck.
        title: Its title.
        body: The text (blank lines separate paragraphs).

    Returns:
        The slide.

    Raises:
        DocError: Too much text for one slide.
    """
    from pptx.util import Pt

    paras = [p.strip() for p in body.split("\n\n") if p.strip()] or [""]
    width, height = SLIDE_W - 2 * MARGIN - 0.5, CONTENT_BOTTOM - CONTENT_TOP - 0.2
    size = fit_size(paras, width, height, (22, 20, 18, 16, 14))
    if size is None:
        raise DocError("too much text for one slide: shorten it or split it into two slides")
    s = deck.slide(title)
    tb = s.shapes.add_textbox(_in(MARGIN + 0.1), _in(CONTENT_TOP + 0.15), _in(width), _in(height))
    tf = tb.text_frame
    tf.word_wrap = True
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(size * 0.7)
        runs(p, para, size=size, color=deck.pal.text)
    return s


def kpis_slide(deck: Deck, title: str, items: list[dict[str, Any]]) -> Any:
    """A slide of key figure cards (up to four per row).

    Args:
        deck: The deck.
        title: Its title.
        items: Formatted key figures (``kpi_items``).

    Returns:
        The slide.
    """
    pal = deck.pal
    s = deck.slide(title)
    per_row = 4 if len(items) in (4, 7, 8) else min(3, len(items))
    rows = math.ceil(len(items) / per_row)
    gap = 0.3
    width = SLIDE_W - 2 * MARGIN
    card_w = (width - gap * (per_row - 1)) / per_row
    card_h = 2.0
    top = CONTENT_TOP + (0.9 if rows == 1 else 0.3)
    inner = card_w - 0.5
    longest = max(len(str(it["value"])) for it in items)
    size = round(max(18.0, min(40.0, inner * 72 / (0.52 * max(longest, 1)))))
    for i, it in enumerate(items):
        r, c = divmod(i, per_row)
        x = MARGIN + c * (card_w + gap)
        y = top + r * (card_h + gap)
        box(s, x, y, card_w, card_h, pal.band)
        box(s, x, y, 0.07, card_h, pal.accent)
        text(s, x + 0.3, y + 0.22, inner, 0.45, str(it["label"]), size=14, color=pal.muted)
        value = str(it["value"])
        text(
            s,
            x + 0.3,
            y + 0.62,
            inner,
            0.85,
            value,
            size=size,
            color=pal.accent,
            bold=True,
            anchor="middle",
        )
        if it["delta"]:
            color = {1: pal.positive, -1: pal.negative}.get(int(it["sign"]), pal.muted)
            tb = text(
                s, x + 0.3, y + 1.45, inner, 0.5, str(it["delta"]), size=14, color=color, bold=True
            )
            if it["deltaLabel"]:
                runs(
                    tb.text_frame.paragraphs[0],
                    " " + str(it["deltaLabel"]),
                    size=12,
                    color=pal.muted,
                )
    return s


def table_slides(deck: Deck, title: str, table: Table) -> list[Any]:
    """One slide per 12 rows of a table; the header on each, the totals on the last.

    Args:
        deck: The deck.
        title: Slide title (numbered when the table spans slides).
        table: The table.

    Returns:
        The slides.
    """
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Pt

    pal = deck.pal
    heads, body, tot = table.texts(deck.locale)
    cols = table.columns
    chunks = [body[i : i + ROWS_PER_SLIDE] for i in range(0, len(body), ROWS_PER_SLIDE)] or [[]]
    chars = table.widths(deck.locale)
    weights = [max(5, min(c, 40)) for c in chars]
    need = sum(chars) * 0.11
    size = 14 if need <= SLIDE_W - 2 * MARGIN and len(cols) <= 5 else 12 if len(cols) <= 7 else 11
    natural = sum(chars) * size * 0.55 / 72 + 0.35 * len(cols)
    width = min(SLIDE_W - 2 * MARGIN, max(natural * 1.25, 6.5))
    fixed = [c.width / 2.54 if c.width else None for c in cols]
    free = width - sum(f for f in fixed if f)
    loose = sum(w for w, f in zip(weights, fixed, strict=True) if not f) or 1
    widths = [f if f else free * w / loose for w, f in zip(weights, fixed, strict=True)]
    slides = []
    for part, rows in enumerate(chunks):
        last = part == len(chunks) - 1
        heading = title + (f" ({part + 1}/{len(chunks)})" if len(chunks) > 1 else "")
        s = deck.slide(heading)
        n = 1 + len(rows) + (1 if tot and last else 0)
        row_h = min(0.42, (CONTENT_BOTTOM - CONTENT_TOP - 0.15) / n)
        if row_h < 0.38:
            size = min(size, 12)
        shape = s.shapes.add_table(
            n, len(cols), _in(MARGIN), _in(CONTENT_TOP + 0.1), _in(width), _in(row_h * n)
        )
        t = shape.table
        t.first_row = True
        t.horz_banding = False
        for ci, w in enumerate(widths):
            t.columns[ci].width = _in(w)
        lines = [heads, *rows] + ([tot] if tot and last else [])
        kinds = table.total_kinds or [None] * len(cols)
        for ri, values in enumerate(lines):
            t.rows[ri].height = _in(row_h)
            is_head, is_total = ri == 0, bool(tot) and last and ri == len(lines) - 1
            for ci, value in enumerate(values):
                cell = t.cell(ri, ci)
                cell.fill.solid()
                fill = (
                    pal.accent
                    if is_head
                    else pal.light
                    if is_total
                    else pal.band
                    if ri % 2 == 0
                    else pal.white
                )
                cell.fill.fore_color.rgb = _rgb(fill)
                cell.margin_left = cell.margin_right = _in(0.1)
                cell.margin_top = cell.margin_bottom = _in(0.03)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                p = cell.text_frame.paragraphs[0]
                right = cols[ci].right and not (is_total and kinds[ci] == "label")
                p.alignment = PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT
                r = p.add_run()
                r.text = value
                r.font.name = FONT
                r.font.size = Pt(size)
                r.font.bold = is_head or is_total
                r.font.color.rgb = _rgb(pal.white if is_head else pal.text)
        slides.append(s)
    return slides


def chart_slide(deck: Deck, title: str, chart: ChartData) -> Any:
    """A slide with a native, editable chart.

    Args:
        deck: The deck.
        title: Its title.
        chart: The data.

    Returns:
        The slide.
    """
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
    from pptx.util import Pt

    pal = deck.pal
    s = deck.slide(title)
    pct = chart.format == "pct"
    number = excel_format(chart.format, deck.locale)
    axis_form = {"eur": "eur0", "num": "int", "num1": "int"}.get(chart.format, chart.format)
    cd = CategoryChartData(number_format=number)
    # A bar chart draws its first category at the bottom: reverse so the list reads top down.
    flip = (lambda xs: list(reversed(xs))) if chart.type == "bar" else list
    cd.categories = flip(chart.categories)
    for name, vals in chart.series:
        cd.add_series(name, flip([None if v is None else (v / 100 if pct else v) for v in vals]))
    kind = {
        "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "bar": XL_CHART_TYPE.BAR_CLUSTERED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "pie": XL_CHART_TYPE.PIE,
    }[chart.type]
    x, y = MARGIN, CONTENT_TOP + 0.05
    w, h = SLIDE_W - 2 * MARGIN, CONTENT_BOTTOM - CONTENT_TOP
    if chart.type == "pie":
        x, w = MARGIN + 1.5, SLIDE_W - 2 * MARGIN - 3.0
    frame = s.shapes.add_chart(kind, _in(x), _in(y), _in(w), _in(h), cd)
    ch = frame.chart
    ch.font.name = FONT
    ch.font.size = Pt(12)
    ch.font.color.rgb = _rgb(pal.text)
    ch.has_title = False
    n, k = len(chart.categories), len(chart.series)
    colors = pal.series
    plot = ch.plots[0]
    if chart.type == "pie":
        for i, point in enumerate(plot.series[0].points):
            point.format.fill.solid()
            point.format.fill.fore_color.rgb = _rgb(colors[i % len(colors)])
            point.format.line.color.rgb = _rgb(pal.white)
        plot.has_data_labels = True
        dl = plot.data_labels
        dl.show_percentage, dl.show_value, dl.show_category_name = True, False, False
        dl.number_format, dl.number_format_is_linked = "0.0%", False
        dl.position = XL_LABEL_POSITION.OUTSIDE_END
        dl.font.size = Pt(12)
        ch.has_legend = True
        ch.legend.position = XL_LEGEND_POSITION.RIGHT
        ch.legend.include_in_layout = False
        ch.legend.font.size = Pt(13)
        return s
    for i, series in enumerate(plot.series):
        color = _rgb(colors[i % len(colors)])
        if chart.type == "line":
            series.format.line.color.rgb = color
            series.format.line.width = Pt(2.5)
            series.smooth = False
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = color
            series.marker.format.line.color.rgb = color
            series.marker.size = 7
        else:
            series.format.fill.solid()
            series.format.fill.fore_color.rgb = color
            series.invert_if_negative = False
    if chart.type != "line":
        plot.gap_width = 60
        plot.overlap = -10 if k > 1 else 0
    va, ca = ch.value_axis, ch.category_axis
    va.has_major_gridlines = True
    va.major_gridlines.format.line.color.rgb = _rgb(pal.border)
    va.major_gridlines.format.line.width = Pt(0.75)
    va.format.line.fill.background()
    va.tick_labels.number_format = excel_format(axis_form, deck.locale)
    va.tick_labels.number_format_is_linked = False
    va.tick_labels.font.size = Pt(11)
    va.tick_labels.font.color.rgb = _rgb(pal.muted)
    ca.tick_labels.font.size = Pt(11 if n <= 12 else 9)
    ca.tick_labels.font.color.rgb = _rgb(pal.muted)
    ca.format.line.color.rgb = _rgb(pal.border)
    if k == 1 and chart.type != "line" and n <= 12:
        plot.has_data_labels = True
        dl = plot.data_labels
        dl.number_format = excel_format(
            {"eur": "eur0"}.get(chart.format, chart.format), deck.locale
        )
        dl.number_format_is_linked = False
        dl.position = XL_LABEL_POSITION.OUTSIDE_END
        dl.font.size = Pt(11 if n <= 8 else 9)
        dl.font.color.rgb = _rgb(pal.text)
    ch.has_legend = k > 1
    if k > 1:
        ch.legend.position = XL_LEGEND_POSITION.TOP
        ch.legend.include_in_layout = False
        ch.legend.font.size = Pt(12)
    return s


def build(args: dict[str, Any]) -> None:
    """Build the deck and save it under output/.

    Args:
        args: The spec.

    Raises:
        DocError: A spec that does not fit the data (every problem listed).
    """
    locale = check_locale(args.get("locale"))
    pal = palette(args.get("accent"))
    data = Data()
    slides = args.get("slides")
    if not isinstance(slides, list) or not slides:
        raise DocError(
            '"slides" must be a list of slides like {"type": "bullets", "title", "items"}'
        )
    if len(slides) > MAX_SLIDES:
        raise DocError(f"at most {MAX_SLIDES} slides")
    title = subtitle = ""
    filename = "presentation.pptx"
    with data.where("title"):
        title = data.text(args.get("title") or "", locale)
    with data.where("subtitle"):
        subtitle = data.text(args.get("subtitle") or "", locale)
    with data.where("filename"):
        filename = safe_filename(data.text(args.get("filename") or title, locale), "pptx", locale)

    deck = Deck(title, pal, locale)
    for si, spec in enumerate(slides):
        kind = spec.get("type") if isinstance(spec, dict) else None
        label = f"slides[{si}] ({kind or '?'})"
        if kind not in SLIDE_TYPES:
            data.problems.append(f"{label}: type must be one of {', '.join(SLIDE_TYPES)}")
            continue
        with data.where(label):
            heading = data.text(spec.get("title") or "", locale)
            made: list[Any] = []
            if kind == "title":
                title_slide(
                    deck,
                    heading or title,
                    data.text(spec.get("subtitle") or "", locale) or subtitle,
                )
            elif kind == "section":
                section_slide(deck, heading)
            elif kind == "bullets":
                items = spec.get("items")
                if not isinstance(items, list) or not items:
                    raise DocError('"items" must be a non-empty list of texts')
                texts = [data.text(x, locale) for x in items]
                made = [bullets_slide(deck, heading, texts, numbered=bool(spec.get("numbered")))]
            elif kind == "text":
                made = [text_slide(deck, heading, data.text(spec.get("text"), locale))]
            elif kind == "kpis":
                made = [kpis_slide(deck, heading, kpi_items(data, spec.get("items"), locale))]
            elif kind == "table":
                made = table_slides(deck, heading, build_table(data, spec, locale))
            else:
                made = [
                    chart_slide(deck, heading, chart_data(data, spec.get("chart") or {}, locale))
                ]
            notes = data.text(spec.get("notes") or "", locale)
            if notes:
                for s in made or [deck.prs.slides[len(deck.prs.slides) - 1]]:
                    s.notes_slide.notes_text_frame.text = notes
    count = len(deck.prs.slides)
    want = args.get("slideCount")
    if want is not None:
        if isinstance(want, bool) or not isinstance(want, int) or not 1 <= want <= MAX_SLIDES:
            data.problems.append(
                f"slideCount: the number of slides the person asked for, 1 to {MAX_SLIDES}"
            )
        elif count != want:
            split = (
                " (a table over 12 rows continued on more slides)" if count > len(slides) else ""
            )
            data.problems.append(
                f"slideCount: the person asked for {want} slides in all and the deck has {count}"
                f"{split}, the title slide included. "
                + (
                    f"Remove or merge {count - want} so it has exactly {want}: the title slide is "
                    "one of them."
                    if count > want
                    else f"Add {want - count} so it has exactly {want}."
                )
            )
    data.check()
    deck.finish()

    props = deck.prs.core_properties
    props.title = title
    props.subject = subtitle
    props.author = "Evokai"
    props.language = "it-IT" if locale == "it" else "en-GB"
    buf = io.BytesIO()
    deck.prs.save(buf)
    path = write_output(filename, buf.getvalue())
    print(
        f"Wrote {path} ({len(buf.getvalue()) // 1024 + 1} KB): {count} slide(s) from "
        f"{len(slides)} slide specs. {data.placeholders} placeholder(s) resolved."
        + (
            f" Tables over {ROWS_PER_SLIDE} rows were split across slides."
            if count > len(slides)
            else ""
        )
    )


if __name__ == "__main__":
    run(build)
