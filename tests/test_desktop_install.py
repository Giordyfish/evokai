"""What the terminal install leaves on a Linux computer (``desktop/install.sh``)."""

from __future__ import annotations

import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "desktop" / "install.sh"
PRETEND = """#!/bin/sh
[ "$1" = --appimage-extract ] || exit 0
mkdir -p squashfs-root/usr/share/icons/hicolor/256x256@2/apps
echo picture > squashfs-root/usr/share/icons/hicolor/256x256@2/apps/evokai-desktop.png
"""


@pytest.mark.skipif(sys.platform != "linux", reason="the Linux part of the script")
@pytest.mark.parametrize("command", [True, False], ids=["with the command", "without it"])
def test_an_old_index_of_the_icons_does_not_hide_evokais(tmp_path: Path, command: bool) -> None:
    data, tools = tmp_path / "data", tmp_path / "bin"
    icons = data / "icons" / "hicolor"
    (icons / "256x256" / "apps").mkdir(parents=True)
    index = icons / "icon-theme.cache"
    index.write_text("old", encoding="utf-8")
    os.utime(index, (1_700_000_000, 1_700_000_000))
    os.utime(icons, (1_700_000_000, 1_700_000_000))
    tools.mkdir()
    for name in ("sh", "mkdir", "chmod", "find", "head", "cp", "mv", "cat", "touch", "echo"):
        (tools / name).symlink_to(shutil.which(name) or "")
    if command:
        fake = tools / "gtk-update-icon-cache"
        fake.write_text('#!/bin/sh\nfor f; do :; done\necho new > "$f/icon-theme.cache"\n')
        fake.chmod(0o755)
    program = tmp_path / "Evokai.AppImage"
    program.write_text(PRETEND, encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    # The script without its last line, which starts it: only the part that installs.
    parts = SCRIPT.read_text(encoding="utf-8").rstrip().rsplit("\n", 1)
    assert parts[1] == 'main "$@"'
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [str(tools / "sh"), "-c", f'{parts[0]}\ntmp="{work}"\ninstall_linux "{program}"'],
        env={"HOME": str(tmp_path), "XDG_DATA_HOME": str(data), "PATH": str(tools)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    icon = icons / "256x256" / "apps" / "evokai-desktop.png"
    assert icon.read_text(encoding="utf-8") == "picture\n"
    assert os.access(tmp_path / ".local" / "bin" / "evokai-desktop", os.X_OK)
    # Either the index is new, or the folder is newer than it: the desktop then ignores it.
    if command:
        assert index.read_text(encoding="utf-8") == "new\n"
    else:
        assert icons.stat().st_mtime > index.stat().st_mtime
