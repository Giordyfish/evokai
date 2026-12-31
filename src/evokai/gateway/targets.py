"""Where a request goes when a rule sends it to another model (``evokai.gateway.model_rules``).

The deployment is connected to that model already (an endpoint of ``EVOKAI_PROVIDERS_FILE``, or the
provider's usual variables), and its own key opens it: the person's credentials stay behind, with
every header that is not on ``HEADERS``.

The request keeps the format the tool speaks: Anthropic's Messages, OpenAI's Responses or chat
completions, Gemini's. Nothing is translated, so the model must be served in that format (many
servers of open models answer more than one of them).
"""

from __future__ import annotations

import json
import os
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlencode

from evokai import protection
from evokai.core.errors import ConfigError
from evokai.gateway import gemini
from evokai.gateway.masking import SIGNED
from evokai.llm.catalog import _key, _v1_base_url, bare, provider_of

HEADERS = frozenset({
    "accept",
    "accept-encoding",
    "anthropic-beta",
    "anthropic-version",
    "content-type",
    "openai-beta",
    "user-agent",
})
"""The headers of the tool that go to another model: none that says who the person is."""
QUERY = frozenset({"alt", "beta"})
KINDS = ("anthropic", "responses", "completions", gemini.GEMINI)
"""The formats the tools speak."""

Reason = str
"""Why a model cannot take a request: ``not_allowed`` (this deployment does not use it),
``protection`` (the data protection profile), ``connection`` (no address or key for it here) or
``format`` (it is not reached in the tool's format)."""


class Unusable(Exception):
    """A model that cannot take a request."""

    def __init__(self, model: str, reason: Reason) -> None:
        """Say which and why."""
        super().__init__(f"{model}: {reason}")
        self.model = model
        self.reason = reason


@dataclass(frozen=True)
class Target:
    """A model a request can be sent to."""

    model: str
    """``provider:model``."""
    base: str
    paths: Mapping[str, str]
    """The provider's path for each format it is reached in."""
    auth: Callable[[str], Awaitable[dict[str, str]]]
    """The headers that open it, for a format."""
    query: Mapping[str, str] = field(default_factory=dict)
    own_thoughts: bool = False
    """It can read what a model of the same family thought (its signed blocks)."""

    def serves(self, kind: str) -> bool:
        """Whether it is reached in a format.

        Returns:
            True when it is.
        """
        return kind in self.paths

    def url(self, kind: str, path: str, query: str) -> str:
        """The address of a call.

        Args:
            kind: The format.
            path: The path the tool called (``/v1/messages/count_tokens``).
            query: Its query.

        Returns:
            The address.
        """
        at = self.paths[kind]
        if kind == gemini.GEMINI:
            at = f"{at}/{bare(self.model)}:{path.rpartition(':')[2]}"
        elif path.endswith("/count_tokens"):
            at += "/count_tokens"
        kept = {k: v for k, v in parse_qsl(query) if k in QUERY} | dict(self.query)
        return f"{self.base}{at}" + (f"?{urlencode(kept)}" if kept else "")

    def body(self, kind: str, body: bytes) -> bytes:
        """The request for this model.

        Returns:
            The same request, with this model's name and without what only another could read.
        """
        said = json.loads(body)
        if kind != gemini.GEMINI:
            said["model"] = bare(self.model)
        if not self.own_thoughts:
            _forget_thoughts(said)
        return json.dumps(said, ensure_ascii=False, separators=(",", ":")).encode()

    async def headers(self, kind: str, raw: list[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
        """The headers of the call: the tool's that may go, and the deployment's key.

        Returns:
            (name, value) pairs.
        """
        out = []
        for name, value in raw:
            key = name.decode("latin-1").lower()
            if key == "anthropic-beta":  # how a sign-in with a subscription says what it is
                kept = [b for b in value.split(b",") if not b.strip().startswith(b"oauth-")]
                value = b",".join(kept)
            if key in HEADERS and value:
                out.append((name, value))
        opened = await self.auth(kind)
        return out + [(k.encode("latin-1"), v.encode("latin-1")) for k, v in opened.items()]


def _forget_thoughts(body: dict[str, Any]) -> None:
    items = body.get("input")
    if isinstance(items, list):
        body["input"] = [
            it for it in items if not (isinstance(it, dict) and str(it.get("type")) in SIGNED)
        ]
    for m in body.get("messages") or []:
        said = m.get("content") if isinstance(m, dict) else None
        if isinstance(said, list):
            kept = [b for b in said if not (isinstance(b, dict) and str(b.get("type")) in SIGNED)]
            m["content"] = kept or [{"type": "text", "text": "..."}]


_COMPATIBLE = {
    "completions": "/chat/completions",
    "responses": "/responses",
    "anthropic": "/messages",
}
_AZURE = {"completions": "/chat/completions", "responses": "/responses"}
_MESSAGES = {"anthropic": "/v1/messages"}


def _always(**headers: str) -> Callable[[str], Awaitable[dict[str, str]]]:
    async def auth(_kind: str) -> dict[str, str]:  # ruff: ignore[unused-async] (one shape)
        return {k.replace("_", "-"): v for k, v in headers.items()}

    return auth


def _identity(scope: str) -> Callable[[str], Awaitable[dict[str, str]]]:
    async def auth(_kind: str) -> dict[str, str]:
        from evokai.core.azure import token_provider

        token = _tokens.setdefault(scope, token_provider(scope))
        return {"authorization": f"Bearer {await token()}"}

    return auth


_tokens: dict[str, Any] = {}


def _compatible(model: str, base: str, key: str | None) -> Target:
    async def auth(kind: str) -> dict[str, str]:  # ruff: ignore[unused-async] (one shape)
        if not key:
            return {}
        both = {"authorization": f"Bearer {key}"}
        return {**both, "x-api-key": key} if kind == "anthropic" else both

    return Target(model, base.rstrip("/"), _COMPATIBLE, auth)


def _azure(model: str, base: str, version: str | None, key: str | None) -> Target:
    from evokai.core.azure import COGNITIVE_SERVICES

    key = key or os.environ.get("AZURE_OPENAI_API_KEY") or None
    auth = _always(api_key=key) if key else _identity(COGNITIVE_SERVICES)
    if (v1 := _v1_base_url(base)) is not None:
        return Target(model, v1, _AZURE, auth)
    if not version:
        raise Unusable(model, "connection")
    at = {"completions": f"/openai/deployments/{bare(model)}/chat/completions"}
    return Target(model, base.rstrip("/"), at, auth, {"api-version": version})


def _foundry(model: str, base: str, key: str | None) -> Target:
    from evokai.core.azure import FOUNDRY

    auth = _always(x_api_key=key) if key else _identity(FOUNDRY)
    return Target(model, base.rstrip("/"), _MESSAGES, auth, own_thoughts=True)


def _declared(model: str, e: Any) -> Target | None:
    """The target of an endpoint that says how it is reached.

    Returns:
        It; None when the endpoint says nothing.

    Raises:
        Unusable: It is reached in no format of the tools, or has no address.
    """
    if e is None or e.api in (None, "pydantic-ai"):
        return None
    if e.api not in ("openai-compatible", "azure", "anthropic-foundry", "anthropic", "mistral"):
        raise Unusable(model, "format")
    base = e.base_url or ("https://api.anthropic.com" if e.api == "anthropic" else None)
    if not base:
        raise Unusable(model, "connection")
    key = _key(e.api_key_env, provider_of(model))
    if e.api == "azure":
        return _azure(model, base, e.api_version, key)
    if e.api == "anthropic-foundry":
        return _foundry(model, base, key)
    if e.api == "openai-compatible":
        return _compatible(model, base, key)
    if not key:
        raise Unusable(model, "connection")
    if e.api == "anthropic":
        return Target(model, base.rstrip("/"), _MESSAGES, _always(x_api_key=key), own_thoughts=True)
    at = {"completions": "/v1/chat/completions"}
    return Target(model, base.rstrip("/"), at, _always(authorization=f"Bearer {key}"))


def _usual(model: str, upstreams: Mapping[str, str]) -> Target:
    """The target of a provider connected with its usual variables.

    Returns:
        It.

    Raises:
        Unusable: The variables are not set, or the provider is not reached in the tools' formats.
    """
    env = os.environ
    provider = provider_of(model)
    if provider == "azure" and (base := env.get("AZURE_OPENAI_ENDPOINT")):
        version = None if _v1_base_url(base) else env.get("OPENAI_API_VERSION")
        return _azure(model, base, version, None)
    if provider == "anthropic-foundry":
        resource = env.get("ANTHROPIC_FOUNDRY_RESOURCE")
        base = env.get("ANTHROPIC_FOUNDRY_BASE_URL") or (
            f"https://{resource}.services.ai.azure.com/anthropic" if resource else None
        )
        if base:
            return _foundry(model, base, env.get("ANTHROPIC_FOUNDRY_API_KEY") or None)
    if provider == "ollama" and (base := env.get("OLLAMA_BASE_URL")):
        root = base.rstrip("/").removesuffix("/v1")
        return _compatible(model, f"{root}/v1", env.get("OLLAMA_API_KEY") or None)
    if provider == "anthropic" and (key := env.get("ANTHROPIC_API_KEY")):
        auth = _always(x_api_key=key)
        return Target(model, upstreams["anthropic"], _MESSAGES, auth, own_thoughts=True)
    if provider == "openai" and (key := env.get("OPENAI_API_KEY")):
        return Target(model, upstreams["openai"], _AZURE, _always(authorization=f"Bearer {key}"))
    if provider == "mistral" and (key := env.get("MISTRAL_API_KEY")):
        at = {"completions": "/chat/completions"}
        return Target(model, upstreams["mistral"], at, _always(authorization=f"Bearer {key}"))
    if provider == "google-gla" and (key := env.get("GOOGLE_API_KEY") or env.get("GEMINI_API_KEY")):
        at = {gemini.GEMINI: "/v1beta/models"}
        return Target(model, upstreams["google"], at, _always(x_goog_api_key=key))
    if provider in ("bedrock", "google-vertex", "test", "function"):
        raise Unusable(model, "format")
    raise Unusable(model, "connection")


def find(svc: Any, gw: Any, model: str, kind: str) -> Target:
    """A model a rule names, ready for a request.

    Args:
        svc: Services.
        gw: The gateway: its data protection profile holds for this model as for any other.
        model: ``provider:model``.
        kind: The request's format.

    Returns:
        The target.

    Raises:
        Unusable: It cannot take the request.
    """
    if not svc.catalog.allowed(model):
        raise Unusable(model, "not_allowed")
    if not protection.model_verdict(gw, model, svc.settings.aws_region).allowed:
        raise Unusable(model, "protection")
    try:
        target = _declared(model, svc.catalog.providers.endpoint_of(model))
        if target is None:
            target = _usual(model, svc.gateway.upstreams)
    except ConfigError as e:
        raise Unusable(model, "connection") from e
    if not target.serves(kind):
        raise Unusable(model, "format")
    return target


def states(svc: Any, gw: Any, model: str) -> dict[str, Reason | None]:
    """Whether a model can take a request, in each format.

    Returns:
        Format to what prevents it (None: nothing).
    """
    out: dict[str, Reason | None] = {}
    for kind in KINDS:
        try:
            find(svc, gw, model, kind)
            out[kind] = None
        except Unusable as e:
            out[kind] = e.reason
    return out


KEY_HEADERS = {"anthropic": "x-api-key", gemini.GEMINI: "x-goog-api-key"}
"""Where an API key goes when it does not go in ``Authorization``."""


def of_subscription(kind: str, headers: Mapping[str, str], query: Mapping[str, str]) -> bool:
    """Whether a request carries a sign-in that belongs to its provider: it is never taken away.

    Whatever is not surely a key is taken for a sign-in. A request with no credential at all has
    none to respect: the person's gateway key says who they are. With an API key in its own place
    it is an API-key request, whatever else it carries: the rules are not looser for a second,
    made-up credential.

    Args:
        kind: The request's format.
        headers: The request's.
        query: The parameters of its address (Gemini takes a key there too).

    Returns:
        True for a sign-in.
    """
    if (at := KEY_HEADERS.get(kind)) and headers.get(at, "").strip():
        return False
    if kind == gemini.GEMINI and query.get("key", "").strip():
        return False
    said = headers.get("authorization", "")
    token = said[7:].strip() if said.lower().startswith("bearer ") else said.strip()
    if not token:
        return False
    if kind == "anthropic":
        return not token.startswith("sk-ant-api")
    if kind == gemini.GEMINI:
        return True  # an API key goes in its own header
    return token.count(".") == 2 and not token.startswith("sk-")
