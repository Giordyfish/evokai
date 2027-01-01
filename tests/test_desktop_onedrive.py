"""The files given to Microsoft 365 Copilot: its page puts them in the person's OneDrive."""

# ruff: file-ignore[redefined-while-unused] (fixtures)

from __future__ import annotations

import json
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
    app: httpx.AsyncClient, data: bytes, start: int = 0, end: int = 0, origin: str = COPILOT
) -> httpx.Response:
    end = end or len(data)
    ranged = {"content-range": f"bytes {start}-{end - 1}/{len(data)}"}
    kind = {"content-type": "application/octet-stream"}
    headers = {**ranged, **kind, **({"origin": origin} if origin else {})}
    return await app.put(SESSION, content=data[start:end], headers=headers)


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
        # Without the pieces before it nothing can be read: it does not go.
        assert (await _put(app, data, 2 * third)).status_code == 403
        assert len(pc.up.seen) == seen + 1
    assert not len(pc.desk.app.state.desktop.chats.proxy.pieces)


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
    assert "sharepoint" not in await pc.pac()
    await pc.desk.put("/tools/m365_copilot", {"choice": "protect"})
    assert "sharepoint" in await pc.pac()
    await pc.desk.put("/pause", {"paused": True, "minutes": 5})
    assert pc.computer.url is None and len(pc.computer.trusted) == 2
    await pc.desk.put("/pause", {"paused": False})
    assert (await pc.desk.get("/protection"))["chats"]["onedrive"]["running"] is True


async def test_a_program_that_refuses_the_certificate_is_said(pc: Pc) -> None:
    await _on(pc)
    async with pc.app() as app:  # it trusts only the other certificate
        with pytest.raises(httpx.ConnectError):
            await app.get(f"https://{HOST}/")
    assert (await pc.desk.get("/protection"))["chats"]["onedrive"]["refusedAt"]


def test_the_certificate_for_onedrive_signs_nothing_else(tmp_path: Any) -> None:
    made = chats.onedrive_certificate(tmp_path).make()
    assert made.permitted == ["sharepoint.com"]
    assert chats.onedrive_certificate(tmp_path).load() is not None


def test_the_pieces_of_few_files_are_held_and_not_for_long(monkeypatch: pytest.MonkeyPatch) -> None:
    pieces = copilot_files.Pieces()

    def piece(n: int, start: int, data: bytes) -> bytes | Answer | None:
        said = [("content-range", f"bytes {start}-{start + len(data) - 1}/9")]
        req = Request("PUT", HOST, f"/{n}", said, data)
        at = pieces.of(req)
        assert at is not None
        return pieces.add(at, data)

    for n in range(copilot_files.MOST + 2):
        assert isinstance(piece(n, 0, b"abc"), Answer)
    assert len(pieces) == copilot_files.MOST and piece(0, 3, b"defghi") is None
    assert piece(5, 3, b"defghi") == b"abcdefghi"
    monkeypatch.setattr(copilot_files, "WAIT_SECONDS", -1)
    assert piece(4, 3, b"defghi") is None and not len(pieces)
    wrong = Request("PUT", HOST, "/", [("content-range", "bytes 0-9/5")], b"abc")
    assert pieces.of(wrong) is None
