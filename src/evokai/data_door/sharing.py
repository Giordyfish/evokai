"""What a gateway shares with its people's AI apps, chosen tool by tool by who owns the data.

A gateway's settings (``Application.gateway``, key ``data``) hold a list of **sources**: an MCP
server or connector of an application, with the tools chosen on it, or a knowledge base. Each keeps
**who shared it**; at every use that person must still own the application, or its tools stop. A
source says nothing it does not have: the tools are the server's own list at that moment, less what
was not chosen, less what the application's grants leave out.

Some things are never shared, whoever asks: a capability worker (it acts with a conversation's
sandbox), a server that wants the end user's own credential, a connector that reads a person's own
account, a database whose rows are limited per person, and Evokai's own applications.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evokai.agents.definitions import AgentDef
from evokai.connectors.catalog import KINDS
from evokai.connectors.delegated import DelegatedConnector
from evokai.core import modules, schemas
from evokai.core.errors import BadRequest, Forbidden
from evokai.db import models as m
from evokai.db.repositories import APPLICATION
from evokai.gateway.rules import SHARED
from evokai.grants import grants_of
from evokai.identity.console import ConsoleLogin
from evokai.knowledge.service import location_label
from evokai.knowledge.tool import TOOL_NAME as KNOWLEDGE_TOOL
from evokai.mcp.changes import target_of
from evokai.mcp.client import McpTool, ToolResult
from evokai.mcp.registry import tool_info

log = logging.getLogger("evokai.data")

MAX_NAME = 48
"""The longest name of a shared tool: AI apps put their own prefix before it and allow 64."""
MAX_DESCRIPTION = 2_000
MAX_ABOUT = 200
CHECK_REQUEST = "check_request"
"""The door's own tool: no shared tool may take its name."""

Confirm = Literal["person", "manager", "none"]


class SharedTool(BaseModel):
    """What the owner says of a tool."""

    model_config = ConfigDict(extra="forbid")
    changes: bool = False
    """It changes data, whatever its server says of it."""
    confirm: Confirm | None = None
    """Who confirms a call. ``none``: nobody, whatever it does. Unset is settled when it is saved
    (:func:`_settled`): what stays unset was a tool that only read, by its server's word, on that
    day. It runs at once, and asks the person if its server ever says that it changes data. So what
    a server says later can make a tool ask, never stop it from asking."""

    def asks(self, live: McpTool) -> str | None:
        """Who must confirm a call of the tool.

        Args:
            live: The tool as its server lists it now.

        Returns:
            ``person``, ``manager``, or None: it runs at once.
        """
        if self.confirm in ("person", "manager"):
            return self.confirm
        if self.confirm == "none":
            return None
        return "person" if self.changes or live.mutating else None

    @property
    def rank(self) -> int:
        """How much it holds back: nobody asked, what the server says, a person, a manager."""
        if self.confirm is None:
            return 2 if self.changes else 1
        return {"none": 0, "person": 2, "manager": 3}[self.confirm]


class Source(BaseModel):
    """A server or a knowledge base of an application."""

    model_config = ConfigDict(extra="forbid")
    application: str = Field(min_length=1, max_length=36)
    """The application's id."""
    server: str | None = Field(default=None, min_length=1, max_length=36)
    """The id of one of its MCP servers or connectors."""
    knowledge: str | None = Field(default=None, min_length=1, max_length=36)
    """The id of one of its knowledge bases: people get a search over it."""
    tools: dict[str, SharedTool] = Field(default_factory=dict, max_length=200)
    """The server's tools that are shared, by name."""

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.server is None) == (self.knowledge is None):
            raise ValueError("name a server or a knowledge base")
        if self.knowledge is not None and self.tools:
            raise ValueError("a knowledge base has no tools to choose")
        return self

    @property
    def key(self) -> tuple[str, str]:
        """What it shares, whatever the choices on it."""
        return self.application, self.server or self.knowledge or ""


class SharedBy(BaseModel):
    """Who shared a source: written by the service, never taken from a request."""

    model_config = ConfigDict(extra="ignore")
    kind: str
    """``op`` (the operator key) or ``sso`` (a console user)."""
    user: str | None = None
    name: str = ""
    """As the audit log names them."""


class StoredSource(Source):
    """A source as the gateway keeps it."""

    model_config = ConfigDict(extra="ignore")
    by: SharedBy
    target: str | None = None
    """Where the server's tools came from when it was shared (``where``); None: a knowledge base,
    or shared before this was kept."""


class Limits(BaseModel):
    """How much one person's apps may ask."""

    model_config = ConfigDict(extra="forbid")
    calls_per_minute: int = Field(default=60, ge=1, le=1_000)
    result_chars: int = Field(default=40_000, ge=500, le=200_000)
    """The most one answer brings back."""
    timeout_seconds: int = Field(default=60, ge=1, le=300)
    pending: int = Field(default=10, ge=1, le=100)
    """Calls of one person that may wait for a yes at once."""


class Sharing(BaseModel):
    """What an owner saves."""

    model_config = ConfigDict(extra="forbid")
    sources: list[Source] = Field(default_factory=list, max_length=50)
    limits: Limits = Field(default_factory=Limits)

    @model_validator(mode="after")
    def _once(self) -> Self:
        if len({s.key for s in self.sources}) != len(self.sources):
            raise ValueError("a server or a knowledge base is named twice")
        return self


@dataclass(frozen=True)
class Shared:
    """What a gateway keeps."""

    sources: list[StoredSource]
    limits: Limits


def of(settings: dict[str, Any] | None) -> Shared:
    """What a gateway shares, from its settings.

    Returns:
        The sources and limits; what this version cannot read is not shared.
    """
    raw = (settings or {}).get(SHARED) or {}
    sources = []
    for item in raw.get("sources") or []:
        try:
            sources.append(StoredSource.model_validate(item))
        except ValueError:
            log.warning("shared_source_unreadable")
    try:
        limits = Limits.model_validate(raw.get("limits") or {})
    except ValueError:
        limits = Limits()
    return Shared(sources, limits)


# Who may share what


def why_not(server: m.McpServerRecord) -> str | None:
    """Why a server can never be shared.

    Returns:
        ``worker``, ``own_credential``, ``own_account``, ``own_rows`` or ``unknown``; None when it
        can be.
    """
    if server.worker:
        return "worker"
    if server.connector:
        kind = KINDS.get(server.connector)
        if kind is None:
            return "unknown"
        if issubclass(kind, DelegatedConnector):
            return "own_account"
        if (server.config or {}).get("subject_columns"):
            return "own_rows"
        return None
    return "own_credential" if server.auth == "forward_user" else None


def where(server: m.McpServerRecord) -> str:
    """Where a server's tools come from, and with which sign-in.

    Returns:
        A digest: another one is another server, whatever its name.
    """
    return hashlib.sha256(f"{target_of(server)}\n{server.auth or ''}".encode()).hexdigest()[:32]


def sharer(login: ConsoleLogin) -> SharedBy:
    """A login as the person who shares.

    Returns:
        Them.
    """
    return SharedBy(kind=login.kind, user=login.user_id, name=login.actor)


async def still_owns(svc: Any, by: SharedBy, app: m.Application) -> bool:
    """Whether who shared a source owns its application today.

    The operator key owns every application. A console user is judged by the roles of their last
    sign-in, and by whether they may still be in the console (disabled there, or gone from the
    company's directory).

    Returns:
        True while they do.
    """
    if by.kind == "op":
        return True
    if by.kind != "sso" or not by.user:
        return False
    user = await svc.store.console_users.get(by.user)
    if user is None or user.disabled or not await svc.auth.user_active(by.user):
        return False
    return ConsoleLogin("sso", None, 0, roles=user.roles or {}).role_for(app) == "owner"


async def application(svc: Any, application_id: str) -> m.Application | None:
    """An application whose data can be shared: a live one, and not one of Evokai's own.

    Returns:
        The row or None (also while the applications module is off).
    """
    if not await modules.is_enabled(svc, modules.APPLICATIONS):
        return None
    app = await svc.store.applications.one(application_id, APPLICATION)
    if app is None or app.id != application_id or app.status != "active" or app.system:
        return None
    return app


async def _exists(svc: Any, source: Source) -> None:
    app = await application(svc, source.application)
    if app is None:
        raise BadRequest("Unknown application.", code="data_application")
    if source.server is not None:
        servers = await svc.store.mcp_servers.all(app.id)
        server = next((s for s in servers if s.id == source.server), None)
        if server is None:
            raise BadRequest("Unknown MCP server.", code="data_server")
        if (reason := why_not(server)) is not None:
            raise BadRequest(
                f"The server {server.name} cannot be shared ({reason}).", code="data_not_shareable"
            )
        return
    kb = await svc.store.knowledge.base_by_id(source.knowledge)
    if kb is None or kb.application_id != app.id:
        raise BadRequest("Unknown knowledge base.", code="data_knowledge")


async def _settled(svc: Any, app: m.Application, source: Source) -> dict[str, SharedTool]:
    """The choices on a server's tools, with what its server says of them today written down.

    A tool the server does not list now, or a server that does not answer, may change data.

    Returns:
        The tools, as they are kept.
    """
    if source.server is None or not source.tools:
        return {}
    servers = await svc.store.mcp_servers.all(app.id)
    server = next(s for s in servers if s.id == source.server)
    reads: dict[str, bool] = {}
    try:
        for tool in (await listed(svc, app, server))["items"]:
            reads[tool["name"]] = not tool["mutating"]
    except Exception as e:
        log.warning("shared_source_not_read", extra={"error": type(e).__name__})
    out = {}
    for name, tool in source.tools.items():
        read = reads.get(name, False) and not tool.changes
        out[name] = SharedTool(
            changes=tool.changes or reads.get(name) is False,
            confirm=tool.confirm or (None if read else "person"),
        )
    return out


async def saved(
    svc: Any, login: ConsoleLogin, settings: dict[str, Any], wanted: Sharing
) -> dict[str, Any]:
    """What to keep for an owner's choices, once it is sure they may make them.

    What is new, or looser than before, is shared by who saves it, and they must own the
    application. A source nobody touches stays with who shared it, and any owner of the gateway may
    take something away.

    Args:
        svc: Services.
        login: Who saves.
        settings: The gateway's settings of now.
        wanted: The choices.

    Returns:
        The value of the ``data`` setting.

    Raises:
        Forbidden: They do not own an application whose data they would share.
    """
    before = {s.key: s for s in of(settings).sources}
    out = []
    for source in wanted.sources:
        old = before.get(source.key)
        now = await _target(svc, source)
        app = await svc.store.applications.one(source.application, APPLICATION)
        owner = app is not None and login.role_for(app) == "owner"
        less = old is not None and all(
            name in old.tools
            and tool.rank >= old.tools[name].rank
            and tool.changes >= old.tools[name].changes
            for name, tool in source.tools.items()
        )
        # A server that changed since is shared again only by an owner of its application.
        same = old is not None and old.target in {None, now}
        if old is not None and less and (same or not owner):
            target = now if same else old.target
            out.append(StoredSource(**source.model_dump(), by=old.by, target=target))
            continue
        if app is None or not owner:
            raise Forbidden("Only an owner of the application shares its data.", code="data_owner")
        await _exists(svc, source)
        kept = source.model_copy(update={"tools": await _settled(svc, app, source)})
        out.append(StoredSource(**kept.model_dump(), by=sharer(login), target=now))
    return {
        "sources": [s.model_dump(mode="json", exclude_none=True) for s in out],
        "limits": wanted.limits.model_dump(),
    }


async def _target(svc: Any, source: Source) -> str | None:
    if source.server is None:
        return None
    rows = await svc.store.mcp_servers.all(source.application)
    return next((where(s) for s in rows if s.id == source.server), None)


def moved(source: StoredSource, server: m.McpServerRecord) -> bool:
    """Whether a server is no longer the one its owner shared.

    Returns:
        True when its address, configuration or sign-in changed.
    """
    return source.target is not None and source.target != where(server)


# What a person gets


@dataclass(frozen=True)
class Offer:
    """A tool as an AI app sees it, and where a call of it goes."""

    name: str
    title: str
    """What people read: the tool's own name, or the knowledge base's title."""
    server: str
    """The server's or the knowledge base's name."""
    application: m.Application
    source: StoredSource
    live: McpTool
    confirm: str | None
    """Who must say yes to a call: ``person``, ``manager`` or None."""
    target: str = ""
    """Where the tool comes from now (``where``)."""

    @property
    def about(self) -> str:
        """What its server says the tool does, in a line: a hint for people, never a rule."""
        lines = (line.strip() for line in (self.live.description or "").splitlines())
        return next((line for line in lines if line), "")[:MAX_ABOUT]

    @property
    def policy_name(self) -> str:
        """The tool as the application's security policy names it."""
        return self.live.name if self.source.knowledge is None else KNOWLEDGE_TOOL

    @property
    def changes(self) -> bool:
        """Whether a call may change data: what the owner says, or its server does not deny."""
        chosen = self.source.tools.get(self.title)
        return self.live.mutating or bool(chosen and chosen.changes)

    async def call(self, svc: Any, arguments: dict[str, Any]) -> ToolResult:
        """Run the tool.

        Returns:
            Its result.
        """
        if self.source.knowledge is not None:
            return await _search(svc, self.application, self.source.knowledge, arguments)
        box = await _toolbox(svc, self.application, self.server)
        return await box.call(self.live.name, arguments)


SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "minLength": 1,
            "maxLength": 2_000,
            "description": "What to look for, in plain words.",
        }
    },
    "required": ["query"],
    "additionalProperties": False,
}


async def _toolbox(svc: Any, app: m.Application, server: str) -> Any:
    """The tools of one server, with the application's grants, as an agent would get them.

    Returns:
        The toolbox.
    """
    agent = AgentDef(name="data-door", model="none:none", instructions="-", mcp_servers=[server])
    return await svc.mcp.toolbox(
        app.id, agent, None, grants=await grants_of(svc.store, app), app=app
    )


async def listed(svc: Any, app: m.Application, server: m.McpServerRecord) -> dict[str, Any]:
    """The tools of a server that can be chosen, as it lists them now.

    Returns:
        items (``tool_info``, under the server's own names) and whether it answered.
    """
    box = await _toolbox(svc, app, server.name)
    return {
        "items": [{**tool_info(t), "name": box.routes[t.name][1]} for t in box.tools],
        "answered": not box.unavailable,
    }


async def _search(
    svc: Any, app: m.Application, kb_id: str, arguments: dict[str, Any]
) -> ToolResult:
    kb = await svc.store.knowledge.base_by_id(kb_id)
    if kb is None or kb.application_id != app.id:
        return ToolResult(False, "This knowledge base is not shared any more.")
    query = str(arguments.get("query") or "").strip()
    # No groups: a document or a base reserved to some groups of the application is not found.
    found = await svc.knowledge.search(app, [kb], query, groups=set(), agent="data-door")
    if not found:
        return ToolResult(True, "Nothing found.")
    return ToolResult(
        True,
        "\n\n".join(
            f"[{i}] {f.document.title}"
            + (f", {at}" if (at := location_label(f.location())) else "")
            + f"\n{f.body()}"
            for i, f in enumerate(found, 1)
        ),
    )


def _plain(name: str) -> str:
    return re.sub(r"_{2,}", "_", re.sub(r"[^A-Za-z0-9-]+", "_", name)).strip("_") or "tool"


def _name(server: str, tool: str, ident: str, *, mark: bool = False) -> str:
    """The name an AI app calls a tool by: the server's and the tool's.

    Args:
        server: The server's name.
        tool: The tool's.
        ident: What makes the tool unique.
        mark: Whether to tell it from another tool of the same name.

    Returns:
        At most ``MAX_NAME`` letters, digits, dashes and underscores.
    """
    name = f"{_plain(server)}_{_plain(tool)}"
    if not mark and len(name) <= MAX_NAME:
        return name
    return f"{name[: MAX_NAME - 7]}_{hashlib.sha256(ident.encode()).hexdigest()[:6]}"


async def _offers_of(svc: Any, source: StoredSource) -> list[Offer]:
    app = await application(svc, source.application)
    if app is None or not await still_owns(svc, source.by, app):
        return []
    if source.knowledge is not None:
        kb = await svc.store.knowledge.base_by_id(source.knowledge)
        if kb is None or kb.application_id != app.id or svc.knowledge is None:
            return []
        if not (await grants_of(svc.store, app)).knowledge(kb.name):
            return []
        title = kb.title or kb.name
        about = f" {kb.description}" if kb.description else ""
        live = McpTool(
            name=kb.name,
            description=f"Search the company's knowledge base «{title}».{about}"[:MAX_DESCRIPTION],
            input_schema=SEARCH_SCHEMA,
            read_only=True,
            destructive=False,
        )
        name = _name("search", kb.name, kb.id)
        return [Offer(name, title, kb.name, app, source, live, None)]
    servers = await svc.store.mcp_servers.all(app.id)
    server = next((s for s in servers if s.id == source.server), None)
    if server is None or why_not(server) is not None or not source.tools:
        return []
    if moved(source, server):
        log.warning("shared_server_changed", extra={"server": server.name})
        return []
    box = await _toolbox(svc, app, server.name)
    out = []
    for listed_tool in box.tools:
        own = box.routes[listed_tool.name][1]  # the server's own name, without the prefix
        chosen = source.tools.get(own)
        if chosen is None:
            continue
        await asyncio.sleep(0)  # many slow schemas must not hold everybody else
        live = _usable(listed_tool)
        if live is None:
            continue
        name = _name(server.name, own, f"{server.id}:{own}")
        asks = chosen.asks(live)
        out.append(Offer(name, own, server.name, app, source, live, asks, where(server)))
    return out


def _usable(live: McpTool) -> McpTool | None:
    """A tool as it can be given to an app: what its server wrote is not taken at its word.

    An app drops the whole list for one tool it cannot read, and would follow a schema's references
    to other addresses.

    Returns:
        The tool, or None: it is left out, and cannot be called.
    """
    schema = live.input_schema
    why = ""
    try:
        schemas.check_remote(schema)
    except schemas.SchemaError as e:
        why = str(e)
    if not why and schema.get("type", "object") != "object":
        why = "the schema is not of an object"
    if why:
        log.warning("shared_tool_left_out", extra={"server": live.server, "reason": why})
        return None
    return replace(
        live,
        description=live.description.encode("utf-8", "replace").decode(),
        input_schema={"type": "object", "properties": {}, **schema},
    )


async def offers(svc: Any, gw: m.Application) -> list[Offer]:
    """The tools a gateway's people get, as they are now.

    A server that does not answer, an application that is gone, a source whose owner lost the
    application: their tools are left out.

    Returns:
        The tools, each with a name of its own.
    """
    sources = of(gw.gateway).sources
    parts = await asyncio.gather(*(_offers_of(svc, s) for s in sources), return_exceptions=True)
    found: list[Offer] = []
    for part in parts:
        if isinstance(part, BaseException):
            log.warning("shared_source_failed", extra={"error": type(part).__name__})
            continue
        found += part
    names = Counter(o.name.lower() for o in found)
    out = []
    for o in found:
        name = o.name
        if names[name.lower()] > 1 or name == CHECK_REQUEST:
            ident = f"{o.source.server or o.source.knowledge}:{o.title}"
            name = _name(o.server, o.title, ident, mark=True)
        out.append(replace(o, name=name))
    return out
