"""Whether OpenAI signed the login a request carries.

A ChatGPT login is a JWT that names a person: anybody can write one. OpenAI publishes the keys it
signs with, so a made-up one is told from a real one before anything it says counts. Whether a
real one is still good is the provider's to say: its expiry is not looked at here.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

import httpx
import jwt

from evokai.core import outbound
from evokai.core.errors import AppError
from evokai.core.util import TtlCache
from evokai.gateway.proxy.identity import Key

log = logging.getLogger("evokai.gateway.proxy")

ISSUER = "https://auth.openai.com"
KEYS = f"{ISSUER}/.well-known/jwks.json"
KEYS_SECONDS = 12 * 3600
RETRY_SECONDS = 300
"""The keys are asked for again at most this often, whatever the requests say."""
WAIT_SECONDS = 5

Word = Literal["genuine", "forged", "unknown", "unreachable"]
"""``unknown``: signed with a key, or by an issuer, that is not among those published.
``unreachable``: the published keys could not be read."""


class Signatures:
    """The signatures of ChatGPT logins, checked against OpenAI's published keys."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        """Start with no keys: the first login asks for them.

        Args:
            http: The client.
        """
        self.http = http
        self._keys: dict[str, Any] = {}
        self._read: float | None = None
        self._asked: float | None = None
        self._lock = asyncio.Lock()
        self._said: TtlCache[str, Word] = TtlCache(max_items=20_000, ttl_seconds=3600)

    async def check(self, key: Key) -> Word:
        """Tell whether a login is OpenAI's.

        Args:
            key: The login (``Key.kind`` ``jwt``).

        Returns:
            The word.
        """
        if (said := self._said.get(key.digest)) is not None:
            return said
        try:
            head = jwt.get_unverified_header(key.value)
        except jwt.PyJWTError:
            head = {}
        kid = head.get("kid")
        if head.get("alg") != "RS256" or not isinstance(kid, str):
            # OpenAI's always say both. Without the keys at hand nothing is decided on this alone.
            await self._load(None)
            return "forged" if self._keys else "unreachable"
        await self._load(kid)
        if not self._keys:
            return "unreachable"
        if kid not in self._keys:
            return "unknown"
        said = await asyncio.to_thread(self._verify, key.value, self._keys[kid])
        self._said.set(key.digest, said)
        return said

    @staticmethod
    def _verify(token: str, key: Any) -> Word:
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                options={
                    "verify_exp": False,
                    "verify_nbf": False,
                    "verify_iat": False,
                    "verify_aud": False,
                },
            )
        except jwt.PyJWTError:
            return "forged"
        return "genuine" if str(claims.get("iss") or "").rstrip("/") == ISSUER else "unknown"

    async def _load(self, kid: str | None) -> None:
        """Read the published keys, when they are old or do not have the one asked for."""
        async with self._lock:
            now = asyncio.get_running_loop().time()
            fresh = self._read is not None and now - self._read < KEYS_SECONDS
            if fresh and (kid is None or kid in self._keys):
                return
            if self._asked is not None and now - self._asked < RETRY_SECONDS:
                return
            self._asked = now
            try:
                async with asyncio.timeout(WAIT_SECONDS):
                    r = await outbound.request(
                        self.http, "GET", KEYS, timeout=WAIT_SECONDS, what="OpenAI's keys"
                    )
                r.raise_for_status()
                found = _usable(r.json())
            except (httpx.HTTPError, AppError, ValueError, TimeoutError) as e:
                log.warning("proxy_openai_keys_not_read", extra={"error_type": type(e).__name__})
                return
            if found:
                self._keys, self._read = found, now


def _usable(data: Any) -> dict[str, Any]:
    keys = data.get("keys") if isinstance(data, dict) else None
    out = {}
    for k in keys[:50] if isinstance(keys, list) else []:
        if isinstance(k, dict) and isinstance(k.get("kid"), str) and k.get("use", "sig") == "sig":
            try:
                out[k["kid"]] = jwt.PyJWK(k, algorithm="RS256").key
            except jwt.PyJWTError:
                continue
    return out
