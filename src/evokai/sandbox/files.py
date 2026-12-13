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

import csv
import html
import io
import re
import time
import zipfile
import zlib
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from evokai.attachments import AttachmentError, clean_name, sniff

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


MAX_PARTS = 2000
"""Parts an Office package may have."""
MAX_UNPACKED = 64 * 1024 * 1024
"""Bytes an Office package's parts may take once unpacked (all together)."""
_HYPERLINK = "/relationships/hyperlink"
_RELATIONSHIP = re.compile(r"<(?:\w+:)?Relationship\b([^>]*)>", re.I)
_ATTR = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_EMBEDDED_BOOK = ("ppt/embeddings/", "word/embeddings/")
_ACTIVE_PARTS = ("embeddings/", "activex/", "externallinks/", "vbaproject", "vbadata", "oleobject")
_ACTIVE_TYPES = ("macroenabled", "vbaproject", "oleobject", "activex", "externallink")
_FIELD = re.compile(r"<w:instrText[^>]*>([^<]*)<|\binstr=\"([^\"]*)\"", re.I)
_REMOTE_FIELD = re.compile(r"\b(INCLUDETEXT|INCLUDEPICTURE|DDE|DDEAUTO|LINK|IMPORT)\b", re.I)
_FORMULA = re.compile(r"<(?:\w+:)?f\b[^>]*>([^<]*)<", re.I)
_REMOTE_FORMULA = re.compile(r"\b(WEBSERVICE|RTD|CALL|REGISTER(?:\.ID)?|EXEC)\s*\(|\|", re.I)
_TAG = re.compile(r"<[^>]*>")
_PDF_ACTIVE = re.compile(
    rb"/(JS|JavaScript|Launch|EmbeddedFiles?|OpenAction|AA|RichMedia|XFA|SubmitForm|ImportData"
    rb"|GoToR|GoToE)(?![A-Za-z0-9])"
)
_PDF_URI = re.compile(rb"/URI\s*\(((?:\\.|[^\\)])*)\)")
_PDF_NAME_ESCAPE = re.compile(rb"#([0-9A-Fa-f]{2})")
_PDF_STREAM = re.compile(rb"stream\r?\n(.*?)endstream", re.S)
_CSV_FORMULA = re.compile(r"^[=+@\t\r]|^-(?!\s*[\d.,]+\s*%?$|$)")


def checked_kind(name: str, data: bytes, policy: FilePolicy) -> str | None:
    """The kind of a file the person would get, when its bytes are what its name says.

    Returns:
        The kind, or None (see :func:`inspect`).
    """
    return inspect(name, data, policy).kind


def inspect(name: str, data: bytes, policy: FilePolicy) -> Checked:
    """Check a file for the person from its bytes, and read its text for the output checks.

    - Its bytes must be the kind its name says, within the size.
    - Nothing in it may act on its own once opened: no macros, embedded objects, ActiveX,
      external links or templates, or fields and formulas that fetch something (Office); no
      scripts, launch or open actions, embedded files or forms (PDF); no cell a spreadsheet would
      run as a formula (CSV). Links to web pages are kept: they are text, checked as links.

    Returns:
        The kind (None when refused, with the reason) and the file's text.
    """
    want = policy.kind(name)
    if want is None:
        return Checked(None, "not an allowed kind of file")
    if not data:
        return Checked(None, "empty")
    if len(data) > policy.max_bytes:
        return Checked(None, "too large")
    if want in _PACKAGE_PART:
        return _office(want, data)
    try:
        found = sniff(name, data)
    except AttachmentError:
        found = None
    if found != want:
        return Checked(None, f"its content is not a valid {want}")
    if want == "pdf":
        return _pdf(data)
    if want == "csv":
        return _csv(data)
    return Checked(want)


def _office(want: str, data: bytes, *, nested: bool = True) -> Checked:
    bad = Checked(None, f"its content is not a valid {want}")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, OSError, ValueError):
        return bad
    names = {i.filename for i in infos}
    if _PACKAGE_PART[want] not in names or "[Content_Types].xml" not in names:
        return bad
    if len(infos) > MAX_PARTS or sum(i.file_size for i in infos) > MAX_UNPACKED:
        return Checked(None, "too large once unpacked")
    active = Checked(
        None, "it holds content that acts on its own (macros, objects or external links)"
    )
    texts: list[str] = []
    try:
        for info in infos:
            low = info.filename.lower()
            if nested and low.startswith(_EMBEDDED_BOOK) and low.endswith(".xlsx"):
                # A chart's data (PowerPoint, Word): a workbook, checked as one.
                inner = _office("xlsx", z.read(info), nested=False)
                if inner.kind is None:
                    return active
                texts.append(inner.text)
                continue
            if any(p in low for p in _ACTIVE_PARTS):
                return active
            if not low.endswith((".xml", ".rels")):
                continue
            xml = z.read(info).decode("utf-8", "replace")
            if low == "[content_types].xml":
                if any(t in xml.lower() for t in _ACTIVE_TYPES):
                    return active
                continue
            if low.endswith(".rels"):
                for m in _RELATIONSHIP.finditer(xml):
                    attrs = {k.lower(): v for k, v in _ATTR.findall(m.group(1))}
                    rel = attrs.get("type", "")
                    if rel.lower().endswith("/attachedtemplate"):
                        return active
                    if attrs.get("targetmode", "").lower() == "external":
                        if not rel.endswith(_HYPERLINK):
                            return active
                        texts.append(html.unescape(attrs.get("target", "")))
                continue
            for m in _FIELD.finditer(xml):
                if _REMOTE_FIELD.search(html.unescape(m.group(1) or m.group(2) or "")):
                    return active
            for m in _FORMULA.finditer(xml):
                if _REMOTE_FORMULA.search(html.unescape(m.group(1))):
                    return active
            texts.append(html.unescape(_TAG.sub(" ", xml)))
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError, EOFError):
        return bad
    return Checked(want, text="\n".join(t for t in texts if t.strip()))


def _pdf(data: bytes) -> Checked:
    # Names may be written with #xx escapes, and objects may sit in compressed streams: read both.
    seen = [data]
    for m in _PDF_STREAM.finditer(data):
        d = zlib.decompressobj()
        try:
            seen.append(d.decompress(m.group(1), MAX_UNPACKED))
        except zlib.error:
            continue
    if any(_PDF_ACTIVE.search(_PDF_NAME_ESCAPE.sub(_unhex, b)) for b in seen):
        return Checked(None, "it holds scripts, actions, forms or embedded files")
    from evokai.knowledge.extract import NoTextLayer, Unreadable
    from evokai.knowledge.extract import _pdf as read_pdf

    try:
        text = read_pdf(data).text()
    except NoTextLayer:
        text = ""  # only pictures: nothing to read
    except Unreadable as e:
        return Checked(None, str(e))
    # Link targets are not in the text layer: add every URI the file holds.
    uris = [u for b in seen for u in _PDF_URI.findall(b)]
    text = "\n".join([text, *(u.decode("latin-1") for u in uris)])
    return Checked("pdf", text=text)


def _unhex(m: re.Match[bytes]) -> bytes:
    return bytes([int(m.group(1), 16)])


def _csv(data: bytes) -> Checked:
    from evokai.knowledge.extract import decode

    text = decode(data)
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error:
        return Checked(None, "its content is not a valid csv")
    for row in rows:
        for cell in row:
            if _CSV_FORMULA.search(cell):
                return Checked(
                    None,
                    "a cell starts with =, +, - or @ and a spreadsheet would run it as a formula: "
                    "write it as text (a negative number is fine)",
                )
    return Checked("csv", text=text)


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
