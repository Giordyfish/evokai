"""What the admin API's rename and describe routes share (``evokai.renames``, ``evokai.naming``).

Every kind a person names has ``PATCH`` on its own path, taking its name or its stable id, with
``{"name"?: ..., "description"?: ...}``: a new name renames it (``<kind>.rename`` in the audit
log), a description replaces the old one (``<kind>.describe``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import sqlalchemy as sa
from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit
from evokai.naming import MAX_DESCRIPTION, clean_description, is_id
from evokai.renames import Renamed


class ResourcePatch(BaseModel):
    """A new name, a new description, or both (what is left out stays)."""

    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200)
    """The new name. Everything that names the resource in live configuration follows; callers
    outside Evokai that use the old name must switch to the new one or to the id."""
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION + 200)
    """Plain text, at most 1,000 characters once trimmed; an empty text removes it."""


async def apply(
    request: Request,
    who: Any,
    kind: str,
    body: ResourcePatch,
    *,
    ident: str,
    name: str,
    description: str,
    rename: Callable[[str], Awaitable[Renamed]],
    describe: Callable[[str], Awaitable[None]],
    target: Callable[[str], str] = lambda n: n,
    limit: int = MAX_DESCRIPTION,
) -> dict[str, Any]:
    """Rename and describe one resource, with an audit entry for each change.

    Args:
        request: The request (for the audit log).
        who: The caller.
        kind: The audit log's kind (``agent``, ``mcp_server``...).
        body: The change.
        ident: The resource's stable id.
        name: Its current name.
        description: Its current description.
        rename: Renames it (``evokai.renames``).
        describe: Stores a new description.
        target: The audit log's target for a name.
        limit: The most characters of a description.

    Returns:
        id, name, description, before (the old name, when it changed) and references (what
        followed the new name).
    """
    out: dict[str, Any] = {"id": ident, "name": name, "description": description, "references": []}
    if body.name is not None and body.name.strip() != name:
        done = await rename(body.name)
        out.update(name=done.after, references=done.references, id=done.id or ident)
        if done.after != done.before:
            out["before"] = done.before
            await audit.record(
                request,
                who,
                f"{kind}.rename",
                target=target(done.after),
                before={"name": done.before},
                after={"name": done.after, "references": done.references},
            )
    if body.description is not None:
        text = clean_description(body.description, limit)
        if text != description:
            await describe(text)
            await audit.record(
                request,
                who,
                f"{kind}.describe",
                target=target(out["name"]),
                before={"description": description},
                after={"description": text},
            )
        out["description"] = text
    return out


async def by_id(svc: Any, model: Any, application_id: str, ref: str, column: Any = None) -> str:
    """A name for a reference that may be a stable id (old routes take a name in their path).

    Args:
        svc: Services.
        model: The table (with ``application_id`` and ``name``).
        application_id: The application.
        ref: A name or an id.
        column: The stable id column (the row id by default).

    Returns:
        The name of the resource with that id, else ``ref`` as it came.
    """
    if not is_id(ref):
        return ref
    col = column if column is not None else model.id
    async with svc.store.db.session() as s:
        q = sa.select(model.name).where(model.application_id == application_id, col == ref)
        found = (await s.execute(q.limit(1))).scalar_one_or_none()
    return found or ref
