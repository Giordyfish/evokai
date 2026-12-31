"""The catalogue of AI services (``GET /v1/admin/ai-services``), for the pages that block them.

Any gateway login reads it. Nothing in it is secret or about a person: what is blocked belongs to
the company proxy's settings (``PUT /v1/admin/proxy/settings``, ``block_ais``), to a gateway for the
computers that join it (``PATCH /v1/admin/gateways/{id}``, ``block_ais``) and, on a computer with
Evokai Desktop, to the person (``PUT /v1/desktop/ais``). See ``evokai.gateway.ai_services``.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from evokai.api.gateway_admin_routes import gateway_login
from evokai.gateway import ai_services

router = APIRouter(prefix="/v1/admin/ai-services", tags=["gateway proxy"])


@router.get("", dependencies=[Depends(gateway_login)])
async def list_ai_services() -> dict[str, Any]:
    """The AI services that can be blocked.

    Returns:
        regions and kinds (in the order to show them), items (id, name, company, country and region
        of the company, kinds, domains, and provider for a service Evokai itself can read).
    """
    return {
        "regions": list(ai_services.REGIONS),
        "kinds": list(ai_services.KINDS),
        "items": [s.view() for s in ai_services.catalogue().values()],
    }
