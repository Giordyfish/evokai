"""Server runs: an application's backend runs an agent (no browser, no user in the loop)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from evokai.agents.definitions import ClientToolDef
from evokai.agents.modules import (
    ModuleChoice,
    check_session_modules,
    choose_modules,
    scan_module_texts,
)
from evokai.api.deps import server_app, services
from evokai.core.errors import BadRequest, NotFound
from evokai.environments import Environment, enter
from evokai.grants import NotGranted, grants_of
from evokai.i18n import is_language_tag
from evokai.identity.models import AppPrincipal
from evokai.services import Services
from evokai.sessions.runs import AgentRunner, Attachment
from evokai.tools.custom import MAX_TOOLS as MAX_CLIENT_TOOLS
from evokai.tools.custom import check_tools

router = APIRouter(prefix="/v1/agents", tags=["runs"])
Svc = Annotated[Services, Depends(services)]
App = Annotated[AppPrincipal, Depends(server_app)]


class RunMessage(BaseModel):
    """A message of the input conversation."""

    role: str = Field(pattern="^(user|assistant)$")
    text: str = Field(max_length=100_000)


class RunAttachment(BaseModel):
    """A text attachment (a ticket body, an email, an extracted document)."""

    name: str = Field(max_length=200)
    mediaType: str = Field(default="text/plain", max_length=100)
    text: str = Field(max_length=200_000)


class RunRequest(BaseModel):
    """What to run."""

    input: str | list[RunMessage]
    subject: str | None = Field(default=None, max_length=200)
    """Who the run is for (usage is recorded under it); default ``system:<agent>``."""
    tags: list[str] = Field(default_factory=list, max_length=20)
    attachments: list[RunAttachment] = Field(default_factory=list, max_length=20)
    store: bool = False
    """Keep the run as a conversation of the subject (Evokai storage)."""
    groups: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(
        default_factory=list, max_length=50
    )
    """The subject's groups or roles: knowledge documents with access groups are found only when
    one of them matches (documents without access groups always are)."""
    modules: dict[str, ModuleChoice] | None = Field(default=None, max_length=20)
    """Prompt modules of the agent to switch on or off and fill for this run, as in a session
    token (``POST /v1/session-tokens``), with the same checks."""
    locale: str | None = Field(default=None, max_length=35)
    """The run's language, a BCP 47 tag (any language; 400 ``unknown_locale`` for a malformed
    one), as in a session token; omitted or ``""``: the application's locale."""
    environment: Environment = "production"
    """``test``: run the version the agent has in test (production's when it has none), left out
    of production figures (``docs/environments.md``)."""
    clientTools: list[ClientToolDef] = Field(default_factory=list, max_length=MAX_CLIENT_TOOLS + 1)
    """Custom client tools for this run (``docs/client-tools.md``), granted by ``client:session``.
    Nobody can answer mid-run, so none may wait (400 ``client_tool_wait``): their calls come back
    in ``clientToolCalls``."""


class RunUsage(BaseModel):
    """Tokens and cost of the run (server to server only)."""

    inputTokens: int
    """Every input token, cached ones included."""
    outputTokens: int
    cacheReadTokens: int = 0
    """Input tokens read from the prompt cache (``prompt_cache``), billed at a tenth."""
    cacheWriteTokens: int = 0
    """Input tokens written to the prompt cache, billed at 1.25x (5 minutes) or 2x (1 hour)."""
    costUsd: float | None
    """In USD; null for a console login, whose browser gets no amounts."""
    toolCalls: int


class RunResponse(BaseModel):
    """The run's answer."""

    runId: str
    output: Any
    """The schema-valid JSON when the agent has an output_schema, else the answer text."""
    model: str
    usage: RunUsage
    conversationId: str | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)
    """Knowledge passages found by the run, as ``citation`` events (the answer cites them as
    ``[n]``)."""
    clientToolCalls: list[dict[str, Any]] = Field(default_factory=list)
    """Calls of custom client tools the run made (``callId``, ``name``, ``args``), in order: the
    caller carries them out (the model was told they were received)."""


@router.post("/{name}/run")
async def run_agent(name: str, body: RunRequest, svc: Svc, app: App) -> RunResponse:
    """Run an agent that allows the ``server`` channel and return its (structured) answer.

    Returns:
        The output, the model that answered and the usage.

    Raises:
        NotFound: Unknown application.
        NotGranted: ``store`` where conversations are kept by the application.
        BadRequest: An unknown locale, or a prompt module choice that is refused.
    """
    application = await svc.store.applications.get(app.application_id)
    if application is None:
        raise NotFound()
    if body.store and (
        application.storage_mode != "evokai"
        or not (await grants_of(svc.store, application)).storage("evokai")
    ):
        raise NotGranted("storage_mode", "Evokai does not keep this application's conversations.")
    enter(body.environment)
    agent = await svc.agents.active(app.application_id, name)
    await _check_client_tools(svc, application, agent, body.clientTools)
    options = None
    if body.modules is not None or body.locale is not None:
        if body.locale and not is_language_tag(body.locale):
            raise BadRequest(f"Not a language tag: {body.locale}.", code="unknown_locale")
        grants = await grants_of(svc.store, application)
        modules = choose_modules(agent, body.modules or {}, grants)
        texts = await check_session_modules(svc.store, application.id, agent, modules)
        cleaned = await scan_module_texts(
            svc.guard,
            application,
            agent,
            texts,
            subject=body.subject or f"system:{agent.name}",
            session_id=None,
        )
        for module, values in cleaned.items():
            modules[module]["params"] = {**modules[module]["params"], **values}
        options = {"modules": modules, "locale": body.locale or None}
    text = body.input if isinstance(body.input, str) else None
    messages = None if isinstance(body.input, str) else [x.model_dump() for x in body.input]
    result = await AgentRunner(svc.engine).run(
        application,
        agent,
        text=text,
        messages=messages,
        attachments=[Attachment(a.name, a.mediaType, a.text) for a in body.attachments],
        subject=body.subject or f"system:{agent.name}",
        tags=body.tags,
        store_conversation=body.store,
        groups=body.groups,
        prompt_options=options,
        client_tools=body.clientTools,
        offer_client_tools=True,
    )
    return RunResponse(
        runId=result.run_id,
        output=result.output,
        model=result.model,
        usage=RunUsage(
            inputTokens=result.input_tokens,
            outputTokens=result.output_tokens,
            cacheReadTokens=result.cache_read_tokens,
            cacheWriteTokens=result.cache_write_tokens,
            # A person's browser never gets an amount.
            costUsd=None if app.console else result.cost_micro_usd / 1e6,
            toolCalls=result.tool_calls,
        ),
        conversationId=result.conversation_id,
        citations=result.citations,
        clientToolCalls=result.client_calls,
    )


async def _check_client_tools(
    svc: Services, application: Any, agent: Any, tools: list[ClientToolDef]
) -> None:
    """A run's custom client tools: none waits, within the limits, each one granted.

    Raises:
        BadRequest: A tool that waits (``client_tool_wait``).
        NotGranted: ``client:session`` or a tool's name is not granted.
    """
    if not tools:
        return
    if any(t.wait for t in tools):
        raise BadRequest(
            "A server run cannot wait for a client tool: declare it with wait false.",
            code="client_tool_wait",
        )
    check_tools([*agent.client_tools.custom, *tools])
    grants = await grants_of(svc.store, application)
    for t in tools:
        if not grants.client_tool(t.name, static=False):
            raise NotGranted("client", f"The client tool {t.name} is not granted to runs.")
