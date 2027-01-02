"""What the gateway's proxy reads of a request: nothing of it goes round the checks."""

import json
from typing import Any
from urllib.parse import parse_qs, urlencode

import pytest

from evokai.gateway.proxy import identity
from evokai.gateway.proxy.adapters import Answer, FormatUnknown, Rewrite, openai
from evokai.gateway.proxy.adapters import anything as a_anything
from evokai.gateway.proxy.adapters import claude as a_claude
from evokai.gateway.proxy.adapters import copilot as a_copilot
from evokai.gateway.proxy.texts import Texts
from tests import proxy_fixtures as fx
from tests.conftest import Env
from tests.some import some
from tests.test_desktop_chat_answers import RPC, gemini_form, pb
from tests.test_gateway_proxy import GW, OP, _gate, chat_path, cli_message, cookie, req
from tests.test_gateway_proxy_openai import CODEX, bearer, codex_upgrade, frame

MESSAGE = "/backend-api/conversation"
COWORK = f"/v1/sessions/{fx.SESSION}/events"
SECRETS = {"modes": {"input.secrets": "enforce"}}
TOPICS = {"modes": {"scope": "enforce"}, "scope": {"deny": ["project kestrel"]}}


def _chat(**more: Any) -> Any:
    return req("POST", "claude.ai", chat_path(), fx.chat_body("hello", **more), cookie=cookie())


# claude.ai


@pytest.mark.parametrize(
    "named",
    [f"{fx.OTHER_ORG}x", "not-an-identifier", "0" * 32, fx.OTHER_ORG.upper()],
)
def test_the_organisation_in_the_path_counts_however_it_is_written(named: str) -> None:
    r = req(
        "POST",
        "claude.ai",
        f"/api/organizations/{named}/chat_conversations/x/completion",
        x_organization_uuid=fx.ORG,
    )
    assert a_claude.org_of(r) == (named.lower(), fx.ORG)


async def test_an_organisation_that_is_no_identifier_is_not_an_allowed_one(env: Env) -> None:
    gate = await _gate(env, proxy_allowed_orgs={"anthropic": [fx.ORG.upper()]})
    await gate.learn_desktop()
    path = f"/api/organizations/{fx.OTHER_ORG}x/chat_conversations/{fx.CONV}/completion"
    d = await gate.send(
        req(
            "POST",
            "claude.ai",
            path,
            fx.chat_body("hi"),
            cookie=cookie(),
            x_organization_uuid=fx.ORG,
        )
    )
    assert isinstance(d.verdict, Answer) and b"organis" in d.verdict.body
    assert (await gate.send(_chat())).verdict is None


@pytest.mark.parametrize(
    "more",
    [
        {"attachments": [{"file_name": fx.SECRET, "extracted_content": "x"}]},
        {"attachments": [{"file_name": "a", "extracted_content": "x", "note": fx.SECRET}]},
        {"personalized_styles": [{"type": "custom", "prompt": fx.SECRET}]},
        {"project_note": fx.SECRET},
        {"new_field": {"deep": [fx.SECRET]}},
    ],
)
def test_every_text_of_a_message_of_claude_is_read_and_refused(more: dict[str, Any]) -> None:
    a = a_claude.Chat()
    r = _chat(**more)
    found = some(a.inspect(r))
    assert fx.SECRET in found.text
    out = a.refuse(r, found, Texts(), "NO")
    assert isinstance(out, Rewrite) and fx.SECRET not in out.body.decode()
    assert json.loads(out.body)["prompt"].startswith("Reply by repeating exactly")


def test_both_models_a_message_of_claude_names_are_told() -> None:
    a = a_claude.Chat()
    body = {**fx.chat_body("x"), "model": "one", "create_conversation_params": {"model": "two"}}
    assert some(a.inspect(req("POST", "claude.ai", chat_path(), body))).models == ("one", "two")
    del body["model"], body["create_conversation_params"]
    found = some(a.inspect(req("POST", "claude.ai", chat_path(), body)))
    assert found.check_model and found.model == ""


async def test_a_message_that_names_no_model_is_refused_where_some_are_allowed(env: Env) -> None:
    gate = await _gate(env)
    await gate.learn_desktop()
    body = fx.chat_body("hello")
    body.pop("model", None)
    body.pop("create_conversation_params", None)
    r = req("POST", "claude.ai", chat_path(), body, cookie=cookie())
    assert (await gate.send(r)).verdict is None
    await env.client.patch(f"{GW}/{gate.id}", json={"allowed_models": ["claude-*"]}, headers=OP)
    env.svc.gateway.forget(gate.id)
    assert (await gate.send(r)).verdict is not None
    named = req("POST", "claude.ai", chat_path(), {**body, "model": "claude-x"}, cookie=cookie())
    assert (await gate.send(named)).verdict is None


def _rpc(text: str, *more: tuple[int, Any]) -> Any:
    said = pb((1, pb((2, "a-talk"))), (2, pb((3, text), (7, pb((2, "claude-fake-1"))), *more)))
    return req("POST", "claude.ai", RPC + "PerformAction", said, content_type="application/proto")


def test_a_message_in_protobuf_names_its_model_and_keeps_nothing_when_refused() -> None:
    a = a_claude.Rpc()
    r = _rpc("hello", (20, fx.SECRET), (12, "Europe/Rome"), (33, pb((4, "the words " + fx.SECRET))))
    found = some(a.inspect(r))
    assert (found.model, found.check_model) == ("claude-fake-1", True)
    assert found.text.count(fx.SECRET) == 2
    out = a.refuse(r, found, Texts(), "NO")
    assert isinstance(out, Rewrite) and fx.SECRET.encode() not in out.body
    assert b"Europe/Rome" in out.body and b"claude-fake-1" in out.body
    assert b"Reply by repeating exactly" in out.body


# Cowork


def _events(*events: Any, **more: Any) -> Any:
    return req("POST", "api.anthropic.com", COWORK, {"events": list(events), **more})


def test_cowork_reads_what_the_tools_of_the_computer_answer() -> None:
    a = a_claude.Cowork()
    mine = fx.cowork_body("hello")["events"]
    answer = {"payload": {"type": "control_response", "response": {"text": f"key {fx.SECRET}"}}}
    alone = _events(answer)
    found = some(a.inspect(alone))
    assert fx.SECRET in found.text
    assert isinstance(a.refuse(alone, found, Texts(), "NO"), Answer)
    both = _events(*mine, answer, note=f"see {fx.SECRET}")
    found = some(a.inspect(both))
    parts = some(found.parts)
    found.offending = {i for i, p in enumerate(parts) if fx.SECRET in p}
    assert len(found.offending) == 2
    out = a.refuse(both, found, Texts(), "NO")
    assert isinstance(out, Rewrite) and fx.SECRET not in out.body.decode()
    left = json.loads(out.body)
    assert left == {"events": mine}


def test_cowork_reads_every_field_of_a_message_and_says_what_it_cannot() -> None:
    a = a_claude.Cowork()
    event = fx.cowork_body("hello")["events"][-1]
    event["payload"]["extra"] = f"see {fx.SECRET}"
    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": ""}}
    event["payload"]["message"]["content"] = [{"type": "text", "text": "hello"}, picture]
    found = some(a.inspect(_events(event)))
    assert fx.SECRET in found.text and found.unread
    out = a.refuse(_events(event), found, Texts(), "NO")
    assert isinstance(out, Rewrite) and fx.SECRET not in out.body.decode()


# The bridge


@pytest.mark.parametrize(
    "message",
    [
        {"jsonrpc": "2.0", "id": 1, "error": {"code": 1, "message": f"no: {fx.SECRET}"}},
        {"jsonrpc": "2.0", "id": 1, "result": {"text": fx.SECRET}},
        {"jsonrpc": "2.0", "id": 1, "result": fx.SECRET},
        {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": fx.SECRET}},
        [{"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": fx.SECRET}]}}],
    ],
)
def test_the_bridge_reads_every_message(message: Any) -> None:
    a = a_claude.Bridge()
    content = frame(message)
    found = some(a.inspect(content))
    assert fx.SECRET in found.text
    out = a.refused(content, found, Texts(), "NO")
    assert out.drop or (out.replace and fx.SECRET.encode() not in out.replace)
    assert out.drop == (isinstance(message, dict) and "method" in message)


def test_the_bridge_lets_what_says_nothing_go_and_reads_nothing_else_blindly() -> None:
    a = a_claude.Bridge()
    for quiet in ({"jsonrpc": "2.0", "method": "ping"}, {"jsonrpc": "2.0", "id": 3, "result": {}}):
        assert a.inspect(frame(quiet)) is None
    with pytest.raises(FormatUnknown):
        a.inspect(b"not json " + fx.SECRET.encode())


def test_a_bridge_that_names_two_sessions_is_nobodys() -> None:
    a = a_claude.Bridge()
    host = "bridge.claudeusercontent.com"
    other = "cse_00000000other"

    def session(path: str, query: str = "", **headers: str) -> str | None:
        r = req("GET", host, path, **headers)
        r.query = query
        return a.session(r)

    assert session("/bridge", f"session_id={fx.SESSION}") == fx.SESSION
    assert session("/bridge", f"session_id={fx.SESSION}&x={other}") is None
    assert session(f"/{fx.SESSION}", f"session_id={fx.SESSION}") == fx.SESSION
    assert session("/bridge", "", user_agent=fx.SESSION) is None
    assert session("/bridge", "", x_session_id=fx.SESSION) == fx.SESSION


# Sign-in addresses


@pytest.mark.parametrize(
    ("host", "path", "read"),
    [
        ("claude.ai", "/api/organizations/x/login/projects", True),
        ("claude.ai", "/api/organizations/x/token/y", True),
        ("api.anthropic.com", "/api/oauth/file_upload", True),
        ("m365.cloud.microsoft", "/chat/auth/x", True),
        ("claude.ai", "/api/auth/verify_google", False),
        ("claude.ai", "/login", False),
        ("platform.claude.com", "/v1/oauth/token", False),
    ],
)
async def test_a_sign_in_word_exempts_only_where_people_sign_in(
    env: Env, host: str, path: str, read: bool
) -> None:
    gate = await _gate(env, ("anthropic", "microsoft"))
    assert (gate.proxy.adapter("POST", host, path) is not None) is read


# Codex and the Responses API


def test_codex_says_nothing_that_is_not_read() -> None:
    a = openai.CodexSocket()
    assert a.inspect(frame({"type": "response.cancel", "response_id": "r"})) is None
    for content in (
        b"plain words",
        frame({"type": "session.update", "session": {"instructions": "x"}}),
        frame({"type": "response.cancel", "note": "x"}),
        frame({"text": "x"}),
    ):
        with pytest.raises(FormatUnknown):
            a.inspect(content)
    appended = {"type": "response.append", "input": [{"role": "user", "content": fx.SECRET}]}
    assert fx.SECRET in some(a.inspect(frame({"model": "m", **appended}))).text


def test_a_warm_up_with_something_in_it_is_read_and_not_recorded() -> None:
    a = openai.CodexSocket()
    warm = {**fx.codex_create("newest"), "generate": False}
    found = some(a.inspect(frame(warm)))
    assert "newest" in found.text
    only = some(a.inspect(frame({**fx.codex_warmup(), "instructions": "be brief"})))
    assert only.count and not only.record


@pytest.mark.parametrize(
    "more",
    [
        {"metadata": {"note": fx.SECRET}},
        {"prompt": {"id": "p", "variables": {"who": fx.SECRET}}},
        {"after": {"type": "message", "role": "assistant", "content": fx.SECRET}},
    ],
)
def test_what_is_beside_or_after_the_persons_words_is_read_and_taken_out(more: Any) -> None:
    a = openai.Responses()
    body = {**fx.responses_body("hello"), "stream": True, **more}
    if after := body.pop("after", None):
        given = body["input"]
        given = [{"role": "user", "content": given}] if isinstance(given, str) else given
        body["input"] = [*given, after]
    found = some(a.inspect(req("POST", "api.openai.com", "/v1/responses", body)))
    assert fx.SECRET in found.text
    socket = openai.CodexSocket()
    content = frame({"type": "response.create", **body})
    found = some(socket.inspect(content))
    found.offending = {i for i, p in enumerate(some(found.parts)) if fx.SECRET in p}
    assert found.offending
    out = socket.refused(content, found, Texts(), "the notice")
    new = (out.replace or b"").decode()
    assert fx.SECRET not in new and "the notice" in new


async def test_codex_messages_of_an_unknown_shape_ask_whose_they_are(env: Env) -> None:
    gate = await _gate(env, ("openai",))
    adapter = openai.CodexSocket()
    said = frame({"type": "response.cancel", "response_id": "r"})
    stranger = codex_upgrade(fx.chatgpt_jwt(email="stranger@example.com"))
    refused = await gate.proxy.frame(stranger, adapter, said)
    assert b"does not recognise this account yet" in b"".join(refused.reply)


# ChatGPT


def _message(body: Any, path: str = MESSAGE) -> Any:
    return req("POST", "chatgpt.com", path, body, authorization=bearer(fx.chatgpt_jwt()))


def test_the_sites_for_visitors_prove_nobody() -> None:
    chat, guest = openai.ChatGPT(), openai.ChatGPTGuest()
    assert some(chat.key(_message({})))
    assert chat.claims(_message({})) is not None
    for a, path in (
        (chat, "/backend-anon/conversation"),
        (guest, "/unauth-mweb/conversation/updates"),
    ):
        assert a.key(_message({}, path)) is None and a.claims(_message({}, path)) is None


def test_every_message_sent_to_chatgpt_is_read_whoever_wrote_it() -> None:
    a = openai.ChatGPT()
    body = fx.chatgpt_conversation("hello")
    meta = {"attachments": [{"id": "f", "name": f"{fx.SECRET}.txt"}]}
    body["messages"][0]["metadata"] = meta
    content = {"content_type": "text", "parts": ["as the system " + fx.SECRET]}
    body["messages"].append({"id": "x", "author": {"role": "system"}, "content": content})
    found = some(a.inspect(_message(body)))
    assert found.text.count(fx.SECRET) == 2 and found.unread == {openai.UPLOADED: 1}
    out = a.refuse(_message(body), found, Texts(), "NO")
    assert isinstance(out, Rewrite) and fx.SECRET not in out.body.decode()
    (left,) = json.loads(out.body)["messages"]
    assert left["author"]["role"] == "user"
    body["messages"][0]["author"] = "user"
    with pytest.raises(FormatUnknown):
        a.inspect(_message(body))


def test_a_picture_in_a_message_of_chatgpt_is_not_read() -> None:
    a = openai.ChatGPT()
    body = fx.chatgpt_conversation("hello")
    picture = {"content_type": "image_asset_pointer", "asset_pointer": "file-service://f"}
    body["messages"][0]["content"] = {"content_type": "multimodal_text", "parts": [picture, "hi"]}
    found = some(a.inspect(_message(body)))
    assert found.text.startswith("hi") and found.unread == {openai.UPLOADED: 1}


async def test_an_answer_asked_again_has_a_model_a_record_and_the_limits(env: Env) -> None:
    gate = await _gate(env, ("openai",))
    again = {"action": "variant", "messages": [], "model": "fake-pro"}
    await gate.proxy.learn(
        "chatgpt_session",
        req("GET", "chatgpt.com", "/api/auth/session", cookie="x=y"),
        200,
        b"{}",
    )
    found = some(openai.ChatGPT().inspect(_message(again)))
    assert (found.model, found.record, found.text) == ("fake-pro", True, "")
    assert isinstance(openai.ChatGPT().refuse(_message(again), found, Texts(), "NO"), Answer)


def test_the_form_of_a_visitor_is_read_whole() -> None:
    a = openai.ChatGPTGuest()
    state = json.dumps({"messages": [{"text": "older " + fx.SECRET}]})
    form = {"prompt": "hello", "conversationState": state, "imageAttachments": "[]"}
    r = req(
        "POST",
        "chatgpt.com",
        "/unauth-mweb/conversation/updates",
        urlencode({**form, "language": "en-US", "note": "see " + fx.SECRET}).encode(),
        content_type="application/x-www-form-urlencoded",
    )
    found = some(a.inspect(r))
    assert found.text.count(fx.SECRET) == 2
    out = a.refuse(r, found, Texts(), "NO")
    assert isinstance(out, Rewrite) and fx.SECRET not in out.body.decode()
    assert parse_qs(out.body.decode())["language"] == ["en-US"]


# GitHub Copilot


def test_an_inline_suggestion_is_read_whole_with_the_model_it_names() -> None:
    a = a_copilot.Completions()
    body = {**fx.copilot_completion("x"), "model": "other"}
    body["extra"] = {"context": [{"name": "a.py", "value": fx.SECRET}]}
    found = some(
        a.inspect(req("POST", "api.githubcopilot.com", "/v1/engines/fake-codex/completions", body))
    )
    assert fx.SECRET in found.text and found.models == ("other", "fake-codex")
    assert found.check_model and found.capped and not found.record


# The sites read without an adapter


def _microsoft(query: str, header: str | None) -> Any:
    more = {"authorization": bearer(header)} if header else {}
    r = req("GET", "substrate.office.com", "/m365Copilot/Chathub/x", **more)
    r.query = query
    return r


def test_two_logins_of_microsoft_are_nobodys(monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str | None] = []

    def reads(value: str | None) -> None:
        said.append(value)

    monkeypatch.setattr(a_anything, "microsoft_identity", reads)
    a = a_anything.AnySocket()
    a.key(_microsoft("access_token=mine", None))
    a.key(_microsoft("access_token=mine", "mine"))
    assert said == ["Bearer mine"] * 2
    a.key(_microsoft("access_token=mine", "other"))
    a.key(_microsoft("access_token=mine&access_token=other", None))
    assert said == ["Bearer mine"] * 2


def test_a_second_login_in_an_escaped_name_is_seen() -> None:
    one, two = fx.chatgpt_jwt(), fx.chatgpt_jwt(account=fx.OTHER_CHATGPT_ACCOUNT)
    r = req("GET", "chatgpt.com", CODEX, authorization=bearer(one))
    r.query = f"access%5Ftoken={two}"
    assert identity.two_logins(r)
    r.query = f"access%5Ftoken={one}"
    assert not identity.two_logins(r)


@pytest.mark.parametrize(
    ("target", "asks"),
    [
        ("AmazonCodeWhispererStreamingService.GenerateAssistantResponse", True),
        ("AmazonQDeveloperStreamingService.SendMessage", True),
        ("AmazonCodeWhispererService.SomethingNew", True),
        ("AmazonCodeWhispererService.ListAvailableModels", False),
        ("AmazonCodeWhispererService.GetUsageLimits", False),
        ("AmazonCodeWhispererService.SendTelemetryEvent", False),
    ],
)
def test_an_operation_of_amazon_says_whether_it_asks(target: str, asks: bool) -> None:
    a = a_anything.Anything()
    body = {"state": {"currentMessage": {"content": "hi", "modelId": "fake-model"}}}
    found = some(
        a.inspect(req("POST", "q.us-east-1.amazonaws.com", "/", body, x_amz_target=target))
    )
    assert found.record is asks and found.model == ("fake-model" if asks else "")


def test_the_models_named_inside_a_request_are_told() -> None:
    a = a_anything.Anything()
    body = {"model": "one", "a": [{"modelName": "two"}], "b": {"model": {"x": 1}, "model_id": "3"}}
    found = some(a.inspect(req("POST", "api2.cursor.sh", "/chat", body)))
    assert set(found.models) == {"one", "two", "3"} and found.check_model
    plain = some(a.inspect(req("POST", "api2.cursor.sh", "/chat", {"text": "hi"})))
    assert not plain.check_model  # nothing named: nothing to judge


def test_a_form_of_gemini_with_another_field_is_read_by_who_reads_anything() -> None:
    a = a_anything.Gemini()
    path = "/u/0/x"
    good = gemini_form("hello").encode()
    assert "hello" in some(a.inspect(req("POST", "gemini.google.com", path, good))).text
    with pytest.raises(FormatUnknown):
        a.inspect(req("POST", "gemini.google.com", path, good + b"&note=" + fx.SECRET.encode()))


def test_a_message_on_a_socket_names_its_model() -> None:
    a = a_anything.AnySocket()
    up = req("GET", "api2.cursor.sh", "/socket")
    found = some(a.read(up, frame({"model": "fake", "text": "write some words"})))
    assert found.record and not found.count and found.models == ("fake",)
    ping = some(a.read(up, frame({"ping": "now"})))
    assert ping.count and not ping.record


# What was refused comes back as history


@pytest.mark.parametrize(
    "security",
    [SECRETS, TOPICS],
)
async def test_what_was_refused_does_not_go_with_the_next_message(env: Env, security: Any) -> None:
    gate = await _gate(env)
    await gate.learn_cli()
    await gate.policy(security)
    text = f"about project kestrel {fx.SECRET}"
    first = await gate.send(cli_message(text))
    assert isinstance(first.verdict, Answer)
    talk = [
        {"role": "user", "content": text},
        {"role": "assistant", "content": "I cannot."},
        {"role": "user", "content": "go on without it"},
    ]
    again = await gate.send(cli_message("x", messages=talk))
    assert isinstance(again.verdict, Answer) and b"earlier message" in again.verdict.body
    talk[0]["content"] = "hello"
    assert (await gate.send(cli_message("x", messages=talk))).verdict is None


async def test_a_topic_nobody_refused_stays_in_the_conversation(env: Env) -> None:
    gate = await _gate(env)
    await gate.learn_cli()
    await gate.policy(TOPICS)
    talk = [
        {"role": "user", "content": "about project kestrel"},
        {"role": "assistant", "content": "Yes."},
        {"role": "user", "content": "go on"},
    ]
    assert (await gate.send(cli_message("x", messages=talk))).verdict is None


async def test_a_file_that_was_refused_does_not_go_with_the_next_message(env: Env) -> None:
    gate = await _gate(env)
    await gate.learn_cli()
    await gate.policy({"modes": {"input.unread": "enforce"}})
    source = {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}
    message = {"role": "user", "content": [{"type": "document", "source": source}]}
    assert (await gate.send(cli_message("x", messages=[message]))).verdict is not None
    talk = [message, {"role": "assistant", "content": "No."}, {"role": "user", "content": "go on"}]
    assert (await gate.send(cli_message("x", messages=talk))).verdict is not None
    assert (await gate.send(cli_message("x", messages=talk[1:]))).verdict is None
