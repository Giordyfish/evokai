"""Administration, Health (deployment owners): new versions.

The newer releases, the choice to look for them and, where an updater runs, the request to install
one.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit
from evokai.api.console_routes import deployment_actor
from evokai.api.deps import operator, services
from evokai.core.errors import AppError, BadRequest, Conflict, NotFound
from evokai.services import Services
from evokai.updates import available, installable, notice
from evokai.updates.channel import Channel
from evokai.updates.releases import number
from evokai.version import __version__

router = APIRouter(tags=["updates"])
Svc = Annotated[Services, Depends(services)]
Owner = [Depends(operator)]
PATH = "/v1/console/updates"


class UpdatesChoice(BaseModel):
    """What an owner chooses about new versions; only the fields given change."""

    model_config = ConfigDict(extra="forbid")
    check: bool | None = None
    """Look for a new version every few hours."""
    skip: str | None = Field(default=None, max_length=40)
    """Say nothing about this version (``X.Y.Z``); a later one is shown again. Empty: skip none."""


class InstallRequest(BaseModel):
    """The version to install."""

    model_config = ConfigDict(extra="forbid")
    version: str = Field(max_length=40)
    """One of the newer releases the console shows."""
    confirm: bool = False
    """Must be true: the service stops for a moment, for everyone."""


def _here(svc: Services) -> None:
    if not available(svc.settings):
        raise NotFound("This install is not updated from the console.", code="updates_off")


@router.get(PATH, dependencies=Owner)
async def get_updates(svc: Svc) -> dict[str, Any]:
    """The running version and the newer ones (deployment owners). Reads what the last check found.

    Returns:
        available, current, check, releases, latest, skipped, notice, guide, install.
    """
    return await notice.view(svc)


@router.put(PATH, dependencies=Owner)
async def put_updates(body: UpdatesChoice, svc: Svc, request: Request) -> dict[str, Any]:
    """Turn the check on or off, or skip a version (deployment owners), with an audit row.

    Returns:
        The same as ``GET``.

    Raises:
        Conflict: ``EVOKAI_UPDATE_CHECK`` sets the check (``update_check_pinned``).
        BadRequest: ``skip`` is not a version (``version``).
    """
    _here(svc)
    before = await notice.choice(svc)
    after = dict(before)
    if "check" in body.model_fields_set and body.check is not None:
        if svc.settings.update_check is not None:
            raise Conflict(
                "The check is set by the configuration (EVOKAI_UPDATE_CHECK).",
                code="update_check_pinned",
            )
        after["check"] = body.check
    if "skip" in body.model_fields_set:
        after["skip"] = number(body.skip) if body.skip else None
        if body.skip and after["skip"] is None:
            raise BadRequest("A version is three numbers: X.Y.Z.", code="version")
    if after != before:
        actor = deployment_actor(request, svc)
        await svc.store.console_settings.put(notice.CHOICE, after, actor.actor)
        await audit.record(
            request, actor, "deployment.updates", target="updates", before=before, after=after
        )
    return await notice.view(svc)


@router.post(f"{PATH}/install", dependencies=Owner, status_code=202)
async def install_update(body: InstallRequest, svc: Svc, request: Request) -> dict[str, Any]:
    """Ask the updater to install a newer release (deployment owners), with an audit row.

    The updater checks the version again on its own, copies the database, replaces the service and
    puts the old version back if the new one does not answer.

    Returns:
        The same as ``GET``, with the update in ``install.update``.

    Raises:
        NotFound: No updater on this install (``updates_not_installable``).
        BadRequest: No confirmation (``confirm_required``) or not a newer release the last check
            found (``unknown_version``).
        Conflict: The updater cannot update now (``update_not_ready``).
        AppError: The request could not be written (503 ``updater_unreachable``).
    """
    _here(svc)
    if not installable(svc.settings):
        raise NotFound(
            "This install has no updater: follow the deployment guide.",
            code="updates_not_installable",
        )
    if not body.confirm:
        raise BadRequest("Confirm the update.", code="confirm_required")
    now = await notice.view(svc)
    version = number(body.version)
    if version is None or version not in {r["version"] for r in now["releases"]}:
        raise BadRequest("Not a newer release.", code="unknown_version")
    if not now["install"]["ready"]:
        raise Conflict(
            f"The updater cannot update now ({now['install']['reason']}).", code="update_not_ready"
        )
    # The updater writes over the last update: how that one ended is in the audit log first.
    await notice.note_result(svc)
    try:
        asked = await asyncio.to_thread(Channel(str(svc.settings.updates_dir)).ask, version)
    except OSError:
        raise AppError(
            "The request could not be written for the updater.",
            code="updater_unreachable",
            status=503,
        ) from None
    await audit.record(
        request,
        deployment_actor(request, svc),
        notice.ACTION,
        target=f"{version} ({asked.id})",
        before={"version": __version__},
        after={"version": version},
    )
    return await notice.view(svc)
