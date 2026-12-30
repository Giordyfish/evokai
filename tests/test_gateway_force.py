"""A person decides on a message that a control would stop."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from evokai.gateway import desktops, force, marks
from evokai.gateway.force import Question, Reply
from tests.conftest import Env
from tests.test_gateway import DOOR, GW, OP, Gate, _gateway, message
from tests.test_gateway_masking import MASK, SECRET, Echo, read_anthropic

EMAIL = "ada" + "@" + "acme-widgets.com"
OTHER = "bob" + "@" + "acme-widgets.com"
REFUSE = {"modes": {"input.secrets": "enforce", "pii.model": "enforce"}}


class Person:
    """Answers the questions, and remembers them."""

    def __init__(self, *replies: Reply) -> None:
        self.replies = list(replies)
        self.asked: list[Question] = []

    async def __call__(self, question: Question) -> Reply:
        self.asked.append(question)
        await asyncio.sleep(0)
        return self.replies.pop(0) if self.replies else Reply("stop")


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Echo())


async def people_decide(gate: Gate, *controls: str) -> None:
    r = await gate.env.client.patch(
        f"{GW}/{gate.id}", json={"people_decide": list(controls)}, headers=OP
    )
    assert r.status_code == 200, r.text
    assert r.json()["peopleDecide"] == list(controls)


def person(gate: Gate, *replies: Reply) -> Person:
    who = Person(*replies)
    gate.env.svc.gateway.asker = who
    return who


async def events(gate: Gate) -> list[tuple[str, str, str, str]]:
    svc = gate.env.svc
    await svc.gateway.idle()
    rows = await svc.store.security_events.query(gate.id, limit=100)
    return sorted((e.control, e.rule, e.action, e.mode) for e in rows)


def test_who_may_decide() -> None:
    assert force.allowed({}) == ()
    assert force.allowed({"personal": True}) == force.CONTROLS
    assert force.allowed({"personal": True, force.SETTING: []}) == ()
    assert force.allowed({force.SETTING: ["scope", "nope"]}) == ("scope",)
    assert force.allowed({force.SETTING: ["scope"]}, {"scope": "enforce"}) == ()
    assert force.allowed({force.SETTING: ["scope"]}, {"scope": "monitor"}) == ("scope",)


async def test_nobody_is_asked_unless_the_group_says_so(gate: Gate) -> None:
    await gate.policy(REFUSE)
    who = person(gate, Reply("send"))
    assert (await gate.send(message(f"the key is {SECRET}"))).status_code == 451
    await people_decide(gate, "pii.model")
    assert (await gate.send(message(f"the key is {SECRET}"))).status_code == 451
    assert not who.asked and not gate.up.bodies


async def test_sent_as_it_is_once(gate: Gate, monkeypatch: pytest.MonkeyPatch) -> None:
    await gate.policy(REFUSE)
    await people_decide(gate, "input.secrets")
    who = person(gate, Reply("send"))
    r = await gate.send(message(f"the key is {SECRET}"))
    assert SECRET.encode() in gate.up.bodies[0]
    said = read_anthropic(r.content)[0]
    assert "1 value sent as it is, by your choice" in said and "⚠️ AKIA…NOP" in said
    [q] = who.asked
    assert (q.control, [i.value for i in q.items]) == ("input.secrets", [SECRET])
    assert q.can_hide and q.lasting and SECRET not in "".join(q.names)
    # The tool's other requests about the same message do not ask again.
    await gate.send(message(f"a title for: the key is {SECRET}"))
    assert len(who.asked) == 1 and len(gate.up.bodies) == 2
    assert await events(gate) == [("input.secrets", force.RULE, "logged", "enforce")] * 2
    # Minutes later it is a new question.
    later = force.time.time() + force.ONCE_SECONDS + 1
    monkeypatch.setattr(force.time, "time", lambda: later)
    assert (await gate.send(message(f"again {SECRET}"))).status_code == 451
    assert len(who.asked) == 2


async def test_not_asked_again_about_a_value(gate: Gate, monkeypatch: pytest.MonkeyPatch) -> None:
    await gate.policy(REFUSE)
    await people_decide(gate, "pii.model")
    who = person(gate, Reply("send", always=True))
    r = await gate.send(message(f"write to {EMAIL}"))
    assert "🪄" not in read_anthropic(r.content)[0]
    later = force.time.time() + 90 * 86_400
    monkeypatch.setattr(force.time, "time", lambda: later)
    assert (await gate.send(message(f"and {EMAIL} again"))).status_code == 200
    assert len(who.asked) == 1
    # Another value is another question.
    assert (await gate.send(message(f"write to {EMAIL} and {OTHER}"))).status_code == 451
    assert [i.value for i in who.asked[1].items] == [OTHER]
    svc = gate.env.svc
    stored = await svc.store.console_settings.get(f"gateway.choices:{gate.key_id}")
    assert stored and EMAIL not in json.dumps(stored)


async def test_hidden_and_sent_stays_hidden_in_the_conversation(gate: Gate) -> None:
    await gate.policy(REFUSE)
    await people_decide(gate, "input.secrets")
    who = person(gate, Reply("hide"))
    first = f"the key is {SECRET}"
    r = await gate.send(message(first))
    said = read_anthropic(r.content)[0]
    assert SECRET.encode() not in gate.up.bodies[0] and b"[AWS_ACCESS_KEY_" in gate.up.bodies[0]
    assert "1 value hidden" in said and SECRET in said  # the answer has it back
    body = message("thanks")
    body["messages"] = [
        {"role": "user", "content": first},
        {"role": "assistant", "content": said},
        *body["messages"],
    ]
    assert (await gate.send(body)).status_code == 200
    assert SECRET.encode() not in gate.up.bodies[1] and len(who.asked) == 1
    assert ("input.secrets", force.HIDDEN_RULE, "tokenized", "enforce") in await events(gate)


async def test_each_control_is_its_own_question(gate: Gate) -> None:
    await gate.policy({
        "modes": {"input.secrets": "enforce", "scope": "enforce", "input.size": "enforce"},
        "scope": {"deny": ["project falcon"]},
        "input": {"max_chars": 20},
    })
    await people_decide(gate, "input.secrets", "input.size", "scope")
    who = person(gate, Reply("send"), Reply("send"), Reply("send"))
    r = await gate.send(message(f"project falcon, the key is {SECRET}"))
    assert r.status_code == 200, r.text
    assert [q.control for q in who.asked] == ["input.size", "input.secrets", "scope"]
    assert who.asked[2].detail == "project falcon" and not who.asked[2].lasting
    assert {e[1] for e in await events(gate)} == {force.RULE}


async def test_stopped_stays_stopped(gate: Gate) -> None:
    await gate.policy(REFUSE)
    await people_decide(gate, *force.CONTROLS)
    person(gate, Reply("stop"))
    assert (await gate.send(message(f"the key is {SECRET}"))).status_code == 451
    assert not gate.up.bodies
    assert await events(gate) == [("input.secrets", "aws_access_key", "blocked", "enforce")]


async def test_a_value_let_through_is_not_hidden_any_more(gate: Gate) -> None:
    await gate.policy({**REFUSE, **MASK})
    svc = gate.env.svc
    r = await gate.send(message(f"write to {EMAIL}"))
    token = "[" + read_anthropic(r.content)[0].split("`")[1] + "]"
    assert token.encode() in gate.up.bodies[0]
    await svc.gateway.choices.add(gate.key_id, [token], "send", always=True)
    await gate.send(message(f"write to {EMAIL} and {OTHER}"))
    assert EMAIL.encode() in gate.up.bodies[1] and OTHER.encode() not in gate.up.bodies[1]
    assert await svc.gateway.choices.remove(gate.key_id, token)
    await gate.send(message(f"once more to {EMAIL}"))
    assert EMAIL.encode() not in gate.up.bodies[2]


async def test_a_token_count_never_asks(gate: Gate) -> None:
    await gate.policy(REFUSE)
    await people_decide(gate, "input.secrets")
    who = person(gate, Reply("send"))
    r = await gate.env.client.post(
        f"{DOOR}/count_tokens", json=message(f"the key is {SECRET}"), headers=gate.headers()
    )
    assert r.status_code == 451 and not who.asked


async def test_older_computers_read_the_rules(gate: Gate) -> None:
    await gate.policy({**REFUSE, "gateway": {"notice": "on"}})
    await people_decide(gate, "scope")
    svc = gate.env.svc
    gw = await svc.store.applications.one(gate.id, "gateway")
    assert gw is not None
    who: Any = SimpleNamespace(label="Ada", rules=None)
    said = desktops.rules_for(svc, gw, who)
    assert said["gateway"]["security"]["gateway"]["notice"] == "mark"
    assert said["settings"][force.SETTING] == ["scope"] and force.SETTING not in said["desktop"]


def test_a_value_is_known_by_its_ends() -> None:
    assert marks.ends(SECRET) == "AKIA…NOP" and marks.ends("marigold77") == "•••"
