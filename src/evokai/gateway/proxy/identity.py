"""Who an app session belongs to, learned passively from answers that pass anyway.

The proxy never calls a provider with a person's credentials. It keys each request on a digest of
the **credential the request actually sends** and binds that digest to the account a provider's
own answer to that credential named. Anything a request states about itself (an account id in its
body, a JWT's claims) is a hint: it never binds a credential on its own, and a hint that disagrees
with the credential's binding makes the request unidentified.

- claude.ai (Chat, Cowork, titles): the ``sessionKey`` cookie (read from every ``cookie`` header:
  HTTP/2 splits them), bound by ``GET claude.ai/api/account`` answered for that cookie;
- Claude Code (Desktop's Code tab, the CLI): the OAuth access token in ``Authorization`` (or an
  API key in ``x-api-key``), bound by ``GET api.anthropic.com/api/oauth/profile`` answered for
  that token, or by Claude Code's OAuth token answer (``POST platform.claude.com/v1/oauth/token``),
  whose new ``access_token`` is digested (never kept) and bound to the ``account`` beside it. The
  account uuid in ``metadata.user_id`` of every ``/v1/messages`` body is only a hint: it must be
  the account the token is bound to.

Only a digest of the key is stored (``evokai_gateway_proxy_identities``), with the e-mail, the
account and the organisation, and an expiry that moves with use. The e-mail maps to a gateway
person (``email`` of their key, else a label that is that e-mail).

The organisation of a claude.ai request is the one in its path (else its ``x-organization-uuid``
header): claude.ai itself refuses an organisation the session is not a member of. Of an Anthropic
API request, the one its token's profile named.

OpenAI (Codex, ChatGPT): every request carries the ChatGPT login's JWT. The key is the whole
token; its claims (the user, their e-mail, the ChatGPT account, ``chatgpt_account_id``) are read,
never verified. Until the upstream accepted the token (a 2xx answer, or a WebSocket it opened) the
claims only stand for the request in hand and are never stored: a forged token is refused upstream
and binds nothing. Once accepted, the token's digest is bound to its claims; the same token cannot
state other claims later.

GitHub Copilot (best effort, not measured): chat and completion requests carry a short-lived
Copilot token minted by ``GET api.github.com/copilot_internal/v2/token`` from the person's GitHub
token. The GitHub token is bound to the account by ``GET api.github.com/user`` or
``/copilot_internal/user`` (login, e-mail when public, organisations), and the digest of the
Copilot token that answer minted inherits that binding. A GitHub account without a public e-mail
is found by a gateway person whose label is the GitHub login.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa

from evokai.core.util import TtlCache, utcnow
from evokai.db import models as m
from evokai.gateway.proxy.status import Addresses

log = logging.getLogger("evokai.gateway.proxy")

BINDING_DAYS = 30
"""A binding expires this many days after it was last used."""
TOUCH_SECONDS = 600
"""A binding's ``last_seen`` is written at most this often."""
RECENT_SECONDS = 900
"""How long an identity seen from a PC's address stands for it where no key is carried (the
Cowork bridge, the check page)."""
MISS_SECONDS = 5
"""How long an unknown key is not looked up again."""

SESSION_COOKIES = ("sessionKey", "sessionKeyV3")
"""claude.ai's session cookies, in the order the key is taken from."""
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_ACCOUNT_IN_ID = re.compile(r"_account_(" + _UUID.pattern + r")")


@dataclass(frozen=True)
class Key:
    """What a request carries that names its session, and the organisation it states."""

    provider: str
    kind: str
    """``cookie`` (claude.ai), ``credential`` (Claude Code's token or API key), ``jwt`` (a
    ChatGPT login), ``api_key`` (an OpenAI API key), ``token`` (a GitHub token) or ``copilot`` (a
    Copilot token)."""
    value: str
    org: str | None = None
    stated: tuple[str, ...] = ()
    """Every organisation the request names (claude.ai: its path's and its header's): each
    must be allowed."""

    @property
    def digest(self) -> str:
        """The digest stored instead of the value.

        Returns:
            Hex.
        """
        raw = f"evokai-proxy\x00{self.provider}\x00{self.kind}\x00{self.value}"
        return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class Claims:
    """What a request states about its own account (a ChatGPT JWT): read, never verified."""

    email: str | None
    account: str | None
    org: str | None


@dataclass(frozen=True)
class Binding:
    """A key's account, as a provider's answer named it."""

    key_hash: str
    provider: str
    email: str | None
    account_id: str | None
    org_id: str | None
    provisional: bool = False
    """Read from the request's own claims and not (yet) confirmed by an upstream answer: it
    stands for this request only and is never stored."""


# Reading keys from requests


def cookies(values: list[str]) -> dict[str, str]:
    """Cookies from every ``cookie`` header (HTTP/2 sends one header per cookie, or several).

    Returns:
        Name to value (the first of a repeated name).
    """
    out: dict[str, str] = {}
    for header in values:
        for part in header.split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name and name not in out:
                out[name] = value.strip()
    return out


def claude_ai_key(cookie_headers: list[str], org: str | tuple[str, ...] | None) -> Key | None:
    """The key of a claude.ai request: its session cookie, and the organisations it names.

    Returns:
        The key, or None when it carries no session.
    """
    named = (org,) if isinstance(org, str) else tuple(org or ())
    orgs = tuple(dict.fromkeys(o.strip() for o in named if o and o.strip()))
    jar = cookies(cookie_headers)
    for name in SESSION_COOKIES:
        if value := jar.get(name):
            return Key("anthropic", "cookie", value, orgs[0] if orgs else None, orgs)
    return None


def account_from_user_id(body: Any) -> str | None:
    """The account uuid in a Messages request's ``metadata.user_id`` (a hint, never a key).

    Claude Code sends a JSON string (``{"device_id": ..., "account_uuid": ..., "session_id":
    ...}``); older versions sent ``user_<hash>_account_<uuid>_session_<uuid>``.

    Returns:
        The uuid (lower case), or None.
    """
    meta = body.get("metadata") if isinstance(body, dict) else None
    raw = meta.get("user_id") if isinstance(meta, dict) else None
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        value = parsed.get("account_uuid") or parsed.get("accountUuid")
        if isinstance(value, str) and _UUID.fullmatch(value):
            return value.lower()
        return None
    if found := _ACCOUNT_IN_ID.search(raw):
        return found.group(1).lower()
    return None


def anthropic_key(authorization: str, api_key: str) -> Key | None:
    """The key of a Claude Code request: the credential it sends.

    The OAuth access token in ``Authorization`` (a seat's login), else the API key in
    ``x-api-key``. Only its digest is ever stored.

    Returns:
        The key, or None when the request carries no credential.
    """
    token = bearer_token(authorization) or api_key.strip()
    return Key("anthropic", "credential", token) if token else None


OPENAI_AUTH_CLAIM = "https://api.openai.com/auth"
OPENAI_PROFILE_CLAIM = "https://api.openai.com/profile"


def bearer_token(authorization: str) -> str:
    """The token of an ``Authorization`` header (``Bearer x`` or GitHub's ``token x``).

    Returns:
        The token, or an empty string.
    """
    scheme, _, token = authorization.strip().partition(" ")
    return token.strip() if scheme.lower() in ("bearer", "token") else ""


def jwt_claims(token: str) -> dict[str, Any] | None:
    """A JWT's claims, read without verifying the signature (attribution only).

    Returns:
        The claims, or None when the token is not a JWT.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, binascii.Error):
        return None
    return claims if isinstance(claims, dict) else None


def openai_identity(authorization: str) -> tuple[Key, Claims | None] | None:
    """The key and the stated account of a Codex or ChatGPT request.

    The key is the token itself (only its digest is stored). A ChatGPT login's JWT names the
    user (``chatgpt_account_user_id``, else ``chatgpt_user_id``, ``user_id``, ``sub``), their
    e-mail and the ChatGPT account (``chatgpt_account_id``, the organisation): claims, read and
    never verified. An API key names nobody: unidentified unless bound otherwise.

    Returns:
        (key, claims or None), or None when the request carries no token.
    """
    token = bearer_token(authorization)
    if not token:
        return None
    claims = jwt_claims(token)
    if claims is None:
        return Key("openai", "api_key", token), None
    auth = claims.get(OPENAI_AUTH_CLAIM)
    auth = auth if isinstance(auth, dict) else {}
    profile = claims.get(OPENAI_PROFILE_CLAIM)
    profile = profile if isinstance(profile, dict) else {}
    user = (
        _str(auth.get("chatgpt_account_user_id"))
        or _str(auth.get("chatgpt_user_id"))
        or _str(auth.get("user_id"))
        or _str(claims.get("sub"))
    )
    if not user:
        return None
    email = _str(profile.get("email")) or _str(claims.get("email"))
    org = _str(auth.get("chatgpt_account_id"))
    return (
        Key("openai", "jwt", token, org),
        Claims(email.lower() if email else None, user[:80], org[:80] if org else None),
    )


def copilot_key(authorization: str) -> Key | None:
    """The key of a Copilot chat or completion request: its whole Copilot token.

    The token (``tid=<tracking id>;exp=...;sku=...;...:<mac>``) is keyed whole, never on the
    ``tid`` it states: only a token GitHub's own answer minted is ever bound.

    Returns:
        The key, or None when the request carries no token.
    """
    token = bearer_token(authorization)
    return Key("github", "copilot", token) if token else None


def github_key(authorization: str) -> Key | None:
    """The key of a request to ``api.github.com``: the person's GitHub token.

    Returns:
        The key, or None.
    """
    token = bearer_token(authorization)
    return Key("github", "token", token) if token else None


# Reading accounts from answers


def _str(v: Any) -> str | None:
    return v.strip() if isinstance(v, str) and v.strip() else None


def from_claude_account(data: Any) -> tuple[str | None, str | None, str | None]:
    """The e-mail, account uuid and organisation of ``GET claude.ai/api/account``.

    Returns:
        (email, account, org); the org only when the account has exactly one.
    """
    if not isinstance(data, dict):
        return None, None, None
    acct = data.get("account") if isinstance(data.get("account"), dict) else data
    email = _str(acct.get("email_address")) or _str(acct.get("email"))
    uuid = _str(acct.get("uuid"))
    orgs = [
        _str(mm.get("organization", {}).get("uuid"))
        for mm in acct.get("memberships") or []
        if isinstance(mm, dict) and isinstance(mm.get("organization"), dict)
    ]
    orgs = [o for o in orgs if o]
    uuid = uuid.lower() if uuid else None
    return (email.lower() if email else None), uuid, (orgs[0] if len(orgs) == 1 else None)


def from_oauth_profile(data: Any) -> tuple[str | None, str | None, str | None]:
    """The e-mail, account uuid and organisation of ``GET api.anthropic.com/api/oauth/profile``.

    Returns:
        (email, account, org).
    """
    if not isinstance(data, dict):
        return None, None, None
    acct = data.get("account") if isinstance(data.get("account"), dict) else {}
    org = data.get("organization") if isinstance(data.get("organization"), dict) else {}
    email = _str(acct.get("email")) or _str(acct.get("email_address"))
    uuid = _str(acct.get("uuid"))
    return (
        (email.lower() if email else None),
        (uuid.lower() if uuid else None),
        _str(org.get("uuid")),
    )


def from_token_response(data: Any) -> tuple[str | None, str | None, str | None]:
    """The e-mail, account uuid and organisation of Claude Code's OAuth token answer.

    Only ``account`` and ``organization`` are read; the tokens beside them are never touched.

    Returns:
        (email, account, org).
    """
    if not isinstance(data, dict):
        return None, None, None
    acct = data.get("account") if isinstance(data.get("account"), dict) else {}
    org = data.get("organization") if isinstance(data.get("organization"), dict) else {}
    email = _str(acct.get("email_address")) or _str(acct.get("email"))
    uuid = _str(acct.get("uuid"))
    return (
        (email.lower() if email else None),
        (uuid.lower() if uuid else None),
        _str(org.get("uuid")),
    )


def from_github_user(data: Any) -> tuple[str | None, str | None]:
    """The e-mail (when public) and login of ``GET api.github.com/user``.

    Returns:
        (email, login).
    """
    if not isinstance(data, dict):
        return None, None
    email = _str(data.get("email"))
    login = _str(data.get("login"))
    return (email.lower() if email else None), (login.lower() if login else None)


def from_copilot_user(data: Any) -> tuple[str | None, str | None, str | None]:
    """What ``GET api.github.com/copilot_internal/user`` names (best effort, not measured).

    Returns:
        (email, login, organisations joined by commas).
    """
    if not isinstance(data, dict):
        return None, None, None
    email, login = from_github_user(data)
    names = [x for x in data.get("organization_login_list") or [] if isinstance(x, str)]
    if not names:
        names = [
            str(o.get("login"))
            for o in data.get("organization_list") or []
            if isinstance(o, dict) and o.get("login")
        ]
    orgs = ""
    for name in names:
        more = f"{orgs},{name}" if orgs else name
        if len(more) > 80:
            break
        orgs = more
    return email, login, orgs or None


def from_copilot_token(data: Any) -> Key | None:
    """The key of the Copilot token ``GET api.github.com/copilot_internal/v2/token`` answers.

    The token is digested, never logged or kept.

    Returns:
        The key, or None.
    """
    if not isinstance(data, dict):
        return None
    token = _str(data.get("token"))
    return Key("github", "copilot", token) if token else None


def from_token_key(data: Any) -> Key | None:
    """The key of the access token in Claude Code's OAuth token answer.

    The token is digested, never logged or kept; the refresh token beside it is never read.

    Returns:
        The key, or None.
    """
    if not isinstance(data, dict):
        return None
    token = _str(data.get("access_token"))
    return Key("anthropic", "credential", token) if token else None


def mask_email(email: str | None) -> str:
    """An e-mail as the check page shows it (``a***@example.com``).

    Returns:
        The masked e-mail, or an empty string.
    """
    if not email or "@" not in email:
        return ""
    user, _, domain = email.partition("@")
    return f"{user[:1]}***@{domain}"


# The bindings


class IdentityBook:
    """Bindings in the database, with short caches in front (every proxy instance shares them)."""

    def __init__(self, db: Any) -> None:
        """Hold the database."""
        self.db = db
        self._hits: TtlCache[str, Binding] = TtlCache(max_items=50_000, ttl_seconds=300)
        self._misses: TtlCache[str, bool] = TtlCache(max_items=50_000, ttl_seconds=MISS_SECONDS)
        self._touched: TtlCache[str, bool] = TtlCache(max_items=50_000, ttl_seconds=TOUCH_SECONDS)
        self._recent: TtlCache[str, list[tuple[float, Binding]]] = TtlCache(
            max_items=20_000, ttl_seconds=RECENT_SECONDS
        )
        self.addresses = Addresses()
        """The PCs seen with a recognised person over the last day (the console's status page)."""

    async def bind(
        self, key: Key, email: str | None, account_id: str | None, org_id: str | None
    ) -> Binding:
        """Store what an answer said about a key's account.

        Returns:
            The binding.
        """
        return await self.bind_digest(key.digest, key.provider, email, account_id, org_id)

    async def bind_digest(
        self,
        digest: str,
        provider: str,
        email: str | None,
        account_id: str | None,
        org_id: str | None,
    ) -> Binding:
        """Store what an answer said about the account of a key known by its digest.

        Returns:
            The binding.
        """
        now = utcnow()
        b = Binding(digest, provider, email, account_id, org_id)
        async with self.db.session() as s:
            row = await s.get(m.ProxyIdentity, digest)
            if row is None:
                s.add(
                    m.ProxyIdentity(
                        key_hash=digest,
                        provider=provider,
                        email=email,
                        account_id=account_id,
                        org_id=org_id,
                        first_seen=now,
                        last_seen=now,
                        expires_at=now + timedelta(days=BINDING_DAYS),
                    )
                )
            else:
                row.email = email or row.email
                row.account_id = account_id or row.account_id
                row.org_id = org_id or row.org_id
                row.last_seen = now
                row.expires_at = now + timedelta(days=BINDING_DAYS)
                b = Binding(digest, provider, row.email, row.account_id, row.org_id)
        self._hits.set(digest, b)
        self._misses.pop(digest)
        self._touched.set(digest, True)
        return b

    async def lookup(self, key: Key) -> Binding | None:
        """A key's binding, if one was learned and has not expired.

        Returns:
            The binding, or None.
        """
        digest = key.digest
        if hit := self._hits.get(digest):
            await self._touch(digest)
            return hit
        if self._misses.get(digest):
            return None
        async with self.db.session() as s:
            row = await s.get(m.ProxyIdentity, digest)
            found = None
            if row is not None and _aware(row.expires_at) > utcnow():
                found = Binding(digest, row.provider, row.email, row.account_id, row.org_id)
        if found is None:
            self._misses.set(digest, True)
            return None
        self._hits.set(digest, found)
        await self._touch(digest)
        return found

    async def _touch(self, digest: str) -> None:
        if self._touched.get(digest):
            return
        self._touched.set(digest, True)
        now = utcnow()
        try:
            async with self.db.session() as s:
                await s.execute(
                    sa
                    .update(m.ProxyIdentity)
                    .where(m.ProxyIdentity.key_hash == digest)
                    .values(last_seen=now, expires_at=now + timedelta(days=BINDING_DAYS))
                )
        except Exception as e:
            log.warning("proxy_identity_not_touched", extra={"error_type": type(e).__name__})

    def seen(self, address: str, b: Binding, now: float) -> None:
        """Note an identity seen from a PC's address."""
        if not address:
            return
        self.addresses.note(address, now)
        items = [(t, x) for t, x in self._recent.get(address) or [] if x.key_hash != b.key_hash]
        items = [(t, x) for t, x in items if now - t < RECENT_SECONDS][-7:]
        self._recent.set(address, [*items, (now, b)])

    def recent(self, address: str, now: float) -> list[Binding]:
        """The identities seen from a PC's address lately, newest first.

        Returns:
            The bindings.
        """
        items = self._recent.get(address) or []
        return [b for t, b in reversed(items) if now - t < RECENT_SECONDS]

    async def purge(self, now: datetime | None = None) -> int:
        """Delete expired bindings.

        Returns:
            How many.
        """
        async with self.db.session() as s:
            r = await s.execute(
                sa.delete(m.ProxyIdentity).where(m.ProxyIdentity.expires_at < (now or utcnow()))
            )
            return int(getattr(r, "rowcount", 0) or 0)


def _aware(t: datetime) -> datetime:
    from datetime import UTC

    return t if t.tzinfo else t.replace(tzinfo=UTC)
