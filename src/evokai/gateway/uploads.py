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
import secrets
import time
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any, Protocol
from urllib.parse import parse_qsl, unquote

from evokai.gateway.proxy.adapters.base import Request, Rewrite
from evokai.guard import documents
from evokai.guard.pictures import SENT_BYTES

STORAGE = "oaiusercontent.com"
"""Where ChatGPT's page puts a file, and takes those the AI made."""
_CHATGPT = ("chatgpt.com", "chat.openai.com")
_MAGIC = {
    b"%PDF-": "pdf",
    b"PK\x03\x04": "zip",
    b"\xd0\xcf\x11\xe0": "doc",
    b"\x89PNG": "png",
    b"\xff\xd8\xff": "jpg",
    b"GIF8": "gif",
    b"II*\x00": "tif",
    b"MM\x00*": "tif",
    b"{\\rtf": "rtf",
}
_PHOTOS = frozenset({b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif", b"avis"})
IMAGES = frozenset("png jpg jpeg gif bmp tif tiff webp heic heif avif svg".split())
_NAMES = ("file_name", "filename", "fileName", "FileName", "name", "title")
_TYPES = ("mime_type", "mimeType", "fileMimeType", "media_type", "contentType", "content_type")
_SIZES = ("file_size", "fileSize", "size", "size_bytes")
_SIZE_HEADER = "x-goog-upload-header-content-length"
_ROOM, _MOST_ROOM = 60_000, 8_000_000
"""Bytes a changed document may be longer by: at least, and at most. Between them, a third of it."""
_PICTURES = {"png": 4, "jpg": 2, "jpeg": 2, "gif": 12, "webp": 12}
"""How many times as long a covered picture may be: it is written anew, as a PNG or a JPEG, and
never longer than ``SENT_BYTES`` or than it was."""
_SMALL = 64
"""Bytes: a shorter text in base64 is a key or an id."""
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
    session: str = ""
    """What tells the pieces of a file from those of another."""
    long_for: int = 0
    """Its length, when it is longer than what is read: its data is not here."""
    safe: bool = False
    """Whether its base64 is the one for addresses."""
    raw: str = ""
    """How the request had it, when it is not as this would write it."""
    long: int = 0
    """The size to say, where the request says one: 0 for the size it has, -1 for what is there."""

    def __post_init__(self) -> None:
        """Tell the kind: from the first bytes, else from the name."""
        said = documents.extension(self.name)
        found = next((k for head, k in _MAGIC.items() if self.data.startswith(head)), "")
        if not found and b"%PDF-" in self.data[:1024]:
            found = "pdf"  # a reader looks for it that far
        if self.data[:2] == b"BM" and self.data[6:10] == b"\x00" * 4:
            found = "bmp"
        if self.data[:4] == b"RIFF" and self.data[8:12] == b"WEBP":
            found = "webp"
        if self.data[4:8] == b"ftyp" and self.data[8:12] in _PHOTOS:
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


class Back(Protocol):
    """Puts the files back in a body (:meth:`Upload.without`)."""

    def __call__(self, body: bytes, *, whole: bool = True) -> bytes:
        """Put them.

        Args:
            body: The body with the marks.
            whole: Whether every file must find its place: not in a message that was refused.

        Returns:
            The body with the files.
        """
        ...


_LETTERS = "ghjkmnpqrstuvwxyz"
"""What a mark is made of: with no digit, it is no number of anybody's."""


@dataclass
class Upload:
    """The files of a request."""

    files: list[File]
    write: Callable[[list[File]], bytes]
    """The request's body with other files in their place."""
    only: bool = True
    """Whether the request holds nothing else."""
    size: int = 0
    """How long the file must be, when the site was told (``Announced.promised``)."""
    coded: Callable[[File], bytes] = lambda f: f.data
    """How a file is written in the body."""
    titled: Callable[[str], bytes] = str.encode
    """And its name."""

    def without(self, files: list[File]) -> tuple[bytes, Back]:
        """The body with a few letters in the place of each file, for whoever checks the rest.

        What was decided about a file is not decided again, and nothing of it is read twice.

        Args:
            files: The files that go.

        Returns:
            The body, and what puts the files back in it: it raises a ``ValueError`` when one has
            lost its place, unless it is told that the message is not ``whole``.
        """
        bare = []
        for old, file in zip(self.files, files, strict=True):
            mark = "".join(secrets.choice(_LETTERS) for _ in range(24))  # base64 adds nothing to it
            # A name that did not change stays, and is checked with the rest.
            name = f"{mark[::-1]}.txt" if file.name != old.name else file.name
            long = len(file.data) if file.data is not old.data else -1
            bare.append(replace(file, data=mark.encode(), raw="", name=name, long=long))

        def back(body: bytes, *, whole: bool = True) -> bytes:
            for old, it, file in zip(self.files, bare, files, strict=True):
                mark = self.coded(it)
                if whole and mark not in body:
                    raise ValueError("a file has no place in the message any more")
                body = body.replace(mark, self.coded(file))
                if it.name != old.name:
                    body = body.replace(it.name.encode(), self.titled(file.name))
            return body

        return self.write(bare), back


@dataclass
class Announced:
    """The names of the files an app is about to send, by their size."""

    names: dict[tuple[int, str], str] = field(default_factory=dict)
    """By the size, and the kind the name says: two files may be as long."""
    promised: dict[tuple[int, str], int] = field(default_factory=dict)
    """The size told to a site that wants to know it before, by the real one."""

    def find(self, size: int, kind: str) -> tuple[str, int]:
        """What was said of a file that arrives now.

        Args:
            size: How long it is.
            kind: What it is, as far as it can be told.

        Returns:
            Its name, and the size its site was told; an empty text and 0 when nothing was said.
        """
        same = [k for k in self.names if k[0] == size]
        at = next((k for k in same if _same_kind(k[1], kind)), same[-1] if same else (0, ""))
        return self.names.get(at, ""), self.promised.get(at, 0)

    def note(self, req: Request, most: int, *, pictures: bool = False) -> Rewrite | None:
        """Remember what a request says of the file that comes next.

        Gemini and ChatGPT are told the size before the file is here to be read, and refuse another
        one: they are told a larger one, and the file that goes is made as long (:func:`padded`).

        Args:
            req: Any request of a chat app.
            most: The longest file that is read: a longer one goes as it is.
            pictures: Whether pictures are read, and may go covered.

        Returns:
            What the request says instead, or None when it stays.
        """
        found = announced(req)
        if found is None:
            return None
        size, name = found
        kind = documents.extension(name)
        self.names.pop((size, kind), None)
        self.names[size, kind] = name
        for held in (self.names, self.promised):
            while len(held) > _SMALL:
                del held[next(iter(held))]
        ours = req.host in _CHATGPT and req.path.endswith("/files")
        room = _room(kind, size, pictures=pictures) if size <= most else 0
        if not (req.header(_SIZE_HEADER) or ours) or not room:
            self.promised.pop((size, kind), None)
            return None
        self.promised[size, kind] = size + room
        if not ours:
            return Rewrite(req.body, {_SIZE_HEADER: str(size + room)})
        body = json.loads(req.body)
        body[next(k for k in _SIZES if type(body.get(k)) is int)] = size + room
        return Rewrite(dumped(body))


def _same_kind(said: str, found: str) -> bool:
    either = {"jpeg": "jpg", "tiff": "tif", "htm": "html", "markdown": "md", "text": "txt"}
    return either.get(said, said) == either.get(found, found)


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


def kind_of(content_type: str) -> str:
    """What a type of file is called at the end of a name.

    Args:
        content_type: As a header says it.

    Returns:
        It; empty when it is no document's.
    """
    return _KINDS.get(content_type.partition(";")[0].strip().lower(), "")


def _room(kind: str, size: int, *, pictures: bool) -> int:
    if pictures and (times := _PICTURES.get(kind)):
        return _ROOM + min(300_000 + size * (times - 1), max(0, SENT_BYTES - size))
    if kind == "pdf" or kind in documents.ARCHIVES:
        return min(_ROOM + size // 3, _MOST_ROOM)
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
            comment = min(missing, 0xFFFF - len(z.comment))
            if more := missing - comment:
                # A comment is not that long: the rest goes before the list of what is inside.
                out.seek(z.start_dir)
                out.write(b" " * more)
                z.start_dir += more
            z.comment = b" " * (comment + len(z.comment))
        data = out.getvalue()
        if len(data) != size:
            raise ValueError("an archive that cannot be made longer")
        return data
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data + (b" \x00" if data[:1] == b"\xff" else b"\x00 ") * (missing // 2)
    if b"%PDF-" in data[:1024] and (at := data.rfind(b"startxref")) > 0:
        # Before its last lines, which some readers look for at the very end.
        return data[:at] + b" " * (missing - 1) + b"\n" * bool(missing) + data[at:]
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


def too_long(req: Request, length: int, told: Announced) -> File | None:
    """The file of a request that is too long to be read.

    Args:
        req: The request, without its body.
        length: How long that is.
        told: What the requests before said of it.

    Returns:
        It, with no data, or None when the request may hold something else too.
    """
    kind = req.header("content-type").lower()
    if not _alone(req, kind):
        return None
    name = _said(req.header("content-disposition")) or told.find(length, kind_of(kind))[0]
    # The site tries again by itself: the same address is the same file, for a while. Gemini has
    # one address for every file, and two scans of the same size are as long as each other.
    now = int(time.monotonic() // _AGAIN)
    session = f"{req.host}{req.path}?{req.header('x-goog-upload-offset')} {length} {now} {name}"
    return File(name, b"", False, kind_of(kind), session, long_for=length)


_AGAIN = 600
"""Seconds a yes for a file nobody can read holds for the same one."""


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
    seen = File("", req.body, kind=kind_of(kind)).kind if not before else kind_of(kind)
    name, promised = told.find(total, seen)
    name = _said(req.header("content-disposition")) or name
    if "finalize" not in command and (piece or not req.host.endswith(STORAGE)):
        promised = 0
    file = File(name, req.body, not piece, kind_of(kind))
    if piece and (parts.get("upload_id") or req.host.endswith(STORAGE)):
        # Only an address of its own tells a file from the next one.
        file.session = f"{req.host}{req.path}?{parts.get('upload_id', '')}"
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
            others = others or bool(content.strip())
            continue
        end = b"\r\n" if content.endswith(b"\r\n") else b""
        content = content[: len(content) - len(end)]
        its = re.search(r"(?im)^content-type:\s*([^;\r\n]+)", said)
        files.append(File(_said(said), content, kind=kind_of(its[1]) if its else ""))
        at.append((i, head + sep, end))
    if not files:
        return None

    def write(new: list[File]) -> bytes:
        out = list(pieces)
        for (i, head, end), old, file in zip(at, files, new, strict=True):
            out[i] = _renamed(head, old.name, file.name) + file.data + end
        return mark.join(out)

    return Upload(files, write, only=not others, titled=lambda n: _safe(n).encode())


def _renamed(head: bytes, old: str, new: str) -> bytes:
    """The head of a part with another file's name.

    Returns:
        It.
    """
    if new == old:
        return head
    said = _HEAD_NAME.sub("", head.decode("utf-8", "replace"))
    said = re.sub(r"(?im)^(content-disposition:[^\r\n]*?)[; ]*(?=\r?$)", r"\1", said)
    return re.sub(
        r"(?im)^content-disposition:[^\r\n]*",
        lambda m: f'{m[0]}; filename="{_safe(new)}"',
        said,
        count=1,
    ).encode()


def _safe(name: str) -> str:
    return name.replace("\\", "_").replace('"', "'").replace("\r", " ").replace("\n", " ")


def dumped(data: Any) -> bytes:
    """JSON as a page writes it, also when a text has half of an emoji.

    Returns:
        Its bytes.
    """
    try:
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    except UnicodeEncodeError:
        return json.dumps(data, separators=(",", ":")).encode()


def _json(body: bytes) -> Upload | None:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, (dict, list)):
        return None
    files: list[File] = []
    put: list[Callable[[File], None]] = []
    left: list[Any] = [data]
    while left:
        holder = left.pop()
        for key, value in holder.items() if isinstance(holder, dict) else enumerate(holder):
            if isinstance(value, (dict, list)):
                left.append(value)
            elif isinstance(value, str) and (found := _inside(holder, key, value)) is not None:
                file, head = found
                files.append(file)
                put.append(_putter(holder, key, head))
    if not files:
        return None

    def write(new: list[File]) -> bytes:
        for set_, file in zip(put, new, strict=True):
            set_(file)
        return dumped(data)

    return Upload(
        files,
        write,
        only=False,
        coded=lambda f: dumped(_coded(f).decode())[1:-1],
        titled=lambda n: dumped(n)[1:-1],
    )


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
    # Its text written as it is, or an address: other checks read them.
    plain = isinstance(holder, dict) and holder.get("type") in ("text", "url", "file", "content")
    if isinstance(holder, dict) and isinstance(holder.get(key), str) and not plain:
        said = {**holder, "name": value.get("title") or holder.get("filename") or ""}
        file, head = _surely(said, holder[key])
        if not file.image and file.kind != "media":
            yield Block(file, value, _putter(holder, key, head), text)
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
    turn: str = ""
    """The person's message, as ``checks.turn_of`` tells it."""
    changed: bool = False
    values: dict[str, str] = field(default_factory=dict)
    """Placeholder to value, for what its documents hold hidden: the answer needs them."""
    kinds: dict[str, str] = field(default_factory=dict)


def _surely(holder: dict[str, Any], value: str) -> tuple[File, str]:
    """A file where a format has nothing but files, however it is written.

    Returns:
        It, damaged when nobody can tell what it is, and what comes before it.
    """
    head = ""
    if (m := _DATA_URL.fullmatch(value)) is not None:
        head, value = m[1], m[2]
    said = _said_kind(holder, head)
    kind = _KINDS.get(said, "")
    if said.startswith("image/"):
        kind = "png"
    elif said.startswith(("audio/", "video/")):
        kind = "media"
    elif said.startswith("text/"):
        kind = kind or "txt"
    try:
        data = _bytes(value)
    except (binascii.Error, ValueError):
        return File("", b"\x00" + value.encode("utf-8", "replace"), kind=kind or "bin"), head
    return File(str(holder["name"]), data, kind=kind), head


def _said_kind(holder: dict[str, Any], head: str) -> str:
    said = head[5:].partition(";")[0] if head else ""
    said = said or next((holder[k] for k in _TYPES if isinstance(holder.get(k), str)), "")
    return said.partition(";")[0].strip().lower()


def _coded(file: File) -> bytes:
    if file.raw:
        return file.raw.encode("utf-8", "surrogatepass")
    return (base64.urlsafe_b64encode if file.safe else base64.b64encode)(file.data)


def _bytes(value: str) -> bytes:
    value = re.sub(r"\s+", "", value).translate(_SAFE).rstrip("=")
    return base64.b64decode(value + "=" * (-len(value) % 4), validate=True)


def _named(holder: Any) -> str:
    """Which field beside a file is its name: a title or a person's name are part of the message.

    Returns:
        Its key; empty when none is.
    """
    if not isinstance(holder, dict):
        return ""
    return next(
        (
            k
            for k in _NAMES
            if isinstance(holder.get(k), str)
            and (k not in ("name", "title") or _ENDS.search(holder[k]))
        ),
        "",
    )


_ENDS = re.compile(r"\.(?!com$|it$|org$|net$|eu$)[A-Za-z][A-Za-z0-9]{0,7}$")


def _putter(holder: Any, key: Any, head: str) -> Callable[[File], None]:
    def put(new: File) -> None:
        holder[key] = head + _coded(new).decode()
        named = _named(holder)
        if named and new.name:
            holder[named] = new.name
        for size in _SIZES:
            if isinstance(holder, dict) and type(holder.get(size)) is int and new.long >= 0:
                holder[size] = new.long or len(new.data)

    return put


_HOLD = frozenset(
    "content contents data file filedata file_data filecontent file_content base64 bytes body blob "
    "payload".split()
)
"""How a field that holds a file is called."""


def _inside(holder: Any, key: Any, value: str) -> tuple[File, str] | None:
    """A file in a text of JSON.

    Returns:
        It, and what comes before it.
    """
    head = ""
    if (m := _DATA_URL.fullmatch(value)) is not None:
        head, value = m[1], m[2]
    beside = holder if isinstance(holder, dict) else {}
    name = beside[named] if (named := _named(holder)) else ""
    kind = documents.extension(name)
    # A short text is a key or an id, unless a file's name is beside it and it is called a file.
    held = bool(name) and str(key).lower() in _HOLD
    words = held and kind in documents.TEXTS
    long = len(value) >= _SMALL * 4 // 3
    if not value or not (long or (words and len(value) >= 4)):
        return None
    try:
        # A look at its beginning first: a message may hold many long texts.
        start = re.sub(r"\s+", "", value[:1500])[:1400].translate(_SAFE).rstrip("=")
        known = bool(File("", base64.b64decode(start[: len(start) // 4 * 4])).kind)
        if not (known or head or held):
            return None
        data = _bytes(value)
    except (binascii.Error, ValueError):
        # Only what says it is a file is one that cannot be read.
        if not head:
            return None
        return File(name, b"\x00" + value.encode("utf-8", "replace")), head
    if words and not (known or head or documents.words(data) or _encoded(value, data)):
        return None
    safe = "-" in value or "_" in value
    file = File(name, data, kind=_KINDS.get(_said_kind(beside, head), ""), safe=safe)
    file.raw = value if _coded(file).decode() != value else ""
    return file, head


_CONTROL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _encoded(value: str, data: bytes) -> bool:
    """Whether a text that is not UTF-8 once opened is a file, and not words that look like base64.

    The letters of plain words open to bytes that no text has. A file in an older encoding has
    none, and one of two bytes a letter starts with its mark or is long.

    Returns:
        True for a file.
    """
    if data.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")):
        return True
    if _CONTROL.search(data):
        return len(value) >= _SMALL * 4 // 3 and not re.search(r"\S[ \t]\S", value)
    return len(value) >= 16 or value.endswith("=")


_SAFE = str.maketrans("-_", "+/")
