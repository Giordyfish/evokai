"""Authentication of applications (API keys) and sessions (tokens)."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from datetime import UTC
from typing import Any

from evokai.core.errors import Forbidden, Unauthorized
from evokai.core.security import (
    GATEWAY_KIND,
    Keyring,
    SessionClaims,
    parse_gateway_key,
    parse_key,
    secret_matches,
)
from evokai.core.shared import MemoryState, SharedState
from evokai.core.util import TtlCache
from evokai.db.models import Application
from evokai.db.repositories import APPLICATION, GATEWAY, Store
from evokai.environments import enter
from evokai.identity import console, sso
from evokai.identity.models import AppPrincipal, GatewayPerson, SessionPrincipal
from evokai.privacy import revoked_at, subject_key
from evokai.shared_pages import policy as shared_pages

EPOCH_KEY = "auth:epoch"
"""A counter every instance reads: it moves when a key is revoked or a console user changes, and
each instance then drops its cache of verified keys and users."""
EPOCH_CHECK_EVERY = 1.0
"""Seconds an instance trusts its last reading of the epoch."""


class Authenticator:
    """Verifies API keys (with a short cache of verified keys) and session tokens.

    The caches are per instance; what must be the same everywhere goes through the shared state:
    request counters, a subject's sign-out (read on every session request) and the epoch that
    tells every instance to forget its verified keys.
    """

    def __init__(
        self,
        store: Store,
        keyring: Keyring,
        shared: SharedState | None = None,
        *,
        revocation_ttl: int = 1_200,
        settings: Any = None,
    ) -> None:
        """Create the authenticator.

        Args:
            store: Repositories.
            keyring: Signing keys.
            shared: State shared by the instances (this process's memory by default).
            revocation_ttl: How long a sign-out is kept in the shared state (the longest token
                life plus a margin).
            settings: The service's: the operator key and the sign-in provider of now.
        """
        self.store = store
        self.keyring = keyring
        self.shared: SharedState = shared or MemoryState()
        self.revocation_ttl = revocation_ttl
        self.settings = settings
        self._keys: TtlCache[str, AppPrincipal] = TtlCache(max_items=1_000, ttl_seconds=30)
        self._alive: TtlCache[str, bool] = TtlCache(max_items=1_000, ttl_seconds=30)
        self._gateway_keys: TtlCache[str, GatewayPerson] = TtlCache(max_items=2_000, ttl_seconds=30)
        self._pages: TtlCache[str, tuple[str, bool]] = TtlCache(max_items=1_000, ttl_seconds=30)
        self._revoked: TtlCache[str, float] = TtlCache(max_items=10_000, ttl_seconds=5)
        self.announce: Callable[[], None] | None = None
        """Tells the other instances at once that a key or a user changed."""
        self._epoch: str | None = None
        self._epoch_read = 0.0
        self.clock: Callable[[], float] = time.time
        """The wall clock that fixed rate windows are cut on (tests pin it to stay in a window)."""

    async def _sync(self) -> None:
        """Drop the caches of verified keys and users when another instance revoked something."""
        now = time.monotonic()
        if now - self._epoch_read < EPOCH_CHECK_EVERY:
            return
        self._epoch_read = now
        epoch = await self.shared.get(EPOCH_KEY)
        if epoch != self._epoch:
            self._epoch = epoch
            self._keys.clear()
            self._alive.clear()
            self._gateway_keys.clear()
            self._pages.clear()

    async def _bump(self) -> None:
        """Tell every instance to re-read keys and users: at once, or at its next check."""
        await self.shared.incr(EPOCH_KEY, 86_400 * 30)
        self._epoch_read = 0.0
        if self.announce is not None:
            self.announce()

    def drop(self) -> None:
        """Re-read keys and users on this instance (another one changed them)."""
        self._keys.clear()
        self._alive.clear()
        self._gateway_keys.clear()
        self._pages.clear()

    async def application(self, presented: str, *, admin: bool = False) -> AppPrincipal:
        """Authenticate an application key.

        Args:
            presented: The bearer value.
            admin: Require an admin key.

        Returns:
            The application principal.

        Raises:
            Unauthorized: Unknown, revoked or malformed key.
            Forbidden: A server key used where an admin key is required.
        """
        await self._sync()
        hit = self._keys.get(presented)
        if hit is None:
            parsed = parse_key(presented)
            if not parsed:
                raise Unauthorized("Invalid key.", code="key")
            kind, prefix, secret = parsed
            row = await self.store.applications.key_by_prefix(prefix)
            if not row or row.kind != kind or not secret_matches(secret, row.secret_hash):
                raise Unauthorized("Invalid key.", code="key")
            app = await self.store.applications.get(row.application_id)
            # A gateway's row never answers to an application key (it has none, by design).
            if not app or app.status != "active" or app.kind != APPLICATION:
                raise Unauthorized("Application not active.", code="application")
            hit = AppPrincipal(
                application_id=row.application_id,
                kind=row.kind,
                key_id=row.id,
                actor=f"key:{row.prefix}",
            )
            self._keys.set(presented, hit)
            await self.store.applications.touch_key(row.id)
        if admin and hit.kind != "adm":
            raise Forbidden("An admin key is required.", code="admin_key")
        return hit

    async def gateway(self, presented: str) -> GatewayPerson:
        """Authenticate a person's gateway key (``evk_gw_...``), cached like application keys.

        Args:
            presented: The ``x-evokai-key`` header's value.

        Returns:
            The person and their gateway.

        Raises:
            Unauthorized: A missing, malformed, unknown or revoked key (``key``), or a gateway that
                is not active (``gateway``).
        """
        await self._sync()
        hit = self._gateway_keys.get(presented)
        if hit is None:
            parsed = parse_gateway_key(presented)
            if not parsed:
                raise Unauthorized("Invalid gateway key.", code="key")
            prefix, secret = parsed
            row = await self.store.applications.key_by_prefix(prefix)
            if not row or row.kind != GATEWAY_KIND or not secret_matches(secret, row.secret_hash):
                raise Unauthorized("Invalid gateway key.", code="key")
            app = await self.store.applications.get(row.application_id)
            if not app or app.kind != GATEWAY or app.status != "active":
                raise Unauthorized("This gateway is not active.", code="gateway")
            hit = GatewayPerson.of(row)
            self._gateway_keys.set(presented, hit)
            await self.store.applications.touch_key(row.id)
        return hit

    async def _revoked_at(self, application_id: str, subject: str) -> float:
        """When the subject's sessions were last revoked (cached for a few seconds).

        Returns:
            Epoch seconds, 0 when never.
        """
        key = subject_key(self.keyring.hash_key, application_id, subject)
        shared = await self.shared.get(f"auth:revoked:{key[:40]}")
        hit = self._revoked.get(key)
        if hit is None:
            at = await revoked_at(self.store, application_id, key)
            hit = (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp() if at else 0.0
            self._revoked.set(key, hit)
        return max(hit, float(shared or 0))

    async def revoked(self, application_id: str, subject: str, issued_at: float) -> bool:
        """Whether what a subject was given at a moment ended with their sessions.

        Returns:
            True when their sessions were revoked at that moment or later.
        """
        return issued_at <= await self._revoked_at(application_id, subject)

    async def user_active(self, user_id: str) -> bool:
        """Whether a single sign-on console user may be in the console (cached briefly).

        Not one an owner disabled, nor one the company's directory deactivated, nor one whom a
        provider other than the one configured now vouched for.

        Returns:
            True for an active user.
        """
        await self._sync()
        hit = self._alive.get(f"user:{user_id}")
        if hit is None:
            user = await self.store.console_users.get(user_id) if user_id else None
            hit = bool(
                user
                and not user.disabled
                and await self.store.directory.allows(user.directory_id)
                and await self._vouched_now(user.issuer)
            )
            self._alive.set(f"user:{user_id}", hit)
        return hit

    async def _vouched_now(self, issuer: str) -> bool:
        if self.settings is None:
            return True
        cfg, _ = await sso.configured(self.store, self.settings, self.keyring)
        return cfg is not None and cfg.issuer == issuer

    async def console_alive(self, reference: str) -> bool:
        """Whether the console login a session was opened from still stands.

        Args:
            reference: How the session names it (``console.reference``).

        Returns:
            False once its user is out, or its key was revoked or changed.
        """
        kind, _, rest = reference.partition(":")
        if not rest:
            return await self.user_active(reference)
        key, _, application_id = rest.partition(":")
        if kind == "op":
            return console.operator_current(
                self.keyring, getattr(self.settings, "operator_key", None), key
            )
        # A login of before the keys were written in it names none.
        return not key or await self.key_alive(key, application_id)

    async def _page_open(self, claims: SessionClaims) -> bool:
        """Whether the shared page a session came from still lets it in (cached briefly).

        Returns:
            True while its link is valid, and for a visitor while it asks for no sign-in; False
            for a subject who is not of this page.
        """
        if not shared_pages.owns(claims):
            return False
        await self._sync()
        page_id = claims.page or ""
        hit = self._pages.get(page_id)
        if hit is None:
            page = await self.store.shared_pages.live(page_id)
            hit = (page.application_id, page.sign_in) if page is not None else ("", True)
            self._pages.set(page_id, hit)
        application_id, sign_in = hit
        return application_id == claims.application_id and not (sign_in and claims.guest)

    async def forget_pages(self) -> None:
        """A shared page changed: every instance reads it again before its next request."""
        self._pages.clear()
        await self._bump()

    async def left(self, email: str) -> bool:
        """Whether the company's directory deactivated who has this e-mail (cached briefly).

        Returns:
            True when it did.
        """
        await self._sync()
        hit = self._alive.get(f"left:{email}")
        if hit is None:
            row = await self.store.directory.known((), email, self.keyring.hash_key)
            hit = row is not None and not row.active
            self._alive.set(f"left:{email}", hit)
        return hit

    async def forget_user(self, user_id: str) -> None:
        """Re-read a console user's state at once, on every instance (disabled or signed in)."""
        self._alive.pop(f"user:{user_id}")
        await self._bump()

    async def forget_revocation(self, application_id: str, subject: str) -> None:
        """A subject's sessions were revoked now: every instance refuses their tokens at once."""
        key = subject_key(self.keyring.hash_key, application_id, subject)
        self._revoked.pop(key)
        await self.shared.set(
            f"auth:revoked:{key[:40]}", str(time.time()), float(self.revocation_ttl)
        )

    async def count(self, key: str, limit: int, window_seconds: int) -> bool:
        """Count a request in a fixed window (every instance together); whether it is within.

        Returns:
            True while the window's count is at most ``limit``.
        """
        digest = hashlib.sha256(key.encode()).hexdigest()[:32]
        bucket = f"auth:rate:{digest}:{int(self.clock() // window_seconds)}"
        n = await self.shared.incr(bucket, window_seconds * 2)
        return n <= limit

    async def forget_cached_keys(self) -> None:
        """Drop the verified-key cache, on every instance (after a revocation)."""
        self._keys.clear()
        self._alive.clear()
        self._gateway_keys.clear()
        await self._bump()

    async def key_alive(self, key_id: str, application_id: str) -> bool:
        """Whether a key (by id) is still valid for its application (cached for a few seconds).

        Returns:
            True when the key exists, is not revoked and belongs to the application.
        """
        await self._sync()
        seen = f"{key_id}:{application_id}"
        hit = self._alive.get(seen)
        if hit is None:
            row = await self.store.applications.key(key_id)
            hit = bool(row and row.revoked_at is None and row.application_id == application_id)
            self._alive.set(seen, hit)
        return hit

    async def session(self, token: str) -> SessionPrincipal:
        """Authenticate a session token.

        Args:
            token: The bearer JWT.

        Returns:
            The session principal (with the application's allowed origins).
        """
        claims = self.keyring.verify(token)
        app = await self.standing(claims)
        enter(claims.environment)
        return SessionPrincipal(claims=claims, origins=list(app.allowed_origins or []), app=app)

    async def standing(self, claims: SessionClaims) -> Application:
        """Whether a session may go on (what a connection that outlives its request asks again).

        Args:
            claims: The verified claims; their expiry is the caller's to check.

        Returns:
            The application, as it is now.

        Raises:
            Unauthorized: The application is not active, the user may not be in the console, the
                subject's sessions were revoked, or the page is no longer shared.
        """
        app = await self.store.applications.get(claims.application_id)
        if not app or app.status != "active" or app.kind != APPLICATION:
            raise Unauthorized("Application not active.", code="application")
        if claims.console_user and not await self.console_alive(claims.console_user):
            raise Unauthorized("Session revoked.", code="token")
        if await self.revoked(claims.application_id, claims.subject, claims.issued_at):
            raise Unauthorized("Session revoked.", code="token")
        if claims.page and not await self._page_open(claims):
            raise Unauthorized("This page is no longer shared.", code="page")
        return app


def bearer(authorization: str | None) -> str | None:
    """Extract a bearer value.

    Args:
        authorization: The Authorization header.

    Returns:
        The token, or None.
    """
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return None
