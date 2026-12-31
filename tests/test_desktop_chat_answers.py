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
from evokai.gateway import chat_answers, drawn, marks, masking, wire
from tests.test_desktop_chats import MAIL, Pc, computer, pc  # ruff: ignore[unused-import] (fixtures)
from tests.test_desktop_service import (
    _window,
    desk,  # ruff: ignore[unused-import] (a fixture)
)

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


def block(
    name: str, text: str, *, ended: bool = False, whose: str = "", more: tuple[Any, ...] = ()
) -> bytes:
    said: list[tuple[int, Any]] = [(1, f"cblk_{name}"), (2, f"dgrp_{whose or name}")]
    said += [(4, 1)] if ended else []
    return pb((5, pb(*said, *([(9, text)] if text else []), (10, pb((1, 2))), *more)))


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


def gemini_form(text: str, *, more: bytes = b"", at: int = 1) -> str:
    data = base64.b64encode(pb((2, pb((9, pb((1, text), (4, 1)))))) + more).decode()
    return urlencode({"count": 1, "ofs": at, "req0___data__": data})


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
        page = "https://gemini.google.com" + rpc
        asked = await app.post(page, content="f.req=%5B%22c_1%22%5D", headers=form)
        for r in (await app.get(page), asked):  # the page asks with a POST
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


# What Gemini's page draws beside its text


def span(start: int, end: int, style: int) -> tuple[int, bytes]:
    return 4, pb((1, start), (2, end), (3, pb((1, pb((5, style))))))


def pieces(paragraph: bytes) -> tuple[str, list[str]]:
    """The text of a paragraph, and the parts its spans take."""
    text = (chat_answers.inside(paragraph, 3) or b"").decode()
    wide = text.encode("utf-16-le")
    out = []
    for name, _, value, end in wire.fields(paragraph) or ():
        if name == 4:
            a, b = (chat_answers.number(paragraph[value:end], n) * 2 for n in (1, 2))
            out.append(wide[a:b].decode("utf-16-le"))
    return text, out


def test_what_is_bold_or_code_stays_so_around_a_value() -> None:
    known = {TOKEN: "Ada 🐱"}
    text = f"🐱 hi {TOKEN} bold {TOKEN} code"
    at = [2 + 1 + len("hi "), 0, 0]
    at[1] = at[0] + len(TOKEN) + 1
    at[2] = at[1] + len("bold ")
    said = pb(
        (2, 0),
        (3, text),
        span(at[0], at[0] + len(TOKEN), 2),
        span(at[1], at[1] + 4, 2),
        span(at[2], at[2] + len(TOKEN), 3),
    )
    new = drawn.message(said, known, lock=True, ended=True)
    assert new is not None
    shown, parts = pieces(new)
    assert shown == f"🐱 hi {marks.LOCK}Ada 🐱 bold Ada 🐱 code"
    assert parts == [f"{marks.LOCK}Ada 🐱", "bold", "Ada 🐱"]
    # The same paragraph in JSON.
    spans = [
        [at[0], at[0] + len(TOKEN), [[None, None, None, None, 2]]],
        [at[1], at[1] + 4, [[None, None, None, None, 2]]],
        [at[2], at[2] + len(TOKEN), [[None, None, None, None, 3]]],
    ]
    listed = drawn.listed([None, 0, text, spans], known, lock=True)
    wide = listed[2].encode("utf-16-le")
    assert listed[2] == shown
    assert [wide[a * 2 : b * 2].decode("utf-16-le") for a, b, _ in listed[3]] == parts
    # Half a placeholder waits, and so does what is bold in it.
    half = pb((2, 0), (3, "To [EMAIL_00"), span(3, 12, 2))
    new = drawn.message(half, known, lock=True, ended=False)
    assert new is not None and pieces(new) == ("To ", [""])
    # Not a paragraph.
    assert drawn.message(pb((2, 0), (3, "x"), (7, 1)), known, lock=True, ended=True) is None
    assert drawn.message(b"\xff\xff", known, lock=True, ended=True) is None
    assert drawn.listed(["print()", "python"], known, lock=True) is None
    assert drawn.listed([None, 0, "x", ["y"]], known, lock=True) is None


@pytest.mark.parametrize("again", [False, True])
def test_the_blocks_gemini_draws_have_the_mark_and_the_values(again: bool) -> None:
    values = Values()
    values.remember({TOKEN: "Ada"})
    values.lock = True
    mark = f"> 🪄 **Evokai** · 1 value hidden: 🔒 Ada\\_1 → `{TOKEN}`\n\n"
    if again:
        values.answered("rc_1", mark)
    else:
        values.due["s1"] = mark
    text = f"To {TOKEN} ok"
    shown = chat_answers.Shown(values, "" if again else "s1")
    if again:
        code = [None, None, None, [f"to('{TOKEN}')", "python"]]
        blocks = [[[[None, [None, 0, text]], code]]]
        turn = [[["rc_1", [text]]], None, None, "rc_1", *[None] * 8, blocks, None, True]
        read = json.loads(shown.text(json.dumps([[turn]])))[0][0]
        first, second, third = read[12][0][0]
        [[paragraph]] = [[x[1]] for x in first[16][0]]
        line = paragraph[2]
        cut = [
            line.encode("utf-16-le")[a * 2 : b * 2].decode("utf-16-le") for a, b, _ in paragraph[3]
        ]
        assert second[1][2] == f"To {marks.LOCK}Ada ok" and third[3] == ["to('Ada')", "python"]
        assert read[0][0][1][0].startswith("> 🪄") and read[13:] == [None, True]
    else:
        code = pb((1, pb((4, pb((1, f"to('{TOKEN}')"), (2, "python"))))))
        blocks = pb((1, pb((2, pb((2, 0), (3, text)))))) + code
        body = pb((4, pb((5, pb((1, "rc_1"), (2, pb((1, text))))), (27, blocks), (40, 1))))
        for _ in range(2):  # the same mark every time the page draws it
            page = shown.body(body, "application/proto")
            new = chat_answers.inside(page, 4, 27) or b""
            whole = [new[v:e] for _, _, v, e in wire.fields(new) or ()]
            assert len(whole) == 3
        line, cut = pieces(chat_answers.inside(whole[0], 17, 1, 2) or b"")
        assert pieces(chat_answers.inside(whole[1], 2) or b"")[0] == f"To {marks.LOCK}Ada ok"
        assert chat_answers.inside(whole[2], 4, 1) == b"to('Ada')"
    assert line == f"🪄 Evokai · 1 value hidden: 🔒 Ada_1 → {TOKEN}"
    assert cut == ["Evokai", TOKEN]


async def test_the_same_words_again_on_gemini_are_asked_about_again(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await pc.desk.put("/decide", {"when": "hiding"})
    said = _window(pc.desk, monkeypatch, {"answer": "hide"}, {"answer": "send"})
    form = {"content-type": "application/x-www-form-urlencoded"}
    url = f"{GEMINI}{SESSION}?SID=s1&RID=2"
    went = []
    async with pc.app() as app:
        for at in (1, 1, 2):
            text = gemini_form(f"Write to {MAIL} now", at=at)
            assert (await app.post(url, content=text, headers=form)).status_code == 200
            data = base64.b64decode(parse_qs(pc.up.seen[-1].body.decode())["req0___data__"][0])
            went.append(MAIL.encode() in data)
    assert went == [False, False, True]
    assert [e for e, _ in said if e == "decide"] == ["decide", "decide"]


def test_a_text_claude_folds_among_the_steps_leaves_the_mark_to_the_next() -> None:
    values = Values()
    values.answered(THEIRS, MARK)
    fold: dict[str, Any] = {"ended": True, "more": ((24, 2),)}

    def shown(reader: chat_answers.Shown, *parts: bytes) -> list[str]:
        page = reader.body(update(*parts), "application/proto")
        inner = chat_answers.inside(page, 1, 1) or b""
        blocks = [inner[v:e] for n, _, v, e in wire.fields(inner) or () if n == 5]
        return [(chat_answers.inside(b, 9) or b"").decode() for b in blocks]

    known = message(THEIRS, 2), group("a", THEIRS), group("b", THEIRS)
    reader = chat_answers.Shown(values)
    assert shown(reader, *known, block("a", "First")) == [MARK + "First"]
    assert shown(reader, block("a", "First", **fold)) == ["First"]
    assert shown(reader, block("b", "Done")) == [MARK + "Done"]
    assert shown(reader, block("b", "Done", ended=True, more=((24, 3),))) == [MARK + "Done"]
    # Opened again.
    parts = block("a", "First", **fold), block("b", "Done", ended=True, more=((24, 3),))
    assert shown(chat_answers.Shown(values), *known, *parts) == ["First", MARK + "Done"]
