"""Drawings inside a PDF page (form XObjects) put in the page itself, to change their texts.

Some programs, those of a Mac above all, draw a whole page as a drawing that the page calls.
"""

from __future__ import annotations

from typing import Any

import pypdf
from pypdf.generic import (
    ContentStream,
    DictionaryObject,
    FloatObject,
    NameObject,
    StreamObject,
)

_DEEP = 8
_MANY = 2000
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


class _Page:
    """A page being written again."""

    def __init__(self, writer: pypdf.PdfWriter, resources: DictionaryObject) -> None:
        self.writer = writer
        self.resources = resources
        self.forms = 0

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
        if deep > _DEEP or self.forms > _MANY:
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


def flat(writer: pypdf.PdfWriter) -> bool:
    """Put every drawing of the pages in its page.

    Args:
        writer: The PDF; it is changed.

    Returns:
        Whether there was any.
    """
    any_ = False
    for page in writer.pages:
        resources = _get(page, "/Resources")
        listed = _get(resources, "/XObject")
        if listed is None or not any(_form(resources, name) is not None for name in listed):
            continue
        # Pages may share what they list: each has its own before it is added to.
        mine = DictionaryObject(resources)
        for kind in set(_NAMED.values()):
            if (found := _get(resources, kind)) is not None:
                mine[NameObject(kind)] = DictionaryObject(found)
        page[NameObject("/Resources")] = mine
        content = page.get_contents()
        if content is None:
            continue
        into, out = _Page(writer, mine), []
        for operands, operator in content.operations:
            form = _form(mine, operands[0]) if operator == b"Do" and operands else None
            out += [(operands, operator)] if form is None else into.inside(form, mine, 1)
        content.operations = out
        page.replace_contents(content)
        any_ = True
    return any_
