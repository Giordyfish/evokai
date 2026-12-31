"""The files given to the chats and made by them: hidden, asked about, and shown again."""

# ruff: file-ignore[redefined-while-unused] (fixtures)

from __future__ import annotations

import base64
import io
import json
from typing import Any

import httpx
import pytest
from docx import Document as Word
from reportlab.pdfgen import canvas
from starlette.responses import Response

from evokai.desktop import files, service
from evokai.gateway import instructions, marks, rules, uploads
from evokai.gateway.service import GatewayPerson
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


async def _checked(desk: Desk, kind: str, body: dict[str, Any], **how: Any) -> uploads.InRequest:
    mine = service.of(desk.app)
    gws = mine.svc.gateway
    gw = await mine._gateway()
    person = GatewayPerson(gw.id, await mine._key_id(), "me")
    policy = rules.policy(mine.svc.guard, gw, person, "claude_code")
    asked = uploads.InRequest(gw, person, policy, "claude_code", "anthropic", "", **how)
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
    broken = IN_REQUEST["anthropic"](b"%PDF-1.4 nothing to read in here at all, it is damaged")
    await desk.ask(broken["messages"][0]["content"])
    assert not list(uploads.blocks(json.loads(desk.sent[-1].content)))


async def test_nobody_to_ask_means_nothing_in_clear(desk: Desk) -> None:
    body = IN_REQUEST["anthropic"](FILES["offer.pdf"])
    await _checked(desk, "anthropic", body, count=True)
    [it] = uploads.blocks(body)
    assert MAIL not in _texts("offer.pdf", it.file.data)
