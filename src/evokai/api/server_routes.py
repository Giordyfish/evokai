"""Server API, with an application's server key: session tokens, conversations, usage, memories."""

from __future__ import annotations

from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field, model_validator

from evokai import audit, privacy
from evokai.agents.definitions import AgentDef, ClientToolDef
from evokai.agents.modules import (
    ModuleChoice,
    check_session_modules,
    choose_modules,
    scan_module_texts,
)
from evokai.api.call_approvals import console_ids
from evokai.api.deps import server_app, services
from evokai.assistant.privacy import lists_everyone, own_subject
from evokai.audio.choice import SpeechChoice, check_speech, speech_view
from evokai.core.aio import all_of
from evokai.core.caps import CapSpec, caps_of, currency_of, rate_of, zone_of
from evokai.core.caps import window as cap_window
from evokai.core.errors import BadRequest, Conflict, Forbidden, NotFound
from evokai.core.security import hash_code
from evokai.core.util import new_id, utcnow
from evokai.db.repositories import DEFAULT_TITLE, Who
from evokai.environments import PRODUCTION, Environment, enter, named
from evokai.grants import Grants, NotGranted, grants_of
from evokai.i18n import is_language_tag
from evokai.identity import console, provisioning
from evokai.identity.models import AppPrincipal
from evokai.inheritance import locked_by
from evokai.llm.catalog import bare
from evokai.memory.store import memory_view as view
from evokai.privacy import residency_allows
from evokai.protection import protection
from evokai.services import Services
from evokai.sessions.limits import app_shares, cap_state, caps_set, report_shares, windows_of
from evokai.tools.custom import MAX_TOOLS as MAX_CLIENT_TOOLS
from evokai.tools.custom import check_tools
from evokai.tools.labels import waiting_details
from evokai.workflows.engine import mask_value

router = APIRouter(prefix="/v1", tags=["server"])
Svc = Annotated[Services, Depends(services)]
App = Annotated[AppPrincipal, Depends(server_app)]
SubjectQ = Annotated[str, Query(min_length=1, max_length=200)]


class SubjectLimits(BaseModel):
    """Optional per-subject caps the application decides; Evokai enforces them for the session.

    Each replaces the application's default subject cap of its period.
    """

    subject_daily_usd: float | None = Field(default=None, ge=0)
    """The subject's daily cap in USD (the old form)."""
    subject_monthly_usd: float | None = Field(default=None, ge=0)
    """The subject's monthly cap in USD (the old form)."""
    caps: list[CapSpec] | None = Field(default=None, max_length=3)
    """The subject's caps in the application's currency, ``[{period: week, amount: 5}]``; a
    cap without ``resets`` resets when the application's default subject cap of its period does
    (else Monday, or the 1st)."""

    @model_validator(mode="after")
    def _one_form(self) -> SubjectLimits:
        periods = [c.period for c in self.caps or []]
        if len(periods) != len(set(periods)):
            raise ValueError("limits.caps: one cap per period")
        for period, old in (("month", self.subject_monthly_usd), ("day", self.subject_daily_usd)):
            if old is not None and period in periods:
                raise ValueError(f"limits: the {period} cap is set twice (old field and caps)")
        return self


class Consent(BaseModel):
    """A consent record: which notice, which version, when."""

    version: str = Field(min_length=1, max_length=40)
    acceptedAt: datetime
    noticeHash: str | None = Field(default=None, max_length=128)


class TokenRequest(BaseModel):
    """What a session token grants."""

    subject: str = Field(min_length=1, max_length=200)
    """The application's own id for the end user (opaque to Evokai)."""
    agent: str
    conversationId: str | None = None
    """Continue a conversation of this subject; omitted = a new one."""
    tags: list[str] = Field(default_factory=list, max_length=20)
    groups: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(
        default_factory=list, max_length=50
    )
    """The subject's groups or roles (``finance``, ``role:agent``...), as the application knows
    them. Knowledge documents that carry access groups are found only by sessions with one of
    them; documents without access groups are found by everyone. Signed into the token."""
    email: str | None = Field(default=None, max_length=320)
    """The person's e-mail address, for calls that a rule sends to a manager
    (``docs/security.md``): Evokai compares it with whoever decides, so that nobody approves their
    own request. Only a keyed hash of it is signed into the token, and nothing else uses it."""
    ttlSeconds: int | None = Field(default=None, ge=30)
    forwardCredential: str | None = Field(default=None, max_length=8_000)
    """The end user's credential for forward_user MCP servers.

    Kept encrypted for the token's life.
    """
    limits: SubjectLimits | None = None
    model: str | None = None
    """Primary model, among those the agent offers."""
    voice: str | None = Field(default=None, max_length=120)
    """Voice for this session (overrides the agent's and the application's default)."""
    voiceEngine: Literal["browser", "server"] | None = None
    """Who does speech: the browser (on-device) or the server (Pipecat over WebRTC).

    Omitted = the application's default, else ``browser`` (or whichever engine is granted).
    Requesting an engine the application is not granted is refused (403
    ``voice_engine_not_granted``).
    """
    speech: SpeechChoice | None = None
    """Server speech engines for this session, among those the deployment offers (400
    ``speech_engine`` otherwise): ``tts`` for ``POST /v1/session/speech`` and server voice, ``stt``
    for transcription and server voice. Omitted = the deployment's defaults. Needs server speech
    granted, the recognition engine's ``stt`` grant and the data protection profile."""
    storageMode: Literal["evokai", "external"] | None = None
    """Where a new conversation lives: in Evokai, or kept by the application (it sends the
    history with each request). Omitted = the application's storage mode. Fixed for the
    conversation once created; a mode the application is not granted is refused (403
    ``storage_mode_not_granted``)."""
    actor: Literal["agent"] = "agent"
    """Who answers. Only agents today."""
    consent: Consent | None = None
    """The consent the end user gave for this session (recorded with it)."""
    exitCode: str | None = Field(default=None, min_length=4, max_length=32)
    """Kiosk sessions: a code that closes the session (stored hashed)."""
    memoryConsent: bool | None = None
    """The person's answer to long-term memory, when the application asked it in its own
    interface (``memory_mode: ask``): recorded for the subject, the latest answer counts. False
    deletes what was remembered. Omitted = unchanged (the chat panel may ask)."""
    modules: dict[str, ModuleChoice] | None = Field(default=None, max_length=20)
    """Prompt modules of the agent to switch on or off and fill, by name
    (``{"tone": {"on": true, "params": {"style": "brief"}}}``): only the ones the agent lets a
    session change (``session: true``, else 400 ``module_locked``) and the application is granted
    (403 ``module_not_granted``). Parameters are validated (400 ``module_params``) and free-text
    values pass the guard's input checks (400 ``module_param_rejected``). On a continued
    conversation it replaces the earlier choice; omitted keeps it."""
    locale: str | None = Field(default=None, max_length=35)
    """The session's language, a BCP 47 tag (``it-IT``, any language; 400 ``unknown_locale`` for a
    malformed one). Prompts read it (``{{session.locale}}``, ``{{session.language}}``) and speech
    engines use it; speech rules and messages use the shipped pack of its language, else the
    application's. Omitted = the application's locale, or the conversation's earlier choice;
    ``""`` = back to the application's locale."""
    developer: bool = False
    """This session may show the chat's developer panel (``<evokai-chat developer>``), for the
    people who integrate it. It shows only what their browser receives anyway."""
    environment: Environment | None = None
    """``test``: the session answers with the version the agent has in test (production's when it
    has none), and what it does is left out of production figures (``docs/environments.md``).
    Omitted = ``production``, or the conversation's own. Fixed for the conversation (409
    ``environment``) and signed into the token: a browser cannot choose or change it."""
    clientTools: list[ClientToolDef] | None = Field(default=None, max_length=MAX_CLIENT_TOOLS + 1)
    """Custom client tools of this session (``docs/client-tools.md``), beside the agent's own:
    each ``{name, description, parameters, wait}``. They need the grant ``client:session`` (403
    ``client_not_granted``) and are kept with the conversation; on a continued conversation a
    list replaces the earlier one (``[]`` clears it), omitted keeps it."""


@router.post("/session-tokens")
async def mint(body: TokenRequest, svc: Svc, app: App) -> dict[str, Any]:
    """Mint a short-lived session token for the browser.

    What it refuses, and why: ``mint_session``.

    Returns:
        token, expiresAt, conversationId.
    """
    return await mint_session(body, svc, app)


async def mint_session(
    body: TokenRequest, svc: Services, app: AppPrincipal, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Mint a session token (``mint``), with claims only Evokai itself may sign.

    Args:
        body: What the token grants.
        svc: The services.
        app: The application it belongs to.
        extra: More claims: a shared page's (``evokai.shared_pages``).

    Returns:
        token, expiresAt, conversationId and what the session starts from.

    Raises:
        NotFound: Unknown agent, conversation or application.
        Conflict: The conversation is closed, or kept in another storage mode or environment.
        Forbidden: The agent runs on the server only, or the model or the voice asked for is not
            the locked one (403 ``model_locked``, ``voice_locked``).
        NotGranted: A requested model, voice engine, voice, storage mode or prompt module choice,
            or browser sessions, are not granted to the application (403 ``*_not_granted``).
        BadRequest: A malformed locale, or a prompt module choice that is refused
            (``unknown_module``, ``module_locked``, ``module_params``, ``module_param_rejected``).
    """
    who = Who(app.application_id, body.subject)
    existing = None
    if body.conversationId:
        existing = await svc.store.sessions.get(who, body.conversationId)
        if not existing:
            raise NotFound("Unknown conversation.", code="unknown_conversation")
        if body.environment and body.environment != existing.environment:
            raise Conflict(
                f"This conversation is in {existing.environment}: open a new one.",
                code="environment",
            )
    environment = named(existing.environment if existing else body.environment)
    enter(environment)
    agent = await svc.agents.active(app.application_id, body.agent)
    if "browser" not in agent.channels:
        raise Forbidden("This agent runs on the server only.", code="channel")
    application = await svc.store.applications.get(app.application_id)
    if application is None:
        raise NotFound()
    if application.system and app.key_id != "console-assistant":
        # Its sessions act with a person's delegation: only the console assistant route mints them.
        raise Forbidden("A system application's sessions open from the console.", code="system_app")
    if application.system and not (application.defaults or {}).get("assistant_model"):
        raise Conflict(
            "The assistant has no model yet: an owner activates it.", code="assistant_inactive"
        )
    grants = await grants_of(svc.store, application)
    if not grants.channel("browser"):
        raise NotGranted("channel", "Browser sessions are not granted to this application.")
    if body.model and (grants.model(body.model) != "any" or not svc.catalog.allowed(body.model)):
        raise NotGranted("model", f"The model {body.model} is not granted as primary.")
    if body.model and not residency_allows(
        protection(application), body.model, svc.settings.aws_region
    ):
        raise Forbidden(
            f"The model {body.model} is outside the data residency.", code="model_residency"
        )
    _check_locks(body, application, agent)
    engine = _voice_engine(body, application, grants, svc.settings.voice_stt)
    if body.voice and not grants.tts(engine, body.voice):
        raise NotGranted("voice", f"The voice {body.voice} is not granted for {engine} speech.")
    if body.speech is not None and (body.speech.tts or body.speech.stt):
        check_speech(
            svc.settings,
            application,
            grants,
            tts=body.speech.tts,
            stt=body.speech.stt,
            voice=body.voice if body.speech.tts else None,
        )
    mode = _storage_mode(body.storageMode, application.storage_mode, grants)
    if body.locale and not is_language_tag(body.locale):
        raise BadRequest(f"Not a language tag: {body.locale}.", code="unknown_locale")
    session_tools = _session_tools(body, agent, grants)
    if existing:
        # Refused before the module values are scanned: a mint that cannot open the conversation
        # records no guard event and pays for no classification.
        if existing.status == "closed":
            raise Conflict("This session is closed.", code="closed")
        kept = existing.storage_mode or application.storage_mode
        if body.storageMode and body.storageMode != kept:
            raise Conflict(f"This conversation is stored in {kept} mode.", code="storage_mode")
        if not grants.storage(kept):
            raise NotGranted("storage_mode", f"The {kept} storage mode is not granted.")
        mode = kept
    stored = (existing.prompt_options if existing else None) or {}
    options = await _prompt_options(svc, application, agent, grants, body, stored)
    # The conversation's writes, the credential, the consent and the reads of the answer do not
    # depend on each other: they go together, once the token (and its id) is minted.
    writes: list[Awaitable[Any]] = []
    if existing:
        conversation_id = existing.id
        if existing.voice_engine != engine:
            writes.append(svc.store.sessions.set_voice_engine(existing.id, engine))
        if options is not None and options != stored:
            writes.append(svc.store.sessions.set_prompt_options(existing.id, options))
        if session_tools is not None:
            writes.append(svc.store.sessions.set_client_tools(existing.id, session_tools or None))
    else:
        conversation_id = new_id()
        writes.append(
            svc.store.sessions.create(
                who,
                agent.name,
                agent.version,
                DEFAULT_TITLE,
                body.tags,
                session_id=conversation_id,
                consent=body.consent.model_dump(mode="json") if body.consent else None,
                exit_code_hash=hash_code(body.exitCode) if body.exitCode else None,
                voice_engine=engine,
                storage_mode=mode,
                prompt_options=options,
                client_tools=session_tools or None,
                environment=environment,
            )
        )
    claims: dict[str, Any] = {
        "aud": app.application_id,
        "sub": body.subject,
        "agt": agent.name,  # the name, also when the caller gave the agent's id
        "cid": conversation_id,
        "tags": body.tags,
        "ven": engine,
        "stm": mode,
        **(extra or {}),
    }
    if environment != PRODUCTION:
        claims["env"] = environment
    if body.limits:
        claims["lim"] = body.limits.model_dump(exclude_none=True)
    if body.model:
        claims["mdl"] = body.model
    if body.voice:
        claims["voc"] = body.voice
    if body.speech and body.speech.tts:
        claims["spt"] = body.speech.tts
    if body.speech and body.speech.stt:
        claims["sps"] = body.speech.stt
    if body.forwardCredential:
        claims["crd"] = True
    if body.developer:
        claims["dev"] = True
    known = svc.approvals.identities
    # A console session (the playground) is its signed-in person's, whatever subject they test as.
    own = (await console_ids(svc, app))[1]
    if person := known.of(email=body.email) | known.of_credential(body.forwardCredential) | own:
        claims["per"] = sorted(person)
    if app.console and app.key_id.startswith("sso:"):
        claims["usr"] = app.key_id.removeprefix("sso:")
        writes.append(provisioning.opened(svc, claims["usr"], conversation_id))
    elif app.console and app.key_id == "operator":
        mark = console.operator_fingerprint(svc.keyring, svc.settings.operator_key)
        claims["usr"] = f"op:{mark}:"
    elif app.console and app.key_id != "console":
        claims["usr"] = f"adm:{app.key_id}:{app.application_id}"
    if body.groups:
        claims["grp"] = sorted(set(body.groups))
    token, exp, jti = svc.keyring.mint(claims, body.ttlSeconds)
    if body.forwardCredential:
        writes.append(
            svc.store.credentials.put(
                jti,
                app.application_id,
                svc.keyring.encrypt(body.forwardCredential),
                datetime.fromtimestamp(exp, UTC),
            )
        )

    async def memory() -> Any:
        if body.memoryConsent is not None and svc.memory is not None:
            await svc.memory.set_consent(application, who, body.memoryConsent, "token")
        return await svc.memory.state(application, who)

    # Each runs to its end whatever the others do (a failure is raised once all have ended).
    caps, state, *_ = await all_of(
        cap_state(
            svc.store,
            application,
            who,
            utcnow(),
            body.limits.model_dump(exclude_none=True) if body.limits else None,
        ),
        memory(),
        *writes,
    )
    return {
        "memory": state.view(),
        "token": token,
        "expiresAt": exp,
        "conversationId": conversation_id,
        "voiceEngine": engine,
        "speech": speech_view(body.speech.tts, body.speech.stt) if body.speech else None,
        "storageMode": mode,
        "environment": environment,
        "usage": caps.view(),
        "suggestions": agent.suggestions,
    }


def _check_locks(body: TokenRequest, app: Any, agent: AgentDef) -> None:
    """Refuse a token that asks for something else than what a lock holds.

    Raises:
        Forbidden: 403 ``model_locked`` or ``voice_locked``.
    """
    if body.model and bare(body.model) != bare(agent.model) and (by := locked_by(app, "model")):
        raise Forbidden(
            f"The model is locked by the {by}: the session runs on {agent.model}.",
            code="model_locked",
        )
    if (
        body.voice
        and body.voice != agent.voice.voice_id
        and (by := locked_by(app, "voice.voice_id"))
    ):
        raise Forbidden(
            f"The voice is locked by the {by}: a session cannot choose another.",
            code="voice_locked",
        )


async def _prompt_options(
    svc: Services,
    app: Any,
    agent: Any,
    grants: Grants,
    body: TokenRequest,
    stored: dict[str, Any],
) -> dict[str, Any] | None:
    """The prompt modules and locale of the session, checked.

    A choice of modules replaces the conversation's earlier one (over the agent's defaults); a
    locale replaces the earlier locale (``""`` clears it); what is omitted is kept.

    Returns:
        The options to store, or None when the token chooses nothing.
    """
    modules: dict[str, Any] | None = stored.get("modules")
    before: dict[str, Any] = dict(modules or {})
    if body.modules is not None:
        modules = choose_modules(agent, body.modules, grants, modules)
    texts = await check_session_modules(svc.store, app.id, agent, modules)
    if body.modules and modules is not None:
        # Only the values this token brings are scanned (the agent's own are trusted), and not one
        # the conversation already holds: it was scanned when it came (a second event, a second
        # classification for the same text, otherwise).
        def kept(name: str, p: str) -> Any:
            return ((before.get(name) or {}).get("params") or {}).get(p)

        given = {
            name: [
                (p, v)
                for p, v in texts.get(name, [])
                if (c.params or {}).get(p) == v and kept(name, p) != v
            ]
            for name, c in body.modules.items()
        }
        cleaned = await scan_module_texts(
            svc.guard,
            app,
            agent,
            given,
            subject=body.subject,
            session_id=body.conversationId,
        )
        for name, values in cleaned.items():
            modules[name]["params"] = {**modules[name]["params"], **values}
    if body.modules is None and body.locale is None:
        return None
    return {
        "modules": modules or {},
        # "" clears an earlier choice: the application's locale again.
        "locale": (body.locale or None) if body.locale is not None else stored.get("locale"),
    }


def _session_tools(
    body: TokenRequest, agent: AgentDef, grants: Grants
) -> list[dict[str, Any]] | None:
    """The custom client tools a token declares, checked against the limits and the grants.

    Returns:
        The tools to keep (None: the token sent none, keep what the conversation has).

    Raises:
        NotGranted: ``client:session`` or a tool's name is not granted (``check_tools`` refuses
            more than 32 tools with the agent's, or a name twice, with 400).
    """
    if body.clientTools is None:
        return None
    check_tools([*agent.client_tools.custom, *body.clientTools])
    for t in body.clientTools:
        if not grants.client_tool(t.name, static=False):
            raise NotGranted("client", f"The client tool {t.name} is not granted to sessions.")
    return [t.model_dump() for t in body.clientTools]


def _voice_engine(body: TokenRequest, app: Any, grants: Grants, stt: str) -> str:
    """The session's voice engine: the requested one, else the application's default.

    Without a request, an engine that is not granted gives way to one that is; a session with no
    granted engine is recorded as ``browser`` and its voice turns are refused.

    Returns:
        ``browser`` or ``server``.

    Raises:
        NotGranted: The requested engine, or server voice's speech-to-text engine, is not granted.
    """
    if body.voiceEngine:
        if not grants.voice(body.voiceEngine):
            raise NotGranted("voice_engine", f"{body.voiceEngine} speech is not granted.")
        if body.voiceEngine == "server" and not grants.stt(stt):
            raise NotGranted("stt", f"The speech-to-text engine {stt} is not granted.")
        return body.voiceEngine
    default = str((app.defaults or {}).get("voice_engine") or "browser")
    if grants.voice(default):
        return default
    return next((e for e in ("browser", "server") if grants.voice(e)), "browser")


def _storage_mode(requested: str | None, app_mode: str, grants: Grants) -> str:
    """The storage mode of a new conversation.

    Returns:
        ``evokai`` or ``external``.

    Raises:
        NotGranted: The requested mode, or every mode, is not granted.
    """
    if requested:
        if not grants.storage(requested):
            raise NotGranted("storage_mode", f"The {requested} storage mode is not granted.")
        return requested
    if grants.storage(app_mode):
        return app_mode
    other = next((x for x in ("evokai", "external") if grants.storage(x)), None)
    if other is None:
        raise NotGranted("storage_mode", "No storage mode is granted to this application.")
    return other


@router.get("/conversations")
async def conversations(
    svc: Svc, app: App, subject: SubjectQ, limit: Annotated[int, Query(ge=1, le=100)] = 30
) -> dict[str, Any]:
    """A subject's recent conversations (on a system application, only the caller's own).

    Returns:
        items.
    """
    mine = await own_subject(svc, app)
    if mine is not None and subject != mine:
        return {"items": []}
    return {"items": await svc.store.sessions.recent(Who(app.application_id, subject), limit)}


@router.get("/conversations/{conversation_id}")
async def conversation(
    conversation_id: str, svc: Svc, app: App, subject: SubjectQ
) -> dict[str, Any]:
    """A subject's conversation, with its messages.

    Returns:
        Messages and the open confirmation.

    Raises:
        NotFound: Not a conversation of this subject.
    """
    mine = await own_subject(svc, app)
    if mine is not None and subject != mine:
        raise NotFound()
    who = Who(app.application_id, subject)
    sess = await svc.store.sessions.get(who, conversation_id)
    if not sess:
        raise NotFound()
    thread = await svc.store.sessions.thread(sess.id)
    msgs = await svc.store.messages.recent(who, thread.id, 400)
    pending = await svc.store.pending.open(who, sess.id)
    application = await svc.store.applications.get(app.application_id)

    def hidden(value: Any) -> Any:
        """In the console, as the stored conversation keeps the same card (``pii.history``).

        Returns:
            The value, masked or as it is.
        """
        if not app.console or not svc.guard.policy(application).enforced("pii.history"):
            return value
        return mask_value(value)

    return {
        "id": sess.id,
        "title": sess.title,
        "agent": sess.agent_name,
        "messages": [
            {
                "id": x.id,
                "turnId": x.turn_id,
                "role": x.role,
                "text": x.text,
                "events": x.events or [],
                "feedback": x.feedback,
                "interrupted": x.interrupted,
            }
            for x in msgs
            if x.text or x.events
        ],
        "pending": {
            "actionId": pending.id,
            "items": [hidden(c["label"]) for c in pending.state["calls"]],
            **hidden(waiting_details(pending.state["calls"])),
        }
        if pending
        else None,
    }


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str, svc: Svc, app: App, subject: SubjectQ, request: Request
) -> dict[str, bool]:
    """Delete a subject's conversation.

    Returns:
        ok.

    Raises:
        NotFound: Not a conversation of this subject.
        Conflict: A system application's conversation: it is kept until its time to live ends
            (409 ``retention``).
    """
    if await own_subject(svc, app) is not None:
        raise Conflict(
            "The assistant's conversations are kept until their time to live ends.",
            code="retention",
        )
    if not await svc.store.sessions.delete(Who(app.application_id, subject), conversation_id):
        raise NotFound()
    if svc.code is not None:
        await svc.code.forget(svc.keyring, app.application_id, subject, [conversation_id])
    key = privacy.subject_key(svc.keyring.hash_key, app.application_id, subject)[:16]
    await audit.record(
        request, app, "conversation.delete", target=f"{conversation_id} subject:{key}"
    )
    return {"ok": True}


@router.get("/usage")
async def usage(
    svc: Svc,
    app: App,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
    group_by: Annotated[str, Query(alias="groupBy")] = "subject",
    subject: str | None = None,
    tag: str | None = None,
    agent: str | None = None,
    environment: Annotated[str, Query(pattern="^(production|test|all)$")] = "production",
) -> dict[str, Any]:
    """Usage of the application, grouped by subject, agent, kind, model, day and/or tags.

    Production only, unless ``environment`` is ``test`` or ``all``; the caps and what was
    spent of them count every environment.

    ``tags`` groups by the set of tags a session carried (a list per row). With the server or admin
    key the rows carry amounts (server to server); a console login gets shares of the caps instead.

    Returns:
        rows, and the application's caps and the spend of their current windows. With a key the
        application also gets its ``currency`` and the ``exchangeRate`` every amount in its
        currency was converted with (rows keep ``costUsd`` and add ``cost``), and ``caps``: each
        cap with its window, its maximum (``amount`` in its currency, ``capUsd``) and, for the
        application's own caps, what the window spent (``spentUsd``, ``spent``).

    Raises:
        BadRequest: Unknown grouping or inverted period.
        NotFound: The application is gone.
    """
    now = utcnow()
    end = end or now + timedelta(seconds=1)
    start = start or now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    groups = [g.strip() for g in group_by.split(",") if g.strip()]
    known = {"subject", "agent", "kind", "model", "day", "tags"}
    if any(g not in known for g in groups) or start >= end:
        raise BadRequest("groupBy: subject, agent, kind, model, day, tags; from < to.")
    wanted = None if environment == "all" else environment
    mine = await own_subject(svc, app)
    if mine is not None and not lists_everyone(app):
        # Who talked to the assistant, and when, is for its owners.
        subject = mine
    rows = await svc.store.usage.report(
        app.application_id,
        start=start,
        end=end,
        group_by=groups,
        subject=subject,
        tag=tag,
        agent=agent,
        environment=wanted,
    )
    application = await svc.store.applications.get(app.application_id)
    if application is None:
        raise NotFound()
    if app.console:
        # A person's browser (the console): shares of the caps, never amounts.
        today = None
        if "subject" in groups:
            day = await svc.store.usage.report(
                app.application_id,
                start=cap_window("day", None, now, zone_of(application))[0],
                end=now + timedelta(seconds=1),
                group_by=["subject"],
                tag=tag,
                agent=agent,
                environment=wanted,
            )
            today = {str(r["subject"]): float(r["costUsd"]) for r in day}
        return {
            "rows": report_shares(application, rows, today),
            "application": await app_shares(svc.store, application, now),
            "caps": caps_set(application),
        }
    rate = rate_of(application)
    spans = windows_of(caps_of(application), now, application)
    spend = await svc.store.usage.window_spend(
        Who(app.application_id, ""),
        {c.kind: (s, False) for c, s, _ in spans if c.scope == "application"},
    )

    def local(usd: float) -> float | None:
        return round(usd * rate, 6) if rate else None

    caps = []
    for c, s, e in spans:
        item: dict[str, Any] = {
            **c.view(),
            "capUsd": round(c.usd, 6),
            "windowStart": s.isoformat(),
            "resetsAt": e.isoformat(),
        }
        if c.scope == "application":
            item["spentUsd"] = spend.get(c.kind, 0.0)
            item["spent"] = local(item["spentUsd"])
        caps.append(item)
    by = {c["kind"]: c for c in caps}
    return {
        "rows": [{**r, "cost": local(float(r.get("costUsd") or 0))} for r in rows],
        "application": {
            "currency": currency_of(application),
            "exchangeRate": rate,
            "monthlyCapUsd": by["app_month"]["capUsd"] if "app_month" in by else None,
            "dailyCapUsd": by["app_day"]["capUsd"] if "app_day" in by else None,
            "monthUsd": by["app_month"]["spentUsd"] if "app_month" in by else 0.0,
            "dayUsd": by["app_day"]["spentUsd"] if "app_day" in by else 0.0,
            "caps": caps,
        },
    }


@router.get("/memories")
async def memories(svc: Svc, app: App, subject: SubjectQ) -> dict[str, Any]:
    """What the agents remember about a subject, and their consent.

    Returns:
        items (id, fact, text, kind, agent, source, dates, uses) and memory (mode, consent).

    Raises:
        NotFound: The application is gone.
    """
    who = Who(app.application_id, subject)
    application = await svc.store.applications.get(app.application_id)
    if application is None:
        raise NotFound()
    return {
        "items": [{"fact": x.fact, **view(x)} for x in await svc.store.memories.items(who)],
        "memory": (await svc.memory.state(application, who)).view(),
    }


class ConsentBody(BaseModel):
    """A subject's answer to long-term memory, relayed by the application's backend."""

    subject: str = Field(min_length=1, max_length=200)
    granted: bool


@router.post("/memories/consent")
async def memory_consent(body: ConsentBody, svc: Svc, app: App, request: Request) -> dict[str, Any]:
    """Record a subject's answer (False deletes what was remembered).

    Returns:
        memory (the new state) and deleted.

    Raises:
        NotFound: The application is gone.
    """
    who = Who(app.application_id, body.subject)
    application = await svc.store.applications.get(app.application_id)
    if application is None:
        raise NotFound()
    deleted = await svc.memory.set_consent(application, who, body.granted, "server")
    key = privacy.subject_key(svc.keyring.hash_key, app.application_id, body.subject)[:16]
    await audit.record(
        request,
        app,
        "memory.consent",
        target=f"subject:{key}",
        after={"granted": body.granted, "deleted": deleted},
    )
    return {"memory": (await svc.memory.state(application, who)).view(), "deleted": deleted}


@router.delete("/memories")
async def forget(
    svc: Svc,
    app: App,
    subject: SubjectQ,
    request: Request,
    memory_id: Annotated[str | None, Query(alias="id")] = None,
) -> dict[str, int]:
    """Forget one fact, or everything about a subject.

    Returns:
        How many facts were deleted.
    """
    deleted = await svc.store.memories.forget(Who(app.application_id, subject), memory_id)
    key = privacy.subject_key(svc.keyring.hash_key, app.application_id, subject)[:16]
    await audit.record(
        request, app, "memory.forget", target=f"subject:{key}", after={"deleted": deleted}
    )
    return {"deleted": deleted}


@router.get("/agents")
async def agents(svc: Svc, app: App) -> dict[str, Any]:
    """The application's active agents.

    Returns:
        items: name, version, title.
    """
    rows = await svc.store.agents.active_all(app.application_id)
    return {
        "items": [
            {"name": r.name, "version": r.version, "title": r.definition.get("title", "")}
            for r in rows
        ]
    }


@router.get("/voices")
async def voices(svc: Svc, _app: App, language: str | None = None) -> dict[str, Any]:
    """The text-to-speech voices of this deployment.

    Returns:
        items: provider, voiceId, language, name, gender, region.
    """
    rows = await svc.store.voices.all(language)
    return {
        "items": [
            {
                "provider": v.provider,
                "voiceId": v.voice_id,
                "language": v.language,
                "name": v.name,
                "gender": v.gender,
                "region": v.region,
            }
            for v in rows
        ]
    }
