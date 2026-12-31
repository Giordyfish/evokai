"""A message that did not go is not sent, nor asked about, with the next ones: every tool."""

# ruff: file-ignore[redefined-while-unused]

from __future__ import annotations

import copy
import json
import re
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from evokai.desktop import ask
from evokai.gateway import typed, unsent
from tests.test_ask_before_hiding import EMAIL, OTHER, hiding, marks, questions
from tests.test_desktop_service import Desk, _topic, _window, desk  # ruff: ignore[unused-import] (a fixture)

NOTE = "<system-reminder>the date is today</system-reminder>"
PNG = "iVBORw0KGgo="
HIDDEN = re.compile(r"\[EMAIL_[0-9a-f]{8}\]")
CODEX_TURN = {"thread_source": "user", "agent_name": "/root", "thread_id": "t1"}

Turn = tuple[str, str]
"""``user`` or ``model``, and what was said."""


def _anthropic(turns: list[Turn]) -> dict[str, Any]:
    names = {"user": "user", "model": "assistant"}
    rows = [{"role": names[w], "content": [{"type": "text", "text": t}]} for w, t in turns]
    tools = [{"name": "Bash", "input_schema": {"type": "object"}}]
    return {"model": "claude-sonnet-4-5", "max_tokens": 9, "messages": rows, "tools": tools}


def _responses(turns: list[Turn]) -> dict[str, Any]:
    names = {"user": ("user", "input_text"), "model": ("assistant", "output_text")}
    rows = [
        {"type": "message", "role": names[w][0], "content": [{"type": names[w][1], "text": t}]}
        for w, t in turns
    ]
    said = {"x-codex-turn-metadata": json.dumps(CODEX_TURN)}
    tools = [{"type": "function", "name": "shell", "parameters": {}}]
    return {"model": "gpt-5", "input": rows, "tools": tools, "client_metadata": said}


def _completions(turns: list[Turn]) -> dict[str, Any]:
    names = {"user": "user", "model": "assistant"}
    rows = [{"role": names[w], "content": t} for w, t in turns]
    tools = [{"type": "function", "function": {"name": "bash", "parameters": {}}}]
    return {"model": "devstral", "messages": rows, "tools": tools}


def _gemini(turns: list[Turn]) -> dict[str, Any]:
    rows = [{"role": w, "parts": [{"text": t}]} for w, t in turns]
    return {"contents": rows, "tools": [{"functionDeclarations": [{"name": "shell"}]}]}


TOOLS: dict[str, tuple[str, Callable[[list[Turn]], dict[str, Any]]]] = {
    "claude_code": ("anthropic/v1/messages", _anthropic),
    "codex": ("openai/v1/responses", _responses),
    "opencode": ("mistral/v1/chat/completions", _completions),
    "vibe": ("mistral/v1/chat/completions", _completions),
    "gemini_cli": ("google/v1beta/models/gemini-3-pro:generateContent", _gemini),
}


def test_every_tool_that_repeats_its_conversation_is_here() -> None:
    assert set(TOOLS) == set(typed.AGENTS)


async def _send(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, tool: str, turns: list[Turn]
) -> tuple[int, str]:
    """What the tool sends when its person writes the last of ``turns``.

    Returns:
        The answer's status, and what the provider received.
    """
    gone: list[bytes] = []

    def provider(request: httpx.Request) -> httpx.Response:
        gone.append(request.content)

        async def body() -> AsyncIterator[bytes]:  # ruff: ignore[unused-async]
            yield b"{}"

        return httpx.Response(200, headers={"content-type": "application/json"}, content=body())

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    monkeypatch.setattr(desk.app.state.services.gateway, "client", client)
    env = json.loads(desk.claude.read_text())["env"]
    written = dict(line.split(": ", 1) for line in env["ANTHROPIC_CUSTOM_HEADERS"].splitlines())
    path, body = TOOLS[tool]
    if tool == "claude_code":
        await marks(desk, turns[-1][1], shown=True)
    r = await desk.client.post(
        env["ANTHROPIC_BASE_URL"].removesuffix("anthropic") + path,
        headers={
            **written,
            "x-evokai-tool": tool,
            "x-api-key": "sk-own",
            "x-goog-api-key": "own",
            "authorization": "Bearer sk-own",
        },
        json=body(turns),
    )
    return r.status_code, gone[-1].decode() if gone else ""


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_stopped_message_does_not_come_back(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    await _topic(desk)
    monkeypatch.setattr(ask, "ASIDE_SECONDS", 0)  # each message is written much later
    said = _window(desk, monkeypatch, {"answer": "stop"}, {"answer": "stop"}, {"answer": "send"})
    first, second = ("user", "about project falcon"), ("user", "more on project falcon")
    third, answer = ("user", "what time is it"), ("model", "noon")
    status, gone = await _send(desk, monkeypatch, tool, [first])
    assert status >= 400 and not gone
    status, gone = await _send(desk, monkeypatch, tool, [first, second])
    assert status >= 400 and not gone and len(questions(said)) == 2
    # A message with nothing to ask goes alone, and so do all the next ones.
    status, gone = await _send(desk, monkeypatch, tool, [first, second, third])
    assert status == 200 and "what time" in gone and "falcon" not in gone
    talk = [first, second, third, answer, ("user", "thanks")]
    status, gone = await _send(desk, monkeypatch, tool, talk)
    assert status == 200 and "noon" in gone and "thanks" in gone and "falcon" not in gone
    assert len(questions(said)) == 2
    # Written again it is asked about again, once: sent now, it is part of the conversation.
    talk += [answer, first]
    status, gone = await _send(desk, monkeypatch, tool, talk)
    assert status == 200 and "falcon" in gone and len(questions(said)) == 3


@pytest.mark.parametrize("tool", ["claude_code", "codex"])
async def test_a_cancelled_message_does_not_come_back(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "stop"}, {"answer": "hide"})
    first, second = ("user", f"write to {EMAIL}"), ("user", f"write to {OTHER}")
    status, gone = await _send(desk, monkeypatch, tool, [first])
    assert status >= 400 and not gone
    status, gone = await _send(desk, monkeypatch, tool, [first, second])
    assert status == 200 and len(set(HIDDEN.findall(gone))) == 1 and OTHER not in gone
    assert [[i["text"] for i in q["items"]] for q in questions(said)] == [[EMAIL], [OTHER]]
    # Started again, Evokai still knows, and what it keeps has no words.
    svc = desk.app.state.services
    held = [
        await svc.store.console_settings.get(k)
        for k in [f"gateway.unsent:{await desk.app.state.desktop._key_id()}"]
    ]
    assert held[0] and EMAIL not in json.dumps(held)


@pytest.mark.parametrize(
    "note",
    [
        f"# AGENTS.md instructions for /w\n<INSTRUCTIONS>the owner is {OTHER}</INSTRUCTIONS>",
        f"<environment_context>signed in as {OTHER}</environment_context>",
    ],
)
async def test_codex_asks_about_its_notes_at_the_start_of_a_conversation(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, note: str
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "send"}, {"answer": "stop"})
    talk = [("user", note), ("user", "hello")]
    status, gone = await _send(desk, monkeypatch, "codex", talk)
    assert status == 200 and OTHER in gone
    [asked] = questions(said)
    assert [(i["text"], i["added"]) for i in asked["items"]] == [(OTHER, True)]
    talk += [("model", "hi"), ("user", "thanks")]
    status, gone = await _send(desk, monkeypatch, "codex", talk)
    assert status == 200 and OTHER in gone and len(questions(said)) == 1


async def test_one_that_was_sent_stays(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """The provider did not answer it: the next one is cancelled, not both."""
    await hiding(desk)
    _window(desk, monkeypatch, {"answer": "hide"}, {"answer": "stop"})
    first, second = ("user", f"write to {EMAIL}"), ("user", f"write to {OTHER}")
    await _send(desk, monkeypatch, "codex", [first])
    await _send(desk, monkeypatch, "codex", [first, second])
    _, gone = await _send(desk, monkeypatch, "codex", [first, second, ("user", "go on")])
    assert len(set(HIDDEN.findall(gone))) == 1 and "go on" in gone


async def test_another_conversation_keeps_its_own(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _topic(desk)
    monkeypatch.setattr(ask, "ASIDE_SECONDS", 0)
    _window(desk, monkeypatch, {"answer": "send"}, {"answer": "stop"})
    falcon, answer = ("user", "about project falcon"), ("model", "it flies")
    await _send(desk, monkeypatch, "vibe", [("user", "hello"), answer, falcon])
    await _send(desk, monkeypatch, "vibe", [("user", "good morning"), answer, falcon])
    talk = [("user", "hello"), answer, falcon, answer, ("user", "thanks")]
    _, gone = await _send(desk, monkeypatch, "vibe", talk)
    assert "project falcon" in gone


class _Shared(dict[str, Any]):
    async def get(self, key: str) -> Any:  # type: ignore[override]
        return dict.get(self, key)

    async def set(self, key: str, value: Any, seconds: int) -> None:
        del seconds
        self[key] = value

    async def put(self, key: str, value: Any, by: str) -> None:
        del by
        self[key] = value


async def _out(body: dict[str, Any], how: str, *said: tuple[str, ...], single: bool = False) -> Any:
    """A request without the messages of these words, which did not go."""
    guard = SimpleNamespace(keyed=lambda *x: "|".join(x[1:]).ljust(32, "."))
    store = SimpleNamespace(console_settings=_Shared())
    mine = unsent.Unsent(SimpleNamespace(guard=guard, shared=_Shared(), store=store))
    mine._name = lambda _key, talk, *words: "|".join((talk, *words))  # type: ignore[method-assign]
    for words in said:
        await mine.ended("k", unsent.Turn(last="|".join(("t", *words))), went=False)
    before, body = body, copy.deepcopy(body)
    turn = await mine.out_of("k", "t", body, how, single=single)
    assert turn.changed == (before != body)
    return next(body[k] for k in ("messages", "contents", "input") if k in body)


def _t(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _user(*blocks: Any) -> dict[str, Any]:
    return {"role": "user", "content": list(blocks)}


OK = {"role": "assistant", "content": "ok"}


async def test_what_goes_with_a_message_goes_with_it() -> None:
    """Claude Code puts the messages nobody answered in one, with their pictures and its notes."""
    a, b = {"type": "image", "source": {"data": "a"}}, {"type": "image", "source": {"data": "b"}}
    result = {"type": "tool_result", "tool_use_id": "t", "content": "done"}

    async def left(*blocks: Any) -> list[Any]:
        [row] = await _out({"messages": [_user(*blocks)]}, "anthropic", ("no",), single=True)
        return row["content"]

    assert await left(_t(NOTE), _t("no"), a, _t("yes"), b) == [_t(NOTE), _t("yes"), b]
    assert await left(a, _t("no"), b, _t("yes")) == [b, _t("yes")]
    assert await left(result, _t("no"), _t("yes")) == [result, _t("yes")]
    # Its notes stay when nothing else does.
    rows = [_user(_t(NOTE), _t("no"), a), _user(_t("yes"))]
    left_ = await _out({"messages": rows}, "anthropic", ("no",), single=True)
    assert left_ == [_user(_t(NOTE)), _user(_t("yes"))]


async def test_the_file_claude_code_read_for_a_cancelled_message_goes_too() -> None:
    read = "<system-reminder>\nCalled the Read tool with the following input: {}</system-reminder>"
    plan = "<system-reminder>\nResult of calling the Read tool:\nthe plan</system-reminder>"
    files, said = [_t(read), _t(plan)], ((read,), (plan,), ("read @plan.md",))
    row = _user(_t(NOTE), *files, _t("read @plan.md"), _t("hello"))
    [left] = await _out({"messages": [row]}, "anthropic", *said, single=True)
    assert left["content"] == [_t(NOTE), _t("hello")]
    # It may be there for the message being sent, which names a file.
    row = _user(*files, _t("read @plan.md"), _t("and now @plan.md?"))
    [left] = await _out({"messages": [row]}, "anthropic", *said, single=True)
    assert left["content"] == [*files, _t("and now @plan.md?")]


async def test_a_picture_of_codex_goes_with_its_message() -> None:
    def item(*texts: str) -> dict[str, Any]:
        said = [{"type": "input_text", "text": t} for t in texts]
        picture = {"type": "input_image", "image_url": f"data:image/png;base64,{PNG}"}
        return {"type": "message", "role": "user", "content": [said[0], picture, *said[1:]]}

    no = item('<image name="[Image #1]">', "</image>", "no")
    yes = item('<image name="[Image #1]">', "</image>", "yes")
    assert await _out({"input": [no, yes]}, "responses", ("no",)) == [yes]


@pytest.mark.parametrize("how", ["anthropic", "completions"])
async def test_a_message_that_was_answered_stays(how: str) -> None:
    """The same words were cancelled later: only that copy goes."""
    no, yes = {"role": "user", "content": "no"}, {"role": "user", "content": "yes"}
    assert await _out({"messages": [no]}, how, ("no",)) == [no]
    assert await _out({"messages": [no, no]}, how, ("no",)) == [no]
    assert await _out({"messages": [no, OK, yes]}, how, ("no",)) == [no, OK, yes]
    assert await _out({"messages": [no, OK, no, yes]}, how, ("no",)) == [no, OK, yes]
    assert await _out({"messages": [no, no, OK, yes]}, how, ("no",)) == [no, OK, yes]


async def test_only_whole_messages_go() -> None:
    """Gemini CLI sends a file in the message that names it, and the messages in one."""
    file = ["--- Content from referenced files ---", "row one", "--- End of content ---"]

    def parts(*texts: str) -> dict[str, Any]:
        return {"role": "user", "parts": [{"text": t} for t in texts]}

    context = "<session_context>\nThe folder is /w\n</session_context>"
    no, now = ("sum @a.csv", *file), ("translate @a.csv", *file)
    for rows in ([parts(context), parts(*now)], [parts(context, *now)]):
        assert await _out({"contents": rows}, "gemini", no) == rows
    left = await _out({"contents": [parts(context, *no, *now)]}, "gemini", no)
    assert left == [parts(context, *now)]
    left = await _out({"contents": [parts(*no, "hello")]}, "gemini", no)
    assert left == [parts("hello")]
    # A row of its own that only shares a part.
    blocks = [_user(_t("pasted"), _t("one")), _user(_t("pasted"), _t("two"))]
    left = await _out({"messages": blocks}, "completions", ("pasted",), ("pasted", "one"))
    assert left == [blocks[1]]


@pytest.mark.parametrize("block", [{"type": ["x"]}, {"type": {}, "text": 3}, 7, None, []])
@pytest.mark.parametrize("how", unsent.FORMATS)
async def test_an_odd_part_stops_nothing(how: str, block: Any) -> None:
    rows = [{"role": "user", "content": [block, _t("no")]}, _user(_t("yes")), 3]
    for key in ("messages", "input"):
        await _out({key: rows}, how, ("no",))
    await _out({"contents": [{"role": "user", "parts": [block]}, None]}, how, ("no",))


async def test_a_message_sent_before_a_restart_stays(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    _window(desk, monkeypatch, {"answer": "hide"}, {"answer": "stop"})
    first, second = ("user", f"write to {EMAIL}"), ("user", f"write to {OTHER}")
    await _send(desk, monkeypatch, "codex", [first])
    gateway = desk.app.state.services.gateway
    gateway.unsent = unsent.Unsent(desk.app.state.services)
    gateway.typed = typed.Typed()
    await _send(desk, monkeypatch, "codex", [first, second])
    _, gone = await _send(desk, monkeypatch, "codex", [first, second, ("user", "go on")])
    assert len(set(HIDDEN.findall(gone))) == 1 and "go on" in gone


def test_a_conversation_is_told_by_what_the_person_wrote() -> None:
    def talk(*texts: str) -> str:
        rows = [{"role": "user", "content": [_t(t) for t in texts]}]
        return typed.conversation({"messages": rows})

    context = "<session_context>\nThe folder is /w\n</session_context>"
    assert talk(context, "one") != talk(context, "two")
    assert talk("one", NOTE) == talk("one") == talk(NOTE, "one")
