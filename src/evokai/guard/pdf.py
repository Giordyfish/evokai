"""The texts of a PDF changed in place: only the changed words are drawn again.

A PDF carries just the letters it uses, so a changed piece is written with one of the standard
fonts, the closest to the one it had, in the same place, size and color, made narrower when it would
run into what follows. What is beside the pages is changed too: the author, links, comments, form
fields and the words for screen readers.

At the end the new file is read again. A value that is still there (some programs draw pages in ways
that cannot be changed) makes the file :class:`~evokai.guard.texts.Unreadable`: it never passes for
done.
"""

from __future__ import annotations

import ctypes
import html
import io
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pypdf
import pypdfium2 as pdfium
import pypdfium2.raw as raw
from pypdf.errors import PyPdfError
from pypdf.generic import (
    ArrayObject,
    ByteStringObject,
    DictionaryObject,
    IndirectObject,
    StreamObject,
    TextStringObject,
)

from evokai.guard import pdf_forms
from evokai.guard.texts import Document, Unreadable, Values, counts, operations, removed, spread

MAX_PAGES = 2000
_DAMAGED = (PyPdfError, KeyError, ValueError, TypeError, AttributeError, RecursionError)
_ONE = threading.Lock()
"""PDFium works on one document at a time: two threads in it end the program."""
_WORDS = frozenset(
    "/Author /Title /Subject /Keywords /Contents /RC /V /DV /TU /URI /Alt /ActualText /E /T /F /UF "
    "/Desc /Name /Reason /Location /ContactInfo /Opt".split()
)
"""Where a PDF keeps words outside its pages."""
_NOT_FACTS = frozenset({"/CreationDate", "/ModDate", "/Trapped"})
"""What a file says of itself in no words."""
_FIXED, _SERIF, _ITALIC = 1, 2, 64
_BOLD = 600
_THIN = 0.75
_ALONE = 0.5
"""A picture this large, in parts of the page, is the page itself: a scan."""
_RUN = 4
"""Letters in a row the PDF draws and does not name: fewer are signs, more are words."""
_FEW, _LINES = 40, 400
"""A page with fewer letters than this and more lines than that may have its words drawn."""
_REVISIONS = 3
"""Older versions of itself a file may keep, that are read."""


@dataclass
class _Piece:
    """A text of a page, as the program that made the PDF drew it; or the space between two."""

    text: str
    object: Any = None
    left: float = 0
    bottom: float = 0
    right: float = 0
    top: float = 0


@dataclass
class _Page:
    pieces: list[_Piece] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(p.text for p in self.pieces)


def rewrite(
    data: bytes, change: Callable[[list[str]], list[str]], values: Values | None = None
) -> Document:
    """Change the texts of a PDF.

    Args:
        data: The file.
        change: What to do with its texts.
        values: What the change puts or takes, placeholder to value, when it is known.

    Returns:
        The document.
    """
    with _ONE:
        return _rewritten(data, change, values or {})


def _rewritten(data: bytes, change: Callable[[list[str]], list[str]], values: Values) -> Document:
    open_, unseen = _flat(data)
    texts, count, unread = _texts(open_)
    if unseen:
        unread["page"] += unseen
    # They go only with the file as it is: a changed one is written again without them.
    texts += _older(data, texts)
    new = change(list(texts))
    if len(new) != len(texts):
        raise ValueError("a change keeps the number of the texts")
    if new == texts:
        return Document(data, texts, unread)
    try:
        done = _changed(open_, texts, new, count, values, own=True)
    except Unreadable:
        # A font can have letters and not say which they are: then the whole piece changes.
        done = _changed(open_, texts, new, count, values, own=False)
    return Document(done, texts, unread)


def _open(data: bytes) -> Any:
    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        why = "password" if raw.FPDF_GetLastError() == raw.FPDF_ERR_PASSWORD else "damaged"
        raise Unreadable(why) from e


def _texts(data: bytes) -> tuple[list[str], int, Counter[str]]:
    """The texts of a PDF: a page each, then what is beside the pages.

    Returns:
        Them, how many the pages are, and what was not read.

    Raises:
        Unreadable: It is too long, or damaged.
    """
    unread: Counter[str] = Counter()
    pdf = _open(data)
    try:
        if len(pdf) > MAX_PAGES:
            raise Unreadable("size")
        pages = [_read(pdf[i], unread).text for i in range(len(pdf))]
    except pdfium.PdfiumError as e:
        raise Unreadable("damaged") from e
    finally:
        pdf.close()
    return pages + _beside(_reader(data), unread), len(pages), unread


def _changed(
    data: bytes, texts: list[str], new: list[str], pages: int, values: Values, *, own: bool
) -> bytes:
    pdf = _open(data)
    try:
        for i in range(pages):
            if texts[i] != new[i]:
                page = pdf[i]
                _write(pdf, page, _read(page, Counter()), new[i], values, own)
        out = io.BytesIO()
        pdf.save(out, flags=raw.FPDF_NO_INCREMENTAL | raw.FPDF_REMOVE_SECURITY)
    except pdfium.PdfiumError as e:
        raise Unreadable("damaged") from e
    finally:
        pdf.close()
    done = _said(out.getvalue(), dict(zip(texts[pages:], new[pages:], strict=True)))
    _check(done, texts, new, pages, values)
    return done


def _flat(data: bytes) -> tuple[bytes, int]:
    """Put the drawings of the pages in the pages, with those of fields, notes and stamps.

    Returns:
        The file, the same when it has none or when they cannot be moved, and how many of them
        nobody can read.

    Raises:
        Unreadable: The file is damaged.
    """
    reader = _reader(data)
    try:
        notes = pdf_forms.beside(reader)
    except _DAMAGED as e:
        raise Unreadable("damaged") from e
    try:
        writer = pypdf.PdfWriter(clone_from=reader)
        any_, unseen = pdf_forms.flat(writer)
        if not any_:
            return data, 0
        out = io.BytesIO()
        writer.write(out)
    except _DAMAGED:
        return data, notes
    return out.getvalue(), unseen


def _older(data: bytes, texts: list[str]) -> list[str]:
    """What the older versions of a PDF, kept in it when it was changed, have and it has not.

    Returns:
        Their lines.
    """
    ends = [m.end() for m in re.finditer(rb"%%EOF", data)][:-1]
    lines: dict[str, None] = {}
    for end in ends[-_REVISIONS:]:
        try:
            old, _, _ = _texts(data[:end])
        except Unreadable:  # the first part of a file made to be read while it arrives
            continue
        lines |= dict.fromkeys(line for text in old for line in text.split("\n") if line.strip())
    now = {line for text in texts for line in text.split("\n")}
    return [line for line in lines if line not in now]


# The pages


def _read(page: Any, unread: Counter[str]) -> _Page:
    words = page.get_textpage()
    read = _Page()
    area = max(1.0, page.get_width() * page.get_height())
    before: _Piece | None = None
    lines = 0
    for found in page.get_objects(max_depth=8):
        if found.type == raw.FPDF_PAGEOBJ_PATH:
            lines += max(0, raw.FPDFPath_CountSegments(found.raw))
        if found.type == raw.FPDF_PAGEOBJ_IMAGE:
            left, bottom, right, top = found.get_bounds()
            whole = (right - left) * (top - bottom) > _ALONE * area
            unread["page" if whole else "image"] += 1
        if found.type != raw.FPDF_PAGEOBJ_TEXT:
            continue
        text = _text(found, words)
        if not text:
            continue
        piece = _Piece(text, found, *found.get_bounds())
        if before is not None:
            between = _between(before, piece)
            if between:
                read.pieces.append(_Piece(between))
        read.pieces.append(piece)
        before = piece
    drawn = lines > _LINES and len(re.sub(r"\s", "", read.text)) < _FEW
    if drawn or _unnamed(words):
        unread["page"] += 1
    words.close()
    return read


def _unnamed(words: Any) -> bool:
    """Whether a page has words it draws without saying which letters they are.

    Returns:
        True when it does: what is read there is not what is seen.
    """
    run = 0
    for i in range(raw.FPDFText_CountChars(words.raw)):
        if raw.FPDFText_HasUnicodeMapError(words.raw, i) == 1:
            run += 1
            if run >= _RUN:
                return True
        elif not raw.FPDFText_IsGenerated(words.raw, i):
            run = 0
    return False


def _text(found: Any, words: Any) -> str:
    size = raw.FPDFTextObj_GetText(found.raw, words.raw, None, 0)
    if size <= 2:
        return ""
    buffer = ctypes.create_string_buffer(size)
    raw.FPDFTextObj_GetText(
        found.raw, words.raw, ctypes.cast(buffer, ctypes.POINTER(raw.FPDF_WCHAR)), size
    )
    return buffer.raw[: size - 2].decode("utf-16-le", "replace").replace("\x00", "")


def _between(a: _Piece, b: _Piece) -> str:
    """What stands between two pieces: nothing, a space or a new line.

    Returns:
        It.
    """
    height = max(a.top - a.bottom, b.top - b.bottom, 1.0)
    together = min(a.top, b.top) - max(a.bottom, b.bottom)
    if together < 0.2 * min(a.top - a.bottom, b.top - b.bottom):
        return "\n"
    gap = b.left - a.right
    if gap > 1.2 * height or gap < -height:  # another cell, or another column
        return "\t"
    if a.text[-1].isspace() or b.text[0].isspace():
        return ""
    return " " if gap > 0.15 * height else ""


def _write(pdf: Any, page: Any, read: _Page, new: str, values: Values, own: bool) -> None:
    texts = spread([p.text for p in read.pieces], new, values)
    at = {_address(raw.FPDFPage_GetObject(page.raw, i)): i for i in range(_count(page))}
    # From the last, so that the places of those before stay good.
    for i in range(len(texts) - 1, -1, -1):
        piece, text = read.pieces[i], texts[i]
        if text == piece.text:
            continue
        if piece.object is None:
            if text.strip():  # a value cannot begin in a space between two texts
                raise Unreadable("layout")
            continue
        place = at.get(_address(piece.object.raw))
        if place is None:
            raise Unreadable("layout")
        if text.strip():
            _draw(
                pdf,
                page,
                piece,
                text,
                _room(read, texts, i, page.get_width()),
                place,
                values if own else None,
            )
        page.remove_obj(piece.object)
        piece.object.close()
    page.gen_content()


def _count(page: Any) -> int:
    return raw.FPDFPage_CountObjects(page.raw)


def _address(pointer: Any) -> int | None:
    return ctypes.cast(pointer, ctypes.c_void_p).value


def _room(read: _Page, texts: list[str], i: int, width: float) -> tuple[float, float]:
    """How far to the right a piece may go.

    Returns:
        To the end of what was there and is not any more, and to the next text of the line (or to
        the edge of the page).
    """
    piece = read.pieces[i]
    end, limit = piece.right, width - 18
    for j, (other, text) in enumerate(zip(read.pieces, texts, strict=True)):
        if other.object is None or j == i or other.left < piece.right - 1:
            continue
        middle = (other.bottom + other.top) / 2
        if piece.bottom < middle < piece.top and text.strip():
            limit = min(limit, other.left - 1)
    for other, text in zip(read.pieces[i + 1 :], texts[i + 1 :], strict=True):
        if other.object is not None:
            if text.strip() or _between(piece, other) == "\n":
                break
            end = max(end, other.right)
    return min(end, max(limit, piece.right)), limit


def _runs(old: str, new: str, values: Values | None) -> list[tuple[str, bool]]:
    """A new text in parts: those of the old one, whose letters the PDF has, and the others.

    Returns:
        Each part, and whether the font of the old text can write it.
    """
    if values is None:
        return [(new, False)]
    return [
        (new[c:d], kind == "equal") for kind, _, _, c, d in operations(old, new, values) if c < d
    ]


def _draw(
    pdf: Any,
    page: Any,
    piece: _Piece,
    text: str,
    room: tuple[float, float],
    place: int,
    own: Values | None,
) -> None:
    """Write a text in the place of another.

    Raises:
        Unreadable: The standard fonts have no such letters.
    """
    old = piece.object
    size = ctypes.c_float()
    raw.FPDFTextObj_GetFontSize(old.raw, size)
    color = tuple(ctypes.c_uint() for _ in range(4))
    colored = raw.FPDFPageObj_GetFillColor(old.raw, *color)
    matrix = old.get_matrix()
    drawn, end = [], 0.0
    for part, same in _runs(piece.text, text.replace("\r", "").replace("\n", " "), own):
        if same:
            font = raw.FPDFTextObj_GetFont(old.raw)
            new = raw.FPDFPageObj_CreateTextObj(pdf.raw, font, size.value or 1)
        else:
            try:
                part.encode("cp1252")
            except UnicodeEncodeError as e:
                raise Unreadable("letters") from e
            new = raw.FPDFPageObj_NewTextObj(pdf.raw, _font(old).encode(), size.value or 1)
        wide = ctypes.create_string_buffer((part + "\0").encode("utf-16-le"))
        if not new or not raw.FPDFText_SetText(
            new, ctypes.cast(wide, ctypes.POINTER(raw.FPDF_WCHAR))
        ):
            raise Unreadable("letters")
        if colored:
            raw.FPDFPageObj_SetFillColor(new, *color)
        raw.FPDFTextObj_SetTextRenderMode(new, raw.FPDFTextObj_GetTextRenderMode(old.raw))
        raw.FPDFPage_InsertObjectAtIndex(page.raw, new, place + 1 + len(drawn))
        drawn.append((new, end))
        end += _width(new, part, size.value or 1)
    wide_ = end * abs(matrix.a)
    level = abs(matrix.b) < abs(matrix.a)
    narrow = 1.0
    if level and matrix.a > 0 and wide_ > room[0] - piece.left > 0:
        # As wide as what it replaces; past it, when the letters would be too thin to read.
        narrow = (room[0] - piece.left) / wide_
        if narrow < _THIN and room[1] > room[0]:
            narrow = min(_THIN, (room[1] - piece.left) / wide_)
    for new, start in drawn:
        placed = pdfium.PdfMatrix(narrow, 0, 0, 1, start * narrow, 0).multiply(matrix)
        raw.FPDFPageObj_SetMatrix(new, placed.to_raw())


def _width(new: Any, text: str, size: float) -> float:
    """How much room a text takes, before it is put in its place.

    Returns:
        Its width. Spaces at its ends, which draw nothing, are counted.
    """
    edges = [ctypes.c_float() for _ in range(4)]
    raw.FPDFPageObj_GetBounds(new, *edges)
    width = edges[2].value if text.strip() else 0.0
    return width + 0.26 * size * (len(text) - len(text.rstrip()))


def _font(old: Any) -> str:
    font = raw.FPDFTextObj_GetFont(old.raw)
    flags = max(0, raw.FPDFFont_GetFlags(font)) if font else 0
    name = ""
    if font:
        size = raw.FPDFFont_GetBaseFontName(font, None, 0)
        buffer = ctypes.create_string_buffer(max(1, size))
        raw.FPDFFont_GetBaseFontName(font, buffer, size)
        name = buffer.value.decode("utf-8", "replace").lower()
    bold = "bold" in name or (font and raw.FPDFFont_GetWeight(font) >= _BOLD)
    italic = bool(flags & _ITALIC) or "italic" in name or "oblique" in name
    if flags & _FIXED or "courier" in name or "mono" in name:
        family, slant = "Courier", "Oblique"
    elif (
        flags & _SERIF or "times" in name or "serif" in name.replace("sans", "") or "roman" in name
    ):
        look = ("Bold" if bold else "") + ("Italic" if italic else "")
        return f"Times-{look or 'Roman'}"
    else:
        family, slant = "Helvetica", "Oblique"
    look = ("Bold" if bold else "") + (slant if italic else "")
    return f"{family}-{look}" if look else family


# Beside the pages


def _reader(data: bytes) -> pypdf.PdfReader:
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise Unreadable("password")
        _ = reader.trailer["/Root"]
    except (PyPdfError, KeyError, ValueError, TypeError, RecursionError) as e:
        raise e if isinstance(e, Unreadable) else Unreadable("damaged") from e
    return reader


def _holders(start: Any) -> Iterator[DictionaryObject]:
    """Every dictionary of the file that can be reached.

    Yields:
        Each once.
    """
    seen: set[int] = set()
    left: list[Any] = [start]
    while left:
        at = left.pop()
        if isinstance(at, IndirectObject):
            if at.idnum in seen:
                continue
            seen.add(at.idnum)
            at = at.get_object()
        if isinstance(at, DictionaryObject):
            yield at
            left.extend(at.values())
        elif isinstance(at, ArrayObject):
            left.extend(at)


def _word(value: Any) -> str | None:
    value = value.get_object() if isinstance(value, IndirectObject) else value
    if isinstance(value, TextStringObject):
        return str(value)
    if isinstance(value, ByteStringObject):
        return bytes(value).decode("latin-1")
    return None


def _words(holder: DictionaryObject, facts: Any) -> Iterator[tuple[Any, Any, str]]:
    """The words a dictionary holds, also in its lists.

    Args:
        holder: The dictionary.
        facts: The one with what the file says of itself, where every name is good.

    Yields:
        What holds each, where, and the word.
    """
    for key, value in list(holder.items()):
        if key not in _WORDS and (holder is not facts or key in _NOT_FACTS):
            continue
        left = [(holder, key, value, 0)]
        while left:
            at, where, it, deep = left.pop()
            it = it.get_object() if isinstance(it, IndirectObject) else it
            if isinstance(it, ArrayObject) and deep < 3:
                left += [(it, i, v, deep + 1) for i, v in enumerate(it)]
            elif (word := _word(it)) is not None:
                yield at, where, word


def _facts(metadata: Any) -> list[str]:
    """The words of a file's XML about itself: the author, the title, the programs.

    Returns:
        Them.
    """
    found = metadata.get_object()
    if not isinstance(found, StreamObject):
        return []
    text = found.get_data().decode("utf-8", "replace")
    said = [*re.findall(r">([^<>]+)<", text), *re.findall(r"=\s*[\"']([^\"'<>]+)[\"']", text)]
    return [html.unescape(w).strip() for w in said if w.strip()]


def _beside(reader: pypdf.PdfReader, unread: Counter[str]) -> list[str]:
    texts: dict[str, None] = {}
    try:
        info = reader.trailer.get("/Info")
        facts = info.get_object() if info is not None else None
        for holder in _holders(reader.trailer):
            if "/EF" in holder or "/XFA" in holder:
                unread["file"] += 1
            if "/Metadata" in holder:
                # Taken out as soon as anything changes: see _said.
                texts |= dict.fromkeys(_facts(holder["/Metadata"]))
            texts |= {word: None for _, _, word in _words(holder, facts) if word.strip()}
    except (PyPdfError, ValueError, TypeError, AttributeError, RecursionError) as e:
        raise Unreadable("damaged") from e
    return list(texts)


def _said(data: bytes, said: dict[str, str]) -> bytes:
    """Write what is beside the pages. What nothing uses any more is left out of the new file.

    Returns:
        The file.

    Raises:
        Unreadable: The file is damaged.
    """
    try:
        writer = pypdf.PdfWriter(clone_from=_reader(data))
        facts = writer._info.get_object() if writer._info is not None else None
        for root in (writer.root_object, facts):
            for holder in _holders(root):
                # The same facts as the author and the title, a second time and in XML.
                holder.pop("/Metadata", None)
                for at, where, word in _words(holder, facts):
                    if said.get(word, word) != word:
                        at[where] = TextStringObject(said[word])
        out = io.BytesIO()
        writer.write(out)
    except (PyPdfError, ValueError, TypeError, AttributeError, RecursionError) as e:
        raise Unreadable("damaged") from e
    return out.getvalue()


def _check(data: bytes, old: list[str], new: list[str], pages: int, values: Values) -> None:
    """Read the new file: what was taken away is not in it, and nothing else is missing.

    Raises:
        Unreadable: It is not so.
    """
    now, count, _ = _texts(data)
    if count != pages:
        raise Unreadable("damaged")

    def bare(text: str) -> str:
        return re.sub(r"\s", "", text)

    for was, should, is_ in zip(old[:pages], new[:pages], now[:pages], strict=True):
        if was != should and bare(should) != bare(is_):
            raise Unreadable("layout")
    everything = bare("\n".join(now))
    expected = bare("\n".join(new))
    gone = {bare(w) for a, b in zip(old, new, strict=True) if a != b for w in removed(a, b, values)}
    left, may = counts(everything, gone), counts(expected, gone)
    if any(left[w] > may[w] for w in gone):
        raise Unreadable("layout")
