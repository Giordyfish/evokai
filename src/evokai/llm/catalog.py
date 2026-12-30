"""Models: any pydantic-ai provider, behind an allow-list.

Model objects are built once and reused. A model whose provider endpoint the provider catalog
describes with a connection (``evokai.llm.providers``: an Azure resource and its deployment, Claude
in a Microsoft Foundry resource, a Vertex location, the base URL of an OpenAI-compatible EU
provider or of a self-hosted server) is built from it; Azure models without one from the standard
variables (``from_environment``), with a Microsoft Entra ID token when there is no key; Bedrock in
the deployment's region (or the endpoint's); anything else with pydantic-ai's ``infer_model``.
"""

from __future__ import annotations

import fnmatch
import logging
import os
from collections.abc import Callable, Iterable
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic_ai.models import Model, infer_model

from evokai.core.errors import ConfigError

log = logging.getLogger("evokai.llm")

AzureApi = Literal["chat", "responses"]
"""The API an agent's Azure OpenAI models are called with (the agent's ``azure_api``): Chat
Completions (the default) or the Responses API, which also takes function tools together with a
reasoning effort (GPT-6 refuses that pair on Chat Completions). Either way every request carries
the whole history and ``openai_store`` is off (``evokai.llm.policy``): with the Responses API the
reasoning of a step goes back to the model as its encrypted content, never by a stored id."""

KNOWN_PROVIDERS = {
    "github",
    "bedrock",
    "openai",
    "openai-chat",
    "openai-responses",
    "azure",
    "anthropic",
    "anthropic-foundry",
    "mistral",
    "google-gla",
    "google-vertex",
    "google",
    "google-cloud",
    "groq",
    "cohere",
    "ollama",
    "deepseek",
    "openrouter",
    "huggingface",
    "ovhcloud",
    "vllm",
    "lmstudio",
    "scaleway",
    "ionos",
    "stackit",
    "aleph-alpha",
    "mistral-eu",
    "mistral-us",
    "test",
    "function",
}
"""Model name prefixes: pydantic-ai's providers, and every provider of the catalog
(``register_providers``)."""


def register_providers(prefixes: set[str]) -> None:
    """Make the provider catalog's ids known prefixes (``scaleway:``, a deployment's ``our-vllm:``).

    Args:
        prefixes: Provider ids.
    """
    KNOWN_PROVIDERS.update(prefixes)


def normalize(model: str) -> str:
    """Give a model name its provider.

    Bare Bedrock ids (eu.anthropic…, with their own ':0') become 'bedrock:…'.

    Returns:
        provider:name.
    """
    prefix, sep, _ = model.partition(":")
    return model if sep and prefix in KNOWN_PROVIDERS else f"bedrock:{model}"


def bare(model: str) -> str:
    """The model name without the provider.

    Returns:
        e.g. eu.anthropic.claude-haiku-4-5-20251001-v1:0.
    """
    return normalize(model).partition(":")[2]


def provider_of(model: str) -> str:
    """The provider prefix of a model name.

    Returns:
        e.g. ``bedrock``.
    """
    return normalize(model).partition(":")[0]


def _key(env: str | None, provider: str) -> str | None:
    if env is None:
        return None
    value = os.environ.get(env)
    if not value:
        raise ConfigError(f"{provider}: the API key variable {env} is not set")
    return value


def _v1_base_url(endpoint: str) -> str | None:
    # The Azure OpenAI v1 API (``.../openai/v1``) and Foundry serverless endpoints
    # (``*.models.ai.azure.com``) take no api-version: a plain OpenAI client reaches them.
    stripped = endpoint.rstrip("/")
    if stripped.endswith("/v1"):
        return stripped
    if (urlsplit(stripped).hostname or "").endswith(".models.ai.azure.com"):
        return f"{stripped}/v1"
    return None


MODEL_KEEPALIVE_SECONDS = 120.0
"""How long an idle connection to an Azure model endpoint is kept for the next call (the HTTP
client's default is 5 seconds: a person's next message, seconds later, paid a new TCP and TLS
handshake). Below the 4 minutes after which Azure's load balancers drop an idle connection."""

_model_http: Any = None


def model_http_client() -> Any:
    """The HTTP client shared by the Azure OpenAI models: the SDK's defaults, longer keep-alive.

    Built once per process (its TLS context too), the first time a model needs it or at start
    (``evokai.warmup``).

    Returns:
        An ``httpx2.AsyncClient``.
    """
    global _model_http
    if _model_http is None:
        import httpx2
        from openai import DefaultAsyncHttpxClient

        _model_http = DefaultAsyncHttpxClient(
            limits=httpx2.Limits(
                max_connections=1000,
                max_keepalive_connections=100,
                keepalive_expiry=MODEL_KEEPALIVE_SECONDS,
            )
        )
    return _model_http


def azure_provider(
    base_url: str, api_version: str | None, key: str | None, *, http_client: Any = None
) -> Any:
    """A pydantic-ai Azure provider: the resource's key, or a Microsoft Entra ID token without one.

    Azure OpenAI and the OpenAI v1 endpoint of a Foundry resource
    (``https://<resource>.openai.azure.com/openai/v1`` or
    ``https://<resource>.services.ai.azure.com/openai/v1``, which also serves the Foundry models
    sold by Azure: DeepSeek, Llama, Mistral, Grok...) take an ``api-key`` or an Entra ID token for
    the ``https://cognitiveservices.azure.com/.default`` scope. Without a key (neither the
    endpoint's ``api_key_env`` nor ``AZURE_OPENAI_API_KEY``) the token comes from the managed
    identity (``evokai.core.azure``). A dated endpoint needs ``api_version``; a v1 one refuses it.
    https://learn.microsoft.com/en-us/azure/ai-foundry/openai/api-version-lifecycle
    https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/managed-identity

    Args:
        base_url: The resource (``https://<resource>.openai.azure.com``) or its v1 base URL.
        api_version: The data plane version of a dated endpoint (``2024-10-21``).
        key: The resource's key, or None.
        http_client: An ``httpx2.AsyncClient`` of its own (tests).

    Returns:
        ``pydantic_ai.providers.azure.AzureProvider``.

    Raises:
        ConfigError: A dated endpoint without an api_version, or a v1 one with it.
    """
    from pydantic_ai.providers.azure import AzureProvider

    v1 = _v1_base_url(base_url)
    if v1 is not None and api_version:
        raise ConfigError(f"azure: {base_url} is a v1 endpoint, which takes no api_version")
    if v1 is None and not api_version:
        raise ConfigError(f"azure: {base_url} needs an api_version (or a /openai/v1 base URL)")
    key = key or os.environ.get("AZURE_OPENAI_API_KEY") or None
    if http_client is None:
        http_client = model_http_client()
    if key is not None:
        return AzureProvider(
            azure_endpoint=base_url, api_version=api_version, api_key=key, http_client=http_client
        )
    from openai import AsyncAzureOpenAI, AsyncOpenAI

    from evokai.core.azure import COGNITIVE_SERVICES, token_provider

    token = token_provider(COGNITIVE_SERVICES)
    client: Any = (
        AsyncOpenAI(base_url=v1, api_key=token, http_client=http_client)
        if v1 is not None
        else AsyncAzureOpenAI(
            azure_endpoint=base_url,
            api_version=api_version,
            azure_ad_token_provider=token,
            http_client=http_client,
        )
    )
    return AzureProvider(openai_client=client)


def azure_openai_model(model: str, provider: Any, api: AzureApi = "chat") -> Model:
    """An Azure OpenAI deployment on Chat Completions or on the Responses API.

    Args:
        model: The deployment name.
        provider: Its ``AzureProvider`` (``azure_provider``).
        api: ``chat`` or ``responses`` (``AzureApi``).

    Returns:
        ``OpenAIChatModel`` or ``OpenAIResponsesModel``.
    """
    if api == "responses":
        from pydantic_ai.models.openai import OpenAIResponsesModel

        return OpenAIResponsesModel(model, provider=provider)
    from pydantic_ai.models.openai import OpenAIChatModel

    return OpenAIChatModel(model, provider=provider)


def anthropic_foundry_model(
    model: str, base_url: str, key: str | None, *, http_client: Any = None
) -> Model:
    """Claude in Microsoft Foundry: the Messages API of a Foundry resource.

    ``https://<resource>.services.ai.azure.com/anthropic`` with the deployment name as the model.
    The resource's key goes in ``x-api-key``; without one, an Entra ID token for the
    ``https://ai.azure.com/.default`` scope (the managed identity, ``evokai.core.azure``).
    https://learn.microsoft.com/en-us/azure/foundry/foundry-models/how-to/use-foundry-models-claude

    Args:
        model: The deployment name (``claude-sonnet-5-5``).
        base_url: The resource's ``/anthropic`` base URL.
        key: The resource's key, or None for Entra ID.
        http_client: An ``httpx2.AsyncClient`` of its own (tests).

    Returns:
        A pydantic-ai Anthropic model on an ``AsyncAnthropicFoundry`` client.

    Raises:
        ConfigError: The anthropic package is not installed (the 'azure' extra).
    """
    try:
        from anthropic import AsyncAnthropicFoundry
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider
    except ImportError as e:
        raise ConfigError("anthropic-foundry needs the 'azure' extra installed") from e
    if key is None:
        from evokai.core.azure import FOUNDRY, token_provider

        client = AsyncAnthropicFoundry(
            base_url=base_url,
            azure_ad_token_provider=token_provider(FOUNDRY),
            http_client=http_client,
        )
    else:
        client = AsyncAnthropicFoundry(base_url=base_url, api_key=key, http_client=http_client)
    return AnthropicModel(model, provider=AnthropicProvider(anthropic_client=client))


def from_environment(name: str, azure_api: AzureApi = "chat") -> Model | None:
    """An Azure model from the standard variables, when no catalog endpoint connects it.

    ``azure:<deployment>`` with ``AZURE_OPENAI_ENDPOINT`` and no ``AZURE_OPENAI_API_KEY`` (Entra ID;
    with a key pydantic-ai's own construction applies, except on the Responses API, which Evokai
    builds with the key the same way), ``anthropic-foundry:<deployment>`` with
    ``ANTHROPIC_FOUNDRY_BASE_URL`` or ``ANTHROPIC_FOUNDRY_RESOURCE`` (and
    ``ANTHROPIC_FOUNDRY_API_KEY``, or Entra ID without it).

    Args:
        name: ``provider:model``.
        azure_api: The API of an ``azure:`` model (``AzureApi``).

    Returns:
        The model, or None for the default construction.

    Raises:
        ConfigError: ``anthropic-foundry:`` without a base URL or resource.
    """
    provider, _, model = name.partition(":")
    env = os.environ
    if (
        provider == "azure"
        and env.get("AZURE_OPENAI_ENDPOINT")
        and (azure_api == "responses" or not env.get("AZURE_OPENAI_API_KEY"))
    ):
        endpoint = env["AZURE_OPENAI_ENDPOINT"]
        version = env.get("OPENAI_API_VERSION")
        if azure_api == "responses" and _v1_base_url(endpoint) is not None:
            # A v1 URL takes no api-version; the OpenAI SDK's variable may still be set for others.
            version = None
        return azure_openai_model(model, azure_provider(endpoint, version, None), azure_api)
    if provider == "anthropic-foundry":
        base = env.get("ANTHROPIC_FOUNDRY_BASE_URL") or (
            f"https://{env['ANTHROPIC_FOUNDRY_RESOURCE']}.services.ai.azure.com/anthropic"
            if env.get("ANTHROPIC_FOUNDRY_RESOURCE")
            else None
        )
        if base is None:
            raise ConfigError(
                "anthropic-foundry: declare an endpoint in EVOKAI_PROVIDERS_FILE or set "
                "ANTHROPIC_FOUNDRY_BASE_URL (or ANTHROPIC_FOUNDRY_RESOURCE)"
            )
        return anthropic_foundry_model(model, base, env.get("ANTHROPIC_FOUNDRY_API_KEY") or None)
    return None


def build_from_endpoint(
    name: str, endpoint: Any, aws_region: str, azure_api: AzureApi = "chat"
) -> Model | None:
    """A model built from its catalog endpoint's connection, when the endpoint has one.

    Args:
        name: ``provider:model``.
        endpoint: The endpoint (``evokai.llm.providers.Endpoint``) or None.
        aws_region: The deployment's region (Bedrock without a region of its own).
        azure_api: The API of a model on an ``api: azure`` endpoint (``AzureApi``).

    Returns:
        The model, or None to use the default construction.

    Raises:
        ConfigError: The endpoint lacks what its API needs, or the provider's package is not
        installed.
    """
    provider, _, model = name.partition(":")
    api = getattr(endpoint, "api", None)
    if endpoint is None or api in (None, "pydantic-ai"):
        return None
    if api == "bedrock":
        from pydantic_ai.models.bedrock import BedrockConverseModel
        from pydantic_ai.providers.bedrock import BedrockProvider

        return BedrockConverseModel(
            model, provider=BedrockProvider(region_name=endpoint.region or aws_region)
        )
    if api == "openai-compatible":
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider

        if not endpoint.base_url:
            raise ConfigError(f"{provider}: endpoint {endpoint.id} needs a base_url")
        key = _key(endpoint.api_key_env, provider) or "none"
        return OpenAIChatModel(
            model,
            provider=OpenAICompatibleProvider(provider, base_url=endpoint.base_url, api_key=key),
        )
    if api == "azure":
        if not endpoint.base_url:
            raise ConfigError(f"azure: endpoint {endpoint.id} needs a base_url")
        return azure_openai_model(
            model,
            azure_provider(
                endpoint.base_url, endpoint.api_version, _key(endpoint.api_key_env, provider)
            ),
            azure_api,
        )
    if api == "anthropic-foundry":
        if not endpoint.base_url:
            raise ConfigError(f"{provider}: endpoint {endpoint.id} needs a base_url")
        return anthropic_foundry_model(
            model, endpoint.base_url, _key(endpoint.api_key_env, provider)
        )
    if api == "mistral":
        from pydantic_ai.models.mistral import MistralModel
        from pydantic_ai.providers.mistral import MistralProvider

        return MistralModel(
            model,
            provider=MistralProvider(
                api_key=_key(endpoint.api_key_env, provider), base_url=endpoint.base_url
            ),
        )
    if api == "anthropic":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        return AnthropicModel(
            model,
            provider=AnthropicProvider(
                api_key=_key(endpoint.api_key_env, provider), base_url=endpoint.base_url
            ),
        )
    if api == "google-vertex":
        try:
            from pydantic_ai.models.google import GoogleModel
            from pydantic_ai.providers.google_cloud import GoogleCloudProvider
        except ImportError as e:
            raise ConfigError("google-vertex needs pydantic-ai-slim[google] installed") from e
        if not endpoint.location:
            raise ConfigError(
                f"{provider}: endpoint {endpoint.id} needs a location (e.g. europe-west4 or eu)"
            )
        return GoogleModel(
            model,
            provider=GoogleCloudProvider(project=endpoint.project, location=endpoint.location),
        )
    raise ConfigError(f"{provider}: unknown endpoint api {api}")


def matches(patterns: Iterable[str], model: str) -> bool:
    """Whether a model matches one of an application's ``allowed_models``.

    Returns:
        True if one does.
    """
    name = normalize(model)
    return any(fnmatch.fnmatchcase(name, normalize(p)) for p in patterns)


class ModelCatalog:
    """Models allowed in this deployment, built once and reused."""

    def __init__(
        self,
        allow: list[str],
        region: str,
        factory: Callable[[str], Model] | None = None,
        providers: Any = None,
    ) -> None:
        """Create the catalog.

        Args:
            allow: Glob patterns over provider:model.
            region: AWS region for Bedrock.
            factory: Builds a model from its name (tests).
            providers: The provider catalog (``evokai.llm.providers``); default the process's.
        """
        self.allow = allow
        self.region = region
        self._factory = factory
        self._providers = providers
        self._models: dict[str, Model] = {}
        self._responses: dict[str, Model] = {}

    @property
    def providers(self) -> Any:
        """The provider catalog.

        Returns:
            ``evokai.llm.providers.ProviderCatalog``.
        """
        if self._providers is None:
            from evokai.llm import providers

            return providers.current()
        return self._providers

    def allowed(self, model: str) -> bool:
        """Whether a model may be used here.

        Returns:
            True if it matches the allow-list.
        """
        name = normalize(model)
        return any(fnmatch.fnmatchcase(name, pat) for pat in self.allow)

    def get(self, model: str, azure_api: AzureApi = "chat") -> Model:
        """The model object for a name.

        Args:
            model: ``provider:model``.
            azure_api: The API of an Azure OpenAI model (the agent's ``azure_api``); other
                providers, and a catalog with a ``factory`` (tests), ignore it.

        Returns:
            A pydantic-ai model.

        Raises:
            ConfigError: The model is not allowed.
        """
        name = normalize(model)
        if not self.allowed(name):
            raise ConfigError(f"model not allowed: {name}")
        if azure_api == "responses" and name.startswith("azure:") and not self._factory:
            return self._azure_responses(name)
        hit = self._models.get(name)
        if hit:
            return hit
        if self._factory:
            built = self._factory(name)
        elif name.startswith("test:"):
            built = test_model()
        else:
            built = build_from_endpoint(name, self.providers.endpoint_of(name), self.region)
            if built is None:
                built = from_environment(name)
            if built is None and name.startswith("bedrock:"):
                from pydantic_ai.models.bedrock import BedrockConverseModel
                from pydantic_ai.providers.bedrock import BedrockProvider

                built = BedrockConverseModel(
                    bare(name), provider=BedrockProvider(region_name=self.region)
                )
            elif built is None:
                built = infer_model(name)
        self._models[name] = built
        return built

    def _azure_responses(self, name: str) -> Model:
        """An ``azure:`` model on the Responses API: its catalog endpoint, else the environment.

        Returns:
            An ``OpenAIResponsesModel``.

        Raises:
            ConfigError: Neither an ``api: azure`` endpoint nor ``AZURE_OPENAI_ENDPOINT`` connects
            it (pydantic-ai's own construction is Chat Completions only).
        """
        hit = self._responses.get(name)
        if hit:
            return hit
        endpoint = self.providers.endpoint_of(name)
        api = getattr(endpoint, "api", None)
        if api not in (None, "pydantic-ai", "azure"):
            # Never another resource than the one the catalog declares (its data protection facts).
            raise ConfigError(
                f"{name}: azure_api responses needs an api: azure endpoint, not {api}"
            )
        built = None
        if api == "azure":
            built = build_from_endpoint(name, endpoint, self.region, "responses")
        if built is None:
            built = from_environment(name, "responses")
        if built is None:
            raise ConfigError(
                f"{name}: azure_api responses needs an endpoint with api: azure in "
                "EVOKAI_PROVIDERS_FILE or AZURE_OPENAI_ENDPOINT"
            )
        profile = dict(getattr(built, "profile", None) or {})
        if not profile.get("openai_supports_encrypted_reasoning_content"):
            # The profile comes from the deployment name: one that does not start with the model's
            # name (``luna-prod``) is taken for a model that does not reason, and pydantic-ai then
            # asks for no encrypted reasoning, so a step's reasoning is not carried to the next.
            log.warning("azure_responses_unknown_reasoning", extra={"model": name})
        self._responses[name] = built
        return built


TEST_ANSWER = (
    "This is Evokai's test model: it answers with this text and calls no tools. Pick a real model "
    "in the agent's settings to talk to a language model."
)


def test_model() -> Model:
    """The ``test:`` model: a fixed answer and no tool calls, to try the flow without a provider.

    Returns:
        A pydantic-ai test model.
    """
    from pydantic_ai.models.test import TestModel

    return TestModel(call_tools=[], custom_output_text=TEST_ANSWER)
