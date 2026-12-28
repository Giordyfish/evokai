"""Text out of an Excel workbook: sheet by sheet, the cells as a person sees them.

Read with the standard library, row by row, so a large workbook does not fill the memory. A cell
keeps its column (an empty one is an empty field, never skipped), a date is a date and not Excel's
serial number, a percentage has its sign, and a formula shows the value Excel last computed, or
the formula itself when the file holds none. Macros are never read, links never followed.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import cast
from xml.etree import ElementTree as ET  # ruff: ignore[suspicious-xml-etree-import] (the zip's own XML; no entities are resolved)

from evokai.knowledge.extract import Unreadable

MAX_UNPACKED = 100_000_000
"""Bytes a workbook may hold once unpacked: XML packs very well, a real one is often ten times
larger than its file."""
MAX_SHARED = 40_000_000
"""Bytes of the texts the cells share (kept in memory while the sheets are read)."""
MAX_COLUMNS = 200
"""Columns read of a row."""
MAX_SHEETS = 50
"""Sheets read of a workbook."""

_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_STRICT_REL = "{http://purl.oclc.org/ooxml/officeDocument/relationships}id"


@dataclass
class Sheet:
    """A sheet: its name, its first rows as text and how many it has."""

    name: str
    rows: list[list[str]] = field(default_factory=list)
    """The rows read, blank ones left out."""
    total: int = 0
    """The rows that are not blank, read or not."""
    hidden: bool = False


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _stream(z: zipfile.ZipFile, part: str) -> Iterator[tuple[str, ET.Element]]:
    """The start and the end of each element of a part.

    Yields:
        ``("start" | "end", element)``.

    Raises:
        Unreadable: XML that is broken, or that declares a document type.
    """
    parser = ET.XMLPullParser(("start", "end"))  # expat resolves no external entities
    try:
        with z.open(part) as f:
            first = True
            while chunk := f.read(1 << 16):
                if first and b"<!DOCTYPE" in chunk[:4096]:
                    raise Unreadable("the file is damaged")
                first = False
                parser.feed(chunk)
                yield from cast("Iterator[tuple[str, ET.Element]]", parser.read_events())
            parser.close()  # a part cut short is a damaged file
    except (KeyError, ET.ParseError, zipfile.BadZipFile, OSError) as e:
        raise Unreadable("the file is damaged") from e


def _texts(z: zipfile.ZipFile, names: set[str]) -> list[str]:
    """The texts the cells share, in order (without their phonetic readings).

    Returns:
        The texts.

    Raises:
        Unreadable: More text than ``MAX_SHARED``.
    """
    part = "xl/sharedStrings.xml"
    if part not in names:
        return []
    if z.getinfo(part).file_size > MAX_SHARED:
        raise Unreadable("the file is too large once unpacked")
    out: list[str] = []
    for event, el in _stream(z, part):
        if event == "end" and _local(el.tag) == "si":
            out.append(_rich(el))
            el.clear()
    return out


def _rich(el: ET.Element) -> str:
    """A text made of runs, without its phonetic reading.

    Returns:
        The text.
    """
    parts: list[str] = []
    for child in el:
        kind = _local(child.tag)
        if kind == "t":
            parts.append(child.text or "")
        elif kind == "r":
            parts += [t.text or "" for t in child if _local(t.tag) == "t"]
    return "".join(parts)


# Number formats: what a number stands for.

_BUILTIN = {
    **dict.fromkeys((9, 10), "percent"),
    **dict.fromkeys((14, 15, 16, 17), "date"),
    **dict.fromkeys((18, 19, 20, 21, 45, 47), "time"),
    22: "datetime",
    46: "elapsed",
    # Dates of the East Asian versions of Excel.
    **dict.fromkeys((*range(27, 32), 36, *range(50, 59)), "date"),
}
_QUOTED = re.compile(r'"[^"]*"|\\.|_.|\*.|\[(?!h+\]|m+\]|s+\])[^\]]*\]', re.IGNORECASE)


def kind_of(code: str) -> str:
    """What a number format shows.

    Returns:
        ``number``, ``percent``, ``date``, ``time``, ``datetime`` or ``elapsed``.
    """
    bare = _QUOTED.sub("", code.split(";")[0]).lower()
    if re.search(r"\[(h+|m+|s+)\]", bare):
        return "elapsed"
    if "general" in bare:
        return "number"
    day = bool(re.search(r"[yd]", bare)) or ("m" in bare and not re.search(r"[hs]", bare))
    hour = bool(re.search(r"[hs]", bare))
    if day and not re.search(r"[0#?]", re.sub(r"\.0+", "", bare)):
        return "datetime" if hour else "date"
    if hour and not day:
        return "time"
    return "percent" if "%" in bare else "number"


def _formats(z: zipfile.ZipFile, names: set[str]) -> list[str]:
    """What each cell style shows (``kind_of``), by its index.

    Returns:
        The kinds.
    """
    part = "xl/styles.xml"
    if part not in names or z.getinfo(part).file_size > MAX_SHARED:
        return []
    custom: dict[int, str] = {}
    out: list[str] = []
    inside = False
    for event, el in _stream(z, part):
        name = _local(el.tag)
        if name == "cellXfs":
            inside = event == "start"
        elif event == "start" and name == "numFmt":
            custom[_int(el.get("numFmtId"))] = kind_of(el.get("formatCode") or "")
        elif event == "start" and name == "xf" and inside:
            i = _int(el.get("numFmtId"))
            out.append(custom.get(i) or _BUILTIN.get(i, "number"))
    return out


def _int(raw: str | None, default: int = 0) -> int:
    try:
        return int(raw or default)
    except ValueError:
        return default


def _plain(v: float) -> str:
    """A number as a person writes it: no noise of the binary form, no exponent for a code.

    Returns:
        The number.
    """
    if v == int(v) and abs(v) < 1e21:
        return str(int(v))
    return f"{v:.15g}"


def shown(raw: str, kind: str, *, mac: bool = False) -> str:
    """A number of a cell as its format shows it.

    Args:
        raw: The number as stored.
        kind: What its format shows (``kind_of``).
        mac: The workbook counts its days from 1904.

    Returns:
        The number, the percentage, or the date and time (ISO 8601).
    """
    try:
        v = float(raw)
        if v != v or abs(v) == float("inf"):
            return raw
    except ValueError:
        return raw
    if kind == "percent":
        return f"{_plain(float(f'{v * 100:.12g}'))}%"
    if kind == "elapsed":
        s = round(abs(v) * 86_400)
        return f"{'-' if v < 0 else ''}{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"
    if kind == "number" or not 0 <= v < 2_958_466:  # the day after 31/12/9999
        return _plain(v)
    if kind == "time" or (kind == "datetime" and v < 1):
        return str(timedelta(seconds=round(v % 1 * 86_400)))
    # Excel believes 1900 was a leap year: its first 60 days are one off.
    start = datetime(1904, 1, 1) if mac else datetime(1899, 12, 31 if v < 60 else 30)
    at = start + timedelta(seconds=round(v * 86_400))
    if kind == "date" or not (at.hour or at.minute or at.second):
        return f"{at:%Y-%m-%d}"
    return f"{at:%Y-%m-%d %H:%M:%S}" if at.second else f"{at:%Y-%m-%d %H:%M}"


def _column(ref: str | None, after: int) -> int:
    """The column of a cell reference (``C7`` is 2), or the one after the last cell.

    Returns:
        The index.
    """
    n = 0
    for c in ref or "":
        if not "A" <= c <= "Z":
            break
        n = n * 26 + ord(c) - 64
    return n - 1 if n else after


def _cell(el: ET.Element, shared: list[str], formats: list[str], mac: bool) -> str:
    kind = el.get("t") or "n"
    value = formula = None
    for child in el:
        name = _local(child.tag)
        if name == "v":
            value = child.text or ""
        elif name == "f":
            formula = child.text or ""
        elif name == "is":
            return _rich(child)
    if value is None or (value == "" and formula):
        # Written by a program that computes nothing: Excel fills it when the file is opened.
        return f"={formula}" if formula else ""
    if kind == "s":
        i = _int(value, -1)
        return shared[i] if 0 <= i < len(shared) else ""
    if kind == "b":
        return "TRUE" if value.strip() == "1" else "FALSE"
    if kind == "d":
        return value.removesuffix("T00:00:00")
    if kind == "n":
        style = _int(el.get("s"))
        return shown(value, formats[style] if style < len(formats) else "number", mac=mac)
    return value


def _read(
    z: zipfile.ZipFile, part: str, sheet: Sheet, budget: int, ctx: tuple[list[str], list[str], bool]
) -> None:
    """Read a sheet's rows until ``budget`` characters; the others are only counted."""
    shared, formats, mac = ctx
    row: list[str] = []
    filled = False
    used = 0
    parent: ET.Element | None = None
    for event, el in _stream(z, part):
        name = _local(el.tag)
        if event == "start":
            if name == "sheetData":
                parent = el
            elif name == "row":
                row, filled = [], False
            continue
        if name == "c":
            if used < budget:
                col = _column(el.get("r"), len(row))
                text = _cell(el, shared, formats, mac) if col < MAX_COLUMNS else ""
                if text.strip():
                    row += [""] * (col - len(row))
                    del row[col:]
                    row.append(" ".join(text.split()))
                    filled = True
            elif not filled:
                filled = any(_local(x.tag) in {"v", "is", "f"} for x in el)
            el.clear()
        elif name == "row":
            if filled:
                sheet.total += 1
                if used < budget:
                    sheet.rows.append(row)
                    used += sum(len(c) + 3 for c in row)
            if parent is not None:
                parent.clear()


def read(data: bytes, *, budget: int = 1_000_000) -> list[Sheet]:
    """Read a workbook.

    Args:
        data: The file.
        budget: Characters read of each sheet, about; the rows after them are only counted.

    Returns:
        Its sheets, in the workbook's order.

    Raises:
        Unreadable: A damaged file, one with a password, or one too large once unpacked.
    """
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError) as e:
        raise Unreadable("the file is damaged") from e
    with z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise Unreadable("the file is too large once unpacked")
        names = set(z.namelist())
        targets = {}
        for event, el in _stream(z, "xl/_rels/workbook.xml.rels"):
            if event == "start" and _local(el.tag) == "Relationship":
                path = el.get("Target") or ""
                targets[el.get("Id")] = path.lstrip("/") if path.startswith("/") else f"xl/{path}"
        mac = False
        found: list[tuple[Sheet, str]] = []
        for event, el in _stream(z, "xl/workbook.xml"):
            if event != "start":
                continue
            if _local(el.tag) == "workbookPr":
                mac = el.get("date1904") in {"1", "true"}
            elif _local(el.tag) == "sheet":
                part = targets.get(el.get(_REL) or el.get(_STRICT_REL))
                if part in names and "/worksheets/" in str(part):
                    hidden = el.get("state") in {"hidden", "veryHidden"}
                    found.append((Sheet(el.get("name") or "", hidden=hidden), str(part)))
        ctx = (_texts(z, names), _formats(z, names), mac)
        for sheet, part in found[:MAX_SHEETS]:
            _read(z, part, sheet, budget, ctx)
    return [s for s, _ in found[:MAX_SHEETS]]


def _line(row: list[str]) -> str:
    return "| " + " | ".join(c.replace("|", "/") for c in row) + " |"


def text(data: bytes, max_chars: int) -> tuple[str, bool]:
    """A workbook as text for a model: each sheet's name and size, then its rows as a table.

    A small sheet is whole; the large ones share what is left and say how many rows they show.

    Args:
        data: The file.
        max_chars: Characters of the whole text, about.

    Returns:
        The text (empty when no cell holds anything), and whether rows were left out.
    """
    sheets = [s for s in read(data, budget=max_chars) if s.total]
    tables = [[_line(r) for r in s.rows] for s in sheets]
    left, cut = max_chars, False
    rooms: dict[int, int] = {}
    # The smallest first: what a small sheet does not use goes to the larger ones.
    order = sorted(range(len(sheets)), key=lambda i: sum(map(len, tables[i])))
    for n, i in enumerate(order):
        rooms[i] = left // (len(order) - n)
        size = sum(len(x) + 1 for x in tables[i])
        left -= min(size, rooms[i])
    out: list[str] = []
    for i, sheet in enumerate(sheets):
        lines: list[str] = []
        room = rooms[i]
        for x in tables[i]:
            room -= len(x) + 1
            if room < 0:
                break
            lines.append(x)
        columns = max((len(r) for r in sheet.rows), default=0)
        size = f"rows: {sheet.total:,}, columns: {columns}{', hidden' if sheet.hidden else ''}"
        head = f"# Sheet «{sheet.name}» ({size})"
        if len(lines) < sheet.total:
            cut = True
            head += f"\n[Only the first {len(lines):,} rows are shown.]"
        out.append("\n".join([head, *lines]))
    return "\n\n".join(out), cut
