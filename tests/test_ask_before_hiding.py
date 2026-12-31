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


async def send(desk: Desk, *messages: Any, path: str = "", **more: Any) -> Any:
    env = json.loads(desk.claude.read_text())["env"]
    written = dict(line.split(": ", 1) for line in env["ANTHROPIC_CUSTOM_HEADERS"].splitlines())
    body = {"model": "claude-sonnet-4-5", "max_tokens": 10, "messages": messages, "tools": TOOLS}
    return await desk.client.post(
        env["ANTHROPIC_BASE_URL"] + "/v1/messages" + path,
        headers={**written, "x-api-key": "sk-ant-own", "anthropic-version": "2023-06-01"},
        json={**body, **more},
    )


async def write(desk: Desk, *texts: str, **more: Any) -> Any:
    """What the person types in Claude Code: its component says so first."""
    for text in texts:
        await marks(desk, text, shown=True)
    return await send(desk, *map(user, texts), **more)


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
    assert (await write(desk, f"write to {EMAIL}, the key is {KEY}")).status_code == 200
    assert EMAIL.encode() not in gone(desk) and KEY.encode() not in gone(desk)
    [asked] = questions(said)  # one question for the two kinds
    assert (asked["control"], asked["otherwise"]) == ("hiding", "hide")
    assert asked["canHide"] and asked["lasting"]
    assert sorted(i["type"] for i in asked["items"]) == ["email", "secret"]
    assert KEY not in json.dumps(asked)
    # The tool's other requests about it: sent again, and with what it did meanwhile.
    first = f"write to {EMAIL}, the key is {KEY}"
    await send(desk, user(first))
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}
    done = {"type": "tool_result", "tool_use_id": "t1", "content": "a.txt"}
    steps = ({"role": "assistant", "content": [call]}, {"role": "user", "content": [done]})
    await send(desk, user(first), *steps)
    assert len(questions(said)) == 1 and EMAIL.encode() not in gone(desk)


@pytest.mark.parametrize("answer", ["send", "hide"])
async def test_every_new_message_is_asked_about(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    """Without the box ticked, a choice is about one message."""
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": answer}, {"answer": "send"}, {"answer": "hide"})
    ok = {"role": "assistant", "content": "ok"}
    await write(desk, f"write to {EMAIL}")
    clear = EMAIL.encode() in gone(desk)
    assert clear is (answer == "send")
    # One that does not repeat it: nothing to ask, and the conversation stays as it was.
    await marks(desk, "thanks", shown=True)
    await send(desk, user(f"write to {EMAIL}"), ok, user("thanks"))
    assert len(questions(said)) == 1 and (EMAIL.encode() in gone(desk)) is clear
    # The same words again are another message.
    await marks(desk, f"write to {EMAIL}", shown=True)
    await send(desk, user(f"write to {EMAIL}"), ok, user(f"write to {EMAIL}"))
    assert len(questions(said)) == 2 and EMAIL.encode() in gone(desk)
    # Nobody answers this time: what was sent before does not go with it.
    service.of(desk.app).asking.seconds = 0.2
    _window(desk, monkeypatch)
    await write(desk, f"and to {EMAIL} too")
    assert EMAIL.encode() not in gone(desk)


async def test_a_stopped_message_is_asked_about_every_time(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    rule = {"controls": {"scope": "enforce"}, "topics": ["project falcon"]}
    await desk.put("/rules/all", rule)
    said = _window(desk, monkeypatch, {"answer": "send"}, {"answer": "send"})
    for n, text in enumerate(("about project falcon", "more on project falcon"), 1):
        assert (await write(desk, text)).status_code == 200
        assert (await send(desk, user(text))).status_code == 200  # the tool sends it again
        assert len(questions(said)) == n


async def test_send_as_it_is(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    _window(desk, monkeypatch, {"answer": "send"})
    r = await write(desk, f"write to {EMAIL}")
    assert r.status_code == 200 and EMAIL.encode() in gone(desk)
    recent = (await desk.get("/activity"))["recent"]
    assert [r["kind"] for r in recent] == ["sent"]
    assert (await desk.get("/protection"))["decide"]["sent"] == []


async def test_cancel(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "stop"})
    r = await write(desk, f"write to {EMAIL}")
    assert r.status_code == 451 and not desk.sent
    assert "you cancelled this message" in r.json()["error"]["message"]
    # The tool tries again: still cancelled, with no other window.
    assert (await write(desk, f"write to {EMAIL}")).status_code == 451
    assert len(questions(said)) == 1
    recent = (await desk.get("/activity"))["recent"]
    assert {(r["kind"], r["control"]) for r in recent} == {("blocked", "pii.model")}


@pytest.mark.parametrize(
    ("answer", "how"),
    [("hide", "hid" + "den"), ("send", "sent"), ("stop", ""), (None, "hid" + "den")],
)
async def test_the_message_shows_how_it_ended(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, answer: str | None, how: str
) -> None:
    if answer is None:
        service.of(desk.app).asking.seconds = 0.2
    await hiding(desk)
    _window(desk, monkeypatch, *([{"answer": answer}] if answer else []))
    text = f"write to {EMAIL}"
    await write(desk, text)
    # Hours later: what was chosen for a while is over, what happened has not changed.
    later = force.time.time() + 3 * 3600
    monkeypatch.setattr(force.time, "time", lambda: later)
    ended = await marks(desk, text, shown=False)
    assert "wait" not in ended
    assert [i["how"] for i in ended["items"]] == ([how] if how else [])
    if not how:
        assert "not sent" in ended["line"]


async def test_not_asked_again(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(
        desk,
        monkeypatch,
        {"answer": "hide", "always": True},
        {"answer": "send", "always": True},
        {"answer": "hide"},
    )
    await write(desk, f"write to {EMAIL}")
    await write(desk, f"write to {OTHER}")
    later = force.time.time() + 90 * 86_400
    with monkeypatch.context() as m:
        m.setattr(force.time, "time", lambda: later)
        await write(desk, f"tell {EMAIL} and {OTHER}")
    assert EMAIL.encode() not in gone(desk) and OTHER.encode() in gone(desk)
    assert len(questions(said)) == 2
    decide = (await desk.get("/protection"))["decide"]
    assert len(decide["hidden"]) == len(decide["sent"]) == 1
    assert EMAIL not in json.dumps(decide)
    again = await desk.put("/ask-again", {"name": decide["hidden"][0]["name"]})
    assert again["hidden"] == [] and len(again["sent"]) == 1
    await write(desk, f"write to {EMAIL}")
    assert len(questions(said)) == 3


async def test_a_session_that_cannot_ask_is_said(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One opened before Evokai's component was there: nothing tells what the person writes."""

    async def notes() -> list[str]:
        tools = (await desk.get("/protection"))["tools"]
        return next(t["notes"] for t in tools if t["id"] == "claude_code")

    said = _window(desk, monkeypatch, {"answer": "hide"})
    await hiding(desk)
    await write(desk, "hello", metadata={"user_id": "new"})
    # Another agent of that session: nobody announced it, and nothing is wrong.
    await send(desk, user("look at the files"), metadata={"user_id": "new"})
    assert await notes() == []
    await send(desk, user(f"write to {EMAIL}"), metadata={"user_id": "old"})
    assert await notes() == ["reopen"] and not questions(said)
    assert EMAIL.encode() not in gone(desk)


async def test_with_the_mark_off_no_session_is_blamed(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Then no Claude Code session can ask, new or old: opening it again changes nothing."""
    _window(desk, monkeypatch, {"answer": "hide"})
    await hiding(desk)
    await desk.put("/hide", {"level": "light", "notice": "off"})
    await send(desk, user(f"write to {EMAIL}"), metadata={"user_id": "old"})
    tools = (await desk.get("/protection"))["tools"]
    assert "reopen" not in next(t["notes"] for t in tools if t["id"] == "claude_code")
    assert EMAIL.encode() not in gone(desk)


async def test_a_choice_stays_in_its_conversation(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "send"}, {"answer": "hide"})
    text = f"write to {EMAIL}"
    await write(desk, text, metadata={"user_id": "one"})
    assert EMAIL.encode() in gone(desk)
    # The same words in another conversation, typed there and then not.
    await write(desk, text, metadata={"user_id": "two"})
    assert len(questions(said)) == 2 and EMAIL.encode() not in gone(desk)
    await send(desk, user(f"look for {EMAIL}"), metadata={"user_id": "three"})
    assert len(questions(said)) == 2 and EMAIL.encode() not in gone(desk)


async def test_a_choice_for_a_moment_ends(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "hide"}, {"answer": "hide"})
    await write(desk, f"write to {EMAIL}")
    later = force.time.time() + force.ONCE_SECONDS + 1
    monkeypatch.setattr(force.time, "time", lambda: later)
    await write(desk, f"write to {EMAIL}")
    assert len(questions(said)) == 2


async def test_nobody_answers_and_it_goes_hidden(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch)
    service.of(desk.app).asking.seconds = 0.2
    both = await asyncio.gather(*(write(desk, f"write to {EMAIL}") for _ in range(2)))
    assert [r.status_code for r in both] == [200, 200]
    assert all(EMAIL.encode() not in r.content for r in desk.sent)
    assert len(questions(said)) == 1


async def test_without_a_window_it_goes_hidden(desk: Desk) -> None:
    await hiding(desk)
    start = time.monotonic()
    assert (await write(desk, f"write to {EMAIL}")).status_code == 200
    assert EMAIL.encode() not in gone(desk) and time.monotonic() - start < 5


async def test_only_what_the_person_writes(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "send"})
    wrote = user(f"write to {EMAIL}")
    await marks(desk, "read it", shown=True)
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
    # A title; a request without tools; a count.
    title = {"format": {"type": "json_schema", "schema": {"type": "object"}}}
    await send(desk, wrote, output_config=title)
    await send(desk, wrote, tools=[])
    await send(desk, wrote, path="/count_tokens")
    assert len(desk.sent) == 5 and all(EMAIL.encode() not in r.content for r in desk.sent)
    assert not said
    await marks(desk, f"write to {EMAIL}", shown=True)
    beside = {"type": "text", "text": note}
    await send(desk, {"role": "user", "content": [beside, *wrote["content"]]})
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
        return "\n".join(typed.words(body, body, kind, tool, None))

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
    after = {**mine, "content": [{"type": "input_text", "text": "no, wait"}]}
    assert said("responses", {"input": [mine, call, out, after]}) == "no, wait"
    lite = {"type": "additional_tools", "role": "developer", "tools": [{"name": "sh"}]}
    assert said("responses", {"input": [lite, mine]}, "codex") == "hi"
    assert said("responses", {"input": "hello"}) == "hello"
    chat = [{"role": "system", "content": "be kind"}, {"role": "user", "content": "hi"}]
    assert said("completions", {"messages": chat}) == "hi"
    assert said("completions", {"messages": chat}, "codex") == ""
    steps = [*chat, {"role": "assistant", "content": ""}, {"role": "tool", "content": "x"}]
    assert said("completions", {"messages": steps}) == ""
    assert said("anthropic", {"messages": [user("<b>bold</b>")]}) == "<b>bold</b>"
    assert typed.words({}, {}, "claude_chat", "claude", "hi") == ["hi"]


async def test_the_persons_own_words_are_not_asked_about(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    await desk.put("/words", {"hide": ["Aurora"], "never": []})
    said = _window(desk, monkeypatch, {"answer": "send"})
    assert (await write(desk, "news about Aurora")).status_code == 200
    assert b"Aurora" not in gone(desk) and not questions(said)
    assert (await write(desk, f"tell {EMAIL} about Aurora")).status_code == 200
    [asked] = questions(said)
    assert [i["type"] for i in asked["items"]] == ["email"]
    assert EMAIL.encode() in gone(desk) and b"Aurora" not in gone(desk)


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
    # The computer joined a company.
    mine = service.of(desk.app)
    theirs = {"settings": {"blocked_tools": []}}  # also when only the person blocked it
    monkeypatch.setattr(type(mine.company), "rules", property(lambda _: theirs))
    assert (await send(desk, user("hello"))).status_code == 451
    assert not said and not desk.sent


async def test_after_a_step_that_was_interrupted(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "hide"})
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "x"}}
    result = {"type": "tool_result", "tool_use_id": "t1", "content": f"mail {OTHER}"}
    note = "[Request interrupted by user for tool use]"
    text = f"no, write to {EMAIL}"
    await marks(desk, text, shown=True)
    await send(
        desk,
        user("do it"),
        {"role": "assistant", "content": [call]},
        {"role": "user", "content": [result, {"type": "text", "text": note}]},
        user(text),
    )
    [asked] = questions(said)
    assert [i["text"] for i in asked["items"]] == [EMAIL]


async def test_a_blocked_tool_is_asked_about_after_no_answer(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The time in which a "no" answers the tool's other tries turns no silence into one."""
    await desk.put("/tools/claude_code", {"choice": "block"})
    said = _window(desk, monkeypatch)
    asking = service.of(desk.app).asking
    asking.seconds = 0.2
    await send(desk, user("hello"))
    await send(desk, user("are you there"))  # within the five seconds
    asking._refused.clear()  # a moment later
    await send(desk, user("a third message"))
    assert len(questions(said)) == 2


@pytest.mark.parametrize("control", [force.HIDING, force.TOOL, "pii.model"])
async def test_closing_the_window_is_not_an_answer(control: str) -> None:
    otherwise: force.Do = "hide" if control == force.HIDING else "stop"

    def say(event: str, **values: Any) -> None:
        if event == "decide":
            asking.answer({"id": values["id"], "answer": "closed", "always": False})

    asking = ask.Asking(say, lambda: True)
    reply = await asking.ask(Question(control, "codex", ("a",), otherwise=otherwise))
    assert (reply.do, reply.given, reply.seen) == (otherwise, False, True)


async def test_closing_it_does_not_leave_the_tool_blocked_for_a_while(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await desk.put("/tools/claude_code", {"choice": "block"})
    said = _window(desk, monkeypatch, {"answer": "closed"}, {"answer": "send"})
    assert (await send(desk, user("hello"))).status_code == 451
    service.of(desk.app).asking._refused.clear()
    assert (await send(desk, user("hello"))).status_code == 451  # never twice for one message
    assert (await send(desk, user("hello again"))).status_code == 200
    assert len(questions(said)) == 2


async def test_an_agents_prompt_is_never_asked_about(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "hide"})
    await send(desk, user(f"look for {OTHER}"))  # nobody said the person typed it
    await marks(desk, "find Bob", shown=True)
    later = time.monotonic() + 3600
    monkeypatch.setattr(typed.time, "monotonic", lambda: later)
    await send(desk, user(f"look for {OTHER}"))
    assert not said and all(OTHER.encode() not in r.content for r in desk.sent)
    # With the mark off its component is not there: what it said before still counts.
    await desk.put("/hide", {"level": "light", "notice": "off"})
    assert (await marks(desk, f"write to {EMAIL}", shown=True))["items"] == []
    await send(desk, user(f"look for {OTHER}"))
    assert not said
    await send(desk, user(f"write to {EMAIL}"))
    assert len(questions(said)) == 1


def test_who_wrote_it() -> None:
    who = typed.Typed()

    def codex(**turn: Any) -> list[str]:
        said = {"client_metadata": {"x-codex-turn-metadata": json.dumps(turn)}}
        return who.own("k", "codex", said, ["hi"])

    assert codex(thread_source="user", agent_name="/root", request_kind="turn") == ["hi"]
    assert codex(thread_source="user", agent_name="/root/explorer") == []
    assert codex(thread_source="subagent") == []
    assert codex(thread_source="user", request_kind="compaction") == []
    assert who.own("k", "codex", {}, ["hi"]) == who.own("k", "opencode", {}, ["hi"]) == []
    assert who.own("k", "chatgpt", {}, ["hi"]) == ["hi"]
    who.note("k", "hi")
    assert who.own("k", "claude_code", {}, ["hi", "look"]) == ["hi"]
    assert who.own("other", "claude_code", {}, ["hi"]) == []


async def test_a_cancelled_message_does_not_go_as_a_title(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "stop"})
    text = f"the secret plan for {EMAIL}"
    title = user(f"Write a title for: {text}")
    await marks(desk, text, shown=True)
    # The title leaves first: it waits for the answer about the message.
    early = asyncio.create_task(send(desk, title, tools=[]))
    await asyncio.sleep(0.1)
    assert (await send(desk, user(text))).status_code == 451
    assert (await early).status_code == 451
    assert (await send(desk, title, tools=[])).status_code == 451
    assert (await send(desk, user(text), path="/count_tokens")).status_code == 451
    assert len(questions(said)) == 1 and not desk.sent
    # Another title goes.
    assert (await send(desk, user("Write a title for: hello"), tools=[])).status_code == 200


async def test_a_title_goes_after_the_message(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    _window(desk, monkeypatch, {"answer": "hide"})
    text = f"the plan for {EMAIL}"
    await marks(desk, text, shown=True)
    early = asyncio.create_task(send(desk, user(text), tools=[]))
    await asyncio.sleep(0.1)
    assert not desk.sent
    assert (await send(desk, user(text))).status_code == 200
    assert (await asyncio.wait_for(early, 5)).status_code == 200
    assert all(EMAIL.encode() not in r.content for r in desk.sent)


async def test_a_question_nobody_saw_is_asked_later(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "hide"})
    asking = service.of(desk.app).asking
    asking.seconds = 0.3
    async with asking._turn:  # another question is on the screen all the time
        assert (await write(desk, f"write to {EMAIL}")).status_code == 200
    assert not said and EMAIL.encode() not in gone(desk)
    asking.seconds = ask.SECONDS
    await write(desk, f"now to {EMAIL}")
    assert len(questions(said)) == 1


async def test_a_value_is_in_one_list_only(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    _window(desk, monkeypatch, {"answer": "hide", "always": True})
    await write(desk, f"write to {EMAIL}")
    [hidden] = (await desk.get("/protection"))["decide"]["hidden"]
    await desk.put("/sent", {"name": hidden["name"], "on": True})
    decide = (await desk.get("/protection"))["decide"]
    assert (decide["hidden"], [x["name"] for x in decide["sent"]]) == ([], [hidden["name"]])
    mine = service.of(desk.app)
    key_id = await mine._key_id()
    await mine.svc.gateway.choices.leave_hidden(key_id, [hidden["name"]], always=True)
    decide = (await desk.get("/protection"))["decide"]
    assert (decide["sent"], [x["name"] for x in decide["hidden"]]) == ([], [hidden["name"]])


async def test_what_a_page_of_0_23_sends(desk: Desk) -> None:
    assert (await desk.put("/decide", {"on": False}))["decide"]["when"] == "never"
    assert (await desk.put("/decide", {"on": True}))["decide"]["when"] == "stopped"
    for body in ({}, {"on": True, "when": "never"}):
        r = await desk.client.put("/agent/v1/desktop/decide", headers=desk.operator, json=body)
        assert r.status_code == 400, r.text


async def test_the_window_says_what_happens_without_an_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(profile, "language", lambda: "it")
    asked = ask.shown(Question(force.HIDING, "codex", ("a",), otherwise="hide"))
    assert (asked["otherwise"], asked["lasting"], asked["language"]) == ("hide", True, "it")
    nobody = ask.Asking(lambda *_, **__: None, lambda: False)
    reply = await nobody.ask(Question(force.HIDING, "codex", ("a",), otherwise="hide"))
    assert (reply.do, reply.given, reply.seen) == ("hide", False, False)


def noted(text: str, *, session: str = "s1") -> dict[str, Any]:
    """A first message with the note Claude Code puts beside it: the person's memory."""
    note = f"<system-reminder>the user is {OTHER}</system-reminder>"
    said = user(text)
    said["content"].insert(0, {"type": "text", "text": note})
    return {"messages": [said], "metadata": {"user_id": session}}


async def test_the_data_in_the_notes_is_asked_about_once_in_a_conversation(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    answers = [{"answer": "send"}, {"answer": "hide", "clear": [1]}, {"answer": "hide"}]
    said = _window(desk, monkeypatch, *answers)
    asked = lambda n: [(i["text"], i["added"]) for i in questions(said)[n]["items"]]  # ruff: ignore[lambda-assignment]
    await marks(desk, "hello", shown=True)
    await send(desk, **noted("hello"))
    assert asked(0) == [(OTHER, True)] and OTHER.encode() in gone(desk)
    # The conversation goes on as they chose, however long it lasts.
    later = force.time.time() + 10 * force.ONCE_SECONDS
    monkeypatch.setattr(force.time, "time", lambda: later)
    first: dict[str, Any] = noted("hello")
    talk = [*first.pop("messages"), {"role": "assistant", "content": "hi"}, user("thanks")]
    await marks(desk, "thanks", shown=True)
    await send(desk, messages=talk, **first)
    assert len(questions(said)) == 1 and OTHER.encode() in gone(desk)
    # Another conversation asks again: what they wrote comes first.
    await marks(desk, f"to {EMAIL}", shown=True)
    await send(desk, **noted(f"to {EMAIL}", session="s2"))
    assert asked(1) == [(EMAIL, False), (OTHER, True)]
    assert OTHER.encode() in gone(desk) and EMAIL.encode() not in gone(desk)
    await marks(desk, "hey", shown=True)
    await send(desk, **noted("hey", session="s3"))
    assert asked(2) == [(OTHER, True)] and OTHER.encode() not in gone(desk)


async def test_a_choice_taken_back_holds_in_the_open_conversation(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    _window(desk, monkeypatch, {"answer": "send", "always": True})
    await write(desk, f"write to {EMAIL}")
    assert EMAIL.encode() in gone(desk)
    [sent] = (await desk.get("/protection"))["decide"]["sent"]
    await desk.put("/sent", {"name": sent["name"], "on": False})
    talk = [user(f"write to {EMAIL}"), {"role": "assistant", "content": "ok"}, user("thanks")]
    await marks(desk, "thanks", shown=True)
    await send(desk, *talk)
    assert EMAIL.encode() not in gone(desk)


async def test_a_choice_for_one_message_does_not_reach_another_conversation(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "send"})
    text = f"write to {EMAIL}"
    await marks(desk, text, shown=True)
    await send(desk, user(text), metadata={"user_id": "a"})
    assert EMAIL.encode() in gone(desk)
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "cat x"}}
    result = {"type": "tool_result", "tool_use_id": "t1", "content": f"owner {EMAIL}"}
    step = [user("read x"), {"role": "assistant", "content": [call]}]
    for session, clear in (("b", False), ("a", True)):
        talk = [*step, {"role": "user", "content": [result]}]
        await send(desk, *talk, metadata={"user_id": session})
        assert (EMAIL.encode() in gone(desk)) is clear
    assert len(questions(said)) == 1


async def test_the_choice_about_the_notes_is_remembered(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "send", "always": True})
    for session in ("s1", "s2"):
        await marks(desk, "hello", shown=True)
        await send(desk, **noted("hello", session=session))
        assert OTHER.encode() in gone(desk)
    assert len(questions(said)) == 1


async def test_a_message_nobody_answered_is_not_asked_about_again(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "send"}, {"answer": "hide"})
    await write(desk, f"write to {EMAIL}")
    await write(desk, f"write to {EMAIL}", f"and to {OTHER}")
    assert [[i["text"] for i in q["items"]] for q in questions(said)] == [[EMAIL], [OTHER]]
    assert EMAIL.encode() in gone(desk) and OTHER.encode() not in gone(desk)


@pytest.mark.parametrize("stopped", [False, True])
async def test_each_value_is_hidden_or_sent_on_its_own(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, stopped: bool
) -> None:
    if stopped:
        await desk.put("/hide", {"level": "off", "secrets": False})
        await _stops(desk)
    else:
        await hiding(desk)
    # A row that does not exist, or that is no number, sends nothing.
    said = _window(desk, monkeypatch, {"answer": "hide", "clear": [1, 7, "0"], "always": True})
    assert (await write(desk, f"from {EMAIL} to {OTHER}")).status_code == 200
    [asked] = questions(said)
    assert [i["text"] for i in asked["items"]] == [EMAIL, OTHER] and asked["canHide"]
    assert EMAIL.encode() not in gone(desk) and OTHER.encode() in gone(desk)
    # The choice for each is remembered as it was made.
    await write(desk, f"again from {EMAIL} to {OTHER}")
    assert len(questions(said)) == 1
    assert EMAIL.encode() not in gone(desk) and OTHER.encode() in gone(desk)
    if not stopped:
        decide = (await desk.get("/protection"))["decide"]
        assert (len(decide["sent"]), len(decide["hidden"])) == (1, 1)


async def _stops(desk: Desk) -> None:
    """The messages with personal data are stopped, not masked."""
    svc = service.of(desk.app).svc
    gw = await service.of(desk.app)._gateway()
    policy = {**(gw.security or {}), "gateway": {"action": "refuse"}}
    policy |= {"modes": {"pii.model": "enforce"}, "pii": {"model": {"level": "light"}}}
    await svc.store.applications.update(gw.id, by="test", security=policy)
    svc.gateway.forget(gw.id)


async def test_every_value_is_in_the_list(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    await hiding(desk)
    said = _window(desk, monkeypatch, {"answer": "hide"})
    many = [f"p{n}" + "@" + "acme-widgets.com" for n in range(30)]
    await write(desk, "write to " + ", ".join(many))
    [asked] = questions(said)
    assert ([i["text"] for i in asked["items"]], asked["more"]) == (many, 0)


async def test_how_the_window_looks_and_waits_is_chosen(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await hiding(desk)
    decide = (await desk.get("/protection"))["decide"]
    assert (decide["mascot"], decide["waits"]) == ("on", False)
    said = _window(desk, monkeypatch, {"answer": "hide"})
    await write(desk, f"write to {EMAIL}")
    assert questions(said)[0]["mascot"] == "on" and 50 < questions(said)[0]["seconds"] <= 55
    assert (await desk.put("/decide/window", {"mascot": "hidden"}))["waits"] is False
    decide = await desk.put("/decide/window", {"waits": True})
    assert (decide["mascot"], decide["waits"]) == ("hidden", True)
    await desk.put("/decide/window", {"mascot": "dancing"}, 400)
    said = _window(desk, monkeypatch)
    mine = service.of(desk.app)
    mine.asking.seconds = 0.05  # it would be over at once
    sent = len(desk.sent)
    waiting = asyncio.create_task(write(desk, f"now to {EMAIL}"))
    await asyncio.sleep(0.5)
    [asked] = questions(said)
    assert (asked["mascot"], asked["seconds"]) == ("hidden", 0)
    assert not waiting.done() and len(desk.sent) == sent
    mine.hear({"do": "decide", "id": asked["id"], "answer": "send"})
    assert (await asyncio.wait_for(waiting, 5)).status_code == 200
    assert EMAIL.encode() in gone(desk)
    # It is still so when Evokai is opened again.
    mine.asking.waits, mine.asking.mascot = False, "on"
    await mine._dress()
    assert (mine.asking.waits, mine.asking.mascot) == (True, "hidden")


async def test_the_time_stops_while_the_person_is_on_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ask, "IDLE_SECONDS", 0.3)
    monkeypatch.setattr(ask, "RESUME_SECONDS", 0.2)
    said: list[dict[str, Any]] = []
    asking = ask.Asking(lambda e, **v: said.append(v) if e == "decide" else None, lambda: True)
    asking.seconds = 0.2
    question = Question(force.HIDING, "codex", ("a",), otherwise="hide", message="m")
    begun = time.monotonic()
    task = asyncio.create_task(asking.ask(question))
    for _ in range(3):
        await asyncio.sleep(0.1)
        asking.answer({"id": said[0]["id"], "answer": "touched"})
    asking.answer({"id": "another", "answer": "send"})
    reply = await task  # nobody touched it any more: the time went on, and ended
    assert (reply.do, reply.given, reply.seen) == ("hide", False, True)
    assert 0.75 < time.monotonic() - begun < 2
    # What else the message needs is asked with all the time, however long the first answer took.
    task = asyncio.create_task(asking.ask(question))
    await asyncio.sleep(0.05)
    asking.answer({"id": said[1]["id"], "answer": "send"})
    assert (await task).do == "send"
    late = Question("scope", "codex", ("b",), message="m", by=time.monotonic() - 1)
    task = asyncio.create_task(asking.ask(late))
    await asyncio.sleep(0.05)
    asking.answer({"id": said[2]["id"], "answer": "send"})
    assert (await task).do == "send"


async def test_a_title_waits_as_long_as_the_question() -> None:
    who = typed.Typed()
    who.asking("k", ["the plan"])
    assert await who.cancelled("k", "title: the plan", time.monotonic() + 0.05) is False
    title = asyncio.create_task(who.cancelled("k", "title: the plan", time.monotonic() + 0.05))
    who.asking("k", ["the plan"], held=True)
    await asyncio.sleep(0.2)
    assert not title.done() and who.waits("k", "the plan", now=False)
    who.answered("k", ["the plan"], cancelled=True)
    assert await title is True and not who.waits("k", "the plan", now=False)


def test_only_on_ones_own_computer() -> None:
    assert force.when({}) == "stopped"
    assert force.when({"personal": True, force.ASKS: False}) == "never"
    assert force.when({"personal": True, force.ASKS: True}) == "stopped"
    assert force.when({"personal": True, force.ASKS: force.HIDING}) == "hiding"
    assert force.when({"personal": False, force.ASKS: force.HIDING}) == "stopped"
