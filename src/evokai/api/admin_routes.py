"""Admin API, with an application's admin key.

The application, its keys, agents, MCP servers, skills.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit, renames
from evokai.agents import skills as sk
from evokai.agents.definitions import AgentDef
from evokai.agents.modules import (
    check_agent_modules,
    check_data,
    check_parameters_schema,
    check_prompt_in_use,
    render_legacy,
    render_template,
    render_text,
    validate_params,
)
from evokai.agents.prompts import long_date
from evokai.agents.templates import check_agent_templates, check_prompt, syntax_to_save
from evokai.api import owned
from evokai.api.deps import admin_app, services
from evokai.api.renaming import ResourcePatch, apply, by_id
from evokai.assistant.delegation import login_subject
from evokai.assistant.privacy import MAX_TTL_DAYS, lists_everyone, own_subject
from evokai.audio.speech.markup import MarkupDef
from evokai.audio.speech.voice_settings import check_voice_settings
from evokai.audio.speech.waiting import WaitPhrasesDef, built_in_phrases, deployment_wait_phrases
from evokai.capabilities import CapabilityError, check_settings
from evokai.connectors import URL_SCHEME as CONNECTOR_URL
from evokai.connectors import describe as describe_connectors
from evokai.connectors import validate as validate_connector
from evokai.connectors.base import check_env_names
from evokai.connectors.catalog import mailbox_folders
from evokai.core import linear, outbound
from evokai.core.caps import (
    LEGACY,
    CapsSpec,
    caps_of,
    check_currency,
    currency_of,
    legacy_conflicts,
)
from evokai.core.errors import AppError, BadRequest, Conflict, Forbidden, NotFound
from evokai.core.security import generate_key
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.environments import TEST, Environment
from evokai.evals.redteam.service import gate_of
from evokai.grants import explicit_client_tools, grants_of
from evokai.i18n import known_locales, locale_of, pack
from evokai.identity import made_keys, provisioning, roles
from evokai.identity.models import AppPrincipal
from evokai.inheritance import EMPTY, defaults_of, of_application, resolve_agent
from evokai.llm.policy import MAX_OUTPUT_TOKENS_RANGE
from evokai.mcp import changes as tool_changes
from evokai.mcp.registry import EVAL_ORIGINS, forwarded_origins, origin
from evokai.mcp_admin.via import via_mcp
from evokai.naming import MAX_DESCRIPTION, check_name, clean_description
from evokai.privacy import Residency, residency_allows
from evokai.protection import DataProtection, protection, stored_profile
from evokai.sandbox.skill_scripts import unavailable_reason
from evokai.services import Services
from evokai.settings_views import InheritedNotAllowed, check_application_change, model_problems
from evokai.tools.typescript import ToolTypes, declarations

router = APIRouter(prefix="/v1/admin", tags=["admin"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]


class AppPatch(BaseModel):
    """Changeable application settings."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    """The application's name, as people read it (its slug stays: config files, SSO rules and
    addresses use the slug). A change is a rename in the audit log (``application.rename``)."""
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION + 200)
    """What the application is for, plain text (1,000 characters at most); "" removes it."""
    monthly_cap_usd: float | None = Field(default=None, ge=0)
    """The old monthly cap, in USD (applies while ``caps`` sets no application month)."""
    daily_cap_usd: float | None = Field(default=None, ge=0)
    """The old daily cap, in USD (null clears it)."""
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    """The currency of ``caps``, an ISO code (USD by default). Spend stays recorded in USD."""
    exchange_rate: float | None = Field(default=None, gt=0)
    """Units of ``currency`` per 1 USD (required when the currency is not USD)."""
    caps: CapsSpec | None = None
    """Caps per calendar window in ``currency``: ``application`` and ``subject``, each a list of
    ``{period: day|week|month, amount, resets}`` (a weekday for a week, a day of the month for a
    month), reset at 00:00 in ``timezone``. Replaces the stored caps; null removes them. A cap
    set here must not also be set by an old ``*_usd`` field in the same request; the old field of
    a cap it sets is cleared."""
    allowed_origins: list[str] | None = None
    allowed_models: list[str] | None = None
    storage_mode: Literal["evokai", "external"] | None = None
    conversation_ttl_days: int | None = Field(default=None, ge=1, le=3650)
    """Conversations disappear this many days after their last message; null = kept."""
    residency: Residency | None = None
    """Data residency: the region where data lives and the inference geographies (``eu``...) or
    model patterns allowed; models outside it are never called. null = no declaration."""
    data_protection: DataProtection | None = None
    """The data protection profile: ``residency`` (geographies, countries), ``jurisdiction``
    (``eu`` or countries), ``retention`` (``any``, ``no_training``, ``zero_retention``),
    ``browser`` (what the application lets the browser send to its vendor); every external
    processor must meet all that are set. null = none."""
    audit_ttl_days: int | None = Field(default=None, ge=1, le=3650)
    """Audit log entries are deleted this many days after the change; null = the deployment's
    default (``EVOKAI_AUDIT_TTL_DAYS``)."""
    security_event_ttl_days: int | None = Field(default=None, ge=1, le=3650)
    """Security events are deleted this many days after they happened; null = the deployment's
    default (``EVOKAI_SECURITY_EVENT_TTL_DAYS``)."""
    voice_engine: Literal["browser", "server"] | None = None
    """Default speech engine for sessions whose token does not choose one."""
    subject_monthly_usd: float | None = Field(default=None, ge=0)
    """Default monthly cap of each subject (a session token may override it)."""
    subject_daily_usd: float | None = Field(default=None, ge=0)
    """Default daily cap of each subject (a session token may override it)."""
    locale: str | None = Field(default=None, pattern=r"^[a-z]{2}(-[A-Z]{2})?$")
    """Language of Evokai's messages and speech rules (default en; packs in evokai/locales)."""
    timezone: str | None = Field(default=None, max_length=64)
    """IANA time zone for dates in prompts and for the caps' windows (UTC by default)."""
    messages: dict[str, str] | None = None
    """Overrides of Evokai's messages: limit.app, limit.appWeek, limit.appDay,
    limit.subjectMonth, limit.subjectWeek, limit.subjectDay ({appName} and {resets} are
    replaced)."""
    eval_monthly_usd: float | None = Field(default=None, ge=0)
    """The monthly budget of the application's evals (2 by default), apart from its caps."""
    eval_judge_model: str | None = Field(default=None, max_length=200)
    """The model that judges rubric checks; without one they are skipped."""
    eval_on_save: bool | None = None
    """Run an agent's eval cases when a new version is saved (default true)."""
    eval_credential: str | None = Field(default=None, max_length=8_000)
    """A test user's token for forward_user MCP servers in evals (kept encrypted; "" clears)."""
    memory_mode: Literal["off", "ask", "on"] | None = None
    """Long-term memory: ``off``, ``ask`` (only for people who said yes, asked once in the chat
    panel or by the application at token mint) or ``on`` (the default, unless a person said no)."""
    memory_ttl_days: int | None = Field(default=None, ge=1, le=3650)
    """Memories expire this many days after they were written or confirmed; null = kept."""
    redteam_gate: Literal["off", "monitor", "enforce"] | None = None
    """Publishing a version whose red team score is below ``redteam_min_score``: ``off`` (the
    default), ``monitor`` (published, with a warning) or ``enforce`` (held back until it scores
    at least that)."""
    redteam_min_score: float | None = Field(default=None, ge=0, le=100)
    """The least security score a version needs (80 by default)."""
    redteam_on_save: bool | None = None
    """Run the red team suite when a new version is saved (default true)."""
    promote_min_pass_rate: float | None = Field(default=None, ge=0, le=100)
    """The lowest pass rate of an agent's test cases on a version to promote it from test to
    production (null: no condition). Saving straight to production does not check it."""
    unanswered_questions: bool | None = None
    """Collect the questions the knowledge bases could not answer (default false;
    ``evokai.quality.questions``)."""
    improvements: bool | None = None
    """Let a person ask for changes to an agent proposed from what went wrong (default false;
    ``evokai.quality.improvements``)."""
    cost_alert_thresholds: list[Annotated[int, Field(ge=1, le=200)]] | None = Field(
        default=None, max_length=6
    )
    """Shares of a cap (75, 90, 100 by default) a month-end forecast fires an alert at."""
    cost_alert_webhook: str | None = Field(default=None, max_length=500)
    """An https address on a domain of ``EVOKAI_ALERT_WEBHOOK_ALLOW`` that receives each alert
    (signed with ``cost_alert_secret``); "" clears it."""
    cost_alert_secret: str | None = Field(default=None, max_length=200)
    """The HMAC key of the webhook's signature (kept encrypted, never shown; "" clears it)."""
    tracing_content: Literal["none", "masked", "full"] | None = None
    """What content traces keep: ``none`` (timings and counts), ``masked`` (the default:
    identifiers masked, secrets removed) or ``full`` (secrets removed; read as ``masked`` while
    ``pii.history`` or ``pii.model`` is enforced). External storage keeps none, whatever this
    says."""
    markup: MarkupDef | None = None
    """Inline markup the agents may write: ``cue`` (``{wave}``, delivered as marks on the
    spoken segments) and ``speech`` (``[laughs]``, for expressive voices); null removes it."""
    stt_filter: bool | None = None
    """Drop the phrases speech recognisers make up from silence or noise («Thanks for watching»,
    subtitle credits) from transcripts: true (the default) or false."""
    speech_redaction: bool | None = None
    """Speak e-mails, phone numbers, IBANs and tax codes as neutral words (true, the default) or
    as written (false). The application's own identifiers are said as they ask either way."""
    max_output_tokens: int | None = Field(
        default=None, ge=MAX_OUTPUT_TOKENS_RANGE[0], le=MAX_OUTPUT_TOKENS_RANGE[1]
    )
    """The longest answer of one model call, in tokens, for every agent of the application
    (an agent's own ``max_tokens`` wins); null: the deployment's ``EVOKAI_MAX_OUTPUT_TOKENS``."""
    wait_phrases: WaitPhrasesDef | None = None
    """What every agent says while the person waits in voice mode (on, the delays, the phrases by
    language); an agent's own settings win, a field left out is the deployment's. Null: all the
    deployment's."""


EVAL_KEYS = ("eval_monthly_usd", "eval_judge_model", "eval_on_save", "eval_credential")
"""Eval settings, kept in the application's defaults (see evokai.evals)."""
QUALITY_KEYS = (
    "memory_mode",
    "memory_ttl_days",
    "redteam_gate",
    "redteam_min_score",
    "redteam_on_save",
    "unanswered_questions",
    "improvements",
    "promote_min_pass_rate",
    "cost_alert_thresholds",
    "cost_alert_webhook",
    "cost_alert_secret",
)
"""Memory, red team, unanswered questions and cost alert settings, kept in the application's
defaults."""

DEFAULT_KEYS = frozenset({
    *EVAL_KEYS,
    *QUALITY_KEYS,
    "voice_engine",
    "subject_monthly_usd",
    "subject_daily_usd",
    "locale",
    "timezone",
    "messages",
    "tracing_content",
    "markup",
    "stt_filter",
    "speech_redaction",
    "max_output_tokens",
    "wait_phrases",
})
"""Application settings kept in its defaults."""


def _check_caps(body: AppPatch, fields: dict[str, Any], app: Any) -> None:
    """Validate the caps, the currency and the time zone of a change, and fold in the old fields.

    A cap set both in ``caps`` and by its old ``*_usd`` field in one request is refused; a cap
    ``caps`` sets clears its old field; an old field whose cap the stored ``caps`` set is refused
    (it would not apply).

    Raises:
        BadRequest: Either of these, a currency without its rate, or an unknown time zone.
    """
    old = {name: fields.get(name) for name in LEGACY.values()}
    problems = legacy_conflicts(body.caps, old)
    if "caps" not in fields:
        problems += [
            f"{p.split(' and ')[0]} would not apply: the stored caps set that cap"
            for p in legacy_conflicts(app.caps, old)
        ]
    if problems:
        raise BadRequest("; ".join(problems), code="caps_conflict")
    if "caps" in fields:
        fields["caps"] = body.caps.stored() if body.caps else None
        for scope in ("application", "subject"):
            for cap in getattr(body.caps, scope, None) or []:
                name = LEGACY.get((scope, cap.period))
                if name and name != "monthly_cap_usd":
                    fields[name] = None
    currency = fields.get("currency") or currency_of(app)
    rate = fields["exchange_rate"] if "exchange_rate" in fields else app.exchange_rate
    try:
        check_currency(currency, rate)
    except ValueError as e:
        raise BadRequest(str(e), code="currency") from None
    if fields.get("timezone"):
        try:
            ZoneInfo(fields["timezone"])
        except (ZoneInfoNotFoundError, ValueError):
            raise BadRequest("timezone is an IANA time zone, e.g. Europe/Rome.") from None


@router.get("/application")
async def get_application(svc: Svc, a: Admin) -> dict[str, Any]:
    """The application.

    Returns:
        Its settings, and ``messageDefaults``: the limit messages of its locale (what applies
        where ``messages`` has no override).

    Raises:
        NotFound: Deleted meanwhile.
    """
    app = await svc.store.applications.get(a.application_id)
    if not app:
        raise NotFound()
    return {
        "id": app.id,
        "slug": app.slug,
        "name": app.name,
        "description": app.description or "",
        "monthly_cap_usd": app.monthly_cap_usd,
        "daily_cap_usd": app.daily_cap_usd,
        "currency": currency_of(app),
        "exchange_rate": app.exchange_rate,
        "caps": app.caps,
        "effectiveCaps": [c.view() for c in caps_of(app)],
        "allowed_origins": app.allowed_origins,
        "allowed_models": app.allowed_models,
        "storage_mode": app.storage_mode,
        "conversation_ttl_days": app.conversation_ttl_days,
        "security_event_ttl_days": app.security_event_ttl_days,
        "audit_ttl_days": app.audit_ttl_days,
        "residency": app.residency,
        "data_protection": stored_profile(app.data_protection),
        "voice_engine": (app.defaults or {}).get("voice_engine", "browser"),
        "subject_monthly_usd": (app.defaults or {}).get("subject_monthly_usd"),
        "subject_daily_usd": (app.defaults or {}).get("subject_daily_usd"),
        "locale": (app.defaults or {}).get("locale", "en"),
        "timezone": (app.defaults or {}).get("timezone", "UTC"),
        "messages": (app.defaults or {}).get("messages") or {},
        "eval_monthly_usd": (app.defaults or {}).get("eval_monthly_usd"),
        "eval_judge_model": (app.defaults or {}).get("eval_judge_model"),
        "eval_on_save": (app.defaults or {}).get("eval_on_save", True),
        "hasEvalCredential": bool((app.defaults or {}).get("eval_credential")),
        "tracing_content": (app.defaults or {}).get("tracing_content", "masked"),
        "markup": (app.defaults or {}).get("markup"),
        "stt_filter": (app.defaults or {}).get("stt_filter", True),
        "speech_redaction": (app.defaults or {}).get("speech_redaction", True),
        "max_output_tokens": (app.defaults or {}).get("max_output_tokens"),
        "maxOutputTokensDefault": svc.settings.max_output_tokens,
        "wait_phrases": (app.defaults or {}).get("wait_phrases"),
        "waitPhrasesDefault": _wait_phrases_default(svc.settings),
        "memory_mode": (app.defaults or {}).get("memory_mode", "on"),
        "memory_ttl_days": (app.defaults or {}).get("memory_ttl_days"),
        "unanswered_questions": (app.defaults or {}).get("unanswered_questions", False),
        "improvements": (app.defaults or {}).get("improvements", False),
        "promote_min_pass_rate": (app.defaults or {}).get("promote_min_pass_rate"),
        "redteam_gate": (app.defaults or {}).get("redteam_gate", "off"),
        "redteam_min_score": (app.defaults or {}).get("redteam_min_score", 80),
        "redteam_on_save": (app.defaults or {}).get("redteam_on_save", True),
        "cost_alert_thresholds": (app.defaults or {}).get("cost_alert_thresholds") or [75, 90, 100],
        "cost_alert_webhook": (app.defaults or {}).get("cost_alert_webhook"),
        "hasCostAlertSecret": bool((app.defaults or {}).get("cost_alert_secret")),
        "messageDefaults": {
            k: v for k, v in pack(locale_of(app))["messages"].items() if k.startswith("limit.")
        },
    }


def _wait_phrases_default(settings: Any) -> dict[str, Any]:
    """What an application inherits of the wait phrases.

    The deployment's settings, and the phrases of every language Evokai ships (or the
    deployment's own for that language).

    Returns:
        ``enabled``, the delays and ``phrases`` by language.
    """
    own = deployment_wait_phrases(settings)
    phrases = {lang: built_in_phrases(lang) for lang in sorted(known_locales())}
    return {**own, "phrases": {**phrases, **own["phrases"]}}


@router.patch("/application")
async def patch_application(
    body: AppPatch, svc: Svc, a: Admin, request: Request
) -> dict[str, bool]:
    """Change caps, origins, models, storage mode or the default voice engine (owner).

    Returns:
        ok.

    Raises:
        NotFound: The application is gone.
    """
    before = await get_application(svc, a)
    current = await svc.store.applications.get(a.application_id)
    if current is None:
        raise NotFound()
    fields = application_fields(svc, current, body)
    if body.eval_credential:
        # It goes to the servers of today, never to one somebody adds later.
        servers = await svc.store.mcp_servers.all(a.application_id)
        fields["defaults"][EVAL_ORIGINS] = forwarded_origins(servers)
    if fields:
        await check_application_change(svc, current, fields)
        await svc.store.applications.update(a.application_id, by=audit.actor_of(a)[0], **fields)
        svc.agents.invalidate(a.application_id, "")
    after = await get_application(svc, a)
    changed = [k for k in after if before.get(k) != after.get(k)]
    if "name" in changed:
        await audit.record(
            request,
            a,
            "application.rename",
            target=after["slug"],
            before={"name": before["name"]},
            after={"name": after["name"]},
        )
    await audit.record(
        request,
        a,
        "application.update",
        target=", ".join(changed),
        before={k: before.get(k) for k in changed},
        after={k: after.get(k) for k in changed},
    )
    return {"ok": True}


def application_fields(svc: Services, current: Any, body: AppPatch) -> dict[str, Any]:
    """The columns a change of an application's settings writes, checked.

    Args:
        svc: The services.
        current: The application as it is.
        body: The settings that change.

    Returns:
        Column to value (``defaults`` whole).

    Raises:
        BadRequest: A value that cannot be set, a system application kept longer than 30 days
            (400 ``system_ttl``), or its audit log kept less (400 ``system_audit_ttl``).
        AppError: A judge model outside the application's data protection (400 ``residency``).
    """
    fields = body.model_dump(exclude_unset=True)
    _check_caps(body, fields, current)
    if "name" in fields:
        if body.name is None:
            raise BadRequest("An application has a name.", code="invalid_name")
        fields["name"] = check_name("application", body.name)
    if "description" in fields:
        fields["description"] = clean_description(body.description)
    ttl = fields.get("conversation_ttl_days", -1)
    if current.system and "conversation_ttl_days" in fields and not (ttl and ttl <= MAX_TTL_DAYS):
        raise BadRequest(
            f"A system application keeps conversations {MAX_TTL_DAYS} days at most.",
            code="system_ttl",
        )
    audit_ttl = fields.get("audit_ttl_days")
    if current.system and audit_ttl is not None and audit_ttl < MAX_TTL_DAYS:
        # Inspections of the assistant's conversations live in the audit log: they must outlive
        # the conversations, so their authors can see them.
        raise BadRequest(
            f"A system application keeps its audit log {MAX_TTL_DAYS} days at least.",
            code="system_audit_ttl",
        )
    if "markup" in fields:
        fields["markup"] = body.markup.model_dump(exclude_none=True) if body.markup else None
    if "wait_phrases" in fields:
        fields["wait_phrases"] = body.wait_phrases.stored() if body.wait_phrases else None
    if "residency" in fields:
        fields["residency"] = body.residency.stored() if body.residency else None
    if "data_protection" in fields:
        fields["data_protection"] = body.data_protection.stored() if body.data_protection else None
    if "eval_credential" in fields:
        # Kept encrypted like a forwarded credential; an empty value clears it.
        fields["eval_credential"] = (
            svc.keyring.encrypt(fields["eval_credential"]) if fields["eval_credential"] else None
        )
    if "cost_alert_secret" in fields:
        fields["cost_alert_secret"] = (
            svc.keyring.encrypt(fields["cost_alert_secret"])
            if fields["cost_alert_secret"]
            else None
        )
    if fields.get("cost_alert_webhook"):
        from evokai.costs.alerts import check_webhook

        check_webhook(fields["cost_alert_webhook"], svc.settings.alert_webhook_allow)
    elif "cost_alert_webhook" in fields:
        fields["cost_alert_webhook"] = None
    if fields.get("cost_alert_thresholds") is not None:
        fields["cost_alert_thresholds"] = sorted(set(fields["cost_alert_thresholds"]))
    in_defaults = DEFAULT_KEYS & set(fields)
    if in_defaults:
        defaults = dict(current.defaults or {})
        for key in in_defaults:
            value = fields.pop(key)
            if value is None:
                defaults.pop(key, None)
            else:
                defaults[key] = value
        if "eval_credential" in in_defaults:
            defaults.pop(EVAL_ORIGINS, None)
        fields["defaults"] = defaults
    if body.eval_judge_model:
        changed = {c.key: getattr(current, c.key) for c in m.Application.__table__.columns}
        if not svc.engine._allowed(
            cast(Any, SimpleNamespace(**{**changed, **fields})), body.eval_judge_model
        ):
            raise AppError(
                "The judge model is outside the application's models or data protection: "
                f"{body.eval_judge_model}.",
                code="residency",
                status=400,
            )
    return fields


def _owner_for_admin_keys(a: AppPrincipal, kind: str) -> None:
    """Refuse an admin key's change to a role below owner.

    Admin keys act as the application's owner: only an owner creates, rotates, changes or revokes
    them. Server keys stay an operator's.

    Raises:
        Forbidden: A role below owner on an admin key.
    """
    if kind == "adm" and not roles.at_least(a.role, "owner"):
        raise Forbidden("Admin keys need the owner role.", code="role")


class KeyRequest(BaseModel):
    """A new key."""

    kind: Literal["srv", "adm"] = "srv"
    label: str = Field(default="", max_length=120)
    """The key's name, as people read it (where it is deployed, who holds it)."""
    description: str = Field(default="", max_length=MAX_DESCRIPTION + 200)


@router.post("/keys")
async def create_key(body: KeyRequest, svc: Svc, a: Admin, request: Request) -> dict[str, str]:
    """Create a key (rotation: create the new one, deploy it, revoke the old one).

    Returns:
        The key, shown only now, and its id.
    """
    _owner_for_admin_keys(a, body.kind)
    key = generate_key(body.kind)
    description = clean_description(body.description)
    key_id = await svc.store.applications.add_key(
        a.application_id,
        key.kind,
        key.prefix,
        key.secret_hash,
        body.label,
        description=description,
        author=made_keys.author_of(a),
    )
    await audit.record(
        request,
        a,
        "key.create",
        target=key.prefix,
        after={"kind": key.kind, "label": body.label, "description": description},
    )
    return {"id": key_id, "key": key.value}


@router.get("/keys")
async def list_keys(svc: Svc, a: Admin) -> dict[str, Any]:
    """The application's keys (never their secrets).

    Returns:
        items.
    """
    rows = await svc.store.applications.keys(a.application_id)
    return {
        "items": [
            {
                "id": k.id,
                "kind": k.kind,
                "prefix": k.prefix,
                "label": k.label,
                "description": k.description or "",
                "createdAt": k.created_at.isoformat(),
                "lastUsedAt": k.last_used_at.isoformat() if k.last_used_at else None,
                "revoked": k.revoked_at is not None,
                "current": k.id == a.key_id,
            }
            for k in rows
        ]
    }


@router.post("/keys/{key_id}/rotate")
async def rotate_key(key_id: str, svc: Svc, a: Admin, request: Request) -> dict[str, str]:
    """Create the successor of a key (same kind and label).

    The old key stays valid until it is revoked, so the new one can be deployed first.

    Returns:
        The new key, shown only now, its id, and the id of the key it replaces.

    Raises:
        NotFound: Unknown or revoked key.
    """
    old = next(
        (
            k
            for k in await svc.store.applications.keys(a.application_id)
            if k.id == key_id and k.revoked_at is None
        ),
        None,
    )
    if old is None:
        raise NotFound()
    _owner_for_admin_keys(a, old.kind)
    key = generate_key(old.kind)
    new_id = await svc.store.applications.add_key(
        a.application_id,
        key.kind,
        key.prefix,
        key.secret_hash,
        old.label,
        description=old.description or "",
        author=made_keys.author_of(a),
    )
    await audit.record(request, a, "key.rotate", target=key.prefix, before={"replaces": old.prefix})
    return {"id": new_id, "key": key.value, "replaces": old.id}


@router.patch("/keys/{key_id}")
async def patch_key(
    key_id: str, body: ResourcePatch, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Rename a key (its label) or describe it; its secret and prefix stay.

    Returns:
        id, name (the label), description.

    Raises:
        NotFound: Unknown key, or one of another application.
    """
    row = await svc.store.applications.key(key_id)
    if row is None or row.application_id != a.application_id:
        raise NotFound()
    _owner_for_admin_keys(a, row.kind)
    key = row

    async def rename(new: str) -> renames.Renamed:
        label = check_name("key", new)
        await svc.store.applications.update_key(key.id, label=label, email=key.email)
        return renames.Renamed("key", key.id, key.label, label)

    async def describe(text: str) -> None:
        await svc.store.applications.describe_key(key.id, text)

    return await apply(
        request,
        a,
        "key",
        body,
        ident=key.id,
        name=key.label,
        description=key.description or "",
        rename=rename,
        describe=describe,
        target=lambda _n: key.prefix,
    )


@router.delete("/keys/{key_id}")
async def revoke_key(key_id: str, svc: Svc, a: Admin, request: Request) -> dict[str, bool]:
    """Revoke a key.

    Returns:
        ok.

    Raises:
        BadRequest: Revoking the key making this request.
        NotFound: Unknown or already revoked.
    """
    if key_id == a.key_id:
        raise BadRequest("You cannot revoke the key you are using.", code="self_revoke")
    known = await svc.store.applications.key(key_id)
    if known is not None and known.application_id == a.application_id:
        _owner_for_admin_keys(a, known.kind)
    if not await svc.store.applications.revoke_key(a.application_id, key_id):
        raise NotFound()
    await svc.auth.forget_cached_keys()
    if known is not None and known.kind == "adm":
        # What its console logins began goes with it: the assistant's conversations and turns.
        await provisioning.end_login(svc, login_subject("adm", None, key_id, a.application_id))
    row = await svc.store.applications.key(key_id)
    await audit.record(request, a, "key.revoke", target=row.prefix if row else key_id)
    return {"ok": True}


@router.get("/agents")
async def list_agents(svc: Svc, a: Admin) -> dict[str, Any]:
    """Active agents with their definitions.

    Returns:
        items, each with its ``template_syntax`` (``legacy`` for a version saved before
        Handlebars), its stable ``id``, its ``description`` and who saved the active version
        (``createdBy``: ``config`` for the config file).
    """
    rows = await svc.store.agents.active_all(a.application_id)
    return {
        "items": [
            {
                "template_syntax": "legacy",
                **r.definition,
                "version": r.version,
                "id": r.agent_id,
                "description": r.description or "",
                "createdBy": r.created_by,
            }
            for r in rows
        ]
    }


@router.get(
    "/agents/{name}/types",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/plain": {}}, "description": "A TypeScript .d.ts"}},
)
async def agent_types(
    name: str,
    svc: Svc,
    a: Admin,
    credential: Annotated[str | None, Header(alias="X-Evokai-Credential", max_length=8192)] = None,
) -> PlainTextResponse:
    """TypeScript declarations of the agent's tools: arguments and results, from their schemas.

    The MCP tools the application is granted, the agent's custom client tools and its
    ``output_schema`` (``evokai.tools.typescript``). A ``forward_user`` server lists its tools
    only with a person's credential: send one (a test user's) as ``X-Evokai-Credential``, as a
    session token would forward it; without it the server is named as not listed. The credential
    is used for this listing only, never kept.

    Returns:
        The ``.d.ts`` text.

    Raises:
        NotFound: Unknown application or agent.
    """
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    agent = await svc.agents.active(a.application_id, await _agent(svc, a.application_id, name))
    grants = await grants_of(svc.store, app)
    box = await svc.mcp.toolbox(a.application_id, agent, credential or None, grants, app=app)
    text = await asyncio.to_thread(
        declarations,
        agent.name,
        agent.version,
        [
            ToolTypes(t.name, t.description, t.input_schema, t.output_schema, t.mutating)
            for t in box.tools
        ],
        [ToolTypes(t.name, t.description, t.parameters) for t in agent.client_tools.custom],
        agent.output_schema,
        [*box.unavailable, *(f"{t} (waits for approval)" for t in box.held)],
    )
    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")


def _check_builtin_tools(app: Any, body: AgentDef) -> None:
    """Built-in tools that keep data at the provider need the data protection's consent.

    Raises:
        AppError: 400 ``provider_storage``.
    """
    from evokai.engine.builtin_tools import STORING, storage_allowed

    keeping = [t.kind for t in body.builtin_tools if t.kind in STORING]
    if keeping and not storage_allowed(protection(app)):
        raise AppError(
            f"{', '.join(keeping)} would keep data at the model's provider: the application's "
            "data protection does not allow it (provider_tool_storage).",
            code="provider_storage",
            status=400,
        )


@router.put("/agents/{name}")
async def put_agent(
    name: str,
    body: AgentDef,
    svc: Svc,
    a: Admin,
    request: Request,
    environment: Environment = "production",
) -> dict[str, Any]:
    """Create or update an agent; a changed definition becomes a new active version.

    With ``environment=test`` the version goes to test only (``docs/environments.md``): what
    people get stays as it is, the description included.

    Returns:
        version and whether it is new.

    Raises:
        BadRequest: Name mismatch; what else a save refuses is on ``save_agent``.
        Conflict: To test, an agent that is not in production yet (409 ``unknown_agent``).
    """
    name = await _agent(svc, a.application_id, name)
    if body.name != name:
        raise BadRequest(
            "The name in the path and in the body must be the same (PATCH renames an agent)."
        )
    if environment == TEST:
        if await svc.store.agents.active(a.application_id, name) is None:
            raise Conflict("Save the agent once before trying a change.", code="unknown_agent")
        out = await save_agent(name, body, svc, a, request, aside=True)
        await svc.store.agents.set_test(a.application_id, name, out["version"], a.actor or a.key_id)
        svc.agents.invalidate(a.application_id, name)
        return {**out, "environment": TEST}
    return await save_agent(name, body, svc, a, request, await _sent_description(request))


def _check_reach(applies: AgentDef, body: AgentDef) -> None:
    """Refuse a page pattern nothing can run, and a capability that sends a credential elsewhere.

    Raises:
        BadRequest: With what to change.
    """
    try:
        linear.compiled(applies.client_tools.navigate.path_pattern)
        for capability, use in body.capabilities.items():
            check_settings(capability, use.config)
    except linear.PatternError as e:
        raise BadRequest(f"client_tools.navigate.path_pattern: {e}", code="bad_pattern") from e
    except CapabilityError as e:
        raise BadRequest(str(e), code="capability_settings") from e


async def save_agent(
    name: str,
    body: AgentDef,
    svc: Services,
    a: AppPrincipal,
    request: Request,
    description: str | None = None,
    *,
    aside: bool = False,
    compared: bool = False,
    audited: bool = True,
) -> dict[str, Any]:
    """Save an agent's definition as its active version: every check, the gate, evals and audit.

    The one way a definition gets into use, whoever wrote it (the editor, a proposal applied, a
    version promoted from test).

    Args:
        name: The agent's name.
        body: The definition.
        svc: Services.
        a: Who saves it.
        request: For the audit log.
        description: The agent's new description, if any.
        aside: Keep the version aside to be tried, after the same checks: nobody gets it by
            default, and it still has to pass the gate to be published.
        compared: The agent's test cases already ran on it against the version in use.
        audited: Write it down in the audit log (False: the caller does, as its own action).

    Returns:
        version, created, published, and publishState, evalRunId, redteamRunId when there are.

    Raises:
        BadRequest: A model outside the deployment's allow-list, or a prompt module that does not
            exist or whose parameters do not fit (``unknown_module``, ``module_params``).
        NotGrantedInAgent: The definition references a model, MCP server, skill, client tool or
            channel the application is not granted (400 ``not_granted``, with ``problems``).
        InheritedNotAllowed: It would follow a model the application may not use (400
            ``inherited_not_allowed``, with ``problems``).
        NotFound: The application is gone.
        AppError: A model outside the application's data residency (400 ``residency``).
        Forbidden: Somebody who is not the application's owner, or the assistant, changing the
            agent's security policy, or a rule that refuses a call or sends it to a manager.
        Conflict: The red team gate blocked this version (409 ``redteam_blocked``).
    """
    # What is saved now is Handlebars; a body that is exactly a stored legacy version is a restore.
    body = await syntax_to_save(svc.store, a.application_id, body)
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    if app.system and (x := body.capabilities.get("approval_reviewer")) and x.enabled:
        # It acts with the rights of whoever reads the card: a person answers, always.
        raise BadRequest(
            "A model approves no call of the console's assistant.", code="capability_settings"
        )
    grants = await grants_of(svc.store, app)
    # What it follows is checked as it applies; its own unused values are not.
    applies = resolve_agent(body, of_application(app))
    inherited = (applies.model, applies.fallbacks) != (body.model, body.fallbacks)
    if inherited and (wrong := model_problems(svc, app, grants, applies)):
        raise InheritedNotAllowed([f"{name}: {p}" for p in wrong])
    named = (*(() if inherited else (body.model, *body.fallbacks)), *body.models)
    if body.follow_ups.model:
        named = (*named, body.follow_ups.model)
    for model in named:
        if not svc.catalog.allowed(model):
            raise BadRequest(f"Model not allowed: {model}", code="model")
    alone = resolve_agent(body, EMPTY, system_level=EMPTY)
    if inherited:
        alone = alone.model_copy(update={"model": applies.model, "fallbacks": applies.fallbacks})
    problems = grants.problems(alone, explicit_client_tools(body))
    if problems:
        raise NotGrantedInAgent(problems)
    _check_builtin_tools(app, body)
    _check_reach(applies, body)
    outside = [
        x
        for x in dict.fromkeys(named)
        if not residency_allows(protection(app), x, svc.settings.aws_region)
    ]
    if outside:
        raise AppError(
            "Outside the application's data residency: " + ", ".join(outside) + ".",
            code="residency",
            status=400,
        )
    current = await svc.store.agents.active(a.application_id, name)
    before = current.definition if current else None
    latest = before
    if not owned.owner(a):
        # Deleting and saving again must not drop a policy: the last version counts.
        latest = await owned.last_definition(svc, a.application_id, name)
    if not owned.owner(a) and (latest or {}).get("security") != body.security:
        # The console assistant never changes a security policy, whoever it acts for.
        raise Forbidden("Changing an agent's security policy needs the owner role.", code="role")
    owned.rules_stay(a, latest, body.ask_rules)
    stored = await svc.store.agents.version(a.application_id, name, body.with_version().version)
    check_agent_templates(body, before, stored=stored is not None)
    await _check_ask_rules(svc, a, body)
    await check_agent_modules(svc.store, a.application_id, body)
    agent = body.with_version()
    if aside:
        created = await svc.store.agents.put(
            a.application_id,
            name,
            agent.version,
            agent.content(),
            created_by=a.key_id,
            activate=False,
            state="draft",
        )
        if created:
            await audit.record(
                request, a, "agent.draft", target=name, before=before, after=agent.content()
            )
        return {"version": agent.version, "created": created, "published": False}
    gate, _minimum = gate_of(app)
    existing = await svc.store.agents.version(a.application_id, name, agent.version)
    # Kept aside to be tried: it was never in use, and never passed the gate.
    tried = existing is not None and existing.publish_state == "draft"
    if gate == "enforce" and existing is not None and existing.publish_state and not tried:
        if existing.publish_state == "pending":
            return {
                "version": agent.version,
                "created": False,
                "published": False,
                "publishState": "pending",
            }
        raise Conflict(
            "This version's red team score is below the application's gate: an owner can "
            "publish it anyway from its versions.",
            code="redteam_blocked",
        )
    # With the gate enforced a new version waits for its red team run before it is published.
    hold = gate == "enforce" and (existing is None or tried)
    created = await svc.store.agents.put(
        a.application_id,
        name,
        agent.version,
        agent.content(),
        created_by=a.key_id,
        activate=not hold,
    )
    created = created or tried
    svc.agents.invalidate(a.application_id, name)
    if description is not None:
        await _describe_agent(svc, a, request, name, description)
    run = redteam = None
    if created:
        if audited:
            await audit.record(
                request, a, "agent.put", target=name, before=before, after=agent.content()
            )
        previous = current.version if current else None
        if not compared:
            run = await svc.evals.on_save(app, name, agent.version, previous, a.key_id)
        redteam = await svc.redteam.on_save(
            app, name, agent.version, previous, a.key_id, gated=hold
        )
    out: dict[str, Any] = {"version": agent.version, "created": created, "published": not hold}
    if hold:
        out["publishState"] = "pending"
    if run is not None:
        out["evalRunId"] = run.id
    if redteam is not None:
        out["redteamRunId"] = redteam.id
    return out


async def _check_ask_rules(svc: Services, a: AppPrincipal, body: AgentDef) -> None:
    """An agent's ask rules only add confirmations (``evokai.guard.ask.check_rules``).

    Raises:
        BadRequest: A ``default`` rule names a tool that changes data, or has no ``ask`` above it
            in the agent's own list (it could only lift another level's): 400 ``ask_rules``.
    """
    from evokai.api.ask_routes import known_tools
    from evokai.guard.ask import check_rules

    if not body.ask_rules:
        return
    tools = await known_tools(svc, a.application_id)
    problems = check_rules(body.ask_rules, {t["name"] for t in tools if t["mutating"]})
    if problems:
        raise BadRequest("; ".join(problems), code="ask_rules")


class NotGrantedInAgent(AppError):
    """An agent definition references something the application is not granted."""

    def __init__(self, problems: list[str]) -> None:
        """Create the error.

        Args:
            problems: One line per item that is not granted.
        """
        super().__init__(
            "The agent uses what this application is not granted: " + "; ".join(problems) + ".",
            code="not_granted",
            status=400,
        )
        self.extra = {"problems": problems}


@router.delete("/agents/{name}")
async def delete_agent(name: str, svc: Svc, a: Admin, request: Request) -> dict[str, bool]:
    """Retire an agent (pinned conversations keep their version).

    Returns:
        ok.

    Raises:
        NotFound: No such active agent.
    """
    name = await _agent(svc, a.application_id, name)
    current = await svc.store.agents.active(a.application_id, name)
    if not await svc.store.agents.deactivate(a.application_id, name):
        raise NotFound()
    svc.agents.invalidate(a.application_id, name)
    await audit.record(
        request, a, "agent.delete", target=name, before=current.definition if current else None
    )
    return {"ok": True}


async def _agent(svc: Services, application_id: str, ref: str) -> str:
    """An agent's name for a path that takes its name or its stable id.

    Returns:
        The name (the reference as it came when no agent has it as id).
    """
    if ref and not await svc.store.agents.active(application_id, ref):
        return await svc.store.agents.name_of(application_id, ref) or ref
    return ref


async def _sent_description(request: Request) -> str | None:
    """The ``description`` a saved agent's body carries besides its definition, if any.

    It is kept with the agent, not in the definition: changing it makes no new version.

    Returns:
        The text, or None when the body has none.

    Raises:
        BadRequest: Not a text.
    """
    try:
        raw = await request.json()
    except ValueError:
        return None
    if not isinstance(raw, dict) or "description" not in raw:
        return None
    if not isinstance(raw["description"], str):
        raise BadRequest("description is a text.", code="description")
    return raw["description"]


async def _describe_agent(
    svc: Services, a: AppPrincipal, request: Request, name: str, description: str
) -> None:
    """Store an agent's description, with an audit entry when it changed."""
    text = clean_description(description)
    versions = await svc.store.agents.versions(a.application_id, name)
    before = (versions[0].description if versions else "") or ""
    if versions and text != before:
        await svc.store.agents.set_description(a.application_id, name, text)
        await audit.record(
            request,
            a,
            "agent.describe",
            target=name,
            before={"description": before},
            after={"description": text},
        )


@router.patch("/agents/{ref}")
async def patch_agent(
    ref: str, body: ResourcePatch, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Rename an agent or change its description; ``ref`` is its name or its stable id.

    A rename keeps the agent's id and versions: every version moves to the new name, the active
    one gets a new version that differs only by its name (published at once), and what names
    the agent in live configuration follows (other agents' handoffs and subagents, workflows,
    channels, open conversations, eval cases and runs, memories). Usage, traces, the audit log and
    closed conversations keep the old name. Callers that pass the old name (a session token's
    ``agent``, the OpenAI-compatible ``model``, ``/v1/agents/{name}/run``) must switch to the new
    name or to the id. A description is kept with the agent, not its definition: it makes no new
    version.

    Returns:
        id, name, description, before (the old name, when renamed) and references.

    Another name for an agent with a security policy of its own is for owners (403 ``role``).

    Raises:
        NotFound: Unknown agent (``unknown_agent``).
    """
    name = await svc.store.agents.name_of(a.application_id, ref)
    if name is None:
        raise NotFound("Unknown agent.", code="unknown_agent")
    latest = (await svc.store.agents.versions(a.application_id, name))[0]
    agent_id = latest.agent_id

    async def rename(new: str) -> renames.Renamed:
        if not owned.owner(a) and latest.definition.get("security"):
            # Somebody else could then make an agent without it, with the name people know.
            raise Forbidden(
                "This agent has a security policy of its own: an owner renames it.", code="role"
            )
        return await renames.rename_agent(svc, a.application_id, name, new, audit.actor_of(a)[0])

    async def describe(text: str) -> None:
        now = await svc.store.agents.name_of(a.application_id, agent_id) or name
        await svc.store.agents.set_description(a.application_id, now, text)

    return await apply(
        request,
        a,
        "agent",
        body,
        ident=agent_id,
        name=name,
        description=latest.description or "",
        rename=rename,
        describe=describe,
    )


class McpServerBody(BaseModel):
    """An MCP server: a URL, or a ready connector served by Evokai (``connector``, ``config``)."""

    url: str | None = Field(default=None, pattern=r"^https?://")
    auth: Literal["forward_user", "secret", "none"] = "forward_user"
    secret: str | None = None
    timeout_seconds: float = Field(default=60, gt=0, le=300)
    tool_prefix: str = Field(default="", max_length=40)
    connector: str | None = Field(default=None, max_length=40)
    """``sql``, ``openapi``, ``google_drive``, ``microsoft_files`` or ``imap`` (docs/connectors)."""
    config: dict[str, Any] | None = None
    """The connector's configuration: environment variable names for secrets, never secrets."""
    worker: bool = False
    """An Evokai capability worker (``workers/capability``, ``auth: secret``): its calls carry the
    conversation, the person and the agent, and it may call models through Evokai."""
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION + 200)
    """What the server is for, plain text; left out, the stored one stays."""


def _origin(url: str | None) -> tuple[str, str, int | None]:
    """The scheme, host and port of an address (the default port when it names none).

    Returns:
        The three, lower-cased; empty for no address.
    """
    parts = urlsplit(url or "")
    scheme = parts.scheme.lower()
    try:
        port = parts.port
    except ValueError:
        port = None
    return scheme, (parts.hostname or "").lower(), port or {"http": 80, "https": 443}.get(scheme)


@router.get("/mcp-servers")
async def list_mcp(svc: Svc, a: Admin) -> dict[str, Any]:
    """MCP servers (secrets never leave the service).

    Returns:
        items; ``folders`` are what a mailbox connector lets a workflow watch, else null;
        ``toolsWaiting`` counts the tools with a version that waits for approval.
        ``toolChanges`` is the mode of the control ``tools.changes`` for the application.
    """
    rows = await svc.store.mcp_servers.all(a.application_id)
    waiting = await svc.store.mcp_tools.waiting(a.application_id)
    policy = svc.guard.policy(await svc.store.applications.get(a.application_id))
    return {
        "toolChanges": policy.mode(tool_changes.CONTROL),
        "items": [
            {
                "id": r.id,
                "name": r.name,
                "description": r.description or "",
                "url": r.url,
                "auth": r.auth,
                "hasSecret": bool(r.secret_encrypted),
                "timeout_seconds": r.timeout_seconds,
                "tool_prefix": r.tool_prefix,
                "status": r.status,
                "latencyMs": r.latency_ms,
                "checkedAt": r.checked_at.isoformat() if r.checked_at else None,
                "lastError": r.last_error,
                "tools": r.tools,
                "toolsWaiting": waiting.get(r.id, 0),
                "connector": r.connector,
                "config": r.config,
                "folders": mailbox_folders(r.connector, r.config),
                "worker": bool(r.worker),
            }
            for r in rows
        ],
    }


def _mcp_shown(row: m.McpServerRecord) -> dict[str, Any]:
    """An MCP server as the audit log keeps it.

    Never a secret; a connector's configuration in full (names of environment variables, never
    their values).

    Returns:
        The fields.
    """
    if row.connector:
        return {"connector": row.connector, "config": row.config or {}}
    return {"url": row.url, "auth": row.auth, "hasSecret": bool(row.secret_encrypted)}


async def _keep_credential_home(svc: Services, a: AppPrincipal, url: str | None) -> None:
    """A server added or moved by an operator does not get the owner's test credential.

    A credential kept before its addresses were gets those of the servers there are now.
    """
    app = await svc.store.applications.get(a.application_id)
    defaults = dict((app.defaults if app is not None else None) or {})
    if not defaults.get("eval_credential"):
        return
    home = defaults.get(EVAL_ORIGINS)
    if home is None:
        home = forwarded_origins(list(await svc.store.mcp_servers.all(a.application_id)))
    if a.role == "owner" and not a.via:
        home = sorted({*home, origin(url)})
    if home != defaults.get(EVAL_ORIGINS):
        await svc.store.applications.update(
            a.application_id, by=audit.actor_of(a)[0], defaults={**defaults, EVAL_ORIGINS: home}
        )


@router.put("/mcp-servers/{name}")
async def put_mcp(
    name: str, body: McpServerBody, svc: Svc, a: Admin, request: Request
) -> dict[str, bool]:
    """Register or replace an MCP server.

    Returns:
        ok.

    Raises:
        BadRequest: auth=secret without a secret (a server that has one keeps it when the body
            leaves it out), neither or both of url and connector, an address the outbound policy
            refuses (``outbound_address``), or an invalid connector configuration (a secret in
            clear, an environment variable a connector may not read, ``spec_file``).
        Forbidden: A server that would receive each person's own credential at an address none
            had, by somebody who does not own the application (``role``).
    """
    name = await by_id(svc, m.McpServerRecord, a.application_id, name)
    if (body.url is None) == (body.connector is None):
        raise BadRequest("Give a url or a connector.", code="mcp_target")
    if body.url is not None:
        await outbound.check(body.url, "The MCP server's url")
    described = (
        {"description": clean_description(body.description)} if body.description is not None else {}
    )
    if body.worker and (body.connector or body.auth != "secret"):
        raise BadRequest("A capability worker is a url with auth=secret.", code="worker")
    existing = next(
        (x for x in await svc.store.mcp_servers.all(a.application_id) if x.name == name), None
    )
    await owned.same_tools(
        svc,
        a,
        name,
        url=body.url,
        connector=body.connector,
        config=body.config,
        prefix=body.tool_prefix,
    )
    if existing is not None and (existing.tool_prefix or "") != body.tool_prefix:
        owner_of = await svc.store.applications.get(a.application_id)
        if owner_of is not None:
            await owned.remember_place(svc, owner_of, existing, audit.actor_of(a)[0])
    if body.connector:
        validate_connector(body.connector, body.config)
        # Through the API a connector names only the variables the operator listed, and never
        # reads a file: the operator's config file is where a document path may come from.
        app = await svc.store.applications.get(a.application_id)
        check_env_names(
            body.config,
            svc.settings.connector_secret_envs,
            listed_only=True,
            application=app.slug if app else "",
        )
        if (body.config or {}).get("spec_file"):
            raise BadRequest(
                "spec_file is only for the operator's config file: give spec_url or spec.",
                code="connector",
            )
        await svc.store.mcp_servers.put(
            a.application_id,
            name,
            url=f"{CONNECTOR_URL}{body.connector}",
            auth="none",
            secret_encrypted=None,
            timeout_seconds=body.timeout_seconds,
            tool_prefix=body.tool_prefix,
            connector=body.connector,
            config=body.config or {},
            worker=False,
            **described,
        )
        svc.mcp.forget(a.application_id)
        await audit.record(
            request,
            a,
            "mcp_server.put",
            target=name,
            before=_mcp_shown(existing) if existing else None,
            after={
                "connector": body.connector,
                "config": body.config or {},
                "timeout_seconds": body.timeout_seconds,
                "tool_prefix": body.tool_prefix,
            },
        )
        return {"ok": True}
    kept = existing.secret_encrypted if existing and existing.auth == "secret" else None
    if (
        kept
        and existing is not None
        and body.auth == "secret"
        and not body.secret
        and _origin(existing.url) != _origin(body.url)
    ):
        # The stored secret is sent as a bearer token: it never follows the server to another
        # scheme, host or port without being given again.
        raise BadRequest("A new address needs the secret again.", code="secret_new_address")
    if body.auth == "secret" and not body.secret and not kept:
        raise BadRequest("auth=secret needs a secret.", code="secret")
    if body.auth != "secret":
        encrypted = None
    elif body.secret:
        encrypted = svc.keyring.encrypt(body.secret)
    else:
        encrypted = kept
    if body.auth == "forward_user":
        known = forwarded_origins(list(await svc.store.mcp_servers.all(a.application_id)))
        if not owned.owner(a) and origin(body.url) not in known:
            raise Forbidden(
                "This server receives each person's own credential: only an owner gives it a new "
                "address. Without one, choose no credential or a secret.",
                code="role",
            )
        await _keep_credential_home(svc, a, body.url)
    await svc.store.mcp_servers.put(
        a.application_id,
        name,
        url=body.url,
        auth=body.auth,
        secret_encrypted=encrypted,
        timeout_seconds=body.timeout_seconds,
        tool_prefix=body.tool_prefix,
        connector=None,
        config=None,
        worker=body.worker,
        **described,
    )
    svc.mcp.forget(a.application_id)
    shown = {
        "url": body.url,
        "auth": body.auth,
        "timeout_seconds": body.timeout_seconds,
        "worker": body.worker,
    }
    await audit.record(
        request,
        a,
        "mcp_server.put",
        target=name,
        before=_mcp_shown(existing) if existing else None,
        after={**shown, "tool_prefix": body.tool_prefix, "hasSecret": bool(encrypted)},
    )
    return {"ok": True}


@router.get("/connectors")
async def connectors(_a: Admin) -> dict[str, Any]:
    """The ready connectors an application can enable, with their configuration schemas.

    Returns:
        items: kind, title, schema.
    """
    return {"items": describe_connectors()}


@router.delete("/mcp-servers/{name}")
async def delete_mcp(name: str, svc: Svc, a: Admin, request: Request) -> dict[str, bool]:
    """Remove an MCP server.

    Returns:
        ok.

    Raises:
        NotFound: Unknown server.
    """
    name = await by_id(svc, m.McpServerRecord, a.application_id, name)
    rows = await svc.store.mcp_servers.all(a.application_id)
    app = await svc.store.applications.get(a.application_id)
    if app is not None and (row := next((x for x in rows if x.name == name), None)) is not None:
        await owned.remember_place(svc, app, row, audit.actor_of(a)[0])
    if not await svc.store.mcp_servers.delete(a.application_id, name):
        raise NotFound()
    svc.mcp.forget(a.application_id)
    await audit.record(request, a, "mcp_server.delete", target=name)
    return {"ok": True}


@router.patch("/mcp-servers/{ref}")
async def patch_mcp(
    ref: str, body: ResourcePatch, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Rename an MCP server or change its description; ``ref`` is its name or its id.

    Agents and workflows that use it get a new version with the new name, and its grants (the
    server's and its tools') follow. Its tools keep their names.

    Returns:
        id, name, description, before (the old name, when renamed) and references.

    Raises:
        NotFound: Unknown server.
    """
    row = next(
        (x for x in await svc.store.mcp_servers.all(a.application_id) if ref in (x.name, x.id)),
        None,
    )
    if row is None:
        raise NotFound("Unknown MCP server.", code="unknown_mcp_server")
    server = row

    async def rename(new: str) -> renames.Renamed:
        by = audit.actor_of(a)[0]
        return await renames.rename_mcp_server(svc, a.application_id, server.id, new, by)

    async def describe(text: str) -> None:
        await svc.store.mcp_servers.describe(server.id, text)

    return await apply(
        request,
        a,
        "mcp_server",
        body,
        ident=server.id,
        name=server.name,
        description=server.description or "",
        rename=rename,
        describe=describe,
    )


class ToolVersionRef(BaseModel):
    """An exact version of a tool of an MCP server."""

    model_config = ConfigDict(extra="forbid")
    tool: str = Field(min_length=1, max_length=200)
    fingerprint: str = Field(pattern="^[0-9a-f]{64}$")
    acknowledged: bool = False
    """The person read what the check found in its words (``findings``) and approves it anyway."""


class ToolVersions(BaseModel):
    """The versions a person approves, or no longer approves."""

    model_config = ConfigDict(extra="forbid")
    items: list[ToolVersionRef] = Field(min_length=1, max_length=2_000)


async def _mcp_row(svc: Services, application_id: str, ref: str) -> m.McpServerRecord:
    rows = await svc.store.mcp_servers.all(application_id)
    row = next((x for x in rows if ref in (x.name, x.id)), None)
    if row is None:
        raise NotFound("Unknown MCP server.", code="unknown_mcp_server")
    return row


@router.get("/mcp-servers/{ref}/tools")
async def mcp_tool_versions(ref: str, svc: Svc, a: Admin) -> dict[str, Any]:
    """The versions of an MCP server's tools: the approved ones, and those that wait.

    Filled only while the control ``tools.changes`` is on (404 for an unknown server).

    Returns:
        mode (of the control, for the application) and items: ``tool``, ``approved`` (the version
        approved now or null), ``before`` (the definition the waiting ones are compared with) and
        ``waiting``, newest first, each with ``fingerprint``, ``definition``, ``changed`` (what
        differs) and ``findings`` (rules of the hidden-instructions check).
    """
    row = await _mcp_row(svc, a.application_id, ref)
    policy = svc.guard.policy(await svc.store.applications.get(a.application_id))
    return {
        "mode": policy.mode(tool_changes.CONTROL),
        "items": tool_changes.view(await svc.store.mcp_tools.of_server(row.id)),
    }


async def _decide_tools(
    ref: str, body: ToolVersions, svc: Services, a: AppPrincipal, request: Request, approve: bool
) -> dict[str, Any]:
    if a.via or via_mcp(request.headers):
        raise Forbidden(
            "A person decides which tools agents may use: the console assistant and programs "
            "that use the admin MCP server cannot.",
            code="person_required",
        )
    row = await _mcp_row(svc, a.application_id, ref)
    picks = list(dict.fromkeys((x.tool, x.fingerprint) for x in body.items))
    if approve:
        if len({t for t, _ in picks}) < len(picks):
            raise BadRequest("One version of each tool.", code="tool_versions")
        read = {(x.tool, x.fingerprint) for x in body.items if x.acknowledged}
        flagged = [
            v
            for v in await svc.store.mcp_tools.of_server(row.id)
            if v.findings and (v.tool, v.fingerprint) in picks
        ]
        if unread := sorted({v.tool for v in flagged} - {t for t, _ in read}):
            raise BadRequest(
                f"What these tools say of themselves reads as instructions to the agent, or is "
                f"too long to show: {', '.join(unread[:10])}. Read them, then say so "
                "(acknowledged).",
                code="tool_findings",
            )
    gone = await svc.store.mcp_tools.decide(row.id, picks, approve=approve, by=audit.actor_of(a)[0])
    if gone:
        raise Conflict(
            f"Changed in the meantime: {', '.join(t for t, _ in gone[:10])}. Read them again.",
            code="tool_changed",
        )
    svc.mcp.forget(a.application_id)
    await audit.record(
        request,
        a,
        "mcp_server.tools_approve" if approve else "mcp_server.tools_hold",
        target=row.name,
        after={"tools": [{"tool": t, "fingerprint": f} for t, f in picks]},
    )
    return {"ok": True}


@router.post("/mcp-servers/{ref}/tools/approve")
async def approve_mcp_tools(
    ref: str, body: ToolVersions, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Approve exact versions of an MCP server's tools: all of them, or none.

    Each takes the place of the version approved until now. Only a person: refused through the
    admin MCP server and to the console assistant.

    Returns:
        ok (404 for an unknown server; 400 for two versions of a tool, or one with findings that
        nobody acknowledged, ``tool_findings``; 409 ``tool_changed`` when a version is gone).
    """
    return await _decide_tools(ref, body, svc, a, request, approve=True)


@router.post("/mcp-servers/{ref}/tools/hold")
async def hold_mcp_tools(
    ref: str, body: ToolVersions, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Take the approval of versions back: they wait again.

    Returns:
        ok (404 for an unknown server; 409 ``tool_changed`` when a version is gone).
    """
    return await _decide_tools(ref, body, svc, a, request, approve=False)


class SkillFileBody(BaseModel):
    """A file of a skill besides SKILL.md: a reference, a data file or template, a script."""

    path: str = Field(min_length=1, max_length=sk.MAX_PATH_CHARS)
    """Relative path inside the skill, like ``references/terms.md`` or ``scripts/compute.py``."""
    content: str = Field(max_length=sk.MAX_SKILL_BYTES)


class SkillBody(BaseModel):
    """A skill: its description, the body of SKILL.md and, optionally, its files."""

    description: str = Field(min_length=1)
    """At most ``MAX_DESCRIPTION_CHARS`` (1,024); over it, 400 ``skill_limit`` names the limit."""
    body: str = Field(min_length=1)
    """At most ``MAX_BODY_CHARS`` (20,000); over it, 400 ``skill_limit``."""
    files: list[SkillFileBody] | None = Field(default=None, max_length=sk.MAX_SKILL_FILES)
    """All the skill's files, replacing the stored ones; omitted, the stored files are kept."""


class SkillFileContent(BaseModel):
    """The text of one file of a skill."""

    content: str = Field(max_length=sk.MAX_SKILL_BYTES)


async def _skill(svc: Services, application_id: str, name: str) -> Any:
    rows = await svc.store.skills.all(application_id)
    row = next((r for r in rows if r.name == name), None) or next(
        (r for r in rows if r.id == name), None
    )
    if row is None:
        raise NotFound()
    return row


def _checked(name: str, description: str, body: str, files: list[tuple[str, str]]) -> None:
    """Check a skill against the limits of ``evokai.agents.skills``.

    Raises:
        BadRequest: A limit or a path rule is broken (``skill_limit``, with the rule).
    """
    try:
        sk.check_skill(name, description, body, files)
    except sk.SkillError as e:
        raise BadRequest(str(e), code="skill_limit") from None


async def _scripts(svc: Services, application_id: str, name: str) -> dict[str, Any]:
    """Whether a skill's scripts can run, and why not (deployment, grant, agent).

    Returns:
        runnable, reason (``deployment``, ``grant``, ``agent`` or None) and the agents that may
        run them.
    """
    app = await svc.store.applications.get(application_id)
    granted = (await grants_of(svc.store, app)).code() if app else False
    using = [
        await svc.agents.effective(application_id, r)
        for r in await svc.store.agents.active_all(application_id)
    ]
    using = [d for d in using if d.skills is None or name in d.skills]
    agents = sorted(d.name for d in using if d.code is not None and d.code.enabled)
    deployment = svc.code is not None and svc.code.available
    reason = unavailable_reason(deployment=deployment, granted=granted, agent=bool(agents))
    return {"runnable": reason is None, "reason": reason, "agents": agents if granted else []}


def _file_view(path: str, size: int, title: str) -> dict[str, Any]:
    return {"path": path, "kind": sk.kind_of(path), "size": size, "title": title}


@router.get("/skills")
async def list_skills(svc: Svc, a: Admin) -> dict[str, Any]:
    """Skills.

    Returns:
        items (name, description, size, files, scripts, updatedAt).
    """
    rows = await svc.store.skills.all(a.application_id)
    index = await svc.store.skills.file_index(a.application_id)
    return {
        "items": [
            {
                "id": r.id,
                "name": r.name,
                "description": r.description,
                "size": len(r.body.encode()),
                "files": len(index.get(r.name, [])),
                "scripts": sum(1 for p, _, _ in index.get(r.name, []) if sk.kind_of(p) == "script"),
                "updatedAt": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.get("/skills/{name}")
async def get_skill(name: str, svc: Svc, a: Admin) -> dict[str, Any]:
    """One skill with its body (the SKILL.md text without its front matter) and its files.

    Returns:
        name, description, body, size, updatedAt, files (path, kind, size, title), scripts
        (runnable, reason, agents) and limits; 404 for an unknown skill.
    """
    row = await _skill(svc, a.application_id, name)
    name = row.name
    files = (await svc.store.skills.file_index(a.application_id)).get(name, [])
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "body": row.body,
        "size": len(row.body.encode()),
        "updatedAt": row.created_at.isoformat(),
        "files": [_file_view(*f) for f in files],
        "scripts": await _scripts(svc, a.application_id, name),
        "limits": SKILL_LIMITS,
    }


@router.put("/skills/{name}")
async def put_skill(
    name: str, body: SkillBody, svc: Svc, a: Admin, request: Request
) -> dict[str, bool]:
    """Create or replace a skill (with ``files``, its files too; without, they are kept).

    Returns:
        ok; 400 ``skill_limit`` when the skill breaks a limit or a path rule.
    """
    name = await by_id(svc, m.SkillRecord, a.application_id, name)
    old = next((r for r in await svc.store.skills.all(a.application_id) if r.name == name), None)
    files = (
        [(f.path, f.content) for f in body.files]
        if body.files is not None
        else await svc.store.skills.files(a.application_id, name)
    )
    _checked(name, body.description, body.body, files)
    await owned.gate_holds(svc, a, "skill", name)
    await svc.store.skills.put(
        a.application_id,
        name,
        body.description,
        body.body,
        files if body.files is not None else None,
    )
    after: dict[str, Any] = {"description": body.description, "body": body.body}
    if body.files is not None:
        after["files"] = sorted(p for p, _ in files)
    await audit.record(
        request,
        a,
        "skill.put",
        target=name,
        before={"description": old.description, "body": old.body} if old else None,
        after=after,
    )
    return {"ok": True}


@router.get("/skills/{name}/files/{path:path}")
async def get_skill_file(name: str, path: str, svc: Svc, a: Admin) -> dict[str, Any]:
    """One file of a skill, with its text.

    Returns:
        path, kind, size, title, content.

    Raises:
        NotFound: Unknown skill or file.
    """
    await _skill(svc, a.application_id, name)
    content = await svc.store.skills.file(a.application_id, name, path)
    if content is None:
        raise NotFound()
    return {**_file_view(path, len(content), sk.title_of(path, content)), "content": content}


@router.put("/skills/{name}/files/{path:path}")
async def put_skill_file(
    name: str, path: str, body: SkillFileContent, svc: Svc, a: Admin, request: Request
) -> dict[str, bool]:
    """Add or replace one file of a skill.

    Returns:
        ok; 404 for an unknown skill, 400 ``skill_limit`` when a path or limit rule is broken.
    """
    row = await _skill(svc, a.application_id, name)
    files = dict(await svc.store.skills.files(a.application_id, name))
    before = files.get(path)
    files[path] = body.content
    _checked(name, row.description, row.body, sorted(files.items()))
    await owned.gate_holds(svc, a, "skill", name)
    await svc.store.skills.put_file(a.application_id, name, path, body.content)
    await audit.record(
        request,
        a,
        "skill.file_put",
        target=f"{name}/{path}",
        before={"size": len(before)} if before is not None else None,
        after={"size": len(body.content)},
    )
    return {"ok": True}


@router.delete("/skills/{name}/files/{path:path}")
async def delete_skill_file(
    name: str, path: str, svc: Svc, a: Admin, request: Request
) -> dict[str, bool]:
    """Remove one file of a skill.

    Returns:
        ok.

    Raises:
        NotFound: Unknown skill or file.
    """
    await _skill(svc, a.application_id, name)
    await owned.gate_holds(svc, a, "skill", name)
    if not await svc.store.skills.delete_file(a.application_id, name, path):
        raise NotFound()
    await audit.record(request, a, "skill.file_delete", target=f"{name}/{path}")
    return {"ok": True}


@router.delete("/skills/{name}")
async def delete_skill(name: str, svc: Svc, a: Admin, request: Request) -> dict[str, bool]:
    """Remove a skill and its files.

    Returns:
        ok.

    Raises:
        NotFound: Unknown skill.
    """
    name = await by_id(svc, m.SkillRecord, a.application_id, name)
    if not await svc.store.skills.delete(a.application_id, name):
        raise NotFound()
    await audit.record(request, a, "skill.delete", target=name)
    return {"ok": True}


@router.patch("/skills/{ref}")
async def patch_skill(
    ref: str, body: ResourcePatch, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Rename a skill or change its description; ``ref`` is its name or its id.

    Its files follow, agents that list it get a new version with the new name, and its grant
    follows. A skill's description goes into prompts: it is never empty and has at most 1,024
    characters.

    Returns:
        id, name, description, before (the old name, when renamed) and references.

    A skill neither by name nor by id is a 404.

    Raises:
        BadRequest: An empty description (``skill_limit``).
    """
    row = await _skill(svc, a.application_id, ref)
    if body.description is not None and not body.description.strip():
        raise BadRequest("A skill needs a description.", code="skill_limit")
    if body.description is not None:
        _checked(row.name, body.description.strip(), row.body, [])

    async def rename(new: str) -> renames.Renamed:
        by = audit.actor_of(a)[0]
        return await renames.rename_skill(svc, a.application_id, row.id, new, by)

    async def describe(text: str) -> None:
        await svc.store.skills.describe(row.id, text)

    return await apply(
        request,
        a,
        "skill",
        body,
        ident=row.id,
        name=row.name,
        description=row.description,
        rename=rename,
        describe=describe,
        limit=sk.MAX_DESCRIPTION_CHARS,
    )


SKILL_LIMITS = {
    "descriptionChars": sk.MAX_DESCRIPTION_CHARS,
    "bodyChars": sk.MAX_BODY_CHARS,
    "readChars": sk.MAX_READ_CHARS,
    "skillBytes": sk.MAX_SKILL_BYTES,
    "files": sk.MAX_SKILL_FILES,
    "scriptBytes": sk.MAX_SCRIPT_BYTES,
}
"""The limits of a skill, as the console shows them."""


class PromptBody(BaseModel):
    """A prompt's text; saving a different text, schema, description or data makes a new version."""

    text: str = Field(min_length=1, max_length=60_000)
    parameters: dict[str, Any] | None = None
    """A prompt module's parameter schema (``evokai.agents.modules``); the text is then a
    Handlebars template checked against it."""
    description: str = Field("", max_length=MAX_DESCRIPTION)
    data: dict[str, str] | None = None
    """A module's lookup table (key to text, at most 256 KB), read in the template as ``data``."""


@router.put("/prompts/{name}")
async def put_prompt(
    name: str, body: PromptBody, svc: Svc, a: Admin, request: Request
) -> dict[str, int]:
    """Save a prompt (a changed text, schema, description or data becomes the next version).

    Returns:
        The version.

    Raises:
        BadRequest: A schema, template or data table that does not pass the module checks, or
            a new version whose parameters no longer fit an agent's values (``module_in_use``).
    """
    # What the body leaves out stays as the latest version has it: a text-only save (an older
    # client) keeps a module a module. Send ``parameters: null`` to make it a plain prompt.
    name = await svc.store.prompts.name_of(a.application_id, name) or name
    last = await svc.store.prompts.get(a.application_id, name)
    sent = body.model_fields_set
    keep = last is not None
    parameters = body.parameters if "parameters" in sent or not keep else last.parameters
    data = body.data if "data" in sent or not keep else last.data
    description = (
        body.description if "description" in sent or not keep else (last.description or "")
    )
    if parameters is not None:
        check_parameters_schema(parameters)
        check_data(data)
    elif data is not None:
        raise BadRequest("A data table needs parameters (a module).", code="module_data")
    check_prompt(body.text, parameters, data)
    await check_prompt_in_use(svc.store, a.application_id, name, parameters)
    await owned.gate_holds(svc, a, "prompt", name)
    version = await svc.store.prompts.put(
        a.application_id,
        name,
        body.text,
        parameters=parameters,
        description=description,
        data=data,
    )
    await audit.record(
        request,
        a,
        "prompt.put",
        target=f"{name} v{version}",
        after={
            "text": body.text,
            "parameters": parameters,
            "description": description,
            "data": data,  # a module's data table shapes its text as much as the text does
        },
    )
    return {"version": version}


class PreviewBody(BaseModel):
    """Sample values for a prompt preview, and optionally an unsaved draft to preview instead."""

    params: dict[str, Any] = Field(default_factory=dict)
    version: int | None = Field(default=None, ge=1)
    """A saved version (default: the latest), when no draft is sent."""
    text: str | None = Field(default=None, min_length=1, max_length=60_000)
    """A draft text: checked like a save (with ``parameters`` and ``data``) and rendered."""
    parameters: dict[str, Any] | None = None
    data: dict[str, str] | None = None


@router.post("/prompts/{name}/preview")
async def preview_prompt(name: str, body: PreviewBody, svc: Svc, a: Admin) -> dict[str, str]:
    """Render a prompt (a saved version or a draft) with sample parameter values.

    The values get the parameters' defaults and are checked against the schema; required ones may
    be left out. ``date`` and ``app`` are today's date and the application's name.

    Returns:
        text: the rendered prompt.

    Raises:
        NotFound: No such prompt (and no draft) or application. A draft or values that do not
            pass the module checks are refused as when saving (400 ``module_*``).
    """
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    if body.text is not None:
        text, parameters, data, syntax = body.text, body.parameters, body.data, "handlebars"
        if parameters is not None:
            check_parameters_schema(parameters)
            check_data(data)
        check_prompt(text, parameters, data)
    else:
        row = await svc.store.prompts.get(a.application_id, name, body.version)
        if row is None:
            raise NotFound("Unknown prompt.", code="unknown_prompt")
        text, parameters, data, syntax = row.text, row.parameters, row.data, row.template_syntax
    params = validate_params(parameters, body.params, partial=True) if parameters else {}
    timezone = str(defaults_of(app).get("timezone") or "UTC")
    values = {"date": long_date(utcnow(), timezone), "app": app.name, "data": data or {}, **params}
    if syntax != "legacy":
        return {"text": render_text(text, syntax, values)}
    return {"text": render_template(text, values) if parameters else render_legacy(text, values)}


@router.get("/prompts")
async def list_prompts(svc: Svc, a: Admin) -> dict[str, Any]:
    """Every version of every prompt.

    Returns:
        items: name, version, text, description, parameters (a module's schema, or null), data,
        templateSyntax and createdAt.
    """
    rows = await svc.store.prompts.all(a.application_id)
    return {
        "items": [
            {
                "id": r.prompt_id,
                "name": r.name,
                "version": r.version,
                "text": r.text,
                "description": r.description or "",
                "parameters": r.parameters,
                "data": r.data,
                "templateSyntax": r.template_syntax,
                "createdAt": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.patch("/prompts/{ref}")
async def patch_prompt(
    ref: str, body: ResourcePatch, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Rename a prompt (or prompt module) or change its description; ``ref`` is its name or id.

    A rename moves every version to the new name; agents that use it get a new version with the
    new name, open conversations keep their choices of it, and its grant follows. A description
    is part of a prompt's versions: a new one is saved as the next version.

    Returns:
        id, name, description, before (the old name, when renamed) and references.

    Raises:
        NotFound: Unknown prompt (``unknown_prompt``).
    """
    name = await svc.store.prompts.name_of(a.application_id, ref)
    last = await svc.store.prompts.get(a.application_id, name) if name else None
    if name is None or last is None:
        raise NotFound("Unknown prompt.", code="unknown_prompt")
    prompt = last

    async def rename(new: str) -> renames.Renamed:
        by = audit.actor_of(a)[0]
        return await renames.rename_prompt(svc, a.application_id, prompt.prompt_id, new, by)

    async def describe(text: str) -> None:
        now = await svc.store.prompts.name_of(a.application_id, prompt.prompt_id) or prompt.name
        await svc.store.prompts.put(
            a.application_id,
            now,
            prompt.text,
            parameters=prompt.parameters,
            description=text,
            data=prompt.data,
            template_syntax=prompt.template_syntax,
        )

    return await apply(
        request,
        a,
        "prompt",
        body,
        ident=prompt.prompt_id,
        name=prompt.name,
        description=prompt.description or "",
        rename=rename,
        describe=describe,
    )


class VoiceBody(BaseModel):
    """A voice of a text-to-speech provider."""

    language: str = Field(min_length=2, max_length=16)
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION + 200)
    """What the voice is for, plain text; left out, the stored one stays."""
    gender: str | None = Field(default=None, max_length=16)
    region: str | None = Field(default=None, max_length=40)
    settings: dict[str, Any] | None = None
    """How the engine speaks with this voice, for every application: ``model`` and ``speed``, and
    the engine's own options under its name (``elevenlabs``: ``stability``, ``similarityBoost``,
    ``style``, ``speakerBoost``; ``openai``: ``instructions``). Checked against the provider's
    engine; anything it does not take is refused (400 ``settings``)."""


@router.put("/voices/{provider}/{voice_id}")
async def put_voice(
    provider: str, voice_id: str, body: VoiceBody, svc: Svc, a: Admin, request: Request
) -> dict[str, bool]:
    """Add or replace a voice in the deployment's catalog (owner).

    Returns:
        ok.

    Raises:
        BadRequest: Settings its engine does not take.
    """
    try:
        settings = check_voice_settings(provider, body.settings)
    except ValueError as e:
        raise BadRequest(f"Voice settings: {e}.", code="settings") from e
    body = body.model_copy(update={"settings": settings})
    if body.description is not None:
        body = body.model_copy(update={"description": clean_description(body.description)})
    before = await svc.store.voices.get(provider, voice_id)
    fields = body.model_dump()
    if body.description is None:  # left out: the stored one stays
        fields["description"] = (before.description if before else "") or ""
    await svc.store.voices.put(provider, voice_id, **fields)
    if before is not None and before.name != body.name:
        await audit.record(
            request,
            a,
            "voice.rename",
            target=f"{provider}/{voice_id}",
            before={"name": before.name},
            after={"name": body.name},
        )
    await audit.record(
        request, a, "voice.put", target=f"{provider}/{voice_id}", after=body.model_dump()
    )
    return {"ok": True}


@router.get("/voices/{provider}/{voice_id}")
async def get_voice(provider: str, voice_id: str, svc: Svc, _a: Admin) -> dict[str, Any]:
    """A voice of the deployment's catalog, with how its engine speaks with it (``settings``).

    Returns:
        provider, voiceId, language, name, gender, region, settings (null when the engine's
        defaults apply).

    Raises:
        NotFound: No such voice.
    """
    v = await svc.store.voices.get(provider, voice_id)
    if v is None:
        raise NotFound("No such voice.")
    return {
        "provider": v.provider,
        "voiceId": v.voice_id,
        "language": v.language,
        "name": v.name,
        "description": v.description or "",
        "gender": v.gender,
        "region": v.region,
        "settings": v.settings,
    }


@router.get("/bug-reports")
async def bug_reports(svc: Svc, a: Admin) -> dict[str, Any]:
    """Recent problem reports.

    Returns:
        items.
    """
    rows = await svc.store.bug_reports.all(a.application_id)
    mine = await own_subject(svc, a)
    if mine is not None and not lists_everyone(a):
        rows = [r for r in rows if r.subject == mine]
    return {
        "items": [
            {
                "id": r.id,
                "subject": r.subject,
                "sessionId": r.session_id,
                "description": r.description,
                "context": r.context,
                "status": r.status,
                "createdAt": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }
