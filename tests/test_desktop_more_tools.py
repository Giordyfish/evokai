"""Connecting OpenCode, Gemini CLI and Mistral Vibe, and putting their settings back."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from evokai.desktop.more_tools import GeminiCli, OpenCode, Vibe
from evokai.desktop.tools import Door, ToolError

DOOR = Door("http://127.0.0.1:18787/agent", "evk_gw_test")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("shutil.which", lambda _: None)
    return tmp_path


def _opencode(home: Path, logins: dict[str, str], **env: str) -> OpenCode:
    auth = home / "data" / "opencode" / "auth.json"
    auth.parent.mkdir(parents=True, exist_ok=True)
    auth.write_text(json.dumps({k: {"type": v, "key": "x"} for k, v in logins.items()}))
    return OpenCode({"XDG_CONFIG_HOME": str(home), "XDG_DATA_HOME": str(home / "data"), **env})


def test_opencode_only_gets_the_providers_with_a_key(home: Path) -> None:
    tool = _opencode(home, {"anthropic": "api", "openai": "oauth"}, GEMINI_API_KEY="x")
    assert tool.state() == "disconnected"
    tool.connect(DOOR)
    assert tool.state() == "connected"
    rows = json.loads(tool.path.read_text())["provider"]
    assert set(rows) == {"anthropic", "google"}
    options = rows["anthropic"]["options"]
    assert options["baseURL"] == "http://127.0.0.1:18787/agent/gw/anthropic/v1"
    assert options["headers"]["x-evokai-key"] == DOOR.key
    assert options["headers"]["x-evokai-tool"] == "opencode"
    assert tool.notes() == ["chatgpt_login"]
    assert tool.disconnect()
    assert not tool.path.exists()


def test_opencode_with_a_chatgpt_login_alone_is_not_called_protected(home: Path) -> None:
    tool = _opencode(home, {"openai": "oauth"})
    assert tool.state() == "login"
    assert _opencode(home, {}).state() == "nokey"


def test_opencode_follows_a_change_of_login(home: Path) -> None:
    tool = _opencode(home, {"openai": "api"})
    tool.connect(DOOR)
    tool = _opencode(home, {"openai": "oauth", "mistral": "api"})
    assert tool.state() == "disconnected"
    tool.connect(DOOR)
    assert set(json.loads(tool.path.read_text())["provider"]) == {"mistral"}


@pytest.mark.parametrize(
    "before",
    [
        '{"theme": "x", "list": [1, 2]}',
        '{\n\t"provider": {"openai": {"options": {"headers": {"a": "b"}, "timeout": 5}}}\n}\n',
        '{\r\n  "model": "openai/gpt"\r\n}\r\n',
    ],
)
def test_opencode_gets_its_file_back_byte_for_byte(home: Path, before: str) -> None:
    tool = _opencode(home, {"openai": "api"})
    tool.folder.mkdir(exist_ok=True)
    tool.path.write_bytes(before.encode())
    tool.connect(DOOR, home / "backups")
    tool.connect(DOOR, home / "backups")
    assert tool.state() == "connected"
    assert tool.disconnect(home / "backups")
    assert tool.path.read_bytes() == before.encode()
    assert not tool.disconnect(home / "backups")


def test_opencode_keeps_what_the_person_added_while_connected(home: Path) -> None:
    tool = _opencode(home, {"openai": "api"})
    tool.connect(DOOR, home / "backups")
    data = json.loads(tool.path.read_text())
    data["theme"] = "x"
    tool.path.write_text(json.dumps(data))
    tool.disconnect(home / "backups")
    assert json.loads(tool.path.read_text()) == {"theme": "x"}


def test_opencode_own_addresses_and_comments_are_left_alone(home: Path) -> None:
    tool = _opencode(home, {"openai": "api"})
    tool.folder.mkdir(exist_ok=True)
    own = '{"provider": {"openai": {"options": {"baseURL": "https://llm.example.com"}}}}'
    tool.path.write_text(own)
    assert tool.state() == "other"
    with pytest.raises(ToolError):
        tool.connect(DOOR)
    tool.path.write_text("{ // mine\n}")
    assert tool.state() == "unreadable"
    with pytest.raises(ToolError):
        tool.connect(DOOR)
    assert tool.path.read_text() == "{ // mine\n}"


def _gemini(home: Path, login: str = "gemini-api-key") -> GeminiCli:
    folder = home / ".gemini"
    folder.mkdir(exist_ok=True)
    settings = {"security": {"auth": {"selectedType": login}}} if login else {}
    (folder / "settings.json").write_text(json.dumps(settings))
    return GeminiCli({"GEMINI_CLI_HOME": str(home)})


@pytest.mark.parametrize("before", ["", "GEMINI_API_KEY=x\n", "A=1\r\nB=2", "\nA=1\n\n"])
def test_gemini_cli_gets_its_file_back_byte_for_byte(home: Path, before: str) -> None:
    tool = _gemini(home)
    if before:
        tool.path.write_bytes(before.encode())
    tool.connect(DOOR)
    tool.connect(DOOR)
    text = tool.path.read_text()
    assert tool.state() == "connected"
    assert 'GOOGLE_GEMINI_BASE_URL="http://127.0.0.1:18787/agent/gw/google"' in text
    assert f"x-evokai-key: {DOOR.key}, x-evokai-tool: gemini_cli" in text
    assert text.count("GOOGLE_GEMINI_BASE_URL") == 1
    assert tool.disconnect()
    assert (tool.path.read_bytes() if before else tool.path.exists()) == (before.encode() or False)


def test_gemini_cli_keeps_what_the_person_added_after_the_block(home: Path) -> None:
    tool = _gemini(home)
    tool.path.write_text("A=1")
    tool.connect(DOOR)
    tool.path.write_text(tool.path.read_text() + "B=2\n")
    tool.disconnect()
    assert tool.path.read_text() == "A=1\nB=2\n"


def test_gemini_cli_only_with_a_key_and_no_address_of_its_own(home: Path) -> None:
    assert GeminiCli({"GEMINI_CLI_HOME": str(home)}).state() == "absent"
    assert _gemini(home, "").state() == "nokey"
    assert _gemini(home, "oauth-personal").state() == "login"
    tool = _gemini(home)
    tool.path.write_text("export GOOGLE_GEMINI_BASE_URL=https://llm.example.com\n")
    assert tool.state() == "other"
    with pytest.raises(ToolError):
        tool.connect(DOOR)


def test_gemini_cli_uses_the_file_the_person_has(home: Path) -> None:
    (home / ".env").write_text("GEMINI_API_KEY=x\n")
    tool = _gemini(home)
    assert tool.path == home / ".env"


@pytest.mark.parametrize(
    "before",
    [
        "",
        'theme = "x"\n',
        "[tools]\na = 1",
        '[[providers]]\r\nname = "llamacpp"\r\napi_base = "x"\r\n',
    ],
)
def test_vibe_gets_its_file_back_byte_for_byte(home: Path, before: str) -> None:
    tool = Vibe({"VIBE_HOME": str(home)})
    if before:
        tool.path.write_bytes(before.encode())
    tool.connect(DOOR)
    tool.connect(DOOR)
    assert tool.state() == "connected"
    rows = tomllib.loads(tool.path.read_bytes().decode())["providers"]
    mine = next(p for p in rows if p["name"] == "mistral")
    assert mine["api_base"] == "http://127.0.0.1:18787/agent/gw/mistral/v1"
    assert mine["preserve_api_base"] is True
    assert mine["extra_headers"]["x-evokai-tool"] == "vibe"
    assert tool.disconnect()
    assert (tool.path.read_bytes() if before else tool.path.exists()) == (before.encode() or False)


def test_vibe_settings_that_cannot_take_a_provider_stay(home: Path) -> None:
    tool = Vibe({"VIBE_HOME": str(home)})
    tool.path.write_text('[[providers]]\nname = "mistral"\napi_base = "https://llm.example.com"\n')
    assert tool.state() == "other"
    inline = 'providers = [{ name = "x", api_base = "y" }]\n'
    tool.path.write_text(inline)
    with pytest.raises(ToolError, match="safely"):
        tool.connect(DOOR)
    assert tool.path.read_text() == inline
    tool.path.write_text("not toml")
    assert tool.state() == "unreadable"
