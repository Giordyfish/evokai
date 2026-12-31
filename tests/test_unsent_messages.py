"""A message that did not go is not sent, nor asked about, with the next ones: every tool."""

# ruff: file-ignore[redefined-while-unused]

from __future__ import annotations

import copy
import hashlib
import json
import re
import time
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


class _Shared:
    def __init__(self) -> None:
        self.held: dict[str, Any] = {}

    async def get(self, key: str) -> Any:
        return self.held.get(key)

    async def set(self, key: str, value: Any, seconds: int) -> None:
        del seconds
        self.held[key] = value

    async def put(self, key: str, value: Any, by: str) -> None:
        del by
        self.held[key] = value


def _mine() -> unsent.Unsent:
    guard = SimpleNamespace(
        keyed=lambda *x: hashlib.sha256("|".join(x).encode()).hexdigest(),
    )
    store = SimpleNamespace(console_settings=_Shared())
    return unsent.Unsent(SimpleNamespace(guard=guard, shared=_Shared(), store=store))


def _rows(body: dict[str, Any]) -> list[Any]:
    return next(body[k] for k in ("messages", "contents", "input") if k in body)


async def _after(
    body: dict[str, Any],
    *before: tuple[dict[str, Any], bool],
    how: str = "anthropic",
    heard: tuple[str, ...] = (),
    talks: tuple[str, str] = ("t", "t"),
) -> list[Any]:
    """What is left of a request, after others of its conversation that went or were cancelled."""
    mine = _mine()
    for one, went in before:
        turn = await mine.out_of("k", talks[0], copy.deepcopy(one), how, heard.__contains__)
        await mine.ended("k", turn, went=went)
    left = copy.deepcopy(body)
    turn = await mine.out_of("k", talks[1], left, how, heard.__contains__)
    assert turn.changed == (left != body)
    return _rows(left)


def _t(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _user(*blocks: Any) -> dict[str, Any]:
    return {"role": "user", "content": list(blocks)}


def _one(*blocks: Any) -> dict[str, Any]:
    """A request with all in one message, as Claude Code makes it."""
    return {"messages": [_user(*blocks)]}


def _parts(*texts: str) -> dict[str, Any]:
    """The same, of Gemini CLI."""
    return {"contents": [{"role": "user", "parts": [{"text": t} for t in texts]}]}


OK = {"role": "assistant", "content": "ok"}
A, B = {"type": "image", "source": {"data": "a"}}, {"type": "image", "source": {"data": "b"}}


@pytest.mark.parametrize(
    ("no", "yes"),
    [
        ([_t("no")], [_t("yes")]),
        ([_t("no")], [_t("no")]),
        ([_t("no"), A], [_t("yes"), B]),
        ([A, _t("no")], [B, _t("yes")]),
        ([_t("no")], [B, _t("yes")]),
        ([A, _t("no")], [_t("yes"), B]),
        # A command with what it stands for, tried again.
        ([_t("/mail"), _t("Write it")], [_t("/mail"), _t("Write it")]),
        ([_t("sum"), _t("pasted")], [_t("translate"), _t("pasted")]),
    ],
)
async def test_what_goes_with_a_message_goes_with_it(no: list[Any], yes: list[Any]) -> None:
    """Claude Code puts the messages nobody answered in one, with their pictures and its notes."""
    result = {"type": "tool_result", "tool_use_id": "t", "content": "done"}
    note, cancelled = _t(NOTE), (_one(_t(NOTE), *no), False)
    assert await _after(_one(note, *no, *yes), cancelled) == [_user(note, *yes)]
    assert await _after(_one(*no, *yes, note), cancelled) == [_user(*yes, note)]
    # The tool forgot the cancelled one, or keeps each apart: its notes stay when nothing else does.
    assert await _after(_one(note, *yes), cancelled) == [_user(note, *yes)]
    apart = {"messages": [_user(note, *no), _user(*yes)]}
    assert await _after(apart, cancelled) == [_user(note), _user(*yes)]
    # The one after both, when the second went, and when it did not.
    three = _one(*no, *yes, _t("more"))
    both = [cancelled, (_one(*no, *yes), True)]
    assert await _after(three, *both) == [_user(*yes, _t("more"))]
    both[1] = (both[1][0], False)
    assert await _after(three, *both) == [_user(_t("more"))]
    # After a tool's result.
    call = {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "x"}]}
    rows = [_user(_t("go")), call, _user(result, *no)]
    more = [*rows[:2], _user(result, *no, *yes)]
    left = await _after({"messages": more}, ({"messages": rows}, False))
    assert left == [*rows[:2], _user(result, *yes)]


async def test_the_mark_of_a_cache_changes_nothing() -> None:
    held = {"cache_control": {"type": "ephemeral"}}
    before = _one({**A, **held}, {**_t("no"), **held})
    assert await _after(_one(A, _t("no"), _t("yes")), (before, False)) == [_user(_t("yes"))]


async def test_the_file_claude_code_read_for_a_cancelled_message_goes_too() -> None:
    read = "<system-reminder>\nCalled the Read tool with the following input: {}</system-reminder>"
    plan = "<system-reminder>\nResult of calling the Read tool:\nthe plan</system-reminder>"
    files, no = [_t(read), _t(plan)], _t("read @plan.md")
    cancelled = (_one(_t(NOTE), *files, no), False)
    write = _t("write to ada" + "@" + "acme-widgets.com")
    for now in (_t("hello"), write):
        assert await _after(_one(_t(NOTE), *files, no, now), cancelled) == [_user(_t(NOTE), now)]
    # It may be there for the message being sent, which names a file.
    now = _t("and now @plan.md?")
    assert await _after(_one(*files, no, now), cancelled) == [_user(*files, now)]


async def test_a_picture_of_codex_goes_with_its_message() -> None:
    def item(*texts: str) -> dict[str, Any]:
        said = [{"type": "input_text", "text": t} for t in texts]
        picture = {"type": "input_image", "image_url": f"data:image/png;base64,{PNG}"}
        return {"type": "message", "role": "user", "content": [said[0], picture, *said[1:]]}

    no = item('<image name="[Image #1]">', "</image>", "no")
    yes = item('<image name="[Image #1]">', "</image>", "yes")
    cancelled = ({"input": [no]}, False)
    assert await _after({"input": [no, yes]}, cancelled, how="responses") == [yes]


async def test_a_message_that_was_answered_stays() -> None:
    """The same words were cancelled later: only that copy goes."""
    no, yes = {"role": "user", "content": "no"}, {"role": "user", "content": "yes"}
    first, again = ({"messages": [no]}, True), ({"messages": [no, OK, no]}, False)
    assert await _after({"messages": [no, OK, no, yes]}, first, again) == [no, OK, yes]
    cancelled = (first[0], False)
    assert await _after({"messages": [no]}, cancelled) == [no]
    assert await _after({"messages": [no, no, OK, yes]}, cancelled) == [no, OK, yes]
    assert await _after({"messages": [no, OK, yes]}, cancelled) == [no, OK, yes]


async def test_a_file_is_never_told_from_the_message_that_names_it() -> None:
    """Gemini CLI and OpenCode send it beside the words, and a retry may be the first with it."""
    for file in (
        ["--- Content from referenced files ---", "row one", "--- End of content ---"],
        ["Called the Read tool with the following input: {}", "row one"],
    ):
        no, now = ("sum @a.csv", *file), ("translate @a.csv", *file)
        cancelled = (_parts(*no), False)
        assert await _after(_parts(*now), cancelled) == _rows(_parts(*now))
        assert await _after(_parts(*no, *now), cancelled) == _rows(_parts(*now))
        assert await _after(_parts(*no, "hello"), cancelled) == _rows(_parts("hello"))
        cancelled = (_parts("sum @a.csv"), False)
        assert await _after(_parts(*no), cancelled) == _rows(_parts(*no))


@pytest.mark.parametrize("how", ["completions", "responses"])
async def test_what_came_before_a_cancelled_message_stays(how: str) -> None:
    """A summary, and a message sent while Evokai was paused, have no answer after them."""
    key = "input" if how == "responses" else "messages"
    kind = {"type": "message"} if how == "responses" else {}
    build, summary, no, yes, more = (
        {**kind, "role": "user", "content": t} for t in ("build", "so far", "no", "yes", "more")
    )
    first = {key: [build, summary, no]}
    left = await _after({key: [build, summary, no, yes]}, (first, False), how=how)
    assert left == [build, summary, yes]
    both = (first, False), ({key: [build, summary, no, yes]}, False)
    left = await _after({key: [build, summary, no, yes, more]}, *both, how=how)
    assert left == [build, summary, more]


async def test_a_message_that_names_a_skill_of_codex_goes() -> None:
    def item(text: str) -> dict[str, Any]:
        said = [{"type": "input_text", "text": text}]
        return {"type": "message", "role": "user", "content": said}

    no, yes, more = item("no $draw"), item("yes"), item("more")
    skill = item("<skill>\n<name>draw</name>\nHow to draw\n</skill>")
    first, second = ({"input": [no, skill]}, False), ({"input": [no, skill, yes]}, False)
    assert await _after(second[0], first, how="responses") == [skill, yes]
    left = await _after({"input": [no, skill, yes, more]}, first, second, how="responses")
    assert left == [skill, more]
    assert await _after(first[0], first, how="responses") == [no, skill]


async def test_two_messages_that_waited_go_together() -> None:
    first, second, more = _t("first"), _t("second"), _t("more")
    cancelled = (_one(first, second), False)
    left = await _after(_one(first, second, more), cancelled, heard=("first", "second"))
    assert left == [_user(more)]


async def test_the_summary_of_claude_code_stays() -> None:
    """It is in one message with what the person writes next."""
    summary = _t("This session is being continued from a previous conversation that ran out. S")
    no, yes, unseen = _t("no"), _t("yes"), _t("unseen")
    assert typed.own_part(summary["text"]) == ""
    cancelled = (_one(summary, no), False)
    assert await _after(_one(summary, no, yes), cancelled) == [_user(summary, yes)]
    # A text nobody saw go, before one its component told about.
    cancelled = (_one(unseen, A, no), False)
    left = await _after(_one(unseen, A, no, yes), cancelled, heard=("no", "yes"))
    assert left == [_user(unseen, yes)]


@pytest.mark.parametrize("how", ["anthropic", "completions"])
async def test_the_same_words_with_a_picture_stay_whole(how: str) -> None:
    """The person went back in the tool, and the cancelled copy is no longer there."""
    look, place = _t("look at this"), _t("[Image: source: /tmp/1.png]")
    cancelled = (_one(look), False)
    for more in ([A], [A, place]):
        assert await _after(_one(look, *more), cancelled, how=how) == [_user(look, *more)]


async def test_a_shortened_conversation_keeps_a_cancelled_message_out() -> None:
    """Gemini CLI puts a summary in the place of the oldest turns."""

    def rows(*turns: str) -> dict[str, Any]:
        roles = ("user", "model")
        return {
            "contents": [
                {"role": roles[n % 2], "parts": [{"text": t} for t in turn.split("+")]}
                for n, turn in enumerate(turns)
            ]
        }

    cancelled = (rows("one", "first", "two", "second", "no"), False)
    whole = await _after(rows("one", "first", "two", "second", "no+three"), cancelled, how="gemini")
    assert whole == rows("one", "first", "two", "second", "three")["contents"]
    short = rows("so far", "Got it.", "two", "second", "no+three", "third", "four")
    left = await _after(short, cancelled, how="gemini", talks=("t", "u"))
    assert left == rows("so far", "Got it.", "two", "second", "three", "third", "four")["contents"]
    # The same words after the same answer, in a conversation where they went.
    other = rows("hello", "second", "no")
    then = rows("hello", "second", "no+three")
    mine = _mine()
    for talk, one, went in (("t", cancelled[0], False), ("u", other, True)):
        turn = await mine.out_of("k", talk, copy.deepcopy(one), "gemini")
        await mine.ended("k", turn, went=went)
    assert not (await mine.out_of("k", "u", then, "gemini")).changed


async def test_the_same_message_sent_again_is_read_again(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It was decided about when it was sent the first time, and answered."""
    await _topic(desk)
    monkeypatch.setattr(ask, "ASIDE_SECONDS", 0)
    said = _window(desk, monkeypatch, {"answer": "send"}, {"answer": "stop"})
    first = ("user", "about project falcon")
    await _send(desk, monkeypatch, "gemini_cli", [first])
    talk = [first, ("model", "it flies"), first]
    status, _ = await _send(desk, monkeypatch, "gemini_cli", talk)
    assert status >= 400 and len(questions(said)) == 2


async def test_a_title_does_not_ask_again(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    """OpenCode names no conversation, and asks for the title in one of its own."""
    await _topic(desk)
    said = _window(desk, monkeypatch, {"answer": "send"})
    ask_ = "about project falcon"
    await _send(desk, monkeypatch, "opencode", [("user", ask_)])
    path, made = TOOLS["opencode"]

    def no_tools(turns: list[Turn]) -> dict[str, Any]:
        return {k: v for k, v in made(turns).items() if k != "tools"}

    monkeypatch.setitem(TOOLS, "opencode", (path, no_tools))
    title = [("user", "Generate a title for this conversation:"), ("user", ask_)]
    status, gone = await _send(desk, monkeypatch, "opencode", title)
    assert status == 200 and "falcon" in gone and len(questions(said)) == 1


async def test_a_folder_of_files_is_read_quickly() -> None:
    many = _parts(*(f"{n} " + "x" * 10_000 for n in range(1000)))
    begun = time.monotonic()
    await _after(many, (many, False))
    assert time.monotonic() - begun < 2


@pytest.mark.parametrize("block", [{"type": ["x"]}, {"type": {}, "text": 3}, 7, None, []])
async def test_an_odd_part_stops_nothing(block: Any) -> None:
    rows = [{"role": "user", "content": [block, _t("no")]}, _user(_t("yes")), 3]
    for key in ("messages", "input"):
        await _after({key: rows}, ({key: rows[:1]}, False))
    odd = {"contents": [{"role": "user", "parts": [block]}, None]}
    await _after(odd, (odd, False))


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


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_every_tool_has_its_conversations_apart(tool: str) -> None:
    def talk(*turns: Turn) -> str:
        return typed.conversation(TOOLS[tool][1](list(turns)))

    one, more = ("user", "one"), [("model", "ok"), ("user", "more")]
    assert talk(one) and talk(one) == talk(one, *more)
    if not typed.named(TOOLS[tool][1]([one])):
        assert talk(one) != talk(("user", "two"))


def test_a_conversation_is_told_by_what_the_person_wrote() -> None:
    def talk(*texts: str) -> str:
        rows = [{"role": "user", "content": [_t(t) for t in texts]}]
        return typed.conversation({"messages": rows})

    context = "<session_context>\nThe folder is /w\n</session_context>"
    assert talk(context, "one") != talk(context, "two")
    assert talk("one", NOTE) == talk("one") == talk(NOTE, "one")
