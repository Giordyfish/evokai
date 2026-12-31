"""The gateway proxy in the console (``/v1/admin/proxy``): setup values, status and settings.

- ``GET /setup`` (any gateway login): what the Connect page's Company network tab shows, the
  proxy's public address, the PAC and root certificate URLs, the providers it serves, the egress
  addresses for the providers' IP allowlists and the check page. Nothing secret.
- ``GET`` (the operator key, or a single sign-on role of operator or owner on ``*``): the status
  page, whether the proxy runs (its instances' heartbeats), the last day's PCs, people and requests,
  format alerts, refused organisations, unidentified requests, and the ``proxy`` settings.
- ``PUT /legal`` and ``DELETE /legal`` (deployment owners): the record that the organisation
  completed the legal checklist (``evokai.gateway.proxy.legal``), which ``evokai proxy`` needs
  before it starts; each writes an audit row (``proxy.legal_acknowledge``,
  ``proxy.legal_withdraw``).
- ``PUT /settings`` and ``DELETE /settings`` (deployment owners): the console setting ``proxy``
  (``allowed_orgs`` per provider, ``unidentified``, ``default_gateway``, ``sites``,
  ``block_ais``), which overrides the environment; each change writes an audit row. The proxy
  reads it within 30 seconds; the PAC served by this API process changes at once (PCs read it
  again within minutes).

The proxy itself is never switched from here: ``EVOKAI_PROXY=on`` on its own process. Gateway
module routes (404 ``module_disabled`` while it is off). See ``docs/gateway-proxy.md``.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from evokai import audit
from evokai.api.channel_routes import base_url
from evokai.api.deps import services
from evokai.api.gateway_admin_routes import Login, gateway_login
from evokai.api.proxy_routes import forget
from evokai.core import changes
from evokai.core.errors import BadRequest, Forbidden
from evokai.db.kinds import GATEWAY
from evokai.gateway import ai_services
from evokai.gateway.proxy import ca, catalogue, legal, sites, status
from evokai.gateway.proxy.service import SETTING
from evokai.identity import console
from evokai.identity.roles import at_least, authorize, highest
from evokai.services import Services

router = APIRouter(prefix="/v1/admin/proxy", tags=["gateway proxy"])
Svc = Annotated[Services, Depends(services)]

CHECK_URL = f"https://{catalogue.CHECK_HOST}"


def deployment_role(login: console.ConsoleLogin) -> str | None:
    """The caller's role on the whole deployment (the proxy is not one gateway's).

    Returns:
        ``owner`` for the operator key, the single sign-on role on ``*``, else None.
    """
    if login.kind == "op":
        return "owner"
    if login.kind == "sso":
        return highest(login.roles.get("*"))
    return None


def _egress(svc: Services) -> list[str]:
    return [x.strip() for x in (svc.settings.proxy_egress_ips or "").split(",") if x.strip()]


@router.get("/setup", dependencies=[Depends(gateway_login)])
async def proxy_setup(request: Request, svc: Svc) -> dict[str, Any]:
    """What a PC needs to go through the proxy (the Connect page's Company network tab).

    Returns:
        configured, publicAddress, pacUrl, caUrl, caDerUrl, pacFallback, providers (served),
        egressIps, checkUrl.
    """
    from evokai.api.proxy_routes import _enabled

    s = svc.settings
    base = base_url(request, svc)
    address = (s.proxy_public_address or "").strip() or None
    has_ca = bool(s.proxy_ca_cert)
    return {
        "configured": bool(address and has_ca),
        "publicAddress": address,
        "pacUrl": f"{base}/proxy.pac" if address else None,
        "caUrl": f"{base}/proxy/ca.crt" if has_ca else None,
        "caDerUrl": f"{base}/proxy/ca.crt?format=der" if has_ca else None,
        "pacFallback": s.proxy_pac_fallback,
        "providers": await _enabled(svc),
        "egressIps": _egress(svc),
        "checkUrl": CHECK_URL,
    }


async def _settings_view(svc: Services) -> dict[str, Any]:
    s = svc.settings
    environment = {
        "allowed_orgs": {k: list(v) for k, v in (s.proxy_allowed_orgs or {}).items()},
        "unidentified": s.proxy_unidentified,
        "default_gateway": s.proxy_default_gateway,
        "sites": [x.as_dict() for x in sites.parse(s.proxy_sites, strict=False)],
        ai_services.SETTING: ai_services.chosen(s, None).stored(),
    }
    stored = await svc.store.console_settings.get(SETTING)
    effective = dict(environment)
    effective["sites"] = [x.as_dict() for x in sites.effective(s, stored)]
    effective[ai_services.SETTING] = ai_services.chosen(s, stored).stored()
    if isinstance(stored, dict):
        if isinstance(stored.get("allowed_orgs"), dict):
            effective["allowed_orgs"] = stored["allowed_orgs"]
        if stored.get("unidentified") in ("block", "record"):
            effective["unidentified"] = stored["unidentified"]
        if isinstance(stored.get("default_gateway"), str):
            effective["default_gateway"] = stored["default_gateway"] or None
    return {
        "value": effective,
        "environment": environment,
        "stored": stored is not None,
        "sitesStored": isinstance(stored, dict) and isinstance(stored.get("sites"), list),
    }


@router.get("")
async def proxy_status(svc: Svc, login: Login) -> dict[str, Any]:
    """The proxy's status page.

    Returns:
        switch (``EVOKAI_PROXY`` as this API process reads it), configured, running, instances
        (the running ones and those gone for less than an hour, with their state and open
        connections), providers, used (the providers with a host the CA covers), reads (those
        hosts),
        pacFallback, lastDay (requests, people, accounts, pcs (None when
        no instance counts PCs),
        unidentified, surfaces, formatAlerts, refusedOrgs), sites (attempts per listed site over the
        last 7 days), ais (the same per blocked AI service, by id), settings,
        gateways, catalogue, canEdit, legal (the legal checklist's record,
        with ``warning`` while a proxy runs without it).

    Raises:
        Forbidden: Not an operator or owner of the deployment.
    """
    from evokai.api.proxy_routes import _enabled

    role = deployment_role(login)
    if not at_least(role, "operator"):
        raise Forbidden("The proxy's status needs the operator role on every gateway.", code="role")
    gws = list(await svc.store.applications.all(GATEWAY))
    names = {g.id: g.name for g in gws}
    beats = await status.heartbeats(svc.db)
    day = await status.last_day(svc.db, names)
    counted = [b["pcs24h"] for b in beats if b["running"] and b["pcs24h"] is not None]
    # None: no running instance counts PCs (the addresses it sees are not the PCs' own).
    day["pcs"] = sum(counted) if counted else None
    s = svc.settings
    served = await _enabled(svc)
    used, hosts = ca.read(served, s.proxy_ca_cert)
    attempts = status.site_attempts(beats)
    ais = {k: v for k, v in attempts.items() if k.startswith(ai_services.ENTRY)}
    return {
        "switch": s.proxy,
        "configured": bool((s.proxy_public_address or "").strip() and s.proxy_ca_cert),
        "publicAddress": (s.proxy_public_address or "").strip() or None,
        "running": any(b["running"] for b in beats),
        "instances": [{k: v for k, v in b.items() if k != "sites"} for b in beats if b["listed"]],
        "providers": served,
        "used": used,
        "reads": [h.entry for h in hosts],
        "pacFallback": s.proxy_pac_fallback,
        "lastDay": day,
        "sites": {k: v for k, v in attempts.items() if k not in ais},
        "ais": {k.removeprefix(ai_services.ENTRY): v.get(sites.BLOCK, 0) for k, v in ais.items()},
        "settings": await _settings_view(svc),
        "gateways": [{"id": g.id, "slug": g.slug, "name": g.name} for g in gws],
        "catalogue": list(catalogue.INTERCEPTED),
        "canEdit": login.deployment_owner,
        "legal": await _legal_view(svc, beats),
    }


async def _legal_view(svc: Services, beats: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The legal checklist's record, and whether the console must warn about it.

    Returns:
        ``legal.view`` with ``warning``: a proxy runs (or ran before the check) and nothing is
        recorded.
    """
    beats = beats if beats is not None else await status.heartbeats(svc.db)
    out = legal.view(await legal.stored(svc.store))
    out["warning"] = not out["acknowledged"] and (
        out["grandfathered"] or any(b["running"] for b in beats)
    )
    return out


ORG = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,80}$")]


class ProxySite(BaseModel):
    """A site the PAC sends to the proxy: not one of a provider a gateway enables."""

    model_config = ConfigDict(extra="forbid")
    host: str = Field(max_length=260)
    """An exact name (``chat.example.com``) or every subdomain of a domain (``*.example.com``,
    which does not match ``example.com`` itself)."""
    action: str
    """``block`` (the proxy refuses it) or ``pass`` (tunnelled unread, only counted)."""
    description: str | None = Field(default=None, max_length=500)
    """Why the site is listed, plain text (the console shows it; the proxy never reads it)."""


class ProxySettings(BaseModel):
    """The ``proxy`` console setting (it overrides ``EVOKAI_PROXY_*`` of the same names)."""

    model_config = ConfigDict(extra="forbid")
    allowed_orgs: dict[str, list[ORG]] = Field(default_factory=dict)
    """Per catalogue provider (``anthropic``, ``openai``, ``github``), the organisations whose
    accounts may pass; a provider not listed, or listed empty, is not checked."""
    unidentified: Literal["block", "record"] = "block"
    """``block`` (refuse with a message) or ``record`` (let through on the default gateway)."""
    default_gateway: str | None = Field(default=None, max_length=80)
    """The gateway (slug or id) of unidentified requests in ``record``."""
    sites: list[ProxySite] | None = None
    """The site list (at most 500). Left out, the list saved before is kept (or, with none saved,
    ``EVOKAI_PROXY_SITES`` keeps applying); sent, even empty, it replaces it."""
    block_ais: ai_services.AiBlocks | None = None
    """The AI services blocked (``GET /v1/admin/ai-services`` lists them). Left out, the choice
    saved before is kept (or, with none saved, ``EVOKAI_PROXY_BLOCK_AIS``)."""


@router.put("/settings")
async def put_proxy_settings(
    body: ProxySettings, request: Request, svc: Svc, login: Login
) -> dict[str, Any]:
    """Set the ``proxy`` console setting (deployment owners), with an audit row.

    Returns:
        The settings, as the status page shows them.

    Raises:
        BadRequest: An unknown provider, too many organisations, an unknown default gateway, or a
            site the list cannot hold (``proxy_site_invalid``, ``proxy_site_ip``,
            ``proxy_site_suffix``, ``proxy_site_action``, ``proxy_site_catalogue``,
            ``proxy_site_duplicate``, ``proxy_sites_too_many``), or an AI service the catalogue
            does not have (``ai_service_unknown``).
    """
    from evokai.api.proxy_routes import _enabled

    authorize(request, deployment_role(login), svc.settings.base_path)
    orgs: dict[str, list[str]] = {}
    for provider, values in body.allowed_orgs.items():
        if provider not in catalogue.INTERCEPTED:
            raise BadRequest(f"Unknown provider: {provider}.", code="proxy_provider")
        if len(values) > 50:
            raise BadRequest("At most 50 organisations per provider.", code="proxy_orgs")
        clean = sorted({v.strip() for v in values if v.strip()})
        if clean:
            orgs[provider] = clean
    default = (body.default_gateway or "").strip() or None
    if default is not None:
        gw = await svc.store.applications.one(default, GATEWAY)
        if gw is None:
            raise BadRequest("Unknown gateway.", code="unknown_gateway")
        default = gw.slug
    stored = await svc.store.console_settings.get(SETTING)
    listed: list[dict[str, str]] | None = None
    if body.sites is not None:
        try:
            listed = [
                x.as_dict()
                for x in sites.parse(
                    [x.model_dump(exclude_none=True) for x in body.sites],
                    strict=True,
                    served=ca.read(await _enabled(svc), svc.settings.proxy_ca_cert)[0],
                    kept=[x.entry for x in sites.effective(svc.settings, stored)],
                )
            ]
        except sites.SiteError as e:
            raise BadRequest(e.message, code=e.code) from e
    elif isinstance(stored, dict) and isinstance(stored.get("sites"), list):
        listed = stored["sites"]
    before = await _settings_view(svc)
    # An empty string, not null: the proxy reads a string as the console's choice (none here),
    # where a missing value would let EVOKAI_PROXY_DEFAULT_GATEWAY apply again.
    value: dict[str, Any] = {
        "allowed_orgs": orgs,
        "unidentified": body.unidentified,
        "default_gateway": default or "",
    }
    if listed is not None:
        value["sites"] = listed
    if body.block_ais is not None:
        value[ai_services.SETTING] = ai_services.checked(body.block_ais)
    elif isinstance(stored, dict) and ai_services.SETTING in stored:
        value[ai_services.SETTING] = stored[ai_services.SETTING]
    await svc.store.console_settings.put(SETTING, value, login.actor)
    forget()
    changes.announce(svc, "proxy")
    await audit.record(
        request, login, "proxy.settings", target="proxy", before=before["value"], after=value
    )
    return await _settings_view(svc)


@router.delete("/settings")
async def delete_proxy_settings(request: Request, svc: Svc, login: Login) -> dict[str, Any]:
    """Forget the console setting (deployment owners): the environment applies again.

    Returns:
        The settings that apply now.
    """
    authorize(request, deployment_role(login), svc.settings.base_path)
    before = await _settings_view(svc)
    await svc.store.console_settings.delete(SETTING)
    forget()
    changes.announce(svc, "proxy")
    await audit.record(
        request, login, "proxy.settings_reset", target="proxy", before=before["value"]
    )
    return await _settings_view(svc)


class LegalRecord(BaseModel):
    """The organisation's statement that it completed the proxy's legal checklist."""

    model_config = ConfigDict(extra="forbid")
    items: list[str] = Field(default_factory=list, max_length=20)
    """Every item of the checklist (``workers``, ``notice``, ``dpia``, ``retention``, ``access``,
    ``ca_key``): all are needed."""
    note: str = Field(default="", max_length=legal.MAX_NOTE)
    """Where the documents are kept (the agreement or authorisation, the notice, the DPIA), plain
    text."""


@router.put("/legal")
async def put_proxy_legal(
    body: LegalRecord, request: Request, svc: Svc, login: Login
) -> dict[str, Any]:
    """Record that the organisation completed the legal checklist (deployment owners).

    ``evokai proxy`` starts only once it is recorded (a proxy that ran before this check keeps
    running, with a warning, until it is). Who and when are kept, with an audit row
    (``proxy.legal_acknowledge``).

    Returns:
        The record, as the status page shows it.

    Raises:
        BadRequest: An item missing or unknown (``proxy_legal_incomplete``).
    """
    authorize(request, deployment_role(login), svc.settings.base_path)
    try:
        value = await legal.acknowledge(svc.store, login.actor, body.items, body.note)
    except ValueError as e:
        raise BadRequest(
            f"The legal checklist is not complete: {e}.", code="proxy_legal_incomplete"
        ) from e
    await audit.record(
        request,
        login,
        "proxy.legal_acknowledge",
        target="proxy",
        after={k: v for k, v in value["acknowledged"].items() if k != "by"},
    )
    return await _legal_view(svc)


@router.delete("/legal")
async def delete_proxy_legal(request: Request, svc: Svc, login: Login) -> dict[str, Any]:
    """Withdraw the record (deployment owners): ``evokai proxy`` refuses its next start.

    A running proxy keeps running until it stops. Audited as ``proxy.legal_withdraw``.

    Returns:
        The record, as the status page shows it.
    """
    authorize(request, deployment_role(login), svc.settings.base_path)
    before = legal.view(await legal.stored(svc.store), people=False)
    await legal.withdraw(svc.store, login.actor)
    await audit.record(request, login, "proxy.legal_withdraw", target="proxy", before=before)
    return await _legal_view(svc)
