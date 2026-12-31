"""The documents a person gives to an AI, or gets from it: their texts changed in place.

The same way serves both directions: the values hidden before a file goes, and put back in the file
that comes back. Only the texts change. The rest of the file (its look, formulas, pictures) stays
byte for byte, because nothing is parsed and written again: the texts are found in the file's own
XML and replaced where they are.

- Word, Excel and PowerPoint (``.docx``, ``.xlsx``, ``.pptx`` and their templates and macros),
  OpenDocument (``.odt``, ``.ods``, ``.odp``) and EPUB: zip archives of XML;
- plain text in any of its forms: notes, Markdown, CSV, JSON, web pages, calendars, contacts.

What is in a document and cannot be read (a picture, an embedded file) is said in
:attr:`Document.unread`: the person decides about it. A file that cannot be opened raises
:class:`Unreadable`: an old ``.doc``, one with a password, a damaged one.
"""

from __future__ import annotations

import html
import io
import re
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from xml.parsers import expat

Change = Callable[[list[str]], list[str]]
"""Takes the texts of a document and gives them back, changed or not, in the same order."""

MAX_BYTES = 200_000_000
"""What an archive may hold once opened: past it, it is not a document of a person's."""
MAX_PARTS = 20_000
ARCHIVES = frozenset(
    "docx docm dotx dotm xlsx xlsm xltx xltm pptx pptm potx potm ppsx ppsm odt ott ods ots odp otp "
    "epub".split()
)
TEXTS = frozenset(
    "txt text md markdown csv tsv tab json jsonl ndjson xml html htm xhtml log yaml yml toml ini "
    "cfg conf env sql srt vtt ics vcf tex rst adoc org".split()
)
_TOKENS = re.compile(
    r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<!(?:[^<>\"']|\"[^\"]*\"|'[^']*')*>"
    r"|<(?:[^<>\"']|\"[^\"]*\"|'[^']*')*>|[^<]+",
    re.DOTALL,
)
_NAME = re.compile(r"</?\s*(?:[\w.-]+:)?([\w.-]+)")
_ATTRIBUTE = re.compile(r"(\s(?:[\w.-]+:)?([\w.-]+)\s*=\s*)(\"[^\"]*\"|'[^']*')")
_ENCODING = re.compile(rb"""^<\?xml[^>]*encoding=["']([A-Za-z0-9._-]+)["']""")
_TOGETHER = frozenset({"p", "h", "si", "is", "title", "li", "td", "th", "h1", "h2", "h3", "h4"})
"""Elements whose texts are read as one: a value may be cut in several pieces by its look."""
_SAID = frozenset(
    {
        "descr", "alt", "title", "tooltip", "author", "initials", "lastModifiedBy", "name",
        "displayName", "userId", "string-value", "stringValue", "href", "Target", "v",
    }
)  # fmt: skip
"""Attributes that hold words of the person's: a picture's description, who wrote a comment."""
_VALUES = frozenset({"value"})
"""Attributes with a cell's number (OpenDocument): a phone number may be written as one."""
_LINK = re.compile(r"(?i)^(?:mailto|tel|https?|file):")
_NOT_TEXT = frozenset({"script", "style", "binData", "f", "formula", "instrText"})
_UNREAD = (
    (re.compile(r"(?i)\.(?:png|jpe?g|gif|bmp|tiff?|webp|emf|wmf|svg|heic)$"), "image"),
    (re.compile(r"(?i)\.(?:mp3|m4a|wav|wma|mp4|mov|avi|wmv)$"), "media"),
    (re.compile(r"(?i)(?:/embeddings/|/activeX/|\.bin$|^Object \d+|\.ole$)"), "file"),
)


class Unreadable(ValueError):
    """A file that cannot be opened. The message says why, for a log: it holds nothing of it."""


@dataclass
class Document:
    """A document, with its texts changed."""

    data: bytes
    """The file: the very same bytes when nothing changed."""
    texts: list[str] = field(default_factory=list)
    """Its texts, as they were."""
    unread: Counter[str] = field(default_factory=Counter)
    """What it holds that was not read, by kind: ``image``, ``media``, ``file``."""


def extension(name: str) -> str:
    """The end of a file's name.

    Returns:
        It, in small letters and without the dot; empty when there is none.
    """
    return name.rpartition(".")[2].lower() if "." in name else ""


def rewrite(name: str, data: bytes, change: Change) -> Document:
    """Change the texts of a document.

    Args:
        name: The file's name.
        data: The file.
        change: What to do with its texts.

    Returns:
        The document.

    Raises:
        Unreadable: The file is of a kind that cannot be read, or it cannot be opened.
    """
    kind = extension(name)
    if data[:4] == b"PK\x03\x04":
        if kind in ARCHIVES or (kind not in TEXTS and _office(data)):
            return _archive(data, change)
        raise Unreadable("archive")
    if kind in ARCHIVES:
        # With a password, an Office file becomes another kind of file that keeps its name.
        raise Unreadable("password" if data[:4] == b"\xd0\xcf\x11\xe0" else "damaged")
    if kind in TEXTS or not kind:
        return _text(data, change)
    raise Unreadable("kind")


# Plain text


def _decoded(data: bytes) -> tuple[str, str]:
    """A text file's words, and how to write them again.

    Returns:
        The text and its encoding.

    Raises:
        Unreadable: The file is no text.
    """
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        tries = ["utf-16-le" if data[:1] == b"\xff" else "utf-16-be"]
    elif b"\x00" in data[:4096]:
        raise Unreadable("binary")
    else:
        tries = ["utf-8", "cp1252", "latin-1"]
    for encoding in tries:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if text.encode(encoding) == data:
            return text, encoding
    raise Unreadable("binary")


def _text(data: bytes, change: Change) -> Document:
    text, encoding = _decoded(data)
    [new] = change([text])
    if new == text:
        return Document(data, [text])
    try:
        return Document(new.encode(encoding), [text])
    except UnicodeEncodeError:
        return Document(new.encode(), [text])


# Archives of XML


def _open(data: bytes) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        parts = z.infolist()
    except (zipfile.BadZipFile, ValueError, NotImplementedError, EOFError) as e:
        raise Unreadable("damaged") from e
    if any(p.flag_bits & 1 for p in parts):
        raise Unreadable("password")
    if len(parts) > MAX_PARTS or sum(p.file_size for p in parts) > MAX_BYTES:
        raise Unreadable("size")
    return z


def _office(data: bytes) -> bool:
    try:
        names = set(_open(data).namelist())
    except Unreadable:
        return False
    return "[Content_Types].xml" in names or "mimetype" in names


def _xml(name: str) -> bool:
    return extension(name) in {"xml", "rels", "xhtml", "html", "htm", "opf", "ncx", "vml"}


def _archive(data: bytes, change: Change) -> Document:
    with _open(data) as z:
        parts = z.infolist()
        unread: Counter[str] = Counter()
        read: list[tuple[zipfile.ZipInfo, _Xml]] = []
        try:
            for part in parts:
                if part.is_dir():
                    continue
                if _xml(part.filename):
                    read.append((part, _Xml(z.read(part))))
                    continue
                kind = next((k for p, k in _UNREAD if p.search(part.filename)), None)
                if kind is not None and "thumbnail" not in part.filename.lower():
                    unread[kind] += 1
            if any(p.filename == "META-INF/manifest.xml" and x.encrypted for p, x in read):
                raise Unreadable("password")
            texts = [t for _, x in read for t in x.texts()]
            new = change(list(texts))
            if len(new) != len(texts):
                raise ValueError("a change keeps the number of the texts")
            if new == texts:
                return Document(data, texts, unread)
            left = iter(new)
            changed = {part.filename: x.write([next(left) for _ in x.texts()]) for part, x in read}
            return Document(_zipped(z, parts, changed), texts, unread)
        except (zipfile.BadZipFile, NotImplementedError, EOFError, OSError) as e:
            raise Unreadable("damaged") from e


def _zipped(z: zipfile.ZipFile, parts: list[zipfile.ZipInfo], changed: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as new:
        for part in parts:
            # The small picture of the first page shows the words that were there.
            if "thumbnail" in part.filename.lower() and not _xml(part.filename):
                body = _BLANK if part.filename.lower().endswith((".jpeg", ".jpg")) else b""
            else:
                body = changed.get(part.filename)
                body = z.read(part) if body is None else body
            info = zipfile.ZipInfo(part.filename, part.date_time)
            info.compress_type = part.compress_type
            info.external_attr = part.external_attr
            new.writestr(info, body)
    return out.getvalue()


_BLANK = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c19"
    "12130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b08"
    "0001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffc400b51000"
    "02010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f0"
    "2433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768"
    "696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3"
    "c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008010100003f00fb"
    "d3ffd9"
)
"""A JPEG of one white point, in the place of the small picture."""


@dataclass
class _Piece:
    """A text of the XML: some words, or an attribute's value."""

    at: int
    """Which token it is in."""
    text: str
    start: int = -1
    """Where the value is in its tag; -1 for words."""
    end: int = -1
    cdata: bool = False


class _Xml:
    """A part of an archive: its texts, and where they are."""

    def __init__(self, data: bytes) -> None:
        """Find the texts.

        Args:
            data: The part.

        """
        self.data = data
        self.encoding = self._check(data)
        self.tokens = _TOKENS.findall(data.decode(self.encoding))
        self.encrypted = False
        self.groups: list[list[_Piece]] = []
        self._find()

    @staticmethod
    def _check(data: bytes) -> str:
        """Read the XML once with a real parser, which refuses what is not well made.

        Returns:
            Its encoding.
        """
        parser = expat.ParserCreate()

        def refuse(*_: object) -> None:
            raise Unreadable("entities")

        parser.EntityDeclHandler = refuse
        try:
            parser.Parse(data, True)
        except (expat.ExpatError, ValueError, LookupError) as e:
            raise e if isinstance(e, Unreadable) else Unreadable("damaged") from e
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return "utf-16-le" if data[:1] == b"\xff" else "utf-16-be"
        m = _ENCODING.match(data.removeprefix(b"\xef\xbb\xbf"))
        said = m[1].decode().lower() if m else "utf-8"
        return "utf-8" if said in {"utf8", "us-ascii", "ascii"} else said

    def _find(self) -> None:
        together: list[list[_Piece]] = []
        hidden = 0
        for at, token in enumerate(self.tokens):
            if token.startswith("<![CDATA["):
                if not hidden and token[9:-3].strip():
                    self._add(together, _Piece(at, token[9:-3], cdata=True))
                continue
            if token.startswith(("<!", "<?")):
                continue
            if not token.startswith("<"):
                # Spaces between the pieces of a text are part of it, those between tags are not.
                if not hidden and (token.strip() or together):
                    self._add(together, _Piece(at, html.unescape(token)))
                continue
            m = _NAME.match(token)
            name = m[1] if m else ""
            if token.startswith("</"):
                hidden -= name in _NOT_TEXT
                if name in _TOGETHER and together:
                    self._close(together.pop())
                continue
            self.encrypted = self.encrypted or name == "encryption-data"
            self._attributes(at, token)
            if token.endswith("/>"):
                if together and name in {"br", "cr", "tab", "line-break", "s"}:
                    together[-1].append(_Piece(-1, "\t" if name == "tab" else "\n"))
                continue
            hidden += name in _NOT_TEXT
            if name in _TOGETHER:
                together.append([])
        for left in together:
            self._close(left)

    def _add(self, together: list[list[_Piece]], piece: _Piece) -> None:
        if together:
            together[-1].append(piece)
        else:
            self.groups.append([piece])

    def _close(self, group: list[_Piece]) -> None:
        if any(p.at >= 0 and p.text.strip() for p in group):
            self.groups.append(group)

    def _attributes(self, at: int, token: str) -> None:
        for m in _ATTRIBUTE.finditer(token):
            value = html.unescape(m[3][1:-1])
            if m[2] in {"href", "Target"}:
                wanted = _LINK.match(value) is not None
            else:
                wanted = m[2] in _SAID or (m[2] in _VALUES and value[:1].isdigit())
            if wanted and value.strip():
                self.groups.append([_Piece(at, value, m.start(3) + 1, m.end(3) - 1)])

    @staticmethod
    def _no_number(tokens: list[str], at: int) -> None:
        """A cell with words in the place of its number says so, or Excel calls the file damaged."""
        cell = _of_a_number(tokens, at)
        if cell is None:
            return
        try:
            float(html.unescape(tokens[at]))
        except ValueError:
            tag = re.sub(r"""\st=("[^"]*"|'[^']*')""", "", tokens[cell])
            tokens[cell] = f'{tag[:-1]} t="str">'

    def texts(self) -> list[str]:
        """The texts of the part.

        Returns:
            One for each paragraph, cell or attribute.
        """
        return ["".join(p.text for p in g) for g in self.groups]

    def write(self, texts: list[str]) -> bytes:
        """The part with other texts.

        Args:
            texts: As many as :meth:`texts` gave.

        Returns:
            Its bytes; the very same ones when nothing changed.
        """
        tokens = list(self.tokens)
        attributes: dict[int, list[tuple[int, int, str]]] = {}
        for group, new in zip(self.groups, texts, strict=True):
            old = [p.text for p in group]
            if "".join(old) == new:
                continue
            for piece, text in zip(group, spread(old, new), strict=True):
                if piece.at < 0 or text == piece.text:
                    continue
                if piece.start >= 0:
                    safe = html.escape(text, quote=True)
                    attributes.setdefault(piece.at, []).append((piece.start, piece.end, safe))
                elif piece.cdata:
                    tokens[piece.at] = f"<![CDATA[{text.replace(']]>', ']]]]><![CDATA[>')}]]>"
                else:
                    tokens[piece.at] = html.escape(text, quote=False)
                    self._no_number(tokens, piece.at)
        for at, found in attributes.items():
            token = tokens[at]
            for start, end, safe in sorted(found, reverse=True):
                token = token[:start] + safe + token[end:]
            tokens[at] = token
        if tokens == self.tokens:
            return self.data
        return "".join(tokens).encode(self.encoding, "xmlcharrefreplace")


def _of_a_number(tokens: list[str], at: int) -> int | None:
    """The cell of a worksheet whose number is this text.

    Returns:
        Where its tag is; None when the text is no cell's number.
    """
    if at < 2 or not re.match(r"<(?:\w+:)?v>$", tokens[at - 1]):
        return None
    for i in range(at - 2, max(-1, at - 12), -1):
        if re.match(r"<(?:\w+:)?c[\s>]", tokens[i]):
            return i
    return None


def spread(old: list[str], new: str) -> list[str]:
    """Give each piece of a text its part of the new one, so that its look stays.

    A value in bold in the middle of a line is one piece, or several. What replaces it goes where
    it began, and every word that did not change stays in its own piece.

    Args:
        old: The pieces, in order.
        new: The whole new text.

    Returns:
        As many pieces: together they are the new text.
    """
    whole = "".join(old)
    out = [""] * len(old)
    ends, end = [], 0
    for piece in old:
        end += len(piece)
        ends.append(end)

    def owner(at: int) -> int:
        return next((i for i, e in enumerate(ends) if at < e), len(old) - 1)

    for kind, a, b, c, d in _operations(whole, new):
        if kind == "equal":
            while a < b:
                i = owner(a)
                stop = min(b, ends[i]) if ends[i] > a else b
                out[i] += new[c : c + stop - a]
                a, c = stop, c + stop - a
        elif c < d:
            out[owner(a)] += new[c:d]
    return out


def _operations(old: str, new: str) -> Iterator[tuple[str, int, int, int, int]]:
    """What changes from a text to another, word by word: a value is never cut in letters.

    Yields:
        As ``SequenceMatcher.get_opcodes``, with places counted in letters.
    """
    a, b = (re.findall(r"\w+|\s+|[^\w\s]", t) for t in (old, new))
    at_a, at_b = [0], [0]
    for words, at in ((a, at_a), (b, at_b)):
        for w in words:
            at.append(at[-1] + len(w))
    for kind, i, j, k, m in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        yield kind, at_a[i], at_a[j], at_b[k], at_b[m]
