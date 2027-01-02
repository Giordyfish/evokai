"""The FastAPI application."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Route

from evokai import module_jobs, policies, warmup
from evokai.agents.bootstrap import bootstrap, bootstrap_apps
from evokai.api import (
    a2a_routes,
    admin_routes,
    agui_routes,
    ai_services_routes,
    ai_use_routes,
    ask_routes,
    assistant_routes,
    capability_routes,
    channel_routes,
    company_skills_routes,
    compliance_routes,
    connection_routes,
    console_routes,
    content_rules_routes,
    cost_routes,
    data_door_routes,
    directory_routes,
    environment_routes,
    eval_routes,
    file_routes,
    gateway_admin_routes,
    gateway_routes,
    grants_routes,
    knowledge_routes,
    made_keys_routes,
    model_rules_routes,
    module_routes,
    openai_routes,
    person_routes,
    policy_routes,
    preferences_routes,
    privacy_routes,
    profiles_routes,
    provider_routes,
    proxy_admin_routes,
    proxy_routes,
    quality_routes,
    redteam_routes,
    rule_set_routes,
    run_routes,
    scim_routes,
    search_routes,
    security_routes,
    server_routes,
    session_routes,
    settings_routes,
    shared_page_routes,
    sso_routes,
    trace_routes,
    worker_routes,
    workflow_examples,
    workflow_routes,
)
from evokai.api.console_static import mount_console, mount_shared_page
from evokai.api.hardening import Hardening, origin_cache
from evokai.api.vouch import vouched
from evokai.core import modules
from evokai.core.config import Settings, get_settings
from evokai.core.errors import AppError
from evokai.core.util import utcnow
from evokai.data_door.server import DataDoor
from evokai.db.engine import once_more_on_conflict
from evokai.guard import identifiers
from evokai.mcp_admin.server import AdminMcp
from evokai.observability.logging import logger
from evokai.observability.middleware import CorrelationMiddleware
from evokai.observability.telemetry import setup_telemetry
from evokai.privacy import purge_revocations
from evokai.services import Services, build_services
from evokai.updates import notice as updates_notice
from evokai.updates import routes as updates_routes
from evokai.version import __version__

_STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "too_large",
    422: "bad_request",
    429: "rate_limited",
}


PURGE_EVERY = 3600


async def _housekeeping(svc: Services) -> None:
    """Purge expired credentials and actions every few minutes, expired conversations hourly."""
    last_purge = 0.0
    while True:
        with contextlib.suppress(Exception):
            await svc.store.credentials.purge()
            await svc.store.pending.purge()
            await svc.store.door.purge()
            await svc.guard.totals.purge()
            await svc.approvals.sweep()
            # A revocation matters only while a token minted before it could still be alive.
            horizon = svc.settings.session_token_max_ttl + 300
            await purge_revocations(svc.store, utcnow() - timedelta(seconds=horizon))
        # Episodes of finished conversations, for agents that keep them (evokai.memory): a job of
        # the applications module.
        with contextlib.suppress(Exception):
            on = modules.visible(modules.APPLICATIONS)
            if on and (n := await svc.memory.summarize_finished()):
                logger.info("memory_episodes_written", extra={"count": n})
        if time.monotonic() - last_purge >= PURGE_EVERY:
            last_purge = time.monotonic()
            state: dict[str, object] = {"lastRunAt": time.time(), "deleted": 0, "error": None}
            try:
                ender = svc.code.ender(svc.keyring)
                if n := await svc.store.sessions.purge_expired(end_sandboxes=ender):
                    state["deleted"] = n
                    logger.info("conversations_purged", extra={"count": n})
                if n := await svc.store.traces.purge():
                    state["tracesDeleted"] = n
                    logger.info("traces_purged", extra={"count": n})
                if n := await svc.store.quality.purge():
                    state["qualityDeleted"] = n
                    logger.info("quality_purged", extra={"count": n})
                ttl = svc.settings.security_event_ttl_days
                if n := await svc.store.security_events.purge(ttl):
                    state["securityEventsDeleted"] = n
                    logger.info("security_events_purged", extra={"count": n})
                if n := await svc.alerts.purge():
                    state["securityAlertsDeleted"] = n
                    logger.info("security_alerts_purged", extra={"count": n})
                if n := await svc.store.gateway.purge(ttl):
                    state["gatewayRequestsDeleted"] = n
                    logger.info("gateway_requests_purged", extra={"count": n})
                if n := await svc.store.audit.purge(svc.settings.audit_ttl_days):
                    state["auditDeleted"] = n
                    logger.info("audit_purged", extra={"count": n})
                if n := await svc.store.knowledge.purge():
                    state["knowledgeDeleted"] = n
                    logger.info("knowledge_purged", extra={"count": n})
                if n := await svc.store.memories.purge():
                    state["memoriesDeleted"] = n
                    logger.info("memories_purged", extra={"count": n})
                idle_days = svc.settings.connection_idle_days
                if svc.connections is not None and (
                    n := await svc.connections.purge_idle(idle_days)
                ):
                    state["connectionsDeleted"] = n
                    logger.info("idle_connections_purged", extra={"count": n})
                if n := await svc.store.capabilities.purge():
                    state["capabilityRecordsDeleted"] = n
                    logger.info("capability_records_purged", extra={"count": n})
                # Month-end forecasts against the caps: alerts fire once per threshold (a job of
                # the applications module; the purges above are core and run whatever is on).
                on = modules.visible(modules.APPLICATIONS)
                if on and svc.costs is not None and (n := await svc.costs.check_alerts()):
                    state["costAlerts"] = n
                    logger.info("cost_alerts_fired", extra={"count": n})
                if n := await svc.store.workflows.purge():
                    state["workflowRunsDeleted"] = n
                    logger.info("workflow_runs_purged", extra={"count": n})
                if n := await svc.store.mail.purge():
                    state["mailActionsDeleted"] = n
                    logger.info("mail_actions_purged", extra={"count": n})
            except Exception as e:
                state["error"] = type(e).__name__
                logger.warning("purge_failed", extra={"error_type": type(e).__name__})
            state["nextRunAt"] = time.time() + PURGE_EVERY
            svc.housekeeping = state
        await asyncio.sleep(300)


async def _refresh_system_policy(svc: Services) -> None:
    """Reload the system policy and the modules now and then (a save on another instance)."""
    while True:
        await asyncio.sleep(policies.REFRESH_SECONDS)
        try:
            await policies.load_system(svc.store)
        except Exception as e:
            logger.warning("system_policy_not_loaded", extra={"error_type": type(e).__name__})
        try:
            await module_jobs.apply(svc, await modules.enabled(svc))
        except Exception as e:
            logger.warning("modules_not_loaded", extra={"error_type": type(e).__name__})


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    """Build the application.

    Args:
        settings: Deployment settings (from the environment by default).
        services: Pre-built services (tests).

    Returns:
        The FastAPI app.
    """
    settings = settings or get_settings()
    # EVOKAI_MODULES naming no module (or an unknown one) stops the start here, with the reason.
    modules.configure(settings)
    svc = services or build_services(settings)
    modules.configure(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        app.state.services = svc
        if settings.desktop:
            from evokai.desktop.service import Desktop
            from evokai.desktop.window import Window

            app.state.desktop = Desktop(
                svc,
                Path(settings.desktop_dir or "."),
                str(settings.public_url),
                window=getattr(app.state, "window", None) or Window(),
            )
            await app.state.desktop.prepare()
        on = await modules.enabled(svc)
        if not on:
            raise RuntimeError(modules.NONE_ON)
        pinned = modules.pinned(settings) is not None
        logger.info("modules", extra={"modules": ",".join(sorted(on)), "pinned": pinned})
        applications = modules.APPLICATIONS in on
        if (settings.bootstrap_file or settings.bootstrap_apps) and not applications:
            logger.warning("bootstrap_skipped", extra={"reason": "applications module off"})
        if settings.bootstrap_file and applications:
            file = settings.bootstrap_file
            keys = {"srv": settings.bootstrap_server_key, "adm": settings.bootstrap_admin_key}
            app_id = await once_more_on_conflict(
                lambda: bootstrap(svc.store, svc.keyring, file, keys)
            )
            logger.info("bootstrapped", extra={"application_id": app_id})
        if settings.bootstrap_apps and applications:
            apps = settings.bootstrap_apps
            ids = await once_more_on_conflict(lambda: bootstrap_apps(svc.store, apps))
            logger.info("bootstrapped_from_env", extra={"applications": len(ids)})
        # Every application's own identifiers are masked in logs and traces from the start.
        with contextlib.suppress(Exception):
            for application in await svc.store.applications.all():
                identifiers.of_app(application)
        # The jobs of the modules that are on: the console assistant, evals, knowledge,
        # workflows, durable steps and mailboxes for the applications module.
        await module_jobs.apply(svc, on)
        # The system policy applies from the first turn, and another instance's save reaches
        # this one within policies.REFRESH_SECONDS.
        with contextlib.suppress(Exception):
            await policies.load_system(svc.store)
        svc.bus.start()
        task = asyncio.create_task(_housekeeping(svc))
        refresh = asyncio.create_task(_refresh_system_policy(svc))
        # A local classifier model loads now, not on the first turn that needs it.
        warm = asyncio.create_task(svc.guard.warm_up())
        # The model providers' modules, their HTTP client and the database connections the first
        # turn would otherwise wait for.
        ahead = asyncio.create_task(warmup.warm_up(svc))
        if settings.desktop:
            await app.state.desktop.start()
        # Whether a newer version is published: the first look comes after a minute.
        updates = asyncio.create_task(updates_notice.run(svc))
        alerts = asyncio.create_task(svc.alerts.run())
        try:
            async with app.state.admin_mcp.lifespan(), app.state.data_door.lifespan():
                yield
        finally:
            if settings.desktop:
                await app.state.desktop.stop()
            task.cancel()
            refresh.cancel()
            warm.cancel()
            ahead.cancel()
            updates.cancel()
            alerts.cancel()
            await svc.close()

    base = settings.base_path.rstrip("/")
    app = FastAPI(
        title="Evokai",
        version=__version__,
        summary="Agents runtime: any model provider, MCP tools, skills and voice sessions.",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=f"{base}/openapi.json",
    )
    app.state.services = svc
    app.add_middleware(
        Hardening,
        base_path=base,
        origins=origin_cache(svc.store),
        attachments_mb=settings.attachments_request_mb,
        takes_files=lambda authorization: session_routes.takes_attachments(svc, authorization),
        transcribe_bytes=settings.transcribe_max_bytes,
        vouched=lambda headers: vouched(svc, headers),
    )
    if settings.desktop:
        from evokai.api.hardening import OwnHost

        app.add_middleware(
            OwnHost, port=settings.port, vouched=lambda headers: vouched(svc, headers)
        )
    app.add_middleware(CorrelationMiddleware)
    if settings.desktop:
        from evokai.api.hardening import KeyInPath

        app.add_middleware(KeyInPath, base_path=base)

    openai_prefix = f"{settings.base_path.rstrip('/')}/v1/openai/"

    def openai_error(request: Request, status: int, code: str, msg: str) -> JSONResponse | None:
        """OpenAI's error shape on the OpenAI-compatible routes, so OpenAI clients read it.

        Returns:
            The response, or None on any other route.
        """
        if not request.url.path.startswith(openai_prefix):
            return None
        return JSONResponse(openai_routes.error_body(status, code, msg), status_code=status)

    @app.exception_handler(AppError)
    def app_error(request: Request, e: AppError) -> JSONResponse:
        if isinstance(e, modules.ModuleDisabled):
            return JSONResponse(e.body(), status_code=e.status)
        if (r := openai_error(request, e.status, e.code, e.message)) is not None:
            return r
        extra = getattr(e, "extra", None) or {}
        return JSONResponse({**extra, "error": e.code, "message": e.message}, status_code=e.status)

    @app.exception_handler(RequestValidationError)
    def validation_error(request: Request, e: RequestValidationError) -> JSONResponse:
        fields = [".".join(str(p) for p in err.get("loc", [])) for err in e.errors()][:10]
        if any("ask_rules" in f for f in fields):
            # Ask rules say why they are refused (an effect other than ask or default, say).
            from evokai.guard.ask import explain_errors

            return JSONResponse(
                {
                    "error": "ask_rules",
                    "message": explain_errors([
                        x for x in e.errors() if "ask_rules" in [str(p) for p in x.get("loc", [])]
                    ]),
                    "fields": fields,
                },
                status_code=400,
            )
        if (
            r := openai_error(request, 400, "bad_request", f"Invalid request: {fields}")
        ) is not None:
            return r
        return JSONResponse(
            {"error": "bad_request", "message": "Invalid request.", "fields": fields},
            status_code=400,
        )

    @app.exception_handler(StarletteHTTPException)
    def http_error(request: Request, e: StarletteHTTPException) -> JSONResponse:
        code = _STATUS_CODES.get(e.status_code, "error")
        if (r := openai_error(request, e.status_code, code, code.replace("_", " "))) is not None:
            return r
        return JSONResponse(
            {"error": code, "message": code.replace("_", " ")}, status_code=e.status_code
        )

    @app.exception_handler(Exception)
    def unexpected(_: Request, e: Exception) -> JSONResponse:
        logger.exception("unhandled", extra={"error_type": type(e).__name__})
        return JSONResponse(
            {"error": "internal", "message": "Something went wrong."}, status_code=500
        )

    root = APIRouter(prefix=settings.base_path.rstrip("/"))

    @root.get("/health")
    async def health() -> dict[str, bool]:
        """Liveness.

        Returns:
            ok.
        """
        return {"ok": True}

    # Route ownership (evokai.core.modules): a module that is off answers its routes 404
    # module_disabled; the core routes always answer.
    apps = [Depends(modules.require_module(modules.APPLICATIONS))]
    gateway = [Depends(modules.require_module(modules.GATEWAY))]
    for r in (
        session_routes.router,
        agui_routes.router,
        openai_routes.router,
        a2a_routes.router,
        server_routes.router,
        admin_routes.router,
        assistant_routes.router,
        assistant_routes.console,
        grants_routes.router,
        ask_routes.router,
        content_rules_routes.router,
        capability_routes.router,
        worker_routes.router,
        run_routes.router,
        eval_routes.router,
        redteam_routes.router,
        cost_routes.router,
        trace_routes.router,
        quality_routes.router,
        environment_routes.router,
        knowledge_routes.router,
        knowledge_routes.files,
        file_routes.router,
        workflow_examples.router,
        workflow_routes.admin,
        workflow_routes.server,
        workflow_routes.hooks,
        connection_routes.router,
        channel_routes.public,
        channel_routes.admin,
        shared_page_routes.public,
        shared_page_routes.admin,
        person_routes.router,
    ):
        root.include_router(r, dependencies=apps)
    for r in (
        gateway_admin_routes.router,
        gateway_admin_routes.one,
        company_skills_routes.router,
        model_rules_routes.router,
        profiles_routes.router,
        data_door_routes.router,
        gateway_routes.router,
        proxy_routes.router,
        proxy_admin_routes.router,
        ai_services_routes.router,
    ):
        root.include_router(r, dependencies=gateway)
    # Core: console sign-in and shell (its applications' routes check the module themselves),
    # modules, users and roles, the system policy, policies, security, privacy, compliance,
    # providers, the audit log and new versions.
    for r in (
        console_routes.router,
        module_routes.router,
        provider_routes.router,
        compliance_routes.router,
        security_routes.router,
        rule_set_routes.router,
        policy_routes.router,
        settings_routes.router,
        ai_use_routes.router,
        privacy_routes.router,
        sso_routes.router,
        person_routes.users,
        made_keys_routes.router,
        preferences_routes.router,
        search_routes.router,
        updates_routes.router,
    ):
        root.include_router(r)
    if not settings.desktop:  # a company's directory provisions a server, never one computer
        root.include_router(directory_routes.router)
        root.include_router(scim_routes.router)
    if settings.desktop:
        from evokai.api import desktop_routes

        root.include_router(desktop_routes.public)
        root.include_router(desktop_routes.router)
    if settings.voice_enabled:
        from evokai.api import speech_routes, voice_routes

        root.include_router(voice_routes.router, dependencies=apps)
        root.include_router(speech_routes.router, dependencies=apps)

    app.include_router(root)
    # The admin API as an MCP server, for AI agents acting with their caller's rights.
    app.state.admin_mcp = AdminMcp(app, settings)
    app.router.routes.append(Route(app.state.admin_mcp.path, app.state.admin_mcp))
    # What the gateways share, as an MCP server for people's own AI apps, and their sign-in.
    app.state.data_door = DataDoor(app, settings)
    app.router.routes.extend(app.state.data_door.routes())
    if settings.admin_ui_enabled:
        mount_console(app, settings)
    mount_shared_page(app, settings)
    setup_telemetry(
        app,
        enabled=settings.otel_enabled,
        service_name=settings.service_name,
        exporter=settings.otel_exporter,
    )
    logging.getLogger("evokai").debug("app_created")
    return app
