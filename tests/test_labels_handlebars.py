"""Confirm labels in Handlebars: ``count`` and ``map`` helpers, the first complete template wins."""

from __future__ import annotations

from typing import Any

import pytest

from evokai.agents.definitions import AgentDef
from evokai.core.errors import BadRequest
from evokai.guard.secrets import redact
from evokai.tools.labels import (
    LABEL_MAX,
    check_labels,
    confirm_card,
    confirm_label,
    render_label,
)
from tests.conftest import Env, Tool

TABLES = {"reasons": {"damaged": "Damaged in transit", "wrong_item": "Wrong item sent"}}
REFUND = [
    'Refund {{count orderIds}} orders as {{map reason "reasons"}}',
    'Refund order {{orderId}} as {{map reason "reasons"}}',
    "Refund order {{orderId}}",
    "Refund {{customer.name}}'s orders",
]


def _agent(labels: dict[str, Any], syntax: str = "handlebars") -> AgentDef:
    return AgentDef.model_validate({
        "name": "helper",
        "instructions": "x",
        "model": "function:x",
        "confirm_labels": labels,
        "confirm_values": TABLES,
        "template_syntax": syntax,
    })


def test_handlebars_labels_choose_first_complete_template() -> None:
    agent = _agent({"order_refund": REFUND})
    label = lambda args: confirm_label(agent, "order_refund", args)  # ruff: ignore[lambda-assignment]
    assert label({"orderIds": ["a", "b"], "reason": "damaged"}) == (
        "Refund 2 orders as Damaged in transit"
    )
    # Empty values count as missing, as before: the next complete template wins.
    assert label({"orderIds": [], "orderId": "o1", "reason": "wrong_item"}) == (
        "Refund order o1 as Wrong item sent"
    )
    assert label({"orderId": "o1", "reason": ""}) == "Refund order o1"
    assert label({"orderId": None, "customer": {"name": "Ada"}}) == "Refund Ada's orders"
    # A dotted path needs its last part too.
    assert label({"customer": {"name": ""}}) == "Run order_refund (customer.name: empty)"
    assert label({}) == "Run order_refund"


def test_map_and_count_helpers() -> None:
    agent = _agent({
        "pick": '{{count ids}} item(s): {{ids}}; reasons {{map reasons "reasons"}}',
        "one": '{{count id}} {{map reason "reasons"}} {{map other "reasons"}}',
        "flag": 'Urgent: {{urgent}}, literal \\{{urgent}}, JSON {"a": 1}',
    })
    args = {"ids": ["x", "y", "z"], "reasons": ["damaged", "unknown"]}
    assert confirm_label(agent, "pick", args) == (
        "3 item(s): x, y, z; reasons Damaged in transit, unknown"
    )
    assert confirm_label(agent, "one", {"id": "x", "reason": "damaged", "other": 7}) == (
        "1 Damaged in transit 7"
    )
    assert confirm_label(agent, "flag", {"urgent": True}) == (
        'Urgent: true, literal {{urgent}}, JSON {"a": 1}'
    )


def test_map_finds_a_boolean_as_it_is_printed() -> None:
    agent = AgentDef.model_validate({
        "name": "helper",
        "instructions": "x",
        "model": "function:x",
        "confirm_labels": {"ship": 'Ship {{map express "speed"}} ({{express}})'},
        "confirm_values": {"speed": {"true": "by express courier", "false": "by post"}},
        "template_syntax": "handlebars",
    })
    assert confirm_label(agent, "ship", {"express": True}) == "Ship by express courier (true)"
    assert confirm_label(agent, "ship", {"express": False}) == "Ship by post (false)"


def test_unknown_table_refused_on_save() -> None:
    check_labels({"order_refund": REFUND}, TABLES)
    with pytest.raises(BadRequest, match="refunds") as e:
        check_labels({"order_refund": 'As {{map reason "refunds"}}'}, TABLES)
    assert e.value.code == "label_template"
    with pytest.raises(BadRequest, match="shout") as e:
        check_labels({"order_refund": "{{shout reason}}"}, TABLES)
    assert e.value.code == "label_template"
    with pytest.raises(BadRequest) as e:
        check_labels({"order_refund": "{{#if reason}}x"}, TABLES)
    assert e.value.code == "label_template"
    with pytest.raises(BadRequest) as e:
        check_labels({"order_refund": "{{map reason table}}"}, TABLES)
    assert e.value.code == "label_template"


async def test_unknown_table_refused_by_the_api(env: Env) -> None:
    adm = {"Authorization": f"Bearer {env.admin_key}"}
    r = await env.client.get("/agent/v1/admin/agents", headers=adm)
    body = next(x for x in r.json()["items"] if x["name"] == "helper")
    body.pop("version")
    body["confirm_labels"] = {"order_refund": 'Refund as {{map reason "refunds"}}'}
    r = await env.client.put("/agent/v1/admin/agents/helper", json=body, headers=adm)
    assert r.status_code == 400 and r.json()["error"] == "label_template", r.text


def test_an_argument_named_like_a_helper_is_never_shadowed() -> None:
    # Handlebars calls a helper for a bare {{count}}: the card would say 1 for count=50.
    with pytest.raises(BadRequest, match=r"this\.count") as e:
        check_labels({"create": "Create {{count}} items"}, TABLES)
    assert e.value.code == "label_template"
    check_labels({"create": "Create {{this.count}} items"}, TABLES)
    agent = _agent({"create": ["Create {{count}} items", "Create {{this.count}} items"]})
    assert confirm_label(agent, "create", {"count": 50}) == "Create 50 items"
    # The log helper would write the arguments to the service's log.
    with pytest.raises(BadRequest) as e:
        check_labels({"create": "{{log count}} Create"}, TABLES)
    assert e.value.code == "label_template"


def test_legacy_labels_unchanged() -> None:
    legacy = [
        "Refund {orderIds|count} orders{onlyUnshipped|map:unshipped} as {reason|map:reasons}",
        "Refund order {orderId} as {reason|map:reasons}",
        "Close {ret.id} {flag}",
    ]
    agent = _agent({"t": legacy}, syntax="legacy")
    args = {"orderIds": ["a", "b"], "reason": "damaged", "onlyUnshipped": True}
    assert confirm_label(agent, "t", args) == "Refund 2 ordersTrue as Damaged in transit"
    assert confirm_label(agent, "t", {"orderId": "o1", "reason": "x"}) == "Refund order o1 as x"
    assert confirm_label(agent, "t", {"ret": {"id": 4}, "flag": False}) == "Close 4 False"
    # Workflow approvals keep the older label grammar.
    assert render_label("Pay {amount}", {"amount": 3}, {}) == "Pay 3"


MAIL = ["Send to {{to}}: {{body}}"]
LONG = "Dear reader, " + "the parcel is on its way. " * 90 + "Pay to account 42."


@pytest.mark.parametrize("syntax", ["handlebars", "legacy"])
def test_a_long_argument_shortens_its_value_and_never_the_card(syntax: str) -> None:
    template = MAIL if syntax == "handlebars" else ["Send to {to}: {body}"]
    agent = _agent({"customer_email": template}, syntax)
    args = {"to": "ada@example.com", "body": LONG}
    assert len(LONG) > LABEL_MAX
    card = confirm_card(agent, "customer_email", args)
    assert card["label"].startswith("Send to ada@example.com: Dear reader, the parcel")
    # The end is there too, and the card says how much is not.
    assert card["label"].endswith("Pay to account 42.")
    assert f"[... {len(LONG) - 1000} more characters ...]" in card["label"]
    assert len(card["label"]) <= LABEL_MAX
    assert card["details"] == [{"name": "body", "value": LONG}]
    # Said aloud it is short, names who receives it and says there is more.
    assert len(card["spoken"]) < 400
    assert card["spoken"].startswith("Send to ada@example.com: Dear reader")
    assert card["spoken"].endswith("and more, shown on the card")


def test_a_label_that_fits_is_the_whole_card() -> None:
    agent = _agent({"customer_email": MAIL})
    assert confirm_card(agent, "customer_email", {"to": "a@example.com", "body": "Hi"}) == {
        "label": "Send to a@example.com: Hi"
    }


@pytest.mark.parametrize("size", [3_000, 1_500_000])
def test_a_label_over_any_limit_is_still_complete(size: int) -> None:
    agent = _agent({"customer_email": MAIL})
    card = confirm_card(agent, "customer_email", {"to": "a@example.com", "body": "x" * size})
    assert card["label"].startswith("Send to a@example.com: xxx")
    assert card["details"] == [{"name": "body", "value": "x" * size}]


def test_many_items_say_how_many_are_left_and_the_count_stays_true() -> None:
    agent = _agent({"tag": ["Tag {{count ids}} books: {{ids}}"]})
    ids = [f"book-{n:04}" for n in range(500)]
    card = confirm_card(agent, "tag", {"ids": ids})
    assert card["label"].startswith("Tag 500 books: book-0000, book-0001")
    shown = card["label"].count("book-")
    assert card["label"].endswith(f"and {500 - shown} more")
    assert card["details"] == [{"name": "ids", "value": ", ".join(ids)}]


def test_without_a_complete_template_the_card_lists_the_arguments() -> None:
    args = {
        "orderId": "",
        "reason": "damaged",
        "customer": {"name": "Ada", "vip": True},
        "note": None,
        "lines": [{"sku": "b1", "qty": 2}],
    }
    # A missing field: the values still go through the agent's tables; an emptied field is said.
    card = confirm_card(_agent({"order_refund": REFUND[:2]}), "order_refund", args)
    assert card["label"] == (
        "Run order_refund (orderId: empty, reason: Damaged in transit, customer.name: Ada, "
        'customer.vip: true, lines: [{"sku": "b1", "qty": 2}])'
    )
    # No template at all, a long value: shortened in the label, whole in the details.
    card = confirm_card(_agent({}), "customer_email", {"to": "a@example.com", "body": LONG})
    assert card["label"].startswith("Run customer_email (to: a@example.com, body: Dear reader")
    assert {"name": "body", "value": LONG} in card["details"]


def test_hundreds_of_arguments_say_how_many_are_left() -> None:
    args = {f"field_{n}": "v" * 100 for n in range(300)}
    card = confirm_card(_agent({}), "bulk", args)
    assert len(card["label"]) <= LABEL_MAX + 40
    assert "more)" in card["label"]
    assert len(card["details"]) == 300


def test_the_listed_arguments_hide_secrets() -> None:
    key = "known-secret-value-123456"
    hide = lambda t: redact(t, known=(key,))  # ruff: ignore[lambda-assignment]
    card = confirm_card(_agent({}), "call", {"token": key, "body": key + LONG}, hide=hide)
    assert key not in str(card)


async def test_a_long_argument_reaches_the_person_in_every_answer(env: Env) -> None:
    """The issue: a long argument left only the tool's name on the card."""
    period = "2026-10 " + "and the month before, " * 120
    env.script.add("function:primary", [Tool("order_refund", {"period": period})])
    token = (await env.token())["token"]
    events = await env.chat(token, text="Refund October")
    confirm = next(e for e in events if e["type"] == "confirm")
    assert "2026-10 and the month before" in confirm["items"][0]
    assert "more characters" in confirm["items"][0]
    assert confirm["details"] == [[{"name": "period", "value": period}]]
    # A reload draws the same card, and what runs is the whole argument.
    r = await env.client.get(
        "/agent/v1/session/conversation", headers={"Authorization": f"Bearer {token}"}
    )
    assert r.json()["pending"]["details"] == confirm["details"]
    env.script.add("function:primary", ["Done."])
    await env.chat(token, confirm={"actionId": confirm["actionId"], "approve": True})
    assert env.mcp.calls == [("order_refund", {"period": period})]
