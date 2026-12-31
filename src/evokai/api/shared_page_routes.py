"""Agents' pages that open with a link (``evokai.shared_pages``).

| Method | Path | Who |
|---|---|---|
| POST | ``/v1/pages/view`` | who has the link: what the page shows |
| POST | ``/v1/pages/session`` | who has the link: a session token for their own conversation |
| POST | ``/v1/pages/sign-in`` | who has the link: where to sign in, when the page asks for it |
| POST | ``/v1/pages/sign-out`` | a person who signed in |
| GET | ``/v1/admin/shared-pages`` | console: the application's pages, never their links |
| POST, PATCH | ``/v1/admin/shared-pages`` | console (owner): make, change |
| DELETE | ``/v1/admin/shared-pages/{page_id}`` | console (operator): close for good |

The link's secret travels in the body of a request from the page itself, never in an address. A link
that opens nothing gets the same 404 whatever the reason.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from evokai import audit
from evokai.api.channel_routes import base_url
from evokai.api.deps import admin_app, same_origin, services
from evokai.api.server_routes import TokenRequest, mint_session
from evokai.api.sso_routes import begin
from evokai.core.errors import AppError, BadRequest, Conflict, Forbidden, NotFound
from evokai.core.security import hash_secret
from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.grants import grants_of
from evokai.i18n import is_language_tag
from evokai.identity import sso
from evokai.identity.models import AppPrincipal
from evokai.inheritance import defaults_of
from evokai.services import Services
from evokai.shared_pages import policy as shared_pages
from evokai.shared_pages import visitors

public = APIRouter(prefix="/v1/pages", tags=["shared pages"])
admin = APIRouter(prefix="/v1/admin/shared-pages", tags=["admin"])
Svc = Annotated[Services, Depends(services)]
Admin = Annotated[AppPrincipal, Depends(admin_app)]

CLOSED = "This page is not available."
MAX_OPEN = 50
"""Pages of one application whose link works."""
MAX_LOGO = 200_000
"""Characters of a logo, as a ``data:`` address."""
REQUESTS_PER_MINUTE = 60
"""Requests to these routes from one address."""
VISITORS_PER_HOUR = 60
"""New visitors from one address (a cookie thrown away makes a new visitor)."""
_LOGO = re.compile(r"data:image/(?:png|jpeg|webp|gif|svg\+xml);base64,[A-Za-z0-9+/]+={0,2}")
Colour = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


# the page itself


class Link(BaseModel):
    """The secret of a page's link."""

    link: str = Field(min_length=20, max_length=100)


class Open(Link):
    """A visitor's conversation."""

    conversationId: str | None = Field(default=None, max_length=64)
    """The visitor's conversation to go on with (another's, or a deleted one, starts a new one)."""
    locale: str | None = Field(default=None, max_length=35)
    """The browser's language: the agent answers in it."""


async def _opened(request: Request, svc: Services, link: str) -> tuple[m.SharedPage, Any]:
    """The page a link opens, with its application.

    Returns:
        Both.

    Raises:
        Forbidden: Another site's page asked (403 ``origin``).
        AppError: Too many requests from this address (429 ``rate_limited``).
        NotFound: The link opens nothing now (404 ``page_closed``).
    """
    origin = request.headers.get("origin")
    if origin and not same_origin(request, origin):
        raise Forbidden("Origin not allowed.", code="origin")
    if not await svc.auth.count(f"page:requests:{_address(request)}", REQUESTS_PER_MINUTE, 60):
        raise AppError("Too many requests. Try again in a minute.", code="rate_limited", status=429)
    page = await svc.store.shared_pages.by_secret(hash_secret(link))
    app = await svc.store.applications.get(page.application_id) if page else None
    if page is None or app is None or app.status != "active" or app.system:
        raise NotFound(CLOSED, code="page_closed")
    grants = await grants_of(svc.store, app)
    if not (grants.channel("page") and grants.channel("browser") and grants.storage("evokai")):
        raise NotFound(CLOSED, code="page_closed")
    try:
        agent = await svc.agents.active(app.id, page.agent)
    except AppError as e:
        raise NotFound(CLOSED, code="page_closed") from e
    if "browser" not in agent.channels:
        raise NotFound(CLOSED, code="page_closed")
    return page, app


def _address(request: Request) -> str:
    return shared_pages.network(request.client.host if request.client else None)


@public.post("/view")
async def view_page(body: Link, request: Request, svc: Svc) -> dict[str, Any]:
    """What a page shows before anybody writes.

    Returns:
        id, title, welcome, look, noticeUrl, locale (the application's) and signIn: null, or its
        button's label and whether the person is signed in.
    """
    page, app = await _opened(request, svc, body.link)
    sign_in = None
    if page.sign_in:
        cfg, _ = await sso.configured(svc.store, svc.settings, svc.keyring)
        who = await visitors.current(request, svc, page)
        sign_in = {"label": cfg.label if cfg else None, "signedIn": who is not None}
    return {
        "id": page.id,
        "title": page.title,
        "welcome": page.welcome,
        "look": page.look or {},
        "noticeUrl": page.notice_url,
        "locale": defaults_of(app).get("locale"),
        "signIn": sign_in,
    }


@public.post("/session")
async def open_session(
    body: Open, request: Request, response: Response, svc: Svc
) -> dict[str, Any]:
    """A session token for the visitor's own conversation with the page's agent.

    Returns:
        token, expiresAt, conversationId, suggestions, and ``restarted`` when the conversation
        asked for is not there for this visitor (a new one then).

    Raises:
        AppError: The person must sign in (401 ``sign_in``), or too many new visitors come from
            this address (429 ``rate_limited``).
        NotFound: The page's agent is gone.
        Conflict: The page's agent has no model yet.
    """
    page, app = await _opened(request, svc, body.link)
    who = await visitors.current(request, svc, page)
    if who is None:
        if page.sign_in:
            raise AppError("Sign in to use this page.", code="sign_in", status=401)
        if not await svc.auth.count(f"page:visitors:{_address(request)}", VISITORS_PER_HOUR, 3_600):
            raise AppError("Too many requests. Try again later.", code="rate_limited", status=429)
        who = visitors.new_guest(page)
        visitors.remember(request, response, svc, page, who)
    left = None
    if page.expires_at is not None:
        left = max(30, int((_utc(page.expires_at) - utcnow()).total_seconds()))
    ttl = min(
        left or svc.settings.session_token_default_ttl, svc.settings.session_token_default_ttl
    )
    locale = body.locale if body.locale and is_language_tag(body.locale) else None

    async def mint(conversation: str | None) -> dict[str, Any]:
        token = TokenRequest(
            subject=who.subject,
            agent=page.agent,
            conversationId=conversation,
            tags=["evokai:page"],
            storageMode="evokai",  # nobody else keeps a page's conversations
            voiceEngine="browser" if grants.voice("browser") else None,
            ttlSeconds=ttl,
            locale=locale,
        )
        caller = AppPrincipal(
            application_id=app.id, kind="srv", key_id="shared-page", actor=f"page:{page.id}"
        )
        return await mint_session(token, svc, caller, {"pge": page.id, "gst": who.guest})

    grants = await grants_of(svc.store, app)
    restarted = False
    try:
        minted = await mint(body.conversationId)
    except (NotFound, Conflict) as e:
        if not body.conversationId or e.code not in {"unknown_conversation", "closed"}:
            raise
        restarted = True
        minted = await mint(None)
    return {
        "token": minted["token"],
        "expiresAt": minted["expiresAt"],
        "conversationId": minted["conversationId"],
        "restarted": restarted,
    }


@public.post("/sign-in")
async def sign_in(body: Link, request: Request, svc: Svc) -> Response:
    """Where the browser signs in (the console's single sign-on).

    Returns:
        url, with the sign-in's state in a short encrypted cookie.

    Raises:
        Conflict: The page asks for no sign-in, or the provider is not there (409 ``sign_in``).
    """
    page, _ = await _opened(request, svc, body.link)
    cfg, _ = await sso.configured(svc.store, svc.settings, svc.keyring)
    if cfg is None or not page.sign_in:
        raise Conflict("Sign-in is not available.", code="sign_in")
    try:
        redirect = await begin(request, svc, cfg, page=body.link)
    except sso.SsoError as e:
        raise Conflict("Sign-in is not available.", code="sign_in") from e
    response = JSONResponse({"url": redirect.headers["location"]})
    for name, value in redirect.raw_headers:
        if name == b"set-cookie":
            response.raw_headers.append((name, value))
    return response


@public.post("/sign-out", status_code=204)
async def sign_out(body: Link, request: Request, svc: Svc) -> Response:
    """Forget the visitor of this browser.

    Returns:
        Nothing.
    """
    page, _ = await _opened(request, svc, body.link)
    response = Response(status_code=204)
    await visitors.forget(request, response, svc, page)
    return response


# the console


class Look(BaseModel):
    """The application's look on its page."""

    model_config = ConfigDict(extra="forbid")

    brand: Colour | None = None
    accent: Colour | None = None
    scheme: Literal["auto", "light", "dark"] = "auto"
    logo: str | None = Field(default=None, max_length=MAX_LOGO)
    """An image as a ``data:`` address: the page loads nothing from another site."""

    @field_validator("logo")
    @classmethod
    def _image(cls, v: str | None) -> str | None:
        if v and not _LOGO.fullmatch(v):
            raise ValueError("a logo is a PNG, JPEG, WebP, GIF or SVG image as a data: address")
        return v or None


class PageSettings(BaseModel):
    """What an owner decides of a page; in a change, what is left out stays."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="", max_length=80)
    welcome: str = Field(default="", max_length=600)
    look: Look = Field(default_factory=Look)
    noticeUrl: str | None = Field(default=None, max_length=500, pattern=r"^https://[^\s\"'<>\\]+$")
    signIn: bool = False
    changes: bool = False
    """Visitors may use the agent's tools that change data (each call asks them to confirm)."""
    messagesPerVisitor: int = Field(default=20, ge=1, le=500)
    """In an hour."""
    messagesPerAddress: int = Field(default=100, ge=1, le=100_000)
    """In a day, of the visitors behind one network address together (not of who signed in)."""
    messagesPerDay: int = Field(default=500, ge=1, le=100_000)
    """Of all the visitors together."""
    expiresAt: AwareDatetime | None = None


class PageCreate(PageSettings):
    """A new page for one agent."""

    agent: str = Field(min_length=1, max_length=80)


COLUMNS = {
    "title": "title",
    "welcome": "welcome",
    "look": "look",
    "noticeUrl": "notice_url",
    "signIn": "sign_in",
    "changes": "changes",
    "messagesPerVisitor": "visitor_hourly",
    "messagesPerAddress": "address_daily",
    "messagesPerDay": "daily",
    "expiresAt": "expires_at",
}


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=utcnow().tzinfo)


def _row(p: m.SharedPage) -> dict[str, Any]:
    over = p.expires_at is not None and _utc(p.expires_at) <= utcnow()
    return {
        "id": p.id,
        "agent": p.agent,
        "status": "revoked" if p.revoked_at else "expired" if over else "open",
        "title": p.title,
        "welcome": p.welcome,
        "look": p.look or {},
        "noticeUrl": p.notice_url,
        "signIn": p.sign_in,
        "changes": p.changes,
        "messagesPerVisitor": p.visitor_hourly,
        "messagesPerAddress": p.address_daily,
        "messagesPerDay": p.daily,
        "expiresAt": _utc(p.expires_at).isoformat() if p.expires_at else None,
        "revokedAt": _utc(p.revoked_at).isoformat() if p.revoked_at else None,
        "createdAt": _utc(p.created_at).isoformat(),
        "createdBy": p.created_by,
    }


def _audited(p: m.SharedPage) -> dict[str, Any]:
    """A page for the audit log: its logo is only said to be there.

    Returns:
        The page.
    """
    row = _row(p)
    look = row["look"]
    return {**row, "look": {**look, "logo": bool(look.get("logo"))}}


async def _check(svc: Services, values: dict[str, Any]) -> None:
    """Refuse a page nobody could open.

    Raises:
        BadRequest: An end in the past (400 ``expired``), or a sign-in without a provider (400
            ``no_sso``).
    """
    if (end := values.get("expires_at")) is not None and end <= utcnow() + timedelta(minutes=1):
        raise BadRequest("The page would already be over.", code="expired")
    if values.get("sign_in"):
        cfg, _ = await sso.configured(svc.store, svc.settings, svc.keyring)
        if cfg is None:
            raise BadRequest("Single sign-on is not configured.", code="no_sso")


@admin.get("")
async def list_pages(svc: Svc, a: Admin) -> dict[str, Any]:
    """The application's shared pages, newest first. A link is shown only when it is made.

    Returns:
        items, granted (the ``page`` channel) and sso (whether people can be asked to sign in).

    Raises:
        NotFound: The application is gone.
    """
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    cfg, _ = await sso.configured(svc.store, svc.settings, svc.keyring)
    return {
        "items": [_row(p) for p in await svc.store.shared_pages.all(app.id)],
        "granted": (await grants_of(svc.store, app)).channel("page"),
        "sso": cfg is not None,
    }


@admin.post("", status_code=201)
async def create_page(body: PageCreate, svc: Svc, a: Admin, request: Request) -> dict[str, Any]:
    """Share an agent with a link (owner). The link is in this answer only.

    Returns:
        The page, and url.

    Raises:
        NotFound: Unknown agent.
        Forbidden: The console assistant asked: a person shares a page (403 ``person``); shared
            pages are not granted (403 ``channel_not_granted``); the application is a system one or
            the agent takes no browser sessions (403 ``channel``).
        Conflict: Too many open pages (409 ``too_many``), or the application may not keep
            conversations in Evokai (409 ``storage``).
    """
    if a.via:
        raise Forbidden("A person shares an agent's page in the console.", code="person")
    app = await svc.store.applications.get(a.application_id)
    if app is None:
        raise NotFound()
    agent = await svc.agents.active(app.id, body.agent)
    if app.system or "browser" not in agent.channels:
        raise Forbidden("This agent cannot be shared with a link.", code="channel")
    grants = await grants_of(svc.store, app)
    if not grants.channel("page"):
        raise Forbidden("Shared pages are not granted.", code="channel_not_granted")
    if not grants.storage("evokai"):
        raise Conflict("A page's conversations are kept in Evokai: grant it.", code="storage")
    rows = await svc.store.shared_pages.all(app.id)
    if sum(_row(p)["status"] == "open" for p in rows) >= MAX_OPEN:
        raise Conflict(f"At most {MAX_OPEN} open pages.", code="too_many")
    values = _values(body, set(COLUMNS))
    await _check(svc, values)
    secret = secrets.token_urlsafe(32)
    page = await svc.store.shared_pages.add(
        m.SharedPage(
            application_id=app.id,
            agent=agent.name,
            token_hash=hash_secret(secret),
            created_by=a.actor[:200],
            created_at=utcnow(),
            **{**values, "title": body.title.strip() or agent.name},
        )
    )
    await audit.record(request, a, "page.create", target=page.id, after=_audited(page))
    return {**_row(page), "url": f"{base_url(request, svc)}/p/#{secret}"}


def _values(body: PageSettings, names: set[str]) -> dict[str, Any]:
    out = {COLUMNS[k]: getattr(body, k) for k in names if k in COLUMNS}
    if "look" in out:
        out["look"] = body.look.model_dump(exclude_none=True)
    return out


async def _mine(svc: Services, a: AppPrincipal, page_id: str) -> m.SharedPage:
    page = await svc.store.shared_pages.get(a.application_id, page_id)
    if page is None or page.revoked_at is not None:
        raise NotFound("Unknown page.", code="unknown_page")
    return page


@admin.patch("/{page_id}")
async def change_page(
    page_id: str, body: PageSettings, svc: Svc, a: Admin, request: Request
) -> dict[str, Any]:
    """Change a page (owner); its link stays the same.

    Returns:
        The page.

    Raises:
        Forbidden: The console assistant asked (403 ``person``).
    """
    if a.via:
        raise Forbidden("A person changes an agent's page in the console.", code="person")
    before = await _mine(svc, a, page_id)
    values = _values(body, body.model_fields_set)
    if "title" in values:
        values["title"] = body.title.strip() or before.agent
    await _check(svc, values)
    if values:
        await svc.store.shared_pages.update(a.application_id, page_id, values)
        await svc.auth.forget_pages()
    after = await _mine(svc, a, page_id)
    await audit.record(
        request, a, "page.update", target=page_id, before=_audited(before), after=_audited(after)
    )
    return _row(after)


@admin.delete("/{page_id}", status_code=204)
async def revoke_page(page_id: str, svc: Svc, a: Admin, request: Request) -> None:
    """Close a page for good: its link and every session opened from it stop working at once."""
    page = await _mine(svc, a, page_id)
    await svc.store.shared_pages.update(a.application_id, page_id, {"revoked_at": utcnow()})
    await svc.auth.forget_pages()
    await audit.record(request, a, "page.revoke", target=page_id, before=_audited(page))
