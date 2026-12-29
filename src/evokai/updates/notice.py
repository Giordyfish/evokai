"""What the owners are told: the check every few hours, and what the console shows.

One task per process (``run``), started with the service and apart from every request. Whether it
is time to look is a row of the deployment settings that one instance takes, so several instances
ask once, and a restart does not ask again. A list that cannot be read leaves what was known: no
network is not an error, and nothing is logged as one.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from packaging.version import Version

from evokai.core.util import utcnow
from evokai.observability.logging import logger
from evokai.updates import available, installable, releases
from evokai.updates.channel import PROTOCOL, Channel
from evokai.version import __version__

if TYPE_CHECKING:
    from evokai.services import Services

CHOICE = "updates"
"""The owner's choices in the deployment settings: ``{"check": bool, "skip": "X.Y.Z"}``."""
FOUND = "updates.found"
"""What the last successful check read: ``{"at", "releases"}``."""
TURN = "updates.turn"
"""When an instance last looked."""
CHECK_EVERY = timedelta(hours=6)
FIRST_AFTER = 60.0
"""Seconds after the start before the first look."""
WAKE_EVERY = 60.0
"""Seconds between two questions to the database whether it is time to look."""
RESULT_EVERY = 5.0
"""Where an updater runs: seconds between two looks at how the last update ended."""
SHOWN = 5
"""Releases whose notes the console shows, the newest first."""

ACTION = "deployment.update"
RESULT = "deployment.update.result"


async def choice(svc: Services) -> dict[str, Any]:
    """What the owner chose in the console.

    Returns:
        ``check`` and ``skip``, when set.
    """
    return await svc.store.console_settings.get(CHOICE) or {}


def checks(svc: Services, chosen: dict[str, Any]) -> bool:
    """Whether this deployment looks for new versions.

    Returns:
        The configuration's answer, else the owner's, else yes.
    """
    pinned = svc.settings.update_check
    return bool(chosen.get("check", True)) if pinned is None else pinned


async def look(svc: Services) -> bool:
    """Read the release list if it is time to and nobody else did.

    Returns:
        Whether the list was read now.
    """
    if not checks(svc, await choice(svc)):
        return False
    if not await svc.store.console_settings.turn(TURN, CHECK_EVERY):
        return False
    found = await asyncio.to_thread(releases.fetch, svc.settings.update_releases_url)
    if found is None:
        logger.debug("update_list_not_read")
        return False
    keep = [r.stored() for r in releases.newer(found, __version__)[:SHOWN]]
    await svc.store.console_settings.put(
        FOUND, {"at": utcnow().isoformat(), "releases": keep}, "evokai"
    )
    return True


async def note_result(svc: Services) -> str | None:
    """Write the outcome of the last update in the audit log, once.

    The service asked for the update, the updater ended it while the service was down: the
    service that runs now tells how it went.

    Returns:
        The update's id once it is in the log, None while there is nothing to write.
    """
    if not installable(svc.settings):
        return None
    state = await asyncio.to_thread(Channel(str(svc.settings.updates_dir)).state)
    if not state or not state.get("outcome") or not isinstance(state.get("id"), str):
        return None
    done = await svc.store.audit.query(
        None, everything=True, action=RESULT, target=state["id"], limit=1
    )
    if not done:
        view = _state_view(state)
        await svc.store.audit.add(
            application_id=None,
            actor="evokai-updater",
            actor_kind="system",
            role=None,
            action=RESULT,
            target=f"{view['to']} ({state['id']})"[:300],
            before={"version": view["from"]},
            after={"outcome": view["outcome"], "error": view["error"]},
        )
    return state["id"]


async def run(svc: Services) -> None:
    """Look every few hours and note how updates ended, for as long as the service runs."""
    if not available(svc.settings):
        return
    # Many installs may start at the same hour: they do not ask at the same second.
    due = time.monotonic() + FIRST_AFTER + random.uniform(0, 60)  # ruff: ignore[suspicious-non-cryptographic-random-usage]
    noted = None
    while True:
        if installable(svc.settings):
            with contextlib.suppress(Exception):
                state = await asyncio.to_thread(Channel(str(svc.settings.updates_dir)).state)
                if state and state.get("outcome") and state.get("id") != noted:
                    noted = await note_result(svc)
        if time.monotonic() >= due:
            due = time.monotonic() + WAKE_EVERY
            with contextlib.suppress(Exception):
                await look(svc)
        await asyncio.sleep(RESULT_EVERY if installable(svc.settings) else WAKE_EVERY)


# What the console shows


def _text(value: object, limit: int = 500) -> str | None:
    return value[:limit] if isinstance(value, str) else None


def _state_view(state: dict[str, Any]) -> dict[str, Any]:
    error = state.get("error")
    return {
        "id": _text(state.get("id")),
        "from": _text(state.get("from"), 40),
        "to": _text(state.get("to"), 40),
        "step": _text(state.get("step"), 40),
        "startedAt": _text(state.get("startedAt"), 40),
        "finishedAt": _text(state.get("finishedAt"), 40),
        "outcome": _text(state.get("outcome"), 40),
        "error": {"code": _text(error.get("code"), 40), "detail": _text(error.get("detail"))}
        if isinstance(error, dict)
        else None,
    }


def _install(svc: Services) -> dict[str, Any]:
    """The updater, as the console shows it: whether it can update now, and the last update.

    Returns:
        ``ready``, ``reason`` (why not) and ``update`` (the last one, or the one in progress).
    """
    channel = Channel(str(svc.settings.updates_dir))
    updater, state, request = channel.updater(), channel.state(), channel.request()
    update = _state_view(state) if state else None
    if request and request.fresh() and (update is None or update["id"] != request.id):
        update = {
            **_state_view({}),
            "id": request.id,
            "from": __version__,
            "to": request.version,
            "step": "asked",
        }
    if updater is None:
        reason = "silent"
    elif updater.get("protocol") != PROTOCOL:
        reason = "protocol"
    else:
        reason = _text(updater.get("problem"), 40)
    if update and update["outcome"] is None:
        reason = reason if reason == "silent" else "busy"
    return {"ready": reason is None, "reason": reason, "update": update}


async def view(svc: Services) -> dict[str, Any]:
    """Everything the console shows about versions.

    Returns:
        ``available`` alone when this install has nothing to do with updates; else ``current``,
        ``check`` (enabled, pinned, at), ``releases`` (the newer ones), ``latest``, ``notice``
        (whether to say so), ``skipped``, ``guide`` and ``install`` (None without an updater).
    """
    if not available(svc.settings):
        return {"available": False}
    chosen = await choice(svc)
    on = checks(svc, chosen)
    found = (await svc.store.console_settings.get(FOUND) if on else None) or {}
    items = releases.newer(releases.restore(found.get("releases")), __version__)
    latest = items[0].version if items else None
    skipped = releases.number(chosen.get("skip"))
    return {
        "available": True,
        "current": __version__,
        "check": {
            "enabled": on,
            "pinned": svc.settings.update_check is not None,
            "at": _text(found.get("at"), 40),
        },
        "releases": [
            {"version": r.version, "publishedAt": r.published_at, "notes": r.notes, "url": r.url}
            for r in items
        ],
        "latest": latest,
        "skipped": skipped,
        "notice": latest is not None and (skipped is None or Version(latest) > Version(skipped)),
        "guide": releases.GUIDE,
        "install": await asyncio.to_thread(_install, svc) if installable(svc.settings) else None,
    }
