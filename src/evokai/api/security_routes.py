"""The security layer of an application: its policy, the effective controls and the events."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field

from evokai import audit, policies
from evokai.api.deps import admin_app, services
from evokai.assistant.privacy import lists_everyone, own_subject
from evokai.core import outbound
from evokai.core.errors import BadRequest, NotFound
from evokai.costs.alerts import check_webhook
from evokai.db import models as m
from evokai.db.kinds import GATEWAY
from evokai.guard import SecurityPolicy, attached, catalogue
from evokai.guard.alerts import AlertSettings
from evokai.guard.config import settings_above
from evokai.guard.extras import EXTRA_TYPES, OPT_IN, STRONG_ONLY
from evokai.identity.models import AppPrincipal
from evokai.protection import DataProtection
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/security", tags=["security"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]


async def _app(svc: Services, a: AppPrincipal) -> m.Application:
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    return app


def pii_choices(svc: Services) -> dict[str, Any]:
    """What the levels of ``pii.model`` can use on this deployment.

    Returns:
        pictures (whether their text can be read), piiModel (whether the local model of
        ``strong`` can be used) and piiExtraTypes.
    """
    return {
        "piiModel": svc.guard.detector.status().view(),
        "pictures": svc.guard.pictures.status().view(),
        "piiExtraTypes": [
            {"id": t, "optIn": t in OPT_IN, "strongOnly": t in STRONG_ONLY} for t in EXTRA_TYPES
        ],
    }


async def security_view(svc: Services, app: m.Application) -> dict[str, Any]:
    """The application's policy as the console shows it.

    Returns:
        enabled, policy (as set), effective (modes, settings, the system policy's minimums in
        ``floors``, which scope decided each mode in ``sources``, the controls agents may only make
        stricter in ``locked``), above (the settings without the application's own, and the ones
        the system gives in ``sources``), version (the policy's current version), controls (the
        catalogue), agents (each agent's own policy, its effective ``modes`` and their
        ``sources``, the ``inherited`` modes it would have without its own policy, and what of its
        policy a lock or a system minimum leaves without effect in ``ignored``), eventTtlDays,
        defaultEventTtlDays, classifiers (each injection classifier and whether this deployment can
        use it),
        defaultClassifier (what ``default`` means here, or None), piiModel (whether the local
        personal data model of ``pii.model.level: strong`` can be used) and piiExtraTypes (the
        types the levels of ``pii.model`` add).
    """
    effective = svc.guard.policy(app)
    agents = []
    for row in await svc.store.agents.active_all(app.id):
        own = row.definition.get("security")
        applied = svc.guard.policy(app, _Agent(own))
        agents.append({
            "name": row.name,
            "security": own,
            "modes": applied.modes,
            "inherited": effective.modes,
            "sources": applied.sources,
            "ignored": list(applied.ignored),
        })
    latest = await svc.store.policies.latest(app.id)
    return {
        "enabled": svc.guard.enabled,
        "policy": app.security or {},
        "effective": effective.view(),
        "above": settings_above(policies.system_security()),
        "version": latest.number if latest else 0,
        "controls": catalogue(ai_tools=app.kind == GATEWAY or attached.asked(effective)),
        "agents": agents,
        "eventTtlDays": app.security_event_ttl_days,
        "defaultEventTtlDays": svc.settings.security_event_ttl_days,
        "classifiers": svc.guard.classifiers.view(),
        "defaultClassifier": svc.guard.classifiers.default_id(),
        "moderationClassifiers": svc.guard.classifiers.moderation_view(),
        **pii_choices(svc),
    }


class _Agent:
    """Just the security policy of an agent definition (for resolving its modes)."""

    def __init__(self, security: dict[str, Any] | None) -> None:
        """Hold the policy."""
        self.security = security
        self.name = ""
        self.instructions = ""


@router.get("")
async def get_security(svc: Svc, a: Admin) -> dict[str, Any]:
    """The application's security policy, what applies, and each agent's own policy.

    Returns:
        The security view.
    """
    return await security_view(svc, await _app(svc, a))


@router.put("")
async def put_security(
    body: SecurityPolicy,
    svc: Svc,
    a: Admin,
    request: Request,
    note: Annotated[str | None, Query(max_length=500)] = None,
    force: bool = False,
) -> dict[str, Any]:
    """Replace the application's security policy (unset fields follow the defaults).

    Agents may override it in their own definition (``security``). Effective from the next turn.
    A change is a new version of the application's policy (``note`` is kept with it). The
    application's policy tests run first: when one fails the policy is not saved (409
    ``policy_tests_failed``, with ``failures``) unless ``force`` is true.

    Returns:
        The security view (400 ``unknown_pii_types`` when ``pii.types`` names a type that is
        neither built-in nor declared).
    """
    app = await _app(svc, a)
    content = policies.PolicyContent(
        security=body,
        data_protection=DataProtection.from_stored(app.data_protection)
        if app.data_protection
        else None,
    )
    await policies.save_application(
        svc, app, content, by=audit.actor_of(a)[0], note=note, force=force, parts=("security",)
    )
    await audit.record(request, a, "security.policy", before=app.security, after=body.stored())
    return await security_view(svc, await _app(svc, a))


def _event(e: m.SecurityEvent) -> dict[str, Any]:
    return {
        "id": e.id,
        "at": e.created_at.isoformat(),
        "control": e.control,
        "rule": e.rule,
        "action": e.action,
        "mode": e.mode,
        "severity": e.severity,
        "direction": e.direction,
        "agent": e.agent_name,
        "subject": e.subject,
        "conversationId": e.session_id,
        "turnId": e.turn_id,
        "tool": e.tool,
        "snippet": e.snippet,
        "details": e.details or {},
    }


Start = Annotated[datetime | None, Query(alias="from")]
End = Annotated[datetime | None, Query(alias="to")]


@router.get("/events")
async def events(
    svc: Svc,
    a: Admin,
    start: Start = None,
    end: End = None,
    control: str | None = None,
    rule: str | None = None,
    action: str | None = None,
    severity: str | None = None,
    agent: str | None = None,
    subject: str | None = None,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    """Security events, newest first, with filters (``control`` ending in ``.`` is a prefix).

    Snippets are masked and clipped when recorded: no secret or raw personal data is ever stored.

    Returns:
        items, and ``next`` (the ``before`` of the next page) when there may be more.
    """
    mine = await own_subject(svc, a)
    if mine is not None and not lists_everyone(a):
        # A system application: the snippets are a person's words; their own only.
        if subject and subject != mine:
            return {"items": [], "next": None}
        subject = mine
    rows = await svc.store.security_events.query(
        a.application_id,
        limit=limit,
        before=before,
        start=start,
        end=end,
        control=control,
        rule=rule,
        action=action,
        severity=severity,
        agent=agent,
        subject=subject,
    )
    nxt = rows[-1].created_at.isoformat() if len(rows) == limit else None
    return {"items": [_event(e) for e in rows], "next": nxt}


@router.get("/summary")
async def summary(
    svc: Svc,
    a: Admin,
    start: Start = None,
    end: End = None,
    agent: str | None = None,
) -> dict[str, Any]:
    """Counts of a period (default: everything kept) by rule, control, action and severity.

    Returns:
        total, byRule, byControl, byAction, bySeverity.
    """
    return await svc.store.security_events.summary(
        a.application_id, start=start, end=end, agent=agent
    )


class AlertsBody(AlertSettings):
    """The alert settings as written."""

    secret: str | None = Field(default=None, max_length=200)
    """Signs the webhook's deliveries. Left out: the one there is stays; ``""`` removes it."""


async def _alerts_view(svc: Services, app: m.Application) -> dict[str, Any]:
    return {
        "settings": AlertSettings.of(app).model_dump(mode="json"),
        "hasSecret": bool((app.security_alerts or {}).get("secret_encrypted")),
        "destinations": await svc.alerts.destinations(app),
        "items": await svc.alerts.recent(app.id),
    }


@router.get("/alerts")
async def get_alerts(svc: Svc, a: Admin) -> dict[str, Any]:
    """The application's alert rules, where alerts go, and the last ones with their deliveries.

    Returns:
        settings (rules, webhook), hasSecret, destinations (kind and name of each) and items.
    """
    return await _alerts_view(svc, await _app(svc, a))


@router.put("/alerts")
async def put_alerts(body: AlertsBody, svc: Svc, a: Admin, request: Request) -> dict[str, Any]:
    """Replace the alert rules and the webhook. No rule and no webhook: nothing is sent.

    Returns:
        The same view as the read.

    Raises:
        BadRequest: A webhook outside ``EVOKAI_ALERT_WEBHOOK_ALLOW`` or without a secret.
    """
    app = await _app(svc, a)
    before = dict(app.security_alerts or {})
    secret = before.get("secret_encrypted")
    if body.secret is not None:
        secret = svc.keyring.encrypt(body.secret) if body.secret else None
    body.webhook = (body.webhook or "").strip() or None
    if body.webhook:
        check_webhook(body.webhook, svc.settings.alert_webhook_allow)
        outbound.check_syntax(body.webhook, "The webhook's address")
        if not secret:
            raise BadRequest("A webhook needs a secret that signs it.", code="webhook_secret")
    stored = body.model_dump(mode="json", exclude={"secret"})
    if secret:
        stored["secret_encrypted"] = secret
    kept = stored if body.rules or body.webhook or secret else None
    await svc.store.applications.update(app.id, security_alerts=kept)
    svc.alerts.wake()
    await audit.record(
        request,
        a,
        "security.alerts",
        before={k: v for k, v in before.items() if k != "secret_encrypted"} or None,
        after={k: v for k, v in stored.items() if k != "secret_encrypted"}
        | {"hasSecret": bool(secret)},
    )
    return await _alerts_view(svc, await _app(svc, a))


@router.post("/alerts/test")
async def test_alerts(svc: Svc, a: Admin, request: Request) -> dict[str, Any]:
    """Send a test message to every saved destination now.

    Returns:
        items: kind, name, ok and status of each.

    Raises:
        BadRequest: There is no destination.
    """
    results = await svc.alerts.test(await _app(svc, a))
    if not results:
        raise BadRequest(
            "Save a webhook, or set alerts on a Slack or Teams channel.", code="no_destination"
        )
    await audit.record(request, a, "security.alerts_test", after={"items": results})
    return {"items": results}
