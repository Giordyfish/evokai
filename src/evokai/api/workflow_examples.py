"""``/v1/admin/workflow-examples``: start a workflow from an example.

Creating from an example is the same as writing its agents and its workflow by hand: the same
checks, the same audit events. The workflow is created turned off.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai.agents.definitions import AgentDef
from evokai.api.deps import admin_app, services
from evokai.connectors.base import Connector
from evokai.connectors.mailbox import MailboxConnector
from evokai.core.errors import AppError, BadRequest, NotFound
from evokai.db import models as m
from evokai.grants import Grants, grants_of
from evokai.identity.models import AppPrincipal
from evokai.inheritance import at_application, of_application, settings
from evokai.services import Services
from evokai.workflows import definitions as wd
from evokai.workflows import library

router = APIRouter(prefix="/v1/admin/workflow-examples", tags=["workflows"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]

MODEL_SETTINGS = (
    "max_output_tokens",
    "max_tool_calls_per_turn",
    "temperature",
    "model_settings",
    "prompt_cache",
    "azure_api",
)
"""What an example's agent follows its application for, besides the model when none is chosen."""


class FromExampleBody(BaseModel):
    """What to create an example with."""

    model_config = ConfigDict(extra="forbid")

    language: library.Language = "en"
    """The language of its texts and instructions."""
    servers: dict[str, str] = Field(default_factory=dict, max_length=20)
    """The MCP server picked for each of its needs."""
    model: str = Field(default="", max_length=200)
    """The agents' model; empty: the application's."""


async def _app(svc: Services, a: AppPrincipal) -> m.Application:
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    return app


def _model(app: m.Application) -> str:
    """The model an agent that follows this application gets.

    Returns:
        It, or an empty text when neither the application nor the system sets one.
    """
    return str(at_application(settings()["model"], of_application(app)).value or "")


def _fits(
    svc: Services, need: library.Need, server: m.McpServerRecord, grants: Grants
) -> dict[str, Any] | None:
    """Whether a server is one an example can use.

    Returns:
        ``name`` and ``missing`` (the tools it does not offer to this application), or None when
        it is another kind of server or the application may not use it.
    """
    if server.connector not in need.connectors or not grants.mcp(server.name):
        return None
    try:
        source, _ = svc.mcp.client_for(server, None)
    except AppError:
        return {"name": server.name, "missing": need.tools}
    offered = {t.name for t in source.tools()} if isinstance(source, Connector) else set()
    return {
        "name": server.name,
        "missing": [t for t in need.tools if t not in offered or not grants.tool(server.name, t)],
    }


@router.get("")
async def list_examples(svc: Svc, a: Admin) -> dict[str, Any]:
    """The examples, with the application's servers that fit each of their needs.

    Returns:
        ``items`` (id, title and description per language, agents, triggers, needs) and ``model``,
        what an agent that follows the application uses (null: one must be chosen).
    """
    app = await _app(svc, a)
    grants = await grants_of(svc.store, app)
    servers = await svc.store.mcp_servers.all(app.id)
    return {
        "items": [
            {
                "id": x.id,
                "title": x.title,
                "description": x.description,
                "agents": [{"title": ag["title"]} for ag in x.agents],
                "triggers": [t["kind"] for t in x.workflow.get("triggers") or []],
                "needs": [
                    {
                        "id": n.id,
                        "title": n.title,
                        "connectors": n.connectors,
                        "tools": n.tools,
                        "servers": [f for s in servers if (f := _fits(svc, n, s, grants))],
                    }
                    for n in x.needs
                ],
            }
            for x in library.examples().values()
        ],
        "model": _model(app) or None,
    }


async def _free(svc: Services, app: m.Application, example: library.Example) -> str:
    """The suffix that makes the example's names new in this application.

    Returns:
        An empty text, or ``-2``, ``-3``...
    """
    n = 1
    while True:
        suffix = "" if n == 1 else f"-{n}"
        taken = await svc.store.workflows.active(app.id, example.workflow["name"] + suffix)
        for x in example.agents:
            taken = taken or await svc.store.agents.versions(app.id, x["name"] + suffix)
        if not taken:
            return suffix
        n += 1


def _agent(raw: dict[str, Any], chosen: str, app_model: str) -> AgentDef:
    """An example's agent on the application's model, or on the one chosen.

    Returns:
        The definition.
    """
    follows = [*(() if chosen else ("model", "fallbacks")), *MODEL_SETTINGS]
    return AgentDef.model_validate({**raw, "model": chosen or app_model, "inherit": follows})


@router.post("/{example_id}")
async def create_from_example(
    example_id: str, body: FromExampleBody, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Create an example's agents and its workflow, turned off.

    Names already taken get a number. Nothing is created when something is missing.

    Returns:
        ``name`` (the workflow) and ``agents`` (their names).

    Raises:
        NotFound: No such example.
        BadRequest: A need without a server that fits (``needs_server``), or no model to use
            (``needs_model``).
    """
    from evokai.api.admin_routes import put_agent
    from evokai.api.workflow_routes import put_workflow

    app = await _app(svc, a)
    example = library.examples().get(example_id)
    if example is None:
        raise NotFound("Unknown example.", code="unknown_example")
    grants = await grants_of(svc.store, app)
    servers = {s.name: s for s in await svc.store.mcp_servers.all(app.id)}
    folders: dict[str, str] = {}
    for need in example.needs:
        server = servers.get(body.servers.get(need.id, ""))
        if server is None or _fits(svc, need, server, grants) is None:
            raise BadRequest(f"Pick a server for: {need.id}.", code="needs_server")
        source, _ = svc.mcp.client_for(server, None)
        if isinstance(source, MailboxConnector):
            folders[need.id] = source.mail.folders[0]
    if not (body.model or _model(app)):
        raise BadRequest(
            "Neither the application nor the request sets a model.", code="needs_model"
        )
    suffix = await _free(svc, app, example)
    agents, raw = library.build(
        example,
        body.language,
        name=example.workflow["name"] + suffix,
        agents={x["name"]: x["name"] + suffix for x in example.agents},
        servers=body.servers,
        folders=folders,
    )
    defn, problems = wd.parse(raw)
    if defn is None:  # the example's own fault: say it, never create half
        raise BadRequest(
            "; ".join(f"{p.path}: {p.message}" for p in problems), code="invalid_workflow"
        )
    for x in agents:
        description = x.pop("description", "")
        agent = _agent(x, body.model, _model(app))
        await put_agent(agent.name, agent, svc, a, request)
        await svc.store.agents.set_description(app.id, agent.name, description)
    await put_workflow(defn.name, defn.content(), svc, a, request)
    return {"name": defn.name, "agents": [x["name"] for x in agents]}
