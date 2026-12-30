"""Evokai Desktop's own routes (``/v1/desktop``): the Protection and Activity pages.

Mounted only by ``evokai desktop``. Callers: a deployment owner's console login or the operator
key, like the rest of the administration. ``status`` alone is public: it says only that this is
Evokai Desktop, so the sign-in page can tell the person where to open it from.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from evokai.api.deps import operator
from evokai.desktop import profile
from evokai.desktop.company import read_code
from evokai.desktop.service import MAX_PAUSE_MINUTES, Choice, Desktop, Hide, of
from evokai.gateway.rules import Rules
from evokai.guard.config import Notice, SupervisorSettings
from evokai.version import __version__

public = APIRouter(prefix="/v1/desktop", tags=["desktop"])
router = APIRouter(prefix="/v1/desktop", tags=["desktop"], dependencies=[Depends(operator)])


def _desktop(request: Request) -> Desktop:
    return of(request.app)


Desk = Annotated[Desktop, Depends(_desktop)]


@public.get("/status")
async def status() -> dict[str, Any]:
    """That this is Evokai Desktop, and its version.

    Returns:
        desktop, version.
    """
    return {"desktop": True, "version": __version__}


@public.get("/proof", include_in_schema=False)
async def proof(
    desk: Desk, asked: Annotated[str, Query(pattern=r"^[0-9a-f]{32}$")]
) -> dict[str, str]:
    """That the service of this person answers here, before their program sends it a key.

    On a shared computer another program could wait on the port while Evokai is closed.

    Returns:
        proof (``profile.proof``).
    """
    key = profile.operator_key(desk.home)
    return {"proof": profile.proof(key, asked, desk.svc.settings.port)}


@public.get("/proxy.pac", include_in_schema=False)
async def proxy_pac(desk: Desk) -> Response:
    """The addresses the chats' proxy reads, for the apps of this computer (they send no login).

    Returns:
        The PAC file.
    """
    return Response(
        desk.pac(),
        media_type="application/x-ns-proxy-autoconfig",
        headers={"cache-control": "no-store"},
    )


class ChatsChoice(BaseModel):
    """Whether the chat apps are read."""

    model_config = ConfigDict(extra="forbid")
    on: bool


@router.put("/chats")
async def protect_chats(body: ChatsChoice, desk: Desk) -> dict[str, Any]:
    """Turn the protection of the chat apps on or off.

    On trusts this computer's certificate (Windows and macOS ask the person) and sets the
    network's PAC address; off puts both back.

    Returns:
        The Protection page's data; ``chats.problem`` when it could not be turned on.
    """
    await desk.protect_chats(on=body.on)
    return await desk.view()


@router.get("/data")
async def data_door(desk: Desk, request: Request) -> dict[str, Any]:
    """How this computer's own AI programs reach what Evokai shares: for the Data page.

    Returns:
        gateway (its id), address, key (the person's own, for the programs that send it).
    """
    return {
        "gateway": await desk.gateway_id(),
        "address": request.app.state.data_door.resource(request),
        "key": desk.key,
    }


@router.get("/protection")
async def protection(desk: Desk) -> dict[str, Any]:
    """The Protection page: the tools of this computer, what is hidden, the pause.

    Returns:
        paused, pausedUntil, tools, hide.
    """
    return await desk.view()


@router.get("/doors")
async def doors(desk: Desk) -> dict[str, Any]:
    """How a tool Evokai does not connect by itself is pointed here by hand.

    Returns:
        base (the address each provider's path follows), key, keyed (the same address for a tool
        that cannot send headers: it holds the key).
    """
    return {
        "base": f"{desk.base}/gw",
        "key": desk.key,
        "keyed": f"{desk.base}/gw/with/{desk.key}/other",
    }


class ToolChoice(BaseModel):
    """What to do with a tool."""

    model_config = ConfigDict(extra="forbid")
    choice: Choice


@router.put("/tools/{tool}")
async def choose_tool(tool: str, body: ToolChoice, desk: Desk) -> dict[str, Any]:
    """Protect a tool, let it through, or block it.

    Returns:
        The Protection page's data.
    """
    await desk.choose(tool, body.choice)
    return await desk.view()


class HideChoice(BaseModel):
    """What the tools' requests hide."""

    model_config = ConfigDict(extra="forbid")
    level: Hide
    secrets: bool = True
    types: list[str] | None = Field(default=None, max_length=50)
    """The types the level looks for; null: the usual ones."""
    keep: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=200
    )
    notice: Notice | None = None
    """How an answer says that something was hidden; null: as it is now."""


@router.put("/hide")
async def choose_hide(body: HideChoice, desk: Desk) -> dict[str, Any]:
    """Choose what is hidden from the AI providers.

    Returns:
        The Protection page's data.
    """
    await desk.hide(
        body.level, secrets=body.secrets, types=body.types, keep=body.keep, notice=body.notice
    )
    return await desk.view()


@router.put("/rules/{scope}")
async def choose_rules(scope: str, body: Rules, desk: Desk) -> dict[str, Any]:
    """Choose the other controls and the instructions of every tool (``all``) or of one.

    For one tool, what is left out goes back to what holds for every tool.

    Returns:
        The Protection page's data.
    """
    await desk.rule(scope, body)
    return await desk.view()


@router.get("/supervisor")
async def supervisor_models(desk: Desk) -> dict[str, Any]:
    """The models that can supervise here: the local programs, and the providers with a key.

    Returns:
        local, providers.
    """
    return await desk.judge.view()


class ProviderKey(BaseModel):
    """The person's own key of a provider."""

    model_config = ConfigDict(extra="forbid")
    key: str = Field(max_length=500)


@router.put("/supervisor/keys/{provider}")
async def supervisor_key(provider: str, body: ProviderKey, desk: Desk) -> dict[str, Any]:
    """Keep a provider's key on this computer, or forget it (an empty one). It is never shown.

    Returns:
        As ``GET /v1/desktop/supervisor``.
    """
    desk.judge.keep(provider, body.key)
    return await desk.judge.view()


class Attempt(BaseModel):
    """A command to ask the supervisor about."""

    model_config = ConfigDict(extra="forbid")
    supervisor: SupervisorSettings
    command: str = Field(min_length=1, max_length=2_000)


@router.post("/supervisor/try")
async def try_supervisor(body: Attempt, desk: Desk) -> dict[str, Any]:
    """Ask the supervisor about a command that nobody runs.

    Returns:
        stop, reason, seconds; or error.
    """
    return await desk.judge.attempt(body.supervisor, body.command)


class Sample(BaseModel):
    """A text to try."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=5_000)
    tool: str = Field(default="", max_length=40)
    """The tool it would be written in: its own rules hold, when a company gives it some."""


@router.post("/sample")
async def sample(body: Sample, desk: Desk) -> dict[str, Any]:
    """What an AI would read of a text, with the choices of now (nothing is kept or sent).

    Returns:
        text, counts; ``stopped`` when the message would be refused.
    """
    return await desk.sample(body.text, body.tool)


class Pause(BaseModel):
    """Pause or resume."""

    model_config = ConfigDict(extra="forbid")
    paused: bool
    minutes: int | None = Field(default=None, ge=1, le=MAX_PAUSE_MINUTES)
    """For how long; null: until the person resumes."""


@router.put("/pause")
async def pause(body: Pause, desk: Desk) -> dict[str, Any]:
    """Pause the protection (the tools go back to connecting directly), or resume it.

    Returns:
        The Protection page's data.
    """
    if body.paused:
        await desk.pause(body.minutes)
    else:
        await desk.resume()
    return await desk.view()


@router.get("/activity")
async def activity(desk: Desk, days: Annotated[int, Query(ge=1, le=90)] = 7) -> dict[str, Any]:
    """What passed, what was hidden and what was blocked; never a text.

    Returns:
        days, totals, byDay, byTool, hidden, recent.
    """
    return await desk.activity(days)


@router.delete("/activity")
async def clear_activity(desk: Desk) -> dict[str, int]:
    """Delete the record of activity of this computer.

    Returns:
        deleted.
    """
    return {"deleted": await desk.clear_activity()}


class Invitation(BaseModel):
    """How a person joins their company: its code, or the server's address and their key."""

    model_config = ConfigDict(extra="forbid")
    code: str = Field(default="", max_length=4_000)
    address: str = Field(default="", max_length=500)
    key: str = Field(default="", max_length=200)

    def link(self) -> tuple[str, str]:
        """The server and the key.

        Returns:
            (address, key).
        """
        return read_code(self.code) if self.code.strip() else (self.address, self.key.strip())


@router.post("/company/look")
async def look_at_company(body: Invitation, desk: Desk) -> dict[str, Any]:
    """Who a code is from and what they would decide, before joining (nothing changes).

    Returns:
        company, group, person, server, desktop (pause, chats, version).
    """
    at, said = await desk.company.look(*body.link())
    return {
        **{k: said[k] for k in ("company", "group", "person", "desktop")},
        "server": urlsplit(at).hostname,
    }


@router.post("/company")
async def join_company(body: Invitation, desk: Desk) -> dict[str, Any]:
    """Follow a company's rules; the person's own choices are put aside until they leave.

    Returns:
        The Protection page's data.
    """
    await desk.company.join(*body.link())
    return await desk.view()


@router.delete("/company")
async def leave_company(desk: Desk) -> dict[str, Any]:
    """Leave the company: the person's own choices come back.

    Returns:
        The Protection page's data.
    """
    if desk.company.rules is None:
        await desk.company.seen_end()
    else:
        await desk.company.leave()
    return await desk.view()


@router.get("/program")
def program(desk: Desk) -> dict[str, Any]:
    """The Program page: the version, updates, starting with the computer.

    Returns:
        window, version, folder, autostart, updates, update, managed.
    """
    return desk.program()


class ProgramChoice(BaseModel):
    """How the program behaves; what is left out stays."""

    model_config = ConfigDict(extra="forbid")
    autostart: bool | None = None
    updates: Literal["auto", "ask"] | None = None


@router.put("/program")
async def choose_program(body: ProgramChoice, desk: Desk) -> dict[str, Any]:
    """Change how the program behaves.

    Returns:
        The Program page's data.
    """
    return await desk.ask(set=body.model_dump(exclude_none=True))


@router.post("/program/{action}")
async def program_action(action: Literal["check", "update", "quit"], desk: Desk) -> dict[str, Any]:
    """Look for a new version now, install the one found and restart, or quit.

    Returns:
        The Program page's data.
    """
    return await desk.ask(do=action)
