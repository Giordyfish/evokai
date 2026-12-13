"""Files the agent made for a person (``evokai.sandbox.files``), through their signed links.

A link is minted for the file's own person (its signature covers the file, the application, the
person, the conversation and the expiry) and works for ``EVOKAI_FILE_LINK_TTL`` seconds. The file
is always a download: ``Content-Disposition: attachment``, ``nosniff`` and a CSP that runs
nothing, never cached by a shared cache.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from evokai.api.deps import services
from evokai.core.errors import Forbidden, NotFound
from evokai.db.repositories import Who
from evokai.sandbox import files as fl
from evokai.services import Services

router = APIRouter(prefix="/v1/files", tags=["session"])
Svc = Annotated[Services, Depends(services)]


@router.get("/{file_id}", include_in_schema=False)
async def download(
    file_id: str,
    svc: Svc,
    e: Annotated[int, Query()],
    s: Annotated[str, Query(max_length=64)],
) -> Response:
    """A file the agent made, through the signed link of its ``file`` event.

    Returns:
        The file, as a download.

    Raises:
        Forbidden: The link is forged, expired, or another person's.
        NotFound: The file or its conversation is gone.
    """
    row = await svc.store.attachments.made(file_id[:64])
    if row is None:
        raise NotFound()
    if not fl.verify(svc.keyring, row, e, s):
        raise Forbidden("This link has expired.", code="link")
    # An expired conversation is gone for readers before the purge deletes it.
    if await svc.store.sessions.get(Who(row.application_id, row.subject), row.session_id) is None:
        raise NotFound()
    data = await svc.store.attachments.made_data(row.id)
    if data is None:
        raise NotFound()
    return Response(
        data,
        media_type=row.media_type,
        headers={
            "Content-Disposition": fl.disposition(row.name),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; sandbox",
            "Referrer-Policy": "no-referrer",
        },
    )
