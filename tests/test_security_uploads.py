"""Files a chat site sends as text inside JSON, and a yes that holds for one file only."""

from __future__ import annotations

import base64
import io
import json
from typing import Any

import pytest

from evokai.gateway import uploads
from evokai.gateway.proxy.adapters.base import Request
from evokai.guard import documents
from evokai.guard.texts import Unreadable

MAIL = "ada" + "@" + "acme-widgets.com"
ROWS = f"nome;posta\nNicolò Bianchi;{MAIL}\n"


def sent(name: str, data: bytes | str, key: str = "content", **more: Any) -> uploads.Upload | None:
    text = data if isinstance(data, str) else base64.b64encode(data).decode()
    body = json.dumps({"fileName": name, key: text, **more}).encode()
    head = [("content-type", "application/json")]
    return uploads.find(Request("POST", "chat.example.com", "/upload", head, body))


@pytest.mark.parametrize(
    ("encoding", "mark"),
    [("utf-8", ""), ("cp1252", ""), ("utf-16-le", "\ufeff"), ("utf-16-be", "\ufeff")],
)
@pytest.mark.parametrize("times", [1, 200])
def test_a_text_file_in_json_is_a_file_in_any_encoding(
    encoding: str, mark: str, times: int
) -> None:
    data = (mark + ROWS * times).encode(encoding)
    upload = sent("customers.csv", data)
    assert upload is not None
    (file,) = upload.files
    assert file.data == data and file.kind == "csv"
    assert MAIL in documents.rewrite(file.called, file.data, list).texts[0]


def test_one_nobody_can_read_is_a_file_all_the_same() -> None:
    upload = sent("customers.csv", (ROWS * 9).encode("utf-16-le"))
    assert upload is not None
    with pytest.raises(Unreadable):
        documents.rewrite(upload.files[0].called, upload.files[0].data, list)


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.txt", "Hello"),
        ("a.txt", "Helloworldandgoodnight"),
        ("a.py", "print"),
        (
            "a.md",
            "the quick brown fox jumps over the lazy dog and then it goes home to sleep well ",
        ),
        ("a.py", "def f(x):\n    return x + 1\n" * 20),
    ],
)
def test_the_words_of_a_message_are_not_a_file(name: str, text: str) -> None:
    assert sent(name, text) is None


def _picture(kind: str) -> bytes:
    if kind == "bmp":
        image = pytest.importorskip("PIL.Image")
        out = io.BytesIO()
        image.new("RGB", (40, 40)).save(out, "BMP")
        return out.getvalue()
    return b"\x00\x00\x00\x18ftyp" + {"heic": b"heic", "avif": b"avif"}[kind] + b"\x01" * 200


@pytest.mark.parametrize("kind", ["heic", "avif", "bmp"])
def test_a_photo_in_json_is_a_picture(kind: str) -> None:
    upload = sent(f"IMG_0042.{kind.upper()}", _picture(kind))
    assert upload is not None and upload.files[0].image
    # Without a name its first bytes are enough.
    assert sent("", _picture(kind), "image") is not None


def test_a_named_file_of_any_kind_is_one() -> None:
    late = b"x" * 300 + b"%PDF-1.7 " + b"y" * 300
    upload = sent("a.pdf", late)
    assert upload is not None and upload.files[0].kind == "pdf"
    upload = sent("notes.pages", b"\x07\x01" * 100, "data")
    assert upload is not None and upload.files[0].kind == "pages"
    assert sent("notes.pages", b"\x07\x01" * 100, "signature") is None


def test_a_yes_for_a_long_file_is_not_for_the_next(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1_000.0]
    monkeypatch.setattr(uploads.time, "monotonic", lambda: now[0])

    def session(name: str) -> str:
        told = uploads.Announced({(99, "tif"): name})
        head = [("content-type", "image/tiff"), ("x-goog-upload-command", "upload, finalize")]
        req = Request("POST", "push.example.com", "/upload/", head, b"", "upload_id=x")
        file = uploads.too_long(req, 99, told)
        assert file is not None and file.long_for == 99
        return file.session

    first = session("garden.tif")
    assert session("garden.tif") == first != session("identity-card.tif")
    now[0] += 3_600
    assert session("garden.tif") != first
