"""A PDF: its values hidden and put back in place, beside the pages too, or it is said it cannot be."""

from __future__ import annotations

import io
from collections.abc import Callable

import pypdf
import pypdf.generic
import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from evokai.guard import documents, pdf
from evokai.guard.texts import Unreadable

MAIL = "ada" + "@" + "acme-widgets.com"
TOKEN = "[EMAIL_00000001]"


def hide(texts: list[str]) -> list[str]:
    return [t.replace(MAIL, TOKEN) for t in texts]


def show(texts: list[str]) -> list[str]:
    return [t.replace(TOKEN, MAIL) for t in texts]


def _made(draw: Callable[[canvas.Canvas], None], **how: str) -> bytes:
    out = io.BytesIO()
    page = canvas.Canvas(out, **how)
    draw(page)
    page.save()
    return out.getvalue()


def _letter(page: canvas.Canvas) -> None:
    page.setAuthor(MAIL)
    page.setFont("Times-Bold", 14)
    page.setFillColorRGB(1, 0, 0)
    page.drawString(72, 700, f"Write to {MAIL} before Friday")
    page.setFont("Helvetica", 10)
    page.drawString(72, 680, "Nothing to hide here")
    page.linkURL(f"mailto:{MAIL}", (72, 640, 200, 660))
    page.showPage()
    page.drawString(72, 700, "Second page")


def _pieces(page: canvas.Canvas) -> None:
    """The value in four pieces, as a program that spaces its letters draws it."""
    x = 72.0
    for part in ("To ", MAIL[:5], MAIL[5:9], MAIL[9:], " now"):
        page.drawString(x, 700, part)
        x += page.stringWidth(part)


def _nested(page: canvas.Canvas) -> None:
    page.beginForm("inner")
    page.setFont("Courier", 12)
    page.drawString(10, 10, f"Ask {MAIL}")
    page.endForm()
    page.beginForm("outer")
    page.doForm("inner")
    page.endForm()
    page.translate(100, 500)
    page.doForm("outer")


def _all(data: bytes) -> bytes:
    """Everything in the file, opened."""
    reader = pypdf.PdfReader(io.BytesIO(data))
    out = [data]
    for number in reader.xref.get(0, {}):
        found = reader.get_object(number)
        out.append(repr(found).encode())
        if isinstance(found, pypdf.generic.StreamObject):
            out.append(found.get_data())
    return b"\n".join(out)


@pytest.mark.parametrize("draw", [_letter, _pieces, _nested])
def test_the_values_go_and_come_back(draw: Callable[[canvas.Canvas], None]) -> None:
    data = _made(draw)
    hidden = documents.rewrite("a.pdf", data, hide)
    assert MAIL in hidden.texts[0]
    assert MAIL.encode() not in _all(hidden.data)
    now = pdf.rewrite(hidden.data, list).texts
    assert TOKEN in now[0] and not any(MAIL in t for t in now)
    back = pdf.rewrite(pdf.rewrite(hidden.data, show).data, list).texts
    assert {"".join(t.split()) for t in back} == {"".join(t.split()) for t in hidden.texts}
    assert documents.rewrite("a.pdf", data, list).data is data


def test_what_did_not_change_keeps_its_font() -> None:
    page = pypdf.PdfReader(io.BytesIO(pdf.rewrite(_made(_letter), hide).data)).pages[0]
    fonts: dict[str, str] = {}

    def look(text: str, _a: object, _b: object, font: dict[str, str] | None, _s: object) -> None:
        if text.strip() and font:
            fonts[text.strip()] = font["/BaseFont"]

    page.extract_text(visitor_text=look)
    assert fonts["Nothing to hide here"] == "/Helvetica"
    assert fonts[TOKEN] == "/Times-Bold"


def test_a_scan_is_said() -> None:
    picture = ImageReader(Image.new("RGB", (60, 80), "white"))

    def scan(page: canvas.Canvas) -> None:
        page.drawImage(picture, 0, 0, 595, 842)
        page.showPage()
        page.drawImage(picture, 10, 10, 60, 80)

    assert pdf.rewrite(_made(scan), hide).unread == {"page": 1, "image": 1}


def test_what_cannot_be_read_or_changed_is_said() -> None:
    with pytest.raises(Unreadable, match="damaged"):
        documents.rewrite("a.pdf", b"%PDF-1.4 nothing", hide)
    writer = pypdf.PdfWriter(clone_from=io.BytesIO(_made(_letter)))
    writer.encrypt("open sesame")
    out = io.BytesIO()
    writer.write(out)
    with pytest.raises(Unreadable, match="password"):
        documents.rewrite("a.pdf", out.getvalue(), hide)
    with pytest.raises(Unreadable, match="letters"):
        pdf.rewrite(_made(_letter), lambda ts: [t.replace(MAIL, "\u0414\u0430") for t in ts])


def _form(page: canvas.Canvas) -> None:
    page.drawString(72, 750, "Form")
    form = page.acroForm
    form.textfield(name="mail", value=MAIL, x=72, y=600, width=300, height=20)
    form.choice(name="who", value="x", options=["x", MAIL], x=72, y=500, width=300, height=20)


def _noted(*, contents: bool, flags: int = 4) -> bytes:
    """A stamp, whose words are in its drawing."""
    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(400, 400)
    g = pypdf.generic
    name = g.NameObject

    def numbers(*of: int) -> pypdf.generic.ArrayObject:
        return g.ArrayObject([g.NumberObject(x) for x in of])

    look = g.DecodedStreamObject()
    look.set_data(b"BT /Helv 12 Tf 5 5 Td (" + MAIL.encode() + b") Tj ET")
    font = {"/Type": "/Font", "/Subtype": "/Type1", "/BaseFont": "/Helvetica"}
    fonts = g.DictionaryObject({
        name("/Helv"): g.DictionaryObject({name(k): name(v) for k, v in font.items()})
    })
    look[name("/Subtype")] = name("/Form")
    look[name("/BBox")] = numbers(0, 0, 300, 30)
    look[name("/Resources")] = g.DictionaryObject({name("/Font"): fonts})
    note = g.DictionaryObject({
        name("/Subtype"): name("/Stamp"),
        name("/Rect"): numbers(50, 50, 350, 80),
        name("/F"): g.NumberObject(flags),
        name("/AP"): g.DictionaryObject({name("/N"): writer._add_object(look)}),
    })
    if contents:
        note[name("/Contents")] = g.TextStringObject(MAIL)
    page[name("/Annots")] = g.ArrayObject([writer._add_object(note)])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _known() -> bytes:
    writer = pypdf.PdfWriter()
    writer.add_blank_page(200, 200)
    writer.add_metadata({"/Company": MAIL, "/Manager": MAIL})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _changed_since() -> bytes:
    """A PDF a program added a change to: what it said before is still in the file."""
    first = _made(lambda page: page.drawString(72, 750, f"mail {MAIL}"))
    writer = pypdf.PdfWriter(io.BytesIO(first), incremental=True)
    now = pypdf.generic.DecodedStreamObject()
    now.set_data(b"BT /F1 12 Tf 72 700 Td (removed) Tj ET")
    page = writer.pages[0]
    page[pypdf.generic.NameObject("/Contents")] = writer._add_object(now)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.mark.parametrize(
    "data",
    [_made(_form), _noted(contents=True), _noted(contents=False), _known(), _changed_since()],
    ids=["form", "note", "stamp", "properties", "older"],
)
def test_what_is_drawn_or_said_beside_the_pages_is_hidden_too(data: bytes) -> None:
    done = documents.rewrite("a.pdf", data, hide, {TOKEN: MAIL})
    assert any(MAIL in t for t in done.texts)
    assert not done.unread
    assert MAIL.encode() not in _all(done.data)
    assert not any(MAIL in t for t in pdf.rewrite(done.data, list).texts)


def test_words_nobody_can_read_are_said() -> None:
    def outlines(page: canvas.Canvas) -> None:
        path = page.beginPath()
        path.moveTo(10, 10)
        for i in range(600):
            path.lineTo(i, i % 50)
        page.drawPath(path, fill=1)

    assert pdf.rewrite(_made(outlines), list).unread == {"page": 1}
    assert pdf.rewrite(_noted(contents=False, flags=2), list).unread == {"page": 1}
    # Letters drawn by their number, with nothing that says which they are.
    writer = pypdf.PdfWriter(clone_from=io.BytesIO(_made(_letter)))
    g = pypdf.generic
    name = g.NameObject
    below = g.DictionaryObject({
        name("/Type"): name("/Font"),
        name("/Subtype"): name("/CIDFontType2"),
        name("/BaseFont"): name("/Odd"),
        name("/CIDSystemInfo"): g.DictionaryObject({
            name("/Registry"): g.TextStringObject("Adobe"),
            name("/Ordering"): g.TextStringObject("Identity"),
            name("/Supplement"): g.NumberObject(0),
        }),
    })
    font = g.DictionaryObject({
        name("/Type"): name("/Font"),
        name("/Subtype"): name("/Type0"),
        name("/BaseFont"): name("/Odd"),
        name("/Encoding"): name("/Identity-H"),
        name("/DescendantFonts"): g.ArrayObject([below]),
    })
    page = writer.pages[1]
    page[name("/Resources")] = g.DictionaryObject({
        name("/Font"): g.DictionaryObject({name("/Odd"): font})
    })
    text = g.DecodedStreamObject()
    text.set_data(b"BT /Odd 12 Tf 72 700 Td <003A0055004C0057004800030057> Tj ET")
    page[name("/Contents")] = writer._add_object(text)
    out = io.BytesIO()
    writer.write(out)
    assert pdf.rewrite(out.getvalue(), list).unread == {"page": 1}
