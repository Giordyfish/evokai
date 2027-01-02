"""Whether a request comes with a key that opens something, asked before its body is read.

A route reads and parses its body before it checks who sends it. ``api.hardening`` therefore lets a
body grow past a small size only once this says yes. It gives no access to anything: the route
checks the same key again, in full, for what it does.
"""

from __future__ import annotations

from http.cookies import CookieError, SimpleCookie
from typing import Any

import jwt

from evokai.api.deps import login_alive
from evokai.assistant import delegation
from evokai.core.errors import AppError
from evokai.core.security import parse_desktop_key
from evokai.gateway.tools import KEY_HEADER
from evokai.identity import console
from evokai.identity.auth import bearer


async def vouched(svc: Any, headers: dict[str, str]) -> bool:
    """Whether the request's key, token or console sign-in is a live one.

    Args:
        svc: Services.
        headers: The request's headers, by their names in lower case.

    Returns:
        True when it is; False for none, and for one that does not check.
    """
    try:
        if key := headers.get(KEY_HEADER):
            return await _gateway(svc, key)
        if token := bearer(headers.get("authorization")):
            return await _bearer(svc, token, headers)
        return await _signed_in(svc, headers.get("cookie", ""))
    except (AppError, jwt.PyJWTError):
        return False


async def _gateway(svc: Any, key: str) -> bool:
    if parse_desktop_key(key) is None:
        await svc.auth.gateway(key)
    else:
        await svc.store.desktops.person(key)
    return True


async def _bearer(svc: Any, token: str, headers: dict[str, str]) -> bool:
    if console.is_operator_key(token, svc.settings.operator_key):
        return True
    if delegation.is_delegation(token):
        await delegation.principal(svc, token, headers.get(console.APPLICATION_HEADER))
        return True
    for check in (svc.auth.application, svc.auth.session):
        try:
            await check(token)
        except (AppError, jwt.PyJWTError):
            continue
        return True
    svc.keyring.verify_worker(token)
    return True


async def _signed_in(svc: Any, cookies: str) -> bool:
    try:
        held = SimpleCookie(cookies).get(console.COOKIE)
    except CookieError:
        return False
    return held is not None and await login_alive(svc, console.read(svc.keyring, held.value))
