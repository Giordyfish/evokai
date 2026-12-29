"""Whether this install has anything to do with updates, and whether it may update itself."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from evokai.core.config import Settings


def available(settings: Settings) -> bool:
    """Whether this install looks for new versions and shows them (the one switch of the package).

    Evokai Desktop is updated by its own installer: its mode (``settings.desktop``) turns all of
    this off.

    Returns:
        True on a server.
    """
    return not getattr(settings, "desktop", False)


def installable(settings: Settings) -> bool:
    """Whether this install opted in to updates from the console.

    Returns:
        True when an updater shares a directory with this service.
    """
    return available(settings) and bool(settings.updates_dir)
