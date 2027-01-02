"""Connect Claude Code and Codex to the local gateway, and put their settings back.

Both tools read their provider's address from a file in the person's home. Connecting adds the
gateway's address and the person's key there; disconnecting removes exactly that. The rules:

- **A setting the person made is never replaced.** A tool already pointed at another address is
  left alone and reported (``other``).
- **What does not parse is not touched** (``unreadable``).
- **Everything else in the file stays**: the order of the keys, the comments of a TOML file, the
  file's permissions, a link to a file kept elsewhere.
- **Putting back needs no memory**: what Evokai added is recognisable in the file itself, so it
  can be removed after a crash, or by ``evokai desktop restore`` with nothing running.
- The file is written in one step, after a copy of the original beside Evokai's own data.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import stat
import tempfile
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from evokai.gateway.relay import DESKTOP_HEADER, KEY_HEADER

State = Literal["connected", "disconnected", "other", "unreadable", "login", "nokey", "absent"]
"""``connected`` to this Evokai, ``disconnected``, set to an address of the person's (``other``),
a file that does not parse, signed in in a way that ignores the address (``login``), with no key
to use it with (``nokey``), or a tool that is not on this computer (``absent``)."""

_URL = "ANTHROPIC_BASE_URL"
_HEADERS = "ANTHROPIC_CUSTOM_HEADERS"
_COMPONENTS = "CLAUDE_CODE_PLUGIN_DIRS"
_ELSEWHERE = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
"""Claude Code talks to another provider with these: its base URL is not used."""


class ToolError(RuntimeError):
    """A tool's settings cannot be changed; the message says why."""


@dataclass(frozen=True)
class Door:
    """The local gateway a tool is pointed at."""

    base: str
    """The service's address with its path (``http://127.0.0.1:18787/agent``)."""
    key: str
    """The person's gateway key."""
    marks: Path | None = None
    """Where to keep the component that shows the marks in Claude Code (None: they are off)."""


@dataclass(frozen=True)
class Call:
    """Where a tool's settings send its messages."""

    provider: str
    url: str
    """The address of the provider's API, as the tool completes it."""
    headers: Mapping[str, str]
    """The headers Evokai wrote there, the person's key among them."""


def header_lines(lines: Iterable[str]) -> dict[str, str]:
    """Headers written ``name: value``.

    Returns:
        By name, in lower case.
    """
    rows = (line.partition(":") for line in lines)
    return {k.strip().lower(): v.strip() for k, sep, v in rows if sep}


def write_text(path: Path, text: str, backups: Path | None) -> None:
    """Replace a file in one step, keeping its permissions, after a copy of the original.

    A link is followed: the file it points to changes, the link stays. With the person's key in
    it, other accounts can read it no more.
    """
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = 0o600
    if path.exists():
        mode = stat.S_IMODE(path.stat().st_mode)
        if KEY_HEADER in text:
            mode &= 0o700
        if backups is not None:
            backups.mkdir(parents=True, exist_ok=True)
            copy = backups / f"{path.parent.name.lstrip('.')}-{path.name}"
            shutil.copy2(path, copy)
            copy.chmod(0o600)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        tmp.chmod(mode)
        tmp.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def read_text(path: Path) -> str:
    """A settings file, its line breaks as they are.

    Returns:
        The text; empty when there is no file.

    Raises:
        ToolError: It cannot be read.
    """
    try:
        with path.open(encoding="utf-8", newline="") as f:
            return f.read()
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as e:
        raise ToolError(f"{path} cannot be read ({type(e).__name__})") from e


def read_json(path: Path) -> tuple[str, dict[str, Any]]:
    """A JSON settings file.

    Returns:
        Its text and what it says; empty when there is no file.

    Raises:
        ToolError: It cannot be read, or it is not a JSON object.
    """
    text = read_text(path)
    if not text.strip():
        return text, {}
    try:
        data = json.loads(text.removeprefix(_BOM))
    except ValueError as e:
        raise ToolError(f"{path} is not valid JSON") from e
    if not isinstance(data, dict):
        raise ToolError(f"{path} has an unexpected shape")
    return text, data


def dump_like(before: str, data: dict[str, Any]) -> str:
    """JSON with the indentation, the line breaks and the ending of the file it replaces.

    Returns:
        The text.
    """
    indent = re.search(r"\n([ \t]+)\"", before)
    text = json.dumps(data, indent=indent[1] if indent else 2, ensure_ascii=False)
    if not before or before.endswith("\n"):
        text += "\n"
    return text.replace("\n", "\r\n" if "\r\n" in before else "\n")


def keep_original(backups: Path | None, name: str, text: str) -> None:
    """Keep a file as it was before Evokai, spacing included."""
    if backups is not None:
        backups.mkdir(parents=True, exist_ok=True)
        write_text(backups / name, text, None)


def original(backups: Path | None, name: str, *same: dict[str, Any]) -> str | None:
    """The file as it was before Evokai, when it says the same as one of ``same``.

    Returns:
        Its text, or None (the person changed something since).
    """
    if backups is not None:
        with contextlib.suppress(ToolError):
            text, was = read_json(backups / name)
            if text.strip() and was in same:
                return text
    return None


_ADDRESS = re.compile(r"http://127\.0\.0\.1:\d+/\S*gw/anthropic")


def _ours(env: Mapping[str, Any]) -> bool:
    """Whether Evokai Desktop wrote the address in Claude Code's settings.

    An Evokai server of the person's own on this computer has the same kind of address: the mark
    beside the key tells them apart.

    Returns:
        True when it did.
    """
    marked = any(_header(x) == DESKTOP_HEADER for x in str(env.get(_HEADERS) or "").splitlines())
    return marked and bool(_ADDRESS.fullmatch(str(env.get(_URL) or "")))


def _header(line: str) -> str:
    return line.split(":", 1)[0].strip().lower()


COMPONENT = "evokai-in-claude-code"
"""The folder's name: how it is recognised in the settings."""
_ORIGINAL = "claude-settings-before-evokai.json"
_CA = "NODE_EXTRA_CA_CERTS"


class ClaudeCode:
    """Claude Code: ``env`` in ``~/.claude/settings.json``."""

    id = "claude_code"
    provider = "anthropic"

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        """Find its settings.

        Args:
            env: The environment (``CLAUDE_CONFIG_DIR`` moves the folder).
        """
        env = os.environ if env is None else env
        self.folder = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        self.path = self.folder / "settings.json"

    def installed(self) -> bool:
        """Whether the tool is on this computer.

        Returns:
            True when its folder or its command exists.
        """
        return self.folder.is_dir() or shutil.which("claude") is not None

    def _load(self) -> tuple[str, dict[str, Any]]:
        text, data = read_json(self.path)
        if not isinstance(data.get("env", {}), dict):
            raise ToolError(f"{self.path} has an unexpected shape")
        return text, data

    def state(self) -> State:
        """Where the tool points.

        Returns:
            The state.
        """
        try:
            _, data = self._load()
        except ToolError:
            return "unreadable"
        env = data.get("env") or {}
        if any(str(env.get(k) or "") not in ("", "0", "false") for k in _ELSEWHERE):
            return "other"
        if _ours(env):
            return "connected"
        headers = str(env.get(_HEADERS) or "").splitlines()
        if env.get(_URL) or any(_header(x) == KEY_HEADER for x in headers):
            return "other"
        return "disconnected" if self.installed() else "absent"

    def calls(self) -> list[Call]:
        """Where its settings send its messages.

        Returns:
            One address.
        """
        env = self._load()[1].get("env") or {}
        headers = header_lines(str(env.get(_HEADERS) or "").splitlines())
        return [Call(self.provider, f"{env.get(_URL)}/v1/messages", headers)]

    def connect(self, door: Door, backups: Path | None = None) -> None:
        """Point the tool at the gateway.

        Raises:
            ToolError: It points elsewhere, or its settings cannot be read.
        """
        before, data = self._load()
        if self.state() == "other":
            raise ToolError("Claude Code already uses another address")
        env = dict(data.get("env") or {})
        env[_URL] = f"{door.base}/gw/anthropic"
        mine = (f"{KEY_HEADER}: {door.key}", f"{DESKTOP_HEADER}: 1")
        env[_HEADERS] = "\n".join([*_others(env.get(_HEADERS)), *mine])
        _component(env, door.marks)
        if data.get("env") != env:
            if _URL not in (data.get("env") or {}):
                keep_original(backups, _ORIGINAL, before)
            write_text(self.path, dump_like(before, {**data, "env": env}), backups)

    def disconnect(self, backups: Path | None = None) -> bool:
        """Take the gateway out of the tool's settings.

        Returns:
            Whether something was removed.
        """
        before, data = self._load()
        env = dict(data.get("env") or {})
        if not _ours(env):
            return False
        del env[_URL]
        if rest := _others(env.get(_HEADERS)):
            env[_HEADERS] = "\n".join(rest)
        else:
            env.pop(_HEADERS, None)
        _component(env, None)
        data = {**data, "env": env}
        if not env:
            del data["env"]
        was = original(backups, _ORIGINAL, data, {**data, "env": {}})
        write_text(self.path, was or dump_like(before, data), backups)
        return True

    def trust(self, root: Path, backups: Path | None = None) -> bool:
        """Name the chats' certificate in the settings, where Claude Code reads no store of ours.

        Claude Desktop starts a Claude Code of its own with the computer's proxy: without this it
        refuses Evokai's certificate, and nothing works there. A certificate somebody else named
        stays.

        Returns:
            Whether Claude Code trusts it by its settings.
        """
        if not self.installed():
            return False
        before, data = self._load()
        env = dict(data.get("env") or {})
        if named := env.get(_CA) or os.environ.get(_CA):
            return bool(named == str(root))
        env[_CA] = str(root)
        write_text(self.path, dump_like(before, {**data, "env": env}), backups)
        return True

    def distrust(self, root: Path, backups: Path | None = None) -> None:
        """Name it no more."""
        before, data = self._load()
        env = dict(data.get("env") or {})
        if env.get(_CA) != str(root):
            return
        del env[_CA]
        data = {**data, "env": env}
        if not env:
            del data["env"]
        write_text(self.path, dump_like(before, data), backups)


def _component(env: dict[str, Any], folder: Path | None) -> None:
    """Name Evokai's component among those Claude Code loads, or take it out (``None``)."""
    before = [x for x in str(env.get(_COMPONENTS) or "").split(os.pathsep) if x]
    after = [x for x in before if Path(x).name != COMPONENT]
    if folder is not None:
        folder = folder / COMPONENT
        if os.pathsep not in str(folder):  # it could not be told from two folders
            _lay(folder)
            after.append(str(folder))
    if after:
        env[_COMPONENTS] = os.pathsep.join(after)
    elif before:
        del env[_COMPONENTS]


def _lay(folder: Path) -> None:
    """Write the component's files, those that changed: Claude Code reads them again by itself."""
    source = Path(__file__).with_name("claude_code")
    for path in source.rglob("*"):
        if path.is_file():
            said, target = path.read_bytes(), folder / path.relative_to(source)
            if not target.exists() or target.read_bytes() != said:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(said)


def _others(headers: Any) -> list[str]:
    """The person's own custom headers (one per line), without the gateway's.

    Returns:
        The lines.
    """
    lines = str(headers or "").splitlines()
    return [x for x in lines if x.strip() and _header(x) not in (KEY_HEADER, DESKTOP_HEADER)]


_BOM = "\ufeff"
_TOP = 'model_provider = "evokai"  # evokai desktop'
_BEGIN = "# evokai desktop: begin (added by Evokai, removed when it stops)"
_END = "# evokai desktop: end"
_WAS = "# evokai desktop, was: "
_TOP_KEY = re.compile(r"^[ \t]*model_provider[ \t]*=")
_TABLE = re.compile(r"^[ \t]*\[")


class Codex:
    """Codex: a model provider in ``~/.codex/config.toml`` that keeps the person's login."""

    id = "codex"
    provider = "openai"

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        """Find its settings.

        Args:
            env: The environment (``CODEX_HOME`` moves the folder).
        """
        env = os.environ if env is None else env
        self.folder = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
        self.path = self.folder / "config.toml"

    def installed(self) -> bool:
        """Whether the tool is on this computer.

        Returns:
            True when its folder or its command exists.
        """
        return self.folder.is_dir() or shutil.which("codex") is not None

    def _load(self) -> tuple[str, dict[str, Any]]:
        text = read_text(self.path)
        try:
            return text, tomllib.loads(text.removeprefix(_BOM))
        except tomllib.TOMLDecodeError as e:
            raise ToolError(f"{self.path} is not valid TOML") from e

    def state(self) -> State:
        """Where the tool points.

        Returns:
            The state.
        """
        try:
            text, data = self._load()
        except ToolError:
            return "unreadable"
        profile = (data.get("profiles") or {}).get(str(data.get("profile") or ""))
        if isinstance(profile, dict) and profile.get("model_provider", "evokai") != "evokai":
            return "other"  # the profile in use has a provider of its own
        if _BEGIN in text and data.get("model_provider") == "evokai":
            return "connected"
        if str(data.get("model_provider") or "openai") != "openai":
            return "other"
        return "disconnected" if self.installed() else "absent"

    def calls(self) -> list[Call]:
        """Where its settings send its messages.

        Returns:
            One address.
        """
        mine = (self._load()[1].get("model_providers") or {}).get("evokai") or {}
        headers = {str(k).lower(): str(v) for k, v in (mine.get("http_headers") or {}).items()}
        return [Call(self.provider, f"{mine.get('base_url')}/responses", headers)]

    def connect(self, door: Door, backups: Path | None = None) -> None:
        """Add the gateway as the tool's model provider.

        Raises:
            ToolError: Another provider is chosen, or its settings cannot be read or changed.
        """
        before, _ = self._load()
        if self.state() == "other":
            raise ToolError("Codex already uses another model provider")
        text = _without(before)
        mark = _BOM if text.startswith(_BOM) else ""
        text = text.removeprefix(_BOM)
        clean = tomllib.loads(text)
        if "evokai" in (clean.get("model_providers") or {}):
            raise ToolError("Codex already has a model provider called evokai")
        newline = "\r\n" if "\r\n" in text else "\n"
        lines = text.split(newline)
        top = next((i for i, x in enumerate(lines) if _TABLE.match(x)), len(lines))
        mine = next((i for i in range(top) if _TOP_KEY.match(lines[i])), None)
        if mine is None:
            lines.insert(0, _TOP)
        else:
            lines[mine : mine + 1] = [_TOP, _WAS + lines[mine]]
        block = [
            _BEGIN,
            "[model_providers.evokai]",
            'name = "Evokai"',
            f"base_url = {json.dumps(door.base + '/gw/openai/v1')}",
            'wire_api = "responses"',
            "requires_openai_auth = true",
            f"http_headers = {{ {json.dumps(KEY_HEADER)} = {json.dumps(door.key)} }}",
            _END,
        ]
        after = newline.join([*lines, *block, ""])
        # What is written must read as the person's settings and the provider, nothing else.
        want = {**clean, "model_provider": "evokai"}
        try:
            got = tomllib.loads(after)
        except tomllib.TOMLDecodeError as e:  # the providers written on one line, for instance
            raise ToolError(f"{self.path} cannot be changed safely") from e
        providers = got.get("model_providers", {})
        providers.pop("evokai", None)
        if not providers:
            got.pop("model_providers", None)
        if not want.get("model_providers"):
            want.pop("model_providers", None)
        if got != want or _without(after) != text:
            raise ToolError(f"{self.path} cannot be changed safely")
        if mark + after != before:
            write_text(self.path, mark + after, backups)

    def disconnect(self, backups: Path | None = None) -> bool:
        """Take the gateway out of the tool's settings.

        Returns:
            Whether something was removed.
        """
        before = read_text(self.path)
        after = _without(before)
        if after == before:
            return False
        write_text(self.path, after, backups)
        if not after.strip() and not self.path.is_symlink():
            self.path.unlink(missing_ok=True)  # Evokai made it
        return True


def _without(text: str) -> str:
    """A Codex configuration without what Evokai added, byte for byte as it was.

    Returns:
        The text.
    """
    if text.startswith(_BOM):
        return _BOM + _without(text.removeprefix(_BOM))
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)
    if _BEGIN in lines:
        a = lines.index(_BEGIN)
        # Codex writes this file too, and may put a table of the person's between the lines of the
        # block: only the lines Evokai wrote go.
        inside, rest = True, []
        for x in lines[a + 1 :]:
            if inside and _OURS.match(x):
                inside = x != _END
                continue
            rest.append(x)
            if _TABLE.match(x):
                inside = _END in lines[a:] and x == "[model_providers.evokai]"
        rest = [x for x in rest if x != _END]
        head = lines[:a]
        if rest != [""] and head[-1:] == [""]:
            head = head[:-1]
        lines = head + (rest[1:] if rest == [""] else rest)
    # Only the line under it: the same words may keep a line of another table (``mcp_servers``).
    out: list[str] = []
    freed = False
    for x in lines:
        if x != _TOP:
            out.append(x.removeprefix(_WAS) if freed else x)
        freed = x == _TOP
    return newline.join(out)


_OURS = re.compile(
    r"\[model_providers\.evokai\]$|name = \"Evokai\"$|base_url = |wire_api = "
    r"|requires_openai_auth = |http_headers = |# evokai desktop: end$"
)
"""The lines of the block Evokai adds."""


class Tool(Protocol):
    """A tool Evokai Desktop connects."""

    id: str
    provider: str
    path: Path

    def installed(self) -> bool:
        """Whether the tool is on this computer."""
        ...

    def state(self) -> State:
        """Where the tool points."""
        ...

    def calls(self) -> list[Call]:
        """Where the settings of a connected tool send its messages."""
        ...

    def connect(self, door: Door, backups: Path | None = None) -> None:
        """Point the tool at the gateway."""
        ...

    def disconnect(self, backups: Path | None = None) -> bool:
        """Take the gateway out of the tool's settings; whether something was removed."""
        ...


def tools(env: Mapping[str, str] | None = None) -> dict[str, Tool]:
    """The coding tools Evokai Desktop connects.

    Returns:
        By id.
    """
    from evokai.desktop.more_tools import GeminiCli, OpenCode, Vibe

    every: tuple[Tool, ...] = (
        ClaudeCode(env),
        Codex(env),
        GeminiCli(env),
        OpenCode(env),
        Vibe(env),
    )
    return {t.id: t for t in every}
