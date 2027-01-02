"""Who opens a shared page: a visitor with a random identity, or a person who signed in.

The identity is a signed cookie of one page, HttpOnly and only sent to the pages' own routes. It
lasts for the browser's session and a day at most: the next person at a shared computer starts
over.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import jwt
from fastapi import Request
from fastapi.responses import RedirectResponse, Response

from evokai import audit
from evokai.core.security import hash_secret
from evokai.db import models as m
from evokai.identity import provisioning, sso
from evokai.shared_pages import policy

if TYPE_CHECKING:
    from evokai.services import Services

ISSUER = "evokai-page"
GUEST_SECONDS = 86_400
PERSON_SECONDS = 8 * 3_600


@dataclass(frozen=True)
class Visitor:
    """Who a page's session is for."""

    subject: str
    guest: bool
    id: str
    until: int


def _base(svc: Services) -> str:
    return svc.settings.base_path.rstrip("/")


def _cookie(page: m.SharedPage) -> str:
    return f"evokai_page_{page.id.replace('-', '')[:12]}"


def _ended(jti: str) -> str:
    return f"page:ended:{jti}"


async def current(request: Request, svc: Services, page: m.SharedPage) -> Visitor | None:
    """The visitor a request's cookie names, for this page.

    Returns:
        The visitor; None without a valid cookie, for a visitor of before the page asked to sign
        in, and for one whose sessions were revoked (an erase, a sign-out everywhere).
    """
    value = request.cookies.get(_cookie(page))
    if not value:
        return None
    try:
        p = svc.keyring.unsign(
            value,
            issuer=ISSUER,
            audience=page.id,
            options={"require": ["exp", "jti", "sub", "aud", "ims"]},
        )
    except jwt.PyJWTError:
        return None
    guest = p.get("gst") is not False
    if (guest and page.sign_in) or await svc.shared.get(_ended(str(p["jti"]))) is not None:
        return None
    if await svc.auth.revoked(page.application_id, str(p["sub"]), int(p["ims"]) / 1000):
        return None
    return Visitor(str(p["sub"]), guest, str(p["jti"]), int(p["exp"]))


def new_guest(page: m.SharedPage) -> Visitor:
    """A visitor of a page nobody has met.

    Returns:
        The visitor.
    """
    until = int(time.time()) + GUEST_SECONDS
    subject = policy.subject(page.id, f"visitor:{secrets.token_hex(16)}")
    return Visitor(subject, True, secrets.token_hex(16), until)


def remember(
    request: Request, response: Response, svc: Services, page: m.SharedPage, who: Visitor
) -> None:
    """Give the browser its visitor's cookie."""
    payload = {
        "iss": ISSUER,
        "aud": page.id,
        "sub": who.subject,
        "gst": who.guest,
        "jti": who.id,
        "ims": int(time.time() * 1000),
        "exp": who.until,
    }
    response.set_cookie(
        _cookie(page),
        svc.keyring.sign(payload),
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https" or svc.settings.production,
        path=f"{_base(svc)}/v1/pages",
    )


async def forget(request: Request, response: Response, svc: Services, page: m.SharedPage) -> None:
    """End the visitor's cookie: a copy of it is worth nothing either."""
    who = await current(request, svc, page)
    if who is not None:
        await svc.shared.set(_ended(who.id), "1", max(1, who.until - int(time.time())))
    response.delete_cookie(_cookie(page), path=f"{_base(svc)}/v1/pages")


def back(svc: Services, secret: str, error: str | None = None) -> RedirectResponse:
    """Back to the page after a sign-in, with why it was refused.

    Returns:
        The redirect.
    """
    query = f"?error={error}" if error else ""
    return RedirectResponse(f"{_base(svc)}/p/{query}#{secret}", status_code=302)


async def returned(
    request: Request, svc: Services, cfg: sso.SsoConfig, claims: dict[str, Any], secret: str
) -> Response:
    """A visitor back from the identity provider (its ID token already verified).

    Args:
        request: The provider's redirect.
        svc: The services.
        cfg: The provider.
        claims: The ID token's claims.
        secret: The secret of the page's link, from the sign-in's own encrypted cookie.

    Returns:
        The way back to the page, with the person's cookie.

    Raises:
        SsoError: The provider does not vouch for the e-mail, it is not allowed, the directory
            does not let them in, or the page was closed in the meantime.
    """
    email = sso.verified_email(cfg, claims)
    page = await svc.store.shared_pages.by_secret(hash_secret(secret))
    if page is None or not page.sign_in:
        raise sso.SsoError("page_closed")
    # Who the company's directory let go, or does not know, is no visitor either.
    await provisioning.admit(svc, claims, console=False)
    until = int(time.time()) + PERSON_SECONDS
    who = Visitor(policy.subject(page.id, email), False, secrets.token_hex(16), until)
    response = back(svc, secret)
    remember(request, response, svc, page, who)
    await audit.record(
        request,
        None,
        "page.login",
        application_id=page.application_id,
        target=page.id,
    )
    return response
