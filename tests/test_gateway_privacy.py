"""A gateway's people: export and erase what a gateway keeps about one person."""

from __future__ import annotations

import inspect
import json
import re
from datetime import timedelta

from evokai.core.util import utcnow
from evokai.db import models as m
from evokai.gateway import checks
from evokai.gateway import privacy as gateway_privacy
from tests.conftest import Env

OPERATOR_KEY = "evk_op_gateway_tests_operator_key_0123456789"  # gitleaks:allow
OP = {"Authorization": f"Bearer {OPERATOR_KEY}"}
GW = "/agent/v1/admin/gateways"
ADA = "ada@example.com"
BOB = "bob@example.com"
STRAY = "carla@example.com"


async def _seed(env: Env) -> tuple[str, str, str]:
    """A gateway with Ada and Bob, their requests, events and proxy bindings; an unidentified
    account let through on it.

    Returns:
        (gateway id, Ada's key id, Bob's key id).
    """
    env.svc.settings.operator_key = OPERATOR_KEY
    r = await env.client.post(
        GW, json={"slug": "dev", "name": "Dev", "providers": ["anthropic"]}, headers=OP
    )
    assert r.status_code == 201, r.text
    gid = r.json()["id"]
    ids = {}
    for label, email in (("Ada", ADA), ("Bob", BOB)):
        r = await env.client.post(
            f"{GW}/{gid}/people", json={"label": label, "email": email}, headers=OP
        )
        assert r.status_code == 201, r.text
        ids[label] = r.json()["id"]
    store = env.svc.store.gateway
    for key_id, person in ((ids["Ada"], "Ada"), (ids["Bob"], "Bob")):
        await store.add(
            application_id=gid,
            key_id=key_id,
            person=person,
            provider="anthropic",
            model="claude-sonnet-4-5",
            outcome="forwarded",
            status=200,
            input_tokens=10,
            output_tokens=5,
            surface="claude_code",
        )
    # Ada's second account, let through unidentified on this gateway (``record`` mode).
    await store.add(
        application_id=gid,
        key_id="proxy:0123456789abcdef",
        person=f"unidentified {ADA}",
        provider="anthropic",
        model="claude-sonnet-4-5",
        outcome="forwarded",
        status=200,
    )
    await env.svc.guard.store_events([
        checks.gateway_event(gid, "Ada", "gateway.cap", "tokens_per_day", {"limit": 1}),
        checks.gateway_event(gid, ADA, "proxy.unidentified", "no_person", {"provider": "x"}),
        checks.gateway_event(gid, "Bob", "gateway.cap", "tokens_per_day", {"limit": 1}),
    ])
    now = utcnow()
    async with env.svc.db.session() as s:
        for n, email in enumerate((ADA, ADA, BOB, STRAY)):
            s.add(
                m.ProxyIdentity(
                    key_hash=f"{n:064d}",
                    provider="anthropic",
                    email=email,
                    account_id=f"acc-{n}",
                    org_id="org-1",
                    first_seen=now,
                    last_seen=now,
                    expires_at=now + timedelta(days=30),
                )
            )
    return gid, ids["Ada"], ids["Bob"]


async def _export(env: Env, gid: str, **body: str) -> dict:
    r = await env.client.post(f"{GW}/{gid}/privacy/export", json=body, headers=OP)
    assert r.status_code == 200, r.text
    return r.json()


async def test_a_gateway_person_is_exported_then_erased(env: Env) -> None:
    gid, ada, bob = await _seed(env)
    data = await _export(env, gid, email=ADA.upper())
    assert data["gateway"] == "dev"
    assert [p["id"] for p in data["people"]] == [ada]
    assert "secret" not in json.dumps(data) and "key_hash" not in json.dumps(data)
    assert sorted(x["person"] for x in data["requests"]) == ["Ada", f"unidentified {ADA}"]
    assert sorted(x["control"] for x in data["securityEvents"]) == [
        "gateway.cap",
        "proxy.unidentified",
    ]
    assert sorted(x["accountId"] for x in data["proxyIdentities"]) == ["acc-0", "acc-1"]
    # By key: the same person.
    assert [p["id"] for p in (await _export(env, gid, key_id=ada))["people"]] == [ada]

    r = await env.client.post(f"{GW}/{gid}/privacy/erase", json={"email": ADA}, headers=OP)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "ok": True,
        "people": 1,
        "requests": 2,
        "securityEvents": 2,
        "proxyIdentities": 2,
    }
    after = await _export(env, gid, email=ADA)
    assert after["people"] == after["requests"] == after["securityEvents"] == []
    assert after["proxyIdentities"] == []
    # Her key is revoked and keeps neither her name nor her e-mail.
    row = await env.svc.store.applications.key(ada)
    assert row is not None and row.revoked_at is not None
    assert row.label == "erased" and row.email is None
    # Her rows stay for the gateway's totals, under a pseudonym.
    usage = await env.svc.store.gateway.usage(gid, utcnow() - timedelta(days=1))
    assert sum(p["requests"] for p in usage["people"]) == 3
    assert not any("Ada" in str(p["person"]) or ADA in str(p["person"]) for p in usage["people"])
    # Bob is untouched.
    other = await _export(env, gid, key_id=bob)
    assert len(other["requests"]) == len(other["securityEvents"]) == 1
    assert len(other["proxyIdentities"]) == 1
    row = await env.svc.store.applications.key(bob)
    assert row is not None and row.revoked_at is None and row.email == BOB
    # Running it again is harmless.
    r = await env.client.post(f"{GW}/{gid}/privacy/erase", json={"email": ADA}, headers=OP)
    assert r.json()["requests"] == 0
    # Audited on the gateway, with a keyed hash: never the e-mail.
    entries = await env.svc.store.audit.query(gid)
    actions = [e.action for e in entries]
    assert "privacy.export" in actions and "privacy.erase" in actions
    assert not any(ADA in json.dumps([e.target, e.after]) for e in entries if "privacy" in e.action)
    assert all(e.target.startswith("subject:") for e in entries if e.action.startswith("privacy"))


async def test_a_person_is_named_by_key_or_email_on_their_own_gateway(env: Env) -> None:
    gid, ada, _ = await _seed(env)
    r = await env.client.post(f"{GW}/{gid}/privacy/export", json={}, headers=OP)
    assert r.status_code == 400 and r.json()["error"] == "person_missing"
    r = await env.client.post(f"{GW}/{gid}/privacy/erase", json={"key_id": "nope"}, headers=OP)
    assert r.status_code == 404
    r = await env.client.post(
        GW, json={"slug": "other", "name": "Other", "providers": ["anthropic"]}, headers=OP
    )
    other = r.json()["id"]
    # Ada's key belongs to another gateway: nothing of hers there.
    r = await env.client.post(f"{GW}/{other}/privacy/export", json={"key_id": ada}, headers=OP)
    assert r.status_code == 404


async def test_proxy_bindings_of_strangers_need_a_deployment_owner(env: Env) -> None:
    gid, _, _ = await _seed(env)
    # A gateway's operator reaches the bindings of their own people's e-mails only.
    p = await gateway_privacy.find(env.svc.db, gid, key_id=None, email=STRAY, deployment=False)
    assert STRAY not in p.emails
    p = await gateway_privacy.find(env.svc.db, gid, key_id=None, email=ADA, deployment=False)
    assert ADA in p.emails
    # The operator key is a deployment owner.
    data = await _export(env, gid, email=STRAY)
    assert [x["email"] for x in data["proxyIdentities"]] == [STRAY]


def test_every_table_the_gateway_erase_touches_is_exported() -> None:
    """Export and erase stay paired: a table erase_person changes is in the export too."""
    source = inspect.getsource(gateway_privacy.erase_person)
    names = re.search(r"(\w+(?:, \w+)*) = \(?\s*(m\.\w+(?:,\s+m\.\w+)*)", source)
    assert names is not None
    aliases = dict(zip(names.group(1).split(", "), re.split(r",\s+", names.group(2)), strict=True))
    touched = {
        aliases[a].removeprefix("m.")
        for a in re.findall(r"sa\s*\.(?:update|delete)\((\w+)\)", source)
    }
    exported = {
        "ApiKey": "people",
        "GatewayRequest": "requests",
        "SecurityEvent": "securityEvents",
        "ProxyIdentity": "proxyIdentities",
        "DesktopComputer": "computers",
        "DesktopLogin": "computerKeys",
        "DesktopMcpServer": "mcpServers",
        "DataConnection": "dataConnections",
        "DataToken": "dataConnections",  # hashes of random values: they say nothing by themselves
        "DataRequest": "dataRequests",
        "CallAmount": "limitedCalls",
    }
    assert touched == set(exported), touched
    out = inspect.getsource(gateway_privacy.export_person)
    for table in touched:
        assert f'"{exported[table]}"' in out, f"{table} is erased but not exported"
