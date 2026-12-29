"""Evokai Desktop's own routes (``/v1/desktop``): the Protection and Activity pages.

Mounted only by ``evokai desktop``. Callers: a deployment owner's console login or the operator
key, like the rest of the administration. ``status`` alone is public: it says only that this is
Evokai Desktop, so the sign-in page can tell the person where to open it from.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai.api.deps import operator
from evokai.desktop.service import MAX_PAUSE_MINUTES, Choice, Desktop, Hide, of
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


@router.get("/protection")
async def protection(desk: Desk) -> dict[str, Any]:
    """The Protection page: the tools of this computer, what is hidden, the pause.

    Returns:
        paused, pausedUntil, tools, hide.
    """
    return await desk.view()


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


@router.put("/hide")
async def choose_hide(body: HideChoice, desk: Desk) -> dict[str, Any]:
    """Choose what is hidden from the AI providers.

    Returns:
        The Protection page's data.
    """
    await desk.hide(body.level, secrets=body.secrets, types=body.types, keep=body.keep)
    return await desk.view()


class Sample(BaseModel):
    """A text to try."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=5_000)


@router.post("/sample")
async def sample(body: Sample, desk: Desk) -> dict[str, Any]:
    """What an AI would read of a text, with the choices of now (nothing is kept or sent).

    Returns:
        text, counts.
    """
    return await desk.sample(body.text)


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
