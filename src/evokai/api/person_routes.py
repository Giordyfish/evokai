"""What a person has: a computed, read-only view for who runs the application or the deployment.

It is worked out from the settings (``evokai.sessions.person_view``): it opens no session of the
person, mints nothing, and shows no conversation and no memory. Every look is in the audit log; a
person of the console also reads who looked, where the console tells them who viewed their
conversations. The people of a gateway have theirs in ``evokai.api.profiles_routes``.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, StringConstraints

from evokai import audit
from evokai.api.console_routes import deployment_actor
from evokai.api.deps import admin_app, operator, services
from evokai.assistant import privacy
from evokai.core.errors import BadRequest, Forbidden, NotFound
from evokai.db.repositories import APPLICATION, GATEWAY
from evokai.identity import console, provisioning
from evokai.identity.models import AppPrincipal
from evokai.services import Services
from evokai.sessions import person_view

router = APIRouter(prefix="/v1/admin", tags=["admin"])
users = APIRouter(prefix="/v1/console", tags=["console"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]
Word = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class PersonView(BaseModel):
    """Whose view, as their next session would be opened."""

    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    """The application's own id of the person."""
    tags: list[Word] | None = Field(default=None, max_length=20)
    """Their tags; omitted = those of their last conversation."""
    groups: list[Word] = Field(default_factory=list, max_length=50)
    """Their groups: Evokai does not keep them, the application says them at each session."""


@router.post("/person-view")
async def view_person(body: PersonView, svc: Svc, a: Admin, request: Request) -> dict[str, Any]:
    """Which agents, tools, permissions, rules and limits a person has, and why (owner).

    Returns:
        ``evokai.sessions.person_view.of``.

    Raises:
        Forbidden: The assistant asked (``person``): a person looks, in the console.
        BadRequest: A gateway or a system application, whose people are elsewhere
            (``not_an_application``).
        NotFound: The application is gone.
    """
    if a.via:
        raise Forbidden("A person looks at this in the console.", code="person")
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    if app.system or app.kind != APPLICATION:
        raise BadRequest("Only an application has people of its own.", code="not_an_application")
    said = await person_view.of(svc, app, body.subject, body.tags, body.groups)
    await audit.record(
        request,
        a,
        "person.view",
        target=f"subject:{privacy.key_of(svc, app.id, body.subject)}",
    )
    return said


@users.post("/users/{user_id}/view", dependencies=[Depends(operator)])
async def view_console_user(user_id: str, svc: Svc, request: Request) -> dict[str, Any]:
    """What a console user may see and change, and why (deployment owner).

    Returns:
        user (id, name, email), entry (``open`` or why their next sign-in is refused: ``disabled``,
        ``left``, ``not_in_directory``), keptByDirectory (the last owner: the console alone),
        deploymentOwner, lastLoginAt (the roles are those of that sign-in) and items: every
        application and gateway they see, with slug, name, kind, role and from (``*`` or the slug
        the role was given for).

    Raises:
        NotFound: Unknown user.
    """
    user = await svc.store.console_users.get(user_id)
    if user is None:
        raise NotFound()
    roles = dict(user.roles or {})
    # Only what a login's roles say: nothing is signed, and nobody can act with it.
    said = console.ConsoleLogin("sso", None, 0, user_id=user.id, roles=roles)
    items = []
    apps = await svc.store.applications.all(kind=APPLICATION)
    for app in [*apps, *await svc.store.applications.all(kind=GATEWAY)]:
        role = said.role_for(app)
        if role is None:
            continue
        items.append({
            "slug": app.slug,
            "name": app.name,
            "kind": "assistant" if app.system else GATEWAY if app.kind == GATEWAY else APPLICATION,
            "role": role,
            "from": app.slug if roles.get(app.slug) == role else "*",
        })
    entry, kept = await provisioning.entry(svc, user)
    await audit.record(
        request,
        deployment_actor(request, svc),
        privacy.VIEW,
        target=user.email,
        after={"user": user.id},
    )
    return {
        "user": {"id": user.id, "name": user.name, "email": user.email},
        "entry": entry,
        "keptByDirectory": kept,
        "deploymentOwner": said.deployment_owner,
        "lastLoginAt": user.last_login_at.isoformat() if user.last_login_at else None,
        "items": items,
    }
