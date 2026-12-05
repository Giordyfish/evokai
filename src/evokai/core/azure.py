"""Microsoft Entra ID tokens for Azure services, without keys: Managed Identity first.

Every Azure piece Evokai calls (Azure OpenAI and Foundry models, Claude in Foundry, Document
Intelligence, Container Apps dynamic sessions, Azure Monitor) takes either the resource's key or an
Entra ID bearer token. Without a key, the token comes from ``azure.identity``'s
``DefaultAzureCredential``: in Azure Container Apps that is the app's managed identity (a
user-assigned one when ``AZURE_CLIENT_ID`` names it), on a laptop the Azure CLI sign-in, in CI a
workload identity or a service principal (``AZURE_TENANT_ID``, ``AZURE_CLIENT_ID``,
``AZURE_CLIENT_SECRET``). One credential serves the whole process; it caches and refreshes its
tokens.

``azure-identity`` is an optional extra (``evokai[azure]``): nothing here is imported until a
keyless Azure connection is built, and a missing package is a configuration error that says which
extra to install.

Sources (read 26 November 2026):
https://learn.microsoft.com/en-us/python/api/azure-identity/azure.identity.aio.defaultazurecredential
https://learn.microsoft.com/en-us/azure/container-apps/managed-identity
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from evokai.core.errors import ConfigError

COGNITIVE_SERVICES = "https://cognitiveservices.azure.com/.default"
"""Azure OpenAI, the Foundry OpenAI v1 endpoint, Document Intelligence, Language."""
FOUNDRY = "https://ai.azure.com/.default"
"""Claude in Microsoft Foundry (the ``/anthropic`` endpoint of a Foundry resource)."""
DYNAMIC_SESSIONS = "https://dynamicsessions.io/.default"
"""Azure Container Apps dynamic sessions (a session pool's management endpoint)."""

TokenProvider = Callable[[], Awaitable[str]]

_credential: Any = None
_managed: dict[str | None, Any] = {}


def credential() -> Any:
    """The process's Entra ID credential (``azure.identity.aio.DefaultAzureCredential``).

    Returns:
        An async token credential.

    Raises:
        ConfigError: ``azure-identity`` is not installed.
    """
    global _credential
    if _credential is None:
        try:
            from azure.identity.aio import DefaultAzureCredential
        except ImportError as e:
            raise ConfigError(
                "a keyless Azure connection needs azure-identity: install the 'azure' extra"
            ) from e
        _credential = DefaultAzureCredential()
    return _credential


def set_credential(value: Any) -> None:
    """Use this credential (tests, or an application that builds its own); None resets it.

    It also forgets the managed identity credentials :func:`managed_identity` made.
    """
    global _credential
    _credential = value
    _managed.clear()


def available() -> bool:
    """Whether ``azure-identity`` is installed (the 'azure' extra), without importing it.

    Returns:
        True when a keyless Azure connection can be built.
    """
    from importlib.util import find_spec

    try:
        return find_spec("azure.identity") is not None
    except (ImportError, ValueError):
        return False


def managed_identity(client_id: str | None = None) -> Any:
    """A managed identity credential (``ManagedIdentityCredential``), one per client id.

    Unlike :func:`credential` it tries nothing else: no environment, no Azure CLI sign-in. For a
    component that must authenticate as the workload's identity and nothing else.

    Args:
        client_id: The client id of a user-assigned managed identity; None for the system-assigned
            one.

    Returns:
        An async token credential.

    Raises:
        ConfigError: ``azure-identity`` is not installed.
    """
    if client_id not in _managed:
        try:
            from azure.identity.aio import ManagedIdentityCredential
        except ImportError as e:
            raise ConfigError(
                "a managed identity needs azure-identity: install the 'azure' extra"
            ) from e
        _managed[client_id] = (
            ManagedIdentityCredential(client_id=client_id)
            if client_id
            else ManagedIdentityCredential()
        )
    return _managed[client_id]


def token_provider(scope: str, cred: Any = None) -> TokenProvider:
    """A function that returns a fresh bearer token for a scope, refreshed before it expires.

    Args:
        scope: The resource's ``.default`` scope (:data:`COGNITIVE_SERVICES`, :data:`FOUNDRY`,
            :data:`DYNAMIC_SESSIONS`).
        cred: The credential to ask (default: the process's, :func:`credential`); for example
            :func:`managed_identity`.

    Returns:
        An async callable returning the token (what the OpenAI and Anthropic SDKs call
        ``azure_ad_token_provider``).
    """
    cred = cred if cred is not None else credential()
    from azure.identity.aio import get_bearer_token_provider

    return get_bearer_token_provider(cred, scope)
