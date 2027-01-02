"""The documents a person gives to an AI, or gets from it: their texts changed in place.

The same way serves both directions: the values hidden before a file goes, and put back in the file
that comes back. Only the texts change. The rest of the file (its look, formulas, pictures) stays
byte for byte, because nothing is parsed and written again: the texts are found in the file's own
XML and replaced where they are.

- Word, Excel and PowerPoint (``.docx``, ``.xlsx``, ``.pptx`` and their templates and macros),
  OpenDocument (``.odt``, ``.ods``, ``.odp``) and EPUB: zip archives of XML;
- PDF (:mod:`evokai.guard.pdf`);
- plain text in any of its forms: notes, Markdown, CSV, JSON, web pages, calendars, contacts.

What is in a document and cannot be read (a picture, an embedded file) is said in
:attr:`~evokai.guard.texts.Document.unread`: the person decides about it. A file that cannot be
opened raises :class:`~evokai.guard.texts.Unreadable`: an old ``.doc``, one with a password, a
damaged one.
"""

from __future__ import annotations

import html
import io
import re
import zipfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from xml.parsers import expat

from evokai.core.inflate import Budget, InflateError, TooLarge
from evokai.guard import pdf
from evokai.guard.texts import TOKEN, Document, Unreadable, Values, spread, whole_in

Change = Callable[[list[str]], list[str]]
"""Takes the texts of a document and gives them back, changed or not, in the same order."""

MAX_BYTES = 200_000_000
"""What an archive may hold once opened: past it, it is not a document of a person's."""
MAX_XML = 80_000_000
MAX_TAGS = 4_000_000
"""What of it may be read: opened, a tag takes some forty times its room."""
MAX_SAID = 1_000_000
"""Words in the attributes of its tags and in its formulas, which take more room still."""
MAX_FORMULA = 40_000
"""A formula longer than this (Excel stops at 8,192 letters) is read, and not changed."""
MAX_PARTS = 20_000
ARCHIVES = frozenset(
    "docx docm dotx dotm xlsx xlsm xltx xltm pptx pptm potx potm ppsx ppsm odt ott ods ots odp otp "
    "epub".split()
)
TEXTS = frozenset(
    "txt text md markdown csv tsv tab json jsonl ndjson xml html htm xhtml log yaml yml toml ini "
    "cfg conf env sql srt vtt ics vcf tex bib rst adoc org properties diff patch ipynb "
    "py js mjs cjs ts tsx jsx vue svelte css scss sass less sh bash zsh fish ps1 bat cmd "
    "c h cc cpp hpp cs java kt kts scala go rs rb php pl lua r swift dart m mm sol tf hcl proto "
    "graphql gradle cmake mk dockerfile makefile gitignore".split()
)
_NOT_WORDS = frozenset("rtf ps eps svg mht mhtml eml msg".split())
"""Texts that hold other files, or their words in a way of their own."""
_LETTERS = r"[A-Za-z0-9+/=]*+"
_HELD = re.compile(
    # A data address, of any kind and with any parameter.
    rf"(?i)data:(?P<data>[^;,\s\"'<>]{{0,80}})(?:;[^;,\s\"'<>]{{1,80}}){{0,5}};base64,(?P<body>{_LETTERS})"
    # What a notebook shows, when it is not text.
    r"|\"(?P<shown>image/(?:png|jpeg|gif))\"\s*:"
    rf"|\"(?P<output>[a-z]{{1,20}}/[\w.+-]{{1,80}})\"\s*+:\s*+(?:\[\s*+)?\"[A-Za-z0-9+/]{{64}}{_LETTERS}"
    # An attachment of a calendar, a photo of a contact.
    rf"|^(?P<line>[^:;\s]{{1,80}}+)[^:\n]{{0,1000}}?;(?:ENCODING=\"?(?:BASE64|B)|BASE64)\b[^:\n]{{0,1000}}:{_LETTERS}"
    # The first bytes of a PDF, an archive, an old Office file or a picture, wherever they are.
    r"|(?<![A-Za-z0-9+/])(?-i:JVBERi0|UEsDB|0M8R4KGx|H4sIA|(?P<bytes>iVBORw0KGgo|/9j/[24]|R0lGOD|UklGR))"
    rf"[A-Za-z0-9+/]{{40}}{_LETTERS}",
    re.MULTILINE,
)
"""A file written in letters inside a text: a web page, a notebook, a calendar, a contact."""
_TOKENS = re.compile(
    r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<!(?:[^<>\"']++|\"[^\"]*+\"|'[^']*+')*+>"
    r"|<(?:[^<>\"']++|\"[^\"]*+\"|'[^']*+')*+>|[^<]++",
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
        "displayName", "userId", "string-value", "stringValue", "href", "Target", "v", "display",
        "displayText", "instr", "prompt", "promptTitle", "error", "errorTitle", "caption",
        "connection", "command", "sourceFile", "url", "refreshedBy", "userName", "user", "comment",
        "uniqueName", "string", "formula", "label", "placeholder", "content", "summary",
        "current-value", "connection-resource", "aria-label",
    }
)  # fmt: skip
"""Attributes that hold words of the person's: a picture's description, who wrote a comment."""
_LOOK = re.compile(
    r"(?i)^(?:val|class|style|id|typeface|ascii|hAnsi|eastAsia|cs|hint|sqref|d|points|(?:enhanced-)?path"
    r"|viewBox|transform|spans|Ignorable|Requires|ProcessContent|PreserveAttributes|formatCode|adj"
    r"|(?:content-?|media-?|mime-?)?type|rel|schemaLocation|properties|rotation|values|keyTimes"
    r"|(?:font|style|border|padding|margin|shadow|text-(?:underline|line-through|emphasize)|stroke"
    r"|column|glyph|coord|wrap|language|country|script|rsid)[\w-]*)$"
)
"""Attributes that say how things look, in more than a word."""
_LETTER, _SEVERAL = re.compile(r"[^\W\d_]"), re.compile(r"[\s;=\\]")
"""What an attribute nobody knows has when it holds words, a path or a list of settings."""
_VALUES = frozenset({"value"})
"""Attributes with a cell's number (OpenDocument): a phone number may be written as one."""
_LINK = re.compile(r"(?i)^(?:mailto|tel|https?|file):")
_CODE = frozenset({"f", "formula", "instrText"})
"""What makes a cell or a field: an address may be in it, in quotes."""
_SETTINGS = frozenset(
    "alias tag docVar listItem filter customFilter connectString query udl mailSubject default "
    "statusText helpText attr inputCells".split()
)
"""Elements whose ``val`` is a word of the person's, and not a look's name."""
_QUOTED = re.compile(r"\"([^\"]*+(?:\"\"[^\"]*+)*+)(\"|\Z)")
_UNREAD = (
    (re.compile(r"(?i)\.(?:png|jpe?g|gif|bmp|tiff?|webp|emf|wmf|svg|heic)$"), "image"),
    (re.compile(r"(?i)\.(?:mp3|m4a|wav|wma|mp4|mov|avi|wmv)$"), "media"),
)
_SMALL = re.compile(r"(?i)^(?:docProps|Thumbnails)/thumbnail\.")
_HARMLESS = re.compile(
    r"(?i)(?:^docProps/thumbnail\.|^Thumbnails/thumbnail\.|(?:^|/)mimetype$|printerSettings\d*\.bin$|(?:^|/)layout-cache$"
    r"|\.(?:ttf|otf|ttc|odttf|fntdata|woff2?|css)$)"
)
"""Parts that hold nothing of the person's: letters, a printer's settings, the first page small."""


def extension(name: str) -> str:
    """The end of a file's name.

    Returns:
        It, in small letters and without the dot; empty when there is none.
    """
    return name.rpartition(".")[2].lower() if "." in name else ""


def rewrite(name: str, data: bytes, change: Change, values: Values | None = None) -> Document:
    """Change the texts of a document.

    Args:
        name: The file's name.
        data: The file.
        change: What to do with its texts.
        values: What the change puts or takes, placeholder to value, when it is known.

    Returns:
        The document.

    Raises:
        Unreadable: The file is of a kind that cannot be read, or it cannot be opened.
    """
    kind = extension(name)
    if data[:4] == b"PK\x03\x04":
        if kind in ARCHIVES or (kind not in TEXTS and _office(data)):
            return _archive(data, change, values or {})
        raise Unreadable("archive")
    if kind == "pdf" or data[:5] == b"%PDF-":
        return pdf.rewrite(data, change, values)
    if kind in ARCHIVES:
        # With a password, an Office file becomes another kind of file that keeps its name.
        raise Unreadable("password" if data[:4] == b"\xd0\xcf\x11\xe0" else "damaged")
    if kind in TEXTS or not kind:
        return _text(data, change)
    if kind in _NOT_WORDS or not words(data):
        raise Unreadable("kind")
    return _text(data, change)


# Plain text


def words(data: bytes) -> bool:
    """Whether a file of a kind nobody knows is a text all the same.

    Args:
        data: The file.

    Returns:
        True when it is.
    """
    try:
        text = data.decode()
    except UnicodeDecodeError:
        return False
    return re.search(r"[\x00-\x08\x0e-\x1f]", text) is None


def _decoded(data: bytes) -> tuple[str, str]:
    """A text file's words, and how to write them again.

    Returns:
        The text and its encoding.

    Raises:
        Unreadable: The file is no text.
    """
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        tries = ["utf-32-le" if data[:1] == b"\xff" else "utf-32-be"]
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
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
        if "\x00" in text:  # letters of two or four bytes, and the file does not say so
            break
        if text.encode(encoding) == data:
            return text, encoding
    raise Unreadable("binary")


_RUN = re.compile(rb"([\x80-\xff])(?!\1)[\x80-\xff]{3}")
_SIGNS = r"\xa2\xa4-\xa7\xac\xaf\xb2\xb3\xb6\xb8-\xba\xbc-\xbf\u201a\u201e\u0192\u2020-\u2022\u2030"
_MIXED = re.compile(
    rf"[\x80-\x9f]|[^\W\d_][{_SIGNS}][^\W\d_]|(?<!\w)\xa3[^\W\d_]{{2}}"
    r"|[^\W\d_][\u201a\u201e\u02c6\u02dc]|[\u02c6\u02dc][^\W\d_]|[a-z][\u0160\u017d\u0152\u0178]"
)


def _foreign(data: bytes, text: str) -> bool:
    """Whether a text in an old encoding is not the Western European one it is read as.

    Cyrillic, Greek, Hebrew, Arabic and the scripts of Asia are long runs of letters past ASCII.
    The encodings of Central Europe and of DOS put a sign in the middle of a word.

    Returns:
        True when its words are others, which nobody has looked at.
    """
    if _RUN.search(data) or _MIXED.search(text):
        return True
    # In Czech and Slovak the signs are letters too, of languages that are not written together.
    return ("\u00f8" in text and "\u00ec" in text) or (
        len(re.findall(r"[\u0161\u017e]", text)) > 2
        and re.search(r"[\u00e6\u00e8\u00ec]", text) is not None
    )


_PHOTOS = frozenset({"PHOTO", "LOGO"})
_SHORT = 16


def _held(text: str) -> Counter[str]:
    """The files written in letters inside a text.

    Returns:
        How many, by kind.
    """
    found: Counter[str] = Counter()
    for m in _HELD.finditer(text):
        said = (m["data"] or m["shown"] or m["output"] or "").lower().replace("\\", "")
        if said.startswith(("font/", "application/font", "application/x-font")):
            continue
        if m["body"] is not None and len(m["body"]) < _SHORT and not said.startswith("image/"):
            continue  # a program that writes such an address
        drawn = said.startswith("image/") or m["bytes"] or (m["line"] or "").upper() in _PHOTOS
        found["image" if drawn else "file"] += 1
    return found


def _text(data: bytes, change: Change) -> Document:
    text, encoding = _decoded(data)
    unread = _held(text)
    if encoding in {"cp1252", "latin-1"} and _foreign(data, text):
        unread["file"] += 1
    [new] = change([text])
    if new == text:
        return Document(data, [text], unread)
    try:
        return Document(new.encode(encoding), [text], unread)
    except UnicodeEncodeError:
        return Document(new.encode(), [text], unread)


# Archives of XML


def _open(data: bytes) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        parts = z.infolist()
    except (zipfile.BadZipFile, ValueError, NotImplementedError, EOFError) as e:
        raise Unreadable("damaged") from e
    if any(p.flag_bits & 1 for p in parts):
        raise Unreadable("password")
    size, xml = (sum(p.file_size for p in ps) for ps in (parts, [p for p in parts if _xml(p)]))
    if len(parts) > MAX_PARTS or size > MAX_BYTES or xml > MAX_XML:
        raise Unreadable("size")
    return z


def _office(data: bytes) -> bool:
    try:
        names = set(_open(data).namelist())
    except Unreadable:
        return False
    return "[Content_Types].xml" in names or "mimetype" in names


_XML = frozenset("xml rels xhtml html htm opf ncx vml rdf psmdcp smil".split())


def _xml(part: zipfile.ZipInfo) -> bool:
    return extension(part.filename) in _XML


def _archive(data: bytes, change: Change, values: Values) -> Document:
    with _open(data) as z:
        parts = z.infolist()
        unread: Counter[str] = Counter()
        read: list[tuple[zipfile.ZipInfo, _Xml]] = []
        tags = said = 0
        budget = Budget(MAX_BYTES, each=MAX_XML)
        try:
            for part in parts:
                if part.is_dir():
                    continue
                if _xml(part):
                    body = budget.read(z, part)
                    tags += body.count(b"<")
                    if tags > MAX_TAGS:
                        raise Unreadable("size")
                    read.append((part, x := _Xml(body, MAX_SAID - said)))
                    said += x.said
                    if x.drawn:
                        unread["image"] += x.drawn
                elif not _HARMLESS.search(part.filename):
                    kinds = (k for p, k in _UNREAD if p.search(part.filename))
                    unread[next(kinds, "file")] += 1
            if any(p.filename == "META-INF/manifest.xml" and x.encrypted for p, x in read):
                raise Unreadable("password")
            texts = [t for _, x in read for t in x.texts()]
            new = change(list(texts))
            if len(new) != len(texts):
                raise ValueError("a change keeps the number of the texts")
            if new == texts:
                return Document(data, texts, unread)
            left = iter(new)
            changed = {
                part.filename: x.write([next(left) for _ in x.texts()], values) for part, x in read
            }
            _gone(changed, texts, new, values)
            return Document(_zipped(z, parts, changed), texts, unread)
        except TooLarge as e:
            raise Unreadable("size") from e
        except (InflateError, zipfile.BadZipFile, EOFError, OSError) as e:
            raise Unreadable("damaged") from e


def _gone(parts: dict[str, bytes], old: list[str], new: list[str], values: Values) -> None:
    """Look for what was taken away in every part of the new document, wherever it may be.

    Raises:
        Unreadable: Some of it is still there, in a place that was not read.
    """
    before, now = "\n".join(old), "\n".join(new)
    taken = [
        v
        for v in (values.get(t, "") for t in set(TOKEN.findall(now)) - set(TOKEN.findall(before)))
        if len(v) >= _LONG and v not in now
    ]
    if not taken:
        return
    for body in parts.values():
        text = html.unescape(body.decode("utf-8", "replace"))
        if whole_in(text, taken):
            raise Unreadable("layout")


_LONG = 4


def _zipped(z: zipfile.ZipFile, parts: list[zipfile.ZipInfo], changed: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    budget = Budget(MAX_BYTES)
    with zipfile.ZipFile(out, "w") as new:
        for part in parts:
            # The small picture of the first page shows the words that were there.
            if _SMALL.search(part.filename):
                body = _BLANK if part.filename.lower().endswith((".jpeg", ".jpg")) else b""
            else:
                body = changed.get(part.filename)
                body = budget.read(z, part) if body is None else body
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
    fixed: bool = False
    """Words that can be read and not changed: a formula, a note for programmers."""


class _Xml:
    """A part of an archive: its texts, and where they are."""

    def __init__(self, data: bytes, most: int = MAX_SAID) -> None:
        """Find the texts.

        Args:
            data: The part.
            most: The words in attributes and in formulas it may have.

        Raises:
            Unreadable: It is damaged, or written in a way that cannot be changed.
        """
        self.data = data
        self.encoding = self._check(data)
        text = data.decode(self.encoding)
        self.tokens = _TOKENS.findall(text)
        if "\x00" in text or "".join(self.tokens) != text:
            raise Unreadable("damaged")
        self.encrypted = False
        self.drawn = 0
        """Pictures written in it as letters."""
        self.groups: list[list[_Piece]] = []
        self.said, self._most = 0, most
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
        if data[:2] in {b"<\x00", b"\x00<"}:  # the same without its mark, as the parser reads it
            return "utf-16-le" if data[:1] == b"<" else "utf-16-be"
        m = _ENCODING.match(data.removeprefix(b"\xef\xbb\xbf"))
        said = m[1].decode().lower() if m else "utf-8"
        return "utf-8" if said in {"utf8", "us-ascii", "ascii"} else said

    def _find(self) -> None:
        together: list[list[_Piece]] = []
        field: list[_Piece] = []
        inside = ""
        for at, token in enumerate(self.tokens):
            if token.startswith("<![CDATA["):
                if token[9:-3].strip():
                    self._add(together, _Piece(at, token[9:-3], cdata=True))
                continue
            if token.startswith("<!--"):
                if token[4:-3].strip():
                    self.groups.append([_Piece(at, html.unescape(token[4:-3]), fixed=True)])
                continue
            if token.startswith(("<!", "<?")):
                continue
            if not token.startswith("<"):
                # Spaces between the pieces of a text are part of it, those between tags are not.
                if inside == "instrText":
                    field.append(_Piece(at, html.unescape(token)))
                elif inside == "binData":
                    self.drawn += 1
                elif inside:
                    self._formula(at, token)
                elif token.strip() or together:
                    self._add(together, _Piece(at, html.unescape(token)))
                continue
            m = _NAME.match(token)
            name = m[1] if m else ""
            if token.startswith("</"):
                inside = "" if name == inside else inside
                if name == "p" and field:
                    self._close(field)
                    field = []
                if name in _TOGETHER and together:
                    self._close(together.pop())
                continue
            self.encrypted = self.encrypted or name == "encryption-data"
            self._attributes(at, name, token)
            if name == "fldChar" and field:  # one field ends, or its result begins
                self._close(field)
                field = []
            if token.endswith("/>"):
                if together and name in {"br", "cr", "tab", "line-break", "s"}:
                    together[-1].append(_Piece(-1, "\t" if name == "tab" else "\n"))
                continue
            inside = name if name in _CODE or name == "binData" else inside
            if name in _TOGETHER:
                together.append([])
        for left in [*together, field]:
            self._close(left)

    def _formula(self, at: int, token: str) -> None:
        """The words in quotes of a formula can change; the rest can only be read."""
        rest, last = [], 0
        text = token.replace("&quot;", '"')
        found = _QUOTED.finditer(text) if len(text) == len(token) <= MAX_FORMULA else ()
        for m in found:
            if m[1].strip() and m[2]:
                self._count()
                words = html.unescape(m[1])
                self.groups.append([_Piece(at, words, m.start(1), m.end(1))])
                rest.append(text[last : m.start()])
                last = m.end()
        rest.append(text[last:])
        self.groups.append([_Piece(at, html.unescape(" ".join(rest)), fixed=True)])

    def _add(self, together: list[list[_Piece]], piece: _Piece) -> None:
        if together:
            together[-1].append(piece)
        else:
            self.groups.append([piece])

    def _close(self, group: list[_Piece]) -> None:
        if any(p.at >= 0 and p.text.strip() for p in group):
            self.groups.append(group)

    def _count(self) -> None:
        self.said += 1
        if self.said > self._most:
            raise Unreadable("size")

    def _attributes(self, at: int, element: str, token: str) -> None:
        for m in _ATTRIBUTE.finditer(token):
            if "xmlns" in m[1]:
                continue
            value = html.unescape(m[3][1:-1])
            if m[2] in {"href", "Target"}:
                wanted = _LINK.match(value) is not None
            else:
                wanted = (
                    m[2] in _SAID
                    or (m[2] in _VALUES and value[:1].isdigit())
                    or (m[2] in {"val", "value"} and element in _SETTINGS)
                    or "@" in value
                    or (not _LOOK.match(m[2]) and _SEVERAL.search(value) and _LETTER.search(value))
                )
            if wanted and value.strip():
                self._count()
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

    def write(self, texts: list[str], values: Values | None = None) -> bytes:
        """The part with other texts.

        Args:
            texts: As many as :meth:`texts` gave.
            values: What changed, when it is known.

        Returns:
            Its bytes; the very same ones when nothing changed.

        Raises:
            Unreadable: A text that cannot change did.
        """
        tokens = list(self.tokens)
        attributes: dict[int, list[tuple[int, int, str]]] = {}
        for group, new in zip(self.groups, texts, strict=True):
            old = [p.text for p in group]
            if "".join(old) == new:
                continue
            if group[0].fixed:
                raise Unreadable("layout")
            for piece, text in zip(group, spread(old, new, values), strict=True):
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
