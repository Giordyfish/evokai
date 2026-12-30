"""The data door: one MCP server at ``{base}/mcp/data`` for the AI apps of a gateway's people.

Streamable HTTP, stateless, JSON answers. A request is somebody's before it reaches the MCP server:
with a gateway key (``x-evokai-key``, or as a bearer) or with an access token made for this very
address (``evokai.data_door.oauth``); else it gets 401 and where to sign in (RFC 9728). The tools
are not declared anywhere: each list and each call reads what the person's gateway shares then.

Off with ``EVOKAI_DATA_DOOR=false`` or the gateway module, and 404 until a gateway shares something.
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_request
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool, ToolResult
from mcp.types import TextContent, ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from evokai.core import modules
from evokai.core.errors import Unauthorized
from evokai.core.util import TtlCache
from evokai.data_door import apps, oauth, sharing
from evokai.data_door.calls import INSTRUCTIONS, Answer, Caller, DataCalls, person_of
from evokai.data_door.pages import Pages
from evokai.db.repositories import GATEWAY
from evokai.gateway.relay import KEY_HEADER
from evokai.identity.auth import bearer

if TYPE_CHECKING:
    from fastapi import FastAPI

    from evokai.core.config import Settings
    from evokai.services import Services

log = logging.getLogger("evokai.data")

CALLER = "evokai.data.caller"
"""Where the ASGI scope holds who asks."""
OPEN_SECONDS = 5
"""How long an instance trusts what it knows of whether any gateway shares something."""
CHECK_DESCRIPTION = (
    "What became of a call that waited for a person's confirmation, by the request id you were "
    "given; once it ran, its result (once)."
)
CHECK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"id": {"type": "string", "maxLength": 36, "description": "The request id."}},
    "required": ["id"],
    "additionalProperties": False,
}


class _Shared(Middleware):
    """Lists and runs the person's shared tools: the MCP server itself has none."""

    def __init__(self, door: DataDoor) -> None:
        self.door = door

    async def on_list_tools(
        self,
        context: MiddlewareContext[Any],  # ruff: ignore[unused-method-parameter]
        call_next: CallNext[Any, Sequence[Tool]],  # ruff: ignore[unused-method-parameter]
    ) -> Sequence[Tool]:
        try:
            offers = await self.door.calls.tools(_caller())
        except Exception as e:
            log.error("data_tools_failed", extra={"error_type": type(e).__name__, "at": _at(e)})
            raise RuntimeError(FAILED_LIST) from None
        out = [tool for o in offers if (tool := _tool(o)) is not None]
        if any(o.confirm for o in offers):
            out.append(
                Tool(
                    name=sharing.CHECK_REQUEST,
                    description=CHECK_DESCRIPTION,
                    parameters=CHECK_SCHEMA,
                    annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False),
                )
            )
        return out

    async def on_call_tool(
        self,
        context: MiddlewareContext[Any],
        call_next: CallNext[Any, Any],  # ruff: ignore[unused-method-parameter]
    ) -> ToolResult:
        try:
            caller = _caller()
            name = str(context.message.name)
            arguments = dict(context.message.arguments or {})
            if name == sharing.CHECK_REQUEST:
                answer = await self.door.calls.check(caller, str(arguments.get("id") or ""))
            else:
                where = self.door.confirm_at(get_http_request())
                answer = await self.door.calls.call(caller, name, arguments, where=where)
        except Exception as e:
            # What went wrong can name what is inside (an address, a query, a value): the app gets
            # a fixed text, our log the kind of error and where it was.
            log.error("data_call_failed", extra={"error_type": type(e).__name__, "at": _at(e)})
            answer = Answer(FAILED_CALL, False)
        return _result(answer)


_ASKS = {
    "person": " (It waits for the person's confirmation in Evokai before it runs.)",
    "manager": " (It waits for a manager's confirmation in Evokai before it runs.)",
}


FAILED_CALL = (
    "Evokai: something went wrong on this server, and it is not known whether the tool ran. Check "
    "before you try again."
)
FAILED_LIST = "Evokai: the tools cannot be listed now. Try again in a moment."


def _at(e: BaseException) -> str:
    """Where an error came from, without what it says.

    Returns:
        The file, line and function of its last step.
    """
    steps = traceback.extract_tb(e.__traceback__)
    return f"{steps[-1].filename}:{steps[-1].lineno} {steps[-1].name}" if steps else ""


def _tool(o: sharing.Offer) -> Tool | None:
    """A shared tool as the apps get it.

    Returns:
        The tool, or None when it cannot be written: one bad tool must not cost all the others.
    """
    try:
        tool = Tool(
            name=o.name,
            description=(
                f"{o.live.description or o.title}"[: sharing.MAX_DESCRIPTION]
                + (_ASKS.get(o.confirm or "", ""))
            ),
            parameters=o.live.input_schema,
            annotations=ToolAnnotations(
                title=o.title,
                read_only_hint=not o.changes,
                destructive_hint=o.changes,
            ),
        )
        tool.to_mcp_tool().model_dump_json()
    except Exception as e:
        extra = {"server": o.server, "error_type": type(e).__name__}
        log.warning("shared_tool_left_out", extra=extra)
        return None
    return tool


def _result(answer: Answer) -> ToolResult:
    return ToolResult(content=[TextContent(type="text", text=answer.text)], is_error=not answer.ok)


def _caller() -> Caller:
    caller = get_http_request().scope.get(CALLER)
    if not isinstance(caller, Caller):  # the ASGI door sets it before anything gets here
        raise Unauthorized()
    return caller


class DataDoor:
    """The MCP server, and who may speak to it."""

    def __init__(self, app: FastAPI, settings: Settings) -> None:
        """Prepare the server.

        Args:
            app: The service.
            settings: Deployment settings.
        """
        self.app = app
        self.settings = settings
        self.base = settings.base_path.rstrip("/")
        self.path = f"{self.base}/mcp/data"
        # The schemas go out as their servers wrote them, not rewritten: they are checked already.
        self.server = FastMCP("evokai", instructions=INSTRUCTIONS, dereference_schemas=False)
        self.server.add_middleware(_Shared(self))
        self.http = self.server.http_app(
            path=self.path, stateless_http=True, json_response=True, host_origin_protection=False
        )
        self.provider = oauth.Provider(self)
        self.pages = Pages(self)
        self._open: TtlCache[str, bool] = TtlCache(max_items=1, ttl_seconds=OPEN_SECONDS)

    @property
    def services(self) -> Services:
        """The process services.

        Returns:
            Services.
        """
        return self.app.state.services

    @property
    def calls(self) -> DataCalls:
        """The calls of the shared tools.

        Returns:
            Them.
        """
        desk = getattr(self.app.state, "desktop", None)
        return DataCalls(self.services, desk.waiting if desk is not None else None)

    @property
    def browser(self) -> bool:
        """Whether apps can sign in through the browser.

        Not in Evokai Desktop: only programs of the same computer reach it, and they send the
        person's key.

        Returns:
            True when they can.
        """
        return not self.settings.desktop

    def routes(self) -> list[Route]:
        """The MCP server, the sign-in and the people's pages.

        Returns:
            The routes, for the root of the application (some documents are looked for there).
        """
        return [
            Route(self.path, self),
            *oauth.Endpoints(self).routes(),
            *self.pages.routes(),
        ]

    @asynccontextmanager
    async def lifespan(self) -> AsyncGenerator[None]:
        """The MCP transport's lifespan (chained into the service's).

        Yields:
            While it serves.
        """
        async with self.http.router.lifespan_context(self.http):
            yield

    async def open(self) -> bool:
        """Whether the door answers at all: it is on, and an active gateway shares something.

        Returns:
            True when it does.
        """
        svc = self.services
        if not self.settings.data_door or not await modules.is_enabled(svc, modules.GATEWAY):
            return False
        hit = self._open.get("open")
        if hit is None:
            hit = any(
                g.status == "active" and sharing.of(g.gateway).sources
                for g in await svc.store.applications.all(kind=GATEWAY)
            )
            self._open.set("open", hit)
        return hit

    async def signing(self) -> bool:
        """Whether a person's computer can join from these pages, whatever the door shares.

        Returns:
            True when it can.
        """
        return self.browser and await modules.is_enabled(self.services, modules.GATEWAY)

    def changed(self) -> None:
        """Look again at what is shared, after a change on this instance."""
        self._open.clear()

    # The addresses

    def public(self, request: Request) -> str:
        """Where people and apps reach this service, base path included.

        Returns:
            ``EVOKAI_PUBLIC_URL``, else what the request was sent to.
        """
        if self.settings.public_url:
            return self.settings.public_url.rstrip("/")
        return f"{request.url.scheme}://{request.url.netloc}{self.base}"

    def resource(self, request: Request) -> str:
        """This MCP server's address: what its access tokens are made for.

        Returns:
            The address.
        """
        return f"{self.public(request)}/mcp/data"

    def confirm_at(self, request: Request) -> str:
        """Where a person confirms a call, in words for the app.

        Returns:
            The words, with ``{id}`` for the call.
        """
        if self.settings.desktop:
            return "Ask the person to open Evokai on this computer, page Data, and decide there."
        return (
            "If the person confirms: ask them to open "
            f"{self.public(request).replace('{', '').replace('}', '')}/data/confirm/{{id}} , "
            "read what will happen and decide there. If a manager confirms: they find it in "
            "Evokai's console, on the group's Data page."
        )

    # Who asks

    async def caller(self, request: Request) -> Caller:
        """The person and the app of a request.

        Returns:
            The caller.

        Raises:
            Unauthorized: No key or token, or one that is worth nothing (any more).
        """
        svc = self.services
        agent = request.headers.get("user-agent", "")
        token = bearer(request.headers.get("authorization")) or ""
        key = request.headers.get(KEY_HEADER) or (token if token.startswith("evk_gw_") else "")
        if key:
            person = await svc.auth.gateway(key)
            gw = await svc.gateway.gateway(person.application_id)
            if gw is None or gw.status != "active":
                raise Unauthorized("This gateway is not active.", code="gateway")
            return Caller(gw, person, apps.of_agent(agent))
        connection = await self.provider.connection(token, self.resource(request))
        if connection is None:
            raise Unauthorized("Sign in to use the company's data.", code="token")
        # The person's key is read every time: revoked, every app of theirs is out at once.
        row = await svc.store.applications.key(connection.key_id)
        gw = await svc.gateway.gateway(connection.application_id)
        if row is None or row.revoked_at is not None or row.application_id != gw_id(gw):
            raise Unauthorized("This connection is over.", code="token")
        await svc.store.door.used(connection.id)
        return Caller(gw, person_of(row), apps.of_connection(connection, agent), connection.id)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve a request of a known person; send any other to the sign-in."""
        request = Request(scope, receive)
        response: JSONResponse | None = None
        if not await self.open():
            response = JSONResponse({"error": "not_found", "message": "not found"}, 404)
        elif _foreign(request):
            # A page of another site in somebody's browser: MCP asks servers to refuse it.
            response = JSONResponse({"error": "origin", "message": "Origin not allowed."}, 403)
        else:
            try:
                scope[CALLER] = await self.caller(request)
            except Unauthorized as e:
                response = JSONResponse({"error": e.code, "message": e.message}, 401)
                if self.browser:
                    said = 'error="invalid_token", ' if request.headers.get("authorization") else ""
                    at = f"{self.resource(request)}{oauth.RESOURCE_METADATA}"
                    response.headers["www-authenticate"] = (
                        f'Bearer {said}resource_metadata="{at}", scope="{oauth.SCOPE}"'
                    )
        if response is not None:
            await response(scope, receive, send)
            return
        await self.http(scope, receive, send)


def gw_id(gw: Any) -> str | None:
    """The id of an active gateway.

    Returns:
        The id, or None when it is gone or disabled.
    """
    return gw.id if gw is not None and gw.status == "active" else None


def _foreign(request: Request) -> bool:
    """Whether a browser page of another site sent the request.

    Returns:
        True when it did.
    """
    origin = request.headers.get("origin")
    if not origin:
        return False
    return urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower()
