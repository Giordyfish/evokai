"""Claude Desktop sent through another proxy by an administrator, on the three systems."""

from __future__ import annotations

import getpass
import json
import os
import plistlib
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from evokai.desktop import elsewhere
from evokai.desktop.system import PATH_MARK
from tests.test_desktop_chats import Pc, computer, pc  # ruff: ignore[unused-import] (fixtures)
from tests.test_desktop_service import desk  # ruff: ignore[unused-import] (a fixture)

PAC = "https://user:word@proxy.example.com/evokai.pac"


@pytest.fixture
def linux(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "claude-desktop" / "managed-settings.json"
    path.parent.mkdir()
    monkeypatch.setattr(elsewhere, "LINUX", path)
    monkeypatch.setattr(elsewhere, "PROC", tmp_path / "proc")
    # The test's files are not an administrator's.
    monkeypatch.setattr(elsewhere, "_administrators", Path.exists)
    return path


def test_linux(linux: Path) -> None:
    assert elsewhere.claude("linux") is None
    linux.write_text(json.dumps({"egressProxyUrl": "http://10.0.0.1:3128", "x": 1}))
    found = elsewhere.claude("linux")
    assert found == elsewhere.Bypass("managed", "egressProxyUrl", str(linux), "10.0.0.1")
    linux.write_text(
        "\ufeff" + json.dumps({"egressProxyUrl": "http://a:1", "egressProxyPacUrl": PAC})
    )
    found = elsewhere.claude("linux")
    assert found and (found.key, found.proxy) == ("egressProxyPacUrl", "proxy.example.com")
    assert "word" not in str(found.view())  # an address may hold a password
    linux.write_text(json.dumps({"$schemaVersion": 2, "network": {"egressProxyPacUrl": PAC}}))
    assert (found := elsewhere.claude("linux")) and found.proxy == "proxy.example.com"
    linux.write_text(json.dumps({"egressProxyPacUrl": f"http://127.0.0.1:18787{PATH_MARK}?v=1"}))
    assert elsewhere.claude("linux") is None  # Evokai's own
    for nothing in ("{", "[]", '{"egressProxyUrl": 5}', '{"egressProxyUrl": " "}', "{}"):
        linux.write_text(nothing)
        assert elsewhere.claude("linux") is None


@pytest.mark.skipif(sys.platform == "win32", reason="the permissions of Linux")
def test_a_file_the_app_ignores_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "managed-settings.json"
    path.write_text(json.dumps({"egressProxyUrl": "http://10.0.0.1:3128"}))
    real = os.lstat

    def owned(one: Any) -> Any:
        info = real(one)
        return types.SimpleNamespace(st_uid=0, st_mode=info.st_mode)

    assert elsewhere._administrators(path) is (os.getuid() == 0)
    monkeypatch.setattr(elsewhere.os, "lstat", owned)
    path.chmod(0o644)
    assert elsewhere._administrators(path)
    path.chmod(0o664)
    assert not elsewhere._administrators(path)
    assert not elsewhere._administrators(tmp_path / "missing")
    link = tmp_path / "link"
    link.symlink_to(path)
    assert not elsewhere._administrators(link)


@pytest.mark.skipif(not hasattr(os, "sysconf"), reason="Linux's /proc")
def test_an_app_opened_before_the_setting_was_taken_away(linux: Path) -> None:
    one = elsewhere.PROC / "42"
    one.mkdir(parents=True)
    (elsewhere.PROC / "self").mkdir()
    (elsewhere.PROC / "stat").write_text("cpu 1 2\nbtime 1000000\n")
    after = [str(0)] * 18
    tick = os.sysconf("SC_CLK_TCK")
    (one / "stat").write_text(f"42 (claude-desktop) S {' '.join(after)} {500 * tick} 0\n")
    assert elsewhere._started("claude-desktop") == 1_000_500
    os.utime(linux.parent, (1_000_900, 1_000_900))
    assert elsewhere.claude("linux") == elsewhere.Bypass("restart")
    os.utime(linux.parent, (1_000_400, 1_000_400))
    assert elsewhere.claude("linux") is None  # opened since
    os.utime(linux.parent, (1_000_900, 1_000_900))
    (one / "stat").write_text(f"42 (claude) S {' '.join(after)} {500 * tick} 0\n")
    assert elsewhere.claude("linux") is None  # another program


def test_macos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(elsewhere, "MAC", tmp_path)
    assert elsewhere.claude("darwin") is None
    (tmp_path / elsewhere.PLIST).write_bytes(plistlib.dumps({"egressProxyPacUrl": PAC}))
    found = elsewhere.claude("darwin")
    assert found and found.where == str(tmp_path / elsewhere.PLIST)
    mine = tmp_path / getpass.getuser() / elsewhere.PLIST
    mine.parent.mkdir()
    for broken in (b"not a list", b"<?xml version='1.0'?><plist><dict>", b""):
        mine.write_bytes(broken)
        assert elsewhere.claude("darwin") == found
    mine.write_bytes(
        plistlib.dumps({"egressProxyUrl": "http://b.example.com:8080"}, fmt=plistlib.FMT_BINARY)
    )
    assert (found := elsewhere.claude("darwin")) and found.proxy == "b.example.com"


def test_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    keys: dict[str, dict[str, Any]] = {"user": {"egressProxyUrl": "http://user.example.com:1"}}

    class Opened:
        def __init__(self, hive: str) -> None:
            if hive not in keys:
                raise FileNotFoundError(hive)
            self.values = list(keys[hive].items())

        def __enter__(self) -> Opened:
            return self

        def __exit__(self, *_: object) -> None:
            pass

    fake: Any = types.ModuleType("winreg")
    fake.HKEY_LOCAL_MACHINE, fake.HKEY_CURRENT_USER = "machine", "user"
    fake.KEY_READ, fake.KEY_WOW64_64KEY = 1, 256
    fake.OpenKey = lambda hive, *_: Opened(hive)
    fake.QueryInfoKey = lambda one: (0, len(one.values), 0)
    fake.EnumValue = lambda one, i: (*one.values[i], 1)
    monkeypatch.setitem(sys.modules, "winreg", fake)
    found = elsewhere.claude("win32")
    assert found and found.where == r"HKCU\SOFTWARE\Policies\Claude"
    keys["machine"] = {"egressProxyPacUrl": PAC, "other": 1}
    found = elsewhere.claude("win32")
    assert found and (found.where, found.proxy) == (
        r"HKLM\SOFTWARE\Policies\Claude",
        "proxy.example.com",
    )
    keys["machine"] = {"other": 1}  # any value there stops the user's
    assert elsewhere.claude("win32") is None


async def test_the_page_says_it_and_the_app_is_not_counted(
    pc: Pc,  # ruff: ignore[redefined-while-unused] (the fixture)
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = pc.desk.app.state.desktop
    view = await pc.desk.get("/protection")
    assert view["chats"]["tools"][0] == {
        "id": "claude",
        "name": "Claude",
        "choice": "protect",
        "bypass": None,
    }
    assert "claude" in (await service.protecting())["tools"]
    found = elsewhere.Bypass("managed", "egressProxyPacUrl", "/etc/x.json", "proxy.example.com")
    monkeypatch.setattr(elsewhere, "claude", lambda: found)
    tools = (await pc.desk.get("/protection"))["chats"]["tools"]
    assert tools[0]["bypass"] == found.view() and all(t["bypass"] is None for t in tools[1:])
    now = (await service.protecting())["tools"]
    assert "claude" not in now and "chatgpt" in now
