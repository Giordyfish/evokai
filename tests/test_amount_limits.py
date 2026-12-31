"""Amount limits: exact comparisons on a number of a call (``evokai.guard.amounts``)."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from evokai.db import models as m
from evokai.guard.amounts import read
from evokai.guard.ask import AskRules, check_rules, parse_rules, stored
from tests.conftest import Env, Tool, types


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


async def _save(env: Env, *rules: dict[str, Any], status: int = 200) -> dict[str, Any]:
    r = await env.client.put(
        "/agent/v1/admin/ask-rules", json={"rules": list(rules)}, headers=_adm(env)
    )
    assert r.status_code == status, r.text
    return r.json()


def _over(value: str, effect: str = "refuse", **amount: Any) -> dict[str, Any]:
    return {
        "action": amount.pop("action", "pay"),
        "effect": effect,
        "amount": {"argument": "amount", "op": ">", "value": value, **amount},
    }


def _one(*rules: dict[str, Any]) -> AskRules:
    return AskRules.build(application=list(rules))


def _hit(rules: AskRules, **args: Any) -> str | None:
    found = rules.match("pay", args)
    return f"{found.placed.rule.effect}:{found.why}" if found else None


# reading a number


@pytest.mark.parametrize(
    ("written", "value"),
    [
        (1500, "1500"),
        (1500.1, "1500.1"),
        (0.1, "0.1"),
        ("1500", "1500"),
        ("1500.00", "1500"),
        ("1500,5", "1500.5"),
        ("1.500,00", "1500"),
        ("1,500.00", "1500"),
        ("1.500.000", "1500000"),
        ("1,500,000.25", "1500000.25"),
        ("1 500,00", "1500"),
        ("1\u00a0500", "1500"),
        ("1'500.50", "1500.5"),
        ("0.500", "0.5"),
        ("1500.000", "1500"),
        ("999,99", "999.99"),
        ("1500,5", "1500.5"),
        ("-20", "-20"),
        (" 12 ", "12"),
    ],
)
def test_a_number_that_says_one_thing_is_read_exactly(written: Any, value: str) -> None:
    got = read(written)
    assert got is not None and got.value == Decimal(value)


@pytest.mark.parametrize(
    "written",
    [
        "1.500",  # fifteen hundred in Italian, one and a half in English
        "1,500",
        "€ 1.500",
        "1500,500",  # a tool that drops the commas reads a million and a half
        "0,500",
        "1.500,000",
        None,
        "",
        True,
        False,
        [],
        {"value": 5},
        "about 100",
        "1e6",
        "100 20",
        "1.50.0",
        "1.5000,00",
        "1,2,3",
        "12%",
        "\u0661\u0662",  # digits of another script
        "1500 EUR USD",
        float("nan"),
        float("inf"),
        10**400,
        "9" * 40,
    ],
)
def test_a_value_that_may_be_read_in_two_ways_or_is_no_number_is_not_read(written: Any) -> None:
    assert read(written) is None


@pytest.mark.parametrize(
    ("written", "currency"),
    [("€ 1500", "EUR"), ("1500 eur", "EUR"), ("USD 20", "USD"), ("$20", ""), ("20", None)],
)
def test_the_currency_written_with_a_number_is_read(written: str, currency: str | None) -> None:
    got = read(written)
    assert got is not None and got.currency == currency


# comparing


@pytest.mark.parametrize(
    ("op", "value", "to", "yes", "no"),
    [
        (">", "1000", None, ["1000.01", 1001], [1000, "999.99"]),
        (">=", "1000", None, [1000, "1000.00"], ["999.99"]),
        ("<", "10", None, ["9.99", 0], [10]),
        ("<=", "10", None, [10], ["10.01"]),
        ("between", "10", "20", [10, 20, "15.5"], ["9.99", "20.01"]),
    ],
)
def test_the_comparisons_are_exact_at_their_edges(
    op: str, value: str, to: str | None, yes: list[Any], no: list[Any]
) -> None:
    rules = _one(_over(value, "ask", op=op, **({"to": to} if to else {})))
    assert [_hit(rules, amount=v) for v in yes] == ["ask:over"] * len(yes)
    assert [_hit(rules, amount=v) for v in no] == [None] * len(no)


def test_cents_are_never_lost_to_floating_point() -> None:
    # As floats, 0.1 + 0.2 is more than 0.3.
    rules = _one(_over("0.3", op=">", argument="lines.amount"))
    assert _hit(rules, lines=[{"amount": 0.1}, {"amount": 0.2}]) is None
    assert _hit(rules, lines=[{"amount": 0.1}, {"amount": 0.2}, {"amount": 0.01}]) == "refuse:over"


@pytest.mark.parametrize("args", [{}, {"amount": None}, {"amount": "1.500"}, {"amount": "a lot"}])
def test_an_amount_that_is_missing_or_not_clear_never_passes(args: dict[str, Any]) -> None:
    assert _hit(_one(_over("1000")), **args) == "refuse:unreadable"
    assert _hit(_one(_over("1000", "ask")), **args) == "ask:unreadable"
    # An exception needs an amount it can read: it lifts nothing here.
    rules = _one({"action": "pay"}, _over("1000", "default", op="<"))
    assert _hit(rules, **args) == "ask:None"
    assert _hit(rules, amount=5) is None


def test_a_line_without_an_amount_and_lines_split_to_stay_under_the_limit_are_seen() -> None:
    rules = _one(_over("1000", argument="lines.amount"))
    assert _hit(rules, lines=[{"amount": 10}, {"note": "x"}]) == "refuse:unreadable"
    assert _hit(rules, lines=[]) == "refuse:unreadable"
    assert _hit(rules, lines=[{"amount": 400}, {"amount": 400}, {"amount": 400}]) == "refuse:over"
    assert _hit(rules, lines=[{"amount": 400}, {"amount": 400}]) is None


def test_a_minus_sign_does_not_hide_an_amount() -> None:
    assert _hit(_one(_over("1000")), amount=-5000) == "refuse:over"
    assert _hit(_one(_over("1000")), amount=-500) is None


def test_a_currency_is_compared_only_with_its_own() -> None:
    eur = _over("1000", currency="EUR", currency_argument="currency")
    rules = _one(eur)
    assert _hit(rules, amount=1500, currency="eur") == "refuse:over"
    assert _hit(rules, amount=500, currency="EUR") is None
    assert _hit(rules, amount=500, currency="€") is None
    # Another currency, or none: it cannot be compared, so it does not pass.
    assert _hit(rules, amount=500, currency="USD") == "refuse:currency"
    assert _hit(rules, amount=500) == "refuse:currency"
    assert _hit(rules, amount=500, currency="$") == "refuse:currency"
    # The amount and the argument disagree.
    assert _hit(rules, amount="500 USD", currency="EUR") == "refuse:currency"
    # The same limit written for dollars judges the dollars, and only them.
    usd = _over("1100", currency="USD", currency_argument="currency")
    both = _one(eur, usd)
    assert _hit(both, amount=1050, currency="USD") is None
    assert _hit(both, amount=1050, currency="EUR") == "refuse:over"
    assert _hit(both, amount=1200, currency="USD") == "refuse:over"
    assert _hit(both, amount=5, currency="GBP") == "refuse:currency"
    # A milder rule for that currency does not stand in for the refusal.
    assert _hit(_one(eur, {**usd, "effect": "ask"}), amount=5, currency="USD") == "refuse:currency"
    # One that is about fewer calls does not take the others away from the first.
    narrow = _one(eur, {**usd, "argument": "customer", "resource": "VIP-*"})
    assert _hit(narrow, amount=5, currency="USD", customer="C-1") == "refuse:currency"


# the levels, with a refusal


def test_the_strictest_rule_of_a_list_wins_whatever_the_order() -> None:
    for order in ([0, 1], [1, 0]):
        both = [_over("5000", "refuse"), _over("500", "ask")]
        rules = _one(*(both[i] for i in order))
        assert _hit(rules, amount=6000) == "refuse:over"
        assert _hit(rules, amount=600) == "ask:over"
        assert _hit(rules, amount=60) is None


def test_a_lower_level_never_lifts_or_softens_a_refusal() -> None:
    rules = AskRules.build(
        deployment=[_over("5000")],
        application=[_over("1", "ask"), {"action": "*", "effect": "default"}],
        agent=[_over("1", "ask")],
    )
    hit = rules.match("pay", {"amount": 6000})
    assert hit is not None and hit.refused and hit.level == "deployment"
    # And a lower level's refusal holds over a higher one's ask.
    rules = AskRules.build(deployment=[_over("1", "ask")], agent=[_over("5000")])
    hit = rules.match("pay", {"amount": 6000})
    assert hit is not None and hit.refused and hit.level == "agent"


def test_a_default_can_cancel_a_refusal_of_its_own_list_only() -> None:
    own = [{"action": "pay", "effect": "refuse"}, _over("50", "default", op="<=")]
    assert _hit(_one(*own), amount=50) is None
    assert _hit(_one(*own), amount=51) == "refuse:None"
    assert check_rules(parse_rules(own), set()) == []
    assert len(check_rules(parse_rules(own[1:]), set())) == 1


def test_where_nobody_says_the_tags_a_limit_for_some_people_is_for_everybody() -> None:
    team = {"tags": ["team:ops"]}
    rules = [
        {**_over("100"), **team},
        {
            "action": "pay",
            "effect": "default",
            "amount": {"argument": "amount", "op": "<=", "value": "500"},
            "tags": ["team:finance"],
        },
        {"action": "read", **team},
    ]
    known = AskRules.build(application=rules, tags=["team:sales"])
    assert known.match("pay", {"amount": 200}) is None
    unknown = AskRules.build(application=rules, tags=["a2a"], tags_known=False)
    # The limit holds, the exception for others does not lift it, and asking stays as it was.
    assert _hit(unknown, amount=200) == "refuse:over"
    assert _hit(unknown.limits(), amount=200) == "refuse:over"
    assert _hit(unknown.with_agent(None), amount=200) == "refuse:over"
    assert unknown.match("read", {}) is None and _hit(unknown, amount=50) is None


def test_a_stored_rule_that_does_not_read_stays_closed() -> None:
    newer = {"action": "pay", "effect": "refuse", "amount": {"argument": "amount", "op": "~"}}
    assert _hit(_one(newer), amount=1) == "refuse:None"
    assert _hit(_one({"action": "pay", "effect": "something"}), amount=1) == "refuse:None"
    assert _hit(_one({**newer, "effect": "ask"}), amount=1) == "ask:None"
    # Its neighbours still hold, and it is only about its own tool.
    rules = _one(newer, {"action": "crm_*"})
    assert rules.match("crm_get", {}) is not None and rules.match("other", {}) is None


@pytest.mark.parametrize(
    ("amount", "why"),
    [
        ({"argument": "a", "value": "1.500"}, "plain digits"),
        ({"argument": "a", "value": "10 EUR"}, "plain digits"),
        ({"argument": "a", "value": "-1"}, "negative"),
        ({"argument": "a", "op": "between", "value": "1"}, "between needs"),
        ({"argument": "a", "op": ">", "value": "1", "to": "2"}, "between needs"),
        ({"argument": "a", "op": "between", "value": "2", "to": "1"}, "smaller"),
        ({"argument": "a", "op": "<", "value": "2", "per": "day"}, "over a period"),
        ({"argument": "a", "value": "2", "currency": "euro"}, "ISO code"),
        ({"argument": "a", "value": "2", "currency_argument": "c"}, "needs the currency"),
        ({"argument": " ", "value": "2"}, "argument"),
    ],
)
def test_a_limit_that_could_be_misread_is_refused_when_saved(
    amount: dict[str, Any], why: str
) -> None:
    with pytest.raises(ValidationError, match=why):
        parse_rules([{"action": "pay", "effect": "refuse", "amount": amount}])


def test_an_amount_is_stored_as_text_with_its_comparison() -> None:
    rules = parse_rules([
        _over("1000.50"),
        {"action": "pay", "amount": {"argument": "a", "value": 5}},
    ])
    assert [r["amount"] for r in stored(rules)] == [
        {"argument": "amount", "op": ">", "value": "1000.50"},
        {"argument": "a", "op": ">", "value": "5"},
    ]
    assert parse_rules(stored(rules)) == rules


# through the API


async def test_a_refused_call_does_not_run_and_the_agent_goes_on(env: Env) -> None:
    await _save(
        env,
        {**_over("1000", action="order_refund"), "label": {"en": "Refunds over 1000"}, "id": "big"},
    )
    env.script.add(
        "function:primary",
        [Tool("order_refund", {"amount": 5000}, "a")],
        ["I cannot refund that much."],
    )
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Refund 5000")
    # Nobody is asked: there is nothing to confirm.
    assert "confirm" not in types(ev) and ev[-1]["reason"] == "end_turn"
    assert env.mcp.calls == []
    told = str(env.script.seen[-1][1])
    assert "refused it: Refunds over 1000. Do not retry it" in told
    await env.settled(tok["conversationId"])
    events = await env.svc.store.security_events.query(env.app_id)
    mine = [e for e in events if e.control == "tools.rules"]
    assert [(e.rule, e.action, e.mode, e.tool) for e in mine] == [
        ("over", "blocked", "enforce", "order_refund")
    ]
    assert mine[0].details == {"askRule": "big", "level": "application"} and "5000" not in str(
        mine[0].snippet
    )


async def test_under_the_limit_a_change_still_asks(env: Env) -> None:
    await _save(env, _over("1000", action="order_refund"))
    env.script.add("function:primary", [Tool("order_refund", {"amount": 10}, "a")], ["Done."])
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Refund 10")
    confirm = next(e for e in ev if e["type"] == "confirm")
    assert confirm["why"] == [{"key": "confirm.why.writes"}]
    await env.chat(tok["token"], confirm={"actionId": confirm["actionId"], "approve": True})
    assert env.mcp.calls == [("order_refund", {"amount": 10})]


async def test_a_confirmation_given_before_the_rule_changed_does_not_lift_the_refusal(
    env: Env,
) -> None:
    env.script.add("function:primary", [Tool("order_refund", {"amount": 5000}, "a")], ["Refused."])
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Refund 5000")
    confirm = next(e for e in ev if e["type"] == "confirm")
    await _save(env, _over("1000", action="order_refund"))
    await env.chat(tok["token"], confirm={"actionId": confirm["actionId"], "approve": True})
    assert env.mcp.calls == []


async def test_an_unclear_amount_says_so_on_the_card(env: Env) -> None:
    await _save(env, _over("1000", "ask", action="order_refund"))
    env.script.add("function:primary", [Tool("order_refund", {"amount": "1.500"}, "a")])
    ev = await env.chat((await env.token())["token"], text="Refund")
    why = next(e for e in ev if e["type"] == "confirm")["why"][0]
    assert why["key"] == "confirm.why.rule"
    assert why["label"] == "The amount (amount) is missing or not clear"


# the total of a person


async def _rows(env: Env) -> list[tuple[str, str, bool]]:
    async with env.svc.db.session() as s:
        import sqlalchemy as sa

        a = m.CallAmount
        return [
            (x.subject, x.amount, x.counted)
            for x in (await s.execute(sa.select(a).order_by(a.at, a.id))).scalars()
        ]


async def test_a_call_split_into_smaller_ones_meets_the_limit_on_the_total(env: Env) -> None:
    await _save(env, _over("1000", action="orders_month", per="day"))
    calls = [[Tool("orders_month", {"amount": 400}, f"c{i}")] for i in range(3)]
    env.script.add("function:primary", *calls, ["Two done, one refused."])
    ev = await env.chat((await env.token())["token"], text="Pay 1200 in three")
    assert ev[-1]["reason"] == "end_turn"
    assert len(env.mcp.calls) == 2
    # What was refused does not count, so a smaller one still passes.
    assert await _rows(env) == [("u1", "400", True)] * 2
    env.script.add("function:primary", [Tool("orders_month", {"amount": 200}, "d")], ["Done."])
    await env.chat((await env.token())["token"], text="Pay 200")  # another conversation
    assert len(env.mcp.calls) == 3
    # Someone else has their own total.
    env.script.add("function:primary", [Tool("orders_month", {"amount": 900}, "e")], ["Done."])
    await env.chat((await env.token("u2"))["token"], text="Pay 900")
    assert len(env.mcp.calls) == 4


async def test_a_change_counts_when_it_runs_not_when_it_waits(env: Env) -> None:
    await _save(env, _over("1000", action="order_refund", per="week"))
    env.script.add("function:primary", [Tool("order_refund", {"amount": 700}, "a")], ["Done."])
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Refund 700")
    assert await _rows(env) == []
    confirm = next(e for e in ev if e["type"] == "confirm")
    await env.chat(tok["token"], confirm={"actionId": confirm["actionId"], "approve": True})
    assert await _rows(env) == [("u1", "700", True)]


async def test_two_calls_at_the_same_moment_never_pass_a_limit_together(env: Env) -> None:
    await _save(env, _over("1000", action="pay", per="day"))
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None
    guards = [
        env.svc.guard.turn(
            app, None, subject="u1", session_id=None, turn_id=f"t{i}", channel="browser"
        )
        for i in range(4)
    ]

    async def pay(g: Any) -> bool:
        ruled = await g.judge("pay", {"amount": 600}, "c")
        if ruled is not None:
            await g.dropped("c")
            return False
        await g.sent("c")
        return True

    assert sum(await asyncio.gather(*(pay(g) for g in guards))) <= 1


async def test_old_amounts_leave_the_total_and_the_table(env: Env) -> None:
    from datetime import timedelta

    from evokai.core.util import utcnow

    rules = _one(_over("1000", per="day"))
    totals, now = env.svc.guard.totals, utcnow()
    limits = rules.totals("pay")

    async def hold(call: str, at: Any) -> Decimal:
        used = await totals.hold(env.app_id, "u1", call, "pay", {"amount": 600}, limits, at)
        return used[limits[0].key]

    assert await hold("a", now - timedelta(hours=25)) == 0
    await totals.sent(env.app_id, "a")
    assert await hold("b", now - timedelta(minutes=30)) == 0  # held and never sent: a crash
    assert await hold("c", now) == 0
    await totals.sent(env.app_id, "c")
    assert await hold("d", now) == 600
    assert await totals.purge(now + timedelta(days=40)) == 4


async def test_erasing_a_person_erases_their_amounts_and_the_export_has_them(env: Env) -> None:
    await _save(env, _over("1000", action="orders_month", per="day"))
    env.script.add("function:primary", [Tool("orders_month", {"amount": 5}, "a")], ["Ok."])
    await env.chat((await env.token())["token"], text="Go")
    srv = {"Authorization": f"Bearer {env.server_key}"}
    r = await env.client.post("/agent/v1/privacy/export", json={"subject": "u1"}, headers=srv)
    assert [(x["tool"], x["value"]) for x in r.json()["limitedCalls"]] == [("orders_month", "5")]
    r = await env.client.post("/agent/v1/privacy/erase", json={"subject": "u1"}, headers=srv)
    assert r.status_code == 200, r.text
    assert await _rows(env) == []
