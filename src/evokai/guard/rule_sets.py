"""Ready-made rules for customer care, sales and HR.

A set proposes modes and limits for the security policy, and ask rules with amounts, for tools a
team of that kind usually has. The names of the tools, their arguments and the limits are fields to
fill in: nobody but the application knows them. ``plan`` says what would change; what it proposes is
saved like any other change of the policy and of the ask rules.

A plan only adds. A control goes up or stays, a limit goes down or stays, and a rule is added after
the application's own: it never replaces one, not even one of the same set that was changed since.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from evokai.guard.ask import wildcard
from evokai.guard.config import CONTROLS, RANK, Effective, Mode, parse

FieldKind = Literal["tools", "argument", "limit", "currency"]


@dataclass(frozen=True)
class Field:
    """Something to fill in."""

    id: str
    kind: FieldKind
    default: str = ""


@dataclass(frozen=True)
class Rule:
    """An ask rule of a set, for each of the tools of a field."""

    id: str
    tools: str
    effect: Literal["ask", "manager", "refuse"]
    en: str
    it: str
    argument: str = ""
    """The field with the amount's argument (with ``limit``)."""
    limit: str = ""
    """The field with the limit: left empty, the rule is left out."""
    per: Literal["day", "week", "month"] | None = None
    money: bool = True
    """Whether the amount has a currency (a percentage has none)."""
    role: Literal["operator", "owner"] = "operator"


@dataclass(frozen=True)
class RuleSet:
    """A ready-made set."""

    id: str
    modes: dict[str, Mode]
    fields: tuple[Field, ...]
    rules: tuple[Rule, ...]
    limits: dict[str, int] = field(default_factory=dict)
    """Settings that are a highest number (``group.name``): the lower of the two holds."""


MONEY = (Field("currency", "currency"), Field("currency_argument", "argument", "currency"))
COMMON: dict[str, Mode] = {
    "input.injection": "enforce",
    "input.secrets": "enforce",
    "untrusted.injection": "enforce",
    "pii.model": "enforce",
    "output.secrets": "enforce",
    "output.system_prompt": "enforce",
    "tools.args": "enforce",
    "tools.loop": "enforce",
    # Never enforce here: it would take away, at once, every tool nobody has approved yet.
    "tools.changes": "monitor",
}

SETS: tuple[RuleSet, ...] = (
    RuleSet(
        "customer_care",
        {**COMMON, "abuse.rate": "enforce"},
        (
            Field("refund_tools", "tools", "*create_refund*, *issue_refund*"),
            Field("refund_argument", "argument", "amount"),
            Field("refund_manager", "limit", "100"),
            Field("refund_day", "limit", "300"),
            Field("refund_refuse", "limit", "1000"),
            *MONEY,
        ),
        (
            Rule(
                "refund-manager",
                "refund_tools",
                "manager",
                "A refund above the limit needs a manager",
                "Un rimborso oltre il limite richiede un responsabile",
                "refund_argument",
                "refund_manager",
            ),
            Rule(
                "refund-day",
                "refund_tools",
                "manager",
                "The day's refunds are above the limit: a manager decides",
                "I rimborsi della giornata superano il limite: decide un responsabile",
                "refund_argument",
                "refund_day",
                per="day",
            ),
            Rule(
                "refund-refuse",
                "refund_tools",
                "refuse",
                "A refund this large is not made in the chat",
                "Un rimborso di questo importo non si fa in chat",
                "refund_argument",
                "refund_refuse",
            ),
        ),
        {"abuse.requests_per_minute": 20, "tools.max_calls_per_turn": 20},
    ),
    RuleSet(
        "sales",
        dict(COMMON),
        (
            Field("discount_tools", "tools", "*apply_discount*, *set_discount*"),
            Field("discount_argument", "argument", "percent"),
            Field("discount_manager", "limit", "15"),
            Field("discount_refuse", "limit", "40"),
            Field("order_tools", "tools", "*create_order*, *send_quote*"),
            Field("order_argument", "argument", "total"),
            Field("order_manager", "limit", "10000"),
            *MONEY,
        ),
        (
            Rule(
                "discount-manager",
                "discount_tools",
                "manager",
                "A discount above the limit needs a manager",
                "Uno sconto oltre il limite richiede un responsabile",
                "discount_argument",
                "discount_manager",
                money=False,
            ),
            Rule(
                "discount-refuse",
                "discount_tools",
                "refuse",
                "A discount this large is not allowed",
                "Uno sconto così alto non è permesso",
                "discount_argument",
                "discount_refuse",
                money=False,
            ),
            Rule(
                "order-manager",
                "order_tools",
                "manager",
                "An order above the limit needs a manager",
                "Un ordine oltre il limite richiede un responsabile",
                "order_argument",
                "order_manager",
            ),
        ),
        {"tools.max_calls_per_turn": 30},
    ),
    RuleSet(
        "hr",
        {**COMMON, "pii.history": "enforce", "memory.write": "enforce"},
        (
            Field("pay_tools", "tools", "*update_salary*, *set_salary*, *create_bonus*"),
            Field("pay_argument", "argument", "amount"),
            Field("pay_refuse", "limit", "10000"),
            Field("leave_tools", "tools", "*terminate_employee*, *delete_employee*"),
            Field("export_tools", "tools", "*export_employees*, *export_payroll*"),
            *MONEY,
        ),
        (
            Rule(
                "pay-manager",
                "pay_tools",
                "manager",
                "A change of pay needs an owner's approval",
                "Una variazione di retribuzione richiede l’approvazione di un proprietario",
                role="owner",
            ),
            Rule(
                "pay-refuse",
                "pay_tools",
                "refuse",
                "An amount this large is not entered in the chat",
                "Un importo così alto non si inserisce in chat",
                "pay_argument",
                "pay_refuse",
            ),
            Rule(
                "leave-manager",
                "leave_tools",
                "manager",
                "Ending an employment needs an owner's approval",
                "La fine di un rapporto di lavoro richiede l’approvazione di un proprietario",
                role="owner",
            ),
            Rule(
                "export-manager",
                "export_tools",
                "manager",
                "An export of people's data needs a manager",
                "Un’esportazione dei dati delle persone richiede un responsabile",
            ),
        ),
        {"tools.max_calls_per_turn": 20},
    ),
)
BY_ID = {s.id: s for s in SETS}


def names(text: str) -> list[str]:
    """Tool names or patterns, separated by commas or lines.

    Returns:
        Each once, in order.
    """
    return list(dict.fromkeys(x.strip() for x in text.replace("\n", ",").split(",") if x.strip()))


def filled(s: RuleSet, given: Mapping[str, str]) -> dict[str, str]:
    """The fields with what was given over their defaults.

    Returns:
        A text for each field.

    Raises:
        ValueError: A field the set does not have, or an argument left empty next to a limit.
    """
    if bad := sorted(set(given) - {f.id for f in s.fields}):
        raise ValueError(f"unknown fields: {', '.join(bad)}")
    out = {f.id: str(given.get(f.id, f.default)).strip() for f in s.fields}
    for r in s.rules:
        if r.limit and out[r.limit] and names(out[r.tools]) and not out[r.argument]:
            raise ValueError(f"{r.argument}: a limit needs the argument that holds the amount")
    return out


def rules_of(s: RuleSet, values: Mapping[str, str]) -> list[dict[str, Any]]:
    """The ask rules of a set with its fields filled in.

    Returns:
        Rules as they are written (not checked yet).
    """
    out: list[dict[str, Any]] = []
    for r in s.rules:
        if r.limit and not values[r.limit]:
            continue
        tools = names(values[r.tools])
        if r.per and tools:
            # One total for all the tools: counted apart, the limit would hold once for each.
            tools = [", ".join(tools)]
        for i, tool in enumerate(tools):
            rule: dict[str, Any] = {
                "id": f"{s.id}.{r.id}" + (f".{i + 1}" if i else ""),
                "action": tool,
                "effect": r.effect,
                "label": {"en": r.en, "it": r.it},
            }
            if r.limit:
                amount = {"argument": values[r.argument], "op": ">", "value": values[r.limit]}
                if r.per:
                    amount["per"] = r.per
                if r.money and values["currency"]:
                    amount["currency"] = values["currency"]
                    if values["currency_argument"]:
                        amount["currency_argument"] = values["currency_argument"]
                rule["amount"] = amount
            if r.effect == "manager" and r.role != "operator":
                rule["approvers"] = {"roles": [r.role]}
            out.append(rule)
    return out


@dataclass(frozen=True)
class Plan:
    """What applying a set would change."""

    security: dict[str, Any] | None
    """The application's policy with the set in it (as it was when nothing changes)."""
    modes: list[dict[str, str]]
    settings: list[dict[str, Any]]
    rules: list[dict[str, Any]]
    """The rules to add."""
    kept: list[str]
    """Rules of the set the application already has, as they are there."""


def plan(
    s: RuleSet,
    rules: list[dict[str, Any]],
    security: dict[str, Any] | None,
    ask_rules: list[dict[str, Any]] | None,
    effective: Effective,
) -> Plan:
    """What a set would change in an application, only ever upwards.

    Args:
        s: The set.
        rules: Its rules (``rules_of``), as stored.
        security: The application's own policy, as stored.
        ask_rules: The application's own ask rules, as stored.
        effective: The policy that applies to the application now.

    Returns:
        The plan.
    """
    own = parse(security).stored() or {}
    modes, settings = [], []
    for control in (c.id for c in CONTROLS):
        now, wanted = effective.mode(control), s.modes.get(control, "off")
        if RANK[wanted] > RANK[now]:
            modes.append({"control": control, "from": now, "to": wanted})
            own["modes"] = {**own.get("modes", {}), control: wanted}
    current = effective.settings.model_dump(mode="json")
    for name, wanted in s.limits.items():
        group, key = name.split(".")
        now = (current.get(group) or {}).get(key)
        if now is None or wanted < now:
            settings.append({"setting": name, "from": now, "to": wanted})
            own[group] = {**own.get(group, {}), key: wanted}
    there = {r.get("id") for r in ask_rules or []}
    return Plan(
        security=own or None,
        modes=modes,
        settings=settings,
        rules=[r for r in rules if r["id"] not in there],
        kept=[r["id"] for r in rules if r["id"] in there],
    )


def matching(rule: dict[str, Any], tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The application's tools a rule is about.

    Returns:
        ``{name, mutating}`` of each.
    """
    return [
        {"name": t["name"], "mutating": t["mutating"]}
        for t in tools
        if wildcard(rule["action"], t["name"])
    ]


def base_of(set_id: str, values: Mapping[str, str], security: Any, ask_rules: Any) -> str:
    """What a preview was made from: applying says it, and is refused when it is no longer so.

    Returns:
        A digest.
    """
    text = json.dumps([set_id, dict(values), security or {}, ask_rules or []], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:32]
