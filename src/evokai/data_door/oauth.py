"""The sign-in of the AI apps that cannot send a key: OAuth 2.1, as the MCP specification asks.

Evokai is its own authorization server, for one resource only (the data door) and one scope. The
library's handlers read the token and registration requests (``mcp.server.auth``) and check PKCE;
this module keeps the rows and adds what they leave to a server: a code is used once, a refresh
token is replaced each time and a second use ends the connection, a token is worth something only
at the address it was made for and only while the person's gateway key is. Codes and tokens are kept
as hashes; an app's secret is not kept at all, it is derived from its id.

An app registers itself (RFC 7591) or is known by a document at its own address (a client id
metadata document, fetched by ``fastmcp`` with its protections against private addresses). Either
way it is a stranger: only what a signed-in person allows on the page gives it anything.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

from fastmcp.server.auth.cimd import CIMDFetcher, CIMDFetchError, CIMDValidationError
from fastmcp.server.auth.redirect_validation import is_loopback_host
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenErrorResponse, TokenHandler
from mcp.server.auth.json_response import PydanticJSONResponse
from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator
from mcp.server.auth.provider import (
    AuthorizationCode,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.server.auth.routes import cors_middleware
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.shared.auth import (
    OAuthClientInformationFull,
    OAuthMetadata,
    OAuthToken,
    ProtectedResourceMetadata,
)
from pydantic import AnyHttpUrl, AnyUrl
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from evokai.core.util import TtlCache, new_id, utcnow
from evokai.data_door.store import connection_of
from evokai.db import models as m
from evokai.shared_pages.policy import network

if TYPE_CHECKING:
    from evokai.data_door.server import DataDoor

log = logging.getLogger("evokai.data")

SCOPE = "data"
"""The only scope: what a person gets is what their gateway shares, whatever an app asks for."""
RESOURCE_METADATA = "/.well-known/oauth-protected-resource"
SERVER_METADATA = "/.well-known/oauth-authorization-server"
OPENID_METADATA = "/.well-known/openid-configuration"
"""Not an OpenID provider: some apps look for the same document here."""

CODE_TTL = timedelta(minutes=2)
ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=30)
"""A connection not used for this long is over."""

PUBLIC, WITH_SECRET = "none", "client_secret_post"
"""How an app proves itself: PKCE alone, or a secret in the form too."""
GRANTS = ("authorization_code", "refresh_token")
MAX_REDIRECTS = 10
MAX_URI = 1_000
REGISTRATIONS = 30
"""Registrations from one network (``network``) in ten minutes."""
UNUSED = 5_000
"""Registered apps nobody connected that are kept: past them the oldest ones go, so a flood of
registrations fills nothing and stops nobody."""
DOCUMENTS = 20
"""Client documents fetched in a minute for one person."""
DOCUMENTS_ALL = 300
"""Client documents fetched in a minute for everybody."""
PROGRAMS = frozenset({
    "antigravity",
    "claude",
    "codex",
    "cursor",
    "goose",
    "jetbrains",
    "kiro",
    "lmstudio",
    "msty",
    "raycast",
    "trae",
    "vscode",
    "vscode-insiders",
    "vscodium",
    "warp",
    "windsurf",
    "zed",
})
"""Schemes of AI programs that are one plain word. Any other program's scheme is its own domain
turned around (``com.example.app``), as RFC 8252 asks: a plain word may be a browser's, which
opens the address written after it."""
NOT_APPS = frozenset({
    "about",
    "blob",
    "chrome",
    "chrome-extension",
    "data",
    "file",
    "filesystem",
    "ftp",
    "intent",
    "javascript",
    "mailto",
    "resource",
    "sms",
    "tel",
    "vbscript",
    "view-source",
    "ws",
    "wss",
})
"""Schemes a sign-in never goes back to."""


def digest(token: str) -> str:
    """What is kept of a code or a token.

    Returns:
        Its SHA-256.
    """
    return hashlib.sha256(token.encode()).hexdigest()


def redirect_ok(uri: str) -> bool:
    """Whether an app may ask for its sign-in to go back to an address.

    HTTPS; plain HTTP only on the person's own computer; or a program's own scheme (``PROGRAMS``,
    or a domain turned around). No wildcard, no fragment, no name before the host.

    Returns:
        True when it may.
    """
    if len(uri) > MAX_URI or "*" in uri or "#" in uri or "\\" in uri:
        return False
    try:
        parts = urlsplit(uri)
        host = parts.hostname
    except ValueError:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    if parts.scheme == "https":
        return bool(host)
    if parts.scheme == "http":
        return is_loopback_host(host)
    if parts.scheme in NOT_APPS:
        return False
    turned = re.fullmatch(r"[a-z][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+", parts.scheme)
    return parts.scheme in PROGRAMS or turned is not None


def redirect_host(uri: str) -> str:
    """Where a sign-in goes back to, as people read it.

    Returns:
        The host, or a program's scheme with a colon.
    """
    parts = urlsplit(uri)
    return (parts.hostname or "") if parts.scheme in ("http", "https") else f"{parts.scheme}:"


def registered(uri: AnyUrl, known: list[AnyUrl] | None) -> bool:
    """Whether an address is one the app registered, character by character.

    On the person's own computer the port may differ (RFC 8252: a program takes the one it finds).

    Returns:
        True when it is.
    """
    wanted = str(uri)
    if not redirect_ok(wanted):
        return False
    a = urlsplit(wanted)
    for one in known or []:
        if wanted == str(one):
            return True
        b = urlsplit(str(one))
        if (
            a.scheme == b.scheme == "http"
            and is_loopback_host(a.hostname)
            and (a.hostname, a.path, a.query) == (b.hostname, b.path, b.query)
        ):
            return True
    return False


class Provider:
    """The rows behind the library's handlers (``OAuthAuthorizationServerProvider``)."""

    def __init__(self, door: DataDoor) -> None:
        """Hold the door."""
        self.door = door
        self.documents = CIMDFetcher(timeout=5)
        self._known: TtlCache[str, OAuthClientInformationFull] = TtlCache(500, 600)
        self._bad: TtlCache[str, bool] = TtlCache(500, 60)
        self._before: TtlCache[str, OAuthClientInformationFull] = TtlCache(500, 86_400)
        """The last good document of each app, for when the limit is reached."""

    @property
    def svc(self) -> Any:
        """The process services."""
        return self.door.services

    # The apps

    def _secret(self, client_id: str) -> str:
        keyring = self.svc.keyring
        return keyring.mac(f"evokai-data-client:{client_id}", key=keyring.hash_key)

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        """An app that brings a code or a token of its own (the library's handlers ask).

        One known by its document is not looked up again: it is a public client, and what it brings
        was given to that very id by a person who saw the document. So an app that is connected
        keeps working while its site, or the limit on documents, does not.

        Returns:
            The app, or None.
        """
        if self.documents.is_cimd_client_id(client_id):
            return _public(client_id) if len(client_id) <= 500 else None
        row = await self.svc.store.door.client(client_id) if len(client_id) <= 36 else None
        if row is None:
            return None
        info = OAuthClientInformationFull.model_validate({**row.info, "client_id": row.id})
        if info.token_endpoint_auth_method != PUBLIC:
            info.client_secret = self._secret(row.id)
        return info

    async def asking(self, client_id: str, by: str) -> OAuthClientInformationFull | None:
        """An app that asks a person to be let in: one that registered, or its document as it is.

        Args:
            client_id: Its id, or the address of its document.
            by: The gateway person who is asked.

        Returns:
            The app, or None.
        """
        if self.documents.is_cimd_client_id(client_id):
            return await self._documented(client_id, by)
        return await self.get_client(client_id)

    async def _documented(self, client_id: str, by: str) -> OAuthClientInformationFull | None:
        if len(client_id) > 500 or self._bad.get(client_id):
            return None
        if (hit := self._known.get(client_id)) is not None:
            return hit
        # One person first: they must not use up what everybody shares.
        count = self.svc.auth.count
        if not await count(f"data:documents:{by}", DOCUMENTS, 60) or not await count(
            "data:documents", DOCUMENTS_ALL, 60
        ):
            return self._before.get(client_id)
        try:
            doc = await self.documents.fetch(client_id)
        except (CIMDFetchError, CIMDValidationError) as e:
            log.info("client_document_refused", extra={"error_type": type(e).__name__})
            self._bad.set(client_id, True)
            return None
        if not doc.redirect_uris or not all(redirect_ok(u) for u in doc.redirect_uris):
            self._bad.set(client_id, True)
            return None
        # A public client, whatever the document prefers: PKCE and its own address protect it.
        name = _name(doc.client_name) or urlsplit(client_id).hostname
        info = _public(client_id, client_name=name, redirect_uris=doc.redirect_uris)
        self._known.set(client_id, info)
        self._before.set(client_id, info)
        return info

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        """Keep an app that registers itself.

        Raises:
            RegistrationError: An address its sign-in may not go back to.
        """
        uris = [str(u) for u in client_info.redirect_uris or []]
        if not uris or len(uris) > MAX_REDIRECTS or not all(redirect_ok(u) for u in uris):
            raise RegistrationError(
                "invalid_redirect_uri",
                "redirect_uris: https addresses, http on the person's own computer, or a "
                "program's own scheme; no wildcard and no fragment",
            )
        # What the answer says is what is kept (the handler sends this same object back).
        if client_info.token_endpoint_auth_method != PUBLIC:
            client_info.token_endpoint_auth_method = WITH_SECRET
            client_info.client_secret = self._secret(client_info.client_id)
        client_info.client_name = _name(client_info.client_name) or redirect_host(uris[0])
        client_info.scope = SCOPE
        client_info.grant_types = list(GRANTS)
        client_info.jwks = client_info.jwks_uri = None
        await self.svc.store.door.add_client(
            client_info.client_id,
            client_info.client_name,
            {
                "client_name": client_info.client_name,
                "redirect_uris": uris,
                "token_endpoint_auth_method": client_info.token_endpoint_auth_method,
                "grant_types": list(GRANTS),
                "scope": SCOPE,
            },
        )
        await self.svc.store.door.trim_clients(UNUSED)

    # Codes

    async def code(
        self,
        client: OAuthClientInformationFull,
        *,
        gateway_id: str,
        key_id: str,
        redirect_uri: str,
        explicit: bool,
        challenge: str,
        resource: str,
    ) -> str:
        """A code for an app a person allowed: used once, within two minutes.

        Returns:
            The code.
        """
        value = secrets.token_urlsafe(32)
        await self.svc.store.door.add_token(
            digest(value),
            "code",
            gateway_id=gateway_id,
            connection_id=new_id(),
            expires_at=utcnow() + CODE_TTL,
            details={
                "key": key_id,
                "client": client.client_id,
                "name": client.client_name or "",
                "host": redirect_host(redirect_uri),
                "redirect_uri": redirect_uri,
                "explicit": explicit,
                "challenge": challenge,
                "resource": resource,
            },
        )
        return value

    # ruff: ignore[unused-method-parameter] (the library passes it)
    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        """A code an app presents. A code presented again ends what the first use gave.

        Returns:
            The code, or None.
        """
        row = await self.svc.store.door.token(digest(authorization_code), "code")
        if row is None:
            return None
        if row.used_at is not None:
            await self._stolen(row.connection_id, "code")
            return None
        d = row.details
        return AuthorizationCode(
            code=authorization_code,
            scopes=[SCOPE],
            expires_at=_epoch(row.expires_at),
            client_id=d["client"],
            code_challenge=d["challenge"],
            redirect_uri=AnyUrl(d["redirect_uri"]),
            redirect_uri_provided_explicitly=d["explicit"],
            resource=d["resource"],
            subject=d["key"],
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        """Trade a code for tokens: here the connection begins.

        Returns:
            The tokens.

        Raises:
            TokenError: Used already, or the person's key is gone.
        """
        door = self.svc.store.door
        row = await door.token(digest(authorization_code.code), "code")
        if row is None or not await self._alive(str(authorization_code.subject)):
            raise TokenError("invalid_grant", "authorization code does not exist")
        connection = connection_of(row.details, row.application_id, row.connection_id)
        answer, rows = _tokens(row.application_id, row.connection_id)
        if not await door.exchange(row.hash, connection, rows):
            await self._stolen(row.connection_id, "code")
            raise TokenError("invalid_grant", "authorization code does not exist")
        await door.used_client(client.client_id)
        return answer

    # Tokens

    # ruff: ignore[unused-method-parameter] (the library passes it)
    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        """A refresh token an app presents. One that was traded already ends the connection.

        Returns:
            The token, or None.
        """
        door = self.svc.store.door
        row = await door.token(digest(refresh_token), "refresh")
        if row is None:
            return None
        if row.used_at is not None:
            await self._stolen(row.connection_id, "refresh")
            return None
        connection = await door.connection(row.connection_id)
        if connection is None:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=connection.client_id,
            scopes=[SCOPE],
            expires_at=int(_epoch(row.expires_at)),
            resource=connection.resource,
            subject=connection.key_id,
        )

    # ruff: ignore[unused-method-parameter] (the library passes it)
    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        """Trade a refresh token for a new pair.

        Returns:
            The tokens.

        Raises:
            TokenError: Used already, or the person's key is gone.
        """
        door = self.svc.store.door
        row = await door.token(digest(refresh_token.token), "refresh")
        if row is None or not await self._alive(str(refresh_token.subject)):
            raise TokenError("invalid_grant", "refresh token does not exist")
        answer, rows = _tokens(row.application_id, row.connection_id)
        if not await door.exchange(row.hash, None, rows):
            await self._stolen(row.connection_id, "refresh")
            raise TokenError("invalid_grant", "refresh token does not exist")
        await door.used(row.connection_id)
        return answer

    async def connection(self, token: str, resource: str) -> m.DataConnection | None:
        """The connection an access token stands for, at this address and now.

        Returns:
            The connection, or None.
        """
        if not token or len(token) > 200:
            return None
        door = self.svc.store.door
        row = await door.token(digest(token), "access")
        if row is None or _epoch(row.expires_at) <= time.time():
            return None
        connection = await door.connection(row.connection_id)
        if connection is None or not same_address(connection.resource, resource):
            return None
        return connection

    async def revoke(self, client: OAuthClientInformationFull, token: str) -> None:
        """End the connection of an app's token (RFC 7009), whichever of the two it sends."""
        door = self.svc.store.door
        for kind in ("access", "refresh"):
            row = await door.token(digest(token), kind)
            connection = await door.connection(row.connection_id) if row is not None else None
            if connection is not None and connection.client_id == client.client_id:
                await door.remove(connection.id)

    async def _alive(self, key_id: str) -> bool:
        key = await self.svc.store.applications.key(key_id)
        if key is None or key.revoked_at is not None:
            return False
        gw = await self.svc.gateway.gateway(key.application_id)
        return gw is not None and gw.status == "active"

    async def _stolen(self, connection_id: str, what: str) -> None:
        """A code or a refresh token came twice: somebody has a copy, so nobody keeps it."""
        log.warning("data_token_reused", extra={"kind": what})
        await self.svc.store.door.remove(connection_id)


def _public(client_id: str, **known: Any) -> OAuthClientInformationFull:
    """An app without a secret.

    Returns:
        What the library's handlers want of it.
    """
    return OAuthClientInformationFull.model_validate({
        "redirect_uris": None,
        **known,
        "client_id": client_id,
        "token_endpoint_auth_method": PUBLIC,
        "grant_types": list(GRANTS),
        "scope": SCOPE,
    })


def _name(name: str | None) -> str:
    """An app's name as it may be shown: one short line.

    Returns:
        The name.
    """
    return " ".join("".join(c if c.isprintable() else " " for c in name or "").split())[:80]


def _epoch(at: datetime) -> float:
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp()


def _tokens(gateway_id: str, connection_id: str) -> tuple[OAuthToken, list[m.DataToken]]:
    """A new pair of tokens, and the rows that recognise them.

    Returns:
        The answer to the app, and the rows.
    """
    now = utcnow()
    access, refresh = f"evk_dt_{secrets.token_urlsafe(32)}", f"evk_dr_{secrets.token_urlsafe(32)}"
    rows = [
        m.DataToken(
            hash=digest(value),
            kind=kind,
            application_id=gateway_id,
            connection_id=connection_id,
            details={},
            created_at=now,
            expires_at=now + ttl,
        )
        for value, kind, ttl in ((access, "access", ACCESS_TTL), (refresh, "refresh", REFRESH_TTL))
    ]
    answer = OAuthToken(
        access_token=access,
        refresh_token=refresh,
        expires_in=int(ACCESS_TTL.total_seconds()),
        scope=SCOPE,
    )
    return answer, rows


def same_address(a: str, b: str) -> bool:
    """Whether two addresses of a resource are one (the host's case and a last slash aside).

    Returns:
        True when they are.
    """

    def plain(url: str) -> tuple[str, str, str, str]:
        p = urlsplit(url)
        return p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), p.query

    return plain(a) == plain(b)


# The endpoints


class Endpoints:
    """What apps call: the documents, the registration, the tokens."""

    def __init__(self, door: DataDoor) -> None:
        """Wire the library's handlers to the rows."""
        self.door = door
        provider = cast("OAuthAuthorizationServerProvider[Any, Any, Any]", door.provider)
        self.apps = ClientAuthenticator(provider)
        self.tokens = TokenHandler(provider, self.apps)
        self.registration = RegistrationHandler(
            provider, ClientRegistrationOptions(enabled=True, default_scopes=[SCOPE])
        )

    async def server(self, request: Request) -> Response:
        """The authorization server's document (RFC 8414).

        Returns:
            It.
        """
        at = self.door.public(request)
        return _document(
            OAuthMetadata(
                issuer=AnyHttpUrl(at),
                authorization_endpoint=AnyHttpUrl(f"{at}/oauth/authorize"),
                token_endpoint=AnyHttpUrl(f"{at}/oauth/token"),
                registration_endpoint=AnyHttpUrl(f"{at}/oauth/register"),
                revocation_endpoint=AnyHttpUrl(f"{at}/oauth/revoke"),
                scopes_supported=[SCOPE],
                response_types_supported=["code"],
                response_modes_supported=["query"],
                grant_types_supported=list(GRANTS),
                token_endpoint_auth_methods_supported=[PUBLIC, WITH_SECRET],
                revocation_endpoint_auth_methods_supported=[PUBLIC, WITH_SECRET],
                code_challenge_methods_supported=["S256"],
                client_id_metadata_document_supported=True,
                authorization_response_iss_parameter_supported=True,
                ui_locales_supported=["en", "it"],
            )
        )

    async def resource(self, request: Request) -> Response:
        """The data door's own document (RFC 9728): who signs people in for it.

        Returns:
            It.
        """
        return _document(
            ProtectedResourceMetadata(
                resource=AnyHttpUrl(self.door.resource(request)),
                authorization_servers=[AnyHttpUrl(self.door.public(request))],
                scopes_supported=[SCOPE],
                resource_name="Evokai",
            )
        )

    async def register(self, request: Request) -> Response:
        """An app registers itself.

        Returns:
            Its id (and secret, when it asked for one), or why not.
        """
        auth = self.door.services.auth
        here = request.client.host if request.client else "?"
        if not await auth.count(f"data:register:{network(here)}", REGISTRATIONS, 600):
            return _slow()
        return await self.registration.handle(request)

    async def token(self, request: Request) -> Response:
        """Codes and refresh tokens traded for tokens, for this resource only.

        Returns:
            The tokens, or an OAuth error.
        """
        form = await request.form()
        for asked in form.getlist("resource"):
            if not same_address(str(asked), self.door.resource(request)):
                error = TokenErrorResponse(
                    error="invalid_target", error_description="unknown resource"
                )
                return PydanticJSONResponse(content=error, status_code=400)
        return await self.tokens.handle(request)

    async def revoke(self, request: Request) -> Response:
        """An app gives its tokens back: the connection ends.

        Returns:
            200, whether the token was known or not.
        """
        try:
            client = await self.apps.authenticate_request(request)
        except AuthenticationError as e:
            return JSONResponse(
                {"error": "invalid_client", "error_description": e.message}, status_code=401
            )
        token = (await request.form()).get("token")
        if not isinstance(token, str) or not token:
            return JSONResponse(
                {"error": "invalid_request", "error_description": "token is missing"},
                status_code=400,
            )
        await self.door.provider.revoke(client, token)
        return Response(status_code=200)

    def routes(self) -> list[Route]:
        """Every address, at the host's root and under the base path.

        A client looks for the documents in several places: the well-known path put before the
        resource's or the issuer's own path, or after it. Each form is served; a reverse proxy that
        forwards the base path alone still lets clients in, through the ``WWW-Authenticate`` header.

        Returns:
            The routes.
        """
        base, data = self.door.base, self.door.path
        found = {
            f"{SERVER_METADATA}{base}": self.server,
            f"{OPENID_METADATA}{base}": self.server,
            f"{base}{SERVER_METADATA}": self.server,
            f"{base}{OPENID_METADATA}": self.server,
            f"{RESOURCE_METADATA}{data}": self.resource,
            f"{data}{RESOURCE_METADATA}": self.resource,
            f"{base}{RESOURCE_METADATA}{data[len(base) :]}": self.resource,
            RESOURCE_METADATA: self.resource,
        }
        calls = {"register": self.register, "token": self.token, "revoke": self.revoke}
        return [
            *(self._route(path, answer, "GET") for path, answer in found.items()),
            *(self._route(f"{base}/oauth/{k}", answer, "POST") for k, answer in calls.items()),
        ]

    def _route(
        self, path: str, answer: Callable[[Request], Awaitable[Response]], method: str
    ) -> Route:
        async def handle(request: Request) -> Response:
            if not self.door.browser or not await self.door.open():
                return JSONResponse({"error": "not_found", "message": "not found"}, 404)
            return await answer(request)

        methods = [method, "OPTIONS"]
        return Route(path, endpoint=cors_middleware(handle, methods), methods=methods)


def _document(content: Any) -> Response:
    return PydanticJSONResponse(content=content, headers={"Cache-Control": "no-store"})


def _slow() -> Response:
    return JSONResponse(
        {"error": "too_many_requests", "message": "Too many requests. Try again later."},
        status_code=429,
        headers={"Retry-After": "600"},
    )
