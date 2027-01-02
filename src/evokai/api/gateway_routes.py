"""The gateways' doors: each provider's own API, forwarded unchanged after the gateway's controls.

- ``POST {base}/gw/anthropic/v1/messages`` and ``.../v1/messages/count_tokens``: the Anthropic
  Messages API, for Claude Code (``ANTHROPIC_BASE_URL={base}/gw/anthropic``).
- ``POST {base}/gw/openai/v1/responses``: the OpenAI Responses API, for Codex (a model provider
  with ``base_url = "{base}/gw/openai/v1"`` and ``wire_api = "responses"``). A ChatGPT login goes
  to ChatGPT's Codex backend, an API key to the OpenAI API. ``GET .../v1/models`` lists the
  models of that upstream, so Codex's model refresh works.
- ``POST {base}/gw/openai/v1/chat/completions`` and ``.../gw/mistral/v1/chat/completions``: chat
  completions, with the person's API key.
- ``POST {base}/gw/google/v1beta/models/{model}:generateContent`` (and ``streamGenerateContent``,
  ``countTokens``): the Gemini API, with the person's API key.

- ``GET {base}/gw/desktop/rules``, ``POST .../desktop/activity``, ``DELETE .../desktop``: Evokai
  Desktop on the computer of one of the gateway's people (``evokai.gateway.desktops``).

- ``POST {base}/gw/marks``: what the controls do to a message, for a tool that shows it there.

A tool may say which one it is in ``x-evokai-tool``. The person's gateway key comes in
``x-evokai-key``; every other header, the query and the body go
to the provider as they came (``evokai.gateway.relay``). Errors are the provider's own shape. These
routes are not in the OpenAPI document: their contract is the provider's API (``docs/gateway.md``).
"""

from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import Response

from evokai import audit
from evokai.core.errors import AppError, NotFound, Unauthorized
from evokai.core.security import parse_desktop_key
from evokai.db import models as m
from evokai.db.engine import once_more_on_conflict
from evokai.gateway import desktops, mcp_servers, rules, skills, supervisor
from evokai.gateway.checks import ANTHROPIC, GOOGLE, MISTRAL
from evokai.gateway.relay import gemini_error
from evokai.gateway.service import KEY_HEADER
from evokai.i18n import locale_of
from evokai.identity.models import GatewayPerson

router = APIRouter(prefix="/gw", include_in_schema=False)


@router.post("/anthropic/v1/messages")
async def anthropic_messages(request: Request) -> Response:
    """Claude Code's model calls, to the Anthropic Messages API.

    Returns:
        The provider's answer, streamed, or the gateway's refusal.
    """
    return await request.app.state.services.gateway.relay(request, ANTHROPIC, "/v1/messages")


@router.post("/anthropic/v1/messages/count_tokens")
async def anthropic_count_tokens(request: Request) -> Response:
    """Claude Code's token counts (``/context``), to the Anthropic Messages API.

    Returns:
        The provider's answer, or the gateway's refusal.
    """
    return await request.app.state.services.gateway.relay(
        request, ANTHROPIC, "/v1/messages/count_tokens"
    )


@router.post("/openai/v1/responses")
async def openai_responses(request: Request) -> Response:
    """Codex's model calls, to the OpenAI Responses API (or ChatGPT's Codex backend).

    Returns:
        The provider's answer, streamed, or the gateway's refusal.
    """
    return await request.app.state.services.gateway.openai(request)


@router.get("/openai/v1/models")
async def openai_models(request: Request) -> Response:
    """Codex's list of models, from the upstream its login goes to.

    Returns:
        The provider's answer, or the gateway's refusal.
    """
    return await request.app.state.services.gateway.openai_models(request)


@router.post("/openai/v1/chat/completions")
async def openai_completions(request: Request) -> Response:
    """The chat completions of a tool that speaks OpenAI's older API.

    Returns:
        The provider's answer, streamed, or the gateway's refusal.
    """
    return await request.app.state.services.gateway.completions(request)


@router.post("/mistral/v1/chat/completions")
async def mistral_completions(request: Request) -> Response:
    """The chat completions of Mistral's tools and models.

    Returns:
        The provider's answer, streamed, or the gateway's refusal.
    """
    return await request.app.state.services.gateway.relay(request, MISTRAL, "/chat/completions")


@router.get("/mistral/v1/models")
async def mistral_models(request: Request) -> Response:
    """Mistral's list of models.

    Returns:
        The provider's answer, or the gateway's refusal.
    """
    gateway = request.app.state.services.gateway
    return await gateway.models(request, MISTRAL, gateway.upstreams[MISTRAL], "/models")


@router.get("/anthropic/v1/models")
async def anthropic_models(request: Request) -> Response:
    """Anthropic's list of models.

    Returns:
        The provider's answer, or the gateway's refusal.
    """
    gateway = request.app.state.services.gateway
    return await gateway.models(request, ANTHROPIC, gateway.upstreams[ANTHROPIC], "/v1/models")


GEMINI_CALLS = ("generateContent", "streamGenerateContent", "countTokens")


@router.post("/google/{version}/models/{call}")
async def gemini_call(
    request: Request,
    version: Annotated[str, Path(pattern=r"^v1(alpha|beta)?$")],
    call: Annotated[str, Path(pattern=r"^[A-Za-z0-9._-]{1,120}:[A-Za-z]{1,40}$")],
) -> Response:
    """A Gemini API call: an answer, streamed or not, or a token count.

    Returns:
        The provider's answer, or the gateway's refusal.
    """
    model, _, method = call.partition(":")
    if method not in GEMINI_CALLS:
        return gemini_error(404, "not_found", f"Evokai gateway: {method} is not served here.")
    return await request.app.state.services.gateway.relay(
        request, GOOGLE, f"/{version}/models/{call}", model=model
    )


@router.get("/google/{version}/models")
async def gemini_models(
    request: Request, version: Annotated[str, Path(pattern=r"^v1(alpha|beta)?$")]
) -> Response:
    """The Gemini API's list of models.

    Returns:
        The provider's answer, or the gateway's refusal.
    """
    gateway = request.app.state.services.gateway
    return await gateway.models(request, GOOGLE, gateway.upstreams[GOOGLE], f"/{version}/models")


async def _member(request: Request) -> tuple[m.Application, GatewayPerson]:
    """The person whose computer calls, by their gateway key.

    Returns:
        The gateway and the person.

    Raises:
        Unauthorized: No live key, or a gateway that is off: the computer leaves.
    """
    svc = request.app.state.services
    presented = request.headers.get(KEY_HEADER, "")
    if parse_desktop_key(presented) is None:
        person = await svc.auth.gateway(presented)
    else:
        person = await svc.store.desktops.person(presented)
    gw = await svc.gateway.gateway(person.application_id)
    if gw is None or gw.status != "active":
        raise Unauthorized("This gateway is not active.", code="gateway")
    return gw, person


Member = Annotated[tuple[m.Application, GatewayPerson], Depends(_member)]


@router.get("/desktop/rules")
async def desktop_rules(
    request: Request,
    who: Member,
    have: Annotated[str, Query(max_length=64)] = "",
    wait: Annotated[float, Query(ge=0, le=60)] = 0,
) -> dict[str, Any]:
    """The rules a person's Evokai Desktop applies on their computer.

    With ``have`` (the revision it applies) and ``wait`` the answer comes when the rules change, or
    after that many seconds.

    Returns:
        ``evokai.gateway.desktops.rules_for``, or ``same: true`` when they did not change.
    """
    svc = request.app.state.services
    if not have:
        return desktops.rules_for(svc, *who)

    async def look() -> dict[str, Any]:
        return desktops.rules_for(svc, *await _member(request))

    said = await desktops.next_rules(svc, look, have, wait)
    return {"same": True} if said is None else said


@router.get("/desktop")
async def desktop_here(request: Request) -> dict[str, bool]:
    """That a computer can join here with its person's work account (public, says nothing else).

    Returns:
        signIn.
    """
    return {"signIn": await request.app.state.data_door.signing()}


class Entrance(BaseModel):
    """What a computer has after its person signed in: the code, and what only it knows."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=20, max_length=100)
    verifier: str = Field(min_length=43, max_length=128, pattern=r"^[A-Za-z0-9._~-]+$")


@router.post("/desktop/enter")
async def desktop_enter(body: Entrance, request: Request) -> dict[str, str]:
    """Give a computer its own key: it opens these desktop routes only, as that person.

    Returns:
        key.

    Raises:
        Unauthorized: The code is not good any more, or was made for another computer.
    """
    svc = request.app.state.services
    entered = await svc.store.desktops.enter(svc.shared, body.code, body.verifier)
    if entered is None:
        raise Unauthorized("This code is not valid any more.", code="code")
    key, _ = entered
    person = await svc.store.desktops.person(key)
    await audit.record(
        request, person, "desktop.join", application_id=person.application_id, target="sign-in"
    )
    return {"key": key}


QUESTIONS_PER_DAY = 5_000
"""Actions a person's computers ask the company's supervisor about in a day."""


class Question(BaseModel):
    """An action a person's computer asks the supervisor about, its data already hidden."""

    model_config = ConfigDict(extra="forbid")
    tool: str = Field(max_length=40)
    text: str = Field(max_length=16_000)


@router.post("/desktop/judge")
async def desktop_judge(body: Question, request: Request, who: Member) -> dict[str, str]:
    """The supervisor's answer about an action on a computer; the action is not kept.

    Returns:
        answer.

    Raises:
        AppError: No supervisor is on for this person, or too many questions in a minute.
    """
    svc = request.app.state.services
    gw, person = who
    minute = int(time.time() // 60)
    if await svc.shared.incr(f"gw:judge:{person.key_id}:{minute}", 120) > desktops.PER_MINUTE:
        raise AppError("Too many questions. Wait a minute.", code="rate_limited", status=429)
    day = int(time.time() // 86_400)
    asked = await svc.shared.incr(f"gw:judge-day:{person.key_id}:{day}", 172_800)
    if asked > QUESTIONS_PER_DAY or await svc.gateway.over_cap(gw, person):
        raise AppError("No more questions today.", code="rate_limited", status=429)
    chosen = supervisor.settings_of(rules.policy(svc.guard, gw, person, body.tool))
    if chosen is None:
        raise AppError("No supervisor is on.", code="no_supervisor", status=409)
    try:
        async with asyncio.timeout(supervisor.SECONDS):
            answer = await svc.gateway.ask(
                gw,
                person,
                body.tool,
                chosen.model or "",
                supervisor.prompt(chosen, locale_of(gw)),
                body.text,
            )
    except Exception as e:
        raise AppError(
            f"The supervisor did not answer: {type(e).__name__}",
            code="supervisor_unavailable",
            status=503,
        ) from e
    return {"answer": answer}


class Shown(BaseModel):
    """A message, for the marks a tool shows in it."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=60_000)
    shown: bool = False


@router.post("/marks")
async def marks(body: Shown, request: Request, who: Member) -> dict[str, Any]:
    """What the controls do to a message of the person's (Evokai's component in Claude Code).

    Returns:
        ``GatewayService.marks``.

    Raises:
        AppError: More messages in a minute than a person writes.
    """
    svc = request.app.state.services
    minute = int(time.time() // 60)
    if await svc.shared.incr(f"gw:marks:{who[1].key_id}:{minute}", 120) > desktops.PER_MINUTE:
        raise AppError("Too many messages. Wait a minute.", code="rate_limited", status=429)
    return await svc.gateway.marks(*who, body.text, shown=body.shown)


@router.post("/desktop/activity")
async def desktop_activity(
    body: desktops.Delivery, request: Request, who: Member
) -> dict[str, int]:
    """What happened on a computer: counts, never a text; the same record twice is kept once.

    Returns:
        new (records kept).

    Raises:
        AppError: More deliveries in a minute than a computer has any reason to send.
    """
    svc = request.app.state.services
    _, person = who
    minute = int(time.time() // 60)
    if await svc.shared.incr(f"gw:desktop:{person.key_id}:{minute}", 120) > desktops.PER_MINUTE:
        raise AppError("Too many deliveries. Wait a minute.", code="rate_limited", status=429)
    day, sent = int(time.time() // 86_400), len(body.rows) + len(body.events)
    kept = await svc.shared.incr(f"gw:desktop-day:{person.key_id}:{day}", 172_800, by=sent)
    if kept > desktops.PER_DAY:
        raise AppError("Too many records today.", code="rate_limited", status=429)
    computers = svc.store.desktops
    # A computer may send twice at the same moment: the second finds what the first wrote.
    await once_more_on_conflict(lambda: computers.seen(person, body.state))
    await computers.used(request.headers.get(KEY_HEADER, ""))
    return {"new": await once_more_on_conflict(lambda: computers.take(person, body))}


@router.post("/desktop/mcp")
async def desktop_mcp(body: mcp_servers.Report, request: Request, who: Member) -> dict[str, int]:
    """The MCP servers of a computer's AI tools: names only, and only while the list is on.

    Returns:
        servers (how many were kept).

    Raises:
        AppError: More deliveries in a minute than a computer has any reason to send.
    """
    svc = request.app.state.services
    gw, person = who
    if not mcp_servers.of(gw.gateway).inventory:
        return {"servers": 0}
    minute = int(time.time() // 60)
    if await svc.shared.incr(f"gw:mcp:{person.key_id}:{minute}", 120) > desktops.PER_MINUTE:
        raise AppError("Too many deliveries. Wait a minute.", code="rate_limited", status=429)
    kept = await once_more_on_conflict(lambda: svc.store.mcp_seen.take(person, body))
    return {"servers": kept}


@router.get("/desktop/skills/{name}")
async def desktop_skill(name: str, version: int, request: Request, who: Member) -> dict[str, Any]:
    """The files of a company skill, for a person it is offered to.

    Returns:
        name, version, files (path, content).

    Raises:
        NotFound: Not offered to them, or not at this version.
    """
    svc = request.app.state.services
    gw, person = who
    offered = skills.of(gw.gateway).for_person(gw.gateway, person).get(name)
    row = None
    if offered is not None and offered.version == version:
        row = await svc.store.company_skills.one(gw.id, name, version)
    if row is None:
        raise NotFound("Unknown skill.", code="unknown_skill")
    return {"name": name, "version": version, "files": row.files}


@router.delete("/desktop")
async def desktop_left(
    request: Request, who: Member, computer: Annotated[str, Query(min_length=8, max_length=36)]
) -> dict[str, bool]:
    """A computer leaves: its rules are the person's own again.

    Returns:
        ok.
    """
    computers = request.app.state.services.store.desktops
    await computers.left(who[1], computer)
    await computers.forget(request.headers.get(KEY_HEADER, ""))
    return {"ok": True}
