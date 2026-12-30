#!/usr/bin/env python3
"""Start the program that was just built, on throwaway settings, and quit it: what a person does, without a person.

Linux: the AppImage, on a virtual screen. Windows: the installer, silent, then what it installed. macOS: the app.
The service must be unpacked, connect Claude Code, and leave its settings as they were when the program quits. On Linux
the window must also come back when the process that draws its page ends.
Standard library only.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BUNDLE = Path(__file__).resolve().parent / "src-tauri" / "target" / "release" / "bundle"
SETTINGS = '{"model": "opus"}'


def program() -> list[str]:
    if sys.platform == "win32":
        setup = next((BUNDLE / "nsis").glob("*-setup.exe"))
        subprocess.run([str(setup), "/S"], check=True, timeout=300)
        return [str(Path(os.environ["LOCALAPPDATA"]) / "Evokai Desktop" / "evokai-desktop.exe")]
    if sys.platform == "darwin":
        app = next((BUNDLE / "macos").glob("*.app"))
        return [str(app / "Contents" / "MacOS" / "evokai-desktop")]
    return [str(next((BUNDLE / "appimage").glob("*.AppImage")))]


def pages(program: int) -> set[int]:
    """The processes that draw the window's page (Linux), among those the program started."""
    parents: dict[int, tuple[int, str]] = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            pid, rest = stat.read_text().split(" (", 1)
        except OSError:
            continue  # it ended meanwhile
        name, after = rest.rsplit(") ", 1)
        parents[int(pid)] = (int(after.split()[1]), name)
    found = set()
    for pid, (parent, name) in parents.items():
        while parent > 1 and parent != program:
            parent = parents.get(parent, (0, ""))[0]
        if parent == program and name.startswith("WebKitWebProc"):
            found.add(pid)
    return found


def page_comes_back(program: int) -> None:
    until("the window has no page", lambda: pages(program), 30)
    time.sleep(3)  # the start page gives way to the console, in a process of its own
    ended = pages(program)
    for pid in ended:
        os.kill(pid, signal.SIGKILL)
    until("the window's page did not come back", lambda: pages(program) - ended, 20)
    print("the window's page ended and came back")


def until(what: str, true: object, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():  # ty: ignore[call-non-callable]
            return
        time.sleep(0.25)
    raise SystemExit(f"after {seconds:.0f} s: {what}")


def main() -> int:
    if sys.platform.startswith("linux") and not os.environ.get("EVOKAI_TRY_SCREEN"):
        env = {**os.environ, "EVOKAI_TRY_SCREEN": "1", "WEBKIT_DISABLE_COMPOSITING_MODE": "1"}
        inner = [sys.executable, __file__]
        screen = (
            [] if os.environ.get("DISPLAY") else ["xvfb-run", "-a", "-s", "-screen 0 1280x900x24"]
        )
        return subprocess.run(
            ["dbus-run-session", "--", *screen, *inner], env=env, check=False
        ).returncode
    command = program()
    with tempfile.TemporaryDirectory(prefix="evokai try ", ignore_cleanup_errors=True) as t:
        tmp = Path(t)
        for name in ("claude", "codex", "config"):
            (tmp / name).mkdir()
        claude = tmp / "claude" / "settings.json"
        claude.write_text(SETTINGS, encoding="utf-8")
        env = {
            **os.environ,
            "EVOKAI_DESKTOP_DIR": str(tmp / "home"),
            "CLAUDE_CONFIG_DIR": str(tmp / "claude"),
            "CODEX_HOME": str(tmp / "codex"),
            "APPIMAGE_EXTRACT_AND_RUN": "1",
        }
        if sys.platform.startswith("linux"):
            env["XDG_CONFIG_HOME"] = str(tmp / "config")
        running = subprocess.Popen(command, env=env)

        def text() -> str:
            return claude.read_text(encoding="utf-8")

        def ready() -> bool:
            if running.poll() is not None:
                raise SystemExit(f"the program ended by itself with {running.returncode}")
            return "gw/anthropic" in text()

        started = time.monotonic()
        try:
            until("Claude Code is not connected", ready, 180)
            print(f"connected after {time.monotonic() - started:.1f} s")
            if picture := os.environ.get("EVOKAI_TRY_PICTURE"):
                time.sleep(4)
                if tool := shutil.which("import"):
                    subprocess.run([tool, "-window", "root", picture], check=False)
            if sys.platform.startswith("linux"):
                page_comes_back(running.pid)
            time.sleep(2)
            subprocess.run([*command, "--quit"], env=env, check=False, timeout=60)
            until("the program is still running", lambda: running.poll() is not None, 40)
        finally:
            if running.poll() is None:
                running.kill()
            log = tmp / "home" / "logs" / "evokai.log"
            if text() != SETTINGS and log.is_file():
                print(log.read_text(encoding="utf-8")[-3000:])
        if text() != SETTINGS:
            raise SystemExit(f"Claude Code was not put back: {text()}")
        print("quit, and Claude Code is back as it was")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
