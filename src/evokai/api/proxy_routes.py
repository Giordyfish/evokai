"""The gateway proxy's public files, served by the API (the proxy itself runs as ``evokai proxy``).

- ``GET {base}/proxy.pac``: the PAC file PCs are configured with: the AI hosts of the providers
  enabled on active gateways (and served by this build's adapters), the listed sites (``block``
  and ``pass``, ``evokai.gateway.proxy.sites``), the blocked AI services
  (``evokai.gateway.ai_services``) and the check host go to
  ``EVOKAI_PROXY_PUBLIC_ADDRESS``, everything else direct. 404 until that address is set.
- ``GET {base}/proxy/ca.crt``: the root to distribute (``?format=der`` for DER), read from
  ``EVOKAI_PROXY_CA_CERT``. The API never reads the CA's key.

Both are public: they hold nothing secret. They belong to the gateway module (mounted with its
``require_module`` dependency: 404 ``module_disabled`` while it is off). Not in the OpenAPI
document: their contract is the PAC format and X.509.
"""

from __future__ import annotations

import time
from typing import Any

from cryptography.hazmat.primitives import serialization
from fastapi import APIRouter, Request
from starlette.responses import Response

from evokai.core.errors import NotFound
from evokai.db.kinds import GATEWAY
from evokai.gateway import ai_services
from evokai.gateway.proxy import ca, catalogue, sites
from evokai.gateway.proxy.adapters import providers_with_adapters

router = APIRouter(include_in_schema=False)

PAC_TTL = 30
"""Seconds the API keeps the list of enabled providers and the site list (a save in the console
forgets them at once: ``forget``)."""
_cache: dict[str, Any] = {}


def forget() -> None:
    """Drop the cached providers and sites (after the ``proxy`` setting changes)."""
    _cache.clear()


async def _enabled(svc: Any) -> list[str]:
    """The catalogue providers served (cached for ``PAC_TTL`` seconds).

    Returns:
        The providers.
    """
    hit = _cache.get("providers")
    if hit is not None and hit[0] > time.monotonic():
        return hit[1]
    enabled: set[str] = set()
    for app in await svc.store.applications.all(GATEWAY):
        if app.status == "active":
            enabled.update((app.gateway or {}).get("providers") or [])
    served = catalogue.served(enabled, providers_with_adapters())
    _cache["providers"] = (time.monotonic() + PAC_TTL, served)
    return served


async def _refused(svc: Any) -> tuple[list[sites.Site], ai_services.AiBlocks]:
    """The sites and the choice of AI services that apply (cached for ``PAC_TTL`` seconds).

    Returns:
        Them.
    """
    from evokai.gateway.proxy.service import SETTING

    hit = _cache.get("sites")
    if hit is not None and hit[0] > time.monotonic():
        return hit[1]
    stored = await svc.store.console_settings.get(SETTING)
    found = (sites.effective(svc.settings, stored), ai_services.chosen(svc.settings, stored))
    _cache["sites"] = (time.monotonic() + PAC_TTL, found)
    return found


@router.get("/proxy.pac")
async def proxy_pac(request: Request) -> Response:
    """The PAC file.

    Returns:
        ``application/x-ns-proxy-autoconfig``.

    Raises:
        NotFound: No public address of the proxy is configured.
    """
    svc = request.app.state.services
    address = (svc.settings.proxy_public_address or "").strip()
    if not address:
        raise NotFound("The gateway proxy is not configured.", code="proxy_not_configured")
    served = await _enabled(svc)
    hosts = ca.signable(catalogue.intercepted(served), svc.settings.proxy_ca_cert)
    listed, ais = await _refused(svc)
    blocks = ai_services.Blocks(ai_services.blocked(ais, read=served, spare=served))
    text = catalogue.pac(
        hosts,
        address,
        fallback=svc.settings.proxy_pac_fallback,
        blocked=[x.host for x in listed if x.action == sites.BLOCK],
        passed=[x.host for x in listed if x.action == sites.PASS],
        services=blocks.domains,
    )
    return Response(
        text,
        media_type="application/x-ns-proxy-autoconfig",
        headers={"cache-control": "max-age=300"},
    )


@router.get("/proxy/ca.crt")
async def proxy_ca(request: Request, format: str = "pem") -> Response:
    """The root certificate to distribute.

    Returns:
        PEM (``application/x-pem-file``) or DER (``application/pkix-cert``).

    Raises:
        NotFound: No CA certificate is configured.
    """
    svc = request.app.state.services
    if not svc.settings.proxy_ca_cert:
        raise NotFound("The gateway proxy is not configured.", code="proxy_not_configured")
    try:
        root = ca.root_of(ca.material(svc.settings.proxy_ca_cert, "EVOKAI_PROXY_CA_CERT"))
    except ca.CaError as e:
        raise NotFound(
            "The gateway proxy's certificate cannot be read.", code="proxy_not_configured"
        ) from e
    if format == "der":
        return Response(
            root.public_bytes(serialization.Encoding.DER),
            media_type="application/pkix-cert",
            headers={"content-disposition": 'attachment; filename="evokai-proxy-root.cer"'},
        )
    return Response(
        root.public_bytes(serialization.Encoding.PEM),
        media_type="application/x-pem-file",
        headers={"content-disposition": 'attachment; filename="evokai-proxy-root.crt"'},
    )
