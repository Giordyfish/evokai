#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["zstandard==0.25.0"]
# ///
"""Unpack the packed service in a folder with a space in its name and live a short life with it, as the window does.

It must connect the AI tools, answer, stop when its input closes and leave the tools' settings as they were.
"""

from __future__ import annotations

import json
import os
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import zstandard

ENGINE = Path(__file__).resolve().parent / "src-tauri" / "engine"
SETTINGS = '{"model": "opus"}'


def answers(url: str, tries: int = 100) -> bool:
    for left in reversed(range(tries)):
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                return b"DIRECT" in r.read()
        except OSError:
            if left:
                time.sleep(0.1)
    return False


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="evokai try ", ignore_cleanup_errors=True) as t:
        tmp = Path(t)
        with (
            (ENGINE / "engine.tar.zst").open("rb") as raw,
            zstandard.ZstdDecompressor().stream_reader(raw) as z,
        ):
            with tarfile.open(fileobj=z, mode="r|") as tar:
                tar.extractall(tmp / "engine", filter="tar")
        for name in ("home", "claude", "codex"):
            (tmp / name).mkdir()
        claude = tmp / "claude" / "settings.json"
        claude.write_text(SETTINGS, encoding="utf-8")
        python = tmp / "engine" / "python" / ("python.exe" if os.name == "nt" else "bin/python3")
        env = {
            **os.environ,
            "EVOKAI_DESKTOP_DIR": str(tmp / "home"),
            "CLAUDE_CONFIG_DIR": str(tmp / "claude"),
            "CODEX_HOME": str(tmp / "codex"),
        }
        service = subprocess.Popen(
            [str(python), "-I", "-m", "evokai.cli", "desktop", "run", "--window"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            env=env,
            cwd=tmp / "home",
        )
        assert service.stdin and service.stdout
        # A service that never answers must fail this check, not hold the build.
        late = threading.Timer(180, service.kill)
        late.start()
        ready = {}
        for line in service.stdout:
            message = json.loads(line)
            assert message["event"] != "failed", message
            if message["event"] == "ready":
                ready = message
                break
        assert ready, "the service ended before answering"
        assert "gw/anthropic" in claude.read_text(encoding="utf-8"), "Claude Code was not connected"
        page = ready["url"].split("#")[0]
        with urllib.request.urlopen(page, timeout=10) as r:
            assert b"<title>" in r.read(), "no console"
        service.stdin.close()
        code = service.wait(30)
        late.cancel()
        assert code == 0, f"the service ended with {code}"
        assert claude.read_text(encoding="utf-8") == SETTINGS, "Claude Code was not put back"
        # A session that was already open still has somebody to answer it, until the program is removed.
        pac = page.replace("/admin/", "/v1/desktop/proxy.pac")
        assert answers(pac), "nobody took the place of the service"
        restore = [str(python), "-I", "-m", "evokai.cli", "desktop", "restore"]
        subprocess.run(restore, env=env, cwd=tmp, check=True, timeout=60)
        assert not answers(pac, tries=1), "what took its place is still there"
        print(f"the packed service {ready['version']} works")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
