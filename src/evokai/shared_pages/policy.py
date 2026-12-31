"""What a session opened from a shared page may do: its routes, its grants and its limits."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Iterable
from dataclasses import replace
from typing import TYPE_CHECKING

from evokai import grants as g
from evokai.core.errors import AppError, Forbidden, Unauthorized

if TYPE_CHECKING:
    from evokai.core.security import SessionClaims
    from evokai.core.shared import SharedState
    from evokai.db.repositories import Store
    from evokai.grants import Grants

HOUR = 3_600
DAY = 86_400

ROUTES = frozenset({
    ("GET", "/v1/session"),
    ("GET", "/v1/session/connections"),
    ("GET", "/v1/session/conversation"),
    ("GET", "/v1/session/events"),
    ("POST", "/v1/session/chat"),
    ("POST", "/v1/session/regenerate"),
    ("POST", "/v1/session/follow-ups"),
    ("POST", "/v1/session/tool-results"),
    ("POST", "/v1/session/turns/{turn_id}/cancel"),
    ("POST", "/v1/session/messages/{message_id}/feedback"),
    ("POST", "/v1/session/files/{file_id}/link"),
})
"""What a shared page's session may call. Everything else is refused, a new route included."""
PERSON_ROUTES = (
    "/v1/session/connections",
    "/v1/session/memories",
    "/v1/session/memory-consent",
    "/v1/session/attachments/",
)
"""What it may call too once the person signed in."""


def check_route(claims: SessionClaims, method: str, path: str) -> None:
    """Refuse a request a shared page's session has no use for.

    Args:
        claims: The session.
        method: The request's method.
        path: The path template of its route, without the base path.

    Raises:
        Forbidden: Not one of the page's routes (403 ``page_route``).
    """
    if claims.page is None or (method.upper(), path) in ROUTES:
        return
    if claims.guest or not path.startswith(PERSON_ROUTES):
        raise Forbidden("This page cannot do that.", code="page_route")


def limited(grants: Grants, claims: SessionClaims, acting: Iterable[str] = ()) -> Grants:
    """The application's grants as a shared page's session has them.

    Args:
        grants: The application's grants.
        claims: The session.
        acting: The MCP servers that need the person's own credential (a page never holds one).

    Returns:
        The same grants for any other session.
    """
    if claims.page is None:
        return grants
    off = {(g.CLIENT, g.CLIENT_SESSION)} | {(g.MCP, name) for name in acting}
    if claims.guest:
        off |= {(g.CONNECTION, p) for p in g.CONNECTION_PROVIDERS}
        off |= {(g.CLIENT, "memory"), (g.ATTACHMENTS, "*")}
    return replace(grants, overrides={**grants.overrides, **dict.fromkeys(off, False)})


async def admit(store: Store, shared: SharedState, claims: SessionClaims, grants: Grants) -> Grants:
    """Let a shared page's message in: the page is open and within its limits.

    Args:
        store: The repositories.
        shared: Where the messages are counted, for every instance together.
        claims: The session.
        grants: The application's grants.

    Returns:
        What the turn may use (``limited``), without the tools that change data unless the page
        allows them.

    Raises:
        Unauthorized: The page is no longer shared (401 ``page``).
        AppError: The visitor or the page reached its limit (429 ``page_limit``).
    """
    if claims.page is None:
        return grants
    page = await store.shared_pages.live(claims.page)
    closed = page is None or page.application_id != claims.application_id
    if page is None or closed or not grants.channel("page") or (page.sign_in and claims.guest):
        raise Unauthorized("This page is no longer shared.", code="page")
    who = hashlib.sha256(claims.subject.encode()).hexdigest()[:32]
    now = int(time.time())
    # The visitor first: who is over their own limit does not use up everybody's.
    for key, limit, window in (
        (f"page:{page.id}:{who}", page.visitor_hourly, HOUR),
        (f"page:{page.id}", page.daily, DAY),
    ):
        if await shared.incr(f"{key}:{window}:{now // window}", window * 2) > limit:
            raise AppError(
                "Too many messages on this page. Try again later.", code="page_limit", status=429
            )
    servers = await store.mcp_servers.all(claims.application_id)
    acting = [s.name for s in servers if s.auth == "forward_user" and not s.connector]
    grants = limited(grants, claims, acting)
    if page.changes:
        return grants
    # Without confirmations no tool that changes data is offered (``McpRegistry.toolbox``).
    return replace(grants, overrides={**grants.overrides, (g.CLIENT, "confirm"): False})
