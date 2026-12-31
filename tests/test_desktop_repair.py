"""What sends an app past Evokai is taken out of its settings: that alone, and after a copy."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess  # ruff: ignore[suspicious-subprocess-import] (our script)
import tomllib
from pathlib import Path
from typing import Any

import pytest

from evokai.desktop import elsewhere, more_tools, repair, system, tools

OLD = "http://proxy.example.org:8080/gw"


def _tool(name: str, home: Path) -> Any:
    env = {
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "CODEX_HOME": str(home / ".codex"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local"),
        "GEMINI_CLI_HOME": str(home),
        "VIBE_HOME": str(home / ".vibe"),
    }
    kinds: dict[str, Any] = {
        "claude_code": tools.ClaudeCode,
        "codex": tools.Codex,
        "opencode": more_tools.OpenCode,
        "gemini_cli": more_tools.GeminiCli,
        "vibe": more_tools.Vibe,
    }
    return kinds[name](env)


CLAUDE = json.dumps(
    {"model": "opus", "env": {"ANTHROPIC_BASE_URL": OLD, "ANTHROPIC_AUTH_TOKEN": "k", "A": "1"}},
    indent=4,
)
CODEX = f"""# mine
model = "gpt-6"
model_provider = "old" # was for work

[model_providers.old]
name = "Old"
base_url = "{OLD}"
"""
CODEX_PROFILE = f"""profile = "work"

[model_providers.old]
base_url = "{OLD}"

[profiles.work]
model = "gpt-6"
model_provider = "old"

[profiles.home]
model_provider = "old"
"""
OPENCODE = json.dumps({
    "provider": {"openai": {"options": {"baseURL": OLD, "timeout": 5}}, "own": {"options": {}}}
})
GEMINI = f'A=1\nexport GOOGLE_GEMINI_BASE_URL="{OLD}"\nGEMINI_API_KEY=k\n'
VIBE = f"""theme = "x"

[[providers]]
name = "other"
api_base = "https://example.org"

[[providers]]
name = "mistral"
api_base = "{OLD}"

[ui]
wide = true
"""


@pytest.mark.parametrize(
    ("name", "text", "gone", "kept"),
    [
        ("claude_code", CLAUDE, ["proxy.example.org", "AUTH_TOKEN"], ['"opus"', '"A": "1"']),
        ("codex", CODEX, ['model_provider = "old"'], ["# mine", "[model_providers.old]"]),
        ("codex", CODEX_PROFILE, [], ["[profiles.home]\nmodel_provider"]),
        ("opencode", OPENCODE, ["baseURL"], ['"timeout": 5', '"own"']),
        ("gemini_cli", GEMINI, ["BASE_URL"], ["A=1", "GEMINI_API_KEY=k"]),
        ("vibe", VIBE, ["mistral"], ['name = "other"', "wide = true"]),
    ],
)
def test_only_the_other_address_goes(
    tmp_path: Path, name: str, text: str, gone: list[str], kept: list[str]
) -> None:
    tool = _tool(name, tmp_path)
    tool.path.parent.mkdir(parents=True, exist_ok=True)
    tool.path.write_text(text)
    assert tool.state() == "other"
    wrong = repair.find(name, tool)
    assert wrong is not None and wrong.proxy == "proxy.example.org" and not wrong.admin
    copy = repair.apply(wrong, tmp_path / "evokai", name)
    after = tool.path.read_text()
    assert copy.read_text() == text and copy.stat().st_mode & 0o77 == 0
    assert not any(x in after for x in gone) and all(x in after for x in kept)
    assert tool.state() != "other" and repair.find(name, tool) is None


def test_nothing_is_written_when_it_would_say_something_else(tmp_path: Path) -> None:
    codex = _tool("codex", tmp_path)
    codex.path.parent.mkdir()
    codex.path.write_text('model_provider = """\nold"""\n')
    assert codex.state() == "other" and repair.find("codex", codex) is None
    code = _tool("opencode", tmp_path)
    code.path.parent.mkdir(parents=True)
    code.path.with_suffix(".jsonc").write_text('{"provider": {"openai": {"baseURL": "x"}}} // a')
    assert code.state() == "other" and repair.find("opencode", code) is None


def test_a_file_that_changed_meanwhile_stays(tmp_path: Path) -> None:
    tool = _tool("codex", tmp_path)
    tool.path.parent.mkdir()
    tool.path.write_text(CODEX)
    wrong = repair.find("codex", tool)
    assert wrong is not None
    tool.path.write_text(CODEX + "# more\n")
    with pytest.raises(tools.ToolError):
        repair.apply(wrong, tmp_path, "codex")
    assert tool.path.read_text().endswith("# more\n")


def test_an_editor_with_a_proxy_of_its_own(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(repair, "_config", lambda: tmp_path)
    path = tmp_path / "Cursor" / "User" / "settings.json"
    path.parent.mkdir(parents=True)
    text = '{\n  // mine\n  "editor.tabSize": 2,\n  "http.proxy": "%s", // old\n  "a": 1\n}\n'
    path.write_text(text % "http://me:secret@proxy.example.org:3128")
    wrong = repair.find("cursor")
    assert wrong is not None and "secret" not in json.dumps(wrong.view())
    assert wrong.view()["proxy"] == "proxy.example.org"
    repair.apply(wrong, tmp_path, "cursor")
    assert path.read_text() == '{\n  // mine\n  "editor.tabSize": 2,\n  "a": 1\n}\n'
    path.write_text(text % "http://127.0.0.1:9999")
    assert repair.find("cursor", port=9999) is None and repair.find("windsurf") is None


@pytest.fixture
def desk_file(tmp_path: Path, monkeypatch: Any) -> Path:
    path = tmp_path / "managed-settings.json"
    monkeypatch.setattr(elsewhere, "LINUX", path)
    monkeypatch.setattr(elsewhere, "administrators", lambda _: True)
    monkeypatch.setattr(repair.sys, "platform", "linux")
    monkeypatch.setattr(repair, "MANAGED", ())
    return path


@pytest.mark.parametrize("rest", [{}, {"isClaudeCodeForDesktopEnabled": True}])
def test_the_administrators_file(
    tmp_path: Path, monkeypatch: Any, desk_file: Path, rest: dict[str, Any]
) -> None:
    text = json.dumps({"egressProxyUrl": OLD, **rest})
    desk_file.write_text(text)
    wrong = repair.find("claude")
    assert wrong is not None and wrong.admin and wrong.key == "egressProxyUrl"
    # The script itself, without the password: it runs on a file of this test.
    program = tmp_path / "pkexec"
    program.write_text('#!/bin/sh\nexec "$@"\n')
    program.chmod(0o755)
    monkeypatch.setattr(repair.shutil, "which", lambda *_, **__: str(program))
    copy = repair.apply(wrong, tmp_path / "evokai", "claude")
    assert copy.read_text() == text
    assert (json.loads(desk_file.read_text()) if desk_file.exists() else {}) == rest
    assert sorted(p.name for p in tmp_path.glob("managed*")) == (
        ["managed-settings.json"] if rest else []
    )
    assert repair.find("claude") is None


def test_the_administrators_file_changed_meanwhile(desk_file: Path) -> None:
    desk_file.write_text("{}")
    was = hashlib.sha256(b"something else").hexdigest()
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] (our script)
        ["/bin/sh", "-c", repair._AS_ADMIN, "evokai", str(desk_file), was],
        input="",
        text=True,
        check=False,
    )
    assert done.returncode == 9 and desk_file.read_text() == "{}"


def test_no_password_no_change(tmp_path: Path, monkeypatch: Any, desk_file: Path) -> None:
    desk_file.write_text(json.dumps({"egressProxyUrl": OLD}))
    wrong = repair.find("claude")
    assert wrong is not None
    monkeypatch.setattr(repair.shutil, "which", lambda *_, **__: "/bin/false")
    refused = subprocess.CompletedProcess([], 126, "", "")
    monkeypatch.setattr(repair.subprocess, "run", lambda *_, **__: refused)
    with pytest.raises(system.NotPossible) as e:
        repair.apply(wrong, tmp_path, "claude")
    assert e.value.code == "no_password" and OLD in desk_file.read_text()


def test_a_company_computer_is_left_alone(
    tmp_path: Path, monkeypatch: Any, desk_file: Path
) -> None:
    desk_file.write_text(json.dumps({"egressProxyUrl": OLD}))
    monkeypatch.setattr(repair, "MANAGED", (str(tmp_path),))
    assert repair.find("claude") is None


def test_the_toml_is_still_the_persons(tmp_path: Path) -> None:
    tool = _tool("codex", tmp_path)
    tool.path.parent.mkdir()
    tool.path.write_text(CODEX)
    wrong = repair.find("codex", tool)
    assert wrong is not None
    want = tomllib.loads(CODEX)
    del want["model_provider"]
    assert tomllib.loads(wrong.after) == want
    assert os.fspath(tool.path) == wrong.view()["where"]


def test_what_is_left_alone(tmp_path: Path) -> None:
    """Headers alone send nothing elsewhere, and a value on two lines would be cut in half."""
    tool = _tool("gemini_cli", tmp_path)
    tool.path.parent.mkdir(parents=True, exist_ok=True)
    tool.path.write_text("GEMINI_CLI_CUSTOM_HEADERS=X-B: 2\n")
    assert repair._gemini(tool) is None
    two = f'GOOGLE_GEMINI_BASE_URL={OLD}\nGEMINI_CLI_CUSTOM_HEADERS="X-A: 1\nX-B: 2"\n'
    tool.path.write_text(two)
    assert repair._gemini(tool) is None


def test_the_comments_of_the_next_table_stay(tmp_path: Path) -> None:
    tool = _tool("vibe", tmp_path)
    tool.path.parent.mkdir(parents=True, exist_ok=True)
    tool.path.write_text(VIBE.replace("[ui]", "# how it looks\n[ui]"))
    wrong = repair._vibe(tool)
    assert wrong is not None and "\n# how it looks\n[ui]" in wrong.after


def test_an_editor_that_skips_the_proxy(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(repair, "_config", lambda: tmp_path)
    path = tmp_path / "Cursor" / "User" / "settings.json"
    path.parent.mkdir(parents=True)
    path.write_text('{\n  "a": 1,\n  "http.proxySupport": "off"\n}\n')
    wrong = repair.find("cursor")
    assert wrong is not None and (wrong.key, wrong.proxy) == ("http.proxySupport", "")


def test_a_folder_nobody_may_open_counts_as_a_company(tmp_path: Path, monkeypatch: Any) -> None:
    marker = tmp_path / "evokai.json"
    monkeypatch.setattr(repair.sys, "platform", "linux")
    monkeypatch.setattr(repair, "MANAGED", ())
    monkeypatch.setattr(repair.company, "LINUX", marker)
    assert not repair.managed()
    marker.write_text("{}")
    assert repair.managed()
    marker.unlink()
    shut = tmp_path / "shut"
    shut.mkdir(mode=0)
    monkeypatch.setattr(repair, "MANAGED", (str(shut / "sssd.conf"),))
    assert repair.managed() or os.getuid() == 0
    shut.chmod(0o700)
