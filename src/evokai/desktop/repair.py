"""Take out of an app's settings what sends it past Evokai, when the person says so.

A file is copied first, and only the settings that name another address are taken out of it: what is
written must read as the file did without them, else nothing is written. A file of the
administrator's is changed with the system's own password window, on a computer nobody else
manages. On Windows and macOS such settings come from whoever manages the computer: the page only
says where they are.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] (fixed commands)
import sys
import time
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evokai.desktop import elsewhere, more_tools, system, tools
from evokai.desktop import managed as company
from evokai.desktop.tools import ToolError, dump_like, read_json, read_text, write_text

FOLDER = "old-settings"
"""Where the copies go, in Evokai Desktop's own folder."""
CLAUDE_CODE = Path("/etc/claude-code/managed-settings.json")
"""What an administrator sets for Claude Code on Linux: it wins over the person's settings."""
MANAGED = (
    "/etc/krb5.keytab",
    "/etc/sssd/sssd.conf",
    "/opt/microsoft/intune",
    "/opt/jc",
    "/etc/puppetlabs/puppet",
    "/etc/salt/minion",
    "/etc/chef/client.rb",
)
"""What a computer that a company manages has on Linux."""
EDITORS = {
    "copilot": ("Code", "Code - Insiders", "VSCodium"),
    "cursor": ("Cursor",),
    "windsurf": ("Windsurf",),
    "kiro": ("Kiro",),
}
"""The editors built on Visual Studio Code, by their settings' folder."""
_PROXY = re.compile(
    r'^[ \t]*"(http\.proxy)"[ \t]*:[ \t]*"((?:[^"\\]|\\.)+)"[ \t]*,?[ \t]*(?://.*)?\r?\n?', re.M
)
_SUPPORT = re.compile(
    r'^[ \t]*"(http\.proxySupport)"[ \t]*:[ \t]*"(off)"[ \t]*,?[ \t]*(?://.*)?\r?\n?', re.M
)
_LOGINS = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
_HELPER = "apiKeyHelper"
"""The key of the other address: Anthropic would refuse it."""
WAIT_SECONDS = 300
"""How long the password window may stay open."""
CLOSE_SECONDS = 12
_AS_ADMIN = """
set -e
umask 022
old=$(mktemp)
new=$(mktemp "$1.XXXXXX")
trap 'rm -f "$old" "$new"' EXIT
cat > "$new"
cp -- "$1" "$old"
[ "$(sha256sum < "$old")" = "$2  -" ] || exit 9
if [ -s "$new" ]; then chmod 644 "$new"; mv -f -- "$new" "$1"; else rm -f -- "$1"; fi
"""
"""Run with the administrator's rights: the file changes only if it is still the one shown."""


@dataclass(frozen=True)
class Wrong:
    """A setting that sends an app elsewhere, and the file without it."""

    path: Path
    key: str
    """The settings taken out."""
    proxy: str
    """The host they name (an address may hold a password), or the provider's name; empty when the
    app goes straight to its provider."""
    before: str
    after: str
    admin: bool = False

    def view(self) -> dict[str, Any]:
        """As the Protection page gets it.

        Returns:
            where, key, proxy, admin.
        """
        return {
            "where": str(self.path),
            "key": self.key,
            "proxy": self.proxy,
            "admin": self.admin,
        }


def find(tool: str, own: tools.Tool | None = None, *, port: int = 0) -> Wrong | None:
    """What sends an app elsewhere and can be taken out here.

    Args:
        tool: The tool.
        own: Its settings, for one that Evokai connects by an address.
        port: Where this Evokai's own proxy listens.

    Returns:
        It, or None: nothing does, or it cannot be changed safely.
    """
    try:
        if tool == "claude":
            return _claude_desktop(port)
        if tool in EDITORS:
            return _editor(tool, port)
        if own is None:
            return None
        if tool == "claude_code" and (above := _claude_code_admin()):
            return above
        return _TOOLS[tool](own) if own.state() == "other" else None
    except (ToolError, OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def managed() -> bool:
    """Whether a company manages this computer: nothing of the administrator's is touched there.

    Returns:
        True when it does, and where that is not known.
    """
    return not sys.platform.startswith("linux") or any(
        _there(Path(p)) for p in (*MANAGED, company.LINUX)
    )


def _there(path: Path) -> bool:
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True  # in a folder this person may not open
    return True


def apply(wrong: Wrong, home: Path, tool: str) -> Path:
    """Copy the file, then take the settings out of it.

    Returns:
        The copy.

    Raises:
        ToolError: It changed meanwhile, or could not be written (``NotPossible`` when the
            administrator's password was not given).
    """
    if read_text(wrong.path) != wrong.before:
        raise ToolError(f"{wrong.path} has just changed: look at it again")
    folder = home / FOLDER
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    copy = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{tool}-{wrong.path.name.lstrip('.')}"
    copy.touch(mode=0o600)
    copy.write_text(wrong.before, encoding="utf-8", newline="")
    if wrong.admin:
        _as_admin(wrong)
    else:
        write_text(wrong.path, wrong.after, None)
    return copy


def _as_admin(wrong: Wrong) -> None:
    program = shutil.which("pkexec")
    if program is None:
        raise system.NotPossible("no_pkexec", "pkexec is not installed")
    digest = hashlib.sha256(wrong.before.encode()).hexdigest()
    try:
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] (our script)
            [program, "/bin/sh", "-c", _AS_ADMIN, "evokai", str(wrong.path), digest],
            input=wrong.after,
            capture_output=True,
            text=True,
            timeout=WAIT_SECONDS,
            check=False,
            env=system._env(),
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise system.NotPossible("refused", type(e).__name__) from e
    if done.returncode in (126, 127):
        raise system.NotPossible("no_password", "the password was not given")
    if done.returncode != 0:
        raise ToolError(f"{wrong.path} could not be changed")


# What each one keeps its address in


def _claude_code(tool: Any) -> Wrong | None:
    before, data = read_json(tool.path)
    after, keys, host = _claude_env(data)
    return Wrong(tool.path, keys, host, before, dump_like(before, after)) if keys else None


def _claude_code_admin() -> Wrong | None:
    if managed() or not elsewhere.administrators(CLAUDE_CODE):
        return None
    before, data = read_json(CLAUDE_CODE)
    after, keys, host = _claude_env(data)
    if not keys:
        return None
    return Wrong(CLAUDE_CODE, keys, host, before, dump_like(before, after) if after else "", True)


def _claude_env(data: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    """Claude Code's settings without another address.

    What was written to sign in there goes with it: it would be sent to the provider instead.

    Returns:
        Them, the settings taken out and where they went.
    """
    env = dict(data.get("env") or {})
    if tools._ours(env):
        return data, "", ""
    gone = [k for k in tools._ELSEWHERE if str(env.get(k) or "") not in ("", "0", "false")]
    host = gone[0].rpartition("_USE_")[2].title() if gone else ""
    if url := str(env.get(tools._URL) or ""):
        host = elsewhere.host_of(url) or url[:80]
        gone += [k for k in (tools._URL, *_LOGINS, tools._HEADERS) if k in env]
    for k in gone:
        del env[k]
    lines = str(env.get(tools._HEADERS) or "").splitlines()
    rest = tools._others(env.get(tools._HEADERS))
    if gone and not url and len(rest) != len([x for x in lines if x.strip()]):
        gone.append(tools._HEADERS)
        env.pop(tools._HEADERS)
        env |= {tools._HEADERS: "\n".join(rest)} if rest else {}
    data = {k: v for k, v in data.items() if k != "env"} | ({"env": env} if env else {})
    if url and data.pop(_HELPER, None) is not None:
        gone.append(_HELPER)
    return data, ", ".join(gone), host


def _codex(tool: Any) -> Wrong | None:
    before, data = tool._load()
    used = str(data.get("profile") or "")
    profile = (data.get("profiles") or {}).get(used) or {}
    inside = profile.get("model_provider", "evokai") != "evokai"
    name = str(profile["model_provider"] if inside else data.get("model_provider"))
    row = (data.get("model_providers") or {}).get(name) or {}
    want = tomllib.loads(before.removeprefix("\ufeff"))
    del (want["profiles"][used] if inside else want)["model_provider"]
    table = f"profiles.{used}" if inside else ""
    after = _without_line(before, table, "model_provider")
    if tomllib.loads(after.removeprefix("\ufeff")) != want:
        return None
    key = f"{table}.model_provider" if inside else "model_provider"
    return Wrong(
        tool.path, key, elsewhere.host_of(str(row.get("base_url") or "")) or name, before, after
    )


def _without_line(text: str, table: str, key: str) -> str:
    here, out = "", []
    for line in text.splitlines(keepends=True):
        if head := re.match(r"[ \t]*\[([^\[\]]+)\]", line):
            here = head[1].replace('"', "").replace(" ", "")
        if here == table and re.match(rf"[ \t\ufeff]*{key}[ \t]*=", line):
            continue
        out.append(line)
    return "".join(out)


def _opencode(tool: Any) -> Wrong | None:
    if '"baseURL"' in read_text(tool.path.with_suffix(".jsonc")):
        return None  # comments in it would be lost
    before, data = tool._load()
    rows = dict(data.get("provider") or {})
    gone, host = [], ""
    for p in tool.ROUTES:
        options = dict((rows.get(p) or {}).get("options") or {})
        if options.get("baseURL") and not tool._ours(rows[p]):
            host = host or elsewhere.host_of(str(options["baseURL"])) or p
            # The key and the headers are that address's: they do not go to the provider.
            out = [k for k in ("baseURL", "apiKey", "headers") if options.pop(k, None)]
            rows[p] = {**rows[p], "options": options}
            gone += [f"provider.{p}.options.{k}" for k in out]
    after = dump_like(before, {**data, "provider": rows})
    return Wrong(tool.path, ", ".join(gone), host, before, after) if gone else None


def _gemini(tool: Any) -> Wrong | None:
    before = read_text(tool.path)
    names = sorted(tool._names(more_tools._without_block(before)))
    line = re.compile(rf"^[ \t]*(?:export[ \t]+)?({'|'.join(names)})[ \t]*=(.*)\n?", re.M)
    said = {m[1]: m[2].strip() for m in line.finditer(before)}
    url = said.get(tool.URL, "").strip("\"'")
    if not url or any(v.count(q) % 2 for v in said.values() for q in "\"'"):
        return None  # headers alone go nowhere else; a value on several lines
    return Wrong(
        tool.path,
        ", ".join(names),
        elsewhere.host_of(url) or url[:80],
        before,
        line.sub("", before),
    )


def _vibe(tool: Any) -> Wrong | None:
    before = read_text(tool.path)
    blocks = re.split(r"(?m)^(?=[ \t]*\[)", before)
    want = tool._parse(before, tool.path)
    mine = next(p for p in want["providers"] if p.get("name") == "mistral")
    want["providers"] = [p for p in want["providers"] if p.get("name") != "mistral"]
    if not want["providers"]:
        del want["providers"]
    name = re.compile(r"(?m)^[ \t]*name[ \t]*=[ \t]*[\"']mistral[\"']")
    after = "".join(
        _remarks(b) if b.lstrip().startswith("[[providers]]") and name.search(b) else b
        for b in blocks
    )
    if tool._parse(after, tool.path) != want:
        return None
    host = elsewhere.host_of(str(mine.get("api_base") or "")) or "mistral"
    return Wrong(tool.path, "providers.mistral", host, before, after)


def _remarks(block: str) -> str:
    """The empty lines and the comments at the end of a table: they are about the next one.

    Returns:
        Them.
    """
    lines = block.splitlines(keepends=True)
    last = max(i for i, x in enumerate(lines) if x.strip() and not x.lstrip().startswith("#"))
    return "".join(lines[last + 1 :])


_TOOLS: Mapping[str, Callable[[Any], Wrong | None]] = {
    "claude_code": _claude_code,
    "codex": _codex,
    "opencode": _opencode,
    "gemini_cli": _gemini,
    "vibe": _vibe,
}


def _claude_desktop(port: int) -> Wrong | None:
    found = elsewhere.claude(port=port)
    if found is None or managed() or found.where != str(elsewhere.LINUX):
        return None
    before, data = read_json(elsewhere.LINUX)
    after = _dropped(data)
    kept = dump_like(before, after) if set(after) - {"$schemaVersion"} else ""
    keys = ", ".join(k for k in elsewhere.KEYS if f'"{k}"' in before)
    return Wrong(elsewhere.LINUX, keys, found.proxy, before, kept, True)


def _dropped(value: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in value.items():
        if k in elsewhere.KEYS:
            continue
        new = _dropped(v) if isinstance(v, dict) else v
        if new or not v:  # a group with nothing else in it goes too
            out[k] = new
    return out


def _editor(tool: str, port: int) -> Wrong | None:
    for name in EDITORS[tool]:
        path = _config() / name / "User" / "settings.json"
        before = read_text(path)
        found = [m for m in (_PROXY.search(before), _SUPPORT.search(before)) if m]
        if found and not (found[0][1] == "http.proxy" and elsewhere.here(found[0][2], port)):
            after = _SUPPORT.sub("", _PROXY.sub("", before))
            there = found[0][2] if found[0][1] == "http.proxy" else ""  # else straight online
            host = elsewhere.host_of(there) or there[:80]
            return Wrong(path, ", ".join(m[1] for m in found), host, before, after)
    return None


def _config() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


# Close and open again


def can_reopen() -> bool:
    """Whether Claude Desktop runs here and can be opened again (Linux).

    Returns:
        True when it does.
    """
    return sys.platform.startswith("linux") and bool(_main()) and _program() is not None


def _program() -> str | None:
    return shutil.which(elsewhere.PROCESS, path=system._env().get("PATH"))


def _main() -> list[int]:
    """Its processes that no other of its own started.

    Returns:
        Their ids.
    """
    parents: dict[int, int] = {}
    for entry in elsewhere.PROC.iterdir() if elsewhere.PROC.is_dir() else ():
        if entry.name.isdigit():
            with contextlib.suppress(OSError, ValueError, IndexError):
                head, _, rest = (entry / "stat").read_text().rpartition(")")
                mine = entry.stat().st_uid == os.getuid()
                state, parent = rest.split()[:2]
                # One that has ended, and that nobody asked about, is not open.
                if mine and state != "Z" and head.partition("(")[2] == elsewhere.PROCESS[:15]:
                    parents[int(entry.name)] = int(parent)
    return [pid for pid, parent in parents.items() if parent not in parents]


def reopen() -> bool:
    """Ask Claude Desktop to close, as its own menu does, then open it.

    Returns:
        False when it did not close: it is left as it is.
    """
    program = _program()
    if program is None:
        return False
    for pid in _main():
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
    until = time.monotonic() + CLOSE_SECONDS
    while _main():
        if time.monotonic() > until:
            return False
        time.sleep(0.2)
    subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true]
        [program],
        env=system._env(),
        cwd=Path.home(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return True
