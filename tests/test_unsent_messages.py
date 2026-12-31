"""A message that did not go is not sent, nor asked about, with the next ones: every tool."""

# ruff: file-ignore[redefined-while-unused]

from __future__ import annotations

import copy
import json
import re
from collections.abc import AsyncIterator, Callable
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


def _out(body: dict[str, Any], *words: str) -> dict[str, Any]:
    body = copy.deepcopy(body)
    assert unsent.take_out(body, lambda text: text in words) is True
    return body


def _t(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def test_what_goes_with_a_message_goes_with_it() -> None:
    """Claude Code puts the messages nobody answered in one, with their pictures and its notes."""
    a, b = {"type": "image", "source": {"data": "a"}}, {"type": "image", "source": {"data": "b"}}
    result = {"type": "tool_result", "tool_use_id": "t", "content": "done"}

    def left(*blocks: Any) -> list[Any]:
        body = _out({"messages": [{"role": "user", "content": list(blocks)}]}, "no")
        return body["messages"][0]["content"]

    assert left(_t(NOTE), _t("no"), a, _t("yes"), b) == [_t(NOTE), _t("yes"), b]
    assert left(a, _t("no"), b, _t("yes")) == [b, _t("yes")]
    assert left(result, _t("no"), _t("yes")) == [result, _t("yes")]
    # Its notes stay when nothing else does.
    rows = [
        {"role": "user", "content": [_t(NOTE), _t("no"), a]},
        {"role": "user", "content": "yes"},
    ]
    assert _out({"messages": rows}, "no")["messages"] == [
        {"role": "user", "content": [_t(NOTE)]},
        {"role": "user", "content": "yes"},
    ]


def test_a_picture_of_codex_goes_with_its_message() -> None:
    def item(*texts: str) -> dict[str, Any]:
        said = [{"type": "input_text", "text": t} for t in texts]
        picture = {"type": "input_image", "image_url": f"data:image/png;base64,{PNG}"}
        return {"type": "message", "role": "user", "content": [said[0], picture, *said[1:]]}

    no = item('<image name="[Image #1]">', "</image>", "no")
    yes = item('<image name="[Image #1]">', "</image>", "yes")
    assert _out({"input": [no, yes]}, "no")["input"] == [yes]


def test_the_message_being_sent_stays() -> None:
    rows = [{"role": "user", "content": "no"}]
    assert unsent.take_out({"messages": rows}, lambda _: True) is False and rows
    again = _out({"messages": [*rows, {"role": "user", "content": "no"}]}, "no")
    assert again["messages"] == rows
    # A tool's step comes after it: it is not the one being sent any more.
    step = [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "yes"}]
    assert _out({"messages": [*rows, *step]}, "no")["messages"] == step
