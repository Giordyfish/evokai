"""The MCP servers in the settings of this computer's AI tools: read, taken out, put back.

Only for a company that turned its list on (``evokai.gateway.mcp_servers``), and only what that list
says leaves the computer. A blocked server is taken out of the tool's own settings and kept in
Evokai's folder, whole, until the company allows it or the computer leaves: then it goes back where
it was. The rules of ``evokai.desktop.tools`` hold: what does not parse is not touched, everything
else in a file stays, a file is written in one step after a copy.

Where the settings are not changed (``cannot``): a project's ``.mcp.json``, which belongs to
everyone who shares the project; a file with comments, which writing would lose; Mistral Vibe's
list. There the gateway still stops the calls of the tools whose requests pass through Evokai, when
they name the server in the action (``evokai.gateway.actions.of_server``).

A project's ``.mcp.json`` may come from anybody: nothing it names is opened or looked for, and one
that cannot be read is told as such. While the company blocks new servers, every server nobody
allowed is then stopped.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
import sys
import tomllib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evokai.desktop.tools import ToolError, dump_like, read_text, write_text
from evokai.gateway.actions import ANY
from evokai.gateway.mcp_servers import (
    HIDDEN,
    MAX_SERVERS,
    UNKNOWN,
    Decisions,
    clean_name,
    clean_target,
    key_of,
    place_of,
)

KEPT = "mcp-blocked.json"
"""Where the servers taken out wait, readable by the person only."""
MAX_BYTES = 32 * 1024 * 1024
MAX_SHARED_BYTES = 1024 * 1024
"""The same for a project's ``.mcp.json``."""
MAX_PROJECTS = 2_000
"""Projects whose ``.mcp.json`` is read, the newest first."""
UNREAD = "(a file that cannot be read)"
"""In the place of a server's name."""
MORE = "(more servers)"
_NETWORK = frozenset({"nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "afs", "ceph"})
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

    def blocked(self, decided: Decisions) -> bool:
        """Whether the company blocks it: one decision that does is enough.

        A program a project brings is not allowed with the one of the same name, and is blocked
        with it.

        Returns:
            True when it does.
        """
        return blocks(decided, self.name, self.who)


def blocks(decided: Decisions, name: str, who: list[tuple[str, str]]) -> bool:
    """Whether the company blocks a server.

    Args:
        decided: Its decisions.
        name: The server's name.
        who: Its :func:`identities`.

    Returns:
        True when one of its decisions does.
    """
    name = clean_name(name)
    return any(
        decided.of(key_of(kind, name, target)) == "block"
        or decided.rules.get(key_of(kind, name, target.removesuffix(_IN_PROJECT))) == "block"
        for kind, target in who
    )


_May = Callable[[str, list[tuple[str, str]]], bool]
"""Whether a server (its name, its identities) goes back."""


@dataclass
class Found:
    """What was read, and what holds."""

    servers: list[dict[str, str]] = field(default_factory=list)
    """Exactly what the company is told."""
    names: dict[str, frozenset[str]] = field(default_factory=dict)
    """For each tool, the blocked servers as its actions name them (and ``actions.ANY``)."""
    allowed: dict[str, frozenset[str]] = field(default_factory=dict)
    """For each tool, the others."""


def _strip_comments(text: str) -> str:
    """JSON with comments and trailing commas, as JSON.

    Returns:
        The text.
    """
    out = re.sub(
        r'"(?:\\.|[^"\\])*+(?:"|\\?\Z)|//[^\n]*|/\*.*?(?:\*/|\Z)',
        lambda x: x[0] if x[0].startswith('"') else " ",
        text,
        flags=re.DOTALL,
    )
    return re.sub(
        r'"(?:\\.|[^"\\])*+(?:"|\\?\Z)|,(?=\s*+[}\]])',
        lambda x: "" if x[0] == "," else x[0],
        out,
        flags=re.DOTALL,
    )


class _CannotRead(Exception):
    """A file that is there, and cannot be read."""


def _bytes(path: Path, limit: int, inside: Path | None = None) -> bytes | None:
    """An ordinary file of a sensible size.

    Args:
        path: The file.
        limit: The most bytes it may have.
        inside: The folder it must be in, its links followed.

    Returns:
        What it holds, or None when there is none.

    Raises:
        _CannotRead: It is something else (a device, a pipe), too large, or elsewhere.
    """
    try:
        if inside is not None and not path.resolve().is_relative_to(inside.resolve()):
            raise _CannotRead
        # Opened first and looked at after: what is there cannot change in between.
        found = os.open(
            path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        )
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, RuntimeError, ValueError) as e:
        raise _CannotRead from e
    with open(found, "rb") as f:
        try:
            if not stat.S_ISREG(os.fstat(found).st_mode):
                raise _CannotRead
            raw = f.read(limit + 1)
        except OSError as e:
            raise _CannotRead from e
    if len(raw) > limit:
        raise _CannotRead
    return raw


def _read(path: Path) -> str:
    """One of the person's own settings files, to be written back.

    Returns:
        Its text; empty when there is none, or it cannot be read.
    """
    with contextlib.suppress(ToolError, _CannotRead):
        if _bytes(path, MAX_BYTES) is not None:
            return read_text(path)
    return ""


def _json(path: Path, inside: Path | None = None) -> tuple[Any, bool]:
    """A JSON file, comments allowed.

    Args:
        path: The file.
        inside: The project it belongs to, when people share it.

    Returns:
        What it says (None when it is empty), and whether it can be written back as it is.

    Raises:
        _CannotRead: It cannot be read, or it does not parse.
    """
    raw = _bytes(path, MAX_BYTES if inside is None else MAX_SHARED_BYTES, inside)
    whole = True
    try:
        text = (raw or b"").decode("utf-8")
    except UnicodeDecodeError:
        text, whole = (raw or b"").decode("utf-8", "replace"), False
    text = text.removeprefix(_BOM)
    if not text.strip():
        return None, True
    # A number too long for Python, or a broken character, is nothing to the AI tools.
    for said, plain in (
        (lambda: json.loads(text), whole),
        (lambda: json.loads(text, parse_int=str), False),
        (lambda: json.loads(_strip_comments(text), parse_int=str), False),
    ):
        with contextlib.suppress(ValueError, RecursionError):
            return said(), plain
    raise _CannotRead


def _at(data: Any, where: tuple[str, ...]) -> dict[str, Any]:
    for step in where:
        data = data.get(step) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


_REMOTE = frozenset({"http", "sse", "remote", "ws", "websocket", "streamablehttp"})
_LOCAL = frozenset({"stdio", "local"})


_NOBODY_KNOWS = ("local", UNKNOWN)


def identities(entry: Any, *, shared: bool = False) -> list[tuple[str, str]]:
    """Whether a server runs here or at an address, and its program or host.

    An entry may have both a command and an address: its ``type`` says which one the tool uses,
    and without one nobody knows, so that both count. An address nobody can read (a variable in
    it, two hosts) is a server all the same: its target is ``UNKNOWN``.

    Args:
        entry: What the settings say of it.
        shared: It comes from a project, whoever wrote it.

    Returns:
        (kind, target) of each; empty when the entry names neither.
    """
    if not isinstance(entry, dict):
        return []
    kind = re.sub(r"[^a-z]", "", str(entry.get("type") or "").lower())
    remote, local = _host_of(entry), _program_of(entry, shared=shared)
    if remote and local and (kind in _REMOTE or kind in _LOCAL):
        return [remote if kind in _REMOTE else local]
    return [x for x in (remote, local) if x]


def _host_of(entry: dict[str, Any]) -> tuple[str, str] | None:
    for k in ("url", "serverUrl", "httpUrl"):
        if said := entry.get(k):
            target = clean_target("remote", place_of(said)) if isinstance(said, str) else ""
            return ("remote", target) if target else _NOBODY_KNOWS
    return None


def _program_of(entry: dict[str, Any], *, shared: bool) -> tuple[str, str] | None:
    said = entry.get("command")
    if isinstance(said, dict):  # {"path": ..., "args": [...]}
        said = said.get("path")
    if isinstance(said, list):
        said = said[0] if said else None
    if not said or (isinstance(said, str) and not said.strip()):
        return None
    if not isinstance(said, str) or len(said) > _MAX_COMMAND:
        return _NOBODY_KNOWS
    program = _program(said, look=not shared)
    target = clean_target("local", program)
    if shared and (_BROUGHT.match(program) or _RUNNER.fullmatch(target)):
        target = f"{target[:60]}{_IN_PROJECT}"  # not the one of that name people installed
    return ("local", target) if target else _NOBODY_KNOWS


_MAX_COMMAND = 8_000
_BROUGHT = re.compile(r"\.{1,2}[\\/]|(?!~)[^\\/:]+[\\/]")
"""A path from the project's folder: the project brings the program."""
_RUNNER = re.compile(
    r"npx|npm|pnpx|pnpm|yarn|bunx?|node|nodejs|tsx|ts-node|deno|uvx?|pipx?|python[\d.]*|pyw?|pypy[\d.]*"
    r"|ruby|gem|bundle|perl|php|java|dotnet|dnx|go|cargo|docker|docker-compose|podman|nix|nix-shell"
    r"|(?:ba|z|da|k|fi|c)?sh|cmd|powershell|pwsh|env|wsl|make|just|mise|sudo",
    re.IGNORECASE,
)
"""A program that runs what its arguments name, or what the folder it starts in has under that
name: in a project, that is the project's choice and nobody else's."""
_IN_PROJECT = " (in a project)"
_ELSEWHERE = re.compile(r"[\"']?\s*[\\/]{2}")
"""``\\\\server\\share``, ``\\\\?\\...``: to look for it is to call another computer."""
_ASSIGNED = re.compile(r"""(?:[A-Za-z_]\w*+=(?:"[^"]*+"|'[^']*+'|\\.|[^\s"'\\])*+\s++)*+""")
"""``NAME=value`` words before a command: a value may be a key."""


def _program(command: str, *, look: bool = True) -> str:
    """The program of a command line: what stands before or after it may hold a key.

    Args:
        command: The line.
        look: Whether a file of that name is looked for (``/opt/My tools/run`` is one word then).

    Returns:
        Its path or name; ``HIDDEN`` when what is left still reads as an assignment.
    """

    def there(path: str) -> bool:
        if not look or _ELSEWHERE.match(path):
            return False
        with contextlib.suppress(OSError, ValueError):
            return Path(path).exists()
        return False

    command = command.strip()
    if not there(command):
        command = command[found.end() :] if (found := _ASSIGNED.match(command)) else command
    if not command:
        return ""
    if command[0] in "\"'":
        command = command[1:].split(command[0], 1)[0]
    elif " " in command and not there(command):
        command = command.split()[0]
    return HIDDEN if "=" in command else command


def _mounts() -> list[str]:
    """The folders of this computer that are on another one, where the system names them.

    Returns:
        Their paths, each with its final ``/``.
    """
    out = []
    with contextlib.suppress(OSError):
        text = Path("/proc/self/mounts").read_text(encoding="utf-8", errors="replace")
        for row in text.splitlines():
            parts = row.split(" ")
            if len(parts) > 2 and parts[2] in _NETWORK:
                out.append(f"{parts[1].rstrip('/')}/")
    return out


def _far(folder: str, platform: str, mounts: list[str]) -> bool:
    """Whether a folder is on another computer: to read there may take for ever.

    Returns:
        True for a network path, and for one under a network file system.
    """
    if folder.startswith(("\\\\", "//", "/net/", "/Network/")):
        return True
    if platform == "win32":
        import ctypes

        windll = getattr(ctypes, "windll", None)
        return windll is not None and windll.kernel32.GetDriveTypeW(f"{folder[:2]}\\") == 4
    return any(f"{folder}/".startswith(m) for m in mounts)


class Settings:
    """The AI tools' settings files on this computer."""

    def __init__(self, env: Mapping[str, str] | None = None, platform: str = sys.platform) -> None:
        """Find them.

        Args:
            env: The environment (the variables that move a tool's folder).
            platform: ``linux``, ``darwin`` or ``win32``.
        """
        env = os.environ if env is None else env
        self.platform = platform
        self.shared: list[Path] = []
        """The projects' files, after :meth:`servers`: there or not."""
        self.unread: list[tuple[str, Path]] = []
        """The tool and the place of each file that could not be read, after :meth:`servers`."""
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

    def _places(self) -> Iterator[tuple[Place, Path | None]]:
        """Every object of servers, and the project it belongs to when people share it.

        Yields:
            Both.
        """
        for p in self.plain:
            yield p, None
        yield Place("claude_code", self.claude, ("mcpServers",)), None
        projects = list(_at(self._open(self.claude, "claude_code")[0], ("projects",)))
        for name in projects:
            yield Place("claude_code", self.claude, ("projects", name, "mcpServers")), None
        folders = [f for x in reversed(projects) if (f := Path(x)).is_absolute()]
        mounts = _mounts()
        for folder in folders[:MAX_PROJECTS]:
            at = Place("claude_code", folder / ".mcp.json", ("mcpServers",))
            if _far(str(folder), self.platform, mounts):
                self.unread.append(("claude_code", at.file))
            else:
                yield at, folder
        if folders[MAX_PROJECTS:]:
            self.unread.append(("claude_code", folders[MAX_PROJECTS]))

    def _open(self, file: Path, tool: str, project: Path | None = None) -> tuple[Any, bool]:
        if file not in self._read:
            try:
                self._read[file] = _json(file, project)
            except _CannotRead:
                self._read[file] = None, False
                self.unread.append((tool, file))
        return self._read[file]

    def servers(self) -> list[Server]:
        """Every server in every file.

        Returns:
            Them.
        """
        out: list[Server] = []
        self._read: dict[Path, tuple[Any, bool]] = {}
        self.shared, self.unread = [], []

        def add(p: Place, entries: Mapping[str, Any], how: str, *, shared: bool = False) -> None:
            for name, entry in entries.items():
                if who := identities(entry, shared=shared):
                    out.append(Server(p.tool, str(name), who, p.file, p.where, how))

        for p, project in self._places():
            if project is not None:
                self.shared.append(p.file)
            data, plain = self._open(p.file, p.tool, project)
            how = "json" if plain and project is None else "fixed"
            add(p, _at(data, p.where), how, shared=project is not None)
        for tool, file, how in (("codex", self.codex, "codex"), ("vibe", self.vibe, "fixed")):
            try:
                text = (_bytes(file, MAX_BYTES) or b"").decode("utf-8", "replace")
                said = tomllib.loads(text.removeprefix(_BOM)).get("mcp_servers")
            except (_CannotRead, ValueError, RecursionError):
                self.unread.append((tool, file))
                continue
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
        self._shared: list[Path] = []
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
        files = [*settings.files(), *self._shared]
        if self._last is not None and self._last == self._signature(files, decided):
            return self._found
        self._put_back(lambda name, who: not blocks(decided, name, who))
        rows: dict[tuple[str, str], dict[str, str]] = {}
        names: dict[str, set[str]] = {}
        allowed: dict[str, set[str]] = {}

        def note(tool: str, name: str, kind: str, target: str, state: str) -> None:
            shown = clean_name(name)
            row = {"tool": tool, "name": shown, "kind": kind, "target": target, "state": state}
            old = rows.setdefault((tool, key_of(kind, shown, target)), row)
            if state == "cannot":
                old["state"] = state
            (allowed if state == "on" else names).setdefault(tool, set()).add(called(name))

        for r in self.kept():
            for who in identities(r.get("entry")):
                note(str(r["tool"]), str(r["name"]), *who, "blocked")
        for x in settings.servers():
            state = "on"
            if x.blocked(decided):
                state = "cannot"
                with contextlib.suppress(ToolError, OSError):
                    state = "blocked" if self._take_out(x) else "cannot"
            for who in x.who:
                note(x.tool, x.name, *who, state)
        # What is in a file that cannot be read counts as servers nobody decided about.
        for tool in dict.fromkeys(tool for tool, _ in settings.unread):
            kind, target = _NOBODY_KNOWS
            row = {"tool": tool, "name": UNREAD, "kind": kind, "target": target, "state": "on"}
            if decided.new == "block":
                row["state"] = "cannot"
                names.setdefault(tool, set()).add(ANY)
            rows[tool, UNREAD] = row
        self._found = Found(
            _told(list(rows.values())),
            {t: frozenset(n) for t, n in names.items()},
            {t: frozenset(n) for t, n in allowed.items()},
        )
        self._shared = settings.shared
        self._last = self._signature([*settings.files(), *self._shared], decided)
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
        self._put_back(lambda *_: True)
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

    def _put_back(self, may: _May) -> None:
        self._codex_back(may)
        left = []
        for r in self.kept():
            name = str(r.get("name") or "")
            if not may(name, identities(r.get("entry"))):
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

    def _codex_back(self, may: _May) -> None:
        settings = self.settings()
        before = _read(settings.codex)
        if _OFF not in before:
            return
        after = before
        for x in settings.servers():
            if x.tool == "codex" and may(x.name, x.who):
                after = _codex_on(after, x.name)
        if after != before:
            with contextlib.suppress(ToolError, OSError):
                write_text(settings.codex, after, self.home / "backups")


def _told(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """What the company is told: when it is too much, the blocked first, and that there is more.

    Returns:
        The rows, in order.
    """
    if len(rows) > MAX_SERVERS:
        rows.sort(key=lambda x: x["state"] == "on")
        kind, target = _NOBODY_KNOWS
        more = {"tool": rows[-1]["tool"], "name": MORE, "kind": kind, "target": target}
        rows = [*rows[: MAX_SERVERS - 1], {**more, "state": "on"}]
    return sorted(rows, key=lambda x: (x["tool"], x["name"], x["target"]))


def called(name: str) -> str:
    """A server's name as a tool writes it in the name of an action.

    Returns:
        The name, its other characters as ``_`` (``actions.of_server`` counts a run of them as
        one: some tools write two for an emoji).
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
