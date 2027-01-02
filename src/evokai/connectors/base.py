"""Ready connectors: MCP servers that ship with Evokai, enabled by configuration.

An application registers a connector like any MCP server (``mcp_servers`` with ``connector:`` and
``config:``); its tools reach the agents through the same toolbox, so the application's grants
apply to them item by item (the server, each tool, and tools that change data only with
confirmations). Every connector:

- is read-only unless ``writes: true``; its write tools are annotated destructive, so a turn stops
  for the user's confirmation before any of them runs, and server runs never get them;
- reads its secrets from environment variables named in the configuration (keys ending in
  ``_env``); a configuration that carries a secret in clear is refused, and so is a variable
  reserved to the deployment (``RESERVED_ENV_PREFIXES``) or, once the operator lists them in
  ``EVOKAI_CONNECTOR_SECRET_ENVS``, one not on the list (the admin API requires the list). An
  entry of the list may name the application and the server a variable is for (``Binding``);
- limits what it reaches (tables, operations and hosts, folders) and how much it returns.
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import logging
import os
import re
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any, ClassVar

import httpx
from pydantic import BaseModel, ConfigDict, model_validator

from evokai.core import outbound
from evokai.core.errors import BadRequest, ConfigError
from evokai.mcp.client import McpTool, ToolResult

log = logging.getLogger("evokai.connectors")

SECRET_KEY = re.compile(
    r"(secret|password|passwd|token|api_?key|private_?key|credential|dsn)$", re.I
)
"""A configuration key that names a secret: only its ``_env`` form is accepted."""
MAX_RESULT_CHARS = 12_000
MAX_FILE_BYTES = 50_000_000
"""The longest answer of a system, a file it gives included."""


async def fetch(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_bytes: int = MAX_FILE_BYTES,
    **kwargs: Any,
) -> httpx.Response:
    """A request whose answer is read up to a size (``evokai.core.outbound.read``).

    Args:
        http: The client.
        method: The method.
        url: The address, of a system the connector itself knows.
        max_bytes: The longest answer.
        **kwargs: As ``httpx.AsyncClient.request``.

    Returns:
        The response.

    Raises:
        BadRequest: It is longer (``too_large``).
    """
    follow = bool(kwargs.pop("follow_redirects", False))
    request = http.build_request(method, url, **kwargs)
    try:
        return await outbound.read(http, request, max_bytes=max_bytes, follow_redirects=follow)
    except outbound.AnswerTooLong as e:
        raise BadRequest(
            f"The file is larger than {max_bytes // 1_000_000} MB.", code="too_large"
        ) from e


def plaintext_secrets(config: Any, path: str = "") -> list[str]:
    """Keys of a configuration that hold a secret in clear (anywhere in it).

    Returns:
        Their dotted paths.
    """
    found: list[str] = []
    if isinstance(config, dict):
        for k, v in config.items():
            here = f"{path}.{k}" if path else str(k)
            if SECRET_KEY.search(str(k)) and not str(k).endswith("_env") and v not in (None, ""):
                found.append(here)
            found += plaintext_secrets(v, here)
    elif isinstance(config, list):
        for i, v in enumerate(config):
            found += plaintext_secrets(v, f"{path}[{i}]")
    return found


RESERVED_ENV_PREFIXES = (
    "EVOKAI_",
    "AWS_",
    "AZURE_",
    "ARM_",
    "MSI_",
    "IDENTITY_",
    "ECS_",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_API_KEY",
    "GEMINI_",
    "VERTEX",
    "OPENAI_",
    "ANTHROPIC_",
    "MISTRAL_",
    "COHERE_",
    "GROQ_",
    "XAI_",
    "DEEPSEEK_",
    "HF_",
    "HUGGING",
    "ELEVENLABS_",
    "DEEPGRAM_",
    "LANGFUSE_",
    "LOGFIRE_",
    "OTEL_",
    "SENTRY_",
    "APPLICATIONINSIGHTS_",
    "KUBERNETES_",
    "GITHUB_",
    "ACTIONS_",
    "REDIS",
    "POSTGRES",
    "PGPASS",
    "PGUSER",
    "PGHOST",
    "DATABASE_URL",
)
"""Environment variables a connector never reads, whatever the allow-list says: the deployment's
own settings and keys, cloud and model provider credentials, the runtime's own services."""
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,119}$")
_unlisted_warned: set[str] = set()
_allow: list[str] | None = None


def configure(settings: Any) -> None:
    """Set the process's allow-list from the settings (the services do).

    Args:
        settings: ``evokai.core.config.Settings``.
    """
    global _allow
    _allow = list(settings.connector_secret_envs)


def allowed_envs() -> list[str]:
    """``EVOKAI_CONNECTOR_SECRET_ENVS`` (from the environment when the services did not set it).

    Returns:
        Names and patterns.
    """
    if _allow is None:
        from evokai.core.config import get_settings

        return list(get_settings().connector_secret_envs)
    return _allow


def reserved_env(name: str) -> bool:
    """Whether an environment variable is one a connector may never read.

    Returns:
        True for the names in ``RESERVED_ENV_PREFIXES`` (case-insensitive).
    """
    upper = name.upper()
    return any(upper.startswith(p) for p in RESERVED_ENV_PREFIXES)


ANYWHERE = "*"
"""The server of a check made before it is known where a value goes."""


@dataclass(frozen=True)
class Binding:
    """An entry of ``EVOKAI_CONNECTOR_SECRET_ENVS``.

    ``NAME``, ``NAME@application``, ``NAME:host`` or ``NAME@application:host``; the name and the
    host may be patterns.

    Without an application the variable is for all of them; without a host it may be sent to any
    server a configuration names.
    """

    name: str
    application: str | None = None
    host: str | None = None

    @classmethod
    def of(cls, entry: str) -> Binding:
        """Read an entry.

        Returns:
            It.
        """
        left, _, host = entry.strip().partition(":")
        name, _, application = left.partition("@")
        return cls(name.strip(), application.strip() or None, host.strip().lower() or None)

    def names(self, name: str) -> bool:
        """Whether it is about a variable.

        Returns:
            True when the name matches.
        """
        return bool(self.name) and fnmatch.fnmatchcase(name, self.name)

    def serves(self, application: str | None, host: str | None = ANYWHERE) -> bool:
        """Whether an application may send the variable to a server.

        Args:
            application: Its slug; None: not known here.
            host: The server; ``ANYWHERE``: not known yet; None: nowhere a list can name.

        Returns:
            True when nothing in the entry says otherwise.
        """
        if self.application and application is not None and self.application != application:
            return False
        if self.host and host != ANYWHERE:
            return fnmatch.fnmatchcase((host or "").lower().rstrip("."), self.host)
        return True


def env_listed(
    name: str, allow: list[str], *, application: str | None = None, host: str | None = ANYWHERE
) -> bool:
    """Whether a list of environment variables has one for an application and a server.

    Returns:
        True when an entry (``Binding``) allows it.
    """
    return any(b.names(name) and b.serves(application, host) for b in map(Binding.of, allow))


def granted_to(name: str, allow: list[str], application: str) -> bool:
    """Whether the operator lists a variable for one application by its name.

    Returns:
        True with an entry such as ``NAME@application``.
    """
    return any(b.names(name) and b.application == application for b in map(Binding.of, allow))


def env_refusal(
    name: str,
    allow: list[str],
    *,
    listed_only: bool,
    application: str | None = None,
    host: str | None = ANYWHERE,
) -> str | None:
    """Why a connector may not read an environment variable, if it may not.

    Args:
        name: The variable a configuration names.
        allow: ``EVOKAI_CONNECTOR_SECRET_ENVS`` (``Binding``).
        listed_only: Refuse a name the list does not have even when the list is empty (a
            configuration saved through the admin API).
        application: The slug of the application whose configuration it is, when known.
        host: The server the value is sent to (``Binding.serves``).

    Returns:
        The reason, or None when it may.
    """
    if not _ENV_NAME.match(name):
        return f"{name!r} is not an environment variable name"
    if reserved_env(name):
        return f"{name} is reserved to the deployment and never given to a connector"
    if not allow and not listed_only:
        return None
    found = [b for b in map(Binding.of, allow) if b.names(name)]
    if not found:
        return f"{name} is not in EVOKAI_CONNECTOR_SECRET_ENVS"
    if not env_listed(name, allow, application=application, host=host):
        return f"{name} is listed in EVOKAI_CONNECTOR_SECRET_ENVS for another application or server"
    return None


def env_names(config: Any) -> list[str]:
    """The environment variables a configuration names (values of keys ending in ``_env``).

    Returns:
        The names, in order.
    """
    found: list[str] = []
    if isinstance(config, dict):
        for k, v in config.items():
            if str(k).endswith("_env") and isinstance(v, str) and v:
                found.append(v)
            else:
                found += env_names(v)
    elif isinstance(config, list):
        for v in config:
            found += env_names(v)
    return found


def check_env_names(
    config: Any, allow: list[str], *, listed_only: bool, application: str | None = None
) -> None:
    """Refuse a configuration that names an environment variable a connector may not read.

    Args:
        config: The configuration.
        allow: ``EVOKAI_CONNECTOR_SECRET_ENVS``.
        listed_only: As ``env_refusal``.
        application: The slug of the application it belongs to, when known.

    Raises:
        BadRequest: With every refused name and why (``connector_env``).
    """
    problems = [
        r
        for n in env_names(config)
        if (r := env_refusal(n, allow, listed_only=listed_only, application=application))
    ]
    if problems:
        raise BadRequest(
            "; ".join(problems) + ". The operator lists the variables connectors may read in "
            "EVOKAI_CONNECTOR_SECRET_ENVS.",
            code="connector_env",
        )


def secret(name: str | None, what: str, *, host: str | None = None) -> str:
    """A secret from the environment variable a configuration names.

    The variable must not be reserved to the deployment (``RESERVED_ENV_PREFIXES``) and, when the
    operator set ``EVOKAI_CONNECTOR_SECRET_ENVS``, must be on it.

    Args:
        name: The variable.
        what: Names the connector in a refusal.
        host: The host the value is sent to, when the configuration chooses it.

    Returns:
        The value.

    Raises:
        ConfigError: No variable named, one a connector may not read, or it is empty.
    """
    allow = allowed_envs()
    if name and (why := env_refusal(name, allow, listed_only=False, host=host)):
        raise ConfigError(f"{what}: {why}")
    value = os.environ.get(name or "", "") if name else ""
    if not value:
        raise ConfigError(f"{what}: set the environment variable {name or '(none named)'}")
    if not allow and name not in _unlisted_warned:
        _unlisted_warned.add(name or "")
        log.warning(
            "connector_secret_env_unlisted",
            extra={"env": name, "hint": "list it in EVOKAI_CONNECTOR_SECRET_ENVS"},
        )
    return value


_DIGEST_KEY = os.urandom(32)


def digest(*parts: str) -> str:
    """A key for something remembered that only who holds all its parts may have again.

    Returns:
        A keyed hash (the key is the process's own).
    """
    text = json.dumps(parts).encode()
    return hmac.new(_DIGEST_KEY, text, hashlib.sha256).hexdigest()


class ConnectorConfig(BaseModel):
    """What every connector accepts."""

    model_config = ConfigDict(extra="forbid")

    writes: bool = False
    """Offer the tools that change data (each one asks the user to confirm first)."""
    max_result_chars: int = MAX_RESULT_CHARS

    @model_validator(mode="before")
    @classmethod
    def _no_plaintext_secrets(cls, data: Any) -> Any:
        if bad := plaintext_secrets(data):
            raise ValueError(
                "secrets come from the environment: use "
                + ", ".join(f"{k}_env" for k in bad)
                + " with the name of an environment variable"
            )
        return data


def tool(
    name: str,
    description: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
    *,
    writes: bool = False,
) -> McpTool:
    """A tool definition with its annotations.

    Returns:
        The tool (read-only, or destructive when it writes).
    """
    schema: dict[str, Any] = {"type": "object", "properties": properties or {}}
    if required:
        schema["required"] = required
    return McpTool(
        name=name,
        description=description,
        input_schema=schema,
        read_only=not writes,
        destructive=writes,
    )


def as_text(value: Any, limit: int) -> str:
    """A tool result as text for the model, clipped.

    Returns:
        JSON (or the text itself), at most ``limit`` characters.
    """
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 40] + "\n[... cut: result too long]"


class Connector(ABC):
    """A connector: tools listed and called in process, like an MCP server's."""

    kind: ClassVar[str]
    title: ClassVar[str]
    Config: ClassVar[type[ConnectorConfig]]
    max_file_bytes: int = MAX_FILE_BYTES
    """The longest file it downloads (a knowledge base sets its own limit)."""

    def __init__(self, name: str, config: ConnectorConfig) -> None:
        """Bind the connector to its configuration.

        Args:
            name: The MCP server name it is registered under.
            config: Its validated configuration.
        """
        self.name = name
        self.config = config

    @abstractmethod
    def tools(self) -> list[McpTool]:
        """The tools this configuration offers.

        Returns:
            Tools (write tools only with ``writes: true``).
        """

    @abstractmethod
    async def run(self, tool_name: str, args: dict[str, Any]) -> Any:
        """Run a tool.

        Returns:
            A JSON-able result (or text).
        """

    async def close(self) -> None:  # ruff: ignore[empty-method-without-abstract-decorator] (optional hook)
        """Release connections."""

    # The McpClient interface, so a toolbox routes calls here like to any server.

    async def list_tools(self) -> list[McpTool]:
        """The tools, as an MCP server would list them.

        Returns:
            Tools, with the server's name.
        """
        return [replace(t, server=self.name) for t in self.tools()]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        """Call a tool; a refusal or failure becomes a result the model can read.

        Returns:
            The result.
        """
        return await self.call_with(name, arguments, self.run)

    async def call_with(
        self,
        name: str,
        arguments: dict[str, Any],
        run: Callable[[str, dict[str, Any]], Awaitable[Any]],
    ) -> ToolResult:
        """Call a tool through ``run`` (the connector's own, or one bound to a person).

        Returns:
            The result; a refusal or failure becomes one the model can read.
        """
        known = {t.name: t for t in self.tools()}
        if name not in known:
            return ToolResult(ok=False, text=f"Unknown tool: {name}")
        try:
            out = await run(name, arguments or {})
        except (BadRequest, ConfigError, ValueError, PermissionError, LookupError) as e:
            return ToolResult(ok=False, text=f"Error: {getattr(e, 'message', None) or e}")
        except Exception as e:
            return ToolResult(
                ok=False, text=f"Error: the {self.kind} connector failed ({type(e).__name__})."
            )
        return ToolResult(ok=True, text=as_text(out, self.config.max_result_chars))
