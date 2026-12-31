"""Connect OpenCode, Gemini CLI and Mistral Vibe to the local gateway, and put their settings back.

The same rules as ``evokai.desktop.tools``: a setting the person made is never replaced, a file that
does not parse is not touched, and what Evokai added is recognisable in the file itself.

What these three send elsewhere whatever their settings say was looked at with the tools
themselves (December 2026), and is told on the Protection page:

- OpenCode with a ChatGPT login goes straight to OpenAI, and reads its address only with an API
  key. An address for a provider without a key would only fill its list with models nobody can use:
  only the providers with a key saved in OpenCode are connected.
- Gemini CLI reads one ``.env`` file: a project that has its own hides the person's.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar, Protocol, runtime_checkable

from evokai.desktop.tools import (
    Call,
    Door,
    State,
    ToolError,
    dump_like,
    header_lines,
    keep_original,
    original,
    read_json,
    read_text,
    write_text,
)
from evokai.gateway.relay import DESKTOP_HEADER, KEY_HEADER
from evokai.gateway.tools import TOOL_HEADER

_ADDRESS = re.compile(r"http://127\.0\.0\.1:\d+/\S*gw/\w+")


def _headers(door: Door, tool: str) -> dict[str, str]:
    return {KEY_HEADER: door.key, TOOL_HEADER: tool, DESKTOP_HEADER: "1"}


@runtime_checkable
class Noting(Protocol):
    """A tool that sends something elsewhere whatever its settings say."""

    def notes(self) -> list[str]:
        """What stays outside: codes the page explains."""
        ...


class OpenCode:
    """OpenCode: ``provider`` in ``~/.config/opencode/opencode.json``."""

    id = "opencode"
    provider = "openai"
    ROUTES: ClassVar = {
        "anthropic": ("anthropic/v1", "ANTHROPIC_API_KEY"),
        "openai": ("openai/v1", "OPENAI_API_KEY"),
        "google": ("google/v1beta", "GEMINI_API_KEY"),
        "mistral": ("mistral/v1", "MISTRAL_API_KEY"),
    }
    """Each provider's address on the gateway, and the variable its key may be in."""
    CALLS: ClassVar = {
        "anthropic": "messages",
        "openai": "responses",
        "google": "models/{model}:generateContent",
        "mistral": "chat/completions",
    }
    """What OpenCode adds to each address for a message."""
    ORIGINAL: ClassVar = "opencode-before-evokai.json"

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        """Find its settings (``XDG_CONFIG_HOME`` and ``XDG_DATA_HOME`` move the folders)."""
        self.env = os.environ if env is None else env
        config = Path(self.env.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        data = Path(self.env.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        self.folder = config / "opencode"
        self.path = self.folder / "opencode.json"
        self.auth = data / "opencode" / "auth.json"

    def installed(self) -> bool:
        """Whether the tool is on this computer.

        Returns:
            True when its settings or its command exist.
        """
        return self.folder.is_dir() or self.auth.exists() or bool(shutil.which("opencode"))

    def _logins(self) -> dict[str, str]:
        """How the person signed in to each provider (``api`` or ``oauth``), never the key.

        Returns:
            Provider to kind.
        """
        with contextlib.suppress(ToolError):
            rows = read_json(self.auth)[1]
            return {k: str(v.get("type")) for k, v in rows.items() if isinstance(v, dict)}
        return {}

    def _load(self) -> tuple[str, dict[str, Any]]:
        text, data = read_json(self.path)
        providers = data.get("provider", {})
        if not isinstance(providers, dict) or not all(
            isinstance(p, dict) and isinstance(p.get("options", {}), dict)
            for p in providers.values()
        ):
            raise ToolError(f"{self.path} has an unexpected shape")
        return text, data

    def _wanted(self, data: dict[str, Any]) -> list[str]:
        logins = self._logins()
        own = data.get("provider") or {}
        return [
            p
            for p, (_, variable) in self.ROUTES.items()
            if logins.get(p) == "api"
            or (
                logins.get(p) != "oauth"
                and (self.env.get(variable) or (own.get(p, {}).get("options") or {}).get("apiKey"))
            )
        ]

    @staticmethod
    def _ours(provider: dict[str, Any]) -> bool:
        options = provider.get("options") or {}
        headers = options.get("headers")
        return (
            isinstance(headers, dict)
            and DESKTOP_HEADER in headers
            and bool(_ADDRESS.match(str(options.get("baseURL") or "")))
        )

    def state(self) -> State:
        """Where the tool points.

        Returns:
            The state.
        """
        try:
            _, data = self._load()
            beside = read_text(self.path.with_suffix(".jsonc"))
        except ToolError:
            return "unreadable"
        rows = {p: v for p, v in (data.get("provider") or {}).items() if p in self.ROUTES}
        ours = {p for p, v in rows.items() if self._ours(v)}
        if '"baseURL"' in beside or any(
            (v.get("options") or {}).get("baseURL") for p, v in rows.items() if p not in ours
        ):
            return "other"
        if not self.installed():
            return "absent"
        wanted = set(self._wanted(data))
        if not wanted:
            return "login" if self.notes() else "nokey"
        return "connected" if ours == wanted else "disconnected"

    def notes(self) -> list[str]:
        """What stays outside whatever the settings say.

        Returns:
            Codes the page explains.
        """
        return ["chatgpt_login"] if self._logins().get("openai") == "oauth" else []

    def calls(self) -> list[Call]:
        """Where its settings send its messages.

        Returns:
            One address for each provider with a key.
        """
        rows = self._load()[1].get("provider") or {}
        out = []
        for p, more in self.CALLS.items():
            if p in rows and self._ours(rows[p]):
                said = rows[p]["options"]
                headers = {str(k).lower(): str(v) for k, v in said["headers"].items()}
                out.append(Call(p, f"{said['baseURL']}/{more}", headers))
        return out

    def connect(self, door: Door, backups: Path | None = None) -> None:
        """Point the providers with a key at the gateway.

        Raises:
            ToolError: One points elsewhere, or the settings cannot be read.
        """
        before, data = self._load()
        if self.state() == "other":
            raise ToolError("OpenCode already uses another address")
        if not any(self._ours(v) for v in (data.get("provider") or {}).values()):
            keep_original(backups, self.ORIGINAL, before)
        wanted = self._wanted(data)
        providers = dict(self._clean(data).get("provider") or {})
        for p in wanted:
            own = providers.get(p) or {}
            options = own.get("options") or {}
            headers = options.get("headers")
            headers = {**(headers if isinstance(headers, dict) else {}), **_headers(door, self.id)}
            address = f"{door.base}/gw/{self.ROUTES[p][0]}"
            providers[p] = {**own, "options": {**options, "baseURL": address, "headers": headers}}
        if providers != (data.get("provider") or {}):
            write_text(self.path, dump_like(before, {**data, "provider": providers}), backups)

    def disconnect(self, backups: Path | None = None) -> bool:
        """Take the gateway out of the tool's settings.

        Returns:
            Whether something was removed.
        """
        before, data = self._load()
        clean = self._clean(data)
        if clean == data:
            return False
        was = original(backups, self.ORIGINAL, clean)
        if clean or was:
            write_text(self.path, was or dump_like(before, clean), backups)
        else:
            self.path.unlink()  # Evokai made it
        return True

    def _clean(self, data: dict[str, Any]) -> dict[str, Any]:
        """The settings without what Evokai added.

        Returns:
            The settings.
        """
        providers = dict(data.get("provider") or {})
        ours = [p for p, v in providers.items() if self._ours(v)]
        if not ours:
            return data
        for p in ours:
            options = {k: v for k, v in providers[p]["options"].items() if k != "baseURL"}
            mine = (KEY_HEADER, TOOL_HEADER, DESKTOP_HEADER)
            headers = {k: v for k, v in options.pop("headers").items() if k not in mine}
            options |= {"headers": headers} if headers else {}
            rest = {k: v for k, v in providers.pop(p).items() if k != "options"}
            rest |= {"options": options} if options else {}
            if rest:
                providers[p] = rest
        data = {k: v for k, v in data.items() if k != "provider"}
        return {**data, "provider": providers} if providers else data


_BEGIN = "# evokai desktop: begin (added by Evokai, removed when it stops)"
_END = "# evokai desktop: end"


def _without_block(text: str) -> str:
    """A file without the block Evokai added at its end, byte for byte as it was.

    Returns:
        The text.
    """
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)
    if _BEGIN not in lines or _END not in lines[lines.index(_BEGIN) :]:
        return text
    a = lines.index(_BEGIN)
    b = lines.index(_END, a)
    head, tail = lines[:a], lines[b + 1 :]
    if head[-1:] == [_JOIN]:
        head = head[:-1]
        tail = tail[1:] if tail == [""] else tail
    return newline.join([*head, *tail])


_JOIN = "# evokai desktop: the line above ended the file"
"""Written when the person's last line had no line break, so that it is left without one."""


def _with_block(text: str, block: list[str]) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)
    join = [_JOIN] if lines[-1:] != [""] else []
    head = lines if join else lines[:-1]
    return newline.join([*head, *join, _BEGIN, *block, _END, ""])


class GeminiCli:
    """Gemini CLI: two variables in ``~/.gemini/.env``, used with a Gemini API key."""

    id = "gemini_cli"
    provider = "google"
    URL = "GOOGLE_GEMINI_BASE_URL"
    HEADERS = "GEMINI_CLI_CUSTOM_HEADERS"

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        """Find its settings (``GEMINI_CLI_HOME`` moves the person's folder)."""
        env = os.environ if env is None else env
        home = Path(env.get("GEMINI_CLI_HOME") or Path.home())
        self.folder = home / ".gemini"
        self.settings = self.folder / "settings.json"
        own, common = self.folder / ".env", home / ".env"
        # It reads the first of the two that exists: a new file must not hide the other.
        self.path = common if common.exists() and not own.exists() else own

    def installed(self) -> bool:
        """Whether the tool is on this computer.

        Returns:
            True when it has settings or its command exists.
        """
        return self.settings.exists() or bool(shutil.which("gemini"))

    def _login(self) -> str:
        """How the person signed in.

        Returns:
            ``gemini-api-key``, another way, or nothing yet.
        """
        data = read_json(self.settings)[1]
        for step in ("security", "auth", "selectedType"):
            data = data.get(step) if isinstance(data, dict) else None
        return str(data or "")

    def _names(self, text: str) -> set[str]:
        rows = re.findall(r"^[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)[ \t]*=", text, re.M)
        return set(rows) & {self.URL, self.HEADERS}

    def state(self) -> State:
        """Where the tool points.

        Returns:
            The state.
        """
        try:
            text = read_text(self.path)
            login = self._login()
        except ToolError:
            return "unreadable"
        if self._names(_without_block(text)):
            return "other"
        if not self.installed():
            return "absent"
        if login != "gemini-api-key":
            return "login" if login else "nokey"
        return "connected" if _BEGIN in text else "disconnected"

    def notes(self) -> list[str]:
        """What stays outside whatever the settings say.

        Returns:
            Codes the page explains.
        """
        return ["project_env"]

    def calls(self) -> list[Call]:
        """Where its settings send its messages.

        Returns:
            One address.
        """
        said = dict(re.findall(r"^(\w+)=\"(.*)\"[ \t]*\r?$", read_text(self.path), re.M))
        headers = header_lines(said.get(self.HEADERS, "").split(", "))
        url = f"{said.get(self.URL)}/v1beta/models/{{model}}:generateContent"
        return [Call(self.provider, url, headers)]

    def connect(self, door: Door, backups: Path | None = None) -> None:
        """Point the tool at the gateway.

        Raises:
            ToolError: It points elsewhere, or its settings cannot be read.
        """
        before = read_text(self.path)
        if self.state() == "other":
            raise ToolError("Gemini CLI already uses another address")
        headers = ", ".join(f"{k}: {v}" for k, v in _headers(door, self.id).items())
        block = [f'{self.URL}="{door.base}/gw/google"', f'{self.HEADERS}="{headers}"']
        after = _with_block(_without_block(before), block)
        if after != before:
            write_text(self.path, after, backups)

    def disconnect(self, backups: Path | None = None) -> bool:
        """Take the gateway out of the tool's settings.

        Returns:
            Whether something was removed.
        """
        return _take_out(self.path, backups)


def _take_out(path: Path, backups: Path | None) -> bool:
    before = read_text(path)
    after = _without_block(before)
    if after == before:
        return False
    if after.strip() or path.is_symlink():
        write_text(path, after, backups)
    else:
        path.unlink()  # Evokai made it
    return True


class Vibe:
    """Mistral Vibe: the ``mistral`` provider in ``~/.vibe/config.toml``."""

    id = "vibe"
    provider = "mistral"

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        """Find its settings (``VIBE_HOME`` moves the folder)."""
        env = os.environ if env is None else env
        self.folder = Path(env.get("VIBE_HOME") or Path.home() / ".vibe")
        self.path = self.folder / "config.toml"

    def installed(self) -> bool:
        """Whether the tool is on this computer.

        Returns:
            True when its folder or its command exists.
        """
        return self.folder.is_dir() or bool(shutil.which("vibe"))

    @staticmethod
    def _parse(text: str, path: Path) -> dict[str, Any]:
        try:
            return tomllib.loads(text.removeprefix("\ufeff"))
        except tomllib.TOMLDecodeError as e:
            raise ToolError(f"{path} is not valid TOML") from e

    def state(self) -> State:
        """Where the tool points.

        Returns:
            The state.
        """
        try:
            text = read_text(self.path)
            self._parse(text, self.path)
            own = self._parse(_without_block(text), self.path)
        except ToolError:
            return "unreadable"
        rows = own.get("providers") or []
        if any(isinstance(p, dict) and p.get("name") == "mistral" for p in rows):
            return "other"
        if _BEGIN in text:
            return "connected"
        return "disconnected" if self.installed() else "absent"

    def notes(self) -> list[str]:
        """What stays outside whatever the settings say.

        Returns:
            Codes the page explains.
        """
        return ["voice"]

    def calls(self) -> list[Call]:
        """Where its settings send its messages.

        Returns:
            One address.
        """
        rows = self._parse(read_text(self.path), self.path).get("providers") or []
        mine = next((p for p in rows if p.get("name") == "mistral"), {})
        headers = {str(k).lower(): str(v) for k, v in (mine.get("extra_headers") or {}).items()}
        return [Call(self.provider, f"{mine.get('api_base')}/chat/completions", headers)]

    def connect(self, door: Door, backups: Path | None = None) -> None:
        """Point the tool at the gateway.

        Raises:
            ToolError: Its provider is the person's own, or the settings cannot be changed.
        """
        before = read_text(self.path)
        if self.state() == "other":
            raise ToolError("Mistral Vibe already has a provider of its own")
        clean = _without_block(before)
        headers = ", ".join(
            f"{json.dumps(k)} = {json.dumps(v)}" for k, v in _headers(door, self.id).items()
        )
        block = [
            "[[providers]]",
            'name = "mistral"',
            f"api_base = {json.dumps(door.base + '/gw/mistral/v1')}",
            'api_key_env_var = "MISTRAL_API_KEY"',
            'browser_auth_base_url = "https://console.mistral.ai"',
            'browser_auth_api_base_url = "https://console.mistral.ai/api"',
            'backend = "mistral"',
            "preserve_api_base = true",
            f"extra_headers = {{ {headers} }}",
        ]
        after = _with_block(clean, block)
        # What is written must read as the person's settings and the provider, nothing else.
        try:
            got = self._parse(after, self.path)
        except ToolError as e:
            raise ToolError(f"{self.path} cannot be changed safely") from e
        rest = [p for p in got.pop("providers", []) if p.get("name") != "mistral"]
        want = self._parse(clean, self.path)
        if rest != want.pop("providers", []) or got != want or _without_block(after) != clean:
            raise ToolError(f"{self.path} cannot be changed safely")
        if after != before:
            write_text(self.path, after, backups)

    def disconnect(self, backups: Path | None = None) -> bool:
        """Take the gateway out of the tool's settings.

        Returns:
            Whether something was removed.
        """
        return _take_out(self.path, backups)
