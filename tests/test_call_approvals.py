"""A manager's approval of a tool call (``evokai.sessions.approvals``)."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from evokai.db import models as m
from evokai.db.repositories import Who
from evokai.guard.approvers import Decider, Identities, meets, same_person
from evokai.guard.ask import AskRule, AskRules
from evokai.identity import console, sso
from evokai.sessions.approvals import CallApprovals, Grant, state_of
from tests.conftest import ORIGIN, Env, Tool, types
from tests.test_agui import _input, _run
from tests.test_channels import (
    SERVICE_URL,
    SLACK,
    TEAMS,
    Fakes,
    _activity,
    _channel,
    _event,
    _slack,
    _teams,
)
from tests.test_channels import fx as fx  # the channels' fakes

ADMIN = "/agent/v1/admin"
RULE = {
    "id": "big",
    "action": "order_refund",
    "amount": {"argument": "amount", "op": ">", "value": "100"},
    "effect": "manager",
    "label": {"en": "Over 100", "it": "Oltre 100"},
}
CALL = {"amount": 250, "period": "2026-10"}


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


def _srv(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.server_key}"}


async def _rules(env: Env, *rules: dict[str, Any]) -> None:
    r = await env.client.put(f"{ADMIN}/ask-rules", json={"rules": list(rules)}, headers=_adm(env))
    assert r.status_code == 200, r.text


async def _user(env: Env, name: str, role: str = "operator", email: str | None = None) -> Any:
    address = email or f"{name}@acme.example"
    return await env.svc.store.console_users.signed_in(
        "https://idp.example",
        f"sub-{name}",
        address,
        name,
        {"test": role},
        verified_email=address,
    )


async def _as(
    env: Env, user: Any, path: str, body: Any = None, method: str = "POST", base: str = ""
) -> httpx.Response:
    login = console.ConsoleLogin(
        "sso",
        None,
        int(time.time()) + 600,
        user_id=user.id,
        email=user.email,
        name=user.name,
        roles=dict(user.roles),
    )
    r = await env.client.request(
        method,
        (base or f"{ADMIN}/workflows/") + path,
        json=body,
        headers={
            "X-Evokai-Console": "1",
            "X-Evokai-Application": env.app_id,
            "Cookie": f"{console.COOKIE}={console.issue(env.svc.keyring, login)}",
        },
    )
    env.client.cookies.clear()
    return r


async def _ask(
    env: Env,
    args: dict[str, Any] | None = None,
    email: str | None = "ann@acme.example",
    tok: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Ann asks for a refund and confirms: the request is sent."""
    args = args or CALL
    tok = tok or await env.token(**({"email": email} if email else {}))
    env.script.add("function:primary", [Tool("order_refund", args, "r1")])
    ev = await env.chat(tok["token"], text="Refund October")
    confirm = next(e for e in ev if e["type"] == "confirm")
    env.script.add("function:primary", ["It waits for a manager."])
    ev = await env.chat(tok["token"], confirm={"actionId": confirm["actionId"], "approve": True})
    await env.settled(tok["conversationId"])
    approval = next(e for e in ev if e["type"] == "approval")
    return tok, approval, [confirm, *ev]


async def _states(env: Env, tok: dict[str, Any]) -> list[dict[str, Any]]:
    r = await env.client.get(
        "/agent/v1/session/approvals",
        headers={"Authorization": f"Bearer {tok['token']}", "Origin": ORIGIN},
    )
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def _decide(env: Env, user: Any, ident: str, decision: str = "approve", **body: Any) -> Any:
    return await _as(env, user, f"approvals/{ident}", {"decision": decision, **body})


async def _go(env: Env, tok: dict[str, Any], ident: str, approve: bool = True) -> list[Any]:
    ev = await env.chat(tok["token"], confirm={"actionId": ident, "approve": approve})
    await env.settled(tok["conversationId"])
    return ev


async def _row(env: Env, ident: str) -> m.WorkflowApproval:
    async with env.svc.db.session() as s:
        row = await s.get(m.WorkflowApproval, ident)
    assert row is not None
    return row


async def _set(env: Env, ident: str, **values: Any) -> None:
    async with env.svc.db.session() as s:
        await s.execute(
            sa.update(m.WorkflowApproval).where(m.WorkflowApproval.id == ident).values(**values)
        )


def _text(ev: list[dict[str, Any]]) -> str:
    return "".join(e["delta"] for e in ev if e["type"] == "text")


# the rules


def test_a_manager_rule_sits_between_asking_and_refusing_on_every_level() -> None:
    ask, manager, refuse = ({"action": "pay", "effect": e} for e in ("ask", "manager", "refuse"))

    def effect(**levels: Any) -> str:
        found = AskRules.build(**levels).match("pay", {})
        assert found is not None
        return found.placed.rule.effect

    assert effect(application=[manager], agent=[ask]) == "manager"
    assert effect(application=[ask], agent=[manager]) == "manager"
    assert effect(application=[refuse], agent=[manager]) == "refuse"
    lifted = AskRules.build(
        application=[manager], agent=[ask, {"action": "pay", "effect": "default"}]
    ).match("pay", {})
    assert lifted is not None and lifted.manager


def test_whoever_approves_must_suit_every_rule_that_sent_the_call() -> None:
    found = AskRules.build(
        deployment=[{"action": "pay", "effect": "manager", "approvers": {"roles": ["owner"]}}],
        application=[{"action": "p*", "effect": "manager", "wait_hours": 2}],
        agent=[{"action": "*", "effect": "manager", "approvers": {"groups": ["finance"]}}],
    ).match("pay", {})
    assert found is not None
    assert found.wait_hours == 2
    assert not meets(found.approvers, Decider("x", "console", "operator"))
    assert meets(found.approvers, Decider("x", "console", "owner"))
    assert not meets(found.approvers, Decider("x", "api", groups=("sales",)))
    assert meets(found.approvers, Decider("x", "api", groups=("finance",)))
    assert not meets(found.approvers, Decider("x", "", "owner"))
    assert not meets([], Decider("x", "console", "owner"))


def test_approvers_and_hours_are_only_for_a_manager_rule() -> None:
    for extra in ({"wait_hours": 3}, {"approvers": {"groups": ["a"]}}):
        with pytest.raises(ValidationError):
            AskRule.model_validate({"action": "pay", "effect": "ask", **extra})
    with pytest.raises(ValidationError):
        AskRule.model_validate({"action": "pay", "effect": "manager", "wait_hours": 0})
    with pytest.raises(ValidationError):
        AskRule.model_validate({
            "action": "pay",
            "effect": "manager",
            "approvers": {"roles": ["viewer"]},
        })


def test_people_are_compared_without_being_known() -> None:
    ids = Identities("k")
    ann = ids.of("u1", email="ann@acme.example")
    assert same_person(ann, ids.of(email="Ann@acme.example ")) is True
    assert same_person(ann, ids.of(email="bob@acme.example")) is False
    assert same_person(ids.of("u1"), ids.of(email="bob@acme.example")) is None
    assert same_person(ids.of("u1"), ids.of("sub-2")) is None
    assert same_person([], []) is None
    assert not any("ann" in x for x in ann)
    assert ann != Identities("other").of("u1", email="ann@acme.example")


def test_only_an_address_somebody_vouches_for_shows_that_two_people_differ() -> None:
    ids = Identities("k")
    boss = ids.of("sub-9", email="boss@acme.example")
    # An id that looks like an address, whoever wrote it, may be a second name of the same person.
    assert same_person(ids.of("b.oss@acme.example"), boss) is None
    assert same_person(ids.of("u1", email="not an address"), boss) is None
    # But it is enough to find them.
    assert same_person(ids.of("BOSS@acme.example"), boss) is True
    claims = {"upn": "b.oss@acme.example", "email": "other@acme.example", "sub": "x"}
    told = ids.of_credential(jwt.encode(claims, "k" * 32))
    assert len(told) == 3 and same_person(told, boss) is None
    assert same_person(told | ids.of(email="ann@acme.example"), boss) is False


# from the request to the run


async def test_an_approved_call_runs_once_as_it_was_asked(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, ev = await _ask(env)
    assert ev[0]["why"][0]["key"] == "confirm.why.manager"
    assert ev[0]["why"][0]["label"] == "Over 100"
    assert approval["status"] == "pending" and env.mcp.calls == []
    # It is not there for the application's other people, and running it now does nothing.
    env.script.seen.clear()
    ev = await _go(env, tok, approval["approvalId"])
    assert "still waiting" in _text(ev) and env.mcp.calls == [] and not env.script.seen
    other = await env.token(subject="u2")
    ev = await env.chat(
        other["token"], confirm={"actionId": approval["approvalId"], "approve": True}
    )
    assert any(e["type"] == "error" and e["code"] == "expired" for e in ev)

    boss = await _user(env, "boss")
    queue = (await _as(env, boss, "approvals", method="GET")).json()["items"]
    assert [(x["kind"], x["agent"], x["tool"], x["why"]) for x in queue] == [
        ("tool", "helper", "order_refund", "Over 100")
    ]
    assert "2026-10" in queue[0]["summary"][0]
    r = await _decide(env, boss, approval["approvalId"], comment="Fine by me")
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["decidedBy"]) == ("approved", "boss")
    assert env.mcp.calls == []  # approving runs nothing by itself
    (seen,) = await _states(env, tok)
    assert (seen["status"], seen["decidedBy"], seen["comment"]) == (
        "approved",
        "boss",
        "Fine by me",
    )

    env.script.add("function:primary", ["Refunded."])
    ev = await _go(env, tok, approval["approvalId"])
    assert env.mcp.calls == [("order_refund", CALL)]
    assert env.mcp.auth[-1] == "Bearer user-token"  # as the person who asked
    assert _text(ev) == "Refunded."
    assert [e["status"] for e in ev if e["type"] == "approval"][-1] == "done"
    assert types(ev)[-1] == "done"
    # A second click, now or later, runs nothing.
    ev = await _go(env, tok, approval["approvalId"])
    assert "already run" in _text(ev) and len(env.mcp.calls) == 1
    row = await _row(env, approval["approvalId"])
    assert (row.outcome, row.call_encrypted) == ("done", None)
    # The conversation goes on, and the model knows how the call ended.
    env.script.add("function:primary", ["You are welcome."])
    await env.chat(tok["token"], text="Thanks")
    assert "approved and run" in str(env.script.seen[-1][1])


async def test_the_requester_never_approves_whatever_their_role(env: Env) -> None:
    await _rules(env, RULE)
    _, approval, _ = await _ask(env)
    ident = approval["approvalId"]
    ann = await _user(env, "ann", "owner", "ANN@acme.example")
    r = await _decide(env, ann, ident)
    assert (r.status_code, r.json()["error"]) == (403, "own_request")
    r = await _decide(env, ann, ident, "reject")
    assert r.status_code == 403
    # Nor through the application, under the same id or the same address.
    for who in ({"subject": "u1"}, {"subject": "u9", "email": "ann@acme.example"}):
        r = await env.client.post(
            f"/agent/v1/workflows/approvals/{ident}",
            json={"decision": "approve", "by": {"name": "Ann", **who}},
            headers=_srv(env),
        )
        assert (r.status_code, r.json()["error"]) == (403, "own_request")
    r = await env.client.post(
        f"/agent/v1/workflows/approvals/{ident}",
        json={"decision": "approve", "by": {"name": "Someone"}},
        headers=_srv(env),
    )
    assert (r.status_code, r.json()["error"]) == (400, "decider_subject")
    # A shared key says nothing about who holds it.
    r = await env.client.post(
        f"{ADMIN}/workflows/approvals/{ident}", json={"decision": "approve"}, headers=_adm(env)
    )
    assert (r.status_code, r.json()["error"]) == (403, "person_required")
    assert (await _row(env, ident)).status == "pending"


async def test_a_request_from_the_playground_is_its_console_person_s(env: Env) -> None:
    await _rules(env, RULE)
    ann, boss = await _user(env, "ann", "owner"), await _user(env, "boss")
    # Whatever subject and address they try the agent as.
    body = {
        "subject": "u7",
        "agent": "helper",
        "forwardCredential": "user-token",
        "email": "someone@acme.example",
    }
    r = await _as(env, ann, "session-tokens", body, base="/agent/v1/")
    assert r.status_code == 200, r.text
    _, approval, _ = await _ask(env, tok=r.json())
    r = await _decide(env, ann, approval["approvalId"])
    assert (r.status_code, r.json()["error"]) == (403, "own_request")
    assert (await _decide(env, boss, approval["approvalId"])).status_code == 200


async def test_when_nobody_can_tell_who_asked_the_console_cannot_decide(env: Env) -> None:
    await _rules(env, RULE)
    _, approval, _ = await _ask(env, email=None)
    boss = await _user(env, "boss")
    r = await _decide(env, boss, approval["approvalId"])
    assert (r.status_code, r.json()["error"]) == (403, "requester_unknown")
    # The application knows its own people apart.
    r = await env.client.post(
        f"/agent/v1/workflows/approvals/{approval['approvalId']}",
        json={"decision": "approve", "by": {"name": "Bob", "subject": "u2"}},
        headers=_srv(env),
    )
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("claim", ["upn", "preferred_username", "email"])
async def test_what_a_forwarded_credential_says_never_allows_an_approval(
    env: Env, claim: str
) -> None:
    await _rules(env, RULE)
    # Boss asks, and the token of another system names them in another way.
    credential = jwt.encode({claim: "b.oss@acme.example"}, "k" * 32)
    tok = await env.token(subject="b.oss@acme.example", forwardCredential=credential)
    _, approval, _ = await _ask(env, tok=tok)
    r = await _decide(env, await _user(env, "boss"), approval["approvalId"])
    assert (r.status_code, r.json()["error"]) == (403, "requester_unknown")
    same = await _user(env, "oss", email="b.oss@acme.example")
    r = await _decide(env, same, approval["approvalId"])
    assert (r.status_code, r.json()["error"]) == (403, "own_request")


async def test_every_argument_is_shown_beside_a_label_that_leaves_them_out(env: Env) -> None:
    await _rules(env, RULE)
    agent = next(
        x
        for x in (await env.client.get(f"{ADMIN}/agents", headers=_adm(env))).json()["items"]
        if x["name"] == "helper"
    )
    agent.pop("version")
    agent["confirm_labels"] = {"order_refund": "A small refund"}
    r = await env.client.put(f"{ADMIN}/agents/helper", json=agent, headers=_adm(env))
    assert r.status_code == 200, r.text
    # Two arguments with the same path: neither hides the other.
    args = {"amount": 9999, "to": {"iban": "first"}, "to.iban": "second", "password": "hunter2"}
    _, approval, _ = await _ask(env, args)
    every = [
        {"name": "amount", "value": "9999"},
        {"name": "to.iban", "value": "first"},
        {"name": "to.iban", "value": "second"},
    ]
    assert approval["item"] == "A small refund" and approval["details"][:3] == every
    boss = await _user(env, "boss")
    (seen,) = (await _as(env, boss, "approvals", method="GET")).json()["items"]
    (call,) = seen["calls"]
    assert call["tool"] == "order_refund" and call["complete"] and call["arguments"][:3] == every
    assert "hunter2" not in json.dumps([approval, seen])
    # It is kept so, for whoever looks at it once it is over.
    await _decide(env, boss, approval["approvalId"], "reject")
    (seen,) = (await _as(env, boss, "approvals?status=all", method="GET")).json()["items"]
    assert seen["calls"][0]["arguments"][:3] == every


async def test_the_audit_log_has_every_request_decision_and_run(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    boss = await _user(env, "boss")
    await _decide(env, boss, approval["approvalId"])
    env.script.add("function:primary", ["Refunded."])
    await _go(env, tok, approval["approvalId"])
    _, second, _ = await _ask(env, {"amount": 300}, tok=tok)
    await _go(env, tok, second["approvalId"], approve=False)
    await _go(env, tok, second["approvalId"], approve=False)  # a second time it is nothing new
    items = (await env.client.get(f"{ADMIN}/audit", headers=_adm(env))).json()["items"]
    mine = [x for x in reversed(items) if x["action"].startswith("call.approval.")]
    assert [x["action"].rpartition(".")[2] for x in mine] == [
        *("request", "decide", "run", "end"),
        *("request", "withdraw"),
    ]
    assert mine[3]["after"] == {"outcome": "done"} and mine[0]["after"]["rule"] == "big"
    assert mine[0]["target"].endswith(approval["approvalId"])
    who = {x["actor"] for x in mine if not x["action"].endswith("decide")}
    assert len(who) == 1 and next(iter(who)).startswith("subject:")
    # Never the arguments, nor who the person is.
    assert "2026-10" not in json.dumps(mine) and "u1" not in next(iter(who))
    assert (await env.svc.store.audit.verify(env.app_id)).ok


async def test_a_call_cut_off_while_it_ran_is_in_the_audit_log(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    await _decide(env, await _user(env, "boss"), approval["approvalId"])
    grant = await env.svc.approvals.take(
        Who(env.app_id, "u1"), tok["conversationId"], approval["approvalId"]
    )
    assert isinstance(grant, Grant) and await grant.start()
    await grant.close()
    items = (await env.client.get(f"{ADMIN}/audit", headers=_adm(env))).json()["items"]
    assert items[0]["action"] == "call.approval.end" and items[0]["after"] == {"outcome": "unknown"}


async def test_roles_and_groups_of_the_rule_hold(env: Env) -> None:
    await _rules(env, {**RULE, "approvers": {"roles": ["owner"], "groups": ["finance"]}})
    _, approval, _ = await _ask(env)
    ident = approval["approvalId"]
    for role, status in (("viewer", 403), ("operator", 403)):
        r = await _decide(env, await _user(env, role, role), ident)
        assert r.status_code == status, r.text
    # Someone who may not decide sees the call as the queue keeps it, never more.
    by = {"name": "Bob", "subject": "u2"}
    r = await env.client.post(
        f"/agent/v1/workflows/approvals/{ident}",
        json={"decision": "approve", "by": by},
        headers=_srv(env),
    )
    assert (r.status_code, r.json()["error"]) == (403, "not_approver")
    r = await _decide(env, await _user(env, "chief", "owner"), ident)
    assert r.status_code == 200, r.text


async def test_two_managers_at_once_and_a_double_click_make_one_decision(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    one, two = await _user(env, "one"), await _user(env, "two")
    ids = env.svc.approvals.identities
    # Two instances of the service on the same database.
    services = [env.svc.approvals, CallApprovals(env.svc)]
    results = await asyncio.gather(
        *(
            services[i % 2].decide(
                env.app_id,
                approval["approvalId"],
                approve=i % 2 == 0,
                comment=None,
                by=Decider(u.name, "console", "operator", ids=ids.of(email=u.email)),
            )
            for i, u in enumerate((one, two, one, two))
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(x, m.WorkflowApproval) for x in results) == 1
    assert {getattr(x, "code", "") for x in results if isinstance(x, Exception)} == {"decided"}
    assert len(await _states(env, tok)) == 1


async def test_two_runs_at_once_take_the_call_once(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    await _decide(env, await _user(env, "boss"), approval["approvalId"])
    row = await _row(env, approval["approvalId"])
    who = Who(env.app_id, "u1")
    services = [env.svc.approvals, CallApprovals(env.svc)]
    taken = await asyncio.gather(
        *(s.take(who, tok["conversationId"], row.id) for s in services * 3)
    )
    assert sum(not isinstance(x, m.WorkflowApproval) for x in taken) == 1


async def test_a_rejection_and_a_withdrawal_run_nothing(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    boss = await _user(env, "boss")
    r = await _decide(env, boss, approval["approvalId"], "reject", comment="Too much")
    assert r.json()["status"] == "rejected"
    ev = await _go(env, tok, approval["approvalId"])
    assert "rejected" in _text(ev) and env.mcp.calls == []
    row = await _row(env, approval["approvalId"])
    assert row.call_encrypted is None
    tok, approval, _ = await _ask(env)
    ev = await _go(env, tok, approval["approvalId"], approve=False)
    assert "withdrawn" in _text(ev)
    r = await _decide(env, boss, approval["approvalId"])
    assert (r.status_code, r.json()["error"]) == (409, "decided")
    assert env.mcp.calls == []


async def test_a_request_and_an_approval_expire(env: Env) -> None:
    await _rules(env, {**RULE, "wait_hours": 1})
    tok, approval, _ = await _ask(env)
    boss = await _user(env, "boss")
    svc = env.svc.approvals
    start = svc.now()
    svc.now = lambda: start + timedelta(hours=1, minutes=1)
    r = await _decide(env, boss, approval["approvalId"])
    assert (r.status_code, r.json()["error"]) == (409, "decided")
    await svc.sweep()
    row = await _row(env, approval["approvalId"])
    assert (row.status, row.decided_via, row.call_encrypted) == ("rejected", "timeout", None)
    assert (await _states(env, tok))[0]["status"] == "expired"

    svc.now = lambda: start
    tok, approval, _ = await _ask(env)
    assert (await _decide(env, boss, approval["approvalId"])).status_code == 200
    svc.now = lambda: start + timedelta(hours=2)
    ev = await _go(env, tok, approval["approvalId"])
    assert "expired" in _text(ev) and env.mcp.calls == []
    await svc.sweep()
    assert (await _row(env, approval["approvalId"])).outcome == "expired"
    svc.now = lambda: start + timedelta(days=100)
    assert await svc.sweep() == 2


async def test_the_rules_are_looked_at_again_when_it_runs(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    ident = approval["approvalId"]
    await _decide(env, await _user(env, "boss"), ident)
    # Refused meanwhile: an approval does not lift it, and is not used up.
    await _rules(env, {**RULE, "effect": "refuse"})
    env.script.add("function:primary", ["It is refused now."])
    await _go(env, tok, ident)
    assert env.mcp.calls == [] and state_of(await _row(env, ident)) == "approved"
    # Now an owner's: the operator who approved it no longer suits.
    await _rules(env, {**RULE, "approvers": {"roles": ["owner"]}})
    env.script.add("function:primary", ["An owner must approve."])
    await _go(env, tok, ident)
    assert env.mcp.calls == [] and state_of(await _row(env, ident)) == "approved"
    # Blocked by the policy.
    await _rules(env, RULE)
    r = await env.client.put(
        f"{ADMIN}/security",
        json={"tools": {"deny": ["order_refund"]}},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    env.script.add("function:primary", ["It is blocked."])
    await _go(env, tok, ident)
    assert env.mcp.calls == []


async def test_a_call_cut_off_is_unknown_and_never_runs_again(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    ident = approval["approvalId"]
    await _decide(env, await _user(env, "boss"), ident)
    # The service stopped while the call was under way.
    svc = env.svc.approvals
    await _set(env, ident, outcome="running", ran_at=svc.now() - timedelta(hours=2))
    ev = await _go(env, tok, ident)
    assert "already running" in _text(ev)
    await svc.sweep()
    assert state_of(await _row(env, ident)) == "unknown"
    ev = await _go(env, tok, ident)
    assert "not known" in _text(ev) and env.mcp.calls == []


async def test_a_turn_that_stopped_before_the_call_gives_the_approval_back(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    ident = approval["approvalId"]
    await _decide(env, await _user(env, "boss"), ident)
    svc = env.svc.approvals
    await _set(env, ident, outcome="taken", ran_at=svc.now() - timedelta(hours=2))
    await svc.sweep()
    env.script.add("function:primary", ["Refunded."])
    await _go(env, tok, ident)
    assert env.mcp.calls == [("order_refund", CALL)]


async def test_a_server_that_does_not_answer_uses_the_approval(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    ident = approval["approvalId"]
    await _decide(env, await _user(env, "boss"), ident)
    real = env.mcp.handler

    def broken(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content).get("method") == "tools/call":
            return httpx.Response(500)
        return real(request)

    env.svc.http._transport.handler = broken  # ty: ignore[missing-attribute]
    env.script.add("function:primary", ["It failed."])
    await _go(env, tok, ident)
    env.svc.http._transport.handler = real  # ty: ignore[missing-attribute]
    assert state_of(await _row(env, ident)) in {"failed", "unknown"}
    await _go(env, tok, ident)
    assert env.mcp.calls == []


async def test_a_person_without_access_any_more_cannot_run_it(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    await _decide(env, await _user(env, "boss"), approval["approvalId"])
    r = await env.client.post(
        "/agent/v1/privacy/revoke-sessions", json={"subject": "u1"}, headers=_srv(env)
    )
    assert r.status_code == 200, r.text
    r = await env.client.post(
        "/agent/v1/session/chat",
        json={"confirm": {"actionId": approval["approvalId"], "approve": True}},
        headers={"Authorization": f"Bearer {tok['token']}", "Origin": ORIGIN},
    )
    assert r.status_code == 401
    assert env.mcp.calls == []


async def test_asking_twice_sends_one_request_and_there_is_a_most(env: Env) -> None:
    await _rules(env, RULE)
    tok, first, _ = await _ask(env)
    env.script.add("function:primary", [Tool("order_refund", CALL, "r2")])
    ev = await env.chat(tok["token"], text="Again")
    confirm = next(e for e in ev if e["type"] == "confirm")
    env.script.add("function:primary", ["Already asked."])
    ev = await env.chat(tok["token"], confirm={"actionId": confirm["actionId"], "approve": True})
    assert next(e for e in ev if e["type"] == "approval")["approvalId"] == first["approvalId"]
    assert len(await _states(env, tok)) == 1


async def test_the_exact_arguments_run_when_the_history_is_masked(env: Env) -> None:
    """What is stored of a conversation is masked: the call is not."""
    r = await env.client.put(
        f"{ADMIN}/security", json={"modes": {"pii.history": "enforce"}}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    await _rules(env, RULE)
    args = {"amount": 250, "period": "ann.rossi@acme.example"}
    tok, approval, _ = await _ask(env, args)
    row = await _row(env, approval["approvalId"])
    assert "ann.rossi" not in json.dumps([row.summary, row.details, row.question])
    boss = await _user(env, "boss")
    queue = (await _as(env, boss, "approvals", method="GET")).json()["items"]
    assert "ann.rossi@acme.example" in str(queue[0]["summary"])  # who decides sees it whole
    viewer = await _user(env, "viewer", "viewer")
    queue = (await _as(env, viewer, "approvals", method="GET")).json()["items"]
    assert "ann.rossi" not in str(queue)
    await _decide(env, boss, approval["approvalId"])
    env.script.add("function:primary", ["Refunded."])
    await _go(env, tok, approval["approvalId"])
    assert env.mcp.calls == [("order_refund", args)]


async def test_a_confirmed_change_runs_with_its_arguments_when_the_history_is_masked(
    env: Env,
) -> None:
    r = await env.client.put(
        f"{ADMIN}/security", json={"modes": {"pii.history": "enforce"}}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    tok = await env.token()
    args = {"period": "ann.rossi@acme.example"}
    env.script.add("function:primary", [Tool("order_refund", args, "r1")])
    ev = await env.chat(tok["token"], text="Refund")
    confirm = next(e for e in ev if e["type"] == "confirm")
    env.script.add("function:primary", ["Done."])
    await env.chat(tok["token"], confirm={"actionId": confirm["actionId"], "approve": True})
    assert env.mcp.calls == [("order_refund", args)]


# where else a call comes from


async def test_a_server_run_is_never_offered_the_tool_and_asks_nobody(env: Env) -> None:
    await _rules(env, {"action": "skill_*", "effect": "manager"})
    cur = (await env.client.get(f"{ADMIN}/agents", headers=_adm(env))).json()["items"]
    helper = next(a for a in cur if a["name"] == "helper")
    helper.pop("version")
    r = await env.client.put(
        f"{ADMIN}/agents/helper",
        json={**helper, "channels": ["browser", "server"]},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    env.script.add(
        "function:primary", [Tool("skill_load", {"name": "procedura"}, "a")], ["Cannot."]
    )
    r = await env.client.post(
        "/agent/v1/agents/helper/run", json={"input": "Go"}, headers=_srv(env)
    )
    assert r.status_code == 200, r.text
    assert "skill_load" not in env.script.tools_seen
    assert "secondo passo" not in str(env.script.seen)
    async with env.svc.db.session() as s:
        assert (await s.execute(sa.select(m.WorkflowApproval))).first() is None


async def test_agui_carries_the_request_and_resumes_with_its_id(env: Env) -> None:
    await _rules(env, RULE)
    tok = await env.token(email="ann@acme.example")
    env.script.add("function:primary", [Tool("order_refund", CALL, "r1")])
    ev = await _run(env, tok["token"], _input("Refund"))
    interrupt = ev[-1]["outcome"]["interrupts"][0]["id"]

    def resume(ident: str) -> dict[str, Any]:
        return _input(
            None,
            resume=[{"interruptId": ident, "status": "resolved", "payload": {"approved": True}}],
        )

    env.script.add("function:primary", ["Waiting."])
    ev = await _run(env, tok["token"], resume(interrupt))
    sent = next(e for e in ev if e["type"] == "CUSTOM" and e["name"] == "evokai.approval")
    ident = sent["value"]["approvalId"]
    await env.settled(tok["conversationId"])
    assert (await _decide(env, await _user(env, "boss"), ident)).status_code == 200
    env.script.add("function:primary", ["Refunded."])
    ev = await _run(env, tok["token"], resume(ident))
    assert env.mcp.calls == [("order_refund", CALL)]
    assert ev[-1]["outcome"] == {"type": "success"}


async def test_external_storage_asks_and_runs_too(env: Env) -> None:
    await _rules(env, RULE)
    r = await env.client.patch(
        f"{ADMIN}/application", json={"storage_mode": "external"}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    tok = await env.token(email="ann@acme.example")
    env.script.add("function:primary", [Tool("order_refund", CALL, "r1")])
    history: list[dict[str, Any]] = []

    async def turn(**body: Any) -> list[dict[str, Any]]:
        ev = await env.chat(tok["token"], history=history, **body)
        history.extend(ev[-1].get("messages") or [])
        await env.settled(tok["conversationId"])
        return ev

    ev = await turn(text="Refund")
    confirm = next(e for e in ev if e["type"] == "confirm")
    env.script.add("function:primary", ["Waiting."])
    ev = await turn(confirm={"actionId": confirm["actionId"], "approve": True})
    ident = next(e for e in ev if e["type"] == "approval")["approvalId"]
    row = await _row(env, ident)
    assert (row.summary, row.details) == (["order_refund"], {"rule": "big", "why": "Over 100"})
    assert (await _decide(env, await _user(env, "boss"), ident)).status_code == 200
    env.script.add("function:primary", ["Refunded."])
    await turn(confirm={"actionId": ident, "approve": True})
    assert env.mcp.calls == [("order_refund", CALL)]


# Slack and Teams


async def _sso(env: Env) -> None:
    await env.svc.store.console_settings.put(
        sso.SETTING, {"issuer": "https://idp.example", "client_id": "evokai"}, "test"
    )


PEOPLE: dict[str, dict[str, Any]] = {
    "U1": {"profile": {"email": "ann@acme.example"}},
    "U2": {"profile": {"email": "boss@acme.example"}},
    "U3": {"profile": {"email": "stranger@acme.example"}},
    "U4": {"profile": {"email": "boss@acme.example"}, "is_restricted": True},
}


def _people(env: Env, fx: Fakes) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/users.info"):
            user = PEOPLE[request.url.params["user"]]
            return httpx.Response(200, json={"ok": True, "user": user})
        if "/members/" in request.url.path:
            ident = request.url.path.rsplit("/", 1)[-1]
            email = {"oid-1": "ann@acme.example", "oid-2": "boss@acme.example"}[ident]
            return httpx.Response(200, json={"aadObjectId": ident, "email": email})
        return fx.handler(request)

    env.svc.http._transport.handler = handler  # ty: ignore[missing-attribute]


def _press(user: str, element: dict[str, Any], trigger: str, channel: str, thread: str) -> bytes:
    payload = {
        "type": "block_actions",
        "trigger_id": trigger,
        "team": {"id": "T1"},
        "user": {"id": user},
        "channel": {"id": channel},
        "message": {"ts": "1700000000.000300", "thread_ts": thread, "text": "x"},
        "actions": [{**element, "action_ts": trigger}],
    }
    return urlencode({"payload": json.dumps(payload)}).encode()


def _buttons(fx: Fakes, channel: str) -> list[dict[str, Any]]:
    post = [c for c in fx.slack_calls if c[0] == "chat.postMessage" and c[1]["channel"] == channel]
    return next(b for b in post[-1][1]["blocks"] if b["type"] == "actions")["elements"]


async def test_slack_asks_the_managers_channel_and_tells_the_person(env: Env, fx: Fakes) -> None:
    await _sso(env)
    _people(env, fx)
    await _rules(env, RULE)
    await _channel(env, "slack", "team", {**SLACK, "approvals": "C0MANAGERS"})
    thread = "1700000000.000100"
    env.script.add("function:primary", [Tool("order_refund", CALL, "r1")])
    await _slack(env, "events", _event("Refund"))
    env.script.add("function:primary", ["It waits."])
    await _slack(
        env, "interactions", _press("U1", _buttons(fx, "D1")[0], "t1", "D1", thread), form=True
    )
    assert env.mcp.calls == []
    yes = _buttons(fx, "C0MANAGERS")[0]
    ident = json.loads(yes["value"])["approvalId"]

    async def click(user: str, trigger: str, channel: str = "C0MANAGERS") -> str:
        await _slack(env, "interactions", _press(user, yes, trigger, channel, ""), form=True)
        return (await _row(env, ident)).status

    # Nobody without a console account; not a guest with the manager's address; not Ann, even as
    # an owner; not from another channel.
    boss = await _user(env, "boss")
    await _user(env, "ann", "owner")
    assert await click("U3", "t2") == "pending"
    assert await click("U4", "t3") == "pending"
    assert await click("U1", "t4") == "pending"
    assert await click("U2", "t5", "C0OTHERS") == "pending"
    assert [c[0] for c in fx.slack_calls].count("chat.postEphemeral") == 3
    # A user disabled, or who has not signed in for long, does not decide.
    await env.svc.store.console_users.set_disabled(boss.id, True)
    assert await click("U2", "t6") == "pending"
    await env.svc.store.console_users.set_disabled(boss.id, False)
    async with env.svc.db.session() as s:
        await s.execute(
            sa.update(m.ConsoleUser).values(last_login_at=env.svc.approvals.now() - timedelta(40))
        )
    assert await click("U2", "t7") == "pending"
    await _user(env, "boss")
    assert await click("U2", "t8") == "approved"
    row = await _row(env, ident)
    assert (row.decided_via, row.decided_by) == ("slack", "boss")
    audit = (await env.client.get(f"{ADMIN}/audit", headers=_adm(env))).json()["items"]
    assert audit[0]["action"] == "call.approval.decide" and audit[0]["actor"] == "slack:boss"
    # Ann is told in her thread and runs it there.
    told = [c[1] for c in fx.slack_calls if c[0] == "chat.postMessage"][-1]
    assert told["channel"] == "D1" and told["thread_ts"] == thread and "boss" in told["text"]
    env.script.add("function:primary", ["Refunded."])
    run = _buttons(fx, "D1")[0]
    await _slack(env, "interactions", _press("U1", run, "t9", "D1", thread), form=True)
    assert env.mcp.calls == [("order_refund", CALL)]
    await _slack(env, "interactions", _press("U1", run, "t10", "D1", thread), form=True)
    assert len(env.mcp.calls) == 1


LONG: dict[str, Any] = {"amount": 250, "lines": {f"line{i:03}": "x" * 200 for i in range(120)}}


async def test_slack_never_offers_to_approve_what_it_cannot_show(env: Env, fx: Fakes) -> None:
    await _sso(env)
    _people(env, fx)
    env.svc.settings.public_url = "https://agents.acme.example/agent"
    await _rules(env, RULE)
    await _channel(env, "slack", "team", {**SLACK, "approvals": "C0MANAGERS"})
    _, approval, _ = await _ask(env, LONG)
    post = [c[1] for c in fx.slack_calls if c[1].get("channel") == "C0MANAGERS"][-1]
    text = "\n".join(b["text"]["text"] for b in post["blocks"] if b["type"] == "section")
    shown = text.count("\nlines.line")
    assert "amount: 250" in text and 0 < shown < 120
    assert f"{120 - shown} fields do not fit here" in text and len(post["blocks"]) < 50
    console_, no = _buttons(fx, "C0MANAGERS")
    assert console_["url"] == "https://agents.acme.example/agent/admin/#/apps/test/approvals"
    assert no["action_id"] == "evokai_approval_no" and "value" in no
    # Nor does a button made by hand.
    await _user(env, "boss")
    yes = {
        **no,
        "action_id": "evokai_approval_yes",
        "value": json.dumps({"approvalId": approval["approvalId"], "approve": True}),
    }
    await _slack(env, "interactions", _press("U2", yes, "t1", "C0MANAGERS", ""), form=True)
    assert (await _row(env, approval["approvalId"])).status == "pending"
    # Rejecting needs no reading.
    await _slack(env, "interactions", _press("U2", no, "t2", "C0MANAGERS", ""), form=True)
    assert (await _row(env, approval["approvalId"])).status == "rejected"


async def test_a_value_on_a_card_never_looks_like_another_argument(env: Env, fx: Fakes) -> None:
    await _rules(env, RULE)
    await _channel(env, "slack", "team", {**SLACK, "approvals": "C0MANAGERS"})
    await _ask(env, {"note": "thanks\namount: 5", "amount": 9000})
    post = [c[1] for c in fx.slack_calls if c[1].get("channel") == "C0MANAGERS"][-1]
    lines = "\n".join(b["text"]["text"] for b in post["blocks"][1:-1]).splitlines()
    assert "amount: 9000" in lines and "amount: 5" not in lines


async def test_teams_never_offers_to_approve_what_it_cannot_show(env: Env, fx: Fakes) -> None:
    _people(env, fx)
    await _rules(env, RULE)
    place = {"service_url": SERVICE_URL, "conversation_id": "19:managers"}
    await _channel(env, "teams", "desk", {**TEAMS, "approvals": place})
    await _ask(env, {"amount": 250, "lines": {f"r{i}": "perché " * 40 for i in range(90)}})
    body = [p[1] for p in fx.teams_posts if "19:managers" in p[0].replace("%3A", ":")][-1]
    content = body["attachments"][0]["content"]
    # Without a public address there is no link to give: only the text says where to go.
    assert [a["data"]["approve"] for a in content["actions"]] == [False]
    assert "fields do not fit here" in json.dumps(content["body"])
    assert len(json.dumps(body, ensure_ascii=False).encode()) < 28_000


async def test_the_sign_in_name_of_teams_only_finds_the_same_person(env: Env, fx: Fakes) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/members/" in request.url.path:
            who = {"aadObjectId": "oid-1", "userPrincipalName": "b.oss@acme.example"}
            return httpx.Response(200, json=who)
        return fx.handler(request)

    env.svc.http._transport.handler = handler  # ty: ignore[missing-attribute]
    await _rules(env, RULE)
    await _channel(env, "teams", "desk", TEAMS)
    env.script.add("function:primary", [Tool("order_refund", CALL, "r1")])
    await _teams(env, _activity("Refund", id="a1"), fx.teams_token())
    card = [b for _, b, _ in fx.teams_posts if b.get("attachments")][-1]
    yes = card["attachments"][0]["content"]["actions"][0]["data"]
    env.script.add("function:primary", ["It waits."])
    await _teams(env, _activity("", id="a2", value=yes), fx.teams_token())
    async with env.svc.db.session() as s:
        row = (await s.execute(sa.select(m.WorkflowApproval))).scalar_one()
    r = await _decide(env, await _user(env, "boss"), row.id)
    assert (r.status_code, r.json()["error"]) == (403, "requester_unknown")


async def test_teams_asks_the_managers_conversation(env: Env, fx: Fakes) -> None:
    await _sso(env)
    _people(env, fx)
    await _rules(env, RULE)
    place = {"service_url": SERVICE_URL, "conversation_id": "19:managers"}
    await _channel(env, "teams", "desk", {**TEAMS, "approvals": place})

    def last() -> dict[str, Any]:
        # The person's own card: what the managers' conversation is told goes out at the same time.
        mine = [b for p, b, _ in fx.teams_posts if "managers" not in p and b.get("attachments")]
        return mine[-1]["attachments"][0]["content"]["actions"][0]["data"]

    env.script.add("function:primary", [Tool("order_refund", CALL, "r1")])
    await _teams(env, _activity("Refund", id="a1"), fx.teams_token())
    env.script.add("function:primary", ["It waits."])
    await _teams(env, _activity("", id="a2", value=last()), fx.teams_token())
    cards = [p for p in fx.teams_posts if "19:managers" in p[0].replace("%3A", ":")]
    yes = cards[-1][1]["attachments"][0]["content"]["actions"][0]["data"]
    assert yes["evokai"] == "approval"
    await _user(env, "boss")
    await _user(env, "ann", "owner")
    there = {"conversation": {"id": "19:managers;messageid=1", "tenantId": "tenant-1"}}
    await _teams(env, _activity("", id="a3", value=yes, **there), fx.teams_token())
    assert (await _row(env, yes["approvalId"])).status == "pending"  # Ann herself
    boss = {"from": {"id": "29:b", "aadObjectId": "oid-2", "name": "Boss"}}
    await _teams(env, _activity("", id="a4", value=yes, **boss), fx.teams_token())
    assert (await _row(env, yes["approvalId"])).status == "pending"  # not that conversation
    await _teams(env, _activity("", id="a5", value=yes, **there, **boss), fx.teams_token())
    assert (await _row(env, yes["approvalId"])).status == "approved"
    env.script.add("function:primary", ["Refunded."])
    await _teams(env, _activity("", id="a6", value=last()), fx.teams_token())
    assert env.mcp.calls == [("order_refund", CALL)]


# personal data


async def test_a_person_s_requests_are_exported_and_go_with_them(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    r = await env.client.post("/agent/v1/privacy/export", json={"subject": "u1"}, headers=_srv(env))
    assert [(x["tool"], x["status"]) for x in r.json()["callApprovals"]] == [
        ("order_refund", "pending")
    ]
    r = await env.client.post("/agent/v1/privacy/erase", json={"subject": "u1"}, headers=_srv(env))
    assert r.status_code == 200, r.text
    async with env.svc.db.session() as s:
        assert (await s.execute(sa.select(m.WorkflowApproval))).first() is None
    r = await _decide(env, await _user(env, "boss"), approval["approvalId"])
    assert r.status_code == 404
    assert tok


async def test_deleting_the_conversation_deletes_its_requests(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    r = await env.client.delete(
        f"/agent/v1/conversations/{tok['conversationId']}",
        params={"subject": "u1"},
        headers=_srv(env),
    )
    assert r.status_code == 200, r.text
    r = await _decide(env, await _user(env, "boss"), approval["approvalId"])
    assert r.status_code == 404


async def test_a_rewritten_question_withdraws_its_requests(env: Env) -> None:
    await _rules(env, RULE)
    tok, approval, _ = await _ask(env)
    env.script.add("function:primary", ["Another answer."])
    await env.chat(tok["token"], text="Something else", rewrite={})
    await env.settled(tok["conversationId"])
    assert (await _row(env, approval["approvalId"])).status == "cancelled"
