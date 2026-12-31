"""Keys, session tokens and encryption.

- API keys: ``evk_<kind>_<prefix>_<secret>``. Only a SHA-256 of the secret is stored; the prefix
  finds the row. Keys are random (256 bits), so a plain hash is enough and comparison is
  constant-time.
- Session tokens: short-lived JWTs (HS256) an application's backend mints for one subject, one
  agent and one conversation; the browser uses them for SSE and the voice socket.
- Secrets at rest (MCP secrets, forwarded end-user credentials, connections): Fernet, with
  several keys during a rotation (``Keyring``, ``evokai rekey``).

Rotating each key, and what it does, is in docs/security.md (rotating keys).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import jwt
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from jwt import InvalidSignatureError

from evokai.core.config import Settings
from evokai.core.errors import ConfigError, Unauthorized

log = logging.getLogger("evokai.security")

KEY_KINDS = ("srv", "adm")
ISSUER = "evokai"
WORKER_ISSUER = "evokai-worker"
"""The issuer of a capability worker's call token: never valid as a session token (another
issuer), valid only on ``/v1/workers/model``."""


@dataclass(frozen=True)
class NewKey:
    """A freshly generated key: the full value is shown once, only the hash is stored."""

    value: str
    kind: str
    prefix: str
    secret_hash: str


def hash_secret(secret: str) -> str:
    """Hash a key's secret part.

    Args:
        secret: The random part of the key.

    Returns:
        Hex SHA-256 of the secret.
    """
    return hashlib.sha256(secret.encode()).hexdigest()


def generate_key(kind: str) -> NewKey:
    """Create a new API key.

    Args:
        kind: ``srv`` (server) or ``adm`` (admin).

    Returns:
        The key, to be shown once.

    Raises:
        ValueError: On an unknown kind.
    """
    if kind not in KEY_KINDS:
        raise ValueError(kind)
    prefix = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    return NewKey(f"evk_{kind}_{prefix}_{secret}", kind, prefix, hash_secret(secret))


GATEWAY_KEY = "gw"
"""The kind in a person's gateway key (``evk_gw_...``, ``evokai.gateway``). Stored with the kind
``gateway``; never a server or admin key, so ``parse_key`` does not read it."""
GATEWAY_KIND = "gateway"


def generate_gateway_key() -> NewKey:
    """Create a person's gateway key.

    Returns:
        The key (``evk_gw_<prefix>_<secret>``), to be shown once; its kind is ``gateway``.
    """
    prefix = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)
    return NewKey(f"evk_{GATEWAY_KEY}_{prefix}_{secret}", GATEWAY_KIND, prefix, hash_secret(secret))


def parse_gateway_key(value: str) -> tuple[str, str] | None:
    """Split a gateway key into prefix and secret.

    Returns:
        (prefix, secret), or None if it is not a gateway key.
    """
    parts = value.strip().split("_", 3)
    if len(parts) != 4 or parts[0] != "evk" or parts[1] != GATEWAY_KEY or not parts[3]:
        return None
    return parts[2], parts[3]


DESKTOP_KEY = "pc"
"""The kind in the key of a computer whose person signed in to join (``evk_pc_...``)."""


def generate_desktop_key() -> NewKey:
    """Create the key of a person's computer (``evokai.gateway.desktops``).

    Returns:
        The key (``evk_pc_<prefix>_<secret>``): only that computer has it.
    """
    prefix, secret = secrets.token_hex(6), secrets.token_urlsafe(32)
    value = f"evk_{DESKTOP_KEY}_{prefix}_{secret}"
    return NewKey(value, DESKTOP_KEY, prefix, hash_secret(secret))


def parse_desktop_key(value: str) -> tuple[str, str] | None:
    """Split a computer's key into prefix and secret.

    Returns:
        (prefix, secret), or None if it is not one.
    """
    parts = value.strip().split("_", 3)
    if len(parts) != 4 or parts[0] != "evk" or parts[1] != DESKTOP_KEY or not parts[3]:
        return None
    return parts[2], parts[3]


SCIM_KEY = "scim"
"""The kind in the token of a company's directory (``evk_scim_...``, ``evokai.api.scim_routes``)."""


def generate_scim_token() -> NewKey:
    """Create the token a company's directory provisions people with.

    Returns:
        The token (``evk_scim_<prefix>_<secret>``), to be shown once.
    """
    prefix = secrets.token_hex(6)
    value = secrets.token_urlsafe(32)
    return NewKey(f"evk_{SCIM_KEY}_{prefix}_{value}", SCIM_KEY, prefix, hash_secret(value))


def parse_scim_token(value: str) -> tuple[str, str] | None:
    """Split a directory's token into prefix and secret.

    Returns:
        (prefix, secret), or None if it is not one.
    """
    parts = value.strip().split("_", 3)
    if len(parts) != 4 or parts[0] != "evk" or parts[1] != SCIM_KEY or not parts[3]:
        return None
    return parts[2], parts[3]


def parse_key(value: str) -> tuple[str, str, str] | None:
    """Split a key into kind, prefix and secret.

    Args:
        value: The presented key.

    Returns:
        (kind, prefix, secret), or None if it is not an Evokai key.
    """
    parts = value.split("_", 3)
    if len(parts) != 4 or parts[0] != "evk" or parts[1] not in KEY_KINDS:
        return None
    return parts[1], parts[2], parts[3]


def secret_matches(secret: str, stored_hash: str) -> bool:
    """Constant-time check of a secret against its stored hash.

    Args:
        secret: The presented secret.
        stored_hash: The stored hash.

    Returns:
        Whether they match.
    """
    return hmac.compare_digest(hash_secret(secret), stored_hash)


def hash_code(code: str) -> str:
    """Hash a short code (kiosk exit) with a per-code salt; slow on purpose.

    Returns:
        ``scrypt$<salt hex>$<hash hex>``.
    """
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(code.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def code_matches(code: str, stored: str) -> bool:
    """Check a short code against its hash, in constant time.

    Returns:
        Whether it matches.
    """
    try:
        _, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    digest = hashlib.scrypt(
        code.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32
    )
    return hmac.compare_digest(digest.hex(), digest_hex)


@dataclass(frozen=True)
class SessionClaims:
    """What a session token grants: one subject, one agent, one conversation, for a few minutes."""

    application_id: str
    subject: str
    agent: str
    conversation_id: str
    token_id: str
    expires_at: int
    tags: list[str] = field(default_factory=list)
    limits: dict[str, Any] = field(default_factory=dict)
    """Optional per-subject caps the application chose: subject_daily_usd and
    subject_monthly_usd (USD), and caps (a list of caps in the application's currency)."""
    has_credential: bool = False
    model: str | None = None
    """Primary model chosen by the application, if the agent offers it."""
    voice: str | None = None
    """Voice override for this session (else the agent's, else the application's default)."""
    voice_engine: str = "browser"
    """Who does speech: ``browser`` (on-device STT/TTS in the client) or ``server`` (Pipecat)."""
    speech_tts: str | None = None
    """The server speech engine the token chose (else the deployment's ``voice_tts``)."""
    speech_stt: str | None = None
    """The server recognition engine the token chose (else the deployment's ``voice_stt``)."""
    storage_mode: str | None = None
    """Where the conversation lives (``evokai`` or ``external``); None = the application's mode."""
    issued_at: float = 0
    """When the token was minted (a revocation of the subject refuses tokens issued before it)."""
    developer: bool = False
    """The chat may show its developer panel (``GET /v1/session``)."""
    page: str | None = None
    """The shared page the session was opened from (``evokai.shared_pages``): it reaches the few
    routes that page needs, within the page's limits, while its link is valid."""
    guest: bool = False
    """A visitor of a shared page who did not sign in: nobody Evokai can act as."""
    console_user: str | None = None
    """The console user who opened it (the playground): it ends with their console access."""
    groups: list[str] = field(default_factory=list)
    """The subject's groups or roles, as the application vouches for them: knowledge documents
    with access groups are found only when one of them matches."""
    person: list[str] = field(default_factory=list)
    """What is known of the person beside the subject (their e-mail, who a forwarded credential
    names), as keyed hashes: nobody approves their own request (``evokai.guard.approvers``)."""
    environment: str = "production"
    """``test`` when the application's backend asked for it (``evokai.environments``)."""


def _limits(raw: Any) -> dict[str, Any]:
    """A token's subject caps: the old USD fields as numbers, the new ones as a list.

    Returns:
        The caps.
    """
    out: dict[str, Any] = {}
    for k, v in (raw or {}).items():
        if k == "caps":
            out[k] = [dict(c) for c in v or [] if isinstance(c, dict)]
        elif v is not None:
            out[k] = float(v)
    return out


def key_id(signing_key: str) -> str:
    """The id a signing key is named by in a token's header (``kid``): it says nothing of the key.

    Returns:
        12 hex characters.
    """
    return hashlib.sha256(f"evokai-kid:{signing_key}".encode()).hexdigest()[:12]


class Keyring:
    """Signing, hashing and encryption keys of the process.

    - **Encryption** (secrets at rest): ``EVOKAI_ENCRYPTION_KEYS``, the first encrypts and every one
      decrypts (``MultiFernet``); ``EVOKAI_ENCRYPTION_KEY``, the older single key, still works and,
      next to a list, decrypts as the last key. ``evokai rekey`` encrypts what is stored again with
      the first key.
    - **Signing** (session, worker, console and delegation tokens, signed links):
      ``EVOKAI_SIGNING_KEY`` signs, with its ``kid`` in the token's header; the keys of
      ``EVOKAI_SIGNING_KEYS_PREVIOUS`` still verify what they signed until it expires.
    - **Keyed hashes kept at rest** (subjects in revocations, audit entries, traces and channel
      threads; the guard's keyed boundaries): ``EVOKAI_HASH_KEY``, by default the signing key. It
      must not change with the signing key, or every stored hash stops matching: rotating the
      signing key starts by setting ``EVOKAI_HASH_KEY`` to the current signing key.
    """

    def __init__(self, settings: Settings) -> None:
        """Load keys; in dev, missing keys are generated for the process lifetime.

        Args:
            settings: Deployment settings.

        Raises:
            ConfigError: In production, when a key is missing or invalid, or when previous
                signing keys are set without ``EVOKAI_HASH_KEY``.
        """
        encryption = [k for k in settings.encryption_keys if k]
        if settings.encryption_key and settings.encryption_key not in encryption:
            encryption.append(settings.encryption_key)
        if settings.production and (not settings.signing_key or not encryption):
            raise ConfigError(
                "EVOKAI_SIGNING_KEY and EVOKAI_ENCRYPTION_KEYS (or EVOKAI_ENCRYPTION_KEY) are "
                "required"
            )
        if not settings.signing_key or not encryption:
            log.warning("ephemeral_keys", extra={"hint": "set EVOKAI_SIGNING_KEY/ENCRYPTION_KEYS"})
        self.signing_key = settings.signing_key or secrets.token_urlsafe(48)
        self.kid = key_id(self.signing_key)
        previous = [k for k in settings.signing_keys_previous if k and k != self.signing_key]
        self._verifying = {key_id(k): k for k in [self.signing_key, *previous]}
        if previous and not settings.hash_key:
            message = (
                "EVOKAI_SIGNING_KEYS_PREVIOUS is set without EVOKAI_HASH_KEY: set EVOKAI_HASH_KEY "
                "to the signing key the stored hashes were made with, or they stop matching"
            )
            if settings.production:
                raise ConfigError(message)
            log.warning("hash_key_missing", extra={"hint": message})
        if settings.production and not settings.hash_key:
            # Pseudonymisation holds only while the key of the hashes is kept apart from the key
            # that signs tokens (GDPR art. 4(5), 32): whoever gets one should not get both.
            log.warning(
                "hash_key_shared",
                extra={
                    "hint": "set EVOKAI_HASH_KEY to its own value (the signing key's current "
                    "value, if hashes already exist)"
                },
            )
        self.hash_key = settings.hash_key or self.signing_key
        """The key of keyed hashes kept at rest (``privacy.subject_key`` and the like)."""
        try:
            fernets = [Fernet(k) for k in encryption] or [Fernet(Fernet.generate_key())]
        except ValueError as e:
            raise ConfigError("an encryption key is not a valid Fernet key") from e
        self.fernet = MultiFernet(fernets)
        self.decrypt_failures = 0
        """Stored secrets no configured key could decrypt since the process started."""
        self.default_ttl = settings.session_token_default_ttl
        self.max_ttl = settings.session_token_max_ttl

    def encrypt(self, text: str) -> str:
        """Encrypt a secret for storage (with the first encryption key).

        Args:
            text: Plain secret.

        Returns:
            Fernet token.
        """
        return self.fernet.encrypt(text.encode()).decode()

    def decrypt(self, token: str) -> str | None:
        """Decrypt a stored secret with any configured encryption key.

        A token none of them decrypts (its key was removed, or it was tampered with) is logged as
        ``decrypt_failed`` and counted (``decrypt_failures``); the caller says what could not be
        used (an MCP server's secret, a connection).

        Args:
            token: Fernet token.

        Returns:
            The plain secret, or None if no configured key decrypts it (or there is none).
        """
        if not token:
            return None
        try:
            return self.fernet.decrypt(token.encode()).decode()
        except InvalidToken:
            self.decrypt_failures += 1
            log.error(
                "decrypt_failed",
                extra={
                    "failures": self.decrypt_failures,
                    "hint": "a stored secret was encrypted with a key missing from "
                    "EVOKAI_ENCRYPTION_KEYS (run evokai rekey --check)",
                },
            )
            return None

    def rotate(self, token: str) -> str | None:
        """A stored secret encrypted again with the first encryption key (``evokai rekey``).

        Returns:
            The new token, or None when no configured key decrypts it.
        """
        try:
            return self.fernet.rotate(token.encode()).decode()
        except InvalidToken:
            return None

    def sign(self, payload: dict[str, Any]) -> str:
        """Sign a JWT (HS256) with the current signing key, its ``kid`` in the header.

        Returns:
            The token.
        """
        return jwt.encode(payload, self.signing_key, algorithm="HS256", headers={"kid": self.kid})

    def unsign(self, token: str, **options: Any) -> dict[str, Any]:
        """Verify a JWT signed with the current or a previous signing key.

        The header's ``kid`` picks the key; a token from before key ids is tried with each.

        Args:
            token: The token.
            **options: As ``jwt.decode`` (``issuer``, ``audience``, ``options``...).

        Returns:
            Its claims.

        Raises:
            InvalidSignatureError: Signed with an unknown key (``jwt.decode`` raises the other
                ``jwt.PyJWTError``: forged, expired, malformed).
        """
        kid = jwt.get_unverified_header(token).get("kid")
        if kid is not None:
            key = self._verifying.get(str(kid))
            if key is None:
                raise InvalidSignatureError("unknown signing key")
            return jwt.decode(token, key, algorithms=["HS256"], **options)
        failure: jwt.PyJWTError | None = None
        for key in self._verifying.values():
            try:
                return jwt.decode(token, key, algorithms=["HS256"], **options)
            except InvalidSignatureError as e:
                failure = e
        raise failure or InvalidSignatureError("no signing key")

    def mac(self, message: str, *, key: str | None = None) -> str:
        """An HMAC-SHA256 with the current signing key (short-lived signatures, such as links).

        Returns:
            Hex digest.
        """
        return hmac.new((key or self.signing_key).encode(), message.encode(), "sha256").hexdigest()

    def mac_matches(self, message: str, signature: str, length: int = 64) -> bool:
        """Whether a signature was made by the current or a previous signing key.

        Returns:
            True when one of them made it (constant-time comparison).
        """
        given = signature.encode()
        return any(
            hmac.compare_digest(self.mac(message, key=k)[:length].encode(), given)
            for k in self._verifying.values()
        )

    def mint(self, claims: dict[str, Any], ttl: int | None) -> tuple[str, int, str]:
        """Sign a session token.

        Args:
            claims: aud (application id), sub, agt, cid, tags, lim, crd, grp.
            ttl: Requested lifetime in seconds (capped by the deployment maximum).

        Returns:
            (token, expires_at epoch seconds, token id).
        """
        now = int(time.time())
        exp = now + max(30, min(ttl or self.default_ttl, self.max_ttl))
        jti = secrets.token_hex(16)
        # ims: the issue time in milliseconds, so a revocation separates tokens of the same second.
        ims = int(time.time() * 1000)
        payload = {**claims, "iss": ISSUER, "iat": now, "ims": ims, "exp": exp, "jti": jti}
        return self.sign(payload), exp, jti

    def mint_worker(self, claims: dict[str, Any], ttl: int) -> tuple[str, str]:
        """Sign a capability worker's call token (one turn or run, a few minutes at most).

        Args:
            claims: aud (application), sub (the person), cid (conversation), agt, tags, tid (the
                turn or run), srv (the worker), mcl (model calls allowed).
            ttl: Lifetime in seconds (at most 600).

        Returns:
            (token, token id).
        """
        now = int(time.time())
        jti = secrets.token_hex(16)
        exp = now + max(10, min(ttl, 600))
        payload = {**claims, "iss": WORKER_ISSUER, "iat": now, "exp": exp, "jti": jti}
        return self.sign(payload), jti

    def verify_worker(self, token: str) -> dict[str, Any]:
        """Verify a capability worker's call token.

        Returns:
            Its claims.

        Raises:
            Unauthorized: Expired, forged, malformed, or not a worker token (a session token or a
                key is refused).
        """
        try:
            return self.unsign(
                token,
                issuer=WORKER_ISSUER,
                options={
                    "require": ["exp", "iat", "jti", "sub", "aud", "tid", "cid", "agt"],
                    "verify_aud": False,
                },
            )
        except jwt.PyJWTError as e:
            raise Unauthorized("Worker token expired or invalid.", code="token") from e

    def verify(self, token: str) -> SessionClaims:
        """Verify a session token.

        Args:
            token: The presented JWT.

        Returns:
            Its claims.

        Raises:
            Unauthorized: Expired, forged or malformed.
        """
        try:
            p = self.unsign(
                token,
                issuer=ISSUER,
                options={"require": ["exp", "iat", "jti", "sub", "aud"], "verify_aud": False},
            )
        except jwt.PyJWTError as e:
            raise Unauthorized("Session expired or invalid.", code="token") from e
        return SessionClaims(
            application_id=str(p["aud"]),
            subject=str(p["sub"]),
            agent=str(p.get("agt", "")),
            conversation_id=str(p.get("cid", "")),
            token_id=str(p["jti"]),
            expires_at=int(p["exp"]),
            tags=[str(t) for t in p.get("tags") or []],
            limits=_limits(p.get("lim")),
            has_credential=bool(p.get("crd")),
            console_user=str(p["usr"]) if p.get("usr") else None,
            model=str(p["mdl"]) if p.get("mdl") else None,
            voice=str(p["voc"]) if p.get("voc") else None,
            voice_engine="server" if p.get("ven") == "server" else "browser",
            speech_tts=str(p["spt"]) if p.get("spt") else None,
            speech_stt=str(p["sps"]) if p.get("sps") else None,
            storage_mode=str(p["stm"]) if p.get("stm") in {"evokai", "external"} else None,
            issued_at=int(p["ims"]) / 1000 if p.get("ims") else float(p["iat"]),
            groups=[str(x) for x in p.get("grp") or []],
            developer=p.get("dev") is True,
            page=str(p["pge"]) if p.get("pge") else None,
            guest=bool(p.get("pge")) and p.get("gst") is not False,
            person=[str(x) for x in p.get("per") or []],
            environment="test" if p.get("env") == "test" else "production",
        )
