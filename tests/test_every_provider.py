"""The AI apps that publish no format: read, hidden and shown again through the real proxy.

The providers are played, in the transports their apps are known to use: no real account was
tried.
"""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode

import pytest
import websockets
from starlette.responses import JSONResponse, Response

from evokai.gateway import model_rules, wire
from evokai.gateway.proxy import ca, catalogue
from evokai.gateway.proxy.adapters import Answer, Request
from evokai.gateway.proxy.adapters.anything import Anything
from evokai.gateway.proxy.service import Who
from tests import proxy_fixtures as fx
from tests.conftest import Env
from tests.proxy_harness import client_ssl, proxy_ca, serve_h2_echo
from tests.test_desktop_chats import Pc, computer, pc  # ruff: ignore[unused-import] (fixtures)
from tests.test_desktop_service import _window, desk  # ruff: ignore[unused-import] (a fixture)
from tests.test_gateway_proxy import GW, OP, _gate, req
from tests.test_gateway_wire import field

MAIL = "ada" + "@" + "example.com"
ASK = f"Write to {MAIL} today"


async def _activity(on: Any, ready: Any) -> dict[str, Any]:
    """The record, once it is written: that never delays a request."""
    for _ in range(100):
        seen = await on.desk.get("/activity?days=7")
        if ready(seen):
            break
        await asyncio.sleep(0.05)
    return seen


def _echo(body: bytes) -> Response:
    """The model repeats what it was asked."""
    return JSONResponse({"answer": body.decode()})


def _gemini(body: bytes) -> Response:
    """Google's answers: a guard line, then chunks with their length."""
    said = json.loads(parse_qs(body.decode())["f.req"][0])[1]
    line = json.dumps([["wrb.fr", None, json.dumps([None, [said]])]])
    text = f")]}}'\n\n{len(line) + 1}\n{line}\n"
    return Response(text, media_type="application/json")


GEMINI = "/_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate"
JSON = {"content-type": "application/json"}


@pytest.mark.parametrize(
    ("tool", "url", "body", "kind", "answer"),
    [
        (
            "gemini",
            f"https://gemini.google.com{GEMINI}",
            urlencode({"f.req": json.dumps([None, json.dumps([[ASK]])]), "at": "x"}).encode(),
            "application/x-www-form-urlencoded",
            _gemini,
        ),
        (
            "le_chat",
            "https://chat.mistral.ai/api/chat",
            json.dumps({"messageInput": [{"type": "text", "text": ASK}]}).encode(),
            "application/json",
            _echo,
        ),
        (
            "grok",
            "https://grok.com/rest/app-chat/conversations/new",
            json.dumps({"message": ASK}).encode(),
            "application/json",
            _echo,
        ),
        (
            "amp",
            "https://ampcode.com/api/provider/anthropic/v1/messages",
            json.dumps({"messages": [{"role": "user", "content": ASK}]}).encode(),
            "application/json",
            _echo,
        ),
        (
            "kiro",
            "https://q.us-east-1.amazonaws.com/generateAssistantResponse",
            json.dumps({"conversationState": {"content": ASK}}).encode(),
            "application/x-amz-json-1.0",
            _echo,
        ),
        (
            "windsurf",
            "https://server.codeium.com/exa.api_server_pb.ApiServerService/GetChatMessage",
            field(1, field(2, ASK)),
            "application/proto",
            lambda body: Response(body, media_type="application/proto"),
        ),
    ],
)
async def test_each_app_hides_and_shows_again(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
    tool: str,
    url: str,
    body: bytes,
    kind: str,
    answer: Any,
) -> None:
    path = "/" + url.split("/", 3)[3]
    pc.up.answers[path] = answer
    async with pc.app() as app:
        r = await app.post(url, content=body, headers={"content-type": kind})
    sent = pc.up.seen[-1].body
    assert MAIL.encode() not in sent and b"EMAIL_" in sent
    assert r.status_code == 200 and MAIL.encode() in r.content and b"EMAIL_" not in r.content
    seen = await _activity(pc, lambda x: x["totals"]["requests"])
    assert {t["tool"] for t in seen["byTool"]} == {tool}
    assert seen["totals"]["requests"] == 1 and MAIL not in json.dumps(seen)


async def test_microsoft_copilot_talks_on_a_websocket(pc: Pc) -> None:  # ruff: ignore[redefined-while-unused]
    port = pc.desk.app.state.desktop.chats.engine.port
    root = client_ssl(pc.desk.home / "certificate" / "root.crt")
    said = json.dumps({"arguments": [{"message": {"text": ASK}}], "type": 4}) + "\x1e"
    async with websockets.connect(
        "wss://substrate.office.com/m365Copilot/Chathub/a@b?access_token=x",
        proxy=f"http://127.0.0.1:{port}",
        ssl=root,
    ) as ws:
        await ws.send('{"protocol":"json","version":1}\x1e')
        assert await asyncio.wait_for(ws.recv(), 10) == '{"protocol":"json","version":1}\x1e'
        await ws.send(said)
        back = await asyncio.wait_for(ws.recv(), 10)
        assert MAIL not in pc.up.frames[-1] and "EMAIL_" in pc.up.frames[-1]
        assert json.loads(str(back).rstrip("\x1e"))["arguments"][0]["message"]["text"] == ASK
        # A bracket at the end of a message is no placeholder: it is not kept waiting.
        await ws.send('{"text":"a list: ["}')
        assert await asyncio.wait_for(ws.recv(), 10) == '{"text":"a list: ["}'
    async with pc.app() as app:  # Outlook uses the same host: its mail is not touched
        await app.post("https://substrate.office.com/owa/service.svc", json={"to": MAIL})
    assert json.loads(pc.up.seen[-1].body) == {"to": MAIL}


class Stream:
    """A request over HTTP/2 whose messages leave one at a time, as Cursor sends them."""

    def __init__(self, port: int, root: Any, host: str, path: str) -> None:
        self.port, self.root, self.host, self.path = port, root, host, path
        self.got = b""
        self.ended = False

    async def __aenter__(self) -> Stream:
        import h2.config
        import h2.connection

        self.r, self.w = await asyncio.open_connection("127.0.0.1", self.port)
        self.w.write(f"CONNECT {self.host}:443 HTTP/1.1\r\nHost: {self.host}:443\r\n\r\n".encode())
        await self.r.readuntil(b"\r\n\r\n")
        self.root.set_alpn_protocols(["h2"])
        await self.w.start_tls(self.root, server_hostname=self.host)
        self.c = h2.connection.H2Connection(h2.config.H2Configuration(client_side=True))
        self.c.initiate_connection()
        self.sid = self.c.get_next_available_stream_id()
        head = [
            (":method", "POST"),
            (":path", self.path),
            (":scheme", "https"),
            (":authority", self.host),
            ("content-type", "application/connect+proto"),
            ("connect-protocol-version", "1"),
        ]
        self.c.send_headers(self.sid, head)
        self.w.write(self.c.data_to_send())
        return self

    async def __aexit__(self, *_: object) -> None:
        self.w.close()

    async def send(self, message: bytes) -> None:
        self.c.send_data(self.sid, message)
        self.w.write(self.c.data_to_send())
        await self.w.drain()

    async def until(self, size: int) -> bytes:
        """What came back, once it is long enough or the stream ended."""
        import h2.events

        while len(self.got) < size and not self.ended:
            chunk = await asyncio.wait_for(self.r.read(65536), 10)
            if not chunk:
                self.ended = True
                break
            for ev in self.c.receive_data(chunk):
                if isinstance(ev, h2.events.DataReceived):
                    self.got += ev.data
                elif isinstance(ev, (h2.events.StreamReset, h2.events.StreamEnded)):
                    self.ended = True
            self.w.write(self.c.data_to_send())
        out, self.got = self.got, b""
        return out


CURSOR = "/agent.v1.AgentService/Run"


async def test_cursor_answers_before_its_request_ends(pc: Pc, tmp_path: Path) -> None:  # ruff: ignore[redefined-while-unused]
    engine = pc.desk.app.state.desktop.chats.engine
    root = client_ssl(pc.desk.home / "certificate" / "root.crt")
    seen: list[bytes] = []
    async with serve_h2_echo(tmp_path, seen) as port:
        engine.overrides["agentn.cursor.sh"] = ("127.0.0.1", port)
        async with Stream(engine.port, root, "agentn.cursor.sh", CURSOR) as s:
            for text in (ASK, f"And again: {MAIL}"):
                message = wire.envelope(0, field(1, field(3, text)))
                await s.send(message[:9])  # a message cut in two on its way
                await s.send(message[9:])
                assert await s.until(len(message)) == message
                assert MAIL.encode() not in seen[-1] and b"EMAIL_" in seen[-1]
            await pc.desk.put("/rules/all", {"controls": {"input.unread": "enforce"}})
            before = len(seen)
            await s.send(wire.envelope(0, b"\xff\x13\x00garbage\xfe"))
            await s.until(1)
            assert s.ended and len(seen) == before


@pytest.mark.parametrize("mode", ["off", "monitor", "enforce"])
async def test_a_picture_goes_only_with_a_yes(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    asked = _window(pc.desk, monkeypatch, *[{"answer": "send" if mode == "monitor" else "stop"}])
    if mode != "monitor":  # the default
        await pc.desk.put("/rules/all", {"controls": {"input.unread": mode}})
    if mode == "off":  # files have a choice of their own
        await pc.desk.put("/decide/files", {"files": "off"})
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4).decode()
    body = {"message": "What is this?", "fileAttachments": [{"content": png}]}
    url = "https://grok.com/rest/app-chat/conversations/new"
    async with pc.app() as app:
        r = await app.post(url, json=body)
    assert (r.status_code, len(pc.up.seen)) == ((403, 0) if mode == "enforce" else (200, 1))
    assert len([e for e, _ in asked if e == "decide"]) == (mode != "off")
    if mode != "enforce":
        assert json.loads(pc.up.seen[-1].body) == body
    seen = await _activity(pc, lambda x: x["totals"]["requests"] and (mode == "off" or x["recent"]))
    recent = seen["recent"]
    assert ("input.unread" in json.dumps(recent)) == (mode != "off")


async def test_a_new_shape_of_a_known_chat_is_hidden_too(pc: Pc) -> None:  # ruff: ignore[redefined-while-unused]
    path = f"/api/organizations/{fx.ORG}/chat_conversations/{fx.CONV}/completion"
    pc.up.answers[path] = _echo
    async with pc.app() as app:
        r = await app.post("https://claude.ai" + path, json={"input": {"words": ASK}})
    assert MAIL.encode() not in pc.up.seen[-1].body and b"EMAIL_" in pc.up.seen[-1].body
    assert MAIL in r.text


# A company's proxy


@pytest.mark.parametrize(
    ("host", "kind", "expected"),
    [
        ("api2.cursor.sh", "application/grpc", (200, b"")),
        ("api2.cursor.sh", "application/proto", (403, b'"permission_denied"')),
        ("q.us-east-1.amazonaws.com", "application/json", (403, b"AccessDeniedException")),
        ("grok.com", "application/json", (403, b'"permission_error"')),
    ],
)
def test_a_refusal_speaks_the_apps_transport(
    host: str, kind: str, expected: tuple[int, bytes]
) -> None:
    a = Anything().failed(req("POST", host, "/x", b"", content_type=kind), "Not sent.")
    assert a.status == expected[0] and expected[1] in a.body
    if kind == "application/grpc":
        assert a.headers["grpc-status"] == "7" and a.headers["grpc-message"] == "Not%20sent."


def _token(email: str) -> str:
    def part(x: Any) -> str:
        return base64.urlsafe_b64encode(json.dumps(x).encode()).decode().rstrip("=")

    return f"{part({'alg': 'RS256'})}.{part({'upn': email, 'tid': 't-1', 'oid': 'o-1'})}.c2ln"


async def test_a_company_knows_who_uses_microsoft_copilot(env: Env) -> None:
    gate = await _gate(env, ("microsoft",))
    path = "/m365Copilot/Chathub/a@b"
    adapter = gate.proxy.frame_adapter("substrate.office.com", path)
    assert adapter is not None

    def up(email: str) -> Request:
        query = f"access_token={_token(email)}"
        return replace(req("GET", "substrate.office.com", path), query=query)

    said = json.dumps({"text": "hello there"}).encode()
    assert not (await gate.proxy.frame(up(fx.EMAIL), adapter, said)).drop
    assert not adapter.proves(up(fx.EMAIL), b'{}\x1e{"type":6}\x1e')
    assert adapter.proves(up(fx.EMAIL), b'{"type":1,"target":"update"}\x1e')
    await gate.proxy.proved(up(fx.EMAIL), adapter)  # its server answered
    stranger = up("nobody" + "@" + "example.org")
    assert (await gate.proxy.frame(stranger, adapter, said)).drop
    assert [r.person for r in await gate.records()] == ["Ada"]
    await gate.policy({"modes": {"input.secrets": "enforce"}})
    secret = json.dumps({"text": f"the key is {fx.SECRET}"}).encode()
    assert (await gate.proxy.frame(up(fx.EMAIL), adapter, secret)).drop
    # Said once, it is not looked at again; the same text is still there with the next message.
    both = json.dumps({"history": ["hello there"], "text": "and then?"}).encode()
    assert not (await gate.proxy.frame(up(fx.EMAIL), adapter, both)).drop


async def test_a_company_reads_a_stream_message_by_message(env: Env) -> None:
    gate = await _gate(env, ("cursor",), proxy_default_gateway="dev")
    head = req("POST", "agentn.cursor.sh", CURSOR, b"", content_type="application/connect+proto")
    adapter = gate.proxy.adapter("POST", head.host, head.path)
    assert adapter is not None
    refused = await gate.proxy.stream(head, adapter)
    assert isinstance(refused, Answer) and refused.status == 403  # nobody is named
    gate.proxy.settings.unidentified = "record"
    await gate.policy({"modes": {"input.secrets": "enforce"}})
    stream = await gate.proxy.stream(head, adapter)
    assert not isinstance(stream, Answer)
    fine = wire.envelope(0, field(1, "hello"))
    assert stream.feed(fine[:3]) == b"" and stream.feed(fine[3:]) == fine
    bad = wire.envelope(0, field(1, f"key {fx.SECRET}"))
    assert stream.feed(bad + fine) == b"" and stream.stopped
    assert ("input.secrets", "blocked") in [(e.control, e.action) for e in await gate.events()]


async def test_a_signed_request_is_refused_not_changed(env: Env) -> None:
    gate = await _gate(env, ("kiro",), proxy_default_gateway="dev")
    gate.proxy.settings.unidentified = "record"
    await gate.policy({"modes": {"input.secrets": "enforce"}})
    r = req(
        "POST",
        "q.us-east-1.amazonaws.com",
        "/generateAssistantResponse",
        {"content": f"key {fx.SECRET}"},
        content_type="application/json",
        authorization="AWS4-HMAC-SHA256 Credential=x",
    )
    d = await gate.send(r)
    assert isinstance(d.verdict, Answer) and d.verdict.status == 403


def test_an_old_certificate_serves_only_what_it_covers(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts = catalogue.intercepted(["anthropic", "cursor"])
    assert ca.signable(hosts, proxy_ca(tmp_path / "new").cert) == hosts
    monkeypatch.setattr(ca, "permitted", lambda _cert: ["anthropic.com", "claude.ai"])
    old = ca.signable(hosts, proxy_ca(tmp_path / "old").cert)
    assert {h.name for h in old} == {"api.anthropic.com", "claude.ai"}


def test_the_sign_in_and_the_other_apps_of_a_host_are_left_alone() -> None:
    a = Anything()
    assert a.matches("POST", "api2.cursor.sh", "/aiserver.v1.ChatService/StreamChat")
    assert not a.matches("POST", "authentication.cursor.sh", "/x")
    assert not a.matches("POST", "grok.com", "/auth/login")
    assert not a.matches("POST", "substrate.office.com", "/owa/service.svc")
    assert not a.matches("GET", "grok.com", "/rest/app-chat/conversations")


async def test_the_rules_on_models_read_every_message_of_a_stream(env: Env) -> None:
    gate = await _gate(env, ("cursor",))
    found = await gate.proxy._person(fx.EMAIL)
    assert found is not None
    head = req("POST", "agentn.cursor.sh", CURSOR, b"", content_type="application/connect+proto")
    fine, card = field(1, "hello"), field(1, "my mail is " + "bob" + "@" + "example.org")

    async def passes(message: bytes, **rule: Any) -> bool:
        r = await env.client.put(
            f"{GW}/{gate.id}/model-rules", json={"items": [{"name": "r", **rule}]}, headers=OP
        )
        assert r.status_code == 200, r.text
        gw = await env.svc.store.applications.get(gate.id)
        return (
            gate.proxy.messages(head, Who(gw, found[1], identified=True))(wire.envelope(0, message))
            is not None
        )

    personal = {"when": {"data": ["personal"]}, "then": "refuse"}
    assert await passes(fine, **personal) and not await passes(card, **personal)
    unread = {"when": {"data": ["unread"]}, "then": "refuse"}
    assert await passes(fine, **unread) and not await passes(b"\xff\xff\xff", **unread)
    # Nothing can take it to another model here: stopped, unless the rule lets it.
    away = {"when": {"data": ["personal"]}, "then": "send", "to": ["ollama:qwen3:8b"]}
    env.svc.catalog.allow = ["ollama:*"]
    assert not await passes(card, **away)
    assert await passes(card, **away, subscriptions="pass")
    assert "refused" in {e.rule for e in await gate.events() if e.control == model_rules.CONTROL}
