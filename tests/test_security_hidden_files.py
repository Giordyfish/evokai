"""A document given to an AI: what it holds is read, or said, and reading it has a limit."""

from __future__ import annotations

import base64
import io
import time
import tracemalloc
import zipfile
from collections.abc import Callable
from typing import Any

import pytest

from evokai.guard import documents
from evokai.guard.texts import Unreadable

MAIL = "ada" + "@" + "acme-widgets.com"


def quickly(work: Callable[[], Any], seconds: float = 15) -> Any:
    start = time.process_time()
    out = work()
    assert time.process_time() - start < seconds
    return out


def office(how: int = zipfile.ZIP_DEFLATED, **parts: str | bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", how) as z:
        for name, text in parts.items():
            z.writestr(name.replace("__", "/") + ".xml", text)
    return out.getvalue()


def texts(name: str, data: bytes) -> list[str]:
    return documents.rewrite(name, data, list).texts


# What is written beside the words


@pytest.mark.parametrize(
    ("xml", "said"),
    [
        ('<dbPr connection="Provider=X;Password=made-up-one"/>', "Password=made-up-one"),
        ('<w:connectString w:val="DSN=db;PWD=made-up-one"/>', "PWD=made-up-one"),
        ('<pivot refreshedBy="Ada"/>', "Ada"),
        ('<fileSharing userName="Ada"/>', "Ada"),
        ('<x:absPath url="C:\\Users\\ada\\"/>', "C:\\Users\\ada\\"),
        ('<filter val="Ada Rossi"/>', "Ada Rossi"),
        ('<v:textpath string="Ada"/>', "Ada"),
        ('<record owner="Ada Rossi"/>', "Ada Rossi"),
        ('<cell t:formula="of:=IF([.A1]=&quot;Ada&quot;)"/>', 'of:=IF([.A1]="Ada")'),
    ],
)
def test_words_in_an_attribute_are_read_and_change(xml: str, said: str) -> None:
    data = office(word__document=f'<a xmlns:x="u" xmlns:w="w" xmlns:v="v" xmlns:t="t">{xml}</a>')
    (found,) = texts("a.docx", data)
    assert said in found
    new = documents.rewrite("a.docx", data, lambda ts: [t.replace(said, "gone away") for t in ts])
    assert texts("a.docx", new.data) == [found.replace(said, "gone away")]


def test_the_look_of_a_document_is_not_words() -> None:
    xml = (
        '<a xmlns="http://example.com/a b"><f ascii="Times New Roman" sqref="A1 B2"/>'
        '<p d="M 0 0 L 1 1" style="color: red" border-top="1pt solid black" w="12" b="1"/></a>'
    )
    assert texts("a.docx", office(word__document=xml)) == []


# Texts in other alphabets


@pytest.mark.parametrize("encoding", ["utf-32-le", "utf-32-be"])
def test_a_text_of_four_bytes_a_letter_is_read(encoding: str) -> None:
    data = f"\ufeffwrite to {MAIL}\n".encode(encoding)
    assert MAIL in texts("a.csv", data)[0]
    new = documents.rewrite("a.csv", data, lambda ts: [ts[0].replace(MAIL, "her")])
    assert new.data.decode(encoding) == "\ufeffwrite to her\n"


def test_a_text_with_empty_letters_is_not_read_as_if_it_were_one() -> None:
    with pytest.raises(Unreadable, match="binary"):
        texts("a.txt", b"x" * 5_000 + b"A\x00d\x00a\x00")


@pytest.mark.parametrize(
    ("text", "encoding"),
    [
        ("имя;Иван Петров\n", "cp1251"),
        ("имя;Иван Петров\n", "koi8-r"),
        ("όνομα;Νίκος Παππάς\n", "cp1253"),
        ("名前;お客様の山田太郎さん\n", "shift_jis"),
        ("姓名;王小明先生\n", "gbk"),
        ("Łukasz Wójcik, Małgorzata Dąbrowska\n", "cp1250"),
        ("Jiří Dvořák, Zdeněk Černý\n", "cp1250"),
        ("caffè, perché, città\n", "cp850"),
    ],
)
def test_a_text_read_with_the_wrong_letters_says_so(text: str, encoding: str) -> None:
    data = f"id;{MAIL}\n{text}".encode(encoding)
    done = documents.rewrite("a.csv", data, lambda ts: [t.replace(MAIL, "her") for t in ts])
    assert done.unread == {"file": 1} and done.data == data.replace(MAIL.encode(), b"her")


@pytest.mark.parametrize(
    "text",
    [
        "Però è così, città e università: 3 m² a £5 l'uno, «sì»\n",
        "L’été dernier… œuvre à 20 € – créée – “très” naïve\n",
        "Ærø, smørrebrød, blåbær og crème brûlée\n",
        "Übergröße, 20 °C, ¿Qué tal? ¡Señor! 1º y 2ª\n",
        "jäääär, hääyöaie; ações, não, põe\n",
        "\x97\x97\x97\x97\x97 •••• ©®™ 100%\n".replace("\x97", "\u2013"),
        "Škoda e Žižek, perché è così\n",
    ],
)
def test_western_european_texts_ask_nothing(text: str) -> None:
    done = documents.rewrite("a.txt", text.encode("cp1252"), list)
    assert done.texts == [text] and not done.unread


def test_xml_of_two_bytes_a_letter_without_its_mark_is_read() -> None:
    for encoding in ("utf-16-le", "utf-16-be"):
        data = office(word__document=f"<a>{MAIL}</a>".encode(encoding))
        assert texts("a.docx", data) == [MAIL]
        new = documents.rewrite("a.docx", data, lambda _: ["her"]).data
        with zipfile.ZipFile(io.BytesIO(new)) as z:
            assert z.read("word/document.xml").decode(encoding) == "<a>her</a>"


# Files inside a text


PDF = base64.b64encode(b"%PDF-1.7 " + b"x" * 90).decode()


@pytest.mark.parametrize(
    ("name", "text", "kind"),
    [
        ("a.ics", f"ATTACH;FMTTYPE=application/pdf;ENCODING=BASE64;VALUE=BINARY:{PDF}\n", "file"),
        ("a.vcf", "FN:Ada\nPHOTO;TYPE=JPEG;ENCODING=b:AAAA\n", "image"),
        ("a.vcf", "FN:Ada\nPHOTO;JPEG;BASE64:\n AAAA\n", "image"),
        ("a.html", f'<a href="data:application/pdf;base64,{PDF}">x</a>', "file"),
        ("a.html", f'<a href="data:text/plain;charset=utf-8;base64,{PDF}">x</a>', "file"),
        ("a.html", '<img src="data:image/png;name=a;base64,AAAA">', "image"),
        ("a.ipynb", f'{{"application/pdf": "{PDF}"}}', "file"),
        ("a.ipynb", '{"image/png": "AAAA"}', "image"),
        ("a.json", f'{{"content": "{PDF}"}}', "file"),
    ],
)
def test_a_file_written_in_letters_is_said(name: str, text: str, kind: str) -> None:
    assert documents.rewrite(name, text.encode(), list).unread == {kind: 1}


@pytest.mark.parametrize(
    "text",
    [
        'const url = "data:application/pdf;base64," + body;',
        "name;b;c\n1;B;14:30\nATTENDEE;CN=Ada:mailto:x\n",
        '{"application/json": {"a": 1}, "text/plain": "' + "word " * 40 + '"}',
        "@font-face { src: url(data:font/woff2;base64," + "A" * 200 + ") }",
        "-----BEGIN CERTIFICATE-----\nMIID" + "A" * 60 + "\n",
        "DESCRIPTION;ENCODING=QUOTED-PRINTABLE:caf=C3=A9\n",
    ],
)
def test_ordinary_texts_hold_no_file(text: str) -> None:
    assert not documents.rewrite("a.txt", text.encode(), list).unread


@pytest.mark.parametrize(
    "text",
    [
        "a" * 400_000,
        ("a" * 999 + "\n") * 400,
        ("a;" * 499 + "\n") * 400,
        "data:" * 80_000,
        '"a/b": ' * 60_000,
        "data:a;" + "b;" * 200_000,
    ],
    ids=range(6),
)
def test_looking_for_files_takes_a_moment(text: str) -> None:
    quickly(lambda: documents.rewrite("a.txt", text.encode(), list))


# Limits


def test_a_part_is_opened_up_to_the_limit_whatever_it_declares(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for how in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
        with pytest.raises(Unreadable, match="damaged"):
            texts("a.docx", office(how, word__document="<a>b</a>"))
    data = bytearray(office(word__document="<a>" + " " * 3_000_000 + "</a>"))
    at = data.rindex(b"PK\x01\x02")
    data[at + 24 : at + 28] = (100).to_bytes(4, "little")  # the size the archive declares
    with pytest.raises(Unreadable, match=r"damaged|size"):
        texts("a.docx", bytes(data))
    monkeypatch.setattr(documents, "MAX_BYTES", 1_000_000)
    with pytest.raises(Unreadable, match="size"):
        texts("a.docx", office(word__document="<a>" + " " * 1_000_001 + "</a>"))


def test_a_tag_of_spaces_takes_no_more_room_than_it_has() -> None:
    import resource

    data = office(word__document="<a" + " " * 8_000_000 + ">word</a>")
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    tracemalloc.start()
    assert texts("a.docx", data) == ["word"]
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    grown = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before
    assert peak < 100_000_000 and grown < 300_000  # kilobytes


def test_the_words_of_formulas_are_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    ask = '<f>IF(A1="it is ""Ada"" here",1,"no")</f>'
    assert texts("a.xlsx", office(xl__a=ask))[:2] == ['it is ""Ada"" here', "no"]
    long = "<f>" + '"a"&amp;' * 20_000 + "</f>"
    assert len(texts("a.xlsx", office(xl__a=long))) == 1  # read whole, and not changed
    quickly(lambda: documents._QUOTED.findall('"' * 400_001))
    monkeypatch.setattr(documents, "MAX_SAID", 50)
    with pytest.raises(Unreadable, match="size"):
        texts("a.xlsx", office(xl__a="<s>" + '<f>"a"&amp;"b"</f>' * 30 + "</s>"))
