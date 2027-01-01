"""ChatGPT's answers on Evokai Desktop, in every way the site sends them.

``Page`` applies the patches as the site's own script does (read on 2026-12-31). The visitor's
answer is the one recorded that day; the signed-in ones are built from that script, not recorded.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
from collections.abc import Sequence
from typing import Any
from urllib.parse import parse_qs, urlencode

import pytest
import websockets
from starlette.responses import JSONResponse, Response

from evokai.desktop.chats import Values
from evokai.gateway import chatgpt_stream, marks, masking
from evokai.gateway.chat_formats import Reread
from evokai.gateway.chatgpt_stream import ChatGPTEvents, GuestLines, Turns, plain
from evokai.gateway.owed import Owed
from tests import proxy_fixtures as fx
from tests.proxy_harness import client_ssl
from tests.test_desktop_chats import MAIL, Pc, computer, pc  # ruff: ignore[unused-import] (fixtures)
from tests.test_desktop_service import desk  # ruff: ignore[unused-import] (a fixture)

TOKEN = "[EMAIL_0123abcd]"
VALUES = {TOKEN: "Ada"}
MARK = "MARK\n\n"
PART = "/message/content/parts/0"
CONV = "00000000-0000-4000-8000-0000000000d3"
GPT = "/backend-api/f/conversation"
START = 'event: delta_encoding\ndata: "v1"\n\n'


class Page:
    """What the site shows: patches applied as its script does."""

    def __init__(self) -> None:
        self.start()
        self.events = 0

    def start(self) -> None:
        self.values: dict[int, dict[str, Any]] = {}
        self.last: dict[str, Any] = {"c": 0, "o": "add", "p": ""}

    def feed(self, stream: str) -> None:
        for block in stream.split("\n\n"):
            lines = dict(x.split(": ", 1) for x in block.splitlines())
            if not lines:
                continue
            self.events += 1
            if lines.get("event") == "delta_encoding":
                self.start()
            elif lines.get("event") == "delta":
                self.delta(json.loads(lines["data"]))

    def delta(self, said: dict[str, Any]) -> None:
        self.last = {**self.last, **{k: said[k] for k in ("c", "o", "p") if k in said}}
        root = self.values.setdefault(self.last["c"], {"root": {}})
        self.apply(root, "root", {**self.last, "v": copy.deepcopy(said["v"])})

    def apply(self, holder: Any, key: Any, one: dict[str, Any]) -> None:
        for name in [n for n in one.get("p", "").split("/") if n]:
            holder, key = holder[key], int(name) if name.isdigit() else name
        op, v = one["o"], one["v"]
        old = holder[key] if not isinstance(holder, dict) or key in holder else None
        if op == "patch":
            for more in v:
                self.apply(holder, key, more)
        elif op == "add" and isinstance(holder, list):
            holder.insert(key, v)
        elif op == "append" and isinstance(old, str):
            holder[key] = old + v
        elif op == "append" and isinstance(old, list):
            old += v if isinstance(v, list) else [v]
        elif op == "truncate" and isinstance(old, str):
            holder[key] = old[:v]
        else:
            holder[key] = v

    def text(self, channel: int = 0) -> str:
        return "".join(self.values[channel]["root"]["message"]["content"]["parts"])


def message(text: str = "", **more: Any) -> dict[str, Any]:
    content = {"content_type": "text", "parts": [text]}
    said = {"id": "m1", "author": {"role": "assistant"}, "recipient": "all", "content": content}
    return {"message": {**said, **more}, "conversation_id": CONV}


def delta(**said: Any) -> str:
    return f"event: delta\ndata: {json.dumps(said)}\n\n"


def typed(kind: str, **more: Any) -> str:
    return f"data: {json.dumps({'type': kind, **more})}\n\n"


END = delta(p="", o="patch", v=[{"p": "/message/status", "o": "replace", "v": "done"}])
DONE = "data: [DONE]\n\n"
SAID = f"Hello {TOKEN}, written."
PIECES = [SAID[i : i + 5] for i in range(0, len(SAID), 5)]
FIRST = delta(p="", o="add", v=message(), c=0)
APPENDED = [delta(p=PART, o="append", v=PIECES[0]), *(delta(v=p) for p in PIECES[1:])]
SHAPES = {
    "patches": [FIRST, *APPENDED],
    "defaults": [delta(v=message()), *APPENDED],
    "in a list": [
        FIRST,
        *(delta(p="", o="patch", v=[{"p": PART, "o": "append", "v": p}]) for p in PIECES),
    ],
    "list without its operation": [
        FIRST,
        delta(p="", o="patch", v=[{"p": PART, "o": "append", "v": PIECES[0]}]),
        *(delta(v=[{"p": PART, "o": "append", "v": p}]) for p in PIECES[1:]),
    ],
    "replaced": [FIRST, delta(p=PART, o="replace", v="Hel"), delta(v=SAID)],
    "whole": [delta(p="", o="add", v=message(SAID))],
    "parts added": [FIRST, delta(p="/message/content/parts", o="replace", v=[SAID])],
    "content replaced": [
        FIRST,
        delta(p="/message/content", o="replace", v=message(SAID)["message"]["content"]),
    ],
    "cut and written again": [
        FIRST,
        delta(p=PART, o="append", v=f"Hello {TOKEN} \U0001f600 no"),
        delta(p=PART, o="truncate", v=len("Hello ")),
        delta(p=PART, o="append", v=SAID[len("Hello ") :]),
    ],
    "opened half way through": [
        delta(p="", o="add", v=message(SAID[:12])),
        delta(p=PART, o="append", v=SAID[12:]),
    ],
    "replaced half way through": [
        FIRST,
        delta(p=PART, o="replace", v=SAID[:12]),
        delta(p=PART, o="append", v=SAID[12:]),
    ],
    "cut half way through": [
        FIRST,
        delta(p=PART, o="append", v=SAID),
        delta(p=PART, o="truncate", v=12),
        delta(p=PART, o="append", v=SAID[12:]),
    ],
    "another part appended": [
        FIRST,
        delta(p=PART, o="append", v=SAID[:6]),
        delta(p="/message/content/parts", o="append", v=[SAID[6:30]]),
        delta(p="/message/content/parts", o="append", v=SAID[30:]),
    ],
    "another channel between": [
        FIRST,
        delta(p="", o="add", v=message("{}", recipient="web"), c=1),
        delta(p=PART, o="append", v=PIECES[0], c=0),
        *(x for p in PIECES[1:] for x in (delta(v=p, c=0), delta(v="x", c=1))),
        delta(p="", o="patch", v=[], c=0),
    ],
}


def through(events: ChatGPTEvents, stream: str) -> str:
    out = b""
    for block in stream.split("\n\n")[:-1]:
        raw = f"{block}\n\n".encode()
        out += events.event(*masking._sse_data(raw), raw)
    return out.decode()


@pytest.mark.parametrize("name", SHAPES)
def test_every_shape_shows_the_value_and_the_notice_once(name: str) -> None:
    raw = START + "".join(SHAPES[name]) + END + DONE
    plain_page, page = Page(), Page()
    plain_page.feed(raw)
    assert plain_page.text() == SAID  # the fixture itself is right
    events = ChatGPTEvents(masking.Restore(VALUES, MARK))
    page.feed(through(events, raw))
    assert page.text() == f"{MARK}Hello Ada, written." and events.carried
    assert page.events == plain_page.events  # the app counts them to resume an answer
    assert page.values[0]["root"]["message"]["status"] == "done"


def test_a_text_inside_a_part_can_be_cut() -> None:
    parts = [{"content_type": "text", "text": "Hello "}]
    said = message(content={"content_type": "multimodal_text", "parts": parts})
    where = PART + "/text"
    raw = [
        delta(p="", o="add", v=said),
        delta(p=where, o="append", v="World"),
        delta(p=where, o="truncate", v=8),
    ]
    page = Page()
    page.feed(through(ChatGPTEvents(masking.Restore(VALUES, MARK)), START + "".join(raw)))
    shown_ = page.values[0]["root"]["message"]["content"]["parts"]
    assert shown_ == [{"content_type": "text", "text": f"{MARK}Hello Wo"}]


def test_a_cut_in_an_answer_taken_up_half_way_goes_as_it_is() -> None:
    page = Page()
    page.values = {0: {"root": message("Hello world, ")}}
    raw = delta(p=PART, o="append", v="foo [EMA") + delta(p=PART, o="truncate", v=16)
    page.feed(through(ChatGPTEvents(masking.Restore(VALUES, MARK), resumed=True), raw))
    assert page.text() == "Hello world, foo"


def test_held_text_goes_where_it_was_whatever_the_list_is_about() -> None:
    more = [{"p": "/x", "o": "add", "v": 1}, {"p": "/y", "o": "add", "v": TOKEN}]
    raw = (
        delta(p="", o="add", v=message(metadata={}))
        + delta(p=PART, o="append", v="see [A")
        + delta(p="/message/metadata", o="patch", v=more)
        + delta(v=[{"p": "/z", "o": "add", "v": 2}])
    )
    page = Page()
    page.feed(through(ChatGPTEvents(masking.Restore(VALUES)), START + raw))
    assert page.text() == "see [A"
    assert page.values[0]["root"]["message"]["metadata"] == {"x": 1, "y": "Ada", "z": 2}


def test_an_event_that_cannot_be_read_does_not_stop_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    halves = delta(p=PART, o="append", v="\ud83d") + delta(v="\ude00 hi")
    for first in (FIRST, delta(p="", o="add", v=message(author="assistant"))):
        page = Page()
        page.feed(through(ChatGPTEvents(masking.Restore(VALUES, MARK)), START + first + halves))
        assert (
            page.text().encode("utf-16", "surrogatepass").decode("utf-16") == f"{MARK}\U0001f600 hi"
        )
    turns = Turns(VALUES, lambda _: None)
    out = json.loads(turns.push(json.dumps([item(FIRST, "a"), item(halves[:80], "b")]).encode())[0])
    assert len(out) == 2
    # Whatever else goes wrong in one event, it passes, and says where it goes.
    events = ChatGPTEvents(masking.Restore(VALUES, MARK))
    real = events._one

    def broken(channel: int, op: str, path: str, value: Any) -> Any:
        if value == "bad":
            raise RuntimeError(value)
        return real(channel, op, path, value)

    monkeypatch.setattr(events, "_one", broken)
    page = Page()
    parts = [delta(p=PART, o="append", v="a"), delta(v="bad"), delta(v=f" {TOKEN}")]
    page.feed(through(events, START + FIRST + "".join(parts)))
    assert page.text() == f"{MARK}abad Ada"


@pytest.mark.parametrize(
    "more",
    [
        {"recipient": "python"},
        {"channel": "commentary"},
        {"content": {"content_type": "thoughts", "parts": [""]}},
        {"metadata": {"is_visually_hidden_from_conversation": True}},
        {"author": {"role": "tool"}},
    ],
)
def test_the_notice_waits_for_what_a_person_reads(more: dict[str, Any]) -> None:
    before = [delta(p="", o="add", v=message(**more)), delta(p=PART, o="append", v=f"to {TOKEN}")]
    page = Page()
    events = ChatGPTEvents(masking.Restore(VALUES, MARK))
    page.feed(through(events, START + "".join(before) + END))
    assert page.text() == "to Ada" and not events.carried
    page.feed(through(events, "".join(SHAPES["patches"]) + END))
    assert page.text() == f"{MARK}Hello Ada, written." and events.carried


def test_the_shape_in_the_log_has_no_text() -> None:
    events = ChatGPTEvents(masking.Restore(VALUES, MARK))
    odd = message(channel="Dear Ada", content={"content_type": "Secret words", "parts": ["Ada"]})
    raw = START + delta(p="", o="add", v=odd) + delta(p="/message/Ada Rossi/7", o="append", v="Ada")
    through(events, raw + typed("some_new_event", text="Ada") + typed("Ada Rossi"))
    said = " | ".join(events.shape)
    assert "Ada" not in said and "Secret" not in said and "Dear" not in said
    assert "append /message/?/N str" in said and "type some_new_event" in said


# On the WebSocket


def item(
    said: str, step: str | None, before: str | None = None, turn: str = "t1"
) -> dict[str, Any]:
    payload = {
        "type": "stream-item",
        "conversation_id": CONV,
        "turn_id": turn,
        "stream_item_id": step,
        "parent_stream_item_id": before,
        "encoded_item": said,
    }
    return frame(payload, turn)


def frame(payload: dict[str, Any], turn: str = "t1") -> dict[str, Any]:
    outer = {"type": "conversation-turn-stream", "payload": payload}
    return {"type": "message", "topic_id": f"conversation-turn-{turn}", "payload": outer}


def steps(turn: str = "t1") -> list[dict[str, Any]]:
    said = [START, *SHAPES["patches"], END, DONE]
    ids = [f"{turn}-{i}" for i in range(len(said))]
    out = [item(s, ids[i], ids[i - 1] if i else None, turn) for i, s in enumerate(said)]
    return [*out, frame({"type": "done", "conversation_id": CONV, "turn_id": turn}, turn)]


def shown(frames: list[dict[str, Any]]) -> str:
    page = Page()
    for one in frames:
        payload = one["payload"]["payload"]
        if payload["type"] == "stream-item" and "[DONE]" not in payload["encoded_item"]:
            page.feed(payload["encoded_item"])
    return page.text()


def test_an_answer_read_again_from_its_start_is_the_same() -> None:
    told: list[str] = []
    turns = Turns(VALUES, told.append)
    turns.expect(masking.Restore(VALUES, MARK), CONV)
    first = [json.loads(turns.push(json.dumps([s]).encode())[0])[0] for s in steps()]
    assert shown(first) == f"{MARK}Hello Ada, written." and told == [MARK]
    assert [s["payload"]["payload"].get("stream_item_id") for s in first] == [
        s["payload"]["payload"].get("stream_item_id") for s in steps()
    ]
    # The app connects again and asks for everything, or for what it missed.
    reply = {"type": "subscribe", "topic_id": "x", "recovered": True, "catchups": steps()}
    again = json.loads(turns.push(json.dumps([{"id": 1, "reply": reply}]).encode())[0])
    assert again[0]["reply"]["catchups"] == first
    no_ids = [copy.deepcopy(s) for s in steps()]
    for s in no_ids:
        s["payload"]["payload"]["stream_item_id"] = None
    again = json.loads(turns.push(json.dumps(no_ids).encode())[0])
    assert shown(again) == f"{MARK}Hello Ada, written." and told == [MARK]
    # Another answer of the same conversation has the values, and no notice.
    other = json.loads(turns.push(json.dumps(steps("t2")).encode())[0])
    assert shown(other) == "Hello Ada, written."


def test_a_page_open_since_before_is_told_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its answer comes on a WebSocket opened before Evokai read the site: nothing passes here."""
    now = [10_000.0]
    monkeypatch.setattr(chatgpt_stream.time, "monotonic", lambda: now[0])
    turns = Turns(VALUES, lambda _: None)

    def sent() -> None:
        r = masking.Restore(VALUES, MARK)
        turns.expect(r, CONV)
        turns.follow(r, chatgpt_stream.ChatGPTEvents(r))
        turns.ended(r)

    sent()
    assert not turns.stale  # the page may still take it up here
    now[0] += chatgpt_stream.QUIET
    assert turns.stale
    turns.push(json.dumps(steps()).encode())  # loaded again
    assert not turns.stale
    now[0] += 60
    sent()
    now[0] += chatgpt_stream.QUIET
    assert not turns.stale  # stopped by the person, on a page that is read


def test_what_is_held_goes_out_before_the_end_and_the_rest_passes() -> None:
    turns = Turns(VALUES, lambda _: None)
    held = [START, delta(p="", o="add", v=message()), delta(p=PART, o="append", v="see [EMA")]
    frames = [item(s, str(i)) for i, s in enumerate(held)]
    frames.append(frame({"type": "done", "conversation_id": CONV, "turn_id": "t1"}))
    out = json.loads(turns.push(json.dumps(frames).encode())[0])
    assert shown(out) == "see [EMA" and len(out) == len(frames) + 1
    assert out[-2]["payload"]["payload"]["stream_item_id"] is None
    title = {"type": "message", "topic_id": "conversations", "payload": {"title": f"To {TOKEN}"}}
    assert (
        json.loads(turns.push(json.dumps([title]).encode())[0])[0]["payload"]["title"] == "To Ada"
    )
    for same in (b"\x00\x01", b"[]", b'{"type":"x"}', json.dumps([{"id": 2, "reply": 5}]).encode()):
        assert turns.push(same) == [same]


def test_a_notice_no_answer_took_is_owed_to_the_next_one() -> None:
    owed: list[str] = []
    turns = Turns(VALUES, lambda _: None)
    r = masking.Restore(VALUES, MARK, owed.append)
    turns.expect(r, "")
    change = masking.transform("chatgpt", r, "text/event-stream", "")
    assert change is not None
    assert isinstance(change.events, ChatGPTEvents)
    turns.follow(r, change.events)
    handoff = typed("resume_conversation_token", conversation_id=CONV) + typed("stream_handoff")
    change.feed((handoff + DONE).encode())
    change.finish()
    assert owed == []  # the WebSocket has it
    turns.expect(masking.Restore(VALUES), CONV)  # another message, and no answer came
    assert owed == [MARK]


OTHER = "00000000-0000-4000-8000-0000000000e4"


def _read(turns: Turns, turn: str, where: str) -> str:
    frames = json.loads(json.dumps(steps(turn)).replace(CONV, where))
    return shown(json.loads(turns.push(json.dumps(frames).encode())[0]))


def _asked(turns: Turns, notice: str, owed: list[str], where: str = "", *, known: str = "") -> Any:
    """A message sent; ``known``: its own answer names the conversation and goes on elsewhere."""
    r = masking.Restore(VALUES, notice, owed.append)
    turns.expect(r, where)
    events = ChatGPTEvents(r)
    if known:
        turns.follow(r, events)
        through(events, typed("x", conversation_id=known) + typed("stream_handoff"))
    return r


def test_a_notice_never_opens_the_answer_of_another_conversation() -> None:
    owed: list[str] = []
    turns = Turns(VALUES, lambda _: None)
    # Refused by the site (429): it is owed, and does not wait here.
    r = _asked(turns, "A ", owed)
    r.ended()
    turns.ended(r)
    assert owed == ["A "] and _read(turns, "t1", OTHER) == "Hello Ada, written."
    # Two new chats at once: each its own.
    _asked(turns, "B ", owed, known=CONV)
    _asked(turns, "C ", owed, known=OTHER)
    assert _read(turns, "t2", OTHER) == "C Hello Ada, written."
    assert _read(turns, "t3", CONV) == "B Hello Ada, written."
    # A new chat nobody can name yet, and a clean message in a known one.
    r = _asked(turns, "D ", owed)
    turns.expect(None, OTHER)
    assert _read(turns, "t4", OTHER) == "Hello Ada, written."
    events = ChatGPTEvents(r)
    turns.follow(r, events)
    through(events, typed("stream_handoff"))
    turns.ended(r)
    assert owed == ["A ", "D "]  # it went on elsewhere, and nobody knows where


def test_what_is_held_comes_again_when_the_answer_is_asked_again() -> None:
    for end in (item(DONE, "3"), frame({"type": "done", "conversation_id": CONV, "turn_id": "t1"})):
        turns = Turns(VALUES, lambda _: None)
        said = [START, FIRST, delta(p=PART, o="append", v="see [A")]
        raw = json.dumps([*(item(s, str(i)) for i, s in enumerate(said)), end]).encode()
        first, again = (json.loads(turns.push(raw)[0]) for _ in range(2))
        assert first == again and shown(first) == "see [A"


def test_an_event_inside_a_message_nobody_knows_stays_good_json() -> None:
    turns = Turns({TOKEN: 'A"da'}, lambda _: None)
    event = delta(p=PART, o="append", v=f"to {TOKEN}")
    alone = json.loads(turns.push(json.dumps(item(event, None)).encode())[0])
    odd = json.loads(turns.push(json.dumps([{"new": {"encoded_item": event}}]).encode())[0])
    for said in (alone["payload"]["payload"]["encoded_item"], odd[0]["new"]["encoded_item"]):
        assert masking._sse_data(said.encode())[1]["v"] == 'to A"da'


def _socket(one: Pc) -> Any:
    port = one.desk.app.state.desktop.chats.engine.port
    return websockets.connect(
        "wss://ws.chatgpt.com/p7/ws/user/u1",
        proxy=f"http://127.0.0.1:{port}",
        ssl=client_ssl(one.desk.home / "certificate" / "root.crt"),
    )


@pytest.mark.parametrize("also_in_the_request", [False, True])
async def test_an_answer_handed_to_the_websocket(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
    *,
    also_in_the_request: bool,
) -> None:
    """The request's answer has no text (or one the page ignores): the WebSocket's is shown."""
    sent: list[str] = []

    def stream() -> list[str]:
        said = f"I wrote to {sent[-1]}."
        parts = [said[i : i + 6] for i in range(0, len(said), 6)]
        return [START, FIRST, *(delta(p=PART, o="append", v=p) for p in parts), END, DONE]

    def answer(body: bytes) -> Response:
        said = json.loads(body)["messages"][-1]["content"]["parts"][0]
        sent.extend(masking.TOKEN.findall(said))
        first = typed("resume_conversation_token", conversation_id=CONV, token="t")
        events = stream() if also_in_the_request else [first, typed("stream_handoff"), DONE]
        return Response("".join(events), media_type="text/event-stream")

    def socket(command: list[dict[str, Any]]) -> list[Any]:
        topic = command[0]["command"]["topic_id"]
        reply = {"type": "subscribe", "topic_id": topic, "recovered": True, "catchups": []}
        turn = topic.removeprefix("conversation-turn-")
        found = stream()
        frames = [item(s, f"{turn}{i}", None, turn) for i, s in enumerate(found)]
        return [[{"id": 1, "reply": reply}], *([f] for f in frames)]

    pc.up.answers[GPT] = answer
    pc.up.chatgpt_socket = socket

    async def on_the_socket(turn: str) -> str:
        async with _socket(pc) as ws:
            command = {"type": "subscribe", "topic_id": f"conversation-turn-{turn}"}
            await ws.send(json.dumps([{"id": 1, "command": command}]))
            got = [
                json.loads(await asyncio.wait_for(ws.recv(), 5)) for _ in range(len(stream()) + 1)
            ]
        assert json.loads(pc.up.frames[-1])[0]["command"] == command  # as the app wrote it
        return shown([m[0] for m in got[1:]])

    async with pc.app() as app:
        url = "https://chatgpt.com" + GPT
        zipped = {"x-openai-web-sse-compression": "zstd"}
        await app.post(url, json=fx.chatgpt_conversation(f"Write to {MAIL}"), headers=zipped)
        assert MAIL.encode() not in pc.up.seen[-1].body
        assert "x-openai-web-sse-compression" not in pc.up.seen[-1].headers
        text = await on_the_socket("a1")
        assert text.startswith("> 🪄 **Evokai**") and text.endswith(
            f"I wrote to {marks.LOCK}{MAIL}."
        )
        await asyncio.sleep(0.05)
        r = await app.post(url, json=fx.chatgpt_conversation("Thanks"))
        assert "🪄" not in r.text  # not owed: it was shown
        assert await on_the_socket("a2") == f"I wrote to {marks.LOCK}{MAIL}."


async def test_a_message_hidden_on_the_websocket_does_not_stop_the_answers(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
) -> None:
    def socket(command: list[dict[str, Any]]) -> list[Any]:
        said = [START, FIRST, delta(p=PART, o="append", v=f"To {command[0]['text'].split()[-1]}")]
        return [[item(s, str(i))] for i, s in enumerate(said)]

    pc.up.chatgpt_socket = socket
    async with _socket(pc) as ws:
        await ws.send(json.dumps([{"id": 1, "text": f"Write to {MAIL}"}]))
        got = [json.loads(await asyncio.wait_for(ws.recv(), 5))[0] for _ in range(3)]
    assert MAIL not in str(pc.up.frames[-1])
    assert shown(got) == f"To {MAIL}"


async def test_a_shape_nobody_knows_is_logged_and_its_notice_owed(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
    caplog: pytest.LogCaptureFixture,
) -> None:
    odd = typed("answer_of_tomorrow", text="Hello there")
    pc.up.answers[GPT] = lambda _: Response(odd + DONE, media_type="text/event-stream")
    url = "https://chatgpt.com" + GPT
    with caplog.at_level(logging.INFO):
        async with pc.app() as app:
            await app.post(url, json=fx.chatgpt_conversation(f"Write to {MAIL}"))
            await asyncio.sleep(0.05)
            said = next(r for r in caplog.records if r.message == "proxy_notice_not_shown")
            assert said.__dict__["shape"] == ["type answer_of_tomorrow"]
            assert said.__dict__["content_type"] == "text/event-stream"
            assert "Hello there" not in str(said.__dict__) and MAIL not in str(said.__dict__)
            whole = START + "".join(SHAPES["patches"]) + END + DONE
            pc.up.answers[GPT] = lambda _: Response(whole, media_type="text/event-stream")
            r = await app.post(url, json=fx.chatgpt_conversation("And now?"))
            page = Page()
            page.feed(r.text.replace(DONE, ""))
            assert page.text().startswith("> 🪄 **Evokai**")
            # A conversation opened again, an answer taken up again half way.
            token = masking.TOKEN.findall(
                json.loads(pc.up.seen[0].body)["messages"][0]["content"]["parts"][0]
            )[0]
            mine = {"author": {"role": "user"}, "content": {"parts": [f"Write to {token}"]}}
            theirs = {"author": {"role": "assistant"}, "content": {"parts": [f"Ok, {token}"]}}
            saved = {"title": token, "mapping": {"a": {"message": mine}, "b": {"message": theirs}}}
            path = f"/backend-api/conversation/{CONV}"
            pc.up.answers[path] = lambda _: JSONResponse(saved)
            got = (await app.get(f"https://chatgpt.com{path}")).json()
            parts = [n["message"]["content"]["parts"][0] for n in got["mapping"].values()]
            assert parts == [f"Write to {masking.covered(token)}", f"Ok, {marks.LOCK}{MAIL}"]
            assert MAIL not in parts[0]
            half = "".join(delta(p=PART, o="append", v=token[i : i + 4]) for i in range(0, 20, 4))
            pc.up.answers[GPT + "/resume"] = lambda _: Response(
                START + half, media_type="text/event-stream"
            )
            r = await app.post(url + "/resume", json={"conversation_id": CONV, "offset": 9})
            written = [json.loads(x[6:])["v"] for x in r.text.splitlines() if x[:7] == "data: {"]
            assert "".join(written) == MAIL


async def test_a_websocket_elsewhere_is_named_once(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
    caplog: pytest.LogCaptureFixture,
) -> None:
    path = "/backend-api/celsius/ws/user"
    async with pc.app() as app:
        for host in ("ws.chatgpt.com", "elsewhere.example.com", "elsewhere.example.com"):
            said = {"websocket_url": f"wss://{host}/p7/ws/user/u1?verify=secret"}
            pc.up.answers[path] = lambda _, said=said: JSONResponse(said)
            assert (await app.get(f"https://chatgpt.com{path}")).json() == said
    named = [r.__dict__["host"] for r in caplog.records if r.message == "chatgpt_socket_not_read"]
    assert named == ["elsewhere.example.com"] and "secret" not in caplog.text


# The program that draws an answer


def program(inside: str) -> str:
    """The program the site sent on 2026-12-31, with another content."""
    return (
        "DIL.render(__dil.jsx(()=>{const __dilConstants=DIL.useConstants();"
        "const __dilModelDataBindings=DIL.useAppData((appData)=>appData.opGenui"
        f'?.modelDataBindings??{{}});return {inside};}},{{"key":"body:0"}}));'
    )


def drawn_as(text: str = "", *more: tuple[str, str, Any], start: bool = True) -> list[Any]:
    """An answer drawn by a program: the message, then the patches of one event."""
    one = '__dil.jsx("text",null,__dilConstants["0"])'
    dil = {"code": program(one), "constants": {"0": text}, "fallbackMarkdown": text}
    message = {
        "id": "a1",
        "author": {"role": "assistant"},
        "content": {"content_type": "text", "parts": [text if start else ""]},
        "status": "in_progress",
        "metadata": {"model_dil_v2": dil},
        "recipient": "all",
        "channel": "final",
    }
    items = [{"p": p, "o": o, "v": v} for p, o, v in more]
    return [{"v": {"message": message}, "c": 3}, {"o": "patch", "v": items}]


def drawn_page(events: ChatGPTEvents, sent: list[Any]) -> dict[str, Any]:
    """What the page has at the end of an answer."""
    page: dict[str, Any] = {}
    base, last = "", "add"
    for one in sent:
        out = events.event("delta", one, masking._sse("delta", one))
        said = masking._sse_data(out)[1]
        base, last = said.get("p", base), said.get("o", last)
        if isinstance(said["v"], dict) and "message" in said["v"]:
            page = said["v"]
            continue
        items = said["v"] if last == "patch" else [{"p": "", "o": last, "v": said["v"]}]
        for i in items:
            *path, name = (base + i["p"]).strip("/").split("/")
            holder: Any = page
            for step in path:
                holder = holder[int(step)] if isinstance(holder, list) else holder[step]
            key = int(name) if isinstance(holder, list) else name
            if i["o"] != "append":
                holder[key] = i["v"]
            elif isinstance(i["v"], dict):
                holder[key] |= i["v"]
            else:
                holder[key] += i["v"]
    return page["message"]


META = "/message/metadata/model_dil_v2/"


@pytest.mark.parametrize("start", [True, False])
def test_the_program_that_draws_an_answer_shows_the_mark_and_the_values(start: bool) -> None:
    copied = TOKEN.replace("[", "\\[").replace("]", "\\]").replace("_", "\\_")
    two = '__dil.jsx(__dil.Fragment,null,__dil.jsx("title",{"size":"xl"},__dilConstants["0"]))'
    restore = masking.Restore(VALUES, "> 🪄 **Evokai** · 1 value hidden\n\n")
    restore.lock = True
    events = ChatGPTEvents(restore)
    message = drawn_page(
        events,
        drawn_as(
            "z",
            ("/message/content/parts/0", "append", f"ebra {TOKEN}"),
            (META + "constants", "append", {"0": f"zebra {TOKEN[:6]}", "1": 3}),
            (META + "constants", "append", {"0": f"zebra {TOKEN}"}),
            (META + "fallbackMarkdown", "append", "ebra " + copied[:9]),
            (META + "fallbackMarkdown", "append", copied[9:] + " end"),
            *([(META + "code", "replace", program(two))] if start else []),
            start=start,
        ),
    )
    dil = message["metadata"]["model_dil_v2"]
    mark = '__dil.jsx("text",null,"🪄 Evokai · 1 value hidden")'
    inside = two if start else '__dil.jsx("text",null,__dilConstants["0"])'
    assert dil["code"] == program(f"__dil.jsx(__dil.Fragment,null,{mark},{inside})")
    assert dil["constants"] == {"0": f"zebra {marks.LOCK}Ada", "1": 3}
    assert dil["fallbackMarkdown"] == "zebra Ada end"
    assert message["content"]["parts"][0].startswith("> 🪄 **Evokai**") and events.carried


def test_a_program_that_grows_in_pieces_or_was_not_seen_from_its_start() -> None:
    whole = program('__dil.jsx("text",null,__dilConstants["0"])')
    events = ChatGPTEvents(masking.Restore(VALUES, "> 🪄 **Evokai** · x\n\n"))
    message = drawn_page(
        events,
        drawn_as(
            "To ",
            (META + "code", "replace", whole[:60]),
            (META + "code", "append", whole[60:]),
            (META + "constants/0", "append", TOKEN[:5]),
            (META + "constants/0", "append", TOKEN[5:]),
        ),
    )
    dil = message["metadata"]["model_dil_v2"]
    assert '"🪄 Evokai · x")' in dil["code"] and dil["constants"] == {"0": "To Ada"}
    # Resumed half way: the texts keep what the page has already.
    events = ChatGPTEvents(masking.Restore(VALUES, MARK), resumed=True)
    said = {"p": META + "code", "o": "append", "v": whole[60:], "c": 3}
    assert masking._sse_data(events.event("delta", said, masking._sse("delta", said)))[1] == said
    said = {"p": META + "fallbackMarkdown", "o": "append", "v": f"a {TOKEN}"}
    assert (
        masking._sse_data(events.event("delta", said, masking._sse("delta", said)))[1]["o"]
        == "append"
    )


def test_an_answer_read_again_from_the_site_is_shown_as_it_came() -> None:
    values = Values()
    values.remember({**VALUES, "[EMAIL_00000001]": "Bob"})
    values.lock = True
    mark = "> 🪄 **Evokai** · 1 value hidden: 🔒 Ada → `[EMAIL_00000001]`\n\n"
    events = ChatGPTEvents(masking.Restore(values, mark))
    said = drawn_as(f"To {TOKEN}", ("/message/status", "replace", "finished_successfully"))
    came = json.loads(json.dumps(said[0]["v"]["message"]))
    first = drawn_page(events, said)["metadata"]["model_dil_v2"]["code"]
    kept = mark.replace("[", f"[{marks.JOIN}")  # its placeholder must not become the value
    mine = {
        "id": "u1",
        "author": {"role": "user"},
        "content": {"content_type": "text", "parts": [f"Write to {TOKEN}"]},
    }
    other = {**json.loads(json.dumps(came)), "id": "a0"}  # its mark is no longer known
    again = Reread(values, "", lock=True)
    again.feed(json.dumps({"messages": [mine, came, other, 3]}).encode())
    one, two, three, _ = json.loads(again.finish())["messages"]
    assert one["content"]["parts"] == [f"Write to {masking.covered(TOKEN)}"]
    shows = [f"To {marks.LOCK}Ada"]
    assert two["content"]["parts"] == [kept + shows[0]]
    dil = two["metadata"]["model_dil_v2"]
    assert dil["code"] == first.replace("[EMAIL", f"[{marks.JOIN}EMAIL")
    assert "🪄 Evokai" in first and "Bob" not in str(two)
    assert dil["constants"] == {"0": shows[0]} and dil["fallbackMarkdown"] == "To Ada"
    assert three["content"]["parts"] == shows
    assert three["metadata"]["model_dil_v2"]["code"] == came["metadata"]["model_dil_v2"]["code"]
    # Nothing hidden, but something said (sent in clear): the mark comes back all the same.
    values.answered("a5", mark)
    plain_one = {**came, "id": "a5", "content": {"parts": ["", "Hi"]}, "metadata": {}}
    again = Reread(values, "")
    again.feed(json.dumps({"messages": [plain_one]}).encode())
    assert json.loads(again.finish())["messages"][0]["content"]["parts"] == ["", kept + "Hi"]


# Without an account


def guest_lines(*texts: str) -> str:
    """The lines recorded on 2026-12-31, with another text."""
    code = (
        "DIL.render(__dil.jsx(()=>{const __dilConstants=DIL.useConstants();"
        'return __dil.jsx("text",null,__dilConstants["0"]);},{"key":"body:0"}));'
    )
    head = {"version": 2, "type": "content", "messageId": "m1", "markdown": ""}
    out: list[dict[str, Any]] = [{"type": "control", "detail": {"kind": "started"}, "version": 2}]
    for i, text in enumerate(texts):
        copied = text.replace("[", "\\[").replace("]", "\\]").replace("_", "\\_")
        dil = {"kind": "dil", "code": code, "constants": {"0": text}, "fallbackMarkdown": copied}
        mode = "append" if i else "replace"
        out.append({**head, "revision": i + 1, "mode": mode, "dil": dil, "status": "streaming"})
    out.append({**head, "revision": len(texts) + 1, "mode": "append", "status": "complete"})
    return "\n".join(json.dumps(x) for x in [*out, {"type": "end", "version": 2}]) + "\n"


async def test_a_visitor_without_an_account(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
) -> None:
    path = "/unauth-mweb/conversation/updates"
    kind = "application/vnd.openai.conversation-source+ndjson; charset=utf-8"

    def answer(body: bytes) -> Response:
        said = marks.without_note(parse_qs(body.decode())["prompt"][0])
        return Response(guest_lines(said[:4], said), media_type=kind)

    pc.up.answers[path] = answer
    form = {"conversationState": '{"messages":[]}', "imageAttachments": "[]", "empty": ""}
    url = "https://chatgpt.com" + path
    head = {"content-type": "application/x-www-form-urlencoded"}
    async with pc.app() as app:
        body = urlencode({**form, "prompt": f"Write to {MAIL} & go"})
        r = await app.post(url, content=body, headers=head)
        sent = parse_qs(pc.up.seen[-1].body.decode(), keep_blank_values=True)
        assert MAIL not in str(sent) and sent["prompt"][0].endswith(f" & go\n\n{marks.NOTE}")
        assert {k: v[0] for k, v in sent.items() if k != "prompt"} == form
        drawn = [json.loads(x)["dil"] for x in r.text.splitlines() if '"dil"' in x]
        text = drawn[-1]["constants"]["0"]
        assert marks.unlocked(text) == f"Write to {MAIL} & go"
        for one in drawn:  # each line has all of it
            assert '__dil.jsx("text",null,"🪄 Evokai · ' in one["code"]
            assert one["code"].endswith(
                '__dil.jsx("text",null,__dilConstants["0"]));},{"key":"body:0"}));'
            )
        assert drawn[-1]["fallbackMarkdown"] == f"Write to {MAIL} & go"
        # The next message, with the earlier ones as the page shows them.
        state = {
            "messages": [
                {"role": "user", "content": f"Write to {MAIL} & go"},
                {"role": "assistant", "content": {"parts": [text]}},
            ],
            "userMessageCount": 1,
        }
        more = {**form, "conversationState": json.dumps(state)}
        await app.post(url, content=urlencode({**more, "prompt": "Thanks"}), headers=head)
        sent = parse_qs(pc.up.seen[-1].body.decode(), keep_blank_values=True)
        assert MAIL not in str(sent) and "🪄" not in str(sent)
        assert sent["prompt"] == [f"Thanks\n\n{marks.NOTE}"]  # the messages before hold some
        said = json.loads(sent["conversationState"][0])["messages"]
        token = masking.TOKEN.findall(said[0]["content"])[0]
        assert said[0]["content"] == f"Write to {token} & go"
        assert said[1]["content"]["parts"] == [f"Write to {token} & go"]
        await pc.desk.put("/tools/chatgpt", {"choice": "block"})
        body = urlencode({**more, "prompt": f"Write to {MAIL} & go"})
        await app.post(url, content=body, headers=head)
        sent = parse_qs(pc.up.seen[-1].body.decode(), keep_blank_values=True)
        assert "Write to" not in str(sent) and MAIL not in str(sent)
    seen = await pc.desk.get("/activity?days=7")
    assert {t["tool"] for t in seen["byTool"]} == {"chatgpt"}


def test_a_visitors_answer_in_markdown_or_drawn_otherwise() -> None:
    def line(markdown: str, mode: str, status: str = "streaming") -> bytes:
        said = {"type": "content", "mode": mode, "markdown": markdown, "status": status}
        return json.dumps(said).encode() + b"\n"

    lines = GuestLines(masking.Restore(VALUES, MARK))
    raw = line("Hello [EMA", "replace") + line("IL_0123abcd], see [A", "append")
    out = lines.feed(raw + line("", "append", "complete")) + lines.finish()
    assert (
        "".join(json.loads(x)["markdown"] for x in out.splitlines()) == f"{MARK}Hello Ada, see [A"
    )
    # Drawn by a program of another shape: the values only, and it is owed.
    owed: list[str] = []
    lines = GuestLines(masking.Restore(VALUES, MARK, owed.append))
    drawn = guest_lines(f"To {TOKEN}").replace("return __dil", "return draw")
    out = lines.feed(drawn.encode()[:-1]) + lines.finish()
    assert b"To Ada" in out and b"MARK" not in out and owed == [MARK] and not lines.carried
    assert plain("> 🪄 **Evokai** · `x`  \n> 🔒 y\n\n") == "🪄 Evokai · x  \n🔒 y\n\n"


# What is owed


def test_an_owed_notice_is_never_given_up_in_silence(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    owed = Owed(900)
    owed.set("k1:claude", MARK, "claude")
    owed.set("k1:chatgpt", "other", "chatgpt")
    now[0] += 899
    assert owed.get("k1:claude") == MARK
    owed.shown("k2", MARK)
    owed.shown("k1", "other")
    assert owed.get("k1:chatgpt") is None and owed.get("k1:claude") == MARK
    assert "gateway_notice_lost" not in caplog.text
    now[0] += 2
    assert owed.get("k1:chatgpt") is None  # any use finds what is late
    said = next(r for r in caplog.records if r.message == "gateway_notice_lost")
    assert said.__dict__["tool"] == "claude" and owed.get("k1:claude") is None


def test_the_persons_own_message_comes_back_covered() -> None:
    """The page shows what the site says the person wrote, in place of what they typed."""
    token, value = next(iter(VALUES.items()))
    events = ChatGPTEvents(masking.Restore(VALUES))
    said = {
        "type": "input_message",
        "input_message": {"author": {"role": "user"}, "content": {"parts": [f"for {token}"]}},
    }
    raw = f"data: {json.dumps(said)}\n\n".encode()
    out = events.event(None, said, raw)
    back = json.loads(out.decode().split("data: ", 1)[1])
    assert back["input_message"]["content"]["parts"] == [f"for {masking.covered(token)}"]
    assert value.encode() not in out and "🔒" in masking.covered(token)
    other = {"type": "title_generation", "title": "x"}
    assert events.event(None, other, b"same") == b"same"


def _shows(drawn: Any, texts: Sequence[str]) -> list[str]:
    said = drawn.whole({"constants": {str(i): t for i, t in enumerate(texts)}}, "")
    return list(said["constants"].values())


def test_a_placeholder_cut_in_more_texts_is_one() -> None:
    values = {TOKEN: "Ada"}
    half, rest = TOKEN.split("_")

    def show(_name: Any, text: str, code: bool) -> str:
        new = masking.restore(text, values)
        return new if code or new == text else marks.LOCK + new

    drawn = chatgpt_stream._Drawn(show, values, ended=True)
    lock = marks.LOCK
    for texts, shown in (
        (["to ", half, "_", rest, " ok"], ["to ", "", "", lock + "Ada", " ok"]),
        (["to " + half, "_" + rest + " ok"], ["to ", lock + "Ada ok"]),
        # What only looks like the start of one stays where it was.
        (["see [A", "B] then"], ["see [A", "B] then"]),
        ([half, "", "x y", "[B"], [half, "", "x y", "[B"]),
        ([half, "_", TOKEN], [half, "_", lock + "Ada"]),
    ):
        assert _shows(drawn, texts) == shown
    # While it is written: a value comes with the end of its placeholder, never a half of it.
    drawn = chatgpt_stream._Drawn(show, values)
    inside = '__dil.jsx("code",null,__dilConstants["5"])'
    drawn.patch("/code", "add", program(inside), "")
    assert drawn.patch("/constants", "add", {"0": "to ", "1": half}, "")[1] == {"0": "to ", "1": ""}
    assert drawn.patch("/constants", "append", {"2": "_"}, "")[1] == {"2": ""}
    assert drawn.patch("/constants/3", "add", rest[:4], "") == ("add", "")
    assert drawn.patch("/constants/3", "append", rest[4:], "") == ("replace", lock + "Ada")
    assert drawn.patch("/constants", "append", {"4": " or ", "5": TOKEN, "6": 1}, "")[1] == {
        "4": " or ",
        "5": "Ada",
        "6": 1,
    }
    assert drawn.patch("/constants", "append", {"7": half}, "")[1] == {"7": ""}
    assert drawn.patch("/constants", "append", {"8": " end"}, "")[1] == {"7": half, "8": " end"}


def test_what_the_pages_say_by_themselves_is_no_request() -> None:
    from evokai.gateway.proxy.adapters import anything, openai
    from evokai.gateway.proxy.adapters.base import FormatUnknown

    about = {"codex_usage_system_name": "web", "codex_usage_user_agent": "Mozilla/5.0 (X11; Linux)"}
    command: dict[str, object] = {"type": "presence", "state": "foreground", "metadata": about}
    socket = openai.ChatGPTSocket()
    assert socket.inspect(json.dumps([{"command": command, "id": 5}]).encode()) is None
    mail = "ada" + "@" + "acme-widgets.com"
    for more in (
        {**command, "metadata": {**about, "note": "a text of theirs"}},
        {**command, "metadata": {"codex_usage_user_agent": f"write to {mail}"}},
        {**command, "type": "say"},
    ):
        with pytest.raises(FormatUnknown):
            socket.inspect(json.dumps([{"command": more, "id": 5}]).encode())
    assert anything.asks("/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate")
    assert not anything.asks("/_/BardChatUi/cspreport")
    assert anything.surface_of("ws.chatgpt.com") == anything.surface_of("chatgpt.com") == "chatgpt"
    assert anything.surface_of("api.openai.com") == "codex"
