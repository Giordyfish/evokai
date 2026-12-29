"""The organisation's record that it completed the proxy's legal checklist (docs/gateway-proxy.md).

The proxy reads what employees' PCs send to the AI providers: a check on the use of a work tool
(art. 4 of the Statuto dei lavoratori, Law 300/1970) and a processing of employees' personal data
(art. 13 notice, DPIA, record of processing). ``evokai proxy`` therefore starts only once a
deployment owner recorded on the console that the checklist is done (``PUT
/v1/admin/proxy/legal``, audited as ``proxy.legal_acknowledge``): who, when, the items and a note
on where the documents are kept. The record lives in the console settings table (key
``proxy.legal``).

A deployment whose proxy already ran before this check existed is not stopped: at its next start
the proxy finds traces of its own past work (heartbeats, identity bindings, usage rows with a
surface), records that the deployment was **grandfathered** and keeps running, with a warning in
its log, on the console's Proxy page and in every GDPR pack until an owner records the checklist.
Withdrawing the record (``DELETE``) clears both and is remembered (``withdrawn``): the proxy then
refuses its next start, traces of past work or not, until an owner records the checklist again.
"""

from __future__ import annotations

import logging
from typing import Any

import sqlalchemy as sa

from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.gateway.tools import DATA

log = logging.getLogger("evokai.gateway.proxy")

SETTING = "proxy.legal"
"""The console setting that holds the record (never matched by ``proxy.status:%``)."""
CHECKLIST = ("workers", "notice", "dpia", "retention", "access", "ca_key")
"""The items of the legal checklist, in the order ``docs/gateway-proxy.md`` lists them:
``workers`` (art. 4 of the Statuto dei lavoratori: an agreement with the workers'
representatives, the Ispettorato's authorisation, or counsel's written assessment), ``notice``
(art. 13 GDPR, given to every person whose PC goes through the proxy), ``dpia`` (art. 35),
``retention`` (stated in the notice and the record of processing), ``access`` (who reads the
gateways' usage and events, and for which purposes) and ``ca_key`` (the intermediate's key in a
vault only the proxy reads, the root key offline)."""
MAX_NOTE = 500


class LegalRefused(RuntimeError):
    """The proxy must not start: the checklist is not recorded."""


async def stored(store: Any) -> dict[str, Any]:
    """The record as stored.

    Returns:
        ``acknowledged`` (by, at, items, note) and ``grandfathered`` (at, instance), each when set.
    """
    value = await store.console_settings.get(SETTING)
    return value if isinstance(value, dict) else {}


def view(value: dict[str, Any], *, people: bool = True) -> dict[str, Any]:
    """The record as the console and the packs read it.

    Args:
        value: The stored record.
        people: Include who recorded it and the note (the console); the compliance facts never
            name a person.

    Returns:
        acknowledged, at, grandfathered, grandfatheredAt, checklist; with ``people``, also by,
        items and note.
    """
    ack = value.get("acknowledged") if isinstance(value.get("acknowledged"), dict) else None
    old = value.get("grandfathered") if isinstance(value.get("grandfathered"), dict) else None
    out: dict[str, Any] = {
        "acknowledged": ack is not None,
        "at": (ack or {}).get("at"),
        "grandfathered": old is not None,
        "grandfatheredAt": (old or {}).get("at"),
        "checklist": list(CHECKLIST),
    }
    if people:
        out["by"] = (ack or {}).get("by")
        out["items"] = list((ack or {}).get("items") or [])
        out["note"] = (ack or {}).get("note") or ""
    return out


async def acknowledge(store: Any, by: str, items: list[str], note: str) -> dict[str, Any]:
    """Record that the checklist is done.

    Returns:
        The stored record.

    Raises:
        ValueError: An item is missing or unknown.
    """
    given = set(items)
    if unknown := sorted(given - set(CHECKLIST)):
        raise ValueError(f"unknown items: {', '.join(unknown)}")
    if missing := [x for x in CHECKLIST if x not in given]:
        raise ValueError(f"every item is needed; missing: {', '.join(missing)}")
    value = {k: v for k, v in (await stored(store)).items() if k != "withdrawn"}
    value["acknowledged"] = {
        "by": by[:200],
        "at": utcnow().isoformat(timespec="seconds"),
        "items": list(CHECKLIST),
        "note": note.strip()[:MAX_NOTE],
    }
    await store.console_settings.put(SETTING, value, by)
    return value


async def withdraw(store: Any, by: str) -> bool:
    """Withdraw the record (and the grandfathering): the proxy refuses its next start.

    The withdrawal is kept, so a proxy that ran before is not grandfathered again.

    Returns:
        Whether the checklist was recorded or grandfathered.
    """
    value = await stored(store)
    had = isinstance(value.get("acknowledged"), dict) or isinstance(
        value.get("grandfathered"), dict
    )
    withdrawn = {"by": by[:200], "at": utcnow().isoformat(timespec="seconds")}
    await store.console_settings.put(SETTING, {"withdrawn": withdrawn}, by)
    return had


async def ran_before(db: Any) -> bool:
    """Whether a proxy already worked on this deployment.

    Its heartbeats, identity bindings or the usage rows it writes (with a ``surface``).

    Returns:
        True when any is found.
    """
    async with db.session() as s:
        for q in (
            sa.select(m.ConsoleSetting.key).where(m.ConsoleSetting.key.like("proxy.status:%")),
            sa.select(m.ProxyIdentity.key_hash),
            sa.select(m.GatewayRequest.id).where(
                m.GatewayRequest.surface.is_not(None), m.GatewayRequest.provider != DATA
            ),
        ):
            if (await s.execute(q.limit(1))).first() is not None:
                return True
    return False


async def check_start(svc: Any, instance: str) -> str:
    """Whether ``evokai proxy`` may start intercepting.

    Returns:
        ``acknowledged``, or ``grandfathered`` (a proxy that ran before the check existed: it keeps
        running, with a warning, and the grandfathering is recorded once with an audit row).

    Raises:
        LegalRefused: Nothing is recorded and no proxy ran here before.
    """
    value = await stored(svc.store)
    if isinstance(value.get("acknowledged"), dict):
        return "acknowledged"
    if not isinstance(value.get("grandfathered"), dict):
        if "withdrawn" in value or not await ran_before(svc.db):
            raise LegalRefused(
                "the organisation has not recorded the legal checklist (docs/gateway-proxy.md, "
                "Legal checklist): a deployment owner records it on the console's Proxy page "
                "(PUT /v1/admin/proxy/legal), then start the proxy again"
            )
        value = {
            **value,
            "grandfathered": {"at": utcnow().isoformat(timespec="seconds"), "instance": instance},
        }
        await svc.store.console_settings.put(SETTING, value, f"proxy:{instance}")
        try:
            await svc.store.audit.add(
                application_id=None,
                actor=f"proxy:{instance}"[:200],
                actor_kind="system",
                role=None,
                action="proxy.legal_grandfathered",
                target="proxy",
                before=None,
                after={"grandfathered": True},
                ip="",
                correlation_id="",
            )
        except Exception as e:
            log.warning("audit_not_written", extra={"error": type(e).__name__})
    log.warning(
        "proxy_legal_checklist_not_recorded",
        extra={
            "detail": "the proxy ran before the legal checklist was required: it keeps running, "
            "but a deployment owner should record the checklist on the console's Proxy page"
        },
    )
    return "grandfathered"
