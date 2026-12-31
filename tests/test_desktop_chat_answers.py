"""claude.ai and Gemini as they are since December 2026: the answer comes on another request.

The shapes are the ones recorded on the sites on 2026-12-31, with other texts and numbers.
"""

from __future__ import annotations

import base64
import gzip
import json
from typing import Any
from urllib.parse import parse_qs, urlencode

import pytest
from starlette.responses import Response

from evokai.desktop.chats import Values
from evokai.gateway import chat_answers, marks, masking, wire
from tests.test_desktop_chats import MAIL, Pc, computer, pc  # ruff: ignore[unused-import] (fixtures)
from tests.test_desktop_service import desk  # ruff: ignore[unused-import] (a fixture)

TALK = "e63f2301-ddd0-4a2e-82b6-03398d363e73"
MINE = "3ab6af84-d889-47aa-b91d-a854e42e88a2"
THEIRS = "513d81f8-9cea-42c1-8863-813346833277"
RPC = "/claudeai-rpc/example.bard.api.v1alpha.ConversationService/"
SESSION = "/v1/processSession"
GEMINI = "https://" + chat_answers.GEMINI_HOST
MARK = "> 🪄 **Evokai** · 1 value hidden\n\n"
TOKEN = "[EMAIL_00000001]"


def pb(*fields: tuple[int, Any]) -> bytes:
    """A protobuf message."""
    out = b""
    for number, value in fields:
        if isinstance(value, int):
            out += wire._write_varint(number << 3) + wire._write_varint(value)
            continue
        data = value.encode() if isinstance(value, str) else value
        out += wire._write_varint(number << 3 | 2) + wire._write_varint(len(data)) + data
    return out


def message(number: str, role: int) -> bytes:
    return pb((3, pb((1, number), (2, TALK), (3, role), (9, pb((1, 1798750377))))))


def group(name: str, number: str) -> bytes:
    return pb((4, pb((1, f"dgrp_{name}"), (2, number), (4, 1))))


def block(name: str, text: str, *, ended: bool = False, whose: str = "") -> bytes:
    said: list[tuple[int, Any]] = [(1, f"cblk_{name}"), (2, f"dgrp_{whose or name}")]
    said += [(4, 1)] if ended else []
    return pb((5, pb(*said, *([(9, text)] if text else []), (10, pb((1, 2))))))


def update(*parts: bytes) -> bytes:
    return pb((1, pb((10, pb((1, "1798750378594-0"))), (11, 2), (1, b"".join(parts)))))


def added(name: str, text: str) -> bytes:
    return pb((1, pb((10, pb((1, "1798750378787-0"))), (2, pb((1, f"cblk_{name}"), (2, text))))))


def stream(*messages: bytes, packed: bool = False) -> bytes:
    out = b"".join(
        wire.envelope(1, gzip.compress(m)) if packed else wire.envelope(0, m) for m in messages
    )
    return out + wire.envelope(2, b'{"metadata":{"Stream-Close-Reason":["cadence"]}}')


def texts(body: bytes, field: tuple[str, ...] = (".1.1.5.9", ".1.2.2")) -> list[str]:
    """What the page is given to draw, piece by piece."""
    out: list[str] = []
    for flags, payload in wire.envelopes(body) or []:
        if flags & 2:
            continue
        data = gzip.decompress(payload) if flags & 1 else payload

        def see(where: str, text: str) -> str:
            if where in field:
                out.append(text)
            return text

        wire.Reader(see).body(data, "application/proto")
    return out


def values(**marked: str) -> Values:
    out = Values()
    out.remember({TOKEN: "Ada"})
    out.lock = True
    out.marked.update(marked)
    return out


def claude(body: bytes, known: Values, size: int = 7) -> bytes:
    """An answer of claude.ai as the page gets it, in small pieces."""
    kind = "application/connect+proto"
    answer = chat_answers.Elsewhere(chat_answers.Shown(known), kind)
    return b"".join(answer.feed(body[i : i + size]) for i in range(0, len(body), size)) + (
        answer.finish()
    )


@pytest.mark.parametrize("packed", [False, True])
def test_an_answer_of_claude_in_pieces(packed: bool) -> None:
    known = values(**{THEIRS: MARK})
    lock = marks.LOCK
    body = stream(
        update(message(MINE, 1), group("q", MINE), block("q", f"Write to {TOKEN}", ended=True)),
        update(message(THEIRS, 2)),
        update(group("a", THEIRS), block("a", f"To {TOKEN[:5]}")),
        added("a", f"{TOKEN[5:]} and"),
        added("a", " more"),
        update(block("a", f"To {TOKEN} and more", ended=True)),
        update(group("b", THEIRS), block("b", TOKEN[:3])),
        added("b", TOKEN[3:]),
        packed=packed,
    )
    assert texts(claude(body, known)) == [
        f"Write to {masking.covered(TOKEN)}",
        f"{MARK}To ",
        f"{lock}Ada and",
        " more",
        f"{MARK}To {lock}Ada and more",
        f"{lock}Ada",  # the mark is on the first text alone
    ]
    # Opened again: the same, whole. Without the mark's number, the values alone.
    again = stream(
        update(message(MINE, 1), group("q", MINE), block("q", f"Write to {TOKEN}", ended=True)),
        update(message(THEIRS, 2), group("a", THEIRS), block("a", f"To {TOKEN}", ended=True)),
    )
    assert texts(claude(again, known))[1] == f"{MARK}To {lock}Ada"
    assert texts(claude(again, values()))[1] == f"To {lock}Ada"


def test_an_answer_of_claude_that_begins_with_a_hidden_value() -> None:
    body = stream(
        update(message(THEIRS, 2), group("a", THEIRS), block("a", TOKEN[:6])),
        added("a", TOKEN[6:] + "!"),
        added("a", "?"),
    )
    assert texts(claude(body, values(**{THEIRS: MARK}))) == [
        f"{MARK}{marks.LOCK}Ada!",
        "?",
    ]


def test_what_nobody_can_read_goes_as_it_came() -> None:
    body = wire.envelope(0, b"\xff\xff\xff") + wire.envelope(2, b'{"error":{"code":"internal"}}')
    assert claude(body, values()) == body
    # A message whose role was not seen is the person's only when it is one they sent.
    known = values()
    known.sent([f"Hi {TOKEN}"])
    body = stream(update(block("q", f"Hi {TOKEN}", ended=True), block("a", f"To {TOKEN}")))
    assert texts(claude(body, known)) == [f"Hi {masking.covered(TOKEN)}", f"To {marks.LOCK}Ada"]


async def test_a_message_to_claude(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
) -> None:
    path = RPC + "PerformAction"
    kind = {"content-type": "application/proto"}
    pc.up.answers[path] = lambda _body: Response(b"", media_type="application/proto")

    def asked(text: str) -> bytes:
        settings = pb((1, pb((8, pb((1, pb((1, f"local:{MAIL}"), (2, 1))))))))
        said = [(1, MINE), (2, THEIRS), (3, text), (7, pb((2, "claude-opus-5-6")))]
        head = pb((1, pb((1, "sess_abc"), (2, 1))), (2, TALK), (3, 3), (14, "en-US"))
        return pb((1, head), (2, pb(*said, (8, settings), (12, "Europe/Rome"), (20, "x.pdf"))))

    def sent() -> tuple[bytes, str]:
        body = pc.up.seen[-1].body
        return body, (chat_answers.inside(body, 2, 3) or b"").decode()

    url = "https://claude.ai" + path
    async with pc.app() as app:
        await app.post(url, content=asked(f"Write to {MAIL} now"), headers=kind)
        body, text = sent()
        token = masking.TOKEN.findall(text)[0]
        assert text == f"Write to {token} now\n\n{marks.NOTE}"
        # Everything else is the same, the app's own settings included.
        assert chat_answers.put(body, (2, 3), b"") == chat_answers.put(asked("?"), (2, 3), b"")
        # The answer comes on the stream the page had opened, and has the mark.
        came = stream(
            update(message(MINE, 1), group("q", MINE), block("q", text, ended=True)),
            update(message(THEIRS, 2), group("a", THEIRS), block("a", f"To {token}")),
        )
        connect = "application/connect+proto"
        pc.up.answers[RPC + "StreamTimeline"] = lambda _b: Response(came, media_type=connect)
        r = await app.post(
            "https://claude.ai" + RPC + "StreamTimeline",
            content=wire.envelope(0, pb((1, TALK), (3, 1))),
            headers={"content-type": connect},
        )
        mine, theirs = texts(r.content)
        assert mine == f"Write to {masking.covered(token)} now"
        assert theirs.startswith("> 🪄 **Evokai** · ") and theirs.endswith(f"To {marks.LOCK}{MAIL}")
        # The AI is told once in each conversation.
        await app.post(url, content=asked(f"Again {MAIL}"), headers=kind)
        assert sent()[1] == f"Again {token}"
        # Another action has no message.
        stop = pb((1, pb((2, TALK))), (5, pb((1, THEIRS))))
        await app.post(url, content=stop, headers=kind)
        assert pc.up.seen[-1].body == stop
        # Refused: the AI is asked to say so, and the page shows what was written, covered.
        await pc.desk.put("/tools/claude", {"choice": "block"})
        await app.post(url, content=asked(f"Third {MAIL}"), headers=kind)
        body, text = sent()
        assert MAIL not in text and "Third" not in text and b"x.pdf" not in body
        assert chat_answers.inside(body, 2, 2) == THEIRS.encode()
        came = stream(update(message(MINE, 1), group("q", MINE), block("q", text, ended=True)))
        r = await app.post(
            "https://claude.ai" + RPC + "StreamTimeline",
            content=wire.envelope(0, pb((1, TALK), (3, 1))),
            headers={"content-type": connect},
        )
        assert texts(r.content) == [f"Third {masking.covered(token)}"]
    seen = await pc.desk.get("/activity?days=7")
    assert {t["tool"] for t in seen["byTool"]} == {"claude"}


# Gemini


def gemini_form(text: str, *, more: bytes = b"") -> str:
    data = base64.b64encode(pb((2, pb((9, pb((1, text), (4, 1)))))) + more).decode()
    return urlencode({"count": 1, "ofs": 1, "req0___data__": data})


def chunks(*drafts: tuple[str, str]) -> str:
    """Google's chunks: the length, then a list with protobuf in base64."""
    out = ""
    for i, (draft, text) in enumerate(drafts):
        said = pb((4, pb((2, pb((1, "c_1"), (2, "r_1"))), (5, pb((1, draft), (2, pb((1, text))))))))
        data = base64.b64encode(pb((2, pb((7, pb((1, pb((4, said))))))))).decode()
        one = json.dumps([[i, [data]]], separators=(",", ":"))
        out += f"{len(one)}\n{one}"
    return out


def drafts(body: str) -> list[str]:
    out, at = [], 0
    while at < len(body):
        size, _, rest = body[at:].partition("\n")
        one = json.loads(rest[: int(size)])
        data = base64.b64decode(one[0][1][0])
        out.append((chat_answers.inside(data, 2, 7, 1, 4, 4, 5, 2, 1) or b"").decode())
        at += len(size) + 1 + int(size)
    return out


async def test_a_message_to_gemini(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
) -> None:
    form = {"content-type": "application/x-www-form-urlencoded"}
    came = {"now": ""}

    def answer(body: bytes) -> Response:
        return Response("" if body else came["now"], media_type="text/plain")

    pc.up.answers[SESSION] = answer
    url = f"{GEMINI}{SESSION}?SID=s1&RID=2"

    def sent() -> str:
        body = parse_qs(pc.up.seen[-1].body.decode())
        assert body["count"] == ["1"]
        data = base64.b64decode(body["req0___data__"][0])
        return (chat_answers.inside(data, 2, 9, 1) or b"").decode()

    async with pc.app() as app:
        # The session begins, with settings and proofs of the page's own.
        start = gemini_form("", more=pb((1, pb((1, "cf41b0e0"), (4, "!" + "aZ3_" * 90)))))
        await app.post(url, content=start, headers=form)
        assert pc.up.seen[-1].body.decode() == start
        await app.post(url, content=gemini_form(f"Write to {MAIL} now"), headers=form)
        text = sent()
        token = masking.TOKEN.findall(text)[0]
        assert text == f"Write to {token} now\n\n{marks.NOTE}"
        steps = ("rc_1", "To " + token[:6]), ("rc_1", f"To {token} ok"), ("rc_1", f"To {token} ok")
        came["now"] = chunks(*steps)
        r = await app.get(f"{GEMINI}{SESSION}?SID=s1&RID=rpc")
        first, second, third = drafts(r.text)
        assert first.startswith("> 🪄 **Evokai** · ") and first.endswith("\n\nTo ")
        assert second == third and second.endswith(f"\n\nTo {marks.LOCK}{MAIL} ok")
        # Another page's answer never takes the mark; the same answer read again keeps it.
        came["now"] = chunks(("rc_2", "Hi"), ("rc_1", "Hi"))
        r = await app.get(f"{GEMINI}{SESSION}?SID=s2&RID=rpc")
        other, same = drafts(r.text)
        assert other == "Hi" and same.startswith("> 🪄 **Evokai** · ")
        # Opened again later: JSON inside JSON, on the page's own host.
        turn = [["c_1", "r_1"], [[text], 1], [[["rc_1", [f"To {token} ok"], []]]]]
        saved = json.dumps([["wrb.fr", "hNvQHb", json.dumps([[turn]])]])
        rpc = "/_/BardChatUi/data/batchexecute"
        body = f")]}}'\n\n{len(saved)}\n{saved}"
        pc.up.answers[rpc] = lambda _b: Response(body, media_type="application/json")
        r = await app.get("https://gemini.google.com" + rpc)

        inner = json.loads(json.loads(r.text.split("\n", 3)[3])[0][2])[0][0]
        assert inner[1][0] == [f"Write to {masking.covered(token)} now"]
        assert inner[2][0][0][1][0].endswith(f"To {marks.LOCK}{MAIL} ok")
        assert inner[2][0][0][1][0].startswith("> 🪄 **Evokai**")
        # Refused.
        await pc.desk.put("/tools/gemini", {"choice": "block"})
        await app.post(url, content=gemini_form(f"Third {MAIL}"), headers=form)
        assert "Third" not in sent() and MAIL not in sent()
    seen = await pc.desk.get("/activity?days=7")
    assert {t["tool"] for t in seen["byTool"]} == {"gemini"}


def test_a_form_that_is_not_gemini_s_is_not_read() -> None:
    for body in (b"\xff", b"req0___data__=%21%21%21", b"req0___data__=" + b"AAAA" * 9):
        with pytest.raises(wire.Unreadable):
            chat_answers.GeminiForm(body)
