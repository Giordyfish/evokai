"""Connecting Claude Code and Codex changes only what is Evokai's, and puts it back exactly."""

from __future__ import annotations

import json
import shutil
import stat
import tomllib
from pathlib import Path

import pytest

from evokai.desktop.tools import ClaudeCode, Codex, Door, ToolError

DOOR = Door("http://127.0.0.1:18787/agent", "evk_gw_abc")


@pytest.fixture
def claude(tmp_path: Path) -> ClaudeCode:
    (tmp_path / "claude").mkdir()
    return ClaudeCode({"CLAUDE_CONFIG_DIR": str(tmp_path / "claude")})


@pytest.fixture
def codex(tmp_path: Path) -> Codex:
    (tmp_path / "codex").mkdir()
    return Codex({"CODEX_HOME": str(tmp_path / "codex")})


CLAUDE_FILES = [
    '{\n  "model": "opus",\n  "env": {\n    "FOO": "è"\n  },\n  "hooks": {}\n}\n',
    '{\n\t"model": "opus"\n}',
    '{\r\n    "permissions": {\r\n        "allow": []\r\n    }\r\n}\r\n',
    '{\n  "env": {\n    "ANTHROPIC_CUSTOM_HEADERS": "x-team: blue\\nx-b: 1"\n  }\n}\n',
]


@pytest.mark.parametrize("before", CLAUDE_FILES)
def test_claude_code_gets_its_file_back_byte_for_byte(claude: ClaudeCode, before: str) -> None:
    claude.path.write_bytes(before.encode())
    claude.connect(DOOR)
    env = json.loads(claude.path.read_bytes())["env"]
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:18787/agent/gw/anthropic"
    assert "x-evokai-key: evk_gw_abc" in env["ANTHROPIC_CUSTOM_HEADERS"].splitlines()
    assert claude.state() == "connected"
    claude.connect(Door("http://127.0.0.1:20000/agent", "evk_gw_new"))
    assert claude.path.read_text().count("x-evokai-key") == 1
    assert claude.disconnect() and claude.state() == "disconnected"
    assert claude.path.read_bytes() == before.encode()
    assert not claude.disconnect()


def test_a_tool_without_settings_gets_a_file_only_its_owner_reads(claude: ClaudeCode) -> None:
    claude.connect(DOOR)
    assert stat.S_IMODE(claude.path.stat().st_mode) == 0o600
    claude.disconnect()
    assert json.loads(claude.path.read_text()) == {}


@pytest.mark.parametrize(
    "env",
    [
        {"ANTHROPIC_BASE_URL": "https://gw.acme.example"},
        {"CLAUDE_CODE_USE_BEDROCK": "1"},
        # An Evokai server of the person's own on this computer.
        {
            "ANTHROPIC_BASE_URL": "http://localhost:8787/agent/gw/anthropic",
            "ANTHROPIC_CUSTOM_HEADERS": "x-evokai-key: evk_gw_mine",
        },
        {
            "ANTHROPIC_BASE_URL": "http://127.0.0.1:8787/agent/gw/anthropic",
            "ANTHROPIC_CUSTOM_HEADERS": "x-evokai-key: evk_gw_mine",
        },
    ],
)
def test_an_address_the_person_chose_is_never_replaced(
    claude: ClaudeCode, env: dict[str, str]
) -> None:
    before = json.dumps({"env": env})
    claude.path.write_text(before)
    assert claude.state() == "other"
    with pytest.raises(ToolError):
        claude.connect(DOOR)
    assert not claude.disconnect() and claude.path.read_text() == before


def test_a_file_that_does_not_parse_is_not_touched(claude: ClaudeCode, codex: Codex) -> None:
    claude.path.write_text('{"model": ')
    codex.path.write_text("model = ")
    for tool in (claude, codex):
        before = tool.path.read_text()
        assert tool.state() == "unreadable"
        with pytest.raises(ToolError):
            tool.connect(DOOR)
        assert tool.path.read_text() == before


def test_a_link_stays_a_link_and_the_permissions_stay(claude: ClaudeCode, tmp_path: Path) -> None:
    real = tmp_path / "dotfiles.json"
    real.write_text("{}\n")
    real.chmod(0o640)
    claude.path.symlink_to(real)
    claude.connect(DOOR, tmp_path / "copies")
    assert claude.path.is_symlink() and "gw/anthropic" in real.read_text()
    assert stat.S_IMODE(real.stat().st_mode) == 0o640
    copies = list((tmp_path / "copies").iterdir())
    assert len(copies) == 2, "the file as it was, and as it was before the last change"
    for copy in copies:
        assert copy.read_text() == "{}\n" and stat.S_IMODE(copy.stat().st_mode) == 0o600


def test_a_file_on_one_line_comes_back_on_one_line(claude: ClaudeCode, tmp_path: Path) -> None:
    before = '{"model": "opus", "env": {}}'
    claude.path.write_text(before)
    claude.connect(DOOR, tmp_path)
    assert claude.disconnect(tmp_path) and claude.path.read_text() == before
    # What the person changed while connected wins over the old copy.
    claude.connect(DOOR, tmp_path)
    claude.path.write_text(claude.path.read_text().replace("opus", "sonnet"))
    claude.disconnect(tmp_path)
    assert json.loads(claude.path.read_text()) == {"model": "sonnet"}


CODEX_FILES = [
    "",
    'model = "gpt-6"\n# mine\n\n[tui]\ntheme = "dark" # keep\n',
    'model = "gpt-6"',
    'model_provider = "openai" # default\n[projects."/x"]\ntrust_level = "trusted"\n',
    '[model_providers.acme]\nname = "Acme"\nbase_url = "https://acme.example/v1"\n\n\n',
    'model = "a"\r\n\r\n[tui]\r\nx = 1\r\n',
    'notes = """\n[not a table]\nmodel_provider = "x"\n"""\n[tui]\nx = 1\n',
]


@pytest.mark.parametrize("before", CODEX_FILES)
def test_codex_gets_its_file_back_byte_for_byte(codex: Codex, before: str) -> None:
    codex.path.write_bytes(before.encode())
    try:
        codex.connect(DOOR)
    except ToolError:
        # A shape it cannot change safely is refused, untouched.
        assert codex.path.read_bytes() == before.encode() and '"""' in before
        return
    data = tomllib.loads(codex.path.read_bytes().decode())
    mine = data["model_providers"]["evokai"]
    assert data["model_provider"] == "evokai" and mine["requires_openai_auth"] is True
    assert mine["base_url"] == "http://127.0.0.1:18787/agent/gw/openai/v1"
    assert mine["http_headers"] == {"x-evokai-key": "evk_gw_abc"}
    assert codex.state() == "connected"
    codex.connect(Door("http://127.0.0.1:20000/agent", "evk_gw_new"))
    assert codex.path.read_text().count("[model_providers.evokai]") == 1
    assert codex.disconnect() and codex.state() == "disconnected"
    # An empty file is the same as none to Codex, and most often Evokai made it: it goes away.
    assert (codex.path.read_bytes() if codex.path.exists() else b"") == before.encode()


def test_what_the_person_adds_while_connected_stays(codex: Codex) -> None:
    codex.path.write_text('model = "gpt-6"\n')
    codex.connect(DOOR)
    with codex.path.open("a") as f:
        f.write('[projects."/new"]\ntrust_level = "trusted"\n')
    codex.disconnect()
    assert codex.path.read_text() == (
        'model = "gpt-6"\n[projects."/new"]\ntrust_level = "trusted"\n'
    )


@pytest.mark.parametrize("newline", ["\n", ""])
def test_a_table_codex_writes_inside_the_block_stays(codex: Codex, newline: str) -> None:
    codex.path.write_text('model = "gpt-6"' + newline)
    codex.connect(DOOR)
    added = '\n[model_providers.acme]\nname = "Acme"\nbase_url = "https://acme.example"\n'
    text = codex.path.read_text()
    codex.path.write_text(text.replace("# evokai desktop: end", added + "# evokai desktop: end"))
    codex.disconnect()
    data = tomllib.loads(codex.path.read_text())
    assert data["model"] == "gpt-6" and "model_provider" not in data
    assert data["model_providers"] == {"acme": {"name": "Acme", "base_url": "https://acme.example"}}
    assert "evokai" not in codex.path.read_text()


def test_another_codex_provider_is_never_replaced(codex: Codex) -> None:
    before = 'model_provider = "azure"\n[model_providers.azure]\nname = "A"\n'
    codex.path.write_text(before)
    assert codex.state() == "other"
    with pytest.raises(ToolError):
        codex.connect(DOOR)
    assert codex.path.read_text() == before


def test_a_tool_sent_elsewhere_since_is_not_called_connected(
    claude: ClaudeCode, codex: Codex
) -> None:
    claude.connect(DOOR)
    data = json.loads(claude.path.read_text())
    data["env"]["CLAUDE_CODE_USE_BEDROCK"] = "1"
    claude.path.write_text(json.dumps(data))
    assert claude.state() == "other"
    assert claude.disconnect()  # Evokai's lines go all the same
    assert json.loads(claude.path.read_text())["env"] == {"CLAUDE_CODE_USE_BEDROCK": "1"}
    codex.path.write_text('model = "gpt-5"\n[profiles.work]\nmodel_provider = "azure"\n')
    codex.connect(DOOR)
    assert codex.state() == "connected"
    codex.path.write_text('profile = "work"\n' + codex.path.read_text())
    assert codex.state() == "other"


def test_a_codex_file_with_a_mark_at_its_start(codex: Codex) -> None:
    before = b'\xef\xbb\xbfmodel = "gpt-5"\n'
    codex.path.write_bytes(before)
    codex.connect(DOOR)
    assert codex.state() == "connected" and codex.path.read_bytes().startswith(before[:3])
    codex.connect(DOOR)
    assert codex.disconnect() and codex.path.read_bytes() == before


def test_codex_providers_on_one_line_are_left_alone(codex: Codex) -> None:
    before = 'model_providers = { mine = { name = "Mine", base_url = "https://a.example" } }\n'
    codex.path.write_text(before)
    with pytest.raises(ToolError):
        codex.connect(DOOR)
    assert codex.path.read_text() == before


def test_claude_code_is_told_the_certificate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NODE_EXTRA_CA_CERTS", raising=False)  # Evokai may protect this computer
    tool = ClaudeCode({"CLAUDE_CONFIG_DIR": str(tmp_path / "c")})
    root = tmp_path / "root.crt"
    if shutil.which("claude") is None:
        assert tool.trust(root) is False  # no Claude Code: no folder is made for it
    tool.folder.mkdir()
    mine = '{\n  "env": {"FOO": "1"},\n  "model": "opus"\n}\n'
    tool.path.write_text(mine)
    assert tool.trust(root) and tool.trust(root)
    assert json.loads(tool.path.read_text())["env"] == {
        "FOO": "1",
        "NODE_EXTRA_CA_CERTS": str(root),
    }
    tool.distrust(root)
    assert json.loads(tool.path.read_text()) == json.loads(mine)
    # Somebody else's certificate stays, and Evokai says that its own is not there.
    tool.path.write_text('{"env": {"NODE_EXTRA_CA_CERTS": "/etc/company.pem"}}')
    before = tool.path.read_text()
    assert tool.trust(root) is False
    tool.distrust(root)
    assert tool.path.read_text() == before
