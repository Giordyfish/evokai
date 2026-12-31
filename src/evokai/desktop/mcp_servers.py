"""The MCP servers in the settings of this computer's AI tools: read, taken out, put back.

Only for a company that turned its list on (``evokai.gateway.mcp_servers``), and only what that list
says leaves the computer. A blocked server is taken out of the tool's own settings and kept in
Evokai's folder, whole, until the company allows it or the computer leaves: then it goes back where
it was. The rules of ``evokai.desktop.tools`` hold: what does not parse is not touched, everything
else in a file stays, a file is written in one step after a copy.

Where the settings are not changed (``cannot``): a project's ``.mcp.json``, which belongs to
everyone who shares the project; a file with comments, which writing would lose; Mistral Vibe's
list. There the gateway still stops the calls of the tools whose requests pass through Evokai, when
they name the server in the action (``mcp__<server>__<tool>``, as Claude Code and Codex do).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import tomllib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from evokai.desktop.tools import ToolError, dump_like, read_text, write_text
from evokai.gateway.mcp_servers import (
    HIDDEN,
    MAX_SERVERS,
    Decisions,
    clean_name,
    clean_target,
    key_of,
)

KEPT = "mcp-blocked.json"
"""Where the servers taken out wait, readable by the person only."""
MAX_BYTES = 32 * 1024 * 1024
MAX_PROJECTS = 300
_BOM = "\ufeff"
_OFF = "enabled = false  # evokai desktop: blocked by the company"
_WAS = "# evokai desktop, was: "


@dataclass(frozen=True)
class Place:
    """One object of servers in a settings file."""

    tool: str
    file: Path
    where: tuple[str, ...]
    """The keys that lead to the object."""


@dataclass(frozen=True)
class Server:
    """A server as a tool's settings have it."""

    tool: str
    name: str
    """As the settings call it."""
    who: list[tuple[str, str]]
    """Its kind and program or host; two when nobody can say which one the tool uses."""
    file: Path
    where: tuple[str, ...] = ()
    how: str = "json"
    """``json``, ``codex``, or ``fixed``: Evokai does not change it there."""

    @property
    def keys(self) -> list[str]:
        """What a decision is about: one that blocks is enough."""
        return [key_of(kind, clean_name(self.name), target) for kind, target in self.who]


@dataclass
class Found:
    """What was read, and what holds."""

    servers: list[dict[str, str]] = field(default_factory=list)
    """Exactly what the company is told."""
    names: dict[str, frozenset[str]] = field(default_factory=dict)
    """For each tool, the blocked servers as its actions name them."""


def _strip_comments(text: str) -> str:
    """JSON with comments and trailing commas, as JSON.

    Returns:
        The text.
    """
    out = re.sub(
        r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/',
        lambda x: x[0] if x[0].startswith('"') else " ",
        text,
        flags=re.DOTALL,
    )
    return re.sub(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])', lambda x: "" if x[0] == "," else x[0], out)


def _read(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_BYTES:
            return ""
    except OSError:
        return ""
    with contextlib.suppress(ToolError):
        return read_text(path)
    return ""


def _json(path: Path) -> tuple[Any, bool]:
    """A JSON file, comments allowed.

    Returns:
        What it says (None when it does not parse), and whether it can be written back as it is.
    """
    text = _read(path).removeprefix(_BOM)
    if not text.strip():
        return None, True
    for said, plain in ((lambda: text, True), (lambda: _strip_comments(text), False)):
        with contextlib.suppress(ValueError, RecursionError):
            return json.loads(said()), plain
    return None, False


def _at(data: Any, where: tuple[str, ...]) -> dict[str, Any]:
    for step in where:
        data = data.get(step) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


_REMOTE = frozenset({"http", "sse", "remote", "ws", "websocket", "streamablehttp"})
_LOCAL = frozenset({"stdio", "local"})


def identities(entry: Any) -> list[tuple[str, str]]:
    """Whether a server runs here or at an address, and its program or host.

    An entry may have both a command and an address: its ``type`` says which one the tool uses,
    and without one nobody knows, so that both count.

    Returns:
        (kind, target) of each; empty when the entry names neither.
    """
    if not isinstance(entry, dict):
        return []
    kind = re.sub(r"[^a-z]", "", str(entry.get("type") or "").lower())
    remote, local = _host_of(entry), _program_of(entry)
    if remote and local and (kind in _REMOTE or kind in _LOCAL):
        return [remote if kind in _REMOTE else local]
    return [x for x in (remote, local) if x]


def _host_of(entry: dict[str, Any]) -> tuple[str, str] | None:
    for k in ("url", "serverUrl", "httpUrl"):
        if isinstance(entry.get(k), str) and entry[k]:
            try:
                parts = urlsplit(entry[k])
                host = parts.hostname or ""
                port = f":{parts.port}" if parts.port else ""
            except ValueError:
                return None
            target = clean_target("remote", f"[{host}]{port}" if ":" in host else f"{host}{port}")
            return ("remote", target) if target else None
    return None


def _program_of(entry: dict[str, Any]) -> tuple[str, str] | None:
    said = entry.get("command")
    if isinstance(said, dict):  # {"path": ..., "args": [...]}
        said = said.get("path")
    if isinstance(said, list):
        said = said[0] if said else None
    if not isinstance(said, str) or not said.strip():
        return None
    target = clean_target("local", _program(said))
    return ("local", target) if target else None


_ASSIGNED = re.compile(r"""(?:[A-Za-z_]\w*=(?:"[^"]*"|'[^']*'|\\.|[^\s"'\\])*\s+)*""")
"""``NAME=value`` words before a command: a value may be a key."""


def _program(command: str) -> str:
    """The program of a command line: what stands before or after it may hold a key.

    Returns:
        Its path or name; ``HIDDEN`` when what is left still reads as an assignment.
    """
    command = command.strip()
    if not Path(command).exists():
        command = command[found.end() :] if (found := _ASSIGNED.match(command)) else command
    if not command:
        return ""
    if command[0] in "\"'":
        command = command[1:].split(command[0], 1)[0]
    elif " " in command and not Path(command).exists():
        command = command.split()[0]
    return HIDDEN if "=" in command else command


class Settings:
    """The AI tools' settings files on this computer."""

    def __init__(self, env: Mapping[str, str] | None = None, platform: str = sys.platform) -> None:
        """Find them.

        Args:
            env: The environment (the variables that move a tool's folder).
            platform: ``linux``, ``darwin`` or ``win32``.
        """
        env = os.environ if env is None else env
        self.home = home = Path.home()
        config = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
        apps = {
            "darwin": home / "Library" / "Application Support",
            "win32": Path(env.get("APPDATA") or home / "AppData" / "Roaming"),
        }.get(platform, config)
        claude = env.get("CLAUDE_CONFIG_DIR")
        self.claude = Path(claude) / ".claude.json" if claude else home / ".claude.json"
        self.codex = Path(env.get("CODEX_HOME") or home / ".codex") / "config.toml"
        self.vibe = Path(env.get("VIBE_HOME") or home / ".vibe") / "config.toml"
        gemini = Path(env.get("GEMINI_CLI_HOME") or home) / ".gemini" / "settings.json"
        code = config / "opencode"
        servers = ("mcpServers",)
        self.plain = (
            Place("claude", apps / "Claude" / "claude_desktop_config.json", servers),
            Place("gemini_cli", gemini, servers),
            Place("opencode", code / "opencode.json", ("mcp",)),
            Place("opencode", code / "opencode.jsonc", ("mcp",)),
            Place("copilot", apps / "Code" / "User" / "mcp.json", ("servers",)),
            Place("cursor", home / ".cursor" / "mcp.json", servers),
            Place("windsurf", home / ".codeium" / "windsurf" / "mcp_config.json", servers),
            Place("kiro", home / ".kiro" / "settings" / "mcp.json", servers),
            Place("amp", config / "amp" / "settings.json", ("amp.mcpServers",)),
        )

    def files(self) -> list[Path]:
        """The files a change of which matters.

        Returns:
            Their paths.
        """
        return [self.claude, self.codex, self.vibe, *dict.fromkeys(p.file for p in self.plain)]

    def _places(self) -> Iterator[tuple[Place, bool]]:
        for p in self.plain:
            yield p, False
        yield Place("claude_code", self.claude, ("mcpServers",)), False
        projects = _at(_json(self.claude)[0], ("projects",))
        for name in list(projects)[:MAX_PROJECTS]:
            yield Place("claude_code", self.claude, ("projects", name, "mcpServers")), False
            folder = Path(name)
            if folder.is_absolute() and folder.is_relative_to(self.home):
                yield Place("claude_code", folder / ".mcp.json", ("mcpServers",)), True

    def servers(self) -> list[Server]:
        """Every server in every file.

        Returns:
            Them.
        """
        out: list[Server] = []
        read: dict[Path, tuple[Any, bool]] = {}

        def add(p: Place, entries: Mapping[str, Any], how: str) -> None:
            for name, entry in entries.items():
                if who := identities(entry):
                    out.append(Server(p.tool, str(name), who, p.file, p.where, how))

        for p, shared in self._places():
            if p.file not in read:
                read[p.file] = _json(p.file)
            data, plain = read[p.file]
            add(p, _at(data, p.where), "json" if plain and not shared else "fixed")
        for tool, file, how in (("codex", self.codex, "codex"), ("vibe", self.vibe, "fixed")):
            with contextlib.suppress(tomllib.TOMLDecodeError):
                said = tomllib.loads(_read(file).removeprefix(_BOM)).get("mcp_servers")
                if isinstance(said, list):  # Mistral Vibe: a list, each with its name
                    said = {str(x.get("name")): x for x in said if isinstance(x, dict)}
                if isinstance(said, dict):
                    add(Place(tool, file, ("mcp_servers",)), said, how)
        return out


class Keeper:
    """What the company blocks stays out of the tools' settings, and goes back."""

    def __init__(self, home: Path, settings: Callable[[], Settings] = Settings) -> None:
        """Hold Evokai's folder and how the tools' files are found."""
        self.home = home
        self.settings = settings
        self._last: tuple[Any, ...] | None = None
        self._found = Found()

    @property
    def path(self) -> Path:
        """The file with what was taken out."""
        return self.home / KEPT

    def kept(self) -> list[dict[str, Any]]:
        """What was taken out.

        Returns:
            tool, file, where, name and entry of each.
        """
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def _keep(self, rows: list[dict[str, Any]]) -> None:
        if rows:
            write_text(self.path, json.dumps(rows, indent=2, ensure_ascii=False), None)
        else:
            self.path.unlink(missing_ok=True)

    def _signature(self, files: list[Path], decided: Decisions) -> tuple[Any, ...]:
        def of(p: Path) -> tuple[int, int] | None:
            try:
                st = p.stat()
            except OSError:
                return None
            return st.st_mtime_ns, st.st_size

        return (decided.model_dump_json(), *(of(p) for p in (*files, self.path)))

    def check(self, decided: Decisions) -> Found:
        """Read the settings, take out what is blocked, put back what no longer is.

        Args:
            decided: The company's decisions.

        Returns:
            What the company is told, and the blocked servers' names.
        """
        settings = self.settings()
        files = settings.files()
        if self._last is not None and self._last == self._signature(files, decided):
            return self._found
        self._put_back(lambda key: decided.of(key) != "block")
        rows: dict[tuple[str, str], dict[str, str]] = {}
        names: dict[str, set[str]] = {}

        def note(tool: str, name: str, kind: str, target: str, state: str) -> None:
            shown = clean_name(name)
            row = {"tool": tool, "name": shown, "kind": kind, "target": target, "state": state}
            old = rows.setdefault((tool, key_of(kind, shown, target)), row)
            if state == "cannot":
                old["state"] = state
            if state != "on":
                names.setdefault(tool, set()).add(called(name))

        for r in self.kept():
            for who in identities(r.get("entry")):
                note(str(r["tool"]), str(r["name"]), *who, "blocked")
        for x in settings.servers():
            state = "on"
            if any(decided.of(k) == "block" for k in x.keys):
                state = "cannot"
                with contextlib.suppress(ToolError, OSError):
                    state = "blocked" if self._take_out(x) else "cannot"
            for who in x.who:
                note(x.tool, x.name, *who, state)
        self._found = Found(
            sorted(rows.values(), key=lambda x: (x["tool"], x["name"], x["target"]))[:MAX_SERVERS],
            {t: frozenset(n) for t, n in names.items()},
        )
        self._last = self._signature(files, decided)
        return self._found

    def restore(self) -> int:
        """Put back every server that was taken out (the computer leaves, or Evokai is removed).

        Returns:
            How many could not go back: they stay in Evokai's folder.
        """
        self._last = None
        self._found = Found()
        with contextlib.suppress(ToolError, OSError):
            codex = self.settings().codex
            before = _read(codex)
            if (after := _codex_on(before)) != before:
                write_text(codex, after, self.home / "backups")
        self._put_back(lambda _: True)
        return len(self.kept())

    def _take_out(self, x: Server) -> bool:
        if x.how == "codex":
            before = _read(x.file)
            after = _codex_off(before, x.name)
            if after is None:
                return False
            if after != before:
                write_text(x.file, after, self.home / "backups")
            return True
        if x.how != "json":
            return False
        before = _read(x.file)
        data = json.loads(before.removeprefix(_BOM))
        servers = _at(data, x.where)
        row = {
            "tool": x.tool,
            "file": str(x.file),
            "where": list(x.where),
            "name": x.name,
            "entry": servers.pop(x.name),
        }
        same = ("tool", "file", "where", "name")
        others = [r for r in self.kept() if any(r.get(k) != row[k] for k in same)]
        self._keep([*others, row])  # first kept, then taken out: nothing is ever in no place
        write_text(x.file, dump_like(before, data), self.home / "backups")
        return True

    def _put_back(self, may: Callable[[str], bool]) -> None:
        self._codex_back(may)
        left = []
        for r in self.kept():
            name = str(r.get("name") or "")
            keys = [key_of(k, clean_name(name), t) for k, t in identities(r.get("entry"))]
            if not all(map(may, keys)):
                left.append(r)
                continue
            try:
                self._put(Path(str(r["file"])), tuple(r["where"]), name, r["entry"])
            except (ToolError, OSError, ValueError, KeyError, TypeError):
                left.append(r)  # their file does not parse now: the next time
        if left != self.kept():
            self._keep(left)

    def _put(self, file: Path, where: tuple[str, ...], name: str, entry: Any) -> None:
        before = _read(file)
        data = json.loads(before.removeprefix(_BOM)) if before.strip() else {}
        if not isinstance(data, dict):
            raise ToolError(f"{file} has an unexpected shape")
        if where[:1] == ("projects",) and where[1] not in _at(data, ("projects",)):
            return  # the project was forgotten meanwhile
        servers = data
        for step in where:
            servers = servers.setdefault(step, {})
        if name not in servers:  # the person's newer one stays
            servers[name] = entry
            write_text(file, dump_like(before, data), self.home / "backups")

    def _codex_back(self, may: Callable[[str], bool]) -> None:
        settings = self.settings()
        before = _read(settings.codex)
        if _OFF not in before:
            return
        after = before
        for x in settings.servers():
            if x.tool == "codex" and all(map(may, x.keys)):
                after = _codex_on(after, x.name)
        if after != before:
            with contextlib.suppress(ToolError, OSError):
                write_text(settings.codex, after, self.home / "backups")


def called(name: str) -> str:
    """A server's name as a tool writes it in the name of an action.

    Returns:
        The name, its other characters as ``_``.
    """
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)


# Codex: a server is turned off in place, with a line that is recognised and taken away again.

_HEADER = re.compile(r"^[ \t]*\[(?!\[)(.+?)\][ \t]*(?:#.*)?$")
_ENABLED = re.compile(r"^[ \t]*enabled[ \t]*=")


def _table(line: str) -> tuple[str, ...] | None:
    """The keys of a table's header.

    Returns:
        Them, or None for another line.
    """
    found = _HEADER.match(line)
    if found is None:
        return None
    with contextlib.suppress(tomllib.TOMLDecodeError):
        data: Any = tomllib.loads(f"[{found[1]}]")
        keys = []
        while isinstance(data, dict) and data:
            key = next(iter(data))
            keys.append(key)
            data = data[key]
        return tuple(keys)
    return ()


def _codex_off(text: str, name: str) -> str | None:
    """Codex's settings with a server turned off.

    Returns:
        The text (as it was when the server is off already), or None when it cannot be done safely.
    """
    was = tomllib.loads(text.removeprefix(_BOM))
    entry = was["mcp_servers"][name]
    if entry.get("enabled") is False:
        return text
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)
    top = next((i for i, x in enumerate(lines) if _table(x) == ("mcp_servers", name)), None)
    if top is None:
        return None
    end = next((i for i in range(top + 1, len(lines)) if _table(lines[i]) is not None), len(lines))
    own = next((i for i in range(top + 1, end) if _ENABLED.match(lines[i])), None)
    if own is None:
        lines.insert(top + 1, _OFF)
    else:
        lines[own : own + 1] = [_OFF, _WAS + lines[own]]
    after = newline.join(lines)
    entry["enabled"] = False
    try:
        safe = tomllib.loads(after.removeprefix(_BOM)) == was and _codex_on(after, name) == text
    except tomllib.TOMLDecodeError:
        return None
    return after if safe else None


def _codex_on(text: str, name: str | None = None) -> str:
    """Codex's settings without the line that turns a server off (every server: None).

    Returns:
        The text.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    out: list[str] = []
    table: tuple[str, ...] | None = None
    freed = False
    for line in text.split(newline):
        if (at := _table(line)) is not None:
            table = at
        if line == _OFF and (name is None or table == ("mcp_servers", name)):
            freed = True
            continue
        out.append(line.removeprefix(_WAS) if freed else line)
        freed = False
    return newline.join(out)
