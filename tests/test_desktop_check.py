"""``evokai desktop check``: what would reach the providers, tried without calling any."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from evokai.desktop import check, command, elsewhere, profile, service, system
from evokai.desktop.more_tools import GeminiCli, OpenCode, Vibe
from evokai.desktop.tools import tools
from evokai.gateway import masking, rehearsal
from evokai.guard import pii_files
from tests.test_desktop_chats import (  # ruff: ignore[unused-import] (fixtures)
    Pc,
    computer,
    pc,
)
from tests.test_desktop_company import (  # ruff: ignore[unused-import] (fixtures)
    KEY,
    URL,
    Server,
    acme,
    join_code,
    post,
)
from tests.test_desktop_service import MAIL, Desk, desk  # ruff: ignore[unused-import] (a fixture)

ALL = dict.fromkeys(("person_name", "email", "phone", "iban", "secret"), "hidden")


async def run(desk: Desk) -> dict[str, Any]:  # ruff: ignore[redefined-while-unused]
    return await post(desk, "/check", {})


def rows(said: dict[str, Any]) -> dict[str, tuple[str, str]]:
    return {r["id"]: (r["status"], r["reason"]) for r in (*said["tools"], *said["chats"]["tools"])}


def row(said: dict[str, Any], tool: str) -> dict[str, Any]:
    return next(r for r in (*said["tools"], *said["chats"]["tools"]) if r["id"] == tool)


async def test_every_tool_goes_its_own_way_and_no_provider_is_called(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    own = service.of(desk.app)
    env = {"XDG_CONFIG_HOME": str(tmp_path / "c"), "XDG_DATA_HOME": str(tmp_path / "d")}
    for name in ("ANTHROPIC", "OPENAI", "GEMINI", "MISTRAL"):
        env[f"{name}_API_KEY"] = "own-key-of-the-person"
    (tmp_path / "c" / "opencode").mkdir(parents=True)
    (tmp_path / "g" / ".gemini").mkdir(parents=True)
    login = {"security": {"auth": {"selectedType": "gemini-api-key"}}}
    (tmp_path / "g" / ".gemini" / "settings.json").write_text(json.dumps(login))
    (tmp_path / "v").mkdir()
    own.tools |= {
        "opencode": OpenCode(env),
        "gemini_cli": GeminiCli({"GEMINI_CLI_HOME": str(tmp_path / "g")}),
        "vibe": Vibe({"VIBE_HOME": str(tmp_path / "v")}),
    }
    await own.apply()
    said = await run(desk)
    assert rows(said) == dict.fromkeys(
        ("claude_code", "codex", "gemini_cli", "opencode", "vibe"), ("protected", "")
    )
    assert said["ok"] is True and said["running"] is True and said["paused"] is False
    for r in said["tools"]:
        assert r["received"] == said["written"] != r["sent"]
        assert {k for k, v in r["kinds"].items() if v == "hidden"} >= set(ALL) - {"person_name"}
        assert len(masking.TOKEN.findall(r["sent"])) >= 4
    # Nothing left this computer, nothing was recorded, nobody's limits moved.
    assert desk.sent == []
    await own.svc.gateway.idle()
    seen = await desk.get("/activity")
    assert set(seen["totals"].values()) == {0} and seen["recent"] == []
    assert "own-key-of-the-person" not in json.dumps(said)
    assert check.VALUES["email"] not in caplog.text and own.key not in json.dumps(said)
    # The tools' own requests go on to the provider, before and after.
    await desk.ask(f"write to {MAIL}")
    assert len(desk.sent) == 1 and MAIL.encode() not in desk.sent[0].content


async def test_what_the_choices_leave_is_told_apart_from_a_leak(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put("/hide", {"level": "off", "secrets": True})
    said = await run(desk)
    assert said["ok"] is True
    assert row(said, "codex")["kinds"] == {**dict.fromkeys(ALL, "not_chosen"), "secret": "hidden"}
    await desk.put("/hide", {"level": "off", "secrets": False})
    said = await run(desk)
    assert said["ok"] is False
    assert set(rows(said).values()) == {("not_protected", "nothing_hidden")}
    assert row(said, "codex")["sent"] == said["written"]


async def test_a_value_that_gets_through_is_a_failure(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_: Any, **__: Any) -> masking.Masked:  # ruff: ignore[unused-async]
        return masking.Masked(None, {}, {})

    monkeypatch.setattr(masking, "mask", broken)
    said = await run(desk)
    assert said["ok"] is False
    assert rows(said)["claude_code"] == ("not_protected", "seen")
    assert row(said, "claude_code")["kinds"]["email"] == "seen"
    assert "NOT PROTECTED, the provider would read data" in check.text(said)


async def test_a_tool_that_is_not_connected_is_said(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put("/tools/codex", {"choice": "pass"})
    said = await run(desk)
    assert said["ok"] is False and rows(said) == {
        "claude_code": ("protected", ""),
        "codex": ("not_protected", "let_through"),
    }
    await desk.put("/tools/codex", {"choice": "protect"})
    # Its settings changed by hand since: another address, no address, another instance's port.
    before = desk.claude.read_text()
    desk.claude.write_text('{"env": {"ANTHROPIC_BASE_URL": "https://proxy.example"}}')
    assert rows(await run(desk))["claude_code"] == ("not_protected", "other_address")
    desk.claude.write_text("{}")
    assert rows(await run(desk))["claude_code"] == ("not_protected", "not_connected")
    desk.claude.write_text(before.replace(":18787/", ":18999/"))
    assert rows(await run(desk))["claude_code"] == ("not_protected", "other_address")
    desk.claude.write_text("{")
    assert rows(await run(desk))["claude_code"] == ("not_protected", "unreadable")
    desk.claude.write_text(before.replace("x-evokai-key: evk", "x-evokai-key: old"))
    said = await run(desk)
    assert rows(said)["claude_code"] == ("not_protected", "error")
    assert "HTTP 401" in check.text(said)
    desk.claude.write_text(before)
    await desk.put("/pause", {"paused": True, "minutes": 5})
    said = await run(desk)
    assert said["paused"] is True and set(rows(said).values()) == {("not_protected", "paused")}
    assert desk.sent == []


async def test_a_blocked_tool_sends_nothing(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put("/tools/codex", {"choice": "block"})
    said = await run(desk)
    assert said["ok"] is True and row(said, "codex")["status"] == "stopped"
    assert row(said, "codex")["sent"] is None and row(said, "codex")["detail"]


async def test_the_persons_words_are_tried_and_never_told(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put("/words", {"hide": ["Progetto Aurora", "Falconara"], "never": []})
    said = await run(desk)
    assert said["ok"] is True and row(said, "codex")["words"] == {"tried": 2, "seen": 0}
    for shown in (json.dumps(said), check.text(said)):
        assert "Aurora" not in shown and "Falconara" not in shown


async def test_words_of_the_request_itself_are_not_a_leak(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put("/words", {"hide": ["user", "content", "model", "Aurora"], "never": []})
    said = await run(desk)
    assert said["ok"] is True and row(said, "codex")["words"] == {"tried": 4, "seen": 0}


async def test_a_login_that_goes_straight_to_the_provider_is_not_protected(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    codex = service.of(desk.app).tools["codex"]
    monkeypatch.setattr(type(codex), "notes", lambda _: ["voice"], raising=False)
    said = await run(desk)
    assert said["ok"] is True and row(said, "codex")["outside"] == ["voice"]
    assert "Outside Evokai: its voice mode is not read" in check.text(said)
    monkeypatch.setattr(type(codex), "notes", lambda _: ["chatgpt_login"], raising=False)
    said = await run(desk)
    assert said["ok"] is False and rows(said)["codex"] == ("not_protected", "chatgpt_login")
    assert "Codex: NOT PROTECTED, the messages of its ChatGPT login" in check.text(said)


async def test_pictures_nobody_can_read_yet_are_not_protected(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    own = service.of(desk.app)
    gw = await own._gateway()
    security = json.loads(json.dumps(gw.security))
    security["pii"]["model"]["pictures"] = True

    async def keep(unread: str) -> dict[str, Any]:
        security["modes"]["input.unread"] = unread
        await desk.app.state.services.store.applications.update(gw.id, by="t", security=security)
        desk.app.state.services.gateway.forget(gw.id)
        return await run(desk)

    said = await keep("monitor")
    assert said["ok"] is False
    assert set(rows(said).values()) == {("not_protected", "pictures_missing")}
    assert (await keep("enforce"))["ok"] is True  # a picture not read does not go
    desk.app.state.services.guard.pictures.use(lambda: None)
    assert (await keep("monitor"))["ok"] is True


async def test_strong_without_its_model_is_not_yet_what_was_chosen(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    await desk.put("/hide", {"level": "strong"})
    assert not pii_files.present(service.of(desk.app).model)
    said = await run(desk)
    assert said["ok"] is False
    assert set(rows(said).values()) == {("not_protected", "model_missing")}


async def test_a_company_that_refuses_stops_the_message(desk: Desk, acme: Server) -> None:  # ruff: ignore[redefined-while-unused]
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    said = await run(desk)
    assert said["company"] is True and rows(said)["claude_code"][0] == "stopped"
    await desk.app.state.desktop.company.pulse()
    assert not [r for got in acme.got for r in got["rows"]]  # the company hears of no request


async def test_nobody_else_may_ask(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    door = "/agent/v1/desktop/check"
    assert (await desk.client.post(door)).status_code == 401
    key = {"authorization": f"Bearer {service.of(desk.app).key}"}
    assert (await desk.client.post(door, headers=key)).status_code == 401


async def test_the_chats_too(pc: Pc, monkeypatch: pytest.MonkeyPatch) -> None:  # ruff: ignore[redefined-while-unused]
    monkeypatch.setattr(type(pc.computer), "pointed", lambda c: c.url is not None, raising=False)
    said = await run(pc.desk)
    bad = [r for r in (*said["tools"], *said["chats"]["tools"]) if r["status"] not in check.FINE]
    assert (bad, said["ok"], said["chats"]["problem"]) == ([], True, "")
    assert {r["id"] for r in said["chats"]["tools"]} == set(service.CHATS)
    assert {row(said, t)["status"] for t in ("claude", "chatgpt", "kiro")} == {"protected"}
    assert row(said, "claude")["sent"].startswith("My name is")
    assert pc.up.seen == [] and pc.desk.sent == []
    chats = service.of(pc.desk.app).chats
    assert chats is not None and chats.proxy is not None
    assert not chats.proxy.values  # the invented data is forgotten
    pc.computer.url = None  # somebody changed the network's settings
    said = await run(pc.desk)
    assert said["ok"] is False and said["chats"]["problem"] == "network"
    assert "the chats" in check.text(said).splitlines()[-1]
    await pc.desk.put("/tools/chatgpt", {"choice": "pass"})
    assert rows(await run(pc.desk))["chatgpt"] == ("not_protected", "let_through")


async def test_an_app_sent_elsewhere_is_not_protected(
    pc: Pc,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(type(pc.computer), "pointed", lambda c: c.url is not None, raising=False)
    found = elsewhere.Bypass("managed", "egressProxyUrl", "/etc/x", "proxy.example")
    monkeypatch.setattr(elsewhere, "claude", lambda *_, **__: found)
    said = await run(pc.desk)
    assert rows(said)["claude"] == ("not_protected", "elsewhere") and said["ok"] is False
    assert rows(said)["chatgpt"][0] == "protected"


async def test_a_rehearsal_ends_with_its_block() -> None:
    async with rehearsal.rehearse() as stage:
        assert rehearsal.on() and rehearsal.client() is stage.client
        body = rehearsal.message("/v1/messages", "m", "hello")
        r = await stage.client.post("https://api.example/v1/messages", json=body)
        assert rehearsal.read(r.json()) == "hello" and len(stage.received) == 1
    assert not rehearsal.on() and rehearsal.client() is None and stage.client.is_closed


def _args(**more: Any) -> argparse.Namespace:
    return argparse.Namespace(**{"action": "check", "json": False, "window": False, **more})


def test_the_command_says_so_with_its_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(profile, "folder", lambda: tmp_path / "home")
    assert command.run(_args(json=True)) == 1  # nothing is running
    assert json.loads(capsys.readouterr().out) == {"ok": False, "running": False}
    assert command.run(_args()) == 1
    assert "not running: nothing is protected" in capsys.readouterr().out
    chats = {"on": False, "problem": "", "tools": []}
    said = {"ok": True, "running": True, "written": "x", "tools": [], "chats": chats}
    asked = []

    def call(url: str, **more: Any) -> dict[str, Any]:
        asked.append((url, more))
        return said

    monkeypatch.setattr(command, "_found", lambda _: ("http://127.0.0.1:1/agent", "key"))
    monkeypatch.setattr(command, "_call", call)
    assert command.run(_args()) == 0
    assert "No AI provider was called." in capsys.readouterr().out
    assert asked[0][0] == "http://127.0.0.1:1/agent/v1/desktop/check"
    said["ok"] = False
    assert command.run(_args(json=True)) == 1
    assert json.loads(capsys.readouterr().out) == said
    monkeypatch.setattr(command, "_call", lambda *_, **__: (_ for _ in ()).throw(OSError("slow")))
    assert command.run(_args(json=True)) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "slow"


@pytest.mark.parametrize(
    ("mode", "url", "expected"),
    [
        ("auto", "http://127.0.0.1:18787/agent/v1/desktop/proxy.pac?v=1", True),
        ("none", "http://127.0.0.1:18787/agent/v1/desktop/proxy.pac?v=1", False),
        ("auto", "http://proxy.example/x.pac", False),
    ],
)
def test_where_the_network_points(
    monkeypatch: pytest.MonkeyPatch, mode: str, url: str, *, expected: bool
) -> None:
    monkeypatch.setattr(system.Gnome, "current", lambda _: {"mode": mode, "url": url})
    assert system.Gnome().pointed() is expected


def test_every_tool_says_where_it_sends(tmp_path: Path) -> None:
    for tool in tools({"HOME": str(tmp_path)}).values():
        assert callable(tool.calls)
