"""The documents of a person: their values hidden and put back, and nothing else touched."""

from __future__ import annotations

import io
import time
import zipfile
from collections.abc import Callable
from typing import Any

import pytest
from docx import Document as Word
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from pptx import Presentation

from evokai.guard import documents, texts
from evokai.guard.texts import Unreadable, spread

MAIL = "ada" + "@" + "acme-widgets.com"
PHONE = "3331234567"
TOKENS = {MAIL: "[EMAIL_00000001]", PHONE: "[PHONE_00000001]"}


def hide(texts: list[str]) -> list[str]:
    out = []
    for text in texts:
        for value, token in TOKENS.items():
            text = text.replace(value, token)
        out.append(text)
    return out


def show(texts: list[str]) -> list[str]:
    out = []
    for text in texts:
        for value, token in TOKENS.items():
            text = text.replace(token, value)
        out.append(text)
    return out


def _saved(doc: Any) -> bytes:
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _word() -> bytes:
    doc = Word()
    p = doc.add_paragraph("Write to ")
    p.add_run("ada").bold = True
    p.add_run("@" + "acme-").italic = True
    p.add_run("widgets.com")
    p.add_run(" & call <her> today")
    doc.add_table(1, 1).cell(0, 0).text = f"Mail: {MAIL}"
    doc.sections[0].header.paragraphs[0].text = f"From {MAIL}"
    doc.core_properties.author = MAIL
    return _saved(doc)


def _excel() -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["Name", "Mail", "Phone", "Total"])
    sheet.append(["Ada", MAIL, int(PHONE), "=1+2"])
    sheet["A1"].comment = Comment(f"ask {MAIL}", "Bob")
    return _saved(book)


def _slides() -> bytes:
    show_ = Presentation()
    slide = show_.slides.add_slide(show_.slide_layouts[0])
    slide.shapes.title.text = f"Ask {MAIL}"
    slide.notes_slide.notes_text_frame.text = f"Call {PHONE}"
    return _saved(show_)


def _open_document() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        body = f'<text:p>Write to <text:span text:style-name="T1">{MAIL}</text:span></text:p>'
        head = '<?xml version="1.0" encoding="UTF-8"?>'
        names = 'xmlns:office="urn:o" xmlns:text="urn:t"'
        z.writestr("content.xml", f"{head}<office:body {names}>{body}</office:body>")
    return out.getvalue()


FILES: dict[str, Callable[[], bytes]] = {
    "a.docx": _word,
    "a.xlsx": _excel,
    "a.pptx": _slides,
    "a.odt": _open_document,
    "a.txt": lambda: f"Write to {MAIL}\r\n".encode(),
    "a.md": lambda: f"# Ada\n\n[mail](mailto:{MAIL})\n".encode(),
    "a.csv": lambda: f"name;mail\r\nAd\u00e0;{MAIL}\r\n".encode("cp1252"),
    "notes.TXT": lambda: b"\xff\xfe" + f"Write to {MAIL}".encode("utf-16-le"),
}


def _everything(data: bytes) -> str:
    """All that is in the file, opened."""
    if data[:2] != b"PK":
        return data.decode("utf-16" if data[:2] == b"\xff\xfe" else "cp1252")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        return "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


@pytest.mark.parametrize("name", FILES)
def test_the_values_go_and_come_back(name: str) -> None:
    data = FILES[name]()
    hidden = documents.rewrite(name, data, hide)
    assert any(MAIL in t for t in hidden.texts)
    inside = _everything(hidden.data)
    assert MAIL not in inside and "[EMAIL_00000001]" in inside
    back = documents.rewrite(name, hidden.data, show)
    assert (
        documents.rewrite(name, data, list).texts == documents.rewrite(name, back.data, list).texts
    )
    # A file with nothing to change is the same file.
    assert documents.rewrite(name, data, list).data is data


def test_word_opens_it_with_its_look() -> None:
    doc = Word(io.BytesIO(documents.rewrite("a.docx", _word(), hide).data))
    p = doc.paragraphs[0]
    assert p.text == "Write to [EMAIL_00000001] & call <her> today"
    assert [r.text for r in p.runs if r.bold] == ["[EMAIL_00000001]"]
    assert doc.core_properties.author == "[EMAIL_00000001]"
    assert doc.tables[0].cell(0, 0).text == "Mail: [EMAIL_00000001]"


def test_excel_opens_it_with_its_formulas() -> None:
    sheet = load_workbook(io.BytesIO(documents.rewrite("a.xlsx", _excel(), hide).data)).active
    assert sheet is not None
    row = [c.value for c in sheet[2]]
    assert row == ["Ada", "[EMAIL_00000001]", "[PHONE_00000001]", "=1+2"]


def test_powerpoint_opens_it() -> None:
    shown = Presentation(io.BytesIO(documents.rewrite("a.pptx", _slides(), hide).data))
    slide = shown.slides[0]
    assert slide.shapes.title.text == "Ask [EMAIL_00000001]"
    assert slide.notes_slide.notes_text_frame.text == "Call [PHONE_00000001]"


@pytest.mark.parametrize(
    ("name", "data", "why"),
    [
        ("a.doc", b"\xd0\xcf\x11\xe0" + b"\x00" * 100, "kind"),
        ("a.docx", b"\xd0\xcf\x11\xe0" + b"\x00" * 100, "password"),
        ("a.docx", b"hello", "damaged"),
        ("a.docx", b"PK\x03\x04" + b"\x00" * 50, "damaged"),
        ("a.txt", b"a\x00b", "binary"),
        ("a.zip", b"PK\x03\x04" + b"\x00" * 50, "archive"),
        ("a.pages", b"\x00x", "kind"),
    ],
)
def test_what_cannot_be_opened_is_said(name: str, data: bytes, why: str) -> None:
    with pytest.raises(Unreadable, match=why):
        documents.rewrite(name, data, hide)


def test_entities_are_refused() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", '<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')
    with pytest.raises(Unreadable, match="entities"):
        documents.rewrite("a.docx", out.getvalue(), hide)


def test_a_picture_inside_is_said() -> None:
    data = _word()
    out = io.BytesIO(data)
    with zipfile.ZipFile(out, "a") as z:
        z.writestr("word/media/image1.png", b"\x89PNG")
    assert documents.rewrite("a.docx", out.getvalue(), hide).unread == {"image": 1}


@pytest.mark.parametrize(
    ("old", "new", "pieces"),
    [
        (["to ", "ada", "@x", " now"], "to T now", ["to ", "T", "", " now"]),
        (["a", "b"], "", ["", ""]),
        (["", "a"], "b", ["", "b"]),
        (["one two"], "one [T] two", ["one [T] two"]),
    ],
)
def test_each_piece_keeps_its_look(old: list[str], new: str, pieces: list[str]) -> None:
    assert spread(old, new) == pieces


W = 'xmlns:w="w"'


def _zip(parts: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        for name, body in parts.items():
            z.writestr(name, body)
    return out.getvalue()


@pytest.mark.parametrize(
    "xml",
    [
        f'<w:d {W}><w:p><w:instrText>HYPERLINK "mailto:{MAIL}"</w:instrText><w:t>x</w:t></w:p></w:d>',
        f"<w:d {W}><w:p><w:fldSimple w:instr=' HYPERLINK \"mailto:{MAIL}\" '/></w:p></w:d>",
        f'<s><c r="A1" t="str"><f>HYPERLINK("mailto:{MAIL}","A")</f><v>A</v></c></s>',
        f'<s><hyperlink ref="A1" display="mailto:{MAIL}"/></s>',
        f'<w:d {W}><w:sdt><w:alias w:val="{MAIL}"/></w:sdt></w:d>',
    ],
)
def test_a_value_behind_what_is_seen_is_hidden(xml: str) -> None:
    done = documents.rewrite("a.docx", _zip({"word/document.xml": xml}), hide)
    body = zipfile.ZipFile(io.BytesIO(done.data)).read("word/document.xml").decode()
    assert MAIL not in body and "[EMAIL_" in body


@pytest.mark.parametrize(
    "xml",
    [
        f"<a><!-- {MAIL} --></a>",
        f"<!DOCTYPE p [<!ELEMENT p ANY>]><p>{MAIL}</p>",
    ],
)
def test_what_cannot_be_changed_is_never_passed_for_done(xml: str) -> None:
    with pytest.raises(Unreadable):
        documents.rewrite("a.docx", _zip({"word/document.xml": xml}), hide)


def test_a_part_nobody_knows_is_said() -> None:
    parts = {
        "word/document.xml": "<a/>",
        "word/afchunk1.mht": MAIL,
        "xl/x/printerSettings1.bin": "",
    }
    assert documents.rewrite("a.docx", _zip(parts), list).unread == {"file": 1}


def test_code_is_text() -> None:
    assert MAIL.encode() not in documents.rewrite("a.unknown", f"x = '{MAIL}'".encode(), hide).data
    assert documents.rewrite("a.md", b"![](data:image/png;base64,AA==)", list).unread == {
        "image": 1
    }


def test_a_long_text_takes_no_time() -> None:
    token = "[EMAIL_00000001]"
    words = " ".join(MAIL if i % 9 == 0 else f"w{i % 30}" for i in range(60_000))
    xml = f"<w:d {W}><w:p><w:t>{words}</w:t></w:p></w:d>"
    begun = time.monotonic()
    data = documents.rewrite(
        "a.docx",
        _zip({"word/document.xml": xml}),
        lambda ts: [t.replace(MAIL, token) for t in ts],
        {token: MAIL},
    ).data
    assert time.monotonic() - begun < 5
    assert MAIL not in "".join(documents.rewrite("a.docx", data, list).texts)


def test_a_picture_called_thumbnail_is_a_picture() -> None:
    parts = {"word/document.xml": f"<a>{MAIL}</a>", "word/media/thumbnail1.png": "picture"}
    done = documents.rewrite("a.docx", _zip(parts), hide)
    assert done.unread == {"image": 1}
    assert zipfile.ZipFile(io.BytesIO(done.data)).read("word/media/thumbnail1.png") == b"picture"


def test_a_name_left_where_nobody_reads_is_not_passed_for_done() -> None:
    token = "[NAME_00000001]"
    xml = '<s><c><v>Ada Rossi</v></c><x prompt="Ask Ada Rossi" style="{}"/></s>'

    def named(odd: str) -> bytes:
        return documents.rewrite(
            "a.xlsx",
            _zip({"xl/a.xml": xml.format(odd)}),
            lambda ts: [t.replace("Ada Rossi", token) for t in ts],
            {token: "Ada Rossi"},
        ).data

    assert documents.rewrite("a.xlsx", named("none"), list).texts == [token, f"Ask {token}"]
    with pytest.raises(Unreadable):
        named("for Ada Rossi")


def test_a_long_list_of_people_takes_a_moment() -> None:
    people = [f"user{i}" + "@" + f"site{i % 97}.com" for i in range(12_000)]
    names = {f"[EMAIL_{i:08x}]": p for i, p in enumerate(people)}
    back = {p: n for n, p in names.items()}
    rows = "".join(f"<c><v>{p}</v></c>" for p in people)
    begun = time.monotonic()
    done = documents.rewrite(
        "a.xlsx", _zip({"xl/a.xml": f"<s>{rows}</s>"}), lambda ts: [back[t] for t in ts], names
    )
    assert time.monotonic() - begun < 8
    assert len(done.texts) == len(people)


def test_a_file_made_of_attributes_is_too_long(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(documents, "MAX_SAID", 50)
    said = "<a>" + "".join(f'<b title="word {i}"/>' for i in range(60)) + "</a>"
    with pytest.raises(Unreadable, match="size"):
        documents.rewrite("a.docx", _zip({"word/document.xml": said}), list)


def test_many_words_are_counted_and_found_as_few_are() -> None:
    words = [f"word{i}" for i in range(80)]
    text = "word1 word12, word79; aword3 word5a"
    assert texts.counts(text, words) == {w: text.count(w) for w in words if w in text}
    assert texts.whole_in(text, ["word12"]) and not texts.whole_in(text, ["word3", "word5"])
