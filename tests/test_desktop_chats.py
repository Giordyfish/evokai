"""Evokai Desktop's chats: the apps' own requests through the real proxy, to a fake provider.

The computer's settings (its network's PAC address, its certificate store) are played: a test
never changes those of the computer it runs on.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] (certutil on a throwaway store)
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from starlette.responses import JSONResponse, Response

from evokai.desktop import chats, service, system
from evokai.desktop.command import restore
from evokai.desktop.kept import FILE
from evokai.desktop.tools import ClaudeCode
from evokai.gateway import chat_formats, checks, marks, masking
from evokai.gateway.proxy.adapters import Frame, Inspection, Request
from evokai.gateway.proxy.engine import WS_ASKED, EvokaiAddon
from evokai.gateway.proxy.service import ProxyService
from evokai.gateway.proxy.texts import Texts, unasked
from evokai.identity.models import GatewayPerson
from tests import proxy_fixtures as fx
from tests.proxy_harness import UPSTREAM_HOSTS, FakeUpstream, client_ssl, serve_upstream
from tests.test_desktop_service import Desk, _window, desk  # ruff: ignore[unused-import] (a fixture)

MAIL = "henry.marsh@example.com"
CHAT = f"/api/organizations/{fx.ORG}/chat_conversations/{fx.CONV}"
GPT = "/backend-api/conversation"


@dataclass
class Computer:
    """The settings Evokai changes on a person's computer."""

    url: str | None = None
    roots: dict[str, str] = field(default_factory=dict)
    """The certificates trusted, by their file."""
    problem: str = ""
    """Raised by the network (``other_proxy``) or the store (``nss_tools``, ``refused``)."""

    @property
    def trusted(self) -> list[str]:
        return list(self.roots.values())

    def check(self) -> None:
        if self.problem == "other_proxy":
            raise system.NotPossible("other_proxy")

    def set(self, url: str) -> None:
        self.check()
        self.url = url

    def clear(self) -> None:
        self.url = None

    def add(self, root: Path) -> None:
        if self.problem:
            raise system.NotPossible(self.problem)
        self.roots[str(root)] = root.read_text()

    def remove(self, root: Path) -> None:
        self.roots.pop(str(root), None)


@dataclass
class Pc:
    """The person's computer, with the chats on."""

    desk: Desk
    computer: Computer
    up: FakeUpstream

    def app(self) -> httpx.AsyncClient:
        """A chat app: it follows the computer's proxy and trusts the computer's certificates."""
        assert self.desk.app.state.desktop.chats.running
        port = self.desk.app.state.desktop.chats.engine.port
        root = client_ssl(self.desk.home / "certificate" / "root.crt")
        return httpx.AsyncClient(proxy=f"http://127.0.0.1:{port}", verify=root, timeout=10)

    async def pac(self) -> str:
        assert self.computer.url is not None
        return (await self.desk.client.get(self.computer.url)).text


@pytest.fixture
def computer(monkeypatch: pytest.MonkeyPatch) -> Computer:
    one = Computer()
    monkeypatch.setattr(system, "network", lambda: one)
    monkeypatch.setattr(system, "trust", lambda: one)
    return one


@pytest.fixture
async def pc(
    computer: Computer,
    desk: Desk,  # ruff: ignore[redefined-while-unused] (the fixture)
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[Pc]:
    up = FakeUpstream()
    async with serve_upstream(tmp_path, up) as (port, upstream_ca):
        monkeypatch.setattr(
            chats,
            "Engine",
            functools.partial(
                chats.Engine,
                trusted_ca=str(upstream_ca),
                overrides=dict.fromkeys(UPSTREAM_HOSTS, ("127.0.0.1", port)),
            ),
        )
        monkeypatch.setattr(service, "PORT", 0)  # tests run side by side
        view = await desk.put("/chats", {"on": True})
        assert view["chats"]["on"] is True and view["chats"]["problem"] == ""
        yield Pc(desk, computer, up)
        await desk.put("/chats", {"on": False})


def _sse(*events: Any) -> bytes:
    return b"".join(f"data: {json.dumps(e)}\n\n".encode() for e in events)


def _claude(body: bytes) -> Response:
    """claude.ai repeats the prompt, in pieces that cut a placeholder in two."""
    prompt = json.loads(body)["prompt"]
    pieces = [prompt[i : i + 7] for i in range(0, len(prompt), 7)]
    start = {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}}
    deltas = [
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": p}}
        for p in pieces
    ]
    end = {"type": "content_block_stop", "index": 0}
    return Response(_sse(start, *deltas, end), media_type="text/event-stream")


def _shown(raw: str) -> str:
    out = ""
    for line in raw.splitlines():
        if line.startswith("data: {"):
            out += (json.loads(line[6:]).get("delta") or {}).get("text", "")
    return out


async def test_claude_never_sees_the_data_and_the_person_does(pc: Pc) -> None:
    pc.up.answers[CHAT + "/completion"] = _claude
    url = "https://claude.ai" + CHAT
    async with pc.app() as app:
        r = await app.post(url + "/completion", json=fx.chat_body(f"Write to {MAIL}"))
        sent = json.loads(pc.up.seen[-1].body)["prompt"]
        assert MAIL not in sent and re.search(r"\[EMAIL_[0-9a-f]{8}\]", sent)
        assert f"Write to {marks.LOCK}{MAIL}" in _shown(r.text) and _shown(r.text).startswith(
            "> 🪄 **Evokai**"
        )
        # The next message hides nothing, but its answer repeats what the first one hid.
        token = masking.TOKEN.findall(sent)[0]
        pc.up.answers[CHAT + "/completion"] = lambda _: _claude(
            json.dumps({"prompt": f"I wrote to {token}"}).encode()
        )
        r = await app.post(url + "/completion", json=fx.chat_body("Did you?"))
        assert _shown(r.text) == f"I wrote to {marks.LOCK}{MAIL}"
        # The conversation opened again, and its title.
        saved = {"name": f"To {token}", "chat_messages": [{"text": sent}]}
        pc.up.answers[CHAT] = lambda _: JSONResponse(saved)
        assert (await app.get(url)).json() == {
            "name": f"To {MAIL}",
            "chat_messages": [{"text": f"Write to {MAIL}"}],
        }
        # The person's own message says what was hidden in it; edited and sent again, it does not.
        said = {"sender": "human", "text": "", "content": [{"type": "text", "text": sent}]}
        pc.up.answers[CHAT] = lambda _: JSONResponse({"chat_messages": [said]})
        shown = (await app.get(url)).json()["chat_messages"][0]["content"][0]["text"]
        assert shown.replace("\u2060", "") == f"Write to 🔒 {token}"
        pc.up.answers[CHAT + "/completion"] = _claude
        await app.post(url + "/completion", json=fx.chat_body(shown))
        assert json.loads(pc.up.seen[-1].body)["prompt"] == marks.without_note(sent)
        await app.post(url + "/title", json={"message_content": f"about {MAIL}"})
        assert MAIL.encode() not in pc.up.seen[-1].body
    seen = await pc.desk.get("/activity?days=7")
    assert {t["tool"] for t in seen["byTool"]} == {"claude"}
    assert MAIL not in json.dumps(seen) and seen["totals"]["requests"] == 3


@pytest.mark.parametrize(
    "path",
    [
        "/backend-api/f/conversation",
        "/backend-anon/f/conversation",
        "/backend-anon/conversation",
        "/backend-api/wham/tasks",
        "/backend-api/gizmos",
        "/backend-api/a-page-of-tomorrow",
    ],
)
async def test_nothing_typed_leaves_from_a_page_nobody_listed(pc: Pc, path: str) -> None:
    body = {"text": f"Write to {MAIL}"}
    if path.endswith("conversation"):
        body = fx.chatgpt_conversation(f"Write to {MAIL}")
    async with pc.app() as app:
        await app.post(f"https://chatgpt.com{path}", json=body)
        assert MAIL.encode() not in pc.up.seen[-1].body and b"EMAIL_" in pc.up.seen[-1].body


async def test_what_concerns_the_account_goes_as_it_is(pc: Pc) -> None:
    """An invitation or an account's address keeps the real value."""
    async with pc.app() as app:
        body = {"email": MAIL}
        r = await app.post(f"https://claude.ai/api/organizations/{fx.ORG}/invites", json=body)
        assert r.status_code == 200 and json.loads(pc.up.seen[-1].body) == body


async def test_chatgpt_gets_placeholders_and_the_answer_its_values(pc: Pc) -> None:
    def answer(body: bytes) -> Response:
        said = marks.without_note(json.loads(body)["messages"][-1]["content"]["parts"][0])
        path = "/message/content/parts/0"
        first, rest = said[:12], said[12:]
        events = [
            {"p": "", "o": "add", "v": {"message": {"content": {"parts": [""]}}}},
            {"p": path, "o": "append", "v": first},
            *({"v": c} for c in rest),
            {"p": "", "o": "patch", "v": [{"p": "/message/status", "o": "replace", "v": "done"}]},
        ]
        return Response(_sse(*events) + b"data: [DONE]\n\n", media_type="text/event-stream")

    pc.up.answers[GPT] = answer
    async with pc.app() as app:
        r = await app.post(
            "https://chatgpt.com" + GPT,
            json=fx.chatgpt_conversation(f"Write to {marks.LOCK}{MAIL} now"),
        )
    assert MAIL.encode() not in pc.up.seen[-1].body
    said = "".join(
        e["v"]
        for line in r.text.splitlines()
        if line.startswith("data: {") and isinstance((e := json.loads(line[6:]))["v"], str)
    )
    assert said.endswith(f"Write to {marks.LOCK}{MAIL} now") and r.text.rstrip().endswith("[DONE]")
    assert said.startswith("> 🪄 **Evokai**") and said.count("🪄") == 1


async def test_a_blocked_chat_says_why_and_a_passed_one_is_not_opened(pc: Pc) -> None:
    pc.up.answers[CHAT + "/completion"] = _claude
    url = "https://claude.ai" + CHAT + "/completion"
    first = pc.computer.url
    assert 'host == "claude.ai"' in await pc.pac()
    await pc.desk.put("/tools/claude", {"choice": "block"})
    async with pc.app() as app:
        await app.post(url, json=fx.chat_body("hello there"))
        assert "hello there" not in json.loads(pc.up.seen[-1].body)["prompt"]
    await pc.desk.put("/tools/claude", {"choice": "pass"})
    pac = await pc.pac()
    assert 'host == "claude.ai"' not in pac and 'host == "chatgpt.com"' in pac
    assert pc.computer.url != first  # a new address: the apps read it again
    assert pc.desk.app.state.desktop.chats.proxy.connect("claude.ai", 443) == "tunnel"


async def test_a_program_that_sends_everything_here_reaches_the_rest(pc: Pc) -> None:
    """The Claude Code inside Claude Desktop takes the proxy of one host for all it does."""
    await pc.desk.put("/ais", {"services": ["deepseek"]})
    hits: list[bytes] = []

    async def plain(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        hits.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\nconnection: close\r\n\r\nhi")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(plain, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with pc.app() as app:
            assert (await app.get(f"http://127.0.0.1:{port}/x")).text == "hi"
            with pytest.raises(httpx.ProxyError):
                await app.get("https://chat.deepseek.com/")
            assert (await app.get("http://chat.deepseek.com/")).status_code == 403
    finally:
        server.close()
    assert hits[0].startswith(b"GET /x")
    proxy = pc.desk.app.state.desktop.chats.proxy
    for host, at in (("registry.npmjs.org", 443), ("mcp.example.com", 8443), ("10.0.0.7", 443)):
        assert proxy.connect(host, at) == "tunnel", host
    assert proxy.connect("claude.ai", 443) == "intercept"
    assert proxy.connect("chat.deepseek.com", 443) is None


async def test_the_window_asks_about_a_chat_too(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:
    pc.up.answers[CHAT + "/completion"] = _claude
    url = "https://claude.ai" + CHAT + "/completion"
    said = _window(pc.desk, monkeypatch, {"answer": "send"}, {"answer": "stop"}, {"answer": "send"})
    asked = lambda: [v["control"] for e, v in said if e == "decide"]  # ruff: ignore[lambda-assignment]
    await pc.desk.put("/decide", {"when": "hiding"})
    async with pc.app() as app:
        await app.post(url.replace("completion", "title"), json={"message_content": MAIL})
        assert MAIL.encode() not in pc.up.seen[-1].body and not said
        await app.post(url, json=fx.chat_body(f"Write to {MAIL}"))
        assert json.loads(pc.up.seen[-1].body)["prompt"].endswith(f"Write to {MAIL}")
        other = "bob" + "@" + "acme-widgets.com"
        await app.post(url, json=fx.chat_body(f"Write to {other}"))
        prompt = json.loads(pc.up.seen[-1].body)["prompt"]
        assert other not in prompt and "you cancelled this message" in prompt
        # Its title does not go either: what the person cancelled is in it.
        sent = len(pc.up.seen)
        title = url.replace("completion", "title")
        r = await app.post(title, json={"message_content": f"Write to {other}"})
        assert len(pc.up.seen) == sent and r.status_code >= 400
        await app.post(title, json={"message_content": "Something else"})
        assert len(pc.up.seen) == sent + 1
        assert asked() == ["hiding", "hiding"]
        await pc.desk.put("/tools/claude", {"choice": "block"})
        await app.post(url, json=fx.chat_body("hello there"))
        assert json.loads(pc.up.seen[-1].body)["prompt"] == "hello there"
    assert asked()[2:] == ["gateway.tool"]


def _invoked(text: str) -> bytes:
    """What Microsoft 365 Copilot sends when the person writes."""
    message = {"author": "user", "text": text, "messageType": "Chat", "requestId": "r-1"}
    said = {"arguments": [{"source": "officeweb", "message": message}], "invocationId": "0"}
    return (json.dumps({**said, "target": "chat", "type": 4}) + "\x1e" + '{"type":1}\x1e').encode()


def _sent(text: str) -> bytes:
    """What Copilot sends when the person writes."""
    content = [{"type": "text", "text": text}]
    return json.dumps({"event": "send", "conversationId": "c-1", "content": content}).encode()


@pytest.mark.parametrize(
    ("host", "path", "message"),
    [
        ("substrate.office.com", "/m365Copilot/Chathub/o@t", _invoked),
        ("copilot.com", "/c/api/chat", _sent),
        ("copilot.microsoft.com", "/c/api/chat", _sent),
    ],
)
async def test_the_window_asks_about_copilot_too(
    pc: Pc,
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    path: str,
    message: Callable[[str], bytes],
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "send"}, {"answer": "stop"}, {"answer": "hide"})
    asked = lambda: [v["items"][0]["text"] for e, v in said if e == "decide"]  # ruff: ignore[lambda-assignment]
    await pc.desk.put("/decide", {"when": "hiding"})
    proxy = pc.desk.app.state.desktop.chats.proxy
    up = Request("GET", host, path, [("upgrade", "websocket")], client="127.0.0.1")
    adapter = proxy.frame_adapter(host, path)
    other, third = ("bob" + "@" + "acme-widgets.com", "eve" + "@" + "acme-widgets.com")
    # What the page says by itself goes hidden: nobody is asked.
    quiet = await proxy.frame(up, adapter, json.dumps({"event": "options", "user": MAIL}).encode())
    assert quiet.replace is not None and MAIL.encode() not in quiet.replace and not said
    went = await proxy.frame(up, adapter, message(f"Write to {MAIL}"))
    assert not went.drop and went.replace is None
    stopped = await proxy.frame(up, adapter, message(f"Write to {other}"))
    assert stopped.drop
    if host == "substrate.office.com":
        # Its page waits for an answer: it is what Evokai says of it.
        answer, end = (json.loads(r.removesuffix(b"\x1e")) for r in stopped.reply)
        assert "cancelled" in answer["item"]["messages"][0]["text"]
        assert [(r["type"], r["invocationId"]) for r in (answer, end)] == [(2, "0"), (3, "0")]
        assert answer["item"]["requestId"] == "r-1"
    hidden = await proxy.frame(up, adapter, message(f"Write to {third}"))
    assert hidden.replace is not None and third.encode() not in hidden.replace
    assert asked() == [MAIL, other, third]


async def test_what_the_page_of_copilot_posts_is_not_asked_about(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(pc.desk, monkeypatch, {"answer": "send"})
    await pc.desk.put("/decide", {"when": "hiding"})
    async with pc.app() as app:
        await app.post("https://copilot.cloud.microsoft/chat", json={"user": MAIL})
    assert MAIL.encode() not in pc.up.seen[-1].body and not said


async def test_a_message_that_does_not_go_stays_as_it_was_written(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The site has the request that went instead: its page must not show it."""
    _window(pc.desk, monkeypatch, {"answer": "stop"}, {"answer": "stop"})
    await pc.desk.put("/decide", {"when": "hiding"})
    wrote = f'Write "hi" to {MAIL}\nand è'
    asked: list[str] = []

    def chatgpt(_: Any) -> Response:
        asked.append(json.loads(pc.up.seen[-1].body)["messages"][-1]["content"]["parts"][0])
        parts = {"author": {"role": "user"}, "content": {"parts": [asked[-1]]}}
        said = {"type": "input_message", "input_message": parts}
        return Response(f"data: {json.dumps(said)}\n\n", media_type="text/event-stream")

    def again(_: Any) -> JSONResponse:
        parts = {"author": {"role": "user"}, "content": {"parts": [asked[-1]]}}
        return JSONResponse({"mapping": {"a": {"message": parts}}})

    pc.up.answers[GPT] = chatgpt
    pc.up.answers[GPT + "/c1"] = again
    body = {
        "model": "gpt",
        "messages": [
            {"author": {"role": "user"}, "content": {"content_type": "text", "parts": [wrote]}}
        ],
    }
    async with pc.app() as app:
        r = await app.post("https://chatgpt.com" + GPT, json=body)
        assert "(ref " in asked[0] and MAIL not in asked[0]
        said = json.loads(r.text.split("data: ", 1)[1])
        [shown] = said["input_message"]["content"]["parts"]
        covered = re.sub(r"\[EMAIL_[0-9a-f]{8}\]", "@", shown.replace("\u2060", ""))
        assert covered == wrote.replace(MAIL, "🔒 @")
        r = await app.get("https://chatgpt.com" + GPT + "/c1")
        assert r.json()["mapping"]["a"]["message"]["content"]["parts"] == [shown]
        # Started again, Evokai no longer knows the words: it still hides what went instead.
        pc.desk.app.state.desktop.chats.proxy.values.unsent.clear()
        r = await app.get("https://chatgpt.com" + GPT + "/c1")
        [left] = r.json()["mapping"]["a"]["message"]["content"]["parts"]
        assert left == "✋ Message not sent"
        # The same in Claude, whose page reads the conversation again.
        pc.up.answers[CHAT + "/completion"] = _claude
        await app.post(f"https://claude.ai{CHAT}/completion", json=fx.chat_body(wrote))
        prompt = json.loads(pc.up.seen[-1].body)["prompt"]
        messages = [{"sender": "human", "text": prompt}]
        pc.up.answers[CHAT] = lambda _: JSONResponse({"chat_messages": messages})
        r = await app.get(f"https://claude.ai{CHAT}")
        assert MAIL not in prompt and r.json()["chat_messages"][0]["text"] == shown


GENERIC = (
    "https://gemini.google.com/_/BardChatUi/data/x",
    "https://chat.mistral.ai/api/chat",
    "https://grok.com/rest/app-chat/conversations/new",
    "https://substrate.office.com/m365Copilot/Chathub",
)


async def _again(pc: Pc) -> None:
    """Evokai is closed and opened again: what it had in memory is gone."""
    mine = pc.desk.app.state.desktop
    old = mine.chats
    await old.stop()
    mine.chats = None
    await mine.apply()
    new = pc.desk.app.state.desktop.chats
    assert new.running and new.proxy.values is not old.proxy.values


@pytest.mark.parametrize("url", GENERIC)
@pytest.mark.parametrize("restarted", [False, True])
async def test_in_every_chat_the_own_message_is_covered_and_the_answers_are_not(
    pc: Pc, url: str, restarted: bool
) -> None:
    path = url.split("/", 3)[3]
    wrote = f"Write to {MAIL} please"
    async with pc.app() as app:
        await app.post(url, json={"message": wrote})
        sent = json.loads(pc.up.seen[-1].body)["message"]
        assert MAIL not in sent
    if restarted:
        await _again(pc)
    token = masking.TOKEN.findall(sent)[0]
    pc.up.answers["/" + path] = lambda _: JSONResponse({"q": sent, "a": f"I wrote to {token}"})
    async with pc.app() as app:
        shown = (await app.get(url)).json()
    assert shown["q"].replace("\u2060", "") == f"Write to 🔒 {token} please"
    assert MAIL in shown["a"]


@pytest.mark.parametrize("url", GENERIC)
async def test_an_answer_with_the_same_words_shows_the_values(pc: Pc, url: str) -> None:
    pc.up.answers["/" + url.split("/", 3)[3]] = lambda body: JSONResponse(json.loads(body))
    async with pc.app() as app:
        said = {"message": f"Write to {MAIL} please"}
        for _ in range(2):
            assert (await app.post(url, json=said)).json() == said


async def test_an_editor_never_gets_a_placeholder_for_code(pc: Pc) -> None:
    """It writes the answer in a file, also one it reads again."""
    path, line = "/api/provider/anthropic/v1/messages", f'owner = "{MAIL}"'
    pc.up.answers[path] = lambda body: JSONResponse(json.loads(body))
    said = {"messages": [{"role": "user", "content": line}]}
    async with pc.app() as app:
        assert (await app.post("https://ampcode.com" + path, json=said)).json() == said
        sent = json.loads(pc.up.seen[-1].body)
        assert MAIL not in json.dumps(sent)
        pc.up.answers["/api/threads/1"] = lambda _: JSONResponse(sent)
        assert (await app.get("https://ampcode.com/api/threads/1")).json() == said


async def test_the_answers_of_last_month_show_the_values(pc: Pc) -> None:
    pc.up.answers[CHAT + "/completion"] = _claude
    url = "https://claude.ai" + CHAT
    secret = "sk-ant-api03-" + "Ab3" * 31
    kept = pc.desk.home / FILE
    async with pc.app() as app:
        await app.post(url + "/completion", json=fx.chat_body(f"{MAIL} and {secret}"))
        sent = json.loads(pc.up.seen[-1].body)["prompt"]
    assert MAIL not in sent and secret not in sent
    assert kept.stat().st_mode & 0o777 == 0o600 and MAIL.encode() not in kept.read_bytes()

    async def opened() -> tuple[str, str]:
        rows = [{"sender": "human", "text": sent}, {"sender": "assistant", "text": sent}]
        pc.up.answers[CHAT] = lambda _: JSONResponse({"chat_messages": rows})
        async with pc.app() as app:
            mine, answer = (await app.get(url)).json()["chat_messages"]
        return mine["text"], answer["text"]

    mine, answer = await opened()
    assert MAIL not in mine and MAIL in answer and secret in answer
    await _again(pc)
    mine, answer = await opened()
    # A key is never written on this computer: its placeholder stays.
    assert MAIL not in mine and MAIL in answer and secret not in answer
    # A line that cannot be read, or a file of another install, is nothing.
    kept.write_bytes(b"damaged\n" + kept.read_bytes())
    await _again(pc)
    assert MAIL in (await opened())[1]
    # Turned off, what was kept goes, and nothing is written any more.
    view = await pc.desk.put("/chats/values", {"on": False})
    assert view["chats"]["keeps"] is False and not kept.exists()
    assert MAIL in (await opened())[1]  # until Evokai is closed
    async with pc.app() as app:
        await app.post(url + "/completion", json=fx.chat_body("and to bob" + "@" + "example.org"))
    await _again(pc)
    assert not kept.exists() and MAIL not in (await opened())[1]
    # On again, what is known now is kept.
    async with pc.app() as app:
        await app.post(url + "/completion", json=fx.chat_body(f"Write to {MAIL}"))
    assert (await pc.desk.put("/chats/values", {"on": True}))["chats"]["keeps"] is True
    await _again(pc)
    assert MAIL in (await opened())[1]


@pytest.mark.parametrize("lang", ["en", "it"])
def test_the_request_that_went_instead_is_told_from_its_words(lang: str) -> None:
    said = Texts(locale=lang)
    old = said.instruction(said.get("cancelled"))
    said.ref = "0a1b2c3d"
    new = said.instruction(said.get("cancelled"))
    words = {"0a1b2c3d": 'a "b"\nc'}.get
    assert unasked(old, words) == said.get("unsent")
    assert unasked(new, words) == 'a "b"\nc'
    for ascii_ in (True, False):
        whole = json.dumps({"a": new, "b": [old], "c": "x"}, ensure_ascii=ascii_)
        back = {"a": 'a "b"\nc', "b": [said.get("unsent")], "c": "x"}
        assert json.loads(unasked(whole, words, escape=True)) == back
    asks = old.partition(":")[0]
    assert unasked(f'{asks}: "mine"', words) == f'{asks}: "mine"'


async def test_a_pause_puts_the_network_back_and_keeps_the_certificate(pc: Pc) -> None:
    root = pc.computer.trusted[0]
    await pc.desk.put("/pause", {"paused": True, "minutes": 5})
    assert (pc.computer.url, pc.computer.trusted) == (None, [root])
    assert pc.desk.app.state.desktop.chats.reading is False
    await pc.desk.put("/pause", {"paused": False})
    assert pc.computer.url and pc.computer.trusted == [root]
    await pc.desk.put("/chats", {"on": False})
    assert pc.computer.url is None and pc.computer.trusted == []
    assert not list((pc.desk.home / "certificate").iterdir())
    await pc.desk.put("/chats", {"on": True})  # and on again, with a new one
    assert pc.computer.trusted not in ([], [root])


async def test_a_connection_opened_before_a_pause_goes_on(pc: Pc) -> None:
    pc.up.answers[CHAT + "/completion"] = _claude
    url = "https://claude.ai" + CHAT + "/completion"
    async with pc.app() as app:
        await app.post(url, json=fx.chat_body("hello there"))  # it stays open
        await pc.desk.put("/pause", {"paused": True, "minutes": 5})
        r = await app.post(url, json=fx.chat_body(f"Write to {MAIL}"))
        assert r.status_code == 200 and MAIL.encode() in pc.up.seen[-1].body
        await pc.desk.put("/pause", {"paused": False})
        await app.post(url, json=fx.chat_body(f"Write again to {MAIL}"))
        assert MAIL.encode() not in pc.up.seen[-1].body


async def test_a_chat_on_another_port_is_never_let_go_unread(pc: Pc) -> None:
    async with pc.app() as app:
        seen = len(pc.up.seen)
        url = "https://claude.ai:8443" + CHAT + "/completion"
        r = await app.post(url, json=fx.chat_body(f"Write to {MAIL}"))
    assert r.status_code == 403 and len(pc.up.seen) == seen


class _Message:
    """A message of an app on a WebSocket, as the engine has it."""

    def __init__(self, content: bytes) -> None:
        self.content = content
        self.injected = self.dropped = False
        self.from_client = self.is_text = True

    def drop(self) -> None:
        self.dropped = True


async def test_a_question_leaves_the_connection_of_copilot_alive(
    pc: Pc, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What keeps it open passes while the window waits, and what the page says next comes after."""
    proxy = pc.desk.app.state.desktop.chats.proxy
    addon, answer = EvokaiAddon(proxy), asyncio.Event()
    went: list[bytes] = []
    addon.send = lambda _flow, message, _text: went.append(message)

    async def frame(_up: Any, _adapter: Any, content: bytes) -> Frame:
        if b"Write" in content:
            await answer.wait()
        return Frame()

    monkeypatch.setattr(proxy, "frame", frame)
    request = SimpleNamespace(
        host="substrate.office.com",
        path="/m365Copilot/Chathub/o@t",
        headers=SimpleNamespace(fields=()),
        method="GET",
        scheme="https",
    )
    socket = SimpleNamespace(messages=[], timestamp_end=None)
    flow = SimpleNamespace(
        websocket=socket,
        request=request,
        metadata={},
        client_conn=SimpleNamespace(peername=("127.0.0.1", 1)),
    )

    async def sends(content: bytes) -> bool:
        socket.messages.append(_Message(content))
        call = addon.websocket_message(flow)  # ty: ignore[invalid-argument-type]
        await asyncio.wait_for(call, 1)
        return not socket.messages[-1].dropped

    asked, after = _invoked("Write to me"), b'{"target":"Metrics","type":1}\x1e'
    assert not await sends(asked)
    assert await sends(b'{"type":6}\x1e')
    assert not await sends(after)
    assert went == []
    answer.set()
    await asyncio.wait_for(flow.metadata[WS_ASKED], 1)
    assert went == [asked, after]
    assert await sends(after)


async def test_a_socket_opened_before_a_pause_goes_on(pc: Pc) -> None:
    host, path = "substrate.office.com", "/m365Copilot/Chathub/o@t"
    proxy = pc.desk.app.state.desktop.chats.proxy
    addon = EvokaiAddon(proxy)
    went: list[bytes] = []
    addon.send = lambda _flow, message, _text: went.append(message)

    async def sends(text: str) -> bytes:
        message = _Message(_invoked(text))
        request = SimpleNamespace(
            host=host, path=path, headers=SimpleNamespace(fields=()), method="GET", scheme="https"
        )
        flow = SimpleNamespace(
            websocket=SimpleNamespace(messages=[message], timestamp_end=None),
            request=request,
            metadata={},
            client_conn=SimpleNamespace(peername=("127.0.0.1", 1)),
        )
        await addon.websocket_message(flow)  # ty: ignore[invalid-argument-type]
        if (aside := flow.metadata.get(WS_ASKED)) is not None:
            await aside
            assert message.dropped
            return went.pop()
        return message.content

    assert MAIL.encode() not in await sends(f"Write to {MAIL}")
    await pc.desk.put("/pause", {"paused": True, "minutes": 5})
    assert await sends(f"Write to {MAIL}") == _invoked(f"Write to {MAIL}")


@pytest.mark.parametrize("problem", ["other_proxy", "nss_tools", "refused"])
async def test_what_cannot_be_done_is_said_and_nothing_is_left(
    computer: Computer,
    desk: Desk,  # ruff: ignore[redefined-while-unused] (the fixture)
    problem: str,
) -> None:
    computer.problem = problem
    view = await desk.put("/chats", {"on": True})
    assert view["chats"]["on"] is False and view["chats"]["problem"] == problem
    assert computer.url is None and computer.trusted == []
    assert not (desk.home / "certificate" / "root.crt").exists()


async def test_the_root_key_is_never_kept_and_the_certificate_signs_only_ai_hosts(pc: Pc) -> None:
    names = {p.name for p in (pc.desk.home / "certificate").iterdir()}
    assert names == {"key.pem", "chain.pem", "root.crt"}
    found = chats.Certificate(pc.desk.home / "certificate").load()
    assert found is not None and "example.com" not in found.permitted
    async with pc.app() as app:
        assert "is trusted" in (await app.get("https://evokai.check/")).text
    # Any other site goes on unopened: its own certificate reaches the app.
    assert pc.desk.app.state.desktop.chats.proxy.connect("example.com", 443) == "tunnel"


def test_after_a_crash_the_network_is_put_back(computer: Computer, tmp_path: Path) -> None:
    computer.url = "http://127.0.0.1:18787/agent/v1/desktop/proxy.pac?v=1"
    restore(tmp_path)
    assert computer.url is None


# The formats


def _through(kind: str, values: dict[str, str], raw: bytes, size: int = 5) -> bytes:
    change = masking.transform(kind, masking.Restore(values), "text/event-stream", "")
    assert change is not None
    out = b"".join(change.feed(raw[i : i + size]) for i in range(0, len(raw), size))
    return out + change.finish()


def test_copilot_tool_calls_get_the_values_back_escaped() -> None:
    token = "[EMAIL_0123abcd]"
    call = {"index": 0, "id": "c1", "function": {"name": "mail", "arguments": ""}}
    parts = ['{"to": "[EMA', "IL_0123", 'abcd]"}']
    chunks: list[dict[str, Any]] = [{"choices": [{"index": 0, "delta": {"tool_calls": [call]}}]}]
    chunks += [
        {"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": f}]}}]}
        for f in ({"arguments": p} for p in parts)
    ]
    chunks += [{"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}]
    raw = _sse(*chunks) + b"data: [DONE]\n\n"
    out = _through(chat_formats.COMPLETIONS, {token: 'a"b@example.com'}, raw).decode()
    got = ""
    for line in out.splitlines():
        if line.startswith("data: {"):
            for c in json.loads(line[6:])["choices"]:
                for t in c["delta"].get("tool_calls") or []:
                    got += t["function"]["arguments"]
    assert json.loads(got) == {"to": 'a"b@example.com'}
    assert out.endswith("data: [DONE]\n\n")


def test_chatgpts_older_stream_and_saved_conversation_carry_the_mark() -> None:
    def said(text: str, **more: Any) -> dict[str, Any]:
        return {"message": {"author": {"role": "assistant"}, "content": {"parts": [text]}} | more}

    raw = _sse(said("{}", recipient="python"), said("He"), said("Hello"))
    adapter = masking.FORMATS[chat_formats.CHATGPT]
    out = adapter.events(masking.Restore({}, "MARK "))
    got = b"".join(out.event(None, json.loads(x[6:]), x) for x in raw.split(b"\n\n") if x)
    texts = [
        json.loads(x[6:])["message"]["content"]["parts"][0]
        for x in got.decode().splitlines()
        if x.startswith("data: ")
    ]
    assert texts == ["{}", "MARK He", "MARK Hello"]
    token = "[NAME_00000000]"
    node = {"message": {"author": {"role": "user"}, "content": {"parts": [f"Hi {token}"]}}}
    again = chat_formats.Reread({token: "Ada"}, "")
    again.feed(json.dumps({"mapping": {"a": node, "b": {"message": None}}}).encode())
    parts = json.loads(again.finish())["mapping"]["a"]["message"]["content"]["parts"]
    assert parts[0].replace("\u2060", "") == f"Hi 🔒 {token}"
    assert marks.without_under(parts[0]) == f"Hi {token}"
    # Edited: what the person added stays, wherever it is, and so does their own padlock.
    assert marks.without_under(parts[0] + " and more") == f"Hi {token} and more"
    assert marks.without_under(parts[0] + "\nand more") == f"Hi {token}\nand more"
    for own in ("🔒 lock it", "Look\n\n🪄 Evokai · 3 things I like about it"):
        assert marks.without_under(own) == own
        marked = masking.covered(f"{token} {own}")
        assert marks.without_under(marked) == f"{token} {own}"
    old = "Hi Ada\n\n🪄 Evokai · 🔒 Ada → NAME_00000000\n🔒 +2"
    assert marks.without_under(old) == "Hi Ada"
    # Half an emoji, as in a title cut by the app: the conversation opens all the same.
    again = chat_formats.Reread({token: "Ada"}, "")
    again.feed(json.dumps({"mapping": {"a": node}, "title": "x \ud83d"}).encode())
    assert json.loads(again.finish())["title"] == "x \ud83d"


def test_an_unfinished_bracket_is_not_lost() -> None:
    path = "/message/content/parts/0"
    raw = _sse({"p": path, "o": "append", "v": "see [A"}, {"p": "/message/status", "v": "x"})
    out = _through(chat_formats.CHATGPT, {"[X_00000000]": "y"}, raw).decode()
    # The app counts the events: what was held goes in the next one, not in one of its own.
    first, second = (json.loads(x[6:]) for x in out.splitlines() if x)
    assert first["v"] == "see " and second["o"] == "patch"
    assert second["v"] == [
        {"p": path, "o": "append", "v": "[A"},
        {"p": "/message/status", "o": "append", "v": "x"},
    ]
    raw = _sse({"type": "completion", "completion": "[B", "stop_reason": "stop"})
    out = _through(chat_formats.CLAUDE_CHAT, {"[X_00000000]": "y"}, raw).decode()
    assert json.loads(out[6:])["completion"] == "[B"


# The computer's settings


def test_only_evokais_own_address_is_taken_away(monkeypatch: pytest.MonkeyPatch) -> None:
    mine = "http://127.0.0.1:18787/agent/v1/desktop/proxy.pac?v=ab"
    state = {"mode": "auto", "autoconfig-url": "http://proxy.example.com/company.pac"}

    def run(*command: str, timeout: float = 20) -> str:
        del timeout
        _, verb, _, key, *value = command
        if verb == "get":
            return f"'{state[key]}'\n"
        state[key] = value[0] if verb == "set" else ""
        return ""

    monkeypatch.setattr(system, "_must", run)
    gnome = system.Gnome()
    with pytest.raises(system.NotPossible) as refused:
        gnome.set(mine)
    assert refused.value.code == "other_proxy"
    gnome.clear()
    assert state["autoconfig-url"] == "http://proxy.example.com/company.pac"
    state |= {"mode": "none", "autoconfig-url": ""}
    gnome.set(mine)
    assert state == {"mode": "auto", "autoconfig-url": mine}
    gnome.set(mine + "c")  # its own address, changed
    state["mode"] = "manual"  # a VPN, or the person, since
    with pytest.raises(system.NotPossible):
        gnome.set(mine)
    gnome.clear()
    assert state == {"mode": "manual", "autoconfig-url": ""}
    state |= {"mode": "none"}
    gnome.set(mine)
    gnome.clear()
    assert state == {"mode": "none", "autoconfig-url": ""}


@pytest.mark.skipif(shutil.which("certutil") is None, reason="needs the NSS tools")
def test_the_certificate_goes_in_the_browsers_stores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    firefox = tmp_path / ".mozilla" / "firefox" / "abc.default"
    firefox.mkdir(parents=True)
    new = ["certutil", "-N", "-d", f"sql:{firefox}", "--empty-password"]
    subprocess.run(new, check=True)  # ruff: ignore[subprocess-without-shell-equals-true]
    certificate = chats.Certificate(tmp_path / "certificate")
    certificate.make()
    store = system.NssStores()

    def names(folder: Path) -> str:
        return system._must("certutil", "-L", "-d", f"sql:{folder}")

    asked: list[tuple[str, ...]] = []
    run = system._run

    def quiet(*command: str, **kw: Any) -> Any:
        """Never the real session's settings."""
        if command[0] != "systemctl":
            return run(*command, **kw)
        asked.append(command[2:])
        return None

    monkeypatch.setattr(system, "_run", quiet)
    monkeypatch.setattr(shutil, "which", lambda name: name)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv(system.EditorsEnv.NAME, raising=False)
    store.add(certificate.root)
    store.add(certificate.root)  # twice is once
    named = f"NODE_EXTRA_CA_CERTS={certificate.root}"
    assert named in system.EditorsEnv.file().read_text().splitlines()
    assert asked[-1] == ("set-environment", named)
    for folder in (firefox, tmp_path / ".pki" / "nssdb"):
        assert names(folder).count(system.NAME) == 1
    settings = ClaudeCode().path
    assert json.loads(settings.read_text())["env"] == {"NODE_EXTRA_CA_CERTS": str(certificate.root)}
    store.remove(certificate.root)
    assert not system.EditorsEnv.file().exists()
    assert "env" not in json.loads(settings.read_text())
    assert asked[-1] == ("unset-environment", "NODE_EXTRA_CA_CERTS")
    monkeypatch.setenv("NODE_EXTRA_CA_CERTS", "/etc/company.pem")
    system.EditorsEnv().add(certificate.root)  # another's choice stays
    assert not system.EditorsEnv.file().exists()
    with contextlib.suppress(system.NotPossible):
        assert system.NAME not in names(firefox)


async def test_every_part_with_a_name_is_taken_out_of_a_refused_request(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    """A part only the level recognises goes with the one everybody sees."""
    svc = desk.app.state.services
    desktop = desk.app.state.desktop
    gw = await desktop._gateway()
    parts = ["Hello", f"Write to {MAIL}", "My name is Henry Marsh, born on 12/03/1980"]
    found = Inspection(text="\n".join(parts), parts=parts, surface="codex")
    person = GatewayPerson(gw.id, await desktop._key_id(), "me")
    block = checks.Block("pii.model", 400, "invalid_request", "")
    assert await ProxyService(svc)._offending(gw, found, "openai", person, block) == {1, 2}


async def test_nothing_goes_on_before_it_is_known_what_is_read(  # ruff: ignore[unused-async] (it needs a loop)
    pc: Pc,
) -> None:
    proxy = chats.OnePerson(
        pc.desk.app.state.services, pc.desk.app.state.desktop.chats.proxy.person
    )
    assert proxy.connect("claude.ai", 443) is None and proxy.connect("example.com", 443) is None
    running = pc.desk.app.state.desktop.chats.proxy
    proxy.serve(running.hosts, running.blocks)
    assert proxy.connect("claude.ai", 443) == "intercept"
    assert proxy.connect("example.com", 443) == "tunnel"


async def test_the_proxy_never_calls_itself(pc: Pc) -> None:
    port = pc.desk.app.state.desktop.chats.engine.port
    for name in ("[::]", "x.localhost", "127.0.0.1"):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(
            f"GET /a HTTP/1.1\r\nHost: {name}:{port}\r\nConnection: close\r\n\r\n".encode()
        )
        said = await asyncio.wait_for(reader.read(), 5)
        assert said.startswith((b"HTTP/1.1 4", b"HTTP/1.1 5")), said[:80]
        writer.close()


async def test_the_address_of_the_chats_changes_at_every_start(pc: Pc) -> None:
    desktop = pc.desk.app.state.desktop
    first = pc.computer.url
    await desktop.apply()
    assert first is not None and pc.computer.url == first
    desktop._run = "another start"
    await desktop.apply()
    assert pc.computer.url != first
