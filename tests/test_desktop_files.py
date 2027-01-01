"""The files given to the chats and made by them: hidden, asked about, and shown again."""

# ruff: file-ignore[redefined-while-unused] (fixtures)

from __future__ import annotations

import asyncio
import base64
import functools
import gzip
import io
import json
import threading
import zipfile
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from docx import Document as Word
from reportlab.pdfgen import canvas
from starlette.responses import Response

from evokai.desktop import files, service
from evokai.gateway import instructions, marks, rules, uploads
from evokai.gateway.service import GatewayPerson
from evokai.gateway.typed import Typed
from evokai.guard import documents
from tests.test_desktop_chats import CHAT, Pc, computer, pc  # ruff: ignore[unused-import] (fixtures)
from tests.test_desktop_service import Desk, _window, desk  # ruff: ignore[unused-import] (a fixture)

MAIL = "ada" + "@" + "acme-widgets.com"
BOB = "bob" + "@" + "acme-widgets.com"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200


def _word() -> bytes:
    doc = Word()
    doc.add_paragraph(f"Write to {MAIL} and {BOB}")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _pdf() -> bytes:
    out = io.BytesIO()
    page = canvas.Canvas(out)
    page.drawString(72, 700, f"Write to {MAIL} and {BOB}")
    page.save()
    return out.getvalue()


FILES = {
    "offer.docx": _word(),
    "offer.pdf": _pdf(),
    "offer.csv": f"row,mail\n1,{MAIL}\n2,{BOB}\n".encode(),
    "offer.md": f"# Offer\n\nWrite to {MAIL} and {BOB}\n".encode(),
}


def _texts(name: str, data: bytes) -> str:
    return "\n".join(documents.rewrite(name, data, list).texts)


async def _claude(app: httpx.AsyncClient, name: str, data: bytes) -> httpx.Response:
    url = CHAT.split("/chat_conversations")[0] + "/upload"
    return await app.post("https://claude.ai" + url, files={"file": (name, data)})


async def _mistral(app: httpx.AsyncClient, name: str, data: bytes) -> httpx.Response:
    return await app.post("https://chat.mistral.ai/api/files", files={"file": (name, data)})


async def _chatgpt(app: httpx.AsyncClient, name: str, data: bytes) -> httpx.Response:
    said = {"file_name": name, "file_size": len(data), "use_case": "my_files"}
    await app.post("https://chatgpt.com/backend-api/files", json=said)
    return await app.put("https://files.oaiusercontent.com/file-1/raw?sig=x", content=data)


async def _gemini(app: httpx.AsyncClient, name: str, data: bytes) -> httpx.Response:
    url = "https://push.clients6.google.com/upload/"
    start = {
        "x-goog-upload-command": "start",
        "x-goog-upload-protocol": "resumable",
        "x-goog-upload-header-content-length": str(len(data)),
        "content-type": "application/x-www-form-urlencoded;charset=UTF-8",
    }
    await app.post(url, headers=start, content=f"File name: {name}")
    go = {"x-goog-upload-command": "upload, finalize", "x-goog-upload-offset": "0"}
    return await app.post(url + "?upload_id=1", headers={**start, **go}, content=data)


async def _grok(app: httpx.AsyncClient, name: str, data: bytes) -> httpx.Response:
    said = {"fileName": name, "fileMimeType": "", "content": base64.b64encode(data).decode()}
    return await app.post("https://grok.com/rest/app-chat/upload-file", json=said)


SITES = {
    "claude": _claude,
    "chatgpt": _chatgpt,
    "gemini": _gemini,
    "le_chat": _mistral,
    "grok": _grok,
}


def _arrived(pc: Pc, site: str) -> bytes:
    """The file as the site got it."""
    seen = pc.up.seen[-1]
    if site == "grok":
        return base64.b64decode(json.loads(seen.body)["content"])
    if site in ("claude", "le_chat"):
        body = seen.body.partition(b"\r\n\r\n")[2]
        return body[: body.rindex(b"\r\n--")]
    if site == "gemini":
        told = int(pc.up.seen[-2].headers["x-goog-upload-header-content-length"])
        assert told == len(seen.body)
    if site == "chatgpt":
        assert json.loads(pc.up.seen[-2].body)["file_size"] == len(seen.body)
    return seen.body


def _asked(said: list[Any]) -> list[dict[str, Any]]:
    return [v for e, v in said if e == "decide"]


@pytest.mark.parametrize("name", FILES)
@pytest.mark.parametrize("site", SITES)
async def test_a_file_goes_hidden_as_the_person_chose(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, site: str, name: str
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "hide", "clear": [1]}, {"answer": "send"})
    async with pc.app() as app:
        assert (await SITES[site](app, name, FILES[name])).status_code == 200
        text = _texts(name, _arrived(pc, site))
        assert MAIL not in text and "[EMAIL_" in text and BOB in text
        # Asked again for the same file sent again, and then it goes as it is.
        await SITES[site](app, name, FILES[name])
        assert MAIL in _texts(name, _arrived(pc, site))
    [first, _] = _asked(said)
    assert (first["control"], first["file"], first["canHide"]) == ("hiding", name, True)
    assert [i["text"] for i in first["items"]] == [MAIL, BOB]


@pytest.mark.parametrize("site", SITES)
async def test_a_cancelled_file_does_not_go(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, site: str
) -> None:
    _window(pc.desk, monkeypatch, {"answer": "stop"})
    async with pc.app() as app:
        r = await SITES[site](app, "offer.pdf", FILES["offer.pdf"])
    assert r.status_code == 403
    assert all(b"%PDF" not in s.body and b"JVBER" not in s.body for s in pc.up.seen)


@pytest.mark.parametrize("name", ["offer.pdf", "a.png"])
async def test_a_cancelled_file_stops_nothing_else(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _window(pc.desk, monkeypatch, {"answer": "stop"})
    others = [
        "https://chatgpt.com/backend-api/conversation/init",
        "https://chatgpt.com/backend-api/f/conversation/prepare",
        "https://claude.ai/api/organizations/o1/chat_conversations",
    ]
    async with pc.app() as app:
        r = await SITES["claude"](app, name, {**FILES, "a.png": PNG}[name])
        assert r.status_code == 403
        for url in others:
            assert (await app.post(url, json={"name": "", "timezone": "x"})).status_code == 200, url
        assert (await SITES["claude"](app, "b.txt", b"nothing to hide")).status_code == 200


@pytest.mark.parametrize("site", SITES)
async def test_what_cannot_be_read_needs_a_yes(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, site: str
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "stop"}, {"answer": "send"})
    async with pc.app() as app:
        assert (await SITES[site](app, "a.png", PNG)).status_code == 403
        monkeypatch.setattr(pc.desk.app.state.desktop.asking, "_refused", {})
        assert (await SITES[site](app, "a.png", PNG)).status_code == 200
    assert _arrived(pc, site) == PNG
    assert [(q["control"], q["unread"]) for q in _asked(said)] == [
        ("input.unread", {"picture": 1})
    ] * 2


@pytest.mark.parametrize("site", ["claude", "le_chat", "grok"])
async def test_the_name_is_hidden_too(pc: Pc, monkeypatch: pytest.MonkeyPatch, site: str) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "hide"})
    async with pc.app() as app:
        await SITES[site](app, f"for {MAIL}.txt", b"nothing here")
    assert MAIL.encode() not in pc.up.seen[-1].body and b"for [EMAIL_" in pc.up.seen[-1].body
    assert _arrived(pc, site) == b"nothing here" and len(_asked(said)) == 1


async def test_nothing_found_asks_nothing(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    said = _window(pc.desk, monkeypatch)
    async with pc.app() as app:
        assert (await _claude(app, "a.txt", b"nothing here")).status_code == 200
    assert not said and _arrived(pc, "claude") == b"nothing here"


TALKS = {
    "claude": ("https://claude.ai" + CHAT + "/completion", lambda t: {"prompt": t}),
    "chatgpt": (
        "https://chatgpt.com/backend-api/conversation",
        lambda t: {
            "conversation_id": "c1",
            "messages": [
                {
                    "author": {"role": "user"},
                    "content": {"content_type": "text", "parts": [t]},
                }
            ],
        },
    ),
    "gemini": ("https://gemini.google.com/app/StreamGenerate", lambda t: {"message": t}),
    "le_chat": ("https://chat.mistral.ai/api/chat", lambda t: {"message": t}),
    "grok": ("https://grok.com/rest/app-chat/conversations/new", lambda t: {"message": t}),
}


def _said(body: bytes) -> str:
    data = json.loads(body)
    if "messages" in data:
        return data["messages"][-1]["content"]["parts"][-1]
    return data.get("prompt") or data["message"]


@pytest.mark.parametrize("site", TALKS)
async def test_the_ai_is_told_what_a_placeholder_is_and_the_page_is_not(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, site: str
) -> None:
    _window(pc.desk, monkeypatch, *[{"answer": "hide"}] * 4)
    url, body = TALKS[site]
    async with pc.app() as app:
        await app.post(url, json=body("Hello, how are you"))
        assert marks.NOTE not in _said(pc.up.seen[-1].body)
        await SITES[site](app, "offer.md", FILES["offer.md"])
        await app.post(url, json=body("Read the file please"))
        with_file = _said(pc.up.seen[-1].body)
        assert with_file == f"Read the file please\n\n{marks.NOTE}"
        await app.post(url, json=body(f"Write to {MAIL} please"))
        sent = _said(pc.up.seen[-1].body)
        # Once in a conversation, where the request says which one it is.
        assert MAIL not in sent and (marks.NOTE in sent) == (site not in ("claude", "chatgpt"))
        for text in (with_file, sent):
            assert marks.NOTE not in marks.without_note(text)
            whole = json.dumps({"q": text})
            assert json.loads(marks.without_note(whole)) == {"q": marks.without_note(text)}


BACK = {
    "claude": "https://claude.ai/api/organizations/o/conversations/c/wiggle/download-file",
    "chatgpt": "https://files.oaiusercontent.com/file-2/made",
    "gemini": "https://contribution.usercontent.google.com/download",
    "le_chat": "https://chat.mistral.ai/api/files/2/download",
    "grok": "https://assets.grok.com/users/1/generated/2/content",
}


@pytest.mark.parametrize("name", FILES)
@pytest.mark.parametrize("site", BACK)
async def test_a_file_the_ai_made_has_the_values(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, site: str, name: str
) -> None:
    _window(pc.desk, monkeypatch, {"answer": "hide"})
    async with pc.app() as app:
        await _claude(app, name, FILES[name])
        made = _arrived(pc, "claude")
        assert MAIL not in _texts(name, made)
        path = "/" + BACK[site].split("/", 3)[3]
        pc.up.answers[path] = lambda _: Response(made, media_type="application/octet-stream")
        got = (await app.get(BACK[site], headers={"range": "bytes=0-10"})).content
    text = _texts(name, got)
    assert MAIL in text and BOB in text and "[EMAIL_" not in text


def test_what_is_no_document_comes_back_as_it_is() -> None:
    for data in (PNG, b"\x00\x01", b"PK\x03\x04 broken", b""):
        it = files.Returned({"[EMAIL_00000001]": MAIL}, "")
        assert it.feed(data) + it.finish() == data


# The coding tools: a document inside the conversation, which they send again at every step


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


PDF = "application/pdf"
IN_REQUEST: dict[str, Any] = {
    "anthropic": lambda d: {
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "document",
                        "source": {"type": "base64", "media_type": PDF, "data": _b64(d)},
                    },
                    {"type": "text", "text": "read it"},
                ],
            }
        ]
    },
    "responses": lambda d: {
        "input": [
            {
                "type": "message",
                "role": "user",
                "content": [
                    {
                        "type": "input_file",
                        "filename": "offer.pdf",
                        "file_data": f"data:{PDF};base64,{_b64(d)}",
                    },
                    {"type": "input_text", "text": "read it"},
                ],
            }
        ]
    },
    "completions": lambda d: {
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "file",
                        "file": {
                            "filename": "offer.pdf",
                            "file_data": f"data:{PDF};base64,{_b64(d)}",
                        },
                    },
                    {"type": "text", "text": "read it"},
                ],
            }
        ]
    },
    "gemini": lambda d: {
        "contents": [
            {
                "role": "user",
                "parts": [{"inlineData": {"mimeType": PDF, "data": _b64(d)}}, {"text": "read it"}],
            }
        ]
    },
}


async def _checked(
    desk: Desk, kind: str, body: dict[str, Any], tool: str = "claude_code", **how: Any
) -> uploads.InRequest:
    mine = service.of(desk.app)
    gws = mine.svc.gateway
    gw = await mine._gateway()
    person = GatewayPerson(gw.id, await mine._key_id(), "me")
    policy = rules.policy(mine.svc.guard, gw, person, tool)
    asked = uploads.InRequest(gw, person, policy, tool, "anthropic", "", **how)
    await gws.files(asked, body, kind)
    return asked


@pytest.mark.parametrize("kind", IN_REQUEST)
async def test_a_document_in_a_coding_tool_is_asked_about_once(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    said = _window(desk, monkeypatch, {"answer": "hide"})
    first, again = (IN_REQUEST[kind](FILES["offer.pdf"]) for _ in range(2))
    asked = await _checked(desk, kind, first, count=False)
    await _checked(desk, kind, again, count=False)
    assert first == again and len(_asked(said)) == 1  # the provider's cache holds
    [it] = uploads.blocks(first)
    text = _texts("offer.pdf", it.file.data)
    assert MAIL not in text and set(asked.values.values()) == {MAIL, BOB}


@pytest.mark.parametrize("kind", IN_REQUEST)
async def test_a_refused_document_leaves_a_line_in_its_place(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    _window(desk, monkeypatch, {"answer": "stop"})
    body = IN_REQUEST[kind](FILES["offer.pdf"])
    await _checked(desk, kind, body, count=False)
    assert not list(uploads.blocks(body)) and uploads.NOT_SENT in json.dumps(body)


async def test_claude_code_sends_a_pdf_hidden_and_shows_its_values(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(desk, monkeypatch, {"answer": "hide"}, {"answer": "stop"})
    content = IN_REQUEST["anthropic"](FILES["offer.pdf"])["messages"][0]["content"]
    r = await desk.ask(content)
    assert r.status_code == 200 and len(_asked(said)) == 1
    [it] = uploads.blocks(json.loads(desk.sent[-1].content))
    assert MAIL not in _texts("offer.pdf", it.file.data)
    assert instructions.PLACEHOLDERS in desk.sent[-1].content.decode()
    # A scan that nobody allowed: the work goes on without it.
    broken = IN_REQUEST["anthropic"](b"%PDF-1.4 nothing to read in here at all, it is damaged" * 3)
    await desk.ask(broken["messages"][0]["content"])
    assert not list(uploads.blocks(json.loads(desk.sent[-1].content)))


async def test_nobody_to_ask_means_nothing_in_clear(desk: Desk) -> None:
    body = IN_REQUEST["anthropic"](FILES["offer.pdf"])
    await _checked(desk, "anthropic", body, count=True)
    [it] = uploads.blocks(body)
    assert MAIL not in _texts("offer.pdf", it.file.data)


# What an independent review found


async def test_two_pdfs_at_once() -> None:
    """PDFium in two threads ended the whole program."""
    out = io.BytesIO()
    page = canvas.Canvas(out)
    for i in range(40):
        page.drawString(72, 700, f"Write to {MAIL} {i}")
        page.showPage()
    page.save()
    file = uploads.File("a.pdf", out.getvalue())
    found = await asyncio.gather(*(asyncio.to_thread(files.read, file) for _ in range(4)))
    assert [r.why for r in found] == [""] * 4


async def test_a_message_that_names_a_file_is_no_file(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(pc.desk, monkeypatch)
    url, body = TALKS["chatgpt"]
    message: Any = body("Read the file please")
    message["messages"][0]["metadata"] = {
        "attachments": [
            {
                "id": "file-ABCDEFGHJKLMNPQRSTUVWX",
                "size": 123,
                "name": "offer.pdf",
                "mimeType": PDF,
                "use_case": "my_files",
            }
        ]
    }
    async with pc.app() as app:
        assert (await app.post(url, json=message)).status_code == 200
        for odd in ("null", "3", "true", '"a"', "[]"):
            r = await app.post("https://grok.com/rest/app", content=odd, headers=JSON)
            assert r.status_code == 200, odd
    assert not _asked(said)


JSON = {"content-type": "application/json"}


async def test_the_words_beside_a_file_are_hidden_too(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    _window(pc.desk, monkeypatch, *[{"answer": "hide"}] * 4)
    async with pc.app() as app:
        await app.post(
            "https://chat.mistral.ai/api/files",
            files={"file": ("offer.csv", FILES["offer.csv"])},
            data={"email": MAIL},
        )
        body = pc.up.seen[-1].body
        assert MAIL.encode() not in body and BOB.encode() not in body and b"row,mail" in body
        name = {"fileName": f"{MAIL}.csv", "fileMimeType": "text/csv", "caption": f"to {MAIL}"}
        row = {**name, "content": _b64(FILES["offer.csv"])}
        await app.post("https://grok.com/rest/app-chat/upload-file", json=row)
        said = json.loads(pc.up.seen[-1].body)
    text = base64.b64decode(said["content"]).decode()
    assert MAIL not in text + str(said) and text.startswith("row,mail")
    assert said["fileName"].startswith("[EMAIL_") and said["fileName"].endswith("].csv")
    assert said["caption"].startswith("to [EMAIL_")


def test_a_hidden_name_leaves_a_good_header() -> None:
    head = b'\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\nX: y'
    assert uploads._renamed(head, "a.txt", 'b".txt') == (
        b'\r\nContent-Disposition: form-data; name="file"; filename="b\'.txt"\r\nX: y'
    )


@pytest.mark.parametrize(
    "block",
    [
        {"type": "document", "source": {"type": "base64", "media_type": PDF, "data": "lines"}},
        {"inlineData": {"mimeType": "text/csv", "data": "lines"}},
        {"type": "input_file", "filename": "a.pdf", "file_data": f"data:{PDF};base64,lines"},
        {"type": "file", "file": {"filename": "a.pdf", "file_data": "not base64 at all"}},
    ],
)
def test_a_document_is_seen_however_it_is_written(block: dict[str, Any]) -> None:
    data = "\r\n".join(_b64(b"\n" + FILES["offer.pdf"])[i : i + 76] for i in range(0, 9000, 76))
    block = json.loads(json.dumps(block).replace("lines", json.dumps(data)[1:-1]))
    [it] = uploads.blocks([block])
    read = files.read(it.file)
    assert read.why in ("damaged", "") and (read.why == "") == ("not base64" not in str(block))


async def test_no_answer_is_no_choice(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    said = _window(desk, monkeypatch, {"answer": "stop"}, {"answer": "send"}, {"answer": "hide"})
    make = functools.partial(IN_REQUEST["anthropic"], FILES["offer.pdf"])
    for turn, asked, kept in (("1", 1, False), ("1", 1, False), ("2", 2, True), ("3", 2, True)):
        body = make()
        service.of(desk.app).asking._refused.clear()  # an app that tries again at once
        await _checked(desk, "anthropic", body, count=False, turn=turn)
        assert (len(_asked(said)), bool(list(uploads.blocks(body)))) == (asked, kept)
    assert body == make()  # in clear, as they said, here and nowhere else
    body = make()
    await _checked(desk, "anthropic", body, count=False, turn="3", tool="codex")
    assert len(_asked(said)) == 3 and body != make()


async def test_what_nobody_was_asked_about_goes_the_same_way(desk: Desk) -> None:
    bodies = [IN_REQUEST["anthropic"](FILES["offer.pdf"]) for _ in range(2)]
    for body in bodies:
        await _checked(desk, "anthropic", body, count=True)
        await asyncio.sleep(1.1)  # a PDF says the second it was written
    assert bodies[0] == bodies[1]


async def test_the_note_goes_to_the_site_of_the_file(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    _window(pc.desk, monkeypatch, {"answer": "hide"})
    async with pc.app() as app:
        await SITES["chatgpt"](app, "offer.md", FILES["offer.md"])
        for site, noted in (("claude", False), ("chatgpt", True)):
            url, body = TALKS[site]
            half = json.dumps(body("Hello there X friend")).replace("X", "\\ud83d")
            assert (await app.post(url, content=half, headers=JSON)).status_code == 200
            assert (marks.NOTE in _said(pc.up.seen[-1].body)) == noted


def test_an_answer_in_two_pieces_of_gzip() -> None:
    it = files.Returned({"[EMAIL_00000001]": MAIL}, "gzip")
    data = gzip.compress(b"to [EMAIL_0000") + gzip.compress(b"0001]")
    assert it.feed(data[:20]) + it.feed(data[20:]) == b""
    assert it.finish() == f"to {MAIL}".encode()
    long = files.Returned({}, "")
    long.expects(str(files.RETURNED + 1), PDF)
    assert not long.may_wait and long.feed(b"abc") == b"abc" and long.finish() == b""


@pytest.mark.parametrize("beside", [{"title": f"Write to {MAIL} please"}, {"name": MAIL}])
async def test_the_words_beside_a_picture_are_the_message(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, beside: dict[str, str]
) -> None:
    _window(pc.desk, monkeypatch, {"answer": "send"}, {"answer": "hide"})
    url = "https://grok.com/rest/app-chat/conversations/new"
    picture = f"data:image/png;base64,{_b64(PNG)}"
    async with pc.app() as app:
        r = await app.post(url, json={"message": "look", "image": picture, "size": 9, **beside})
    said = json.loads(pc.up.seen[-1].body)
    assert r.status_code == 200 and MAIL not in str(said)
    assert (said["image"], said["size"]) == (picture, 9)


async def test_the_name_of_a_file_nobody_read_is_hidden(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    _window(pc.desk, monkeypatch, {"answer": "send"})
    async with pc.app() as app:
        await SITES["claude"](app, f"{MAIL}.png", PNG)
    assert MAIL.encode() not in pc.up.seen[-1].body and PNG in pc.up.seen[-1].body


async def test_a_yes_to_a_piece_is_for_that_file(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "send"}, {"answer": "stop"})
    url = "https://chat.mistral.ai/api/upload"
    head = {"content-type": PDF, "content-range": "bytes 0-9/99"}
    async with pc.app() as app:
        first = await app.post(url, content=b"%PDF-1.4 one", headers=head)
        other = await app.post(url, content=b"%PDF-1.4 two", headers=head)
    assert (first.status_code, other.status_code, len(_asked(said))) == (200, 403, 2)


async def test_a_file_without_its_place_does_not_vanish(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    _window(pc.desk, monkeypatch, {"answer": "hide"})
    monkeypatch.setattr(uploads, "_LETTERS", "0")
    real = uploads.Upload.without

    def lost(it: uploads.Upload, given: list[uploads.File]) -> Any:
        body, back = real(it, given)
        return body.replace(b"0" * 24, b"gone"), back

    monkeypatch.setattr(uploads.Upload, "without", lost)
    async with pc.app() as app:
        r = await app.post(
            "https://chat.mistral.ai/api/files",
            files={"file": ("offer.csv", FILES["offer.csv"])},
            data={"note": "x"},
        )
    assert r.status_code == 403 and not pc.up.seen


async def test_a_file_is_restored_beside_the_other_requests(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    where: list[bool] = []
    real = files.Returned.finish

    def finish(it: files.Returned) -> bytes:
        if it.held:
            where.append(threading.current_thread().name.startswith("asyncio_"))
        return real(it)

    monkeypatch.setattr(files.Returned, "finish", finish)
    _window(pc.desk, monkeypatch, {"answer": "hide"})
    async with pc.app() as app:
        await SITES["claude"](app, "offer.pdf", FILES["offer.pdf"])
        made = _arrived(pc, "claude")
        path = "/" + BACK["claude"].split("/", 3)[3]
        pc.up.answers[path] = lambda _: Response(made, media_type=PDF)
        assert MAIL in _texts("offer.pdf", (await app.get(BACK["claude"])).content)
    assert where == [True]


@pytest.mark.parametrize("site", ["chatgpt", "claude", "gemini", "le_chat"])
@pytest.mark.parametrize("answer", ["send", "stop"])
async def test_a_file_too_long_to_read_goes_only_with_a_yes(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, site: str, answer: str
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": answer})
    monkeypatch.setattr(pc.desk.app.state.desktop.chats.proxy, "max_body", 4000)
    data = FILES["offer.pdf"] + b"%" * 5000
    async with pc.app() as app:
        r = await SITES[site](app, "offer.pdf", data)
    [asked] = _asked(said)
    assert asked["unread"] == {"size": 1} and asked["control"] == "input.unread"
    assert r.status_code == (200 if answer == "send" else 403)
    assert any(data in s.body for s in pc.up.seen) == (answer == "send")


async def test_a_message_too_long_to_read_does_not_go(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "send"})
    monkeypatch.setattr(pc.desk.app.state.desktop.chats.proxy, "max_body", 4000)
    async with pc.app() as app:
        r = await app.post(f"https://claude.ai{CHAT}", json={"prompt": "a" * 5000})
    assert r.status_code == 403 and not _asked(said) and not pc.up.seen


@pytest.mark.parametrize("more", [0, 1, 60_000, 65_535, 65_536, 200_000])
@pytest.mark.parametrize("name", ["offer.docx", "offer.pdf"])
def test_a_document_made_longer_is_the_same(name: str, more: int) -> None:
    data = FILES[name]
    longer = uploads.padded(data, len(data) + more)
    assert len(longer) == len(data) + more and _texts(name, longer) == _texts(name, data)
    if not name.endswith("pdf"):
        assert zipfile.ZipFile(io.BytesIO(longer)).testzip() is None


@pytest.mark.parametrize("answer", ["send", "hide"])
async def test_what_was_chosen_for_a_file_is_not_about_the_messages(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    await pc.desk.put("/decide", {"when": "hiding"})
    said = _window(pc.desk, monkeypatch, {"answer": answer}, {"answer": "hide"})
    url, body = TALKS["chatgpt"]
    async with pc.app() as app:
        await SITES["claude"](app, "offer.md", FILES["offer.md"])
        await app.post(url, content=json.dumps(body(f"Write to {MAIL}")), headers=JSON)
    assert MAIL not in _said(pc.up.seen[-1].body)
    assert [q.get("file") or "" for q in _asked(said)] == ["offer.md", ""]


async def test_two_files_with_the_same_values_are_two_questions(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "send"}, {"answer": "stop"})
    async with pc.app() as app:
        first, second = await asyncio.gather(
            SITES["le_chat"](app, "one.md", FILES["offer.md"]),
            SITES["le_chat"](app, "two.md", FILES["offer.md"] + b"\n"),
        )
    assert sorted((first.status_code, second.status_code)) == [200, 403]
    assert {q["file"] for q in _asked(said)} == {"one.md", "two.md"}


@pytest.mark.parametrize("packed", [False, True])
async def test_a_file_given_back_says_its_new_size(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, packed: bool
) -> None:
    _window(pc.desk, monkeypatch, {"answer": "hide"})
    url = "https://claude.ai/api/organizations/o/files/f/contents"
    async with pc.app() as app:
        await _claude(app, "offer.md", FILES["offer.md"])
        made = _arrived(pc, "claude")
        said = {
            "x-served-file-size": str(len(made)),
            "x-other-size": "7",
            "content-md5": "eA==",
            **({"content-encoding": "gzip"} if packed else {}),
        }
        body = gzip.compress(made) if packed else made
        pc.up.answers["/" + url.split("/", 3)[3]] = lambda _: Response(body, headers=said)
        got = await app.get(url)
    assert MAIL.encode() in got.content and len(got.content) != len(made)
    assert got.headers["x-served-file-size"] == str(len(got.content))
    assert got.headers["x-other-size"] == "7" and "content-md5" not in got.headers


GROK_NEW = "https://grok.com/rest/app-chat/conversations/new"


def _message(text: str, content: str | None = None) -> dict[str, Any]:
    content = content or base64.b64encode(FILES["offer.md"]).decode()
    return {"message": text, "files": [{"fileName": "offer.md", "content": content}]}


async def test_a_yes_for_a_file_nobody_read_is_for_that_site_and_that_time(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "send"}, *[{"answer": "stop"}] * 3)
    async with pc.app() as app:
        assert (await SITES["claude"](app, "id.png", PNG)).status_code == 200
        for site in ("chatgpt", "le_chat", "claude"):
            assert (await SITES[site](app, "id.png", PNG)).status_code == 403
    assert len(_asked(said)) == 4


async def test_a_yes_for_a_file_that_cannot_change_is_not_kept(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(_word())) as old, zipfile.ZipFile(out, "w") as new:
        for part in old.namelist():
            body = old.read(part)
            if part == "word/document.xml":
                body = body.replace(b"<w:body>", b"<w:body><!-- " + MAIL.encode() + b" -->")
            new.writestr(part, body)
    answers = ("hide", "send", "hide", "stop")
    said = _window(pc.desk, monkeypatch, *[{"answer": a} for a in answers])
    async with pc.app() as app:
        assert (await SITES["claude"](app, "x.docx", out.getvalue())).status_code == 200
        assert (await SITES["le_chat"](app, "x.docx", out.getvalue())).status_code == 403
    assert len(_asked(said)) == 4


async def test_a_file_in_a_message_is_asked_about_in_each_new_chat(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "send"}, {"answer": "stop"})
    async with pc.app() as app:
        assert (await app.post(GROK_NEW, json=_message("read it"))).status_code == 200
        assert (await app.post(GROK_NEW, json=_message("another chat"))).status_code == 403
    assert len(_asked(said)) == 2


async def test_a_file_repeated_in_a_chat_is_asked_about_once_it_went(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    await pc.desk.put("/decide", {"when": "hiding"})
    talk = "https://grok.com/rest/app-chat/conversations/0f3a6c1e-77aa/responses"
    answers = ("send", "stop", "send")
    said = _window(pc.desk, monkeypatch, *[{"answer": a} for a in answers])
    async with pc.app() as app:
        # The file was allowed and its message cancelled: nothing went, and nothing is kept.
        await app.post(talk, json=_message("write to carl" + "@" + "acme-widgets.com"))
        for text in ("read it", "and now"):
            assert (await app.post(talk, json=_message(text))).status_code == 200
    assert [q["file"] for q in _asked(said)] == ["offer.md", "", "offer.md"]


@pytest.mark.parametrize("answer", ["send", "hide"])
async def test_a_file_written_without_the_usual_end_goes(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    _window(pc.desk, monkeypatch, {"answer": answer})
    text = f"Write to {MAIL} please"
    text += "." * (len(text) % 3 == 0)
    body = _message("read it", base64.b64encode(text.encode()).decode().rstrip("="))
    async with pc.app() as app:
        assert (await app.post(GROK_NEW, json=body)).status_code == 200
    sent = json.loads(pc.up.seen[-1].body)["files"][0]["content"]
    assert (MAIL in base64.b64decode(sent + "==").decode()) == (answer == "send")


@pytest.mark.parametrize("end", ["", ".pl"])
async def test_an_address_at_the_end_of_a_name_is_seen(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, end: str
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "hide"})
    name = "notes " + (MAIL if not end else MAIL.replace(".com", end))
    async with pc.app() as app:
        await SITES["le_chat"](app, name, b"nothing here at all")
    assert len(_asked(said)) == 1
    assert b"acme-widgets" not in pc.up.seen[-1].body


async def test_two_files_as_long_keep_their_own_size(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "hide"})
    data = FILES["offer.pdf"]
    async with pc.app() as app:
        for name in ("offer.pdf", "clip.mp4"):
            told = {"file_name": name, "file_size": len(data)}
            await app.post("https://chatgpt.com/backend-api/files", json=told)
        await app.put("https://files.oaiusercontent.com/file-1/raw?sig=x", content=data)
    assert len(pc.up.seen[-1].body) == json.loads(pc.up.seen[0].body)["file_size"]
    assert _asked(said)[0]["file"] == "offer.pdf"
    assert MAIL not in _texts("offer.pdf", pc.up.seen[-1].body)


async def test_a_very_long_file_goes_with_a_yes(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "send"})
    chats = pc.desk.app.state.desktop.chats
    long = chats.proxy.max_body * 4 + 1
    assert str(chats.engine.master.options.body_size_limit) == f"{chats.proxy.longest}b"
    assert chats.proxy.longest > long
    monkeypatch.setattr(chats.proxy, "max_body", 4000)
    async with pc.app() as app:
        sent = await SITES["le_chat"](app, "talk.mp4", b"\x00" * 20_000)
    assert sent.status_code == 200
    assert len(_asked(said)) == 1


def test_a_long_list_fits_in_what_the_site_was_told() -> None:
    told = uploads.Announced()
    head = [("content-type", "application/json")]
    req = uploads.Request(
        "POST",
        "chatgpt.com",
        "/backend-api/files",
        head,
        json.dumps({"file_name": "a.xlsx", "file_size": 600_000}).encode(),
    )
    assert told.note(req, 10**8) is not None
    assert told.find(600_000, "xlsx") == ("a.xlsx", 600_000 + 60_000 + 200_000)


def test_a_small_answer_that_opens_to_a_long_one_is_let_go(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "RETURNED", 1_000_000)
    it = files.Returned({"[EMAIL_00000001]": MAIL}, "gzip")
    out = it.feed(gzip.compress(b"a" * 5_000_000)) + it.finish()
    assert out == b"a" * 5_000_000
    assert it.held is None


def test_only_an_answer_that_may_go_on_is_not_waited_for() -> None:
    for kind, waits in (("application/octet-stream", True), ("application/connect+proto", False)):
        it = files.Returned({}, "")
        it.expects("", kind)
        assert it.may_wait == waits


@pytest.mark.parametrize("when", ["never", "stopped"])
async def test_files_are_asked_about_whatever_was_chosen_for_messages(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "hide"}, {"answer": "stop"})
    view = await pc.desk.put("/decide", {"when": when})
    assert view["decide"]["files"] == "ask"
    async with pc.app() as app:
        assert (await SITES["claude"](app, "a.md", FILES["offer.md"])).status_code == 200
        assert MAIL.encode() not in pc.up.seen[-1].body
        assert (await SITES["claude"](app, "id.png", PNG)).status_code == 403
    assert len(_asked(said)) == 2


async def test_files_go_hidden_without_a_question(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "stop"})
    assert (await pc.desk.put("/decide/files", {"files": "hide"}))["files"] == "hide"
    async with pc.app() as app:
        for name, data in FILES.items():
            assert (await SITES["claude"](app, name, data)).status_code == 200
            assert MAIL not in _texts(name, _arrived(pc, "claude"))
        assert not _asked(said)
        assert (await SITES["claude"](app, "id.png", PNG)).status_code == 403
    assert len(_asked(said)) == 1


async def test_files_are_left_alone(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    said = _window(pc.desk, monkeypatch)
    await pc.desk.put("/decide/files", {"files": "off"})
    talk = "https://grok.com/rest/app-chat/conversations/0f3a6c1e-77aa/responses"
    async with pc.app() as app:
        for name, data in {**FILES, "id.png": PNG}.items():
            for site in ("claude", "chatgpt"):
                assert (await SITES[site](app, name, data)).status_code == 200
                assert _arrived(pc, site).startswith(data[:200])
        sent = await app.post(talk, json=_message(f"write to {BOB}"))
        assert sent.status_code == 200
    body = pc.up.seen[-1].body
    assert base64.b64encode(FILES["offer.md"]) in body
    assert BOB.encode() not in body
    assert not [q for q in _asked(said) if q["file"]]


async def test_a_picture_given_to_a_chat_is_covered_when_pictures_are_read(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "stop"})
    covered = b"\x89PNG\r\n\x1a\n" + b"\x01" * 90

    show = AsyncMock(return_value=SimpleNamespace(data=covered, unread="", held=False))
    monkeypatch.setattr(pc.desk.app.state.desktop.svc.guard.pictures, "show", show)
    monkeypatch.setattr(files.attached, "on", lambda _: True)
    async with pc.app() as app:
        assert (await SITES["claude"](app, "card.png", PNG)).status_code == 200
        assert _arrived(pc, "claude") == covered
        assert (await SITES["chatgpt"](app, "card.png", PNG)).status_code == 200
        said_size = json.loads(pc.up.seen[-2].body)["file_size"]
        show.return_value.data = PNG
        assert (await SITES["chatgpt"](app, "card.png", PNG)).status_code == 200
    # ChatGPT refuses a picture that is not as long as it was told.
    assert said_size == len(covered_sent := pc.up.seen[-3].body) and covered_sent.startswith(
        covered
    )
    assert not covered_sent[len(covered) :].strip()
    assert json.loads(pc.up.seen[-2].body)["file_size"] == len(pc.up.seen[-1].body)
    assert not _asked(said)


@pytest.mark.parametrize(
    ("size", "most"), [(20_000, 500_000), (1_250_000, 4e6), (13_000_000, 13.1e6)]
)
def test_the_room_of_a_picture_is_what_covering_it_may_take(size: int, most: float) -> None:
    told = uploads.Announced()
    body = json.dumps({"file_name": "a.png", "file_size": size}).encode()
    req = uploads.Request("POST", "chatgpt.com", "/backend-api/files", [], body)
    assert told.note(req, 32_000_000) is None
    said = told.note(req, 32_000_000, pictures=True)
    assert said is not None
    assert min(3 * size, max(size, 3_750_000)) <= json.loads(said.body)["file_size"] <= most


async def test_a_question_about_a_file_holds_nothing_else() -> None:
    typed = Typed()
    typed.asking("me", (), held=True)
    typed.asking("me", (" ",), held=True)
    assert not await asyncio.wait_for(typed.cancelled("me", "any title", 0), 1)
    typed.answered("me", (), cancelled=True)
    typed.answered("me", ("", " "), cancelled=True)
    assert not await typed.cancelled("me", "any title", 0)
    typed.answered("me", ("", "write to Ada"), cancelled=True)
    assert await typed.cancelled("me", "Title for: write to Ada", 0)
