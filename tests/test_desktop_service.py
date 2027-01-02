"""Evokai Desktop in process: the person's choices, what their tools send, the record."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import sqlite3
import threading
import time
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

from evokai.core.state import apply_state
from evokai.desktop import ask, command, data, elsewhere, profile, repair, service
from evokai.desktop.command import restore
from evokai.desktop.window import Window
from evokai.gateway.force import Question
from evokai.gateway.proxy.texts import PERSONAL
from evokai.guard import pii_files
from evokai.main import build_services, create_app

PORT = 18787
MAIL = "henry.marsh@example.com"


CONSOLE = {"X-Evokai-Console": "page-" * 8}


@dataclass
class Desk:
    """A running Evokai Desktop, its person's tools and the provider they reach."""

    client: httpx.AsyncClient
    app: Any
    home: Path
    claude: Path
    codex: Path
    sent: list[httpx.Request]
    operator: dict[str, str]

    async def get(self, path: str) -> dict[str, Any]:
        r = await self.client.get(f"/agent/v1/desktop{path}", headers=self.operator)
        assert r.status_code == 200, r.text
        return r.json()

    async def put(self, path: str, body: dict[str, Any], status: int = 200) -> dict[str, Any]:
        r = await self.client.put(f"/agent/v1/desktop{path}", headers=self.operator, json=body)
        assert r.status_code == status, r.text
        return r.json()

    async def ask(self, text: str) -> httpx.Response:
        """What Claude Code sends, with the address and the headers Evokai wrote for it."""
        env = json.loads(self.claude.read_text())["env"]
        written = dict(line.split(": ", 1) for line in env["ANTHROPIC_CUSTOM_HEADERS"].splitlines())
        return await self.client.post(
            env["ANTHROPIC_BASE_URL"] + "/v1/messages",
            headers={**written, "x-api-key": "sk-ant-own", "anthropic-version": "2023-06-01"},
            json={
                "model": "claude-sonnet-4-5",
                "max_tokens": 10,
                "messages": [{"role": "user", "content": text}],
            },
        )

    def tool(self, view: dict[str, Any], tool: str) -> dict[str, Any]:
        return next(t for t in view["tools"] if t["id"] == tool)


@contextlib.asynccontextmanager
async def _running(app: Any) -> AsyncGenerator[None]:
    """The app's lifespan, entered and left by one task (a fixture's two halves are two)."""
    up, down = asyncio.Event(), asyncio.Event()

    async def live() -> None:
        async with app.router.lifespan_context(app):
            up.set()
            await down.wait()

    task = asyncio.create_task(live())
    ready = asyncio.create_task(up.wait())
    await asyncio.wait({task, ready}, return_when=asyncio.FIRST_COMPLETED)
    try:
        if task.done():
            await task
        yield
    finally:
        ready.cancel()
        down.set()
        await task


def _provider(sent: list[httpx.Request]) -> httpx.AsyncClient:
    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        asked = json.loads(request.content)["messages"][-1]["content"]
        message = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-4-5",
            "content": [{"type": "text", "text": f"You said: {asked}"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 5, "output_tokens": 5},
        }

        async def body() -> AsyncIterator[bytes]:  # ruff: ignore[unused-async]
            yield json.dumps(message).encode()

        return httpx.Response(200, headers={"content-type": "application/json"}, content=body())

    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


@pytest.fixture
async def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Desk]:
    home, claude, codex = (tmp_path / x for x in ("home", "claude", "codex"))
    for folder in (home, claude, codex):
        folder.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setattr(profile, "_computers", lambda: "en")
    monkeypatch.setattr(profile, "_chosen", [])
    monkeypatch.setattr(pii_files, "fetch", _never)
    # The settings and the processes of the computer the tests run on are not looked at.
    monkeypatch.setattr(elsewhere, "LINUX", tmp_path / "none" / "managed-settings.json")
    monkeypatch.setattr(elsewhere, "MAC", tmp_path / "none")
    (claude / "settings.json").write_text('{"model": "opus"}')
    settings = apply_state(profile.settings(home, PORT)).settings
    sent: list[httpx.Request] = []
    provider = _provider(sent)
    svc = build_services(settings, http=provider)
    svc.gateway.client = provider  # nothing leaves this computer
    await svc.db.create_all()
    app = create_app(settings, svc)
    async with _running(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url=f"http://127.0.0.1:{PORT}"
        ) as client:
            key = json.loads((home / "state" / "keys.json").read_text())["operatorKey"]
            yield Desk(
                client,
                app,
                home,
                claude / "settings.json",
                codex / "config.toml",
                sent,
                {"Authorization": f"Bearer {key}"},
            )
    assert (claude / "settings.json").read_text() == '{"model": "opus"}'


def _never(*_: Any) -> None:
    raise pii_files.FetchError("no network in tests")


async def test_a_first_start_protects_what_is_installed(desk: Desk) -> None:
    view = await desk.get("/protection")
    assert view["paused"] is False and view["hide"]["level"] == "light"
    assert view["hide"]["secrets"] is True
    assert [(t["id"], t["choice"], t["state"]) for t in view["tools"]] == [
        ("claude_code", "protect", "connected"),
        ("codex", "protect", "connected"),
        ("gemini_cli", "protect", "absent"),
        ("opencode", "protect", "absent"),
        ("vibe", "protect", "absent"),
    ]
    me = (await desk.client.get("/agent/v1/console/modules", headers=desk.operator)).json()
    assert "gateway" in str(me) and "# evokai desktop: begin" in desk.codex.read_text()


async def test_a_request_hides_the_data_and_the_answer_has_it_back(desk: Desk) -> None:
    r = await desk.ask(f"Write to Mr. Henry Marsh, {MAIL}")
    out = desk.sent[-1]
    body = out.content.decode()
    assert MAIL not in body and "Henry" not in body and "[EMAIL_" in body
    assert out.headers["x-api-key"] == "sk-ant-own"
    assert not [h for h in out.headers if "evokai" in h]
    text = r.json()["content"][0]["text"]
    assert MAIL in text and "Henry Marsh" in text
    assert text.startswith("> 🪄 **Evokai** · 2 ") and "🔒" in text


async def test_the_window_looks_as_the_console_does(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    said: list[dict[str, Any]] = []
    window = service.of(desk.app).window
    monkeypatch.setattr(window, "say", lambda event, **x: said.append({"event": event, **x}))
    code = await desk.client.post("/agent/v1/console/login-code", headers=desk.operator)
    await desk.client.post(
        "/agent/v1/console/login", json={"code": code.json()["code"]}, headers=CONSOLE
    )
    url = "/agent/v1/console/me/preferences"
    await desk.client.put(url, json={"language": "it", "theme": "light"}, headers=CONSOLE)
    await service.of(desk.app).start()  # the next time it opens
    await desk.client.delete(url, headers=CONSOLE)
    looks = [x for x in said if x["event"] == "look"]
    chosen = {"event": "look", "language": "it", "theme": "light"}
    assert looks == [chosen, chosen, {**chosen, "language": "auto", "theme": "system"}]


async def test_the_mark_speaks_the_language_of_the_console(desk: Desk) -> None:
    async def choose(language: str) -> str:
        url = "/agent/v1/console/me/preferences"
        r = await desk.client.put(url, json={"language": language}, headers=CONSOLE)
        assert r.status_code == 200, r.text
        return (await desk.ask(f"In {language or 'none'} to {MAIL}")).json()["content"][0]["text"]

    code = await desk.client.post("/agent/v1/console/login-code", headers=desk.operator)
    entered = await desk.client.post(
        "/agent/v1/console/login", json={"code": code.json()["code"]}, headers=CONSOLE
    )
    assert entered.status_code == 204
    assert "1 dato nascosto" in await choose("it")
    assert "1 dato nascosto" not in await choose("auto")


async def test_the_mark_in_the_answers_is_the_persons_choice(desk: Desk) -> None:
    assert (await desk.get("/protection"))["hide"]["notice"] == "on"
    view = await desk.put("/hide", {"level": "light", "notice": "off"})
    assert view["hide"]["notice"] == "off"
    text = (await desk.ask(f"Now to {MAIL}")).json()["content"][0]["text"]
    assert MAIL in text and "Evokai" not in text
    # Another choice of the page leaves it as it is.
    view = await desk.put("/hide", {"level": "basic"})
    assert view["hide"]["notice"] == "off"
    # What a version before 0.23 saved.
    for old in ("mark", "full"):
        view = await desk.put("/hide", {"level": "light", "notice": old})
        assert view["hide"]["notice"] == "on"
    await desk.put("/hide", {"level": "light", "notice": "loud"}, status=400)


async def test_block_let_through_and_protect_again(desk: Desk) -> None:
    view = await desk.put("/tools/claude_code", {"choice": "block"})
    assert desk.tool(view, "claude_code")["choice"] == "block"
    r = await desk.ask("hello")
    assert r.status_code == 451 and "you blocked this tool" in r.text and not desk.sent
    view = await desk.put("/tools/claude_code", {"choice": "pass"})
    assert desk.tool(view, "claude_code")["state"] == "disconnected"
    assert desk.claude.read_text() == '{"model": "opus"}'
    await desk.put("/tools/claude_code", {"choice": "protect"})
    assert (await desk.ask("hello")).status_code == 200
    await desk.put("/tools/word", {"choice": "pass"}, status=400)


async def test_a_pause_disconnects_and_lets_open_sessions_through(desk: Desk) -> None:
    connected = desk.claude.read_text()
    view = await desk.put("/pause", {"paused": True, "minutes": 15})
    assert view["paused"] and view["pausedUntil"] > time.time() + 800
    assert desk.claude.read_text() == '{"model": "opus"}'
    # A session that was already open keeps the address it started with.
    restored = desk.claude.read_text()
    desk.claude.write_text(connected)
    assert (await desk.ask(f"to {MAIL}")).status_code == 200
    assert MAIL in desk.sent[-1].content.decode()
    desk.claude.write_text(restored)
    view = await desk.put("/pause", {"paused": False})
    assert not view["paused"] and desk.claude.read_text() == connected


async def test_a_pause_ends_by_itself(desk: Desk) -> None:
    desktop = service.of(desk.app)
    await desktop._save(paused_until=time.time() + 0.05)
    await desktop.apply()
    assert desk.claude.read_text() == '{"model": "opus"}'
    for _ in range(100):
        await asyncio.sleep(0.02)
        if "ANTHROPIC_BASE_URL" in desk.claude.read_text():
            break
    assert not (await desk.get("/protection"))["paused"]


async def test_what_to_hide_is_followed_at_once(desk: Desk) -> None:
    view = await desk.put("/hide", {"level": "off", "secrets": False})
    assert view["hide"]["level"] == "off" and not view["hide"]["secrets"]
    await desk.ask(f"to {MAIL}")
    assert MAIL in desk.sent[-1].content.decode()
    await desk.put("/hide", {"level": "light", "types": ["person_name"]})
    await desk.put("/words", {"hide": [], "never": ["Henry Marsh"]})
    await desk.ask("Write to Mr. Henry Marsh and to Mr. Peter Cole")
    body = desk.sent[-1].content.decode()
    assert "Henry Marsh" in body and "Cole" not in body
    await desk.put("/hide", {"level": "light", "types": ["shoe_size"]}, status=400)


async def test_strong_stays_light_until_its_model_is_there(desk: Desk) -> None:
    await desk.put("/hide", {"level": "strong"})
    task = service.of(desk.app).fetching.task
    assert task is not None
    await task
    hide = (await desk.get("/protection"))["hide"]
    assert (hide["level"], hide["active"]) == ("strong", "light")
    assert hide["model"]["ready"] is False and "no network" in hide["model"]["error"]
    await desk.ask(f"to {MAIL}")
    assert MAIL not in desk.sent[-1].content.decode()


async def test_the_sample_shows_what_an_ai_reads_and_keeps_nothing(desk: Desk) -> None:
    r = await desk.client.post(
        "/agent/v1/desktop/sample", headers=desk.operator, json={"text": f"Mail {MAIL}"}
    )
    assert "[EMAIL_" in r.json()["text"] and r.json()["counts"] == {"email": 1}
    assert not desk.sent and (await desk.get("/activity"))["totals"]["hidden"] == 0


async def test_the_activity_counts_and_never_repeats_a_text(desk: Desk) -> None:
    await desk.ask(f"Write to {MAIL}")
    await desk.put("/tools/claude_code", {"choice": "block"})
    await desk.ask("hello")
    for _ in range(100):
        a = await desk.get("/activity?days=7")
        if a["totals"] == {"requests": 2, "hidden": 1, "blocked": 1, "stopped": 0}:
            break
        await asyncio.sleep(0.02)
    assert a["totals"] == {"requests": 2, "hidden": 1, "blocked": 1, "stopped": 0}
    assert len(a["byDay"]) == 7 and a["hidden"] == [{"type": "email", "count": 1}]
    assert a["byTool"][0]["name"] == "Claude Code" and MAIL not in json.dumps(a)
    assert {x["kind"] for x in a["recent"]} == {"hidden", "blocked"}
    r = await desk.client.delete("/agent/v1/desktop/activity", headers=desk.operator)
    assert r.json()["deleted"] >= 2
    assert (await desk.get("/activity"))["totals"]["requests"] == 0


async def test_only_this_computer_and_its_person(desk: Desk) -> None:
    door = "/agent/v1/desktop/protection"
    assert (await desk.client.get(door)).status_code == 401
    r = await desk.client.get(door, headers={**desk.operator, "host": "evil.example"})
    assert r.status_code == 421
    assert (await desk.client.get("/agent/v1/desktop/status")).json()["desktop"] is True
    assert (await desk.client.get("/agent/v1/console/sso")).json()["desktop"] is True
    code = await desk.client.post("/agent/v1/console/login-code", headers=desk.operator)
    await desk.client.post(
        "/agent/v1/console/login",
        json={"code": code.json()["code"]},
        headers=CONSOLE,
    )
    me = "/agent/v1/console/me"
    assert (await desk.client.get(me, headers=CONSOLE)).json()["desktop"] is True
    # The cookie alone reaches every other port of this computer: it opens nothing.
    for other in ({}, {"X-Evokai-Console": "1"}, {"X-Evokai-Console": "other" * 8}):
        assert (await desk.client.get(me, headers=other)).status_code in {401, 403}


async def test_restore_puts_the_tools_back_after_a_crash(desk: Desk) -> None:
    assert (await desk.get("/protection"))["tools"]
    before = desk.claude.read_text()
    assert restore(desk.home) == ["claude_code", "codex"]
    assert desk.claude.read_text() == '{"model": "opus"}'
    desk.claude.write_text(before)


def test_the_wording_is_in_both_languages() -> None:
    assert set(PERSONAL["en"]) == set(PERSONAL["it"])


async def test_the_program_page_asks_the_window(desk: Desk) -> None:
    page = await desk.get("/program")
    assert page["window"] is False and page["folder"] == str(desk.home)
    assert (await desk.put("/program", {"autostart": True}, status=409))["error"] == "no_window"

    said: list[dict[str, Any]] = []
    window = service.of(desk.app).window

    class Pipe(io.StringIO):
        def write(self, text: str) -> int:
            said.append(json.loads(text))
            if "set" in said[-1]:
                window.program = {**window.program, **said[-1]["set"]}
            return len(text)

    window.out = Pipe()
    page = await desk.put("/program", {"updates": "ask"})
    assert page["window"] is True and page["updates"] == "ask"
    r = await desk.client.post("/agent/v1/desktop/program/check", headers=desk.operator)
    assert r.status_code == 200 and said[-1] == {"event": "ask", "do": "check"}
    await desk.put("/pause", {"paused": True})
    assert said[-1] == {
        "event": "state",
        "paused": True,
        "until": None,
        "protected": [],
        "locked": False,
    }
    service.of(desk.app).hear({"do": "resume"})
    for _ in range(100):
        await asyncio.sleep(0.02)
        if said[-1].get("protected"):
            break
    assert said[-1]["protected"] == ["claude_code", "codex"]


KEY = "AKIA" + "ABCDEFGHIJKLMNOP"


def _window(desk: Desk, monkeypatch: pytest.MonkeyPatch, *answers: dict[str, Any]) -> list[Any]:
    """A window that answers each question in turn, and closes over the pipe as the real one."""
    mine = service.of(desk.app)
    left, said = list(answers), []

    def say(event: str, **values: Any) -> None:
        said.append((event, values))
        if event == "decide" and left:
            mine.hear({"do": "decide", "id": values["id"], **left.pop(0)})

    monkeypatch.setattr(mine.window, "out", io.StringIO())
    monkeypatch.setattr(mine.asking, "say", say)
    return said


async def _topic(desk: Desk) -> None:
    rule = {"controls": {"scope": "enforce"}, "topics": ["project falcon"]}
    await desk.put("/rules/all", rule)


async def test_the_window_decides_on_a_stopped_message(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _topic(desk)
    said = _window(desk, monkeypatch, {"answer": "send"}, {"answer": "stop"})
    assert (await desk.ask("about project falcon")).status_code == 200
    asked = said[0][1]
    assert (asked["control"], asked["tool"], asked["detail"]) == (
        "scope",
        "Claude Code",
        "project falcon",
    )
    assert not asked["lasting"] and [e for e, _ in said] == ["decide", "decided"]
    sent = [r for r in (await desk.get("/activity"))["recent"] if r["kind"] == "sent"]
    assert [r["control"] for r in sent] == ["scope"]


async def test_nobody_answers_and_it_stays_stopped(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _topic(desk)
    said = _window(desk, monkeypatch)
    service.of(desk.app).asking.seconds = 0.2
    both = await asyncio.gather(desk.ask("project falcon"), desk.ask("project falcon"))
    assert [r.status_code for r in both] == [451, 451] and not desk.sent
    assert [e for e, _ in said] == ["decide", "decided"]  # one question for the two
    # The tool tries again: the person is not asked twice in a row.
    assert (await desk.ask("project falcon")).status_code == 451 and len(said) == 2
    # Another message is another question.
    monkeypatch.setattr(ask, "ASIDE_SECONDS", 0)
    service.of(desk.app).asking._refused.clear()
    for _ in range(2):
        assert (await desk.ask("project falcon")).status_code == 451 and len(said) == 4
    assert (await desk.ask("is project falcon late?")).status_code == 451 and len(said) == 6
    # Told not to ask, it does not.
    view = await desk.put("/decide", {"when": "never"})
    assert view["decide"]["on"] is False and view["decide"]["when"] == "never"
    assert (await desk.ask("the project falcon plan")).status_code == 451 and len(said) == 6


async def test_without_a_window_nobody_is_asked(desk: Desk) -> None:
    await _topic(desk)
    start = time.monotonic()
    assert (await desk.ask("about project falcon")).status_code == 451
    assert time.monotonic() - start < 5
    assert (await desk.get("/protection"))["decide"]["window"] is False


async def test_a_hidden_value_can_go_as_it_is_from_now_on(desk: Desk) -> None:
    await desk.ask(f"the key is {KEY}")
    assert KEY.encode() not in desk.sent[-1].content
    row = next(r for r in (await desk.get("/activity"))["recent"] if r["kind"] == "hidden")
    [name] = row["names"]
    assert name.startswith("[AWS_ACCESS_KEY_") and KEY not in json.dumps(row)
    decided = await desk.put("/sent", {"name": name, "on": True})
    assert [s["name"] for s in decided["sent"]] == [name]
    await desk.ask(f"again {KEY}")
    assert KEY.encode() in desk.sent[-1].content
    assert not (await desk.put("/sent", {"name": name, "on": False}))["sent"]
    await desk.ask(f"and again {KEY}")
    assert KEY.encode() not in desk.sent[-1].content
    await desk.put("/sent", {"name": KEY, "on": True}, 400)


def test_the_window_closing_stops_the_service() -> None:
    heard: list[dict[str, Any]] = []
    stopped = threading.Event()
    window = Window()
    lines = '{"do": "pause", "minutes": 15}\nnot json\n[]\n{"program": {"version": "1", "x": 2}}\n'
    window.listen(io.StringIO(lines), heard.append, stopped.set)
    assert stopped.wait(5)
    assert heard[0] == {"do": "pause", "minutes": 15} and window.program == {"version": "1"}


def _notes(home: Path) -> list[str]:
    with contextlib.closing(sqlite3.connect(home / data.DATABASE)) as db:
        return [x for (x,) in db.execute("select t from notes")]


def _note(home: Path, text: str) -> None:
    with contextlib.closing(sqlite3.connect(home / data.DATABASE)) as db:
        db.execute("create table if not exists notes (t text)")
        db.execute("insert into notes values (?)", (text,))
        db.commit()


def test_a_version_that_fails_gives_the_data_back(tmp_path: Path) -> None:
    assert data.prepare(tmp_path, "1.0.0") == "new"
    _note(tmp_path, "mine")
    data.settled(tmp_path)
    assert data.prepare(tmp_path, "1.0.0") == "same"
    assert data.prepare(tmp_path, "1.1.0") == "copied"
    _note(tmp_path, "half migrated")
    assert data.prepare(tmp_path, "1.0.0") == "restored"
    assert _notes(tmp_path) == ["mine"]
    # What the failed version left is set aside, not lost.
    assert (tmp_path / "backups" / "data-1.1.0.db").exists()
    assert data.prepare(tmp_path, "1.1.1") == "copied" and _notes(tmp_path) == ["mine"]


def test_going_back_between_two_trial_versions_gives_the_data_back(tmp_path: Path) -> None:
    data.prepare(tmp_path, "1.0.0-rc.1")
    _note(tmp_path, "mine")
    assert data.prepare(tmp_path, "1.0.0-rc.2") == "copied"
    _note(tmp_path, "half migrated")
    assert data.prepare(tmp_path, "1.0.0-rc.1") == "restored" and _notes(tmp_path) == ["mine"]


async def test_settings_nobody_foresaw_do_not_stop_the_other_tool(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("unforeseen")

    desktop = desk.app.state.desktop
    monkeypatch.setattr(desktop.tools["codex"], "connect", broken)
    await desktop.apply()
    assert "codex" in desktop.problems and desktop.tools["claude_code"].state() == "connected"


def test_the_key_is_given_only_to_this_persons_service(tmp_path: Path) -> None:
    got: list[str | None] = []

    class Stranger(BaseHTTPRequestHandler):
        def _any(self) -> None:
            got.append(self.headers["authorization"])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"code": "x", "proof": "guess"}')

        do_GET = do_POST = _any

        def log_message(self, format: str, *args: Any) -> None: ...

    server = HTTPServer(("127.0.0.1", 0), Stranger)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        (tmp_path / "state").mkdir()
        (tmp_path / "state" / "keys.json").write_text('{"operatorKey": "evk_op_x"}')
        profile.write(tmp_path, port=server.server_address[1])
        with pytest.raises(RuntimeError):
            command.link(tmp_path)
    finally:
        server.shutdown()
        server.server_close()
    assert got == [None]


# The other controls


async def test_controls_and_instructions_for_every_tool_or_for_one(desk: Desk) -> None:
    view = await desk.get("/protection")
    every = view["rules"]["all"]
    assert set(every["controls"].values()) == {"off", "monitor"}
    assert every["controls"]["tools.policy"] == every["controls"]["scope"] == "off"
    assert view["rules"]["tools"]["codex"] == {}

    view = await desk.put(
        "/rules/all",
        {
            "controls": {"tools.policy": "monitor", "scope": "enforce"},
            "commands": [" *.env ", "", "*.env", "git push --force*"],
            "topics": ["project falcon"],
            "instructions": "Answer briefly.",
        },
    )
    assert view["rules"]["all"]["commands"] == ["*.env", "git push --force*"]
    assert view["hide"]["level"] == "light", "what is hidden has not changed"
    await desk.ask("hello")
    assert b"Answer briefly." in desk.sent[-1].content
    refused = await desk.ask("tell me about Project Falcon")
    assert refused.status_code == 451

    own = {"controls": {"scope": "off"}, "instructions": "", "level": "off"}
    view = await desk.put("/rules/claude_code", own)
    assert view["rules"]["tools"]["claude_code"] == own
    assert (await desk.ask(f"project falcon, {MAIL}")).status_code == 200
    assert b"Answer briefly." not in desk.sent[-1].content
    assert MAIL.encode() in desk.sent[-1].content
    # What is left out goes back to what holds for every tool.
    view = await desk.put("/rules/claude_code", {"instructions": "In French."})
    assert view["rules"]["tools"]["claude_code"] == {"instructions": "In French."}
    assert (await desk.ask("project falcon")).status_code == 451
    await desk.ask(f"hello {MAIL}")
    assert b"In French." in desk.sent[-1].content and MAIL.encode() not in desk.sent[-1].content
    assert (await desk.put("/rules/claude_code", {}))["rules"]["tools"]["claude_code"] == {}


async def test_a_rule_that_cannot_hold_is_refused(desk: Desk) -> None:
    assert (await desk.put("/rules/nothing", {}, 400))["error"] == "unknown_tool"
    assert (await desk.put("/rules/codex", {"level": "strong"}, 400))["error"] == "model_missing"
    for body in ({"controls": {"memory.write": "enforce"}}, {"controls": {"scope": "maybe"}}):
        await desk.put("/rules/all", body, 400)


async def test_the_supervisors_model_is_local_or_on_the_persons_key(desk: Desk) -> None:
    calls: list[httpx.Request] = []

    async def models(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.port == 1234:
            raise httpx.ConnectError("closed")
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "small"}]})
        if "refused" in (await request.aread()).decode():
            return httpx.Response(401)
        text = '{"stop": true, "reason": "It rewrites the history."}'
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    boss = desk.app.state.desktop.judge
    boss.client = boss.near = httpx.AsyncClient(transport=httpx.MockTransport(models))
    v = await desk.get("/supervisor")
    assert [(x["id"], x["running"], x["models"]) for x in v["local"]] == [
        ("ollama", True, ["small"]),
        ("lmstudio", False, []),
    ]
    assert not any(x["key"] for x in v["providers"])

    async def attempt(model: str) -> dict[str, Any]:
        body = {
            "supervisor": {"mode": "enforce", "model": model, "rules": "Keep the history."},
            "command": "git push --force",
        }
        path = "/agent/v1/desktop/supervisor/try"
        return (await desk.client.post(path, headers=desk.operator, json=body)).json()

    assert (await attempt("ollama:small"))["stop"] is True
    assert "Keep the history." in calls[-1].content.decode()
    assert calls[-1].url == "http://127.0.0.1:11434/v1/chat/completions"
    assert await attempt("openai:gpt") == {"error": "key"}
    v = await desk.put("/supervisor/keys/openai", {"key": " sk-own "})
    assert [x["id"] for x in v["providers"] if x["key"]] == ["openai"] and "sk-own" not in str(v)
    assert (await attempt("openai:gpt"))["reason"] == "It rewrites the history."
    assert calls[-1].headers["authorization"] == "Bearer sk-own"
    assert await attempt("openai:refused") == {"error": "refused"}
    assert await attempt("lmstudio:x") == {"error": "offline"}
    await desk.put("/supervisor/keys/openai", {"key": ""})
    assert await attempt("openai:gpt") == {"error": "key"}
    await desk.put("/supervisor/keys/nobody", {"key": "x"}, 400)

    # One tool can have its own, and the way back is to leave it out.
    all_ = {"supervisor": {"mode": "monitor", "model": "ollama:small"}}
    v = await desk.put("/rules/all", all_)
    assert v["rules"]["all"]["supervisor"]["model"] == "ollama:small"
    v = await desk.put("/rules/codex", {"supervisor": {"mode": "enforce"}})
    assert v["rules"]["tools"]["codex"] == {"supervisor": {"mode": "enforce"}}
    v = await desk.put("/rules/codex", {})
    assert v["rules"]["tools"]["codex"] == {}


async def test_the_activity_names_the_supervisor(desk: Desk) -> None:
    gw = await desk.app.state.desktop.gateway_id()
    details = {"provider": "anthropic", "surface": "cli"}
    row = {"application_id": gw, "control": "supervisor", "rule": "stopped", "details": details}
    row |= {"mode": "enforce", "severity": "medium"}
    await desk.app.state.services.guard.store_events([
        {**row, "action": "blocked"},
        {**row, "action": "logged"},
    ])
    a = await desk.get("/activity")
    assert a["totals"]["stopped"] == 1
    assert sorted((x["kind"], x["control"]) for x in a["recent"]) == [
        ("noted", "supervisor"),
        ("stopped", "supervisor"),
    ]


async def test_claude_code_shows_the_marks_while_they_are_on(desk: Desk) -> None:
    path = desk.claude

    def loaded() -> str | None:
        return json.loads(path.read_text())["env"].get("CLAUDE_CODE_PLUGIN_DIRS")

    folder = desk.home / "evokai-in-claude-code"
    assert loaded() == str(folder)
    assert json.loads((folder / ".claude-plugin" / "plugin.json").read_text())["name"] == "evokai"
    off = {"level": "light", "secrets": True, "types": None, "notice": "off"}
    await desk.put("/hide", off)
    assert loaded() is None
    # A folder of the person's own stays.
    said = json.loads(path.read_text())
    said["env"]["CLAUDE_CODE_PLUGIN_DIRS"] = "/home/ada/mine"
    path.write_text(json.dumps(said))
    await desk.put("/hide", {**off, "notice": "on"})
    assert loaded() == os.pathsep.join(["/home/ada/mine", str(folder)])
    await desk.put("/tools/claude_code", {"choice": "pass"})
    assert json.loads(path.read_text())["env"] == {"CLAUDE_CODE_PLUGIN_DIRS": "/home/ada/mine"}
    path.write_text('{"model": "opus"}')


async def test_a_question_nobody_saw_is_not_a_no() -> None:
    said: list[str] = []
    asking = ask.Asking(lambda event, **_: said.append(event), lambda: True)
    asking.seconds = 0.3
    first, second = Question("scope", "codex", ("a",)), Question("scope", "codex", ("b",))
    one = asyncio.create_task(asking.ask(first))
    await asyncio.sleep(0.05)
    assert (await asking.ask(second)).do == "stop" and (await one).do == "stop"
    assert said.count("decide") == 1
    assert (await asking.ask(second)).do == "stop" and said.count("decide") == 2
    assert (await asking.ask(second)).do == "stop" and said.count("decide") == 2
    late = Question("scope", "codex", ("c",), by=time.monotonic() - 1)
    assert (await asking.ask(late)).do == "stop" and said.count("decide") == 2


async def test_a_usual_type_can_go_as_it_is(desk: Desk) -> None:
    view = await desk.get("/protection")
    phone, mail = "+39 333 " + "5550123", "ada@" + "example.com"
    assert "phone" in view["hide"]["basic"] and view["hide"]["allow"] == []
    for level in ("basic", "light"):
        body = {"level": level, "secrets": True, "allow": ["phone"]}
        assert (await desk.put("/hide", body))["hide"]["allow"] == ["phone"]
        await desk.ask(f"call {phone}, write to {mail}")
        gone = desk.sent[-1].content.decode()
        assert phone in gone and mail not in gone, level
    # Left out, it stays; a type that does not exist is refused.
    assert (await desk.put("/hide", {"level": "basic"}))["hide"]["allow"] == ["phone"]
    assert (await desk.put("/hide", {"level": "basic", "allow": ["x"]}, status=400))["error"]


async def test_an_old_setting_is_taken_out_when_the_person_says_so(desk: Desk) -> None:
    desk.codex.write_text(
        'model_provider = "relay"\n[model_providers.relay]\nbase_url = "https://relay.example.com/v1"\n'
    )
    view = await desk.put("/tools/codex", {"choice": "protect"})
    tool = desk.tool(view, "codex")
    assert tool["state"] == "other"
    assert tool["fix"]["proxy"] == "relay.example.com" and tool["fix"]["admin"] is False
    assert desk.codex.read_text().startswith('model_provider = "relay"')  # nothing before the yes
    r = await desk.client.post("/agent/v1/desktop/tools/codex/fix", json={}, headers=desk.operator)
    assert r.status_code == 200, r.text
    assert 'model_provider = "relay"' in Path(r.json()["copy"]).read_text()
    tool = desk.tool(r.json()["protection"], "codex")
    assert (tool["state"], tool["fix"]) == ("connected", None)
    r = await desk.client.post("/agent/v1/desktop/tools/codex/fix", json={}, headers=desk.operator)
    assert (r.status_code, r.json()["error"]) == (409, "nothing_wrong")


async def test_one_choice_for_all_the_places_of_an_ai(desk: Desk) -> None:
    view = await desk.put("/tools", {"tools": {"claude_code": "block", "claude": "block"}})
    assert desk.tool(view, "claude_code")["choice"] == "block"
    assert next(t for t in view["chats"]["tools"] if t["id"] == "claude")["choice"] == "block"
    assert desk.tool(view, "codex")["choice"] == "protect"
    for wrong in ({"nobody": "block"}, {"claude_code": "maybe"}):
        r = await desk.client.put(
            "/agent/v1/desktop/tools", json={"tools": wrong}, headers=desk.operator
        )
        assert r.status_code in {400, 422}, r.text


async def test_an_app_that_does_not_close_is_said(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    for closed, status in ((False, 409), (True, 200)):
        monkeypatch.setattr(repair, "reopen", lambda closed=closed: closed)
        r = await desk.client.post(
            "/agent/v1/desktop/tools/claude/reopen", json={}, headers=desk.operator
        )
        assert r.status_code == status, r.text
