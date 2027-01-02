"""Files the agent makes for the person: documents the code sandbox saved under ``output/``.

``code_run`` and ``skill_run`` may leave files under ``output/``. When the agent turns it on
(``code.files``), the ones of an allowed type and size become files of the conversation: kept in
Evokai storage with the conversation (deleted with it: time to live, erase, deletion), announced
by a ``file`` event, and downloaded through a short-lived signed link minted for that person.

- **Type.** The name's extension must be allowed (xlsx, docx, pptx, pdf, csv, png by default) and
  the bytes must be that kind: a workbook, document or presentation is an Office Open XML package
  (and holds no macros), a PDF starts as one, a PNG is one, a CSV is plain text with no markup.
  Anything else stays in the sandbox and the model is told so.
- **Size.** Each file is at most ``max_file_mb``, a call delivers at most ``max_files``, and what a
  conversation keeps (attachments and files together) at most ``max_conversation_mb``.
- **Link.** ``/v1/files/<id>?e=<expiry>&s=<signature>``: the signature covers the file, its
  application, its person, its conversation and the expiry (``EVOKAI_FILE_LINK_TTL``, default
  five minutes). The file is served as an attachment, never shown inline, with ``nosniff`` and a
  sandboxing CSP. A person's client asks for a fresh link with its session token
  (``POST /v1/session/files/<id>/link``) when the one in the event has expired.
"""

from __future__ import annotations

import io
import re
import time
import zipfile
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote
from xml.etree import ElementTree as ET  # ruff: ignore[suspicious-xml-etree-import] (a DTD refuses the file first)

from evokai.attachments import AttachmentError, clean_name, sniff
from evokai.core import inflate

MEDIA_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "csv": "text/csv",
    "png": "image/png",
}
"""Every kind of file an agent may give the person, and how it is served."""
KINDS = tuple(MEDIA_TYPES)
MAX_NAME_CHARS = 120
_PACKAGE_PART = {
    "xlsx": "xl/workbook.xml",
    "docx": "word/document.xml",
    "pptx": "ppt/presentation.xml",
}
_NAME = re.compile(r"^[^\x00-\x1f/\\]{1,120}$")


@dataclass(frozen=True)
class FilePolicy:
    """Which files of ``output/`` the person may get from one call."""

    types: frozenset[str]
    max_bytes: int
    max_files: int

    def kind(self, name: str) -> str | None:
        """The kind a name asks for, when it is allowed.

        Returns:
            The kind (the extension), or None.
        """
        if not _NAME.match(name) or name.startswith("."):
            return None
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        return ext if ext in self.types else None

    def wants(self, name: str) -> bool:
        """Whether a file of ``output/`` is one the person may get, by its name.

        The bytes are checked once read (``checked_kind``).

        Returns:
            True for an allowed extension and a plain name.
        """
        return self.kind(name) is not None


def policy_of(files: Any) -> FilePolicy:
    """The policy of an agent's ``code.files`` settings (``evokai.agents.definitions.FilesDef``).

    Returns:
        The policy.
    """
    return FilePolicy(
        types=frozenset(files.types),
        max_bytes=int(files.max_file_mb) * 1024 * 1024,
        max_files=int(files.max_files),
    )


@dataclass(frozen=True)
class Checked:
    """What the bytes of a file for the person turned out to be."""

    kind: str | None
    """The kind (the extension) when the file may be given, else None."""
    reason: str = ""
    """Why not, for the model (when ``kind`` is None)."""
    text: str = ""
    """The text the file shows, links included: what the output checks read before it is given."""
    data: bytes | None = None
    """The bytes to give when they differ from the file's (a PNG without its text chunks)."""
    inert: str = ""
    """Text nobody can follow as a link (document properties, a picture's notes): read for
    secrets and personal data, not for links."""


MAX_UNPACKED = 16 * 1024 * 1024
"""Bytes a file may take once unpacked (an Office package's parts, embedded workbooks included)."""
MAX_PARTS = 2000
"""Parts an Office package may have."""
MAX_TEXT_CHARS = 4_000_000
"""Text a file may hold for the output checks to read; a file with more is not given."""
MAX_PART = 4 * 1024 * 1024
"""Bytes one XML part of an Office package may take unpacked (the XML reader holds it whole)."""
MAX_PDF_OBJECTS = 200_000
"""Objects of a PDF the active content check walks."""
MAX_PDF_PAGES = 300
"""Pages a PDF for the person may have."""

_LARGE = "too large once unpacked"
_METHODS = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
"""How Office compresses a part. The others are opened whole whatever size is asked."""
_ACTIVE = "it holds content that acts on its own (macros, objects, external links or actions)"
_LINK_SCHEMES = ("http://", "https://", "mailto:")
_ROOT = {"xlsx": "xl", "docx": "word", "pptx": "ppt"}
# What a package may hold, by kind: every other part (macros, ActiveX, OLE objects, external
# links, data connections and web queries, add-ins, custom UI) refuses the file.
_PART_FILES = {
    "xl": r"workbook|styles|sharedstrings|calcchain",
    "word": r"document|styles|styleswitheffects|settings|websettings|fonttable|numbering"
    r"|footnotes|endnotes|comments|people|header\d+|footer\d+",
    "ppt": r"presentation|presprops|viewprops|tablestyles|commentauthors",
}
_PART_DIRS = {
    "xl": r"theme|worksheets|charts|drawings|tables|media|printersettings|embeddings",
    "word": r"theme|media|charts|embeddings",
    "ppt": r"slides|slidelayouts|slidemasters|notesslides|notesmasters|handoutmasters|theme"
    r"|media|charts|embeddings|printersettings",
}
_COMMON_PARTS = re.compile(
    r"^(\[content_types\]\.xml|_rels/\.rels|docprops/(app|core|custom)\.xml"
    r"|docprops/thumbnail\.(jpe?g|png)|customxml/(item|itemprops)\d+\.xml"
    r"|customxml/_rels/item\d+\.xml\.rels)$"
)
_MEDIA = (".png", ".jpg", ".jpeg", ".gif")
_FIELD_WORDS = {"PAGE", "NUMPAGES", "SECTIONPAGES", "\\*", "MERGEFORMAT", "ARABIC", "ROMAN"}
"""Words a Word field may hold: page numbers only (a split field is checked piece by piece)."""
_FUNCTIONS = set(
    "SUM SUMIF SUMIFS SUBTOTAL AVERAGE AVERAGEIF AVERAGEIFS MIN MAX MINIFS MAXIFS COUNT COUNTA "
    "COUNTBLANK COUNTIF COUNTIFS MEDIAN PRODUCT ROUND ROUNDUP ROUNDDOWN INT MOD ABS SIGN IF IFS "
    "IFERROR IFNA AND OR NOT ISBLANK ISNUMBER ISERROR TEXT CONCAT CONCATENATE LEFT RIGHT MID LEN "
    "UPPER LOWER TRIM DATE YEAR MONTH DAY EDATE EOMONTH TODAY INDEX MATCH VLOOKUP HLOOKUP XLOOKUP "
    "RANK PERCENTILE QUARTILE STDEV VAR LARGE SMALL".split()
)
"""Spreadsheet functions a formula may call: none fetches, links or runs anything."""
_FUNCTION = re.compile(r"([A-Z][A-Z0-9._]*)\s*\(")
_RUN_TAGS = {"t", "delText"}
"""Text of a run: joined with the paragraph's other runs (a value split across runs is whole)."""
_BREAK_TAGS = {"p", "si", "row", "c", "tr", "tc", "br", "tab"}
_TEXT_ATTRS = {"descr", "title", "tooltip", "name", "display"}
_FORMULA_TAGS = {"f", "definedName", "formula", "formula1", "formula2"}
_PROPERTY_PARTS = ("docprops/", "customxml/")
"""Parts whose every attribute is read too (document properties, custom XML data)."""
_IMAGE_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")
_PRINTABLE = re.compile(rb"[\x20-\x7e]{8,}")
_PPT_ACTIONS = ("ppaction://hlinksldjump", "ppaction://hlinkshowjump")
_PDF_ACTIVE = {
    "/JS",
    "/JavaScript",
    "/Launch",
    "/EmbeddedFile",
    "/EmbeddedFiles",
    "/OpenAction",
    "/AA",
    "/RichMedia",
    "/XFA",
    "/AcroForm",
    "/SubmitForm",
    "/ImportData",
    "/GoToR",
    "/GoToE",
    "/Rendition",
    "/Movie",
    "/Sound",
    "/EF",
    "/RF",
    "/FS",
    "/3DD",
}
"""PDF names that make a document act on its own (keys, or an action's ``/S``)."""
_CSV_SPLIT = re.compile(r"[,;\t|]")
_CSV_FORMULA = re.compile(r"^[=+@\t\r]|^-(?!\s*[\d.,]+\s*%?$|$)")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PDF_ACTIVE_TYPES = {
    "/FileAttachment",
    "/RichMedia",
    "/3D",
    "/Screen",
    "/Movie",
    "/Sound",
    "/EmbeddedFile",
    "/Filespec",
}
"""``/Type`` and ``/Subtype`` values of PDF objects that act or carry files."""
_PNG_KEEP = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"pHYs"}
"""PNG chunks given: the picture, nothing else (text, profiles and private chunks go)."""


def checked_kind(name: str, data: bytes, policy: FilePolicy) -> str | None:
    """The kind of a file the person would get, when its bytes are what its name says.

    Returns:
        The kind, or None (see :func:`inspect`).
    """
    return inspect(name, data, policy).kind


def inspect(name: str, data: bytes, policy: FilePolicy) -> Checked:
    """Check a file for the person from its bytes, and read its text for the output checks.

    - Its bytes must be the kind its name says, within the size (unpacked too).
    - Nothing in it may act on its own once opened. Office: only the parts a plain workbook,
      document or presentation has (no macros, objects, ActiveX, external data, connections or
      add-ins), links only to web pages and e-mail, Word fields for page numbers only, formulas
      with ordinary functions only (nothing that fetches, links or runs), no DTD. PDF: not
      encrypted, no scripts, actions other than links and jumps, forms or embedded files. CSV: no
      cell a spreadsheet would run as a formula, with any separator. PNG: only the chunks that
      draw the picture are kept.

    Returns:
        The kind (None when refused, with the reason), the file's text and, for a PNG, the bytes
        to give.
    """
    want = policy.kind(name)
    if want is None:
        return Checked(None, "not an allowed kind of file")
    if not data:
        return Checked(None, "empty")
    if len(data) > policy.max_bytes:
        return Checked(None, "too large")
    if want in _PACKAGE_PART:
        try:
            checked = _office(want, data, inflate.Budget(MAX_UNPACKED))
        except _Refused as e:
            return Checked(None, str(e))
        if checked.data is not None and len(checked.data) > policy.max_bytes:
            return Checked(None, "too large")  # repacked without its pictures' text, it grew
    else:
        try:
            found = sniff(name, data)
        except AttachmentError:
            found = None
        if found != want:
            return Checked(None, f"its content is not a valid {want}")
        if want == "pdf":
            checked = _pdf(data)
        elif want == "csv":
            checked = _csv(data)
        else:
            checked = _png(data)
    if checked.kind is not None and len(checked.text) + len(checked.inert) > MAX_TEXT_CHARS:
        return Checked(None, "too much text to check")
    return checked


class _Refused(ValueError):
    """A file that may not be given (the message says why, for the model)."""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _allowed_part(root: str, low: str, want: str) -> bool:
    if _COMMON_PARTS.match(low):
        return True
    m = re.match(rf"^{root}/(?:({_PART_DIRS[root]})/)?(?:_rels/)?([^/]+)$", low)
    if m is None:
        return False
    folder, base = m.group(1), m.group(2)
    if base.endswith(".rels"):
        return True
    if folder is None:
        return re.fullmatch(rf"({_PART_FILES[root]})\.xml", base) is not None
    if folder == "media":
        return base.endswith(_MEDIA)
    if folder == "printersettings":
        return re.fullmatch(r"printersettings\d+\.bin", base) is not None
    if folder == "embeddings":
        return want != "xlsx" and base.endswith(".xlsx")  # a chart's own data
    return base.endswith(".xml")


def _office(want: str, data: bytes, budget: inflate.Budget) -> Checked:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, OSError, ValueError) as e:
        raise _Refused(f"its content is not a valid {want}") from e
    names = {i.filename for i in infos}
    if _PACKAGE_PART[want] not in names or "[Content_Types].xml" not in names:
        raise _Refused(f"its content is not a valid {want}")
    if len(infos) > MAX_PARTS:
        raise _Refused("too many parts")
    root = _ROOT[want]
    texts: list[str] = []
    inert: list[str] = []
    changed: dict[str, bytes] = {}
    for info in infos:
        low = info.filename.lower()
        if info.is_dir():
            continue
        if not _allowed_part(root, low, want):
            raise _Refused(_ACTIVE)
        if info.compress_type not in _METHODS:
            raise _Refused(f"its content is not a valid {want}")
        if info.file_size > budget.left:
            raise _Refused(_LARGE)
        if low.endswith(".xlsx"):
            inner = _office("xlsx", _read_part(z, info, budget), budget)
            texts.append(inner.text)
            inert.append(inner.inert)
            if inner.data is not None:
                changed[info.filename] = inner.data
        elif low.endswith((".xml", ".rels")):
            if info.file_size > MAX_PART:
                raise _Refused("a part is too large to check")
            text = _xml_part(low, _read_part(z, info, budget, MAX_PART))
            (inert if low.startswith(_PROPERTY_PARTS) else texts).append(text)
        else:
            # Pictures and printer settings: a picture must be one; any readable text in either
            # is read by the output checks too.
            raw = _read_part(z, info, budget)
            if low.endswith(_MEDIA) and not raw.startswith(_IMAGE_SIGNATURES):
                raise _Refused(f"its content is not a valid {want}")
            if raw.startswith(_PNG_SIGNATURE):
                # A picture keeps only the chunks that draw it, as a PNG given on its own.
                png = _png(raw)
                if png.kind is None or png.data is None:
                    raise _Refused(f"its content is not a valid {want}")
                if png.data != raw:
                    changed[info.filename] = raw = png.data
            inert.append(_binary_text(raw))
    return Checked(
        want,
        text="\n".join(t for t in texts if t.strip()),
        inert="\n".join(t for t in inert if t.strip()),
        data=_repacked(z, infos, changed) if changed else None,
    )


def _repacked(z: zipfile.ZipFile, infos: list[zipfile.ZipInfo], changed: dict[str, bytes]) -> bytes:
    """The package again, its parts in the same order and compression, some with new bytes.

    Returns:
        The bytes to give.
    """
    out = io.BytesIO()
    budget = inflate.Budget(MAX_UNPACKED)
    with zipfile.ZipFile(out, "w", compresslevel=9) as new:
        for info in infos:
            data = changed.get(info.filename)
            # A fresh entry: only the name, date, method and attributes of the old one (its extra
            # fields, ZIP64 sizes among them, describe the old bytes).
            fresh = zipfile.ZipInfo(info.filename, info.date_time)
            fresh.compress_type = info.compress_type
            fresh.external_attr = info.external_attr
            new.writestr(fresh, data if data is not None else _read_part(z, info, budget))
    return out.getvalue()


def _binary_text(raw: bytes) -> str:
    wide = raw.decode("utf-16-le", "ignore") if len(raw) % 2 == 0 else ""
    runs = [m.decode("ascii") for m in _PRINTABLE.findall(raw)]
    runs += re.findall(r"[\x20-\x7e]{8,}", wide)
    return "\n".join(runs)


def _read_part(
    z: zipfile.ZipFile, info: zipfile.ZipInfo, budget: inflate.Budget, most: int | None = None
) -> bytes:
    # The size it declares is the word of the program that made it: what comes out is counted.
    budget.each = budget.left if most is None else most
    try:
        return budget.read(z, info)
    except inflate.TooLarge as e:
        raise _Refused(_LARGE) from e
    except (inflate.InflateError, KeyError) as e:
        raise _Refused("its content is damaged") from e


def _xml_part(low: str, raw: bytes) -> str:
    """Check one XML part and return its text (paragraphs joined, link targets on their own).

    Returns:
        The text.

    Raises:
        _Refused: Something in it acts on its own, or it is damaged.
    """
    if not raw.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
        raise _Refused("its content is damaged")  # Office writes UTF-8 only
    if b"<!doctype" in raw[:4096].lower() or b"<!entity" in raw.lower():
        raise _Refused(_ACTIVE)  # Office never declares a DTD
    try:
        root = ET.fromstring(raw)  # ruff: ignore[suspicious-xml-element-tree-usage] (no DTD: refused above)
    except ET.ParseError as e:
        raise _Refused("its content is damaged") from e
    if low == "[content_types].xml":
        for el in root.iter():
            ct = (el.get("ContentType") or "").lower()
            if any(t in ct for t in ("macroenabled", "vbaproject", "oleobject", "activex")):
                raise _Refused(_ACTIVE)
        return ""
    if low.endswith(".rels"):
        return _relationships(root)
    every_attribute = low.startswith(_PROPERTY_PARTS)
    out: list[str] = []
    for el in root.iter():
        tag = _local(el.tag) if isinstance(el.tag, str) else ""
        action = el.get("action")
        if action and not action.startswith(_PPT_ACTIONS):
            raise _Refused(_ACTIVE)
        instr = el.text if tag == "instrText" else el.get(f"{{{_W}}}instr")
        if instr is not None and not set(instr.upper().split()) <= _FIELD_WORDS:
            raise _Refused(_ACTIVE)
        if tag in _FORMULA_TAGS and el.text:
            _formula(el.text)
        if tag in _BREAK_TAGS:
            out.append("\n")
        if el.text and el.text.strip():
            out.append(el.text if tag in _RUN_TAGS else f"\n{el.text}\n")
        out.extend(
            f"\n{v}\n"
            for k, v in el.attrib.items()
            if v and (every_attribute or _local(k) in _TEXT_ATTRS)
        )
    return "".join(out)


_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _formula(text: str) -> None:
    f = text.upper()
    if "[" in f or "|" in f:
        raise _Refused(_ACTIVE)  # another workbook, or a DDE call
    for name in _FUNCTION.findall(f):
        if name.removeprefix("_XLFN.").removeprefix("_XLWS.") not in _FUNCTIONS:
            raise _Refused(f"{_ACTIVE}: the formula function {name} is not allowed")


def _relationships(root: ET.Element) -> str:
    links: list[str] = []
    for el in root.iter():
        if _local(el.tag) != "Relationship":
            continue
        kind = (el.get("Type") or "").lower()
        if kind.endswith(("/attachedtemplate", "/oleobject", "/externallinkpath", "/frame")):
            raise _Refused(_ACTIVE)
        if (el.get("TargetMode") or "").strip().lower() == "external":
            target = (el.get("Target") or "").strip()
            if not kind.endswith("/hyperlink") or not target.lower().startswith(_LINK_SCHEMES):
                raise _Refused(_ACTIVE)
            links.append(target)
    return "".join(f"\n{u}\n" for u in links)


_PDF_LIMITS: dict[str, Any] = {
    "maximum_declared_stream_length": MAX_UNPACKED,
    "zlib_maximum_output_length": MAX_UNPACKED,
    "lzw_maximum_output_length": MAX_UNPACKED,
    "run_length_maximum_output_length": MAX_UNPACKED,
    "array_based_stream_maximum_output_length": MAX_UNPACKED,
    "brotli_maximum_output_length": MAX_UNPACKED,
    "jbig2_maximum_output_length": MAX_UNPACKED,
    "image_maximum_buffer_size": MAX_UNPACKED,
    "embedded_files_maximum_output_length": MAX_UNPACKED,
    "stream_decoding_work_maximum_length": 4 * MAX_UNPACKED,
    "xfa_decoding_work_maximum_length": 4 * MAX_UNPACKED,
}
"""pypdf's bounds while one file is checked: what a stream may unpack to is the check's own
``MAX_UNPACKED``, not the library's process-wide 75 MB. Set for the call only (a context
variable), so other readers in the process keep theirs."""


def _pdf(data: bytes) -> Checked:
    from pypdf import apply_configuration

    with apply_configuration(**_PDF_LIMITS):
        return _pdf_checked(data)


def _pdf_checked(data: bytes) -> Checked:
    from pypdf import PdfReader
    from pypdf.errors import LimitReachedError, PdfReadError
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return Checked(None, "it is encrypted")
        # Every object a viewer can reach from the trailer, decoded by the PDF reader (names
        # written with #xx, object streams of any filter): no active key, actions only links.
        links: list[str] = []
        seen: set[tuple[int, int]] = set()
        todo: list[Any] = [reader.trailer]
        walked = 0
        while todo:
            obj = todo.pop()
            if isinstance(obj, IndirectObject):
                ref = (obj.idnum, obj.generation)
                if ref in seen:
                    continue
                seen.add(ref)
                obj = obj.get_object()
            walked += 1
            if walked > MAX_PDF_OBJECTS:
                return Checked(None, "too many objects to check")
            if isinstance(obj, DictionaryObject):
                for k, v in obj.items():
                    if str(k) not in _PDF_ACTIVE:
                        continue
                    target = v.get_object() if isinstance(v, IndirectObject) else v
                    if str(k) == "/OpenAction" and isinstance(target, ArrayObject):
                        continue  # a page to open at, not an action
                    return Checked(None, _ACTIVE)
                # Actions: what a link annotation or an outline item does (/A, /Next), or a
                # dictionary that says it is one. Only links to web pages and e-mail, and jumps.
                acts = [obj] if str(obj.get("/Type", "")) == "/Action" else []
                if str(obj.get("/Type", "")) != "/StructElem":  # its /A: layout attributes
                    acts += [obj[k] for k in ("/A", "/Next") if k in obj]
                while acts:
                    act = acts.pop()
                    act = act.get_object() if isinstance(act, IndirectObject) else act
                    if isinstance(act, ArrayObject):
                        acts.extend(act)  # /Next may be a list of actions
                        continue
                    if not isinstance(act, DictionaryObject):
                        continue
                    kind = str(act.get("/S", ""))
                    if kind and kind not in ("/URI", "/GoTo", "/Named"):
                        return Checked(None, _ACTIVE)
                    if kind == "/URI":
                        uri = act.get("/URI")
                        uri = uri.get_object() if isinstance(uri, IndirectObject) else uri
                        target = (
                            uri.decode("latin-1") if isinstance(uri, bytes) else str(uri or "")
                        ).strip()
                        if not target.lower().startswith(_LINK_SCHEMES):
                            return Checked(None, _ACTIVE)
                        links.append(target)
                if {str(obj.get("/Type", "")), str(obj.get("/Subtype", ""))} & _PDF_ACTIVE_TYPES:
                    return Checked(None, _ACTIVE)
                todo.extend(v for k, v in obj.items() if k != "/Parent")
            elif isinstance(obj, ArrayObject):
                todo.extend(obj)
        # The text, within bounds: pages, the content the pages draw, the characters.
        pages = reader.pages
        if len(pages) > MAX_PDF_PAGES:
            return Checked(None, f"more than {MAX_PDF_PAGES} pages")
        drawn = 0
        parts: list[str] = []
        chars = 0
        for page in pages:
            contents = page.get_contents()
            drawn += len(contents.get_data()) if contents is not None else 0
            if drawn > MAX_UNPACKED:
                return Checked(None, _LARGE)
            text = page.extract_text() or ""
            chars += len(text)
            if chars > MAX_TEXT_CHARS:
                return Checked(None, "too much text to check")
            parts.append(text)
    except LimitReachedError:
        return Checked(None, _LARGE)
    except (PdfReadError, ValueError, KeyError, TypeError, RecursionError) as e:
        return Checked(None, f"its content is not a valid pdf ({type(e).__name__})")
    return Checked("pdf", text="\n".join([*parts, *links]))


def _csv(data: bytes) -> Checked:
    from evokai.knowledge.extract import decode

    text = decode(data)
    if text.lstrip().lower().startswith("sep="):
        return Checked(None, "a sep= line: write the CSV without it")
    # A spreadsheet may split on any of these (its own list separator): check every piece.
    for line in text.splitlines():
        for piece in _CSV_SPLIT.split(line):
            if _CSV_FORMULA.search(piece.strip().lstrip("\"'")):
                return Checked(
                    None,
                    "a cell starts with =, +, - or @ and a spreadsheet would run it as a formula: "
                    "write it as text (a negative number is fine)",
                )
    return Checked("csv", text=text)


def _png(data: bytes) -> Checked:
    """A PNG with only the chunks that draw it (text, profiles and private chunks go).

    Returns:
        The check, with the bytes to give.
    """
    out = bytearray(_PNG_SIGNATURE)
    i = len(_PNG_SIGNATURE)
    while i + 8 <= len(data):
        size = int.from_bytes(data[i : i + 4], "big")
        kind = data[i + 4 : i + 8]
        end = i + 12 + size
        if end > len(data):
            return Checked(None, "its content is not a valid png")
        if kind in _PNG_KEEP:
            out += data[i:end]
        i = end
        if kind == b"IEND":
            break
    return Checked("png", data=bytes(out))


def display_name(name: str) -> str:
    """The name a file is kept and downloaded under (no folders, no control characters).

    Returns:
        The name.
    """
    base = clean_name(name)
    if len(base) <= MAX_NAME_CHARS:
        return base
    stem, _, ext = base.rpartition(".")
    return f"{stem[: MAX_NAME_CHARS - len(ext) - 1]}.{ext}"


def disposition(name: str) -> str:
    """A ``Content-Disposition`` that downloads the file under its name (RFC 6266, RFC 5987).

    Returns:
        The header value.
    """
    ascii_name = re.sub(r"[^A-Za-z0-9._ -]", "_", name) or "file"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


def _message(file_id: str, application_id: str, subject: str, session_id: str, e: int) -> str:
    return f"conversation-file:{file_id}:{application_id}:{subject}:{session_id}:{e}"


def sign(keyring: Any, row: Any, ttl: int) -> tuple[str, int]:
    """A signed path to a file, for its own person.

    Args:
        keyring: The service's keyring.
        row: The stored file (``evokai_attachments``, origin ``agent``).
        ttl: Seconds the link works.

    Returns:
        (path under the API's base, expiry in epoch seconds).
    """
    expires = int(time.time()) + int(ttl)
    msg = _message(row.id, row.application_id, row.subject, row.session_id, expires)
    sig = keyring.mac(msg)[:48]
    return f"/v1/files/{row.id}?e={expires}&s={sig}", expires


def verify(keyring: Any, row: Any, expires: int, sig: str) -> bool:
    """Whether a link was minted for this file's person and is still alive.

    Returns:
        True when valid.
    """
    if expires < time.time():
        return False
    msg = _message(row.id, row.application_id, row.subject, row.session_id, expires)
    return keyring.mac_matches(msg, sig, 48)


def view(row: Any, path: str, expires: int, public_url: str | None) -> dict[str, Any]:
    """A file as a ``file`` event and the link answer carry it.

    Returns:
        id, name, mediaType, size, path, url (absolute when the service knows its address),
        expiresAt.
    """
    base = (public_url or "").rstrip("/")
    return {
        "id": row.id,
        "name": row.name,
        "mediaType": row.media_type,
        "size": row.size,
        "path": path,
        "url": f"{base}{path}" if base else None,
        "expiresAt": expires,
    }
