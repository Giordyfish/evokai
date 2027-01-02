"""The MCP servers of an agent, as seen in one session.

- Clients are reused per (server, credential) for a few minutes, so a conversation does not
  re-handshake on every step; so are tool lists (``TOOLS_TTL``), each kept for one server, as it
  is configured, and one credential (and, for a delegated connector, one person): a list is never
  reused for another caller, and the grants filter it at every turn. A failed call forgets the
  list it came from, and so does a change to the application's servers.
- A server that does not answer drops its tools for this turn; the agent goes on without them.
- Two servers exposing the same tool name is a configuration error (calls would be ambiguous).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlsplit

import httpx

from evokai import environments
from evokai.agents.definitions import AgentDef
from evokai.assistant.delegation import is_delegation
from evokai.core.errors import AppError, ConfigError
from evokai.core.security import Keyring
from evokai.core.util import TtlCache, new_id, utcnow
from evokai.db import models as m
from evokai.db.repositories import Store
from evokai.mcp.changes import CONTROL as CHANGES
from evokai.mcp.changes import ToolChanges
from evokai.mcp.client import McpClient, McpTool, ToolResult

if TYPE_CHECKING:
    from evokai.grants import Grants

log = logging.getLogger("evokai.mcp")

EVAL_ORIGINS = "eval_credential_origins"
"""The application default with the addresses its test credential (``eval_credential``) was set for:
those of its ``forward_user`` servers when an owner set it. An operator who adds or moves a server
does not get it sent there."""


def origin(url: str | None) -> str:
    """The scheme, host and port of an address, as one text.

    Returns:
        The origin, empty when there is none.
    """
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port or {"https": 443, "http": 80}.get(parts.scheme.lower())
    except ValueError:
        return ""
    return f"{parts.scheme.lower()}://{(parts.hostname or '').lower()}:{port}"


def forwarded_origins(servers: list[m.McpServerRecord]) -> list[str]:
    """The addresses that receive the person's own credential.

    Returns:
        Origins, sorted.
    """
    return sorted({origin(s.url) for s in servers if s.auth == "forward_user"})


SLOW_MS = 2_000
"""A server that takes longer than this to list its tools is reported as slow."""
TOOLS_TTL = 300
"""Seconds a server's tool list is reused for the same credential. A list could take seconds to
fetch (a server that checks the person's token): it was fetched again every minute, so on the first
turn of most conversations."""
RECHECK = timedelta(minutes=10)
"""How often a server's unchanged listing is written down (status and latency)."""


def tool_info(t: McpTool) -> dict[str, Any]:
    """What the console keeps of a listed tool.

    Returns:
        name, description, readOnly, destructive, mutating.
    """
    return {
        "name": t.name,
        "description": (t.description or "")[:500],
        "readOnly": t.read_only,
        "destructive": t.destructive,
        "mutating": t.mutating,
    }


def status_of(latency_ms: int) -> str:
    """The status of a listing from its latency: ok or slow.

    Returns:
        The status.
    """
    return "slow" if latency_ms > SLOW_MS else "ok"


class ToolSource(Protocol):
    """Where a tool call goes: an MCP server's client, or a connector served in process."""

    name: str

    async def list_tools(self) -> list[McpTool]:
        """The tools."""
        ...

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        """Call a tool."""
        ...


WORKER_TOKEN_TTL = 300
"""Seconds a capability worker's call token lives at most (and only while its turn runs)."""


def worker_run_key(run_id: str) -> str:
    """The shared mark of a turn or run whose workers may still call models.

    Returns:
        The key.
    """
    return f"worker-run:{run_id}"


@dataclass
class Toolbox:
    """The app tools available in a turn and where each call goes."""

    tools: list[McpTool] = field(default_factory=list)
    routes: dict[str, tuple[ToolSource, str]] = field(default_factory=dict)
    """Tool name as the model sees it → (client, the server's own tool name)."""
    unavailable: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)
    """Tools left out because their version waits for approval (``tools.changes`` enforced)."""
    meta: dict[str, dict[str, Any]] = field(default_factory=dict)
    """The ``_meta`` of each server's calls, by server (servers with ``auth: secret``: the
    conversation, so a capability worker keeps its browser or pod per conversation)."""
    stale: dict[str, Any] = field(default_factory=dict)
    """By tool name, what forgets the cached list the tool came from (a failed call: the server
    may have changed its tools)."""

    def names(self) -> set[str]:
        """Tool names.

        Returns:
            The set of names.
        """
        return {t.name for t in self.tools}

    def mutating(self) -> set[str]:
        """Tools that change data (they need confirmation).

        Returns:
            The set of names.
        """
        return {t.name for t in self.tools if t.mutating}

    def server_of(self, name: str) -> str | None:
        """The MCP server a tool comes from (for traces).

        Returns:
            The server's name, or None for a tool that is not the application's.
        """
        route = self.routes.get(name)
        return getattr(route[0], "name", None) if route else None

    def concurrent(self, name: str) -> bool:
        """Whether calls of a tool may be in flight together (``batch_tool_calls``).

        Only a tool of an MCP server reached over HTTP with the turn's credential, and not one
        whose calls carry the conversation (a server that keeps state per conversation): a
        connector served in process or a capability worker takes one call at a time.

        Returns:
            True when it may.
        """
        route = self.routes.get(name)
        if route is None or not isinstance(route[0], McpClient):
            return False
        return getattr(route[0], "name", "") not in self.meta

    async def call(self, name: str, arguments: dict) -> ToolResult:
        """Call a tool. Failures become a result the model can read, never an exception.

        Args:
            name: Tool name as the model sees it.
            arguments: Tool arguments.

        Returns:
            The result.
        """
        route = self.routes.get(name)
        if not route:
            return ToolResult(ok=False, text=f"Strumento sconosciuto: {name}")
        client, own_name = route
        try:
            meta = self.meta.get(getattr(client, "name", ""))
            if meta and isinstance(client, McpClient):
                return await client.call_tool(own_name, arguments, meta)
            return await client.call_tool(own_name, arguments)
        except Exception as e:
            log.warning(
                "mcp_call_failed",
                extra={"server": client.name, "tool": name, "error": type(e).__name__},
            )
            forget = self.stale.get(name)
            if forget is not None:
                forget()
            return ToolResult(ok=False, text="Error: the tool did not answer.")


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class McpRegistry:
    """Builds toolboxes from an application's registered servers."""

    def __init__(
        self, http: httpx.AsyncClient, store: Store, keyring: Keyring, shared: Any = None
    ) -> None:
        """Create the registry.

        Args:
            http: Shared HTTP client.
            store: Repositories.
            keyring: To decrypt server secrets and sign capability workers' call tokens.
            shared: State shared by the instances (which turns may still call models through a
                worker).
        """
        self.http = http
        self.store = store
        self.keyring = keyring
        self.shared = shared
        self._servers: TtlCache[str, list[m.McpServerRecord]] = TtlCache(200, 30)
        self._clients: TtlCache[tuple[str, str, str], McpClient] = TtlCache(1_000, 300)
        self._tools: TtlCache[tuple[str, ...], list[McpTool]] = TtlCache(1_000, TOOLS_TTL)
        self.announce: Callable[[str], None] | None = None
        """Tells the other instances that an application's servers changed."""
        self._generation: dict[str, int] = {}
        """By application: bumped when its servers change (``forget``), so no list read before
        the change is used after it."""
        self._notes: set[asyncio.Task[None]] = set()
        """Listings being written down for the console (``_seen``), not awaited by the turn."""
        self._connectors: dict[str, tuple[str, Any]] = {}
        """Connector servers by id: (configuration hash, connector). Built once, kept while the
        configuration is the same."""
        self.connections: Any = None
        """The per-user OAuth connections (``evokai.connections.service.ConnectionService``),
        which delegated connectors act with; set by the services."""
        self.changes = ToolChanges(store)
        self.policy: Callable[[m.Application | None, Any], Any] | None = None
        """The effective security policy of an application's agent; set by the services. Without
        it no control applies."""
        self.own_url: str | None = None
        """Evokai's own admin MCP server: its tools change only with the version installed."""

    async def _app_servers(self, application_id: str) -> list[m.McpServerRecord]:
        hit = self._servers.get(application_id)
        if hit is None:
            hit = await self.store.mcp_servers.all(application_id)
            self._servers.set(application_id, hit)
        return hit

    def client_for(
        self,
        server: m.McpServerRecord,
        credential: str | None,
        subject: str | None = None,
    ) -> tuple[ToolSource, str]:
        """The client of a server for a credential (a connector needs none).

        Args:
            server: The server.
            credential: The session's forwarded credential, for ``forward_user`` servers.
            subject: The person a delegated connector acts as (``microsoft_365``,
                ``google_workspace``), with their own OAuth connection.

        Returns:
            The client and the key of its credential (for caches). A forward_user server without
            a credential, an unreadable secret or an invalid connector configuration raise
            ``ConfigError``.
        """
        if server.connector:
            source, key = self._connector(server)
            bind = getattr(source, "bind", None)
            if bind is not None and self.connections is not None:
                return bind(self.connections, server.application_id, subject), key
            for_subject = getattr(source, "for_subject", None)
            if for_subject is not None:
                # A SQL connector whose tables are limited to the person's rows.
                return for_subject(subject), key
            return source, key
        return self._client(server, credential)

    def _bound(self, app: m.Application | None, credential: str | None) -> set[str] | None:
        """Where the application's stored test credential may go.

        Returns:
            Origins; None when this is not that credential, or it was kept before they were.
        """
        defaults = (app.defaults if app is not None else None) or {}
        kept, origins = defaults.get("eval_credential"), defaults.get(EVAL_ORIGINS)
        if not credential or not kept or origins is None:
            return None
        return set(origins) if self.keyring.decrypt(kept) == credential else None

    def connection_of(self, server: m.McpServerRecord, tool: str) -> tuple[str, str] | None:
        """The person's connection a connector's tool acts with.

        Returns:
            Its provider and family, or None for a tool that needs none (or a connector that is
            not configured well enough to say).
        """
        if not server.connector:
            return None
        from evokai.connectors.delegated import DelegatedConnector

        try:
            source, _ = self._connector(server)
        except ConfigError:
            return None
        if not isinstance(source, DelegatedConnector):
            return None
        return source.provider.id, source.family_of(tool)

    def _connector(self, server: m.McpServerRecord) -> tuple[ToolSource, str]:
        from evokai.connectors import build
        from evokai.connectors.mailbox import MailboxConnector

        digest = _h(json.dumps([server.connector, server.config], sort_keys=True, default=str))
        held = self._connectors.get(server.id)
        if held is None or held[0] != digest:
            try:
                connector = build(server.name, server.connector or "", server.config, self.http)
            except AppError as e:
                raise ConfigError(f"connector {server.name}: {e.message}") from e
            if isinstance(connector, MailboxConnector):
                # A mailbox: what it forwards is written down, so it never leaves twice.
                connector.ledger = self.store.mail.ledger(server.application_id)
            self._connectors[server.id] = (digest, connector)
            return connector, f"connector:{digest}"
        return held[1], f"connector:{digest}"

    def _client(self, server: m.McpServerRecord, credential: str | None) -> tuple[McpClient, str]:
        headers: dict[str, str] = {}
        if server.auth == "forward_user":
            if not credential:
                raise ConfigError(f"MCP server {server.name}: no end-user credential in session")
            if is_delegation(credential) and server.url != self.own_url:
                # A console user's delegation is for Evokai's own admin server. The address is
                # looked at here, when it is used: it may have changed since the session began.
                raise ConfigError(f"MCP server {server.name}: this credential is for another one")
            headers["Authorization"] = f"Bearer {credential}"
        elif server.auth == "secret":
            secret = self.keyring.decrypt(server.secret_encrypted or "")
            if not secret:
                raise ConfigError(f"MCP server {server.name}: secret missing or unreadable")
            headers["Authorization"] = f"Bearer {secret}"
        key = (server.id, _h(headers.get("Authorization", "")), server.url)
        client = self._clients.get(key)
        if client is None:
            client = McpClient(
                name=server.name,
                url=server.url,
                http=self.http,
                headers=headers,
                timeout=server.timeout_seconds,
            )
            self._clients.set(key, client)
        return client, key[1]

    async def toolbox(
        self,
        application_id: str,
        agent: AgentDef,
        credential: str | None,
        grants: Grants | None = None,
        subject: str | None = None,
        conversation: str | None = None,
        tags: list[str] | None = None,
        run_id: str | None = None,
        worker_calls: int = 50,
        limits: dict[str, Any] | None = None,
        subject_caps: bool = True,
        app: m.Application | None = None,
    ) -> Toolbox:
        """The tools of an agent for this session.

        Args:
            application_id: Owner application.
            agent: The agent definition.
            credential: The end user's credential for forward_user servers, if any.
            grants: The application's grants: servers and tools that are not granted are left
                out, and so are tools that change data when confirmations are not granted, and
                tools of a delegated connector whose provider or family is not granted.
            subject: The person the turn or run is for (delegated connectors act as them).
            conversation: The conversation (or run) the calls belong to, sent with the person,
                the agent and the tags as ``_meta`` to servers marked ``worker`` only (Evokai's
                capability workers), never to any other server.
            tags: The session's usage tags (a worker's model calls are recorded with them).
            run_id: The turn or run: a worker's call token is valid while it runs.
            worker_calls: The model calls a worker may make through Evokai in this turn.
            limits: The session token's caps: a worker's model calls are held to them too.
            subject_caps: Whether the person's caps apply (off for a server run without
                ``limits``, as for its own model calls).
            app: The application, when the caller has it (else it is read): its security policy
                says whether new and changed tools wait for approval.

        Returns:
            Tools and routes.

        Raises:
            ConfigError: A tool name exposed by two servers.
        """
        box = Toolbox()
        owner: dict[str, str] = {}
        policy = None
        if self.policy is not None and agent.mcp_servers:
            app = app or await self.store.applications.get(application_id)
            policy = self.policy(app, agent)
        servers = {s.name: s for s in await self._app_servers(application_id)}
        bound = self._bound(app, credential)
        for name in agent.mcp_servers:
            server = servers.get(name)
            if server is None or (grants is not None and not grants.mcp(name)):
                box.unavailable.append(name)
                continue
            try:
                if (
                    bound is not None
                    and server.auth == "forward_user"
                    and server.url != self.own_url
                    and origin(server.url) not in bound
                ):
                    raise ConfigError(
                        f"MCP server {name}: the test credential was not set for its address"
                    )
                client, cred_key = self.client_for(server, credential, subject)
                if conversation and run_id and server.worker and server.auth == "secret":
                    # Only an Evokai capability worker gets the conversation (it keeps its
                    # browser or pod) and a call token: short-lived, bound to this turn, the
                    # person, the agent and the tags, valid only to call models through Evokai.
                    token = await self._worker_token(
                        application_id,
                        server.name,
                        run_id=run_id,
                        conversation=conversation,
                        subject=subject or "",
                        agent=agent.name,
                        tags=list(tags or []),
                        calls=worker_calls,
                        limits=limits,
                        subject_caps=subject_caps,
                    )
                    box.meta[getattr(client, "name", server.name)] = {
                        "evokai/conversation": conversation,
                        "evokai/token": token,
                    }
                key = self._tools_key(server, cred_key, subject)
                tools = self._tools.get(key)
                if tools is None:
                    started = time.perf_counter()
                    tools = await client.list_tools()
                    self._tools.set(key, tools)
                    self._note(server, tools, round((time.perf_counter() - started) * 1000))
            except Exception as e:
                log.warning("mcp_unavailable", extra={"server": name, "error": type(e).__name__})
                box.unavailable.append(name)
                await self._failed(server, e)
                continue
            if policy is not None and policy.on(CHANGES):
                tools, held = await self.screen(server, tools, policy, key, agent.name)
                box.held += [f"{server.tool_prefix}{t}" for t in held]
            if grants is not None:
                tools = [
                    t
                    for t in tools
                    if grants.tool(name, t.name) and (grants.client("confirm") or not t.mutating)
                ]
                delegated = getattr(client, "connector", None)
                if delegated is not None and hasattr(delegated, "family_of"):
                    pid = delegated.provider.id
                    tools = [
                        t for t in tools if grants.connection(pid, delegated.family_of(t.name))
                    ]
            for t in tools:
                tool_name = f"{server.tool_prefix}{t.name}"
                if tool_name in owner:
                    raise ConfigError(f"tool {tool_name} exposed by {owner[tool_name]} and {name}")
                owner[tool_name] = name
                box.tools.append(replace(t, name=tool_name, server=name))
                box.routes[tool_name] = (client, t.name)
                box.stale[tool_name] = lambda k=key: self._tools.pop(k)
        return box

    async def screen(
        self,
        server: m.McpServerRecord,
        tools: list[McpTool],
        policy: Any,
        key: tuple[str, ...] = (),
        agent: str = "",
    ) -> tuple[list[McpTool], list[str]]:
        """What of a listing may be offered under the control ``tools.changes``.

        Args:
            server: The server.
            tools: What it lists.
            policy: The effective security policy.
            key: Whose listing it is (``_tools_key``).
            agent: The agent, for the security event.

        Returns:
            The tools to offer, and the names of those that wait for approval.
        """
        if not policy.on(CHANGES) or (server.url == self.own_url and not server.connector):
            return tools, []
        injection = policy.settings.injection
        return await self.changes.check(
            server,
            tools,
            policy.mode(CHANGES),
            generation=self._generation.get(server.application_id, 0),
            key=key or (server.id, _h(json.dumps(sorted(t.name for t in tools))), new_id()),
            agent=agent,
            threshold=(injection.threshold if injection else None) or 3,
        )

    def _tools_key(
        self, server: m.McpServerRecord, cred_key: str, subject: str | None
    ) -> tuple[str, ...]:
        """Whose tool list a cached one is.

        This server as configured now, this credential (for a delegated connector, this person
        too), since the application's last server change.

        Returns:
            The cache key.
        """
        config = _h(
            json.dumps(
                [server.url, server.auth, server.connector, server.config, server.worker],
                sort_keys=True,
                default=str,
            )
        )
        person = (subject or "") if server.connector else ""
        gen = str(self._generation.get(server.application_id, 0))
        return (server.id, config, cred_key, _h(person), gen)

    def _note(self, server: m.McpServerRecord, tools: list[McpTool], latency_ms: int) -> None:
        """Write a listing down for the console while the turn goes on (``_seen``)."""
        task = asyncio.ensure_future(self._seen(server, tools, latency_ms))
        self._notes.add(task)
        task.add_done_callback(self._notes.discard)

    async def _worker_token(
        self,
        application_id: str,
        server: str,
        *,
        run_id: str,
        conversation: str,
        subject: str,
        agent: str,
        tags: list[str],
        calls: int,
        limits: dict[str, Any] | None = None,
        subject_caps: bool = True,
    ) -> str:
        """A capability worker's call token for one turn, and the mark that the turn runs.

        The token carries the turn's caps (the session token's ``limits`` and whether the
        person's caps apply), so a worker's model calls stop where the turn's own would.

        Returns:
            The token.
        """
        token, _jti = self.keyring.mint_worker(
            {
                "aud": application_id,
                "sub": subject,
                "cid": conversation,
                "agt": agent,
                "tags": tags,
                "tid": run_id,
                "srv": server,
                "mcl": calls,
                "lim": limits or None,
                "scp": subject_caps,
                "env": environments.current(),
            },
            ttl=WORKER_TOKEN_TTL,
        )
        if self.shared is not None:
            await self.shared.set(worker_run_key(run_id), application_id, WORKER_TOKEN_TTL)
        return token

    async def end_run(self, run_id: str) -> None:
        """The turn or run is over: its workers' tokens stop working (whatever their expiry)."""
        if self.shared is not None:
            try:
                await self.shared.delete(worker_run_key(run_id))
            except Exception as e:
                log.warning("worker_run_end_failed", extra={"error": type(e).__name__})

    async def _seen(self, server: m.McpServerRecord, tools: list[McpTool], latency_ms: int) -> None:
        """Write down a listing when its tools changed or the last note is old."""
        listed = [tool_info(t) for t in tools]
        status = status_of(latency_ms)
        fresh = server.checked_at is not None and utcnow() - _aware(server.checked_at) < RECHECK
        if fresh and server.tools == listed and server.status == status:
            return
        try:
            await self.store.mcp_servers.seen(
                server.id, status=status, latency_ms=latency_ms, tools=listed
            )
            self._servers.pop(server.application_id)
        except Exception as e:
            log.warning("mcp_seen_failed", extra={"server": server.name, "error": type(e).__name__})

    async def _failed(self, server: m.McpServerRecord, error: Exception) -> None:
        """Write down that a server did not answer (once per status change or recheck period)."""
        fresh = server.checked_at is not None and utcnow() - _aware(server.checked_at) < RECHECK
        if fresh and server.status == "down":
            return
        try:
            await self.store.mcp_servers.seen(server.id, status="down", error=type(error).__name__)
            self._servers.pop(server.application_id)
        except Exception as e:
            log.warning("mcp_seen_failed", extra={"server": server.name, "error": type(e).__name__})

    def forget(self, application_id: str) -> None:
        """Re-read an application's servers, and their tool lists, on next use (after a change).

        On every instance.
        """
        self.drop(application_id)
        if self.announce is not None:
            self.announce(application_id)

    def drop(self, application_id: str) -> None:
        """``forget``, on this instance only."""
        self._servers.pop(application_id)
        self._generation[application_id] = self._generation.get(application_id, 0) + 1


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes; every stored time is UTC.

    Returns:
        The time, aware.
    """
    return value if value.tzinfo else value.replace(tzinfo=UTC)
