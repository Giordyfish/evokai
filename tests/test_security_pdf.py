"""A PDF given to an AI: nothing it keeps aside goes unsaid, and reading it has a limit."""

from __future__ import annotations

import io
import time
from collections.abc import Callable
from typing import Any

import pypdf
import pypdf.generic as g
import pytest
from reportlab.pdfgen import canvas

from evokai.guard import documents, pdf, pdf_forms
from evokai.guard.texts import Unreadable
from tests.test_guard_pdf import MAIL, TOKEN, _all, _letter, _made, hide

name = g.NameObject


def _stream(data: bytes, **keys: Any) -> g.StreamObject:
    out = g.DecodedStreamObject()
    out.set_data(data)
    for key, value in keys.items():
        out[name(f"/{key}")] = value
    return out


def _written(writer: pypdf.PdfWriter) -> bytes:
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _edited(data: bytes, edit: Callable[[pypdf.PdfWriter], None], *, whole: bool = False) -> bytes:
    """A file changed by a program that adds the change at its end, or writes it again."""
    if whole:
        writer = pypdf.PdfWriter(clone_from=io.BytesIO(data))
    else:
        writer = pypdf.PdfWriter(io.BytesIO(data), incremental=True)
    edit(writer)
    return _written(writer)


def _page(text: str) -> Callable[[pypdf.PdfWriter], None]:
    def edit(writer: pypdf.PdfWriter) -> None:
        content = _stream(f"BT /F1 12 Tf 72 700 Td ({text}) Tj ET".encode())
        writer.pages[0][name("/Contents")] = writer._add_object(content)

    return edit


def _hidden(data: bytes) -> bytes:
    done = documents.rewrite("a.pdf", data, hide, {TOKEN: MAIL})
    assert any(MAIL in t for t in done.texts)
    assert MAIL.encode() not in _all(done.data)
    return done.data


# Older versions


def test_what_was_taken_away_many_saves_ago_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    data = _made(lambda page: page.drawString(72, 700, f"mail {MAIL}"))
    for i in range(6):
        data = _edited(data, _page(f"version {i}"))
    done = pdf.rewrite(data, list)
    assert any(MAIL in t for t in done.texts) and not done.unread and done.data is data
    _hidden(data)
    monkeypatch.setattr(pdf, "_REVISIONS", 2)
    done = pdf.rewrite(data, list)
    assert not any(MAIL in t for t in done.texts) and done.unread == {"version": 4}


def test_a_picture_taken_away_and_still_in_the_file_is_said() -> None:
    from tests.test_guard_pdf import Image, ImageReader

    picture = ImageReader(Image.new("RGB", (60, 80), "white"))
    data = _made(lambda page: page.drawImage(picture, 10, 10, 60, 80))
    assert pdf.rewrite(data, list).unread == {"image": 1}
    assert pdf.rewrite(_edited(data, _page("none")), list).unread == {"image": 1}


def test_the_first_part_of_a_file_read_as_it_arrives_is_no_older_version() -> None:
    data = _made(lambda page: page.drawString(72, 700, "words"))
    head, rest = data.split(b"\n", 1)
    data = head + b"\n% << /Linearized 1 >> startxref 0 %%EOF\n" + rest
    assert not pdf.rewrite(data, list).unread


def test_words_that_no_page_calls_any_more_are_said() -> None:
    data = _edited(_made(_letter), _page("other"), whole=True)
    done = pdf.rewrite(data, list)
    assert done.unread == {"version": 1}


# Drawings inside drawings


def _forms(writer: pypdf.PdfWriter, count: int, calls: int, last: bytes) -> g.IndirectObject:
    """Drawings that each call the next one many times."""
    box = g.ArrayObject([g.NumberObject(n) for n in (0, 0, 600, 800)])
    font = g.DictionaryObject({
        name("/Type"): name("/Font"),
        name("/Subtype"): name("/Type1"),
        name("/BaseFont"): name("/Helvetica"),
    })
    fonts = g.DictionaryObject({name("/F1"): font})
    under = None
    for _ in range(count):
        content = last if under is None else b"/X Do " * calls
        listed = g.DictionaryObject({name("/Font"): fonts})
        if under is not None:
            listed[name("/XObject")] = g.DictionaryObject({name("/X"): under})
        form = _stream(content, Subtype=name("/Form"), BBox=box, Resources=listed)
        under = writer._add_object(form)
    assert under is not None
    return under


def _calling(count: int, calls: int, *, content: bytes = b"/X Do") -> bytes:
    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(600, 800)
    form = _forms(writer, count, calls, f"BT /F1 12 Tf 72 700 Td (mail {MAIL}) Tj ET".encode())
    page[name("/Resources")] = g.DictionaryObject({
        name("/XObject"): g.DictionaryObject({name("/X"): form})
    })
    page[name("/Contents")] = writer._add_object(_stream(content))
    return _written(writer)


@pytest.mark.parametrize("content", [b"/X Do", b"/#58 Do", b"/X %c\nDo"])
def test_drawings_that_call_each_other_without_end_are_refused(content: bytes) -> None:
    data = _calling(8, 40, content=content)
    start = time.process_time()
    with pytest.raises(Unreadable, match="size"):
        pdf.rewrite(data, list)
    assert time.process_time() - start < 10


def test_drawings_deep_inside_drawings_are_read() -> None:
    for deep in (2, 8, 12):
        assert any(MAIL in t for t in pdf.rewrite(_calling(deep, 1), list).texts)
    _hidden(_calling(6, 1))
    with pytest.raises(Unreadable):  # never said to be hidden when it is not
        pdf.rewrite(_calling(12, 1), hide, {TOKEN: MAIL})


def test_a_chart_that_draws_its_points_one_by_one_is_read() -> None:
    def chart(page: canvas.Canvas) -> None:
        page.beginForm("point")
        page.circle(0, 0, 2, fill=1)
        page.endForm()
        for i in range(3_000):
            page.saveState()
            page.translate(i % 500, i // 5)
            page.doForm("point")
            page.restoreState()
        page.drawString(72, 700, f"mail {MAIL} and forty letters more or less here")

    done = pdf.rewrite(_made(chart), list)
    assert MAIL in done.texts[0] and not done.unread


def test_what_a_file_may_draw_has_an_end(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pdf, "MAX_DRAWN", 5)

    def lines(page: Any) -> None:
        for i in range(9):
            page.line(0, 0, i, 9)

    with pytest.raises(Unreadable, match="size"):
        pdf.rewrite(_made(lines), list)


@pytest.mark.parametrize("where", ["page", "tree"])
def test_a_page_that_shares_its_drawings_keeps_no_copy(where: str) -> None:
    writer = pypdf.PdfWriter()
    pages = [writer.add_blank_page(600, 800) for _ in range(2)]
    first = _forms(writer, 1, 1, f"BT /F1 12 Tf 72 700 Td (mail {MAIL}) Tj ET".encode())
    other = _forms(writer, 1, 1, b"BT /F1 12 Tf 72 700 Td (nothing here) Tj ET")
    shared = writer._add_object(
        g.DictionaryObject({
            name("/XObject"): g.DictionaryObject({name("/A"): first, name("/B"): other})
        })
    )
    if where == "tree":
        tree: Any = writer.root_object["/Pages"].get_object()
        tree[name("/Resources")] = shared
    for page, call in zip(pages, (b"/A Do", b"/B Do"), strict=True):
        if where == "tree":
            page.pop("/Resources", None)
        else:
            page[name("/Resources")] = shared
        page[name("/Contents")] = writer._add_object(_stream(call))
    now = pdf.rewrite(_hidden(_written(writer)), list).texts
    assert TOKEN in now[0] and "nothing here" in now[1]


def test_what_a_drawing_says_of_itself_is_still_read() -> None:
    def signed(writer: pypdf.PdfWriter) -> None:
        page: Any = writer.pages[0]
        form = page["/Resources"]["/XObject"]["/X"].get_object()
        form[name("/Origin")] = g.DictionaryObject({name("/Title"): g.TextStringObject(MAIL)})

    data = _edited(_calling(1, 1).replace(MAIL.encode(), b"x" * len(MAIL)), signed, whole=True)
    _hidden(data)


# What is beside the pages


def test_a_program_s_own_copy_of_the_document_is_said_and_taken_out() -> None:
    def own(writer: pypdf.PdfWriter) -> None:
        private = writer._add_object(_stream(f"copy of {MAIL}".encode()))
        writer.pages[0][name("/PieceInfo")] = g.DictionaryObject({
            name("/Draw"): g.DictionaryObject({name("/Private"): private})
        })
        facts = _stream(f"<x>{MAIL}</x>".encode())
        writer.root_object[name("/Metadata")] = writer._add_object(facts)

    data = _edited(_made(_letter), own, whole=True)
    assert pdf.rewrite(data, list).unread == {"file": 1}
    _hidden(data)


@pytest.mark.parametrize("key", ["/V", "/RC", "/JS", "/CA"])
def test_words_in_a_field_s_stream_or_script_are_hidden(key: str) -> None:
    def field(writer: pypdf.PdfWriter) -> None:
        said: Any = g.TextStringObject(f"write to {MAIL}")
        if key != "/CA":
            said = writer._add_object(_stream(b"\xfe\xff" + f"write to {MAIL}".encode("utf-16-be")))
        writer.root_object[name("/Own")] = g.DictionaryObject({name(key): said})

    data = _edited(_made(lambda p: p.drawString(72, 700, "words")), field, whole=True)
    now = pdf.rewrite(_hidden(data), list).texts
    assert f"write to {TOKEN}" in now


def test_a_recording_in_a_page_is_said() -> None:
    def sound(writer: pypdf.PdfWriter) -> None:
        box = g.ArrayObject([g.NumberObject(n) for n in (0, 0, 9, 9)])
        note = g.DictionaryObject({name("/Subtype"): name("/Sound"), name("/Rect"): box})
        writer.pages[0][name("/Annots")] = g.ArrayObject([writer._add_object(note)])

    data = _edited(_made(lambda p: p.drawString(72, 700, "words")), sound, whole=True)
    assert pdf.rewrite(data, list).unread == {"media": 1}


def test_a_value_left_in_a_place_nobody_knows_is_not_passed_for_done() -> None:
    def odd(writer: pypdf.PdfWriter) -> None:
        stream = writer._add_object(_stream(f"<x>{MAIL}</x>".encode()))
        writer.root_object[name("/Odd")] = stream

    with pytest.raises(Unreadable, match="layout"):
        pdf.rewrite(_edited(_made(_letter), odd, whole=True), hide, {TOKEN: MAIL})


# Words drawn as shapes


def _shapes(page: canvas.Canvas, rows: int, *, alike: bool, size: float = 9) -> None:
    for row in range(rows):
        x = 72.0
        for i in range(30):
            wide = 5 if alike else 3 + (i * 7 % 5)
            path = page.beginPath()
            path.moveTo(x, 600 - row * 14)
            for k in range(8):
                path.lineTo(x + wide * (k % 2), 600 - row * 14 + size * k / 7)
            path.close()
            page.drawPath(path, fill=1, stroke=0)
            x += wide + 1


def test_a_page_of_outlines_with_real_letters_below_is_not_read() -> None:
    def invoice(page: canvas.Canvas) -> None:
        _shapes(page, 12, alike=False)
        page.drawString(72, 40, "Registered office and number, page 1 of 1, in real letters")

    assert pdf.rewrite(_made(invoice), list).unread == {"page": 1}


def test_a_logo_a_chart_and_letters_over_shapes_ask_nothing() -> None:
    def logo(page: canvas.Canvas) -> None:
        _shapes(page, 1, alike=False)
        page.drawString(72, 300, "a letter with more than forty letters of its own, read whole")

    def chart(page: canvas.Canvas) -> None:
        _shapes(page, 12, alike=True)
        page.drawString(72, 300, "a chart with more than forty letters of its own, read whole")

    def covered(page: canvas.Canvas) -> None:
        _shapes(page, 12, alike=False)
        for row in range(12):
            page.drawString(72, 600 - row * 14, "the same words again for whoever searches " * 2)

    for draw in (logo, chart, covered):
        assert not pdf.rewrite(_made(draw), list).unread


def test_the_cost_of_drawings_is_counted_once_for_each() -> None:
    data = _calling(20, 2)
    with pytest.raises(pdf_forms.TooMany):
        pdf_forms.bounded(pypdf.PdfReader(io.BytesIO(data)))
    pdf_forms.bounded(pypdf.PdfReader(io.BytesIO(_calling(10, 2))))
