"""Text out of the files the document connectors read.

Plain text, CSV, JSON, HTML, Word, Excel and PowerPoint.

No conversion service and no extra dependency: Office files are zip archives of XML, read with the
standard library. Other binary files (PDF, images) are not read; the agent is told so.
"""

from __future__ import annotations

import html
import io
import re
import zipfile
from collections.abc import Iterator

from evokai.core.inflate import Budget, InflateError, TooLarge

TEXT_TYPES = (
    "text/",
    "application/json",
    "application/xml",
    "application/csv",
    "application/x-yaml",
)
OFFICE = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
}
EXTENSIONS = {".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx"}
MAX_BYTES = 15_000_000
MAX_OPEN = 60_000_000
"""What the parts of an Office file may open to, all together, and the text a workbook may give."""


class Unreadable(ValueError):
    """A file whose text cannot be read here."""


def _no_tags(markup: str, put: str, what: str = r"<[^>]+>") -> str:
    """Tags replaced, in time linear in the text.

    Past the last ``>`` no tag closes: looking for one from every ``<`` there is what would take
    for ever.

    Returns:
        The text.
    """
    end = markup.rfind(">") + 1
    return re.sub(what, put, markup[:end], flags=re.I) + markup[end:]


def _between(markup: str, tag: str) -> Iterator[tuple[str, str]]:
    """Every element of a name that closes: its attributes and what is inside.

    Yields:
        Attributes, content.
    """
    opening, close = re.compile(rf"<{tag}\b([^>]*)>"), f"</{tag}>"
    end = markup.rfind(">") + 1
    at = 0
    while found := opening.search(markup, at, end):
        at = found.end()
        if found.group(1).endswith("/"):
            continue
        stop = markup.find(close, at)
        if stop < 0:
            return
        yield found.group(1), markup[at:stop]
        at = stop + len(close)


def _first(markup: str, tag: str) -> str | None:
    return next((inside for _, inside in _between(markup, tag)), None)


def _xml_text(xml: str, paragraph: str) -> str:
    return html.unescape(_no_tags(xml.replace(f"</{paragraph}>", "\n"), ""))


def _no_scripts(markup: str) -> str:
    """HTML without its scripts and styles; one that never closes is left where it is.

    Returns:
        The rest.
    """
    out, at, open_ended = [], 0, set()
    for found in re.finditer(r"<(script|style)\b", markup, re.I):
        kind = found.group(1).lower()
        if found.start() < at or kind in open_ended:
            continue
        close = re.compile(rf"</{kind}\s{{0,20}}>", re.I).search(markup, found.end())
        if close is None:
            open_ended.add(kind)
            continue
        out += [markup[at : found.start()], " "]
        at = close.end()
    return "".join([*out, markup[at:]])


def html_text(markup: str) -> str:
    """Visible text of HTML (scripts and styles dropped).

    Returns:
        The text.
    """
    markup = _no_scripts(markup)
    markup = _no_tags(markup, "\n", r"<(br|/p|/div|/li|/tr|/h[1-6])\b[^>]*>")
    text = html.unescape(_no_tags(markup, " "))
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text))
    return re.sub(r" *\n *", "\n", text).strip()


def _sheet(xml: str, shared: list[str], room: int) -> str:
    """The cells of a sheet, tab separated.

    Returns:
        The text.

    Raises:
        Unreadable: More text than ``room`` (a few shared strings named by very many cells).
    """
    rows = []
    for _, row in _between(xml, "row"):
        cells = []
        for attrs, body in _between(row, "c"):
            v = _first(body, "v")
            if 't="s"' in attrs and v is not None:
                idx = int(v) if v.isdecimal() and len(v) < 10 else len(shared)
                cells.append(shared[idx] if idx < len(shared) else "")
            else:
                t = _first(body, "t")
                cells.append(html.unescape(t if t is not None else v or ""))
            room -= len(cells[-1]) + 1
            if room < 0:
                raise Unreadable("the file is too large to read")
        rows.append("\t".join(cells))
    return "\n".join(rows)


def office_text(data: bytes, kind: str) -> str:
    """Text of a Word, Excel or PowerPoint file.

    Returns:
        The text, paragraph by paragraph (Excel: cells separated by tabs, sheet by sheet).

    Raises:
        Unreadable: Not a valid file of that kind, or one too large once open.
    """
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, NotImplementedError) as e:
        raise Unreadable("the file is damaged") from e
    budget = Budget(MAX_OPEN)

    def part(name: str) -> str:
        return budget.read(z, name).decode("utf-8", "replace")

    with z:
        names = list(dict.fromkeys(z.namelist()))
        try:
            if kind == "docx":
                return _xml_text(part("word/document.xml"), "w:p").strip()
            if kind == "pptx":
                slides = sorted(
                    (n for n in names if re.match(r"ppt/slides/slide\d{1,9}\.xml$", n)),
                    key=lambda n: int(re.findall(r"\d+", n)[-1]),
                )
                return "\n\n".join(
                    f"[Slide {i}]\n" + _xml_text(part(n), "a:p").strip()
                    for i, n in enumerate(slides, 1)
                )
            shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                xml = part("xl/sharedStrings.xml")
                shared = [html.unescape(_no_tags(si, "")) for _, si in _between(xml, "si")]
            out, room = [], MAX_OPEN
            for n in sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
                text = _sheet(part(n), shared, room)
                room -= len(text)
                out.append(f"[{n.rsplit('/', 1)[-1].removesuffix('.xml')}]\n{text}")
            return "\n\n".join(out)
        except TooLarge as e:
            raise Unreadable("the file is too large to read") from e
        except (InflateError, KeyError) as e:
            raise Unreadable("the file is damaged") from e


def extract_text(name: str, mime: str, data: bytes) -> str:
    """The text of a file.

    Returns:
        The text.

    Raises:
        Unreadable: A type that cannot be read here, or a file too large.
    """
    if len(data) > MAX_BYTES:
        raise Unreadable("the file is too large to read")
    mime = (mime or "").split(";")[0].strip().lower()
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    kind = OFFICE.get(mime) or EXTENSIONS.get(ext)
    if kind:
        return office_text(data, kind)
    if mime == "text/html" or ext in {".html", ".htm"}:
        return html_text(data.decode("utf-8", "replace"))
    if mime.startswith(TEXT_TYPES) or ext in {
        ".txt",
        ".md",
        ".csv",
        ".json",
        ".yaml",
        ".yml",
        ".xml",
        ".log",
    }:
        return data.decode("utf-8", "replace")
    raise Unreadable(f"files of type {mime or ext or 'unknown'} cannot be read as text")
