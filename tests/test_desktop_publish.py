"""The list of updates and the checksums, the Mac's added later (``desktop/publish.py``)."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "desktop_publish", Path(__file__).parent.parent / "desktop" / "publish.py"
)
assert SPEC and SPEC.loader
publish = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(publish)

CONF = json.loads((publish.HERE / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
OURS = publish.key_of(CONF["plugins"]["updater"]["pubkey"])


def signature(key: bytes = OURS) -> str:
    line = base64.b64encode(b"ED" + key + b"x" * 64)
    return base64.b64encode(b"untrusted comment: test\n" + line + b"\n").decode()


def build(folder: Path, which: str, key: bytes = OURS) -> None:
    folder.mkdir(exist_ok=True)
    for name in publish.SYSTEMS[which]:
        for _, target, _ in publish.KINDS[name.split("-")[0]]:
            file = folder / f"evokai-desktop-{target.format(name=name)}"
            file.write_bytes(file.name.encode())
    for file in publish.updates(folder, which).values():
        file.with_name(file.name + ".sig").write_text(signature(key), encoding="utf-8")


def listed(folder: Path) -> dict[str, dict[str, str]]:
    return json.loads((folder / "evokai-desktop.json").read_text(encoding="utf-8"))["platforms"]


def checksums(folder: Path) -> dict[str, str]:
    lines = (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    return {line.split("  ")[1]: line.split("  ")[0] for line in lines}


def test_the_release_does_not_wait_for_the_mac_and_takes_it_later(tmp_path: Path) -> None:
    first, mac = tmp_path / "others", tmp_path / "mac"
    build(first, "others")
    publish.index("1.2.3", first)
    before = checksums(first)
    assert "windows-x86_64" in listed(first) and "darwin-aarch64" not in listed(first)
    assert not list(first.glob("*.sig")) and not any("darwin" in name for name in before)

    build(mac, "mac")
    for name in ("evokai-desktop.json", "SHA256SUMS"):
        (mac / name).write_bytes((first / name).read_bytes())
    publish.add("1.2.3", mac)
    after = checksums(mac)
    assert listed(mac) == listed(first) | {
        "darwin-aarch64": {
            "signature": signature(),
            "url": f"{publish.RELEASES}/v1.2.3/evokai-desktop-darwin-aarch64.app.tar.gz",
        }
    }
    # Every line of before, the list's own changed, and the Mac's two files.
    assert {n: d for n, d in before.items() if n != "evokai-desktop.json"}.items() <= after.items()
    assert after.keys() - before.keys() == {
        "evokai-desktop-darwin-aarch64.app.tar.gz",
        "evokai-desktop-darwin-aarch64.dmg",
    }
    text = (mac / "evokai-desktop.json").read_bytes()
    assert after["evokai-desktop.json"] == hashlib.sha256(text).hexdigest()


def test_a_missing_system_another_key_or_another_version_stops_it(tmp_path: Path) -> None:
    build(tmp_path / "a", "others")
    (tmp_path / "a" / "evokai-desktop-windows-x86_64-setup.exe").unlink()
    with pytest.raises(SystemExit, match="missing"):
        publish.index("1.2.3", tmp_path / "a")
    build(tmp_path / "b", "others", key=b"another!")
    with pytest.raises(SystemExit, match="another key"):
        publish.index("1.2.3", tmp_path / "b")
    build(tmp_path / "c", "others")
    publish.index("1.2.3", tmp_path / "c")
    build(tmp_path / "c", "mac")
    with pytest.raises(SystemExit, match=r"not of 1\.2\.4"):
        publish.add("1.2.4", tmp_path / "c")


def test_the_notes_link_the_guides_by_their_whole_address(tmp_path: Path) -> None:
    publish.notes("0.21.0", tmp_path / "notes.md")
    text = (tmp_path / "notes.md").read_text(encoding="utf-8")
    assert f"({publish.GUIDES}/v0.21.0/docs/desktop.md)" in text and "](docs/" not in text
    assert "## [" not in text
