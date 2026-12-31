"""Security alerts: rules on the events, one message per burst, deliveries (``guard.alerts``)."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from evokai.core.util import new_id
from evokai.costs import alerts as webhook
from evokai.db import models as m
from evokai.guard.alerts import RETRIES, AlertRule, AlertSettings, SecurityAlerts, reached
from evokai.identity import console
from tests.conftest import Env
from tests.test_call_approvals import ADMIN, _adm, _as, _srv, _user
from tests.test_channels import SERVICE_URL, SLACK, TEAMS, Fakes, _channel
from tests.test_channels import fx as fx  # the channels' fakes

ALERTS = f"{ADMIN}/security/alerts"
T0 = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
RULE = {
    "id": "attacks",
    "name": "Attacks",
    "controls": ["input.injection", "tools."],
    "threshold": 3,
    "window_minutes": 10,
    "quiet_minutes": 60,
}
PERSON = "mario.rossi"
WORDS = "IBAN IT60X0542811101000000123456"


class Hook:
    """The receiver of the webhooks."""

    def __init__(self) -> None:
        self.got: list[httpx.Request] = []
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.got.append(request)
        return httpx.Response(self.status)

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.got]


@pytest.fixture
def hook(env: Env, monkeypatch: pytest.MonkeyPatch) -> Hook:
    async def public(_host: str, _port: int) -> list[str]:
        await asyncio.sleep(0)
        return ["93.184.216.34"]

    monkeypatch.setattr(webhook, "resolve", public)
    env.svc.settings.alert_webhook_allow = ["example.org"]
    h = Hook()
    env.svc.http._transport.handler = h.handler  # ty: ignore[missing-attribute]
    return h


async def _put(env: Env, *rules: dict[str, Any], **body: Any) -> httpx.Response:
    return await env.client.put(ALERTS, json={"rules": list(rules), **body}, headers=_adm(env))


async def _set(env: Env, *rules: dict[str, Any], **more: Any) -> None:
    body = {"webhook": "https://hooks.example.org/x", "secret": "s3cret", **more}
    r = await _put(env, *rules, **body)
    assert r.status_code == 200, r.text


async def _events(env: Env, *minutes: float, control: str = "input.injection", **more: Any) -> None:
    """Events written so many minutes after ``T0``."""
    rows = [
        {
            "id": new_id(),
            "application_id": env.app_id,
            "created_at": T0 + timedelta(minutes=x),
            "stored_at": T0 + timedelta(minutes=x),
            "control": control,
            "rule": "ignore_previous",
            "action": "blocked",
            "mode": "enforce",
            "severity": "high",
            "subject": PERSON,
            "tool": "customer_lookup",
            "snippet": WORDS,
            "details": {"value": WORDS},
            **more,
        }
        for x in minutes
    ]
    await env.svc.store.security_events.add_many(rows)


async def _tick(env: Env, minutes: float, alerts: SecurityAlerts | None = None) -> bool:
    return await (alerts or env.svc.alerts).tick(T0 + timedelta(minutes=minutes))


async def _items(env: Env) -> list[dict[str, Any]]:
    r = await env.client.get(ALERTS, headers=_adm(env))
    assert r.status_code == 200, r.text
    return r.json()["items"]


# rules


def test_a_threshold_is_reached_only_within_the_window() -> None:
    times = [T0 + timedelta(minutes=x) for x in (0, 6, 12, 13, 14)]
    ten = timedelta(minutes=10)
    assert reached(times[:3], 3, ten) is None
    assert reached(times, 3, ten) == 1
    assert reached(times, 6, ten) is None
    assert reached([], 1, ten) is None
    assert reached(times[:1], 1, ten) == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"controls": ["nope"]},
        {"threshold": 0},
        {"window_minutes": 0},
        {"quiet_minutes": 0},
        {"name": "  "},
        {"id": "A b"},
        {"severity": "critical"},
        {"extra": 1},
    ],
)
def test_a_rule_that_makes_no_sense_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AlertRule.model_validate({**RULE, **bad})


def test_two_rules_never_share_an_id() -> None:
    with pytest.raises(ValidationError, match="same id"):
        AlertSettings.model_validate({"rules": [RULE, RULE]})


# one message for a burst


async def test_nothing_is_looked_at_or_sent_by_default(env: Env, hook: Hook) -> None:
    await _events(env, *range(5))
    assert await _tick(env, 6) is False
    assert hook.got == [] and await _items(env) == []


async def test_a_burst_is_one_message_and_the_quiet_period_one_more(env: Env, hook: Hook) -> None:
    await _set(env, RULE)
    await _events(env, 0, 1)
    await _tick(env, 2)
    assert hook.got == []
    await _events(env, 2, 2.1, 2.2, 2.3)
    await _tick(env, 3)
    [one] = hook.bodies()
    assert (one["count"], one["stopped"], one["rule"]) == (6, 6, "Attacks")
    assert one["controls"] == {"input.injection": 6}
    # The burst goes on: silence for an hour, then one message about all of it.
    for x in range(4, 60, 4):
        await _events(env, x, x + 0.5)
        await _tick(env, x + 1)
    assert len(hook.got) == 1
    await _tick(env, 64)
    assert len(hook.got) == 2 and hook.bodies()[1]["count"] == 28
    # Nothing new: nothing said, however often it looks.
    for x in (65, 130, 200, 2_000):
        await _tick(env, x)
    assert len(hook.got) == 2
    # Too few after it, then enough again.
    await _events(env, 2_001, 2_002)
    await _tick(env, 2_003)
    assert len(hook.got) == 2
    await _events(env, 2_004)
    await _tick(env, 2_005)
    assert len(hook.got) == 3


async def test_an_event_written_at_the_end_of_a_long_turn_still_counts(
    env: Env, hook: Hook
) -> None:
    await _set(env, {**RULE, "threshold": 2, "quiet_minutes": 5})
    await _events(env, 0, 1)
    await _tick(env, 2)
    await _events(env, 8, 9, created_at=T0 + timedelta(minutes=1))
    await _tick(env, 10)
    assert [b["count"] for b in hook.bodies()] == [2, 2]


async def test_only_what_the_rule_is_about_counts(env: Env, hook: Hook) -> None:
    await _set(env, {**RULE, "threshold": 1, "stopped_only": True, "severity": "high"})
    await _events(env, 1, control="pii.model")
    await _events(env, 1, action="logged")
    await _events(env, 1, severity="medium")
    await _events(env, 1, application_id="another")
    await _tick(env, 2)
    assert hook.got == []
    await _events(env, 2, control="tools.egress")
    await _tick(env, 3)
    assert hook.bodies()[0]["controls"] == {"tools.egress": 1}
    await _set(env, {**RULE, "threshold": 1, "enabled": False, "id": "off"})
    await _events(env, 4)
    await _tick(env, 5)
    assert len(hook.got) == 1


# the message


async def test_a_webhook_is_signed_and_says_nothing_of_anybody(env: Env, hook: Hook) -> None:
    await _set(env, RULE)
    await _events(env, 0, 1, 2)
    await _tick(env, 3)
    [r] = hook.got
    assert (
        r.headers["host"] == "hooks.example.org" and r.headers["x-evokai-event"] == "security_alert"
    )
    stamp = int(r.headers["x-evokai-timestamp"])
    assert r.headers["x-evokai-signature"] == webhook.sign("s3cret", stamp, r.content)
    body = json.loads(r.content)
    assert set(body) == {
        "type",
        "id",
        "application",
        "rule",
        "count",
        "stopped",
        "controls",
        "firstAt",
        "lastAt",
    }
    async with env.svc.db.read() as s:
        rows = [*(await s.execute(sa.select(m.SecurityAlert))).scalars()]
    kept = str([
        {c.name: getattr(x, c.name) for c in m.SecurityAlert.__table__.columns} for x in rows
    ])
    for told in (r.content.decode(), kept, json.dumps(await _items(env))):
        assert PERSON not in told and "IT60" not in told and "customer_lookup" not in told
        assert "s3cret" not in told


async def test_slack_and_teams_get_plain_text_where_the_channel_says(env: Env, fx: Fakes) -> None:
    await _channel(env, "slack", "team", {**SLACK, "alerts": "C0SECURITY"})
    place = {"service_url": SERVICE_URL, "conversation_id": "19:security"}
    await _channel(env, "teams", "desk", {**TEAMS, "alerts": place})
    await _channel(env, "slack", "other", SLACK)
    r = await _put(env, {**RULE, "name": "Look <!channel> at [this](https://x.example)"})
    assert r.status_code == 200, r.text
    assert r.json()["destinations"] == [
        {"kind": "slack", "name": "team"},
        {"kind": "teams", "name": "desk"},
    ]
    await _events(env, 0, 1, 2)
    await _tick(env, 3)
    [(method, body, _)] = fx.slack_calls
    assert (method, body["channel"]) == ("chat.postMessage", "C0SECURITY")
    assert all(b["text"]["type"] == "plain_text" for b in body["blocks"])
    assert "<!channel>" not in body["text"]
    [(path, card, _)] = fx.teams_posts
    assert "19:security" in path or "19%3Asecurity" in path
    said = json.dumps([body, card])
    assert "input.injection (3)" in said and PERSON not in said and "IT60" not in said
    [item] = await _items(env)
    assert [(d["kind"], d["state"]) for d in item["deliveries"]] == [
        ("slack", "sent"),
        ("teams", "sent"),
    ]


# deliveries


async def test_a_delivery_that_fails_is_tried_again_then_given_up(env: Env, hook: Hook) -> None:
    await _set(env, RULE)
    await _events(env, 0, 1, 2)
    hook.status = 503
    await _tick(env, 3)
    [d] = (await _items(env))[0]["deliveries"]
    assert (d["state"], d["attempts"], d["status"]) == ("pending", 1, "503")
    await _tick(env, 3.5)
    assert len(hook.got) == 1  # not before its time
    at = 3.0
    for wait in RETRIES:
        at += wait
        assert await _tick(env, at)
    assert len(hook.got) == 1 + len(RETRIES)
    assert {b["id"] for b in hook.bodies()} == {hook.bodies()[0]["id"]}
    [d] = (await _items(env))[0]["deliveries"]
    assert (d["state"], d["attempts"], d["nextAt"]) == ("failed", 1 + len(RETRIES), None)
    await _tick(env, at + 10_000)
    assert len(hook.got) == 1 + len(RETRIES)


async def test_a_retry_that_works_is_the_last(env: Env, hook: Hook) -> None:
    await _set(env, RULE)
    await _events(env, 0, 1, 2)
    hook.status = 500
    await _tick(env, 3)
    hook.status = 204
    await _tick(env, 4)
    await _tick(env, 30)
    [d] = (await _items(env))[0]["deliveries"]
    assert (d["state"], d["attempts"], len(hook.got)) == ("sent", 2, 2)


async def test_an_address_the_policy_refuses_is_not_tried_again(
    env: Env, hook: Hook, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def private(_host: str, _port: int) -> list[str]:
        await asyncio.sleep(0)
        return ["10.0.0.5"]

    await _set(env, RULE)
    monkeypatch.setattr(webhook, "resolve", private)
    await _events(env, 0, 1, 2)
    await _tick(env, 3)
    [d] = (await _items(env))[0]["deliveries"]
    assert (d["state"], d["status"]) == ("failed", "refused address") and hook.got == []


async def test_several_copies_write_and_send_one_message(env: Env, hook: Hook) -> None:
    await _set(env, RULE)
    await _events(env, 0, 1, 2)
    copies = [env.svc.alerts, SecurityAlerts(env.svc), SecurityAlerts(env.svc)]
    await asyncio.gather(*(_tick(env, 3, c) for c in copies))
    await _tick(env, 3.1)
    assert len(hook.got) == 1 and len(await _items(env)) == 1


async def test_a_copy_that_stopped_while_sending_leaves_it_to_another(env: Env, hook: Hook) -> None:
    await _set(env, RULE)
    await _events(env, 0, 1, 2)
    hook.status = 500
    await _tick(env, 3)
    hook.status = 200
    async with env.svc.db.session() as s:
        await s.execute(
            sa.update(m.SecurityAlertDelivery).values(
                lease_until=T0 + timedelta(minutes=6), next_at=T0
            )
        )
    await _tick(env, 5)
    assert len(hook.got) == 1
    await _tick(env, 7)
    assert len(hook.got) == 2


@pytest.mark.usefixtures("hook")
async def test_old_alerts_are_deleted(env: Env) -> None:
    await _set(env, RULE)
    await _events(env, 0, 1, 2)
    await _tick(env, 3)
    async with env.svc.db.session() as s:
        for model in (m.SecurityAlert, m.SecurityAlertDelivery):
            await s.execute(sa.update(model).values(created_at=T0 - timedelta(days=200)))
    assert await env.svc.alerts.purge() == 1
    assert await _items(env) == []


# settings


@pytest.mark.usefixtures("hook")
async def test_the_settings_are_checked_and_never_show_the_secret(env: Env) -> None:
    url = "https://hooks.example.org/x"
    r = await _put(env, RULE, webhook="https://evil.example.com/x", secret="s3cret")
    assert r.status_code == 400 and r.json()["error"] == "webhook_domain"
    r = await _put(env, RULE, webhook="http://hooks.example.org/x", secret="s3cret")
    assert r.status_code == 400
    r = await _put(env, RULE, webhook=url)
    assert r.status_code == 400 and r.json()["error"] == "webhook_secret"
    r = await _put(env, {**RULE, "controls": ["nope"]})
    assert r.status_code == 400
    await _set(env, RULE)
    # Saved again without the secret: it stays, and nobody reads it back.
    r = await _put(env, RULE, webhook=url)
    assert r.status_code == 200 and r.json()["hasSecret"] and "s3cret" not in r.text
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None and "s3cret" not in json.dumps(app.security_alerts)
    audit = (await env.client.get(f"{ADMIN}/audit", headers=_adm(env))).json()["items"]
    assert audit[0]["action"] == "security.alerts" and "secret_encrypted" not in str(audit[0])
    # Emptied: nothing is left to look at.
    r = await _put(env, secret="")
    assert r.status_code == 200 and not r.json()["hasSecret"]
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None and app.security_alerts is None


async def test_the_test_button_tries_every_destination_once(env: Env, hook: Hook) -> None:
    r = await env.client.post(f"{ALERTS}/test", headers=_adm(env))
    assert r.status_code == 400 and r.json()["error"] == "no_destination"
    await _set(env)
    r = await env.client.post(f"{ALERTS}/test", headers=_adm(env))
    assert r.json()["items"] == [{"kind": "webhook", "name": "", "ok": True, "status": "200"}]
    assert hook.bodies()[0]["test"] is True and await _items(env) == []
    hook.status = 404
    r = await env.client.post(f"{ALERTS}/test", headers=_adm(env))
    assert r.json()["items"][0] == {"kind": "webhook", "name": "", "ok": False, "status": "404"}


@pytest.mark.usefixtures("hook")
async def test_only_an_owner_changes_where_alerts_go(env: Env) -> None:
    operator, viewer = await _user(env, "oona", "operator"), await _user(env, "vic", "viewer")
    for user in (operator, viewer):
        r = await _as(env, user, "alerts", {"rules": []}, "PUT", base=f"{ADMIN}/security/")
        assert r.status_code == 403
        r = await _as(env, user, "alerts/test", base=f"{ADMIN}/security/")
        assert r.status_code == 403
        r = await _as(env, user, "alerts", method="GET", base=f"{ADMIN}/security/")
        assert r.status_code == 200
    assert (await env.client.put(ALERTS, json={}, headers=_srv(env))).status_code in (401, 403)
    assert (await env.client.get(ALERTS)).status_code == 401


async def test_a_gateway_has_its_own_alerts_and_its_own_log(env: Env, hook: Hook) -> None:
    env.svc.settings.operator_key = "operator-key-of-the-test-0001"  # gitleaks:allow
    r = await env.client.post(
        "/agent/v1/admin/gateways",
        json={"name": "Desk tools", "slug": "desk-tools", "providers": ["openai"]},
        headers={"Authorization": f"Bearer {env.svc.settings.operator_key}"},
    )
    assert r.status_code == 201, r.text
    gateway = r.json()["id"]
    user = await env.svc.store.console_users.signed_in(
        "https://idp.example", "sub-olga", "olga@acme.example", "olga", {"desk-tools": "owner"}
    )
    login = console.ConsoleLogin(
        "sso",
        None,
        int(time.time()) + 600,
        user_id=user.id,
        email=user.email,
        name=user.name,
        roles=dict(user.roles),
    )
    named = {
        "X-Evokai-Console": "1",
        "X-Evokai-Application": gateway,
        "Cookie": f"{console.COOKIE}={console.issue(env.svc.keyring, login)}",
    }
    body = {"rules": [RULE], "webhook": "https://hooks.example.org/x", "secret": "s3cret"}
    r = await env.client.put(ALERTS, json=body, headers=named)
    assert r.status_code == 200, r.text
    await _events(env, 0, 1, 2)
    await _tick(env, 3)
    assert hook.got == []  # those are the application's
    await _events(env, 3, 4, 5, application_id=gateway)
    await _tick(env, 6)
    assert [b["count"] for b in hook.bodies()] == [3]
    r = await env.client.get(f"{ADMIN}/audit/verify", headers=named)
    assert r.status_code == 200 and r.json()["ok"] and r.json()["checked"] >= 1
    # Ready-made rules are for applications: a gateway has no tools of its own.
    r = await env.client.get(f"{ADMIN}/rule-sets", headers=named)
    assert r.status_code == 404
