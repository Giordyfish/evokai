"""Drawings inside a PDF page (form XObjects) put in the page itself, to change their texts.

Some programs, those of a Mac above all, draw a whole page as a drawing that the page calls. The
fields of a form, the notes and the stamps are drawings too, beside the page: what a person sees of
them is there, and not in their value.
"""

from __future__ import annotations

import re
from typing import Any

import pypdf
from pypdf.errors import LimitReachedError
from pypdf.generic import (
    ArrayObject,
    ContentStream,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    StreamObject,
)

_DEEP = 8
_MANY = 2000
MAX_BYTES = 50_000_000
"""What the drawings put in one page may hold: one is written again as often as it is called."""
MAX_CALLS = 200_000
"""How many drawings a file may draw, counting those inside others each time. A page that calls one
for every point of a chart has thousands; eight drawings that call each other forty times have
millions of millions, and no program ends reading them."""
MAX_DRAWN = 400_000_000
"""What all of them may hold, counted the same way."""
MAX_NESTED = 30
_NAMED = {
    b"Tf": "/Font", b"Do": "/XObject", b"gs": "/ExtGState", b"cs": "/ColorSpace",
    b"CS": "/ColorSpace", b"scn": "/Pattern", b"SCN": "/Pattern", b"sh": "/Shading",
    b"BDC": "/Properties", b"DP": "/Properties",
}  # fmt: skip
"""The operators that call something by its name, and where the name is listed."""


def _get(holder: Any, key: str) -> Any:
    value = holder.get(key) if isinstance(holder, DictionaryObject) else None
    return value.get_object() if value is not None else None


def _form(resources: Any, name: Any) -> StreamObject | None:
    found = _get(_get(resources, "/XObject"), name)
    return found if isinstance(found, StreamObject) and found.get("/Subtype") == "/Form" else None


class TooMany(ValueError):
    """Drawings that call each other without end, or that hold too much."""


_CALL = re.compile(rb"/([^\x00\s/<>\[\](){}%]{1,200})\s{1,20}Do(?![^\x00\s/<>\[\](){}%])")
_DO = re.compile(rb"(?<![^\x00\s/<>\[\](){}%])Do(?![^\x00\s/<>\[\](){}%])")
_CODE = re.compile(rb"#([0-9A-Fa-f]{2})")


def opened(stream: StreamObject) -> bytes:
    """What a stream holds, without keeping it in memory.

    Args:
        stream: The stream.

    Returns:
        Its bytes.
    """
    kept = getattr(stream, "decoded_self", None)
    data = stream.get_data()
    if kept is None and hasattr(stream, "decoded_self"):
        stream.decoded_self = None
    return data


class _Calls:
    """How much the pages of a PDF draw, counted without drawing it."""

    def __init__(self) -> None:
        self.known: dict[tuple[int, int], tuple[int, int]] = {}
        self.open: set[tuple[int, int]] = set()
        self.kept: list[Any] = []
        """The objects counted: one that goes would leave its number to another."""
        self.left = MAX_DRAWN

    def of(self, data: bytes, resources: Any, deep: int) -> tuple[int, int]:
        """Count what a page or a drawing draws.

        Returns:
            The drawings, each as often as it is called, and their bytes.

        Raises:
            TooMany: There is no end to them.
        """
        self.left -= len(data)
        if deep > MAX_NESTED or self.left < 0:
            raise TooMany("drawings inside drawings")
        names: dict[bytes, int] = {}
        for m in _CALL.finditer(data):
            names[m[1]] = names.get(m[1], 0) + 1
        other = len(_DO.findall(data)) - sum(names.values())
        calls, size = 0, len(data)
        for raw, times in names.items():
            name = _CODE.sub(lambda m: bytes([int(m[1], 16)]), raw).decode("utf-8", "replace")
            a, b = self._form(_form(resources, f"/{name}"), resources, deep)
            calls, size = calls + a * times, size + b * times
        if other > 0:  # called in a way not seen above: each may be the longest there is
            listed = _get(resources, "/XObject")
            all_ = [self._form(_form(resources, n), resources, deep) for n in listed or ()]
            calls += other * max((a for a, _ in all_), default=0)
            size += other * max((b for _, b in all_), default=0)
        if calls > MAX_CALLS or size > MAX_DRAWN:
            raise TooMany("drawings inside drawings")
        return calls, size

    def _form(self, form: StreamObject | None, outer: Any, deep: int) -> tuple[int, int]:
        if form is None:
            return 0, 0
        own = _get(form, "/Resources")
        resources = outer if own is None else own
        key = id(form), id(resources)
        if key in self.open:
            raise TooMany("a drawing draws itself")
        if key not in self.known:
            self.kept += [form, resources]
            self.open.add(key)
            calls, size = self.of(opened(form), resources, deep + 1)
            self.open.discard(key)
            self.known[key] = calls + 1, size
        return self.known[key]


def bounded(reader: pypdf.PdfReader) -> None:
    """See that the drawings of a PDF have an end, before a program that draws them opens it.

    Args:
        reader: The PDF.

    Raises:
        TooMany: They have none, or they hold too much.
    """
    calls, drawn, size = _Calls(), 0, 0
    try:
        for page in reader.pages:
            resources = _get(page, "/Resources")
            listed = _get(resources, "/XObject") or ()
            if not any(_form(resources, name) is not None for name in listed):
                continue
            content = _get(page, "/Contents")
            parts = content if isinstance(content, ArrayObject) else [content]
            streams = [p.get_object() for p in parts if p is not None]
            data = b"\n".join(opened(s) for s in streams if isinstance(s, StreamObject))
            a, b = calls.of(data, resources, 0)
            drawn, size = drawn + a, size + b
            if drawn > MAX_CALLS or size > MAX_DRAWN:
                raise TooMany("too many drawings")
    except LimitReachedError as e:
        raise TooMany("a drawing is too long") from e


_HIDDEN, _NOT_SHOWN = 2, 32
_SHOWS = frozenset({b"Tj", b"TJ", b"'", b'"', b"Do", b"INLINE IMAGE"})


def _drawing(note: DictionaryObject) -> StreamObject | None:
    """How a field, a note or a stamp looks now.

    Returns:
        Its drawing, or None when it has none.
    """
    found = _get(_get(note, "/AP"), "/N")
    if isinstance(found, DictionaryObject) and not isinstance(found, StreamObject):
        found = _get(found, str(_get(note, "/AS")))
    return found if isinstance(found, StreamObject) else None


def _notes(page: Any) -> list[tuple[DictionaryObject, StreamObject]]:
    listed = _get(page, "/Annots")
    notes = [n.get_object() for n in listed] if isinstance(listed, ArrayObject) else []
    drawn = ((n, _drawing(n)) for n in notes if isinstance(n, DictionaryObject))
    return [(n, look) for n, look in drawn if look is not None]


def _said(note: DictionaryObject) -> bool:
    """Whether a field or a note has its words outside its drawing too.

    Returns:
        True when it does.
    """
    return any(_get(at, k) for at in (note, _get(note, "/Parent")) for k in ("/V", "/Contents"))


def beside(reader: pypdf.PdfReader) -> int:
    """How many pages have fields, notes or stamps that are drawn.

    Args:
        reader: The PDF.

    Returns:
        The count.
    """
    return sum(bool(_notes(page)) for page in reader.pages)


def _placed(note: DictionaryObject, look: StreamObject) -> list[Any]:
    """Where a drawing goes in its page: its box, turned as it says, fills the note's rectangle.

    Returns:
        The matrix.
    """
    a, b, c, d, e, f = (float(x) for x in _get(look, "/Matrix") or (1, 0, 0, 1, 0, 0))
    box = [float(x) for x in _get(look, "/BBox") or _get(note, "/Rect")]
    corners = [(box[i], box[j]) for i in (0, 2) for j in (1, 3)]
    xs = [a * x + c * y + e for x, y in corners]
    ys = [b * x + d * y + f for x, y in corners]
    rect = [float(x) for x in _get(note, "/Rect")]
    left, right = sorted((rect[0], rect[2]))
    bottom, top = sorted((rect[1], rect[3]))
    wide, high = max(xs) - min(xs), max(ys) - min(ys)
    sx, sy = (right - left) / wide if wide else 1.0, (top - bottom) / high if high else 1.0
    said = (sx, 0, 0, sy, left - min(xs) * sx, bottom - min(ys) * sy)
    return [FloatObject(x) for x in said]


class _Page:
    """A page being written again."""

    def __init__(self, writer: pypdf.PdfWriter, resources: DictionaryObject) -> None:
        self.writer = writer
        self.resources = resources
        self.forms = 0
        self.size = 0
        self.drawn: dict[int, StreamObject] = {}
        """The drawings now in the page."""

    def name(self, kind: str, name: Any, resources: Any) -> Any:
        """Give the page what a drawing calls by a name of its own.

        Returns:
            Its name in the page.
        """
        listed = _get(resources, kind)
        if listed is None or name not in listed:
            return name
        mine = _get(self.resources, kind)
        if mine is None:
            mine = DictionaryObject()
            self.resources[NameObject(kind)] = mine
        new = NameObject(f"{name}-in{self.forms}")
        mine[new] = listed.raw_get(name)
        return new

    def inside(self, form: StreamObject, outer: Any, deep: int) -> list[tuple[Any, bytes]]:
        """What a drawing draws, for the page to draw it.

        Returns:
            The operations.

        Raises:
            ValueError: Drawings call each other without end.
        """
        self.forms += 1
        self.size += len(form.get_data())
        self.drawn[id(form)] = form
        if deep > _DEEP or self.forms > _MANY or self.size > MAX_BYTES:
            raise ValueError("drawings inside drawings")
        resources = _get(form, "/Resources")
        resources = outer if resources is None else resources
        out: list[tuple[Any, bytes]] = [([], b"q")]
        if (matrix := _get(form, "/Matrix")) is not None:
            out.append((list(matrix), b"cm"))
        if (box := _get(form, "/BBox")) is not None:
            left, bottom, right, top = (float(x) for x in box)
            size = [FloatObject(x) for x in (left, bottom, right - left, top - bottom)]
            out += [(size, b"re"), ([], b"W"), ([], b"n")]
        own = self.forms
        for operands, operator in ContentStream(form, self.writer).operations:
            args = operands
            if operator == b"Do" and args and (deeper := _form(resources, args[0])) is not None:
                out += self.inside(deeper, resources, deep + 1)
                continue
            kind = _NAMED.get(operator)
            if kind is not None and args and resources is not self.resources:
                at = -1 if operator in {b"scn", b"SCN", b"BDC", b"DP"} else 0
                if isinstance(args[at], NameObject):
                    args = list(args)
                    now, self.forms = self.forms, own
                    args[at] = self.name(kind, args[at], resources)
                    self.forms = now
            out.append((args, operator))
        return [*out, ([], b"Q")]


def _shown(look: StreamObject, writer: pypdf.PdfWriter) -> bool:
    return any(op in _SHOWS for _, op in ContentStream(look, writer).operations)


def _with_fonts(look: StreamObject, fonts: Any) -> StreamObject:
    """A field's drawing may use the fonts of the whole form.

    Returns:
        It, with those it does not list itself.
    """
    if not isinstance(fonts, DictionaryObject):
        return look
    own = _get(look, "/Resources") or DictionaryObject()
    listed = DictionaryObject(fonts)
    listed.update(_get(own, "/Font") or {})
    own = DictionaryObject(own)
    own[NameObject("/Font")] = listed
    look[NameObject("/Resources")] = own
    return look


def flat(writer: pypdf.PdfWriter) -> tuple[bool, int]:
    """Put every drawing of the pages in its page, with those of its fields, notes and stamps.

    A field keeps its value and is not drawn a second time.

    Args:
        writer: The PDF; it is changed.

    Returns:
        Whether there was any, and how many that nobody sees have words found nowhere else.
    """
    any_, unseen = False, 0
    drawn: dict[int, StreamObject] = {}
    fonts = _get(_get(_get(writer.root_object, "/AcroForm"), "/DR"), "/Font")
    for page in writer.pages:
        resources = _get(page, "/Resources") or DictionaryObject()
        listed = _get(resources, "/XObject") or DictionaryObject()
        notes = _notes(page)
        if not notes and not any(_form(resources, name) is not None for name in listed):
            continue
        # Pages may share what they list: each has its own before it is added to.
        mine = DictionaryObject(resources)
        for kind in set(_NAMED.values()):
            if (found := _get(resources, kind)) is not None:
                mine[NameObject(kind)] = DictionaryObject(found)
        page[NameObject("/Resources")] = mine
        content = page.get_contents()
        if content is None:
            if not notes:
                continue
            content = ContentStream(None, writer)
        into, out = _Page(writer, mine), []
        for operands, operator in content.operations:
            form = _form(mine, operands[0]) if operator == b"Do" and operands else None
            out += [(operands, operator)] if form is None else into.inside(form, mine, 1)
        over: list[tuple[Any, bytes]] = []
        for note, look in notes:
            how = int(_get(note, "/F") or 0)
            if how & (_HIDDEN | _NOT_SHOWN):
                unseen += _shown(look, writer) and not _said(note)
                drawn[id(look)] = look
            elif _get(note, "/Rect") is not None:
                over += [([], b"q"), (_placed(note, look), b"cm")]
                over += [*into.inside(_with_fonts(look, fonts), mine, 1), ([], b"Q")]
            note.pop("/AP", None)
            if note.get("/Subtype") == "/Widget":
                note[NameObject("/F")] = NumberObject(how | _HIDDEN)
        if over:
            # What the page left open must not move or color what comes after it.
            left = sum((op == b"q") - (op == b"Q") for _, op in out)
            before, after = [([], b"q")] * (1 + max(0, -left)), [([], b"Q")] * (1 + max(0, left))
            out = [*before, *out, *after, *over]
        content.operations = out
        page.replace_contents(content)
        drawn |= into.drawn
        any_ = True
    for form in drawn.values():
        _empty(form)
    return any_, unseen


def _empty(form: StreamObject) -> None:
    """Take away what a drawing draws, now that its pages have it.

    Pages share the lists of their drawings, and a page that does not call one may still name it:
    its words would stay in the file for whoever opens it.
    """
    box = form.get("/BBox")
    form.clear()
    form[NameObject("/Type")] = NameObject("/XObject")
    form[NameObject("/Subtype")] = NameObject("/Form")
    form[NameObject("/BBox")] = box if box is not None else ArrayObject([NumberObject(0)] * 4)
    form._data = b""
    if hasattr(form, "decoded_self"):
        form.decoded_self = None
