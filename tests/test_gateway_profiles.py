"""Profiles of a gateway: who has them, which one wins, what holds over them, and why."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from evokai.gateway import desktops, mcp_servers, profiles, rules
from evokai.identity import directory
from evokai.identity.models import GatewayPerson
from evokai.identity.sso import SsoConfig
from tests.conftest import Env
from tests.some import some
from tests.test_console_sso import CONFIG, CONSOLE, FakeIdp, idp  # ruff: ignore[unused-import] (a fixture)
from tests.test_data_door import OP as SHOP_OP
from tests.test_data_door import Shop, console, shop  # ruff: ignore[unused-import] (a fixture)
from tests.test_data_door_oauth import _sso
from tests.test_gateway import GW, OP, SECRET, Gate, Upstream, _gateway, message

WORK = "ada" + "@" + str(CONFIG["allowed_domains"][0])  # ty: ignore[not-subscriptable]


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Upstream())


def profile(id: str, **more: Any) -> dict[str, Any]:
    return {"id": id, "name": id.title(), **more}


async def put(gate: Gate, *items: dict[str, Any], status: int = 200) -> dict[str, Any]:
    r = await gate.env.client.put(
        f"{GW}/{gate.id}/profiles", json={"items": list(items)}, headers=OP
    )
    assert r.status_code == status, r.text
    return r.json()


async def effective(gate: Gate, tool: str = "claude_code") -> dict[str, Any]:
    r = await gate.env.client.get(
        f"{GW}/{gate.id}/people/{gate.key_id}/effective", params={"tool": tool}, headers=OP
    )
    assert r.status_code == 200, r.text
    said = r.json()
    return {**said, "rows": {x["field"]: x for x in said["rows"]}}


def row(value: Any, where: str, name: str = "") -> dict[str, Any]:
    return {"value": value, "from": where, "name": name}


def short(said: dict[str, Any]) -> dict[str, Any]:
    return {k: said[k] for k in ("value", "from", "name")}


async def test_a_profile_holds_for_the_people_it_is_given_to(gate: Gate) -> None:
    assert (await gate.send(message("hello"))).status_code == 200
    await put(gate, profile("sales", rules={"tools": {"claude_code": "block"}}))
    assert (await gate.send(message("hello"))).status_code == 200  # given to nobody
    said = await put(
        gate, profile("sales", people=[gate.key_id], rules={"tools": {"claude_code": "block"}})
    )
    assert [p["id"] for p in said["given"]["sales"]] == [gate.key_id]
    r = await gate.send(message("hello"))
    assert r.status_code == 451 and "Claude Code" in r.text
    await put(gate)
    assert (await gate.send(message("hello"))).status_code == 200


async def test_its_models_take_the_place_of_the_gateways(gate: Gate) -> None:
    r = await gate.env.client.patch(
        f"{GW}/{gate.id}", json={"allowed_models": ["claude-haiku-*"]}, headers=OP
    )
    assert r.status_code == 200
    said = message("hello")
    assert (await gate.send(said)).status_code == 451
    await put(gate, profile("dev", people=[gate.key_id], models=[said["model"]]))
    assert (await gate.send(said)).status_code == 200
    assert short((await effective(gate))["rows"]["models"]) == row(
        [said["model"]], "profile", "Dev"
    )
    # An empty list says any model; no list says nothing.
    await put(gate, profile("dev", people=[gate.key_id], models=[]))
    assert (await gate.send(said)).status_code == 200
    await put(gate, profile("dev", people=[gate.key_id]))
    assert (await gate.send(said)).status_code == 451


async def test_the_first_profile_wins_field_by_field_and_the_person_over_both(gate: Gate) -> None:
    mine = {"people": [gate.key_id]}
    first = profile("first", **mine, rules={"tokens_per_day": 10, "controls": {"scope": "enforce"}})
    second = profile(
        "second",
        **mine,
        rules={
            "tokens_per_day": 99,
            "tokens_per_month": 500,
            "controls": {"scope": "off", "input.size": "monitor"},
            "topics": ["layoffs"],
        },
    )
    await put(gate, first, second)
    rows = (await effective(gate))["rows"]
    assert short(rows["tokens_per_day"]) == row(10, "profile", "First")
    assert short(rows["tokens_per_month"]) == row(500, "profile", "Second")
    assert short(rows["controls.scope"]) == row("enforce", "profile", "First")
    assert short(rows["controls.input.size"]) == row("monitor", "profile", "Second")
    (other,) = rows["tokens_per_day"]["others"]
    assert (other["name"], other["value"], other["nearer"]) == ("Second", 99, False)
    await put(gate, second, first)  # the order is the rule
    assert short((await effective(gate))["rows"]["tokens_per_day"]) == row(99, "profile", "Second")
    r = await gate.env.client.patch(
        f"{GW}/{gate.id}/people/{gate.key_id}", json={"rules": {"tokens_per_day": 7}}, headers=OP
    )
    assert r.status_code == 200
    assert short((await effective(gate))["rows"]["tokens_per_day"]) == row(7, "person")


async def test_a_lock_and_a_minimum_hold_over_a_profile(gate: Gate) -> None:
    await put(
        gate,
        profile("free", people=[gate.key_id], rules={"secrets": False, "max_chars": 900_000}),
    )
    assert (await effective(gate))["rows"]["secrets"]["value"] is False
    locked = {
        "modes": {"input.secrets": "enforce", "input.size": "enforce"},
        "input": {"max_chars": 50},
        "gateway": {"action": "refuse"},
        "locked": ["input.secrets", "input.size"],
    }
    await gate.policy(locked)
    said = (await effective(gate))["rows"]
    assert short(said["secrets"]) == row(True, "gateway") and said["secrets"]["locked"]
    assert said["secrets"]["others"] == [
        {"from": "profile", "name": "Free", "value": False, "nearer": True}
    ]
    assert short(said["max_chars"]) == row(50, "gateway")
    r = await gate.send(message(f"my key is {SECRET}"))
    assert r.status_code != 200 and not gate.up.calls


async def test_the_system_policys_minimum_holds_too(gate: Gate) -> None:
    c, path = gate.env.client, "/agent/v1/console/system-policy"
    minimum = {"security": {"modes": {"input.secrets": "enforce"}}}
    try:
        assert (await c.put(path, json=minimum, headers=OP)).status_code == 200
        await put(gate, profile("free", people=[gate.key_id], rules={"secrets": False}))
        said = (await effective(gate))["rows"]["secrets"]
        assert (said["value"], said["from"]) == (True, "system")
    finally:
        await c.put(path, json={"security": None}, headers=OP)


async def test_a_computer_gets_the_rules_already_put_together(gate: Gate) -> None:
    svc = gate.env.svc
    await put(
        gate,
        profile(
            "dev",
            people=[gate.key_id],
            rules={"level": "strong", "skills": ["release"], "tools": {"codex": "allow"}},
            models=["claude-*"],
            mcp={"new": "review", "rules": {"remote:files.example": "block"}},
        ),
    )
    gw = await svc.store.applications.get(gate.id)
    settings = {
        **some(some(gw).gateway),
        "mcp": {"inventory": True, "rules": {"remote:a.example": "block"}},
    }
    await svc.store.applications.update(gate.id, by="test", gateway=settings)
    gw = await svc.store.applications.get(gate.id)
    key = await svc.store.applications.key(gate.key_id)
    said = desktops.rules_for(svc, some(gw), GatewayPerson.of(key))
    assert said["own"] == {"level": "strong", "tools": {"codex": "allow"}}
    assert said["models"] == ["claude-*"]
    assert said["mcp"]["new"] == "review"
    assert said["mcp"]["rules"] == {"remote:a.example": "block", "remote:files.example": "block"}
    assert "profiles" not in str(said)  # a computer of an older version refuses unknown words
    other = desktops.rules_for(svc, some(gw), GatewayPerson(gate.id, "k2", "Other"))
    assert (other["own"], other["models"], other["mcp"]["new"]) == ({}, [], "allow")
    shown = await effective(gate)
    assert short(shown["mcp"]["new"]) == row("review", "profile", "Dev")
    assert shown["profiles"] == [{"id": "dev", "name": "Dev", "group": None}]


def test_skills_of_several_profiles_add_up() -> None:
    settings = {
        "profiles": [
            profile("a", people=["k"], rules={"skills": ["one"]}),
            profile("b", groups=["Staff"], rules={"skills": ["two"]}),
        ]
    }
    person = GatewayPerson("g", "k", "Ada", rules={"skills": ["three"]}, groups=("staff",))
    assert set(rules.own(settings, person).skills or []) == {"one", "two", "three"}
    assert profiles.given(settings, person)[1][1] == "Staff"


def test_a_profile_nobody_can_read_lets_its_people_do_nothing() -> None:
    settings = {"profiles": [profile("new", people=["k"], future=True)]}
    assert rules.blocked(settings, GatewayPerson("g", "k", "Ada"), "claude_code")
    assert not rules.blocked(settings, GatewayPerson("g", "z", "Bo"), "claude_code")
    assert not profiles.readable(settings)
    assert mcp_servers.of(settings).new == "allow"


async def test_a_rule_on_models_can_name_a_profile_which_then_stays(gate: Gate) -> None:
    dev = profile("dev", people=[gate.key_id])
    await put(gate, dev, profile("other"))
    where = f"{GW}/{gate.id}/model-rules"
    stop = {"name": "Not for them", "then": "refuse", "when": {"profiles": ["dev"]}}
    r = await gate.env.client.put(where, json={"items": [stop]}, headers=OP)
    assert r.status_code == 200
    assert (await gate.send(message("hello"))).status_code == 451
    await put(gate, dev)  # the other may go
    assert (await put(gate, profile("other"), status=409))["error"] == "in_use"
    gw = await gate.env.svc.store.applications.get(gate.id)
    person = GatewayPerson.of(await gate.env.svc.store.applications.key(gate.key_id))
    (sent,) = desktops.rules_for(gate.env.svc, some(gw), person)["model_rules"]
    assert "when" not in sent
    said = desktops.rules_for(gate.env.svc, some(gw), GatewayPerson(gate.id, "k2", "Other"))
    assert "model_rules" not in said
    await put(gate, {**dev, "people": []})
    assert (await gate.send(message("hello"))).status_code == 200


@pytest.mark.parametrize(
    ("items", "code"),
    [
        ([profile("a"), profile("a")], "profile_twice"),
        ([profile("a"), {"id": "b", "name": " a "}], "profile_twice"),
        ([profile("a", people=["somebody"])], "unknown_person"),
        ([profile("a", rules={"controls": {"nope": "off"}})], "validation"),
        ([{"id": "../x", "name": "x"}], "validation"),
    ],
)
async def test_what_a_profile_may_not_be(gate: Gate, items: list[Any], code: str) -> None:
    said = await put(gate, *items, status=400)
    assert code == "validation" or said["error"] == code


async def test_only_owners_change_them_and_nobody_reads_another_gateways(gate: Gate) -> None:
    c, path = gate.env.client, f"{GW}/{gate.id}"
    for role, reads, writes in (("viewer", 200, 403), ("operator", 200, 403), ("owner", 200, 200)):
        cookie = await console(gate.env, {"development": role}, f"u-{role}")
        h = {**CONSOLE, "Cookie": f"evokai_console={cookie}"}
        assert (await c.get(f"{path}/profiles", headers=h)).status_code == reads
        r = await c.get(f"{path}/people/{gate.key_id}/effective", headers=h)
        assert r.status_code == reads
        r = await c.put(f"{path}/profiles", json={"items": []}, headers=h)
        assert r.status_code == writes, role
    cookie = await console(gate.env, {"test": "owner"}, "u-elsewhere")
    h = {**CONSOLE, "Cookie": f"evokai_console={cookie}"}
    assert (await c.get(f"{path}/profiles", headers=h)).status_code in {403, 404}
    assert (await c.get(f"{path}/profiles")).status_code == 401
    r = await c.get(f"{path}/people/nobody/effective", headers=OP)
    assert r.status_code == 404
    rows = await gate.env.svc.store.audit.query(None, everything=True, limit=20)
    assert "gateway.profiles" in {x.action for x in rows}


# The groups of the sign-in


def config(**more: Any) -> SsoConfig:
    return SsoConfig.model_validate({**CONFIG, **more})


@pytest.mark.parametrize(
    ("claims", "groups"),
    [
        ({"groups": ["a", "b"]}, ["a", "b"]),
        ({"groups": "a"}, ["a"]),
        ({}, []),
        ({"hasgroups": True}, None),
        ({"_claim_names": {"groups": "src1"}, "_claim_sources": {}}, None),
        ({"_claim_names": {"other": "src1"}}, []),
    ],
)
def test_the_groups_a_token_says(claims: dict[str, Any], groups: list[str] | None) -> None:
    assert directory.of_claims(config(), claims) == groups


async def test_the_sign_in_gives_the_profile_and_takes_it_back(shop: Shop, idp: FakeIdp) -> None:  # ruff: ignore[redefined-while-unused]
    c, svc = shop.env.client, shop.env.svc
    await c.patch(f"{GW}/{shop.gw}/people/{shop.key_id}", json={"email": WORK}, headers=SHOP_OP)
    design = profile("design", groups=["g-design"], rules={"tokens_per_day": 5})
    r = await c.put(f"{GW}/{shop.gw}/profiles", json={"items": [design]}, headers=SHOP_OP)
    assert r.status_code == 200

    async def names() -> list[str]:
        r = await c.get(f"{GW}/{shop.gw}/people", headers=SHOP_OP)
        return next(p["profiles"] for p in r.json()["items"] if p["id"] == shop.key_id)

    ada = {"email": WORK, "email_verified": True}
    assert await names() == []
    r = await _sso(shop, idp, {**ada, "groups": ["G-Design", "works council"]})
    assert r.headers["location"] == "/agent/data"
    assert await names() == ["Design"]
    key = await svc.store.applications.key(shop.key_id)
    assert some(some(key).directory)["groups"] == ["G-Design"]  # what no profile names is not kept
    # Too many groups to be listed: what was known stays.
    await _sso(shop, idp, {**ada, "hasgroups": True})
    assert await names() == ["Design"]
    # An e-mail nobody vouches for signs nobody in, and changes nothing.
    await _sso(shop, idp, {"email": WORK, "groups": []})
    assert await names() == ["Design"]
    await _sso(shop, idp, {**ada, "groups": ["others"]})
    assert await names() == []


async def test_a_persons_groups_are_exported_and_erased(gate: Gate) -> None:
    svc = gate.env.svc
    await directory.remember(svc, gate.key_id, ["g-design"], "sign_in")
    where = f"{GW}/{gate.id}/privacy"
    r: httpx.Response = await gate.env.client.post(
        f"{where}/export", json={"key_id": gate.key_id}, headers=OP
    )
    assert r.status_code == 200, r.text
    assert r.json()["people"][0]["directory"]["groups"] == ["g-design"]
    r = await gate.env.client.post(f"{where}/erase", json={"key_id": gate.key_id}, headers=OP)
    assert r.status_code == 200, r.text
    assert some(await svc.store.applications.key(gate.key_id)).directory is None
