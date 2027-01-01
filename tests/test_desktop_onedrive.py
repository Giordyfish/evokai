"""The files given to Microsoft 365 Copilot: its page puts them in the person's OneDrive."""

# ruff: file-ignore[redefined-while-unused] (fixtures)

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import socket
import ssl
import zipfile
from typing import Any

import httpx
import pytest

from evokai.desktop import ask, chats, copilot_files, system
from evokai.gateway.proxy.adapters import Answer, Request
from tests.proxy_harness import client_ssl
from tests.test_desktop_chats import MAIL, Pc, computer, pc  # ruff: ignore[unused-import] (fixtures)
from tests.test_desktop_files import FILES, _texts
from tests.test_desktop_service import Desk, _window, desk  # ruff: ignore[unused-import] (a fixture)

HOST = "acme-my.sharepoint.com"
SESSION = f"https://{HOST}/personal/ada/_api/v2.0/drive/items/01ABC/uploadSession?guid=1"
COPILOT = "https://copilot.cloud.microsoft"
ADA = "ada" + "@" + "acme-widgets.com"


def _app(pc: Pc) -> httpx.AsyncClient:
    """A browser: it trusts both certificates."""
    port = pc.desk.app.state.desktop.chats.engine.port
    roots = client_ssl(pc.desk.home / "certificate" / "root.crt")
    roots.load_verify_locations(str(pc.desk.home / copilot_files.FOLDER / "root.crt"))
    return httpx.AsyncClient(proxy=f"http://127.0.0.1:{port}", verify=roots, timeout=10)


async def _on(pc: Pc) -> dict[str, Any]:
    return (await pc.desk.put("/chats/onedrive", {"on": True}))["chats"]["onedrive"]


async def _put(
    app: httpx.AsyncClient,
    data: bytes,
    start: int = 0,
    end: int = 0,
    origin: str = COPILOT,
    to: str = "",
) -> httpx.Response:
    end = end or len(data)
    ranged = {"content-range": f"bytes {start}-{end - 1}/{len(data)}"}
    kind = {"content-type": "application/octet-stream"}
    headers = {**ranged, **kind, **({"origin": origin} if origin else {})}
    return await app.put(SESSION + to, content=data[start:end], headers=headers)


async def test_onedrive_is_left_alone_until_the_person_asks(pc: Pc) -> None:
    seen = (await pc.desk.get("/protection"))["chats"]["onedrive"]
    assert (seen["on"], seen["running"]) == (False, False)
    assert "sharepoint" not in await pc.pac()
    assert pc.desk.app.state.desktop.chats.proxy.connect(HOST, 443) == "tunnel"
    assert not (pc.desk.home / copilot_files.FOLDER).exists() and len(pc.computer.trusted) == 1


@pytest.mark.parametrize("name", FILES)
async def test_a_file_given_to_copilot_reaches_onedrive_with_its_data_hidden(
    pc: Pc, name: str
) -> None:
    before = pc.computer.trusted
    seen = await _on(pc)
    assert (seen["on"], seen["running"], seen["problem"]) == (True, True, "")
    assert 'dnsDomainIs(host, "-my.sharepoint.com")' in await pc.pac()
    assert pc.computer.trusted[:1] == before and len(pc.computer.trusted) == 2
    async with _app(pc) as app:
        r = await _put(app, FILES[name])
        # The other AIs go on with the certificate they had.
        assert (await app.get("https://claude.ai/")).status_code < 500
    sent = pc.up.seen[-2]
    assert r.status_code == 200 and sent.host == HOST
    assert sent.headers["content-range"] == f"bytes 0-{len(sent.body) - 1}/{len(sent.body)}"
    text = _texts(name, sent.body)
    assert "[EMAIL_" in text and ADA not in text
    told = await pc.desk.get("/activity?days=7")
    assert "m365_copilot" in json.dumps(told)


@pytest.mark.parametrize(
    "origin", ["", f"https://{HOST}", "https://copilot.cloud.microsoft.example.net", "null"]
)
async def test_every_other_document_goes_as_it_is(pc: Pc, origin: str) -> None:
    await _on(pc)
    data = FILES["offer.docx"]
    async with _app(pc) as app:
        await _put(app, data, origin=origin)
        assert pc.up.seen[-1].body == data
        # Part of a large one, which its program sends alone.
        await _put(app, data, 10, 400, origin=origin)
        assert pc.up.seen[-1].body == data[10:400]
        headers = {"range": "bytes=5-9", "accept-encoding": "br", "origin": COPILOT}
        await app.get(f"https://{HOST}/personal/ada/upload/files/offer.docx", headers=headers)
        got = pc.up.seen[-1].headers
        assert (got["range"], got["accept-encoding"]) == ("bytes=5-9", "br")
        body = {"note": ADA}
        await app.post(f"https://{HOST}/_api/web", json=body, headers={"origin": COPILOT})
        assert json.loads(pc.up.seen[-1].body) == body


async def test_a_file_in_pieces_is_read_whole_and_goes_at_once(pc: Pc) -> None:
    await _on(pc)
    data = FILES["offer.docx"]
    third = len(data) // 3
    async with _app(pc) as app:
        seen = len(pc.up.seen)
        first = await _put(app, data, 0, third)
        assert first.status_code == 202 and first.headers["access-control-allow-origin"] == "*"
        assert first.json()["nextExpectedRanges"] == [f"{third}-{len(data) - 1}"]
        await _put(app, data, third, 2 * third)
        await _put(app, data, third, 2 * third)  # the page tries a piece again
        assert len(pc.up.seen) == seen
        last = await _put(app, data, 2 * third)
        assert last.status_code == 200 and len(pc.up.seen) == seen + 1
        sent = pc.up.seen[-1]
        assert sent.headers["content-range"] == f"bytes 0-{len(sent.body) - 1}/{len(sent.body)}"
        assert sent.headers["content-length"] == str(len(sent.body))
        assert "[EMAIL_" in (text := _texts("offer.docx", sent.body)) and ADA not in text
        # OneDrive may not take it the first time: the page sends the end again.
        assert (await _put(app, data, 2 * third)).status_code == 200
        assert pc.up.seen[-1].body == sent.body
        # Without the pieces before it nothing can be read: it does not go.
        seen = len(pc.up.seen)
        r = await _put(app, data, 2 * third, to="2")
        assert r.status_code == 403 and "missing" in r.text and len(pc.up.seen) == seen


async def test_the_window_asks_about_it_and_a_cancelled_one_does_not_go(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _on(pc)
    said = _window(pc.desk, monkeypatch, {"answer": "stop"}, {"answer": "send"})
    async with _app(pc) as app:
        seen = len(pc.up.seen)
        r = await _put(app, FILES["offer.docx"])
        assert r.status_code == 403 and r.headers["access-control-allow-origin"] == "*"
        await _put(app, FILES["offer.docx"])  # the page tries again by itself: nobody is asked
        assert len(pc.up.seen) == seen
        await _put(app, FILES["offer.pdf"])
        assert pc.up.seen[-1].body == FILES["offer.pdf"]
    asked = [v for e, v in said if e == "decide"]
    assert len(asked) == 2 and asked[0]["file"] == ".docx"
    assert asked[0]["tool"] == "Microsoft 365 Copilot"


async def test_a_file_too_long_to_be_read_goes_only_with_a_yes(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _on(pc)
    proxy = pc.desk.app.state.desktop.chats.proxy
    data = FILES["offer.pdf"]
    monkeypatch.setattr(chats, "MOST_AT_ONCE", len(data) - 1)
    said = _window(pc.desk, monkeypatch, {"answer": "stop"}, {"answer": "send"})
    half = len(data) // 2
    async with _app(pc) as app:
        seen = len(pc.up.seen)
        assert (await _put(app, data, 0, half)).status_code == 403
        assert (await _put(app, data, half)).status_code == 403 and len(pc.up.seen) == seen
        monkeypatch.setattr(ask, "AGAIN_SECONDS", 0)
        pc.desk.app.state.desktop.asking._refused.clear()
        await _put(app, data, 0, half)
        await _put(app, data, half)
    assert b"".join(s.body for s in pc.up.seen[seen:]) == data
    assert len([e for e, _ in said if e == "decide"]) == 2 and proxy.connect(HOST, 443)


async def test_a_certificate_refused_leaves_the_chats_as_they_were(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    add = pc.computer.add

    def refuse(root: Any) -> None:
        if copilot_files.FOLDER in str(root):
            raise system.NotPossible("refused", "the person said no")
        add(root)

    monkeypatch.setattr(pc.computer, "add", refuse)
    seen = await pc.desk.put("/chats/onedrive", {"on": True})
    assert seen["chats"]["onedrive"]["on"] is False
    assert seen["chats"]["onedrive"]["problem"] == "refused"
    assert seen["chats"]["running"] is True and seen["chats"]["problem"] == ""
    assert "sharepoint" not in (text := await pc.pac()) and "claude.ai" in text
    assert not list((pc.desk.home / copilot_files.FOLDER).glob("*"))


async def test_turned_off_it_takes_its_certificate_away(pc: Pc) -> None:
    await _on(pc)
    data = FILES["offer.docx"]
    async with _app(pc) as app:
        await _put(app, data)
        assert pc.up.seen[-1].body != data
        seen = await pc.desk.put("/chats/onedrive", {"on": False})
        assert seen["chats"]["onedrive"]["running"] is False and seen["chats"]["running"] is True
        await _put(app, data)  # on the connection of before
        assert pc.up.seen[-1].body == data
    assert len(pc.computer.trusted) == 1 and "sharepoint" not in await pc.pac()
    assert not (pc.desk.home / copilot_files.FOLDER / "root.crt").exists()
    await _on(pc)
    await pc.desk.put("/chats", {"on": False})
    assert pc.computer.trusted == []
    await pc.desk.put("/chats", {"on": True})
    assert (await pc.desk.get("/protection"))["chats"]["onedrive"]["on"] is False


async def test_it_follows_the_choice_about_copilot_and_the_pause(pc: Pc) -> None:
    await _on(pc)
    await pc.desk.put("/tools/m365_copilot", {"choice": "pass"})
    assert "sharepoint" not in await pc.pac() and len(pc.computer.trusted) == 1
    await pc.desk.put("/tools/m365_copilot", {"choice": "protect"})
    assert "sharepoint" in await pc.pac()
    await pc.desk.put("/pause", {"paused": True, "minutes": 5})
    assert pc.computer.url is None and len(pc.computer.trusted) == 2
    await pc.desk.put("/pause", {"paused": False})
    assert (await pc.desk.get("/protection"))["chats"]["onedrive"]["running"] is True


async def test_a_program_that_refuses_the_certificate_is_said(pc: Pc) -> None:
    await _on(pc)
    async with pc.app() as app:  # it trusts only the other certificate
        for _ in range(chats.LEFT_TIMES):  # it only leaves, and goes on trying
            with pytest.raises(httpx.ConnectError):
                await app.get(f"https://{HOST}/")
    assert (await pc.desk.get("/protection"))["chats"]["onedrive"]["refusedAt"]


def test_the_certificate_for_onedrive_signs_nothing_else(tmp_path: Any) -> None:
    made = chats.onedrive_certificate(tmp_path).make()
    assert made.permitted == ["sharepoint.com"]
    assert chats.onedrive_certificate(tmp_path).load() is not None


def test_the_pieces_are_held_within_a_room_and_not_for_long(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pieces = copilot_files.Pieces()
    monkeypatch.setattr(copilot_files, "MOST_HELD", 27)

    def at(n: int, start: int, data: bytes) -> copilot_files.Piece:
        said = [("content-range", f"bytes {start}-{start + len(data) - 1}/9")]
        found = pieces.of(Request("PUT", HOST, f"/{n}", said, data))
        assert found is not None
        return found

    def piece(n: int, start: int, data: bytes) -> bytes | Answer | None:
        return pieces.add(at(n, start, data), data)

    for n in range(3):
        assert isinstance(piece(n, 0, b"abc"), Answer)
    assert piece(3, 0, b"abc") is None  # those on their way are not lost for another
    assert piece(0, 3, b"defghi") == piece(0, 3, b"defghi") == b"abcdefghi"
    assert isinstance(piece(3, 0, b"abc"), Answer) and len(pieces) == 3  # the place of a whole one
    # A yes for a file too long takes no room, and no place is taken from it.
    pieces.let(at(9, 0, b"abc"))
    assert pieces.passes(at(9, 3, b"def")) and not pieces.passes(at(8, 3, b"def"))
    monkeypatch.setattr(copilot_files, "WAIT_SECONDS", -1)
    assert piece(3, 3, b"defghi") is None and not len(pieces)
    assert not pieces.passes(at(9, 6, b"ghi"))
    wrong = Request("PUT", HOST, "/", [("content-range", "bytes 0-9/5")], b"abc")
    assert pieces.of(wrong) is None


CODED = base64.b64encode(f"Write to {ADA}".encode()).decode()
MAIL_FILE = (
    "From: a\r\nSubject: x\r\nMIME-Version: 1.0\r\nContent-Type: text/plain\r\n"
    f"Content-Transfer-Encoding: base64\r\n\r\n{CODED}\r\n"
)


@pytest.mark.parametrize(
    "data",
    [
        MAIL_FILE.encode(),
        f"From a Fri Jan  1\n{MAIL_FILE}".encode(),
        b"%!PS-Adobe-3.0\n(ada) show\n",
        b"{\\rtf1 ada}",
        b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg"><image href="x"/></svg>',
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 200,
    ],
)
async def test_a_file_that_cannot_be_read_goes_only_with_a_yes(
    pc: Pc, monkeypatch: pytest.MonkeyPatch, data: bytes
) -> None:
    await _on(pc)
    said = _window(pc.desk, monkeypatch, {"answer": "stop"})
    async with _app(pc) as app:
        seen = len(pc.up.seen)
        assert (await _put(app, data)).status_code == 403 and len(pc.up.seen) == seen
    assert [v["canHide"] for e, v in said if e == "decide"] == [False]


def test_the_kind_of_a_file_is_known_from_what_it_holds() -> None:
    assert [copilot_files.kind_of(FILES[n]) for n in FILES] == ["docx", "", "txt", "txt"]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
    assert copilot_files.kind_of(out.getvalue()) == "epub"
    drawing = b'\n<?xml version="1.0"?><!-- a --><!DOCTYPE svg>\n<svg></svg>'
    assert copilot_files.kind_of(drawing) == "svg"
    assert copilot_files.kind_of(b"<!DOCTYPE html><html><svg></svg></html>") == "txt"
    # Made to keep a pattern busy for ever: it ends at once.
    assert copilot_files.kind_of(b"<!--" + b"--><!--" * 250) == "txt"
    assert copilot_files.kind_of(b"Received: three boxes, on Friday") == "txt"
    assert copilot_files.kind_of(b"Subject: =?utf-8?B?QWRh?=\n\nHello") == "eml"


@pytest.mark.parametrize("method", ["POST", "PATCH"])
async def test_a_file_sent_with_its_own_type_is_read_too(pc: Pc, method: str) -> None:
    await _on(pc)
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    headers = {"origin": COPILOT, "content-type": kind}
    async with _app(pc) as app:
        await app.request(method, SESSION, content=FILES["offer.docx"], headers=headers)
        assert pc.up.seen[-1].body != FILES["offer.docx"]
        for other in ("application/json; charset=utf-8", "application/atom+xml", "text/xml"):
            await app.request(
                method, SESSION, content=b"<a/>", headers={**headers, "content-type": other}
            )
            assert pc.up.seen[-1].body == b"<a/>"


async def test_a_choice_elsewhere_does_not_disturb_onedrive(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _on(pc)
    added: list[str] = []
    monkeypatch.setattr(pc.computer, "add", lambda root: added.append(str(root)))
    engine = pc.desk.app.state.desktop.chats.engine
    apart = engine.apart
    await pc.desk.put("/tools/cursor", {"choice": "pass"})
    assert engine.apart is apart and not [a for a in added if copilot_files.FOLDER in a]


async def test_a_certificate_refused_later_is_not_called_protection(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _on(pc)
    await pc.desk.put("/pause", {"paused": True, "minutes": 5})

    def refuse(root: Any) -> None:
        if copilot_files.FOLDER in str(root):
            raise system.NotPossible("refused", "the person said no")

    monkeypatch.setattr(pc.computer, "add", refuse)
    await pc.desk.put("/pause", {"paused": False})
    seen = (await pc.desk.get("/protection"))["chats"]
    assert (seen["onedrive"]["on"], seen["onedrive"]["running"]) == (True, False)
    assert seen["onedrive"]["problem"] == "refused" and seen["running"] is True


async def test_copilot_blocked_takes_no_file(pc: Pc) -> None:
    await _on(pc)
    await pc.desk.put("/tools/m365_copilot", {"choice": "block"})
    async with _app(pc) as app:
        seen = len(pc.up.seen)
        r = await _put(app, FILES["offer.docx"])
        assert r.status_code == 403 and "blocked" in r.text and len(pc.up.seen) == seen


async def test_a_program_that_only_leaves_is_not_a_refusal_at_once(pc: Pc) -> None:
    await _on(pc)
    proxy = pc.desk.app.state.desktop.chats.proxy
    port = pc.desk.app.state.desktop.chats.engine.port

    def leave() -> None:
        sent, got = ssl.MemoryBIO(), ssl.MemoryBIO()
        tls = ssl.create_default_context().wrap_bio(got, sent, server_hostname=HOST)
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(f"CONNECT {HOST}:443 HTTP/1.1\r\nHost: {HOST}:443\r\n\r\n".encode())
            s.recv(500)
            with contextlib.suppress(ssl.SSLWantReadError):
                tls.do_handshake()
            s.sendall(sent.read())
            s.recv(10)

    for n in range(chats.LEFT_TIMES):
        assert not proxy.untrusted
        await asyncio.to_thread(leave)
        for _ in range(100):
            if len(proxy._left) > n:
                break
            await asyncio.sleep(0.02)
    assert proxy.untrusted


def test_a_program_that_says_it_refuses_is_believed(pc: Pc) -> None:
    proxy = pc.desk.app.state.desktop.chats.proxy
    said = "The client does not trust the proxy's certificate for {} (tlsv1 alert unknown ca)"
    proxy.distrusted("claude.ai", said.format("claude.ai"))
    assert not proxy.untrusted
    proxy.distrusted(HOST, said.format(HOST))
    assert proxy.untrusted


def test_a_damaged_certificate_is_not_taken_for_the_other(tmp_path: Any) -> None:
    made = chats.onedrive_certificate(tmp_path)
    made.make()
    made.root.write_text("")
    assert made.load() is None
    assert system._named(made.root) == copilot_files.ORG
    assert system._named(tmp_path / "certificate" / "root.crt") == system.NAME
