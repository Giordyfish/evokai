"""Settings that inherit: the system's, an application's, and which agents follow them.

See ``evokai.inheritance`` (the registry and the rules) and ``docs/inheritance.md``. An
application's settings and locks for its agents are a part of its policy, so each save is a policy
version; its own settings (time zone, retention...) stay on the application.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from evokai import audit, policies
from evokai import settings_views as views
from evokai.api import admin_routes
from evokai.api.console_routes import deployment_actor
from evokai.api.deps import admin_app, operator, services
from evokai.core.errors import Forbidden, NotFound
from evokai.identity.models import AppPrincipal
from evokai.services import Services

router = APIRouter(tags=["settings"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]
Owner = [Depends(operator)]
APP = "/v1/admin/settings"
SYSTEM = "/v1/console/system-settings"
NOT_FOR_ASSISTANT = frozenset({"audit_ttl_days", "security_event_ttl_days", "tracing_content"})
"""What a delegated caller (the console assistant) never changes, here as in ``PATCH``."""


async def _app(svc: Services, a: AppPrincipal) -> Any:
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    return app


@router.get(APP)
async def get_settings(svc: Svc, a: Admin) -> dict[str, Any]:
    """Every setting that inherits: what applies to the application and to each agent, and why.

    Returns:
        version (of the application's policy), locked (what the application locks for its
        agents), items (id, group, scope, kind, options, min, max, unit, schema, merge, lock,
        default, system, application, inherited, effective, source, lockedBy) and agents (name,
        inherit, items: own, inherits, inherited, effective, source, lockedBy, ignored per id).
    """
    return await views.application_view(svc, await _app(svc, a))


@router.put(APP)
async def put_settings(
    body: views.SaveSettings, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Change what the application sets, for itself and for the agents that follow it (owner).

    Only the settings named change; null goes back to inheriting. What agents inherit and the
    locks are a new version of the application's policy; the application's own settings are
    written on it, as ``PATCH /v1/admin/application`` does. In force from the next turn.

    Returns:
        The settings, as ``GET`` shows them.

    Raises:
        Forbidden: The console assistant changing what it may not (403 ``assistant_field``).
    """
    if a.via and (bad := sorted(NOT_FOR_ASSISTANT & set(body.values))):
        raise Forbidden(f"The assistant cannot change {', '.join(bad)}.", code="assistant_field")
    app = await _app(svc, a)
    own = views.own_fields(body)
    fields = admin_routes.application_fields(svc, app, admin_routes.AppPatch(**own)) if own else {}
    part = views.part_after(app.settings, body, system=False)
    before = await views.application_view(svc, app)
    await views.check_application_change(svc, app, {**fields, "settings": part.stored()})
    if part.stored() != (app.settings or None):
        fields["settings"] = part.stored()
    if fields:
        by = audit.actor_of(a)[0]
        await svc.store.applications.update(app.id, by=by, note=body.note, **fields)
        svc.agents.invalidate(app.id, "")
    after = await views.application_view(svc, await _app(svc, a))
    await audit.record(
        request,
        a,
        "settings.put",
        target=", ".join(sorted(body.values)),
        before=_own(before, body),
        after=_own(after, body),
    )
    return after


def _own(view: dict[str, Any], body: views.SettingsChange) -> dict[str, Any]:
    """What the application sets of the settings a change names, for the audit log.

    Returns:
        values and locked.
    """
    return {
        "values": {i["id"]: i["application"] for i in view["items"] if i["id"] in body.values},
        "locked": view["locked"],
    }


@router.post(f"{APP}/preview")
async def preview_settings(body: views.PreviewSettings, svc: Svc, a: Admin) -> dict[str, Any]:
    """What a change would do, before it is saved: nothing is written.

    ``security`` and ``data_protection`` (the whole new part) may be given too: their rows are
    the effective policy of the application and of each agent (``security.<control>``,
    ``security.<setting>``, ``data_protection.<path>``).

    Returns:
        changes: scope (application, agent), application, name, id, before, after.
    """
    return {"changes": await views.changes(svc, await _app(svc, a), body, system=False)}


@router.post(f"{APP}/follow")
async def follow_settings(
    body: views.Follow, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Make agents follow the application for some settings, or for all they can inherit.

    Each one gets a new version, saved as ``PUT /v1/admin/agents/{name}`` does (its checks, evals
    and red team gate); its own values stay in the definition, unused.

    Returns:
        items: name, version, created, published per agent.

    Raises:
        NotFound: An agent the application does not have.
    """
    records = {r.name: r for r in await svc.store.agents.active_all(a.application_id)}
    names = list(records) if body.agents == "*" else list(dict.fromkeys(body.agents))
    if missing := [n for n in names if n not in records]:
        raise NotFound(f"Unknown agent: {', '.join(missing)}", code="unknown_agent")
    items = []
    for name in names:
        agent = views.followed(views.stored_agent(records[name]), body.ids)
        saved = await admin_routes.put_agent(name, agent, svc, a, request)
        items.append({"name": name, **saved})
    return {"items": items}


@router.get(SYSTEM, dependencies=Owner)
async def get_system_settings(svc: Svc) -> dict[str, Any]:
    """What the system sets for every application and agent (deployment owners).

    Returns:
        As ``GET /v1/admin/settings``, with no agents; the permissions' defaults are items too
        (``grants.<kind>:<name>``).
    """
    await policies.load_system(svc.store)
    return views.system_view(svc)


@router.put(SYSTEM, dependencies=Owner)
async def put_system_settings(
    body: views.SaveSettings, svc: Svc, request: Request
) -> dict[str, Any]:
    """Change what the system sets (deployment owners): a new version of the system policy.

    Only the settings named change; null goes back to Evokai's value or the deployment's. In
    force on every instance from the next turn.

    Returns:
        The system's settings, as ``GET`` shows them.
    """
    before = await policies.load_system(svc.store)
    actor = deployment_actor(request, svc)
    part = views.part_after(before.settings, body, system=True)
    content = policies.PolicyContent.model_construct(
        security=before.security, data_protection=before.data_protection, settings=part
    )
    # The security part stays as it is: a policy test that fails already does not refuse this.
    await policies.save_system(svc, content, by=actor.actor, note=body.note, force=True)
    await audit.record(
        request,
        actor,
        "system_settings.put",
        target="system",
        before=before.settings.stored() if before.settings else None,
        after=part.stored(),
    )
    return views.system_view(svc)


@router.post(f"{SYSTEM}/preview", dependencies=Owner)
async def preview_system_settings(body: views.PreviewSettings, svc: Svc) -> dict[str, Any]:
    """What a change of the system would do to every application and agent; nothing is written.

    Returns:
        changes, as ``POST /v1/admin/settings/preview``.
    """
    await policies.load_system(svc.store)
    return {"changes": await views.system_changes(svc, body)}
