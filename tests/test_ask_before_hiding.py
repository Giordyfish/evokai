"""The person is asked before their message goes with something hidden, or in a blocked tool."""

# ruff: file-ignore[redefined-while-unused]

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest

from evokai.desktop import ask, profile, service
from evokai.gateway import force, typed
from evokai.gateway.force import Question
from tests.test_desktop_service import KEY, Desk, _window, desk  # ruff: ignore[unused-import] (a fixture)

EMAIL = "ada" + "@" + "acme-widgets.com"
OTHER = "bob" + "@" + "acme-widgets.com"
TOOLS = [{"name": "Bash", "description": "Run", "input_schema": {"type": "object"}}]


def user(text: str) -> dict[str, Any]:
    return {"role": "user", "content": [{"type": "text", "text": text}]}


async def send(desk: Desk, *messages: dict[str, Any], path: str = "", **more: Any) -> Any:
    env = json.loads(desk.claude.read_text())["env"]
    written = dict(line.split(": ", 1) for line in env["ANTHROPIC_CUSTOM_HEADERS"].splitlines())
    body = {"model": "claude-sonnet-4-5", "max_tokens": 10, "messages": messages, "tools": TOOLS}
    return await desk.client.post(
        env["ANTHROPIC_BASE_URL"] + "/v1/messages" + path,
        headers={**written, "x-api-key": "sk-ant-own", "anthropic-version": "2023-06-01"},
        json={**body, **more},
    )


async def marks(desk: Desk, text: str, *, shown: bool) -> dict[str, Any]:
    env = json.loads(desk.claude.read_text())["env"]
    written = dict(line.split(": ", 1) for line in env["ANTHROPIC_CUSTOM_HEADERS"].splitlines())
    at = env["ANTHROPIC_BASE_URL"].removesuffix("anthropic") + "marks"
    r = await desk.client.post(at, headers=written, json={"text": text, "shown": shown})
    assert r.status_code == 200, r.text
    return r.json()


def questions(said: list[Any]) -> list[dict[str, Any]]:
    return [values for event, values in said if event == "decide"]


def gone(desk: Desk) -> bytes:
    return desk.sent[-1].content


async def hiding(desk: Desk) -> None:
    view = await desk.put("/decide", {"when": "hiding"})
    assert view["decide"]["when"] == "hiding" and view["decide"]["on"] is True


async def test_nothing_changes_for_who_does_not_choose(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = _window(desk, monkeypatch, {"answer": "send"})
    assert (await desk.get("/protection"))["decide"]["when"] == "stopped"
    assert (await send(desk, user(f"write to {EMAIL}"))).status_code == 200
    assert EMAIL.encode() not in gone(desk) and not said


async def test_hide_and_send(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "hide"})
    assert (await send(desk, user(f"write to {EMAIL}, the key is {KEY}"))).status_code == 200
    assert EMAIL.encode() not in gone(desk) and KEY.encode() not in gone(desk)
    [asked] = questions(said)  # one question for the two kinds
    assert (asked["control"], asked["otherwise"]) == ("hiding", "hide")
    assert asked["canHide"] and asked["lasting"]
    assert sorted(i["type"] for i in asked["items"]) == ["email", "secret"]
    assert KEY not in json.dumps(asked)
    # The tool's other requests about it, and the same value a moment later.
    await send(desk, user(f"and again {EMAIL}"))
    assert len(questions(said)) == 1 and EMAIL.encode() not in gone(desk)
    # Another value is another question.
    await send(desk, user(f"write to {EMAIL} and {OTHER}"))
    assert [i["text"] for i in questions(said)[1]["items"]] == [OTHER]


async def test_send_as_it_is(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    _window(desk, monkeypatch, {"answer": "send"})
    r = await send(desk, user(f"write to {EMAIL}"))
    assert r.status_code == 200 and EMAIL.encode() in gone(desk)
    recent = (await desk.get("/activity"))["recent"]
    assert [r["kind"] for r in recent] == ["sent"]
    assert (await desk.get("/protection"))["decide"]["sent"] == []


async def test_cancel(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "stop"})
    r = await send(desk, user(f"write to {EMAIL}"))
    assert r.status_code == 451 and not desk.sent
    assert "you cancelled this message" in r.json()["error"]["message"]
    # The tool tries again: still cancelled, with no other window.
    assert (await send(desk, user(f"write to {EMAIL}"))).status_code == 451
    assert len(questions(said)) == 1
    recent = (await desk.get("/activity"))["recent"]
    assert {(r["kind"], r["control"]) for r in recent} == {("blocked", "pii.model")}


async def test_not_asked_again(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(
        desk,
        monkeypatch,
        {"answer": "hide", "always": True},
        {"answer": "send", "always": True},
        {"answer": "hide"},
    )
    await send(desk, user(f"write to {EMAIL}"))
    await send(desk, user(f"write to {OTHER}"))
    later = force.time.time() + 90 * 86_400
    with monkeypatch.context() as m:
        m.setattr(force.time, "time", lambda: later)
        await send(desk, user(f"tell {EMAIL} and {OTHER}"))
    assert EMAIL.encode() not in gone(desk) and OTHER.encode() in gone(desk)
    assert len(questions(said)) == 2
    decide = (await desk.get("/protection"))["decide"]
    assert len(decide["hidden"]) == len(decide["sent"]) == 1
    assert EMAIL not in json.dumps(decide)
    again = await desk.put("/ask-again", {"name": decide["hidden"][0]["name"]})
    assert again["hidden"] == [] and len(again["sent"]) == 1
    await send(desk, user(f"write to {EMAIL}"))
    assert len(questions(said)) == 3


async def test_a_choice_for_a_moment_ends(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "hide"}, {"answer": "hide"})
    await send(desk, user(f"write to {EMAIL}"))
    later = force.time.time() + force.ONCE_SECONDS + 1
    monkeypatch.setattr(force.time, "time", lambda: later)
    await send(desk, user(f"write to {EMAIL}"))
    assert len(questions(said)) == 2


async def test_nobody_answers_and_it_goes_hidden(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch)
    service.of(desk.app).asking.seconds = 0.2
    both = await asyncio.gather(*(send(desk, user(f"write to {EMAIL}")) for _ in range(2)))
    assert [r.status_code for r in both] == [200, 200]
    assert all(EMAIL.encode() not in r.content for r in desk.sent)
    assert len(questions(said)) == 1


async def test_without_a_window_it_goes_hidden(desk: Desk) -> None:
    await hiding(desk)
    start = time.monotonic()
    assert (await send(desk, user(f"write to {EMAIL}"))).status_code == 200
    assert EMAIL.encode() not in gone(desk) and time.monotonic() - start < 5


async def test_only_what_the_person_writes(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "send"})
    wrote = user(f"write to {EMAIL}")
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "cat a"}}
    result = {"type": "tool_result", "tool_use_id": "t1", "content": f"mail {EMAIL}"}
    note = f"<system-reminder>\nThe user is {EMAIL}\n</system-reminder>"
    # The history, then a tool's result, with what the tool adds beside it.
    await send(desk, wrote, {"role": "assistant", "content": "ok"}, user("thanks"))
    await send(
        desk,
        user("read it"),
        {"role": "assistant", "content": [call]},
        {"role": "user", "content": [result, {"type": "text", "text": note}]},
    )
    # What the tool adds to the person's message; a title; a request without tools; a count.
    added = {"role": "user", "content": [{"type": "text", "text": t} for t in (note, "hello")]}
    await send(desk, added)
    title = {"format": {"type": "json_schema", "schema": {"type": "object"}}}
    await send(desk, wrote, output_config=title)
    await send(desk, wrote, tools=[])
    await send(desk, wrote, path="/count_tokens")
    assert len(desk.sent) == 6 and all(EMAIL.encode() not in r.content for r in desk.sent)
    assert not said
    await send(desk, {"role": "user", "content": [*added["content"], *wrote["content"]]})
    assert len(questions(said)) == 1


async def test_what_claude_code_shows_is_what_was_typed(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "hide"})
    text = f"write to {EMAIL}"
    # The message waits: it has no mark until the person decides.
    assert (await marks(desk, text, shown=True))["wait"] is True
    assert (await marks(desk, text, shown=False))["wait"] is True
    # An agent's own prompt holds what the person never typed.
    await send(desk, user(f"look for {OTHER}"))
    assert not said and OTHER.encode() not in gone(desk)
    await send(desk, user(text))
    assert len(questions(said)) == 1
    after = await marks(desk, text, shown=False)
    assert "wait" not in after and [i["how"] for i in after["items"]] == ["hidden"]
    # A message of days ago, opened again, does not wait for anything.
    assert "wait" not in await marks(desk, f"old: {OTHER}", shown=False)


def test_what_is_the_persons() -> None:
    def said(kind: str, body: dict[str, Any], tool: str = "other") -> str:
        return typed.words(body, body, kind, tool, None)

    guide = "# AGENTS.md instructions for /home/ada\n\n<INSTRUCTIONS>be kind</INSTRUCTIONS>"
    where = "<environment_context>\n<cwd>/home/ada</cwd>\n</environment_context>"
    mine = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}
    items = [{**mine, "content": [{"type": "input_text", "text": t}]} for t in (guide, where)] + [
        mine
    ]
    assert said("responses", {"input": items}) == "hi"
    call = {"type": "function_call", "call_id": "c", "name": "sh", "arguments": "{}"}
    out = {"type": "function_call_output", "call_id": "c", "output": "done"}
    assert said("responses", {"input": [mine, call, out]}) == ""
    assert said("responses", {"input": "hello"}) == "hello"
    chat = [{"role": "system", "content": "be kind"}, {"role": "user", "content": "hi"}]
    assert said("completions", {"messages": chat}) == "hi"
    assert said("completions", {"messages": chat}, "codex") == ""
    steps = [*chat, {"role": "assistant", "content": ""}, {"role": "tool", "content": "x"}]
    assert said("completions", {"messages": steps}) == ""
    assert said("anthropic", {"messages": [user("<b>bold</b>")]}) == "<b>bold</b>"
    assert typed.words({}, {}, "claude_chat", "claude", "hi") == "hi"


async def test_a_blocked_tool_can_work_again(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await desk.put("/tools/claude_code", {"choice": "block"})
    said = _window(desk, monkeypatch, {"answer": "send"})
    # Not for what the tool asks by itself.
    assert (await send(desk, user("a title"), tools=[])).status_code == 451
    assert (await send(desk, user("hello"), path="/count_tokens")).status_code == 451
    assert not said
    assert (await send(desk, user("hello"))).status_code == 200
    [asked] = questions(said)
    assert (asked["control"], asked["tool"]) == ("gateway.tool", "Claude Code")
    assert (asked["canHide"], asked["lasting"], asked["otherwise"]) == (False, False, "stop")
    view = await desk.get("/protection")
    assert desk.tool(view, "claude_code")["choice"] == "protect"
    assert (await send(desk, user("hello"))).status_code == 200 and len(questions(said)) == 1


async def test_a_blocked_tool_left_blocked(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await desk.put("/tools/claude_code", {"choice": "block"})
    said = _window(desk, monkeypatch, {"answer": "stop"})
    monkeypatch.setattr(ask, "ASIDE_SECONDS", 0)
    monkeypatch.setattr(ask, "AGAIN_SECONDS", 0)
    for text in ("hello", "hello", "hello again"):
        assert (await send(desk, user(text))).status_code == 451
    assert len(questions(said)) == 1 and not desk.sent
    assert desk.tool(await desk.get("/protection"), "claude_code")["choice"] == "block"


async def test_a_blocked_tool_and_nobody_there(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await desk.put("/tools/claude_code", {"choice": "block"})
    said = _window(desk, monkeypatch)
    service.of(desk.app).asking.seconds = 0.2
    monkeypatch.setattr(ask, "ASIDE_SECONDS", 0)
    monkeypatch.setattr(ask, "AGAIN_SECONDS", 0)
    for _ in range(3):
        assert (await send(desk, user("hello"))).status_code == 451
    assert len(questions(said)) == 1  # never twice for one message
    assert (await send(desk, user("are you there"))).status_code == 451
    assert len(questions(said)) == 2


async def test_a_blocked_tool_is_not_asked_about(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await desk.put("/tools/claude_code", {"choice": "block"})
    said = _window(desk, monkeypatch, {"answer": "send"})
    # The person does not want to be asked.
    await desk.put("/decide", {"when": "never"})
    assert (await send(desk, user("hello"))).status_code == 451
    await desk.put("/decide", {"when": "stopped"})
    # Their company blocks it too.
    mine = service.of(desk.app)
    theirs = {"settings": {"blocked_tools": ["claude_code"]}}
    monkeypatch.setattr(type(mine.company), "rules", property(lambda _: theirs))
    assert (await send(desk, user("hello"))).status_code == 451
    assert not said and not desk.sent


async def test_the_window_says_what_happens_without_an_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(profile, "language", lambda: "it")
    asked = ask.shown(Question(force.HIDING, "codex", ("a",), otherwise="hide"))
    assert (asked["otherwise"], asked["lasting"], asked["language"]) == ("hide", True, "it")
    nobody = ask.Asking(lambda *_, **__: None, lambda: False)
    reply = await nobody.ask(Question(force.HIDING, "codex", ("a",), otherwise="hide"))
    assert (reply.do, reply.given) == ("hide", False)


def test_only_on_ones_own_computer() -> None:
    assert force.when({}) == "stopped"
    assert force.when({"personal": True, force.ASKS: False}) == "never"
    assert force.when({"personal": True, force.ASKS: True}) == "stopped"
    assert force.when({"personal": True, force.ASKS: force.HIDING}) == "hiding"
    assert force.when({"personal": False, force.ASKS: force.HIDING}) == "stopped"
