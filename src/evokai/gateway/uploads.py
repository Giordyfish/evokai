"""The files inside the requests of the chat apps: found, and written back changed.

The sites publish no format, so a file is known by how it travels, whatever the address:

- a part of a form with a file's name (claude.ai, Le Chat, Microsoft 365 Copilot);
- a text in base64 inside JSON, with its name beside it or the first bytes of a file (Grok,
  Copilot, a picture in a message);
- the body itself, where an app sends a file alone (Gemini, the storage of ChatGPT).

The last ones do not say the name: the app said it, with the size, in the request before
(:func:`announced`).
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import re
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, unquote

from evokai.gateway.proxy.adapters.base import Request
from evokai.guard import documents

STORAGE = "oaiusercontent.com"
"""Where ChatGPT's page puts a file, and takes those the AI made."""
_MAGIC = {
    b"%PDF-": "pdf",
    b"PK\x03\x04": "zip",
    b"\xd0\xcf\x11\xe0": "doc",
    b"\x89PNG": "png",
    b"\xff\xd8\xff": "jpg",
    b"GIF8": "gif",
    b"BM": "bmp",
    b"II*\x00": "tif",
    b"MM\x00*": "tif",
    b"{\\rtf": "rtf",
}
IMAGES = frozenset("png jpg jpeg gif bmp tif tiff webp heic heif avif svg".split())
_NAMES = ("file_name", "filename", "fileName", "FileName", "name", "title")
_TYPES = ("mime_type", "mimeType", "fileMimeType", "media_type", "contentType", "content_type")
_SIZES = ("file_size", "fileSize", "size", "size_bytes")
_SIZE_HEADER = "x-goog-upload-header-content-length"
_ROOM = 60_000
"""Bytes a changed document may be longer by; an archive's comment holds as many."""
_SMALL = 64
"""Bytes: a shorter text in base64 is a key or an id."""
_BASE64 = re.compile(r"[A-Za-z0-9+/_-]+={0,2}")
_DATA_URL = re.compile(r"(data:[^,]{0,200};base64,)(.*)", re.DOTALL)
_HEAD_NAME = re.compile(r"""(?i)\bfilename\*?=(?:"((?:[^"\\]|\\.)*)"|([^;\r\n]+))""")
_KINDS = {
    "application/pdf": "pdf",
    "text/plain": "txt",
    "text/csv": "csv",
    "text/markdown": "md",
    "text/html": "html",
    "application/json": "json",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.oasis.opendocument.text": "odt",
    "application/vnd.oasis.opendocument.spreadsheet": "ods",
    "application/vnd.oasis.opendocument.presentation": "odp",
    "application/epub+zip": "epub",
}


@dataclass
class File:
    """A file in a request."""

    name: str
    """Its name; empty when nobody said it."""
    data: bytes
    whole: bool = True
    """False for a piece of a file that is sent in several requests."""
    kind: str = ""
    """What it is, as the end of a name."""

    def __post_init__(self) -> None:
        """Tell the kind: from the first bytes, else from the name."""
        said = documents.extension(self.name)
        found = next((k for head, k in _MAGIC.items() if self.data.startswith(head)), "")
        if self.data[:4] == b"RIFF" and self.data[8:12] == b"WEBP":
            found = "webp"
        if self.data[4:12] in {b"ftypheic", b"ftypmif1", b"ftypavif"}:
            found = "heic"
        if found == "zip" and (said in documents.ARCHIVES or not said):
            found = said
        if found == "doc" and said:
            found = said
        self.kind = found or self.kind or said

    @property
    def image(self) -> bool:
        """Whether it is a picture.

        Returns:
            True for them.
        """
        return self.kind in IMAGES

    @property
    def called(self) -> str:
        """A name :func:`evokai.guard.documents.rewrite` can tell the kind from.

        Returns:
            It.
        """
        return f"file.{self.kind}" if self.kind else "file"


@dataclass
class Upload:
    """The files of a request."""

    files: list[File]
    write: Callable[[list[File]], bytes]
    """The request's body with other files in their place."""
    only: bool = True
    """Whether the request holds nothing else a person writes."""
    size: int = 0
    """How long the file must be, when the site was told (``Announced.promised``)."""


@dataclass
class Announced:
    """The names of the files an app is about to send, by their size."""

    names: dict[int, str] = field(default_factory=dict)
    promised: dict[int, int] = field(default_factory=dict)
    """The size told to a site that wants to know it before, by the real one."""

    def note(self, req: Request) -> dict[str, str]:
        """Remember what a request says of the file that comes next.

        Gemini is told the size before the file is here to be read: it is told a larger one, and
        the file that goes is made as long (:func:`padded`).

        Returns:
            The headers the request goes with instead of its own.
        """
        found = announced(req)
        if found is None:
            return {}
        size, name = found
        self.names[size] = name
        for held in (self.names, self.promised):
            while len(held) > _SMALL:
                del held[next(iter(held))]
        kind = documents.extension(name)
        if not req.header(_SIZE_HEADER) or not (room := _room(kind, size)):
            self.promised.pop(size, None)
            return {}
        self.promised[size] = size + room
        return {_SIZE_HEADER: str(size + room)}


def announced(req: Request) -> tuple[int, str] | None:
    """The size and the name of a file that the next request sends.

    Args:
        req: Any request of a chat app.

    Returns:
        Them, or None.
    """
    command = req.header("x-goog-upload-command").lower()
    if (size := req.header(_SIZE_HEADER)).isdigit() and "upload" not in command:
        said = dict(parse_qsl(req.body.decode("utf-8", "replace")))
        name = said.get("File name") or req.body.decode("utf-8", "replace").partition(": ")[2]
        return int(size), name.strip()[:200]
    if len(req.body) > 20_000 or not req.body.lstrip().startswith(b"{"):
        return None
    try:
        body = json.loads(req.body)
    except ValueError:
        return None
    name = next((body[k] for k in _NAMES if isinstance(body.get(k), str)), None)
    long = next((body[k] for k in _SIZES if type(body.get(k)) is int), None)
    return (long, name[:200]) if name and long else None


def _room(kind: str, size: int) -> int:
    if kind == "pdf" or kind in documents.ARCHIVES:
        return _ROOM
    # The spaces at the end of a text are read by the AI: only as many as its values may need.
    return 500 + 2 * (size // 4) if kind in documents.TEXTS else 0


def padded(data: bytes, size: int) -> bytes:
    """A document made as long as a site was told, with what no program shows.

    Args:
        data: The document.
        size: How long.

    Returns:
        It.

    Raises:
        ValueError: It is longer already.
    """
    missing = size - len(data)
    if missing < 0:
        raise ValueError("longer than it was said")
    if data[:4] == b"PK\x03\x04" and missing:
        out = io.BytesIO(data)
        with zipfile.ZipFile(out, "a") as z:
            z.comment = b" " * (missing + len(z.comment))
        data = out.getvalue()
        if len(data) != size:
            raise ValueError("an archive that cannot be made longer")
        return data
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data + (b" \x00" if data[:1] == b"\xff" else b"\x00 ") * (missing // 2)
    return data + b" " * missing


def find(req: Request, told: Announced | None = None) -> Upload | None:
    """The files of a request.

    Args:
        req: The request.
        told: What the requests before said of it.

    Returns:
        Them, or None when it holds none.
    """
    kind = req.header("content-type").lower()
    if not req.body:
        return None
    if kind.startswith("multipart/"):
        return _form(req.body, req.header("content-type"))
    if _alone(req, kind):
        return _body(req, kind, told or Announced())
    if "json" in kind or req.body[:1] in b"{[":
        return _json(req.body)
    return None


def _alone(req: Request, kind: str) -> bool:
    if "upload" in req.header("x-goog-upload-command").lower():
        return True
    if req.host == STORAGE or req.host.endswith("." + STORAGE):
        return req.method in ("PUT", "POST", "PATCH")
    if any(w in kind for w in ("json", "proto", "grpc", "x-www-form-urlencoded", "text/plain")):
        return False
    return kind.partition(";")[0] in _KINDS or req.body.startswith(tuple(_MAGIC))


def _body(req: Request, kind: str, told: Announced) -> Upload:
    command = req.header("x-goog-upload-command").lower()
    parts = dict(parse_qsl(req.query))
    piece = (
        (bool(command) and "finalize" not in command)
        or req.header("x-goog-upload-offset") not in ("", "0")
        or bool(req.header("content-range"))
        or parts.get("comp", "") in ("block", "appendblock")
    )
    offset = req.header("x-goog-upload-offset")
    before = int(offset) if offset.isdigit() else 0
    total = before + len(req.body)
    name = _said(req.header("content-disposition")) or told.names.get(total, "")
    promised = told.promised.get(total, 0) if "finalize" in command else 0
    file = File(name, req.body, not piece, _KINDS.get(kind.partition(";")[0].strip(), ""))
    return Upload([file], lambda new: new[0].data, size=max(0, promised - before))


def _said(head: str) -> str:
    m = _HEAD_NAME.search(head)
    if m is None:
        return ""
    name = m[1] if m[1] is not None else m[2].strip()
    if name.lower().startswith("utf-8''"):
        name = unquote(name[7:])
    return name.replace('\\"', '"').rpartition("/")[2]


def _form(body: bytes, kind: str) -> Upload | None:
    m = re.search(r'(?i)boundary="?([^";]+)"?', kind)
    if m is None:
        return None
    mark = b"--" + m[1].strip().encode("latin-1", "replace")
    pieces = body.split(mark)
    at: list[tuple[int, bytes, bytes]] = []
    files: list[File] = []
    others = False
    for i, piece in enumerate(pieces[1:], 1):
        if piece.startswith(b"--"):
            break
        head, sep, content = piece.partition(b"\r\n\r\n")
        said = head.decode("utf-8", "replace")
        if not sep or _HEAD_NAME.search(said) is None:
            others = others or len(content.split()) > 1
            continue
        end = b"\r\n" if content.endswith(b"\r\n") else b""
        content = content[: len(content) - len(end)]
        if not content:
            continue
        its = re.search(r"(?im)^content-type:\s*([^;\r\n]+)", said)
        files.append(File(_said(said), content, kind=_KINDS.get(its[1].strip(), "") if its else ""))
        at.append((i, head + sep, end))
    if not files:
        return None

    def write(new: list[File]) -> bytes:
        out = list(pieces)
        for (i, head, end), old, file in zip(at, files, new, strict=True):
            out[i] = _renamed(head, old.name, file.name) + file.data + end
        return mark.join(out)

    return Upload(files, write, only=not others)


def _renamed(head: bytes, old: str, new: str) -> bytes:
    """The head of a part with another file's name.

    Returns:
        It.
    """
    if new == old:
        return head
    safe = new.replace("\\", "_").replace('"', "'").replace("\r", " ").replace("\n", " ")
    said = _HEAD_NAME.sub("", head.decode("utf-8", "replace"))
    said = re.sub(r"(?im)^(content-disposition:[^\r\n]*?)[; ]*$", r"\1", said)
    return re.sub(
        r"(?im)^content-disposition:[^\r\n]*", lambda m: f'{m[0]}; filename="{safe}"', said, count=1
    ).encode()


def _json(body: bytes) -> Upload | None:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return None
    files: list[File] = []
    put: list[Callable[[File], None]] = []
    left: list[Any] = [data]
    while left:
        holder = left.pop()
        for key, value in holder.items() if isinstance(holder, dict) else enumerate(holder):
            if isinstance(value, (dict, list)):
                left.append(value)
            elif isinstance(value, str) and (found := _inside(holder, value)) is not None:
                file, head, safe = found
                files.append(file)
                put.append(_putter(holder, key, head, safe))
    if not files:
        return None

    def write(new: list[File]) -> bytes:
        for set_, file in zip(put, new, strict=True):
            set_(file)
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()

    return Upload(files, write, only=False)


NOT_SENT = "[A file was here: Evokai did not send it, because the person did not allow it.]"
"""What the model reads in place of a file that does not go."""


@dataclass
class Block:
    """A file in the conversation of a coding tool."""

    file: File
    block: dict[str, Any]
    """The whole piece of the message, as it is in the request."""
    put: Callable[[File], None]
    text: str
    """How a text is called in this format; empty where it has no type."""

    def drop(self) -> None:
        """Take the file out, and say so to the model."""
        self.block.clear()
        self.block.update({"type": self.text} if self.text else {}, text=NOT_SENT)


def blocks(value: Any) -> Iterator[Block]:
    """The documents of a conversation, in the formats of the providers (never its pictures).

    Args:
        value: A request, or a piece of it.

    Yields:
        Each, with its place.
    """
    if isinstance(value, list):
        for v in value:
            yield from blocks(v)
        return
    if not isinstance(value, dict):
        return
    kind = value.get("type")
    holder, key, text = None, "data", "text"
    if kind == "document":
        holder = value.get("source")
    elif kind == "input_file":
        holder, key, text = value, "file_data", "input_text"
    elif kind == "file":
        holder, key = value.get("file"), "file_data"
    elif kind is None and (inline := value.get("inlineData") or value.get("inline_data")):
        holder, text = inline, ""
    if isinstance(holder, dict) and isinstance(holder.get(key), str):
        said = {**holder, "name": value.get("title") or holder.get("filename") or ""}
        found = _inside(said, holder[key])
        if found is not None and not found[0].image:
            file, head, safe = found
            yield Block(file, value, _putter(holder, key, head, safe), text)
            return
    for v in value.values():
        if isinstance(v, (dict, list)):
            yield from blocks(v)


@dataclass
class InRequest:
    """A request of a coding tool, for its documents."""

    gw: Any
    person: Any
    policy: Any
    tool: str
    provider: str
    surface: str
    count: bool
    events: list[dict[str, Any]] = field(default_factory=list)
    changed: bool = False
    values: dict[str, str] = field(default_factory=dict)
    """Placeholder to value, for what its documents hold hidden: the answer needs them."""
    kinds: dict[str, str] = field(default_factory=dict)


def _putter(holder: Any, key: Any, head: str, safe: bool) -> Callable[[File], None]:
    def put(new: File) -> None:
        text = (base64.urlsafe_b64encode if safe else base64.b64encode)(new.data).decode()
        holder[key] = head + text
        named = next((n for n in _NAMES if isinstance(holder, dict) and holder.get(n)), None)
        if named is not None and new.name:
            holder[named] = new.name
        for size in _SIZES:
            if isinstance(holder, dict) and type(holder.get(size)) is int:
                holder[size] = len(new.data)

    return put


def _inside(holder: Any, value: str) -> tuple[File, str, bool] | None:
    """A file in a text of JSON.

    Returns:
        It, what comes before it, and whether its base64 is the one for addresses.
    """
    head = ""
    if (m := _DATA_URL.fullmatch(value)) is not None:
        head, value = m[1], m[2]
    beside = holder if isinstance(holder, dict) else {}
    name = next((beside[k] for k in _NAMES if isinstance(beside.get(k), str)), "")
    known = documents.extension(name) in documents.TEXTS | documents.ARCHIVES | {"pdf"} | IMAGES
    # A short text is a key or an id, unless a file's name is beside it.
    least = 8 if known and value != name else _SMALL * 4 // 3
    if len(value) < least or _BASE64.fullmatch(value) is None:
        return None
    said = head[5:].partition(";")[0] if head else ""
    said = said or next((beside[k] for k in _TYPES if isinstance(beside.get(k), str)), "")
    safe = "-" in value or "_" in value
    try:
        # A look at its beginning first: a message may hold many long texts.
        start = base64.b64decode(value[:64].translate(_SAFE) + "==")
        if not (start.startswith(tuple(_MAGIC)) or start[:4] == b"RIFF" or head or known):
            return None
        data = base64.b64decode(value.translate(_SAFE) + "=" * (-len(value) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None
    return File(name, data, kind=_KINDS.get(said, "")), head, safe


_SAFE = str.maketrans("-_", "+/")
