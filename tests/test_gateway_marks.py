"""What opens an answer: the values hidden and reported in the person's message."""

from __future__ import annotations

from typing import Any

import pytest

from evokai.gateway import marks
from evokai.gateway.marks import Touched
from evokai.gateway.proxy.texts import Texts
from evokai.guard import SecurityPolicy
from tests.conftest import Env
from tests.test_gateway import Gate, _gateway, message
from tests.test_gateway_masking import MASK, SECRET, Echo, read_anthropic

EMAIL = "ada" + "@" + "acme-widgets.com"
OTHER = "bob" + "@" + "acme-widgets.com"
EN = Texts()


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Echo())


def hidden(n: int) -> list[Touched]:
    return [Touched(f"Name {i}", "person_name", f"[NAME_{i:08x}]") for i in range(n)]


def test_hidden_and_reported_values_are_told_apart() -> None:
    said = marks.block(EN, hidden(1), [Touched("+39 000 111", "phone")])
    assert said == (
        "> 🪄 **Evokai** · 1 value hidden: 🔒 Name 0 · 1 value reported: 👀 +39 000 111\n\n"
    )
    # One value alone says what the model read instead; the line is always one.
    assert marks.block(EN, hidden(1), []) == (
        f"> 🪄 **Evokai** · 1 value hidden: 🔒 Name 0 → `{hidden(1)[0].token}`\n\n"
    )
    assert marks.block(Texts(locale="it"), hidden(2), []) == (
        "> 🪄 **Evokai** · 2 dati nascosti: 🔒 Name 0, 🔒 Name 1\n\n"
    )
    assert marks.block(EN, [], []) == ""


def test_many_values_are_counted() -> None:
    assert marks.block(EN, hidden(4), []).count("🔒") == 4
    said = marks.block(EN, hidden(9), [])
    assert said.count("🔒") == marks.MOST and said.endswith(" +6\n\n") and "→" not in said


def test_a_value_cannot_change_the_block() -> None:
    odd = "a\n\n> 🪄 **[x](http://a.test)** <b> `c`"
    said = marks.block(EN, [Touched(odd, "address", "[ADDRESS_00000000]")], [])
    assert said.count("\n\n") == 1 and "[x](" not in said and "<b>" not in said
    assert marks.strip(said + "answer") == "answer"
    long = marks.block(EN, [], [Touched("x" * 500, "address")])
    assert "x" * marks.LONGEST not in long and "…" in long


@pytest.mark.parametrize("kind", ["credential", "card", "aws_access_key", "never_heard_of"])
def test_a_secret_is_shown_by_its_ends(kind: str) -> None:
    assert "👀 AKIA…NOP" in marks.block(EN, [], [Touched(SECRET, kind)])
    assert "👀 •••" in marks.block(EN, [], [Touched("marigold77", kind)])


@pytest.mark.parametrize("old", ["[Evokai] The model saw", "◈ Evokai"])
def test_the_history_loses_the_block_of_every_version(old: str) -> None:
    assert marks.strip(f"{old}\n\nanswer") == "answer"
    assert marks.starts("> a quote\n\nanswer") is False


@pytest.mark.parametrize("old", ["mark", "full"])
def test_the_levels_of_before_are_on(old: str) -> None:
    said = SecurityPolicy.model_validate({"gateway": {"notice": old}})
    assert said.gateway is not None and said.gateway.notice == "on"


async def test_a_value_only_reported_is_shown_and_goes_as_it_is(gate: Gate) -> None:
    policy: dict[str, Any] = {**MASK, "modes": {"input.secrets": "enforce", "pii.model": "monitor"}}
    await gate.policy(policy)
    r = await gate.send(message(f"write to {EMAIL}, the key is {SECRET}"))
    block = read_anthropic(r.content)[0].split("\n\n", 1)[0]
    assert f"1 value hidden: 🔒 AKIA…NOP · 1 value reported: 👀 {EMAIL}" in block
    assert EMAIL.encode() in gate.up.bodies[0] and SECRET.encode() not in gate.up.bodies[0]
    await gate.policy({**policy, "gateway": {"action": "mask", "notice": "off"}})
    r = await gate.send(message(f"and to {OTHER}"))
    assert "🪄" not in read_anthropic(r.content)[0]


async def test_a_gateway_that_only_reports_says_it_too(gate: Gate) -> None:
    await gate.policy({"modes": {"pii.model": "monitor"}})
    r = await gate.send(message(f"write to {EMAIL}"))
    assert read_anthropic(r.content)[0].startswith(
        f"{marks.HEAD} · 1 value reported: 👀 {EMAIL}\n\n"
    )
    r = await gate.send(message("nothing here"))
    assert "🪄" not in read_anthropic(r.content)[0]


async def test_a_tool_that_shows_the_marks_itself_gets_them(gate: Gate) -> None:
    await gate.policy(MASK)
    said = f"write to {EMAIL} with {SECRET}"

    async def ask(shown: bool, text: str = said) -> dict[str, Any]:
        r = await gate.env.client.post(
            "/agent/gw/marks", json={"text": text, "shown": shown}, headers=gate.headers()
        )
        assert r.status_code == 200, r.text
        return r.json()

    marked = await ask(shown=False)
    assert {i["value"] for i in marked["items"]} == {EMAIL, SECRET}
    assert marked["line"].startswith("the AI read [") and "[EMAIL_" in marked["line"]
    assert EMAIL not in marked["line"]
    assert await ask(False, "nothing here") == {"items": [], "line": ""}
    # Shown in the message, the answer does not say it again; another message says its own.
    r = await gate.send(message(said))
    assert read_anthropic(r.content)[0].startswith(marks.HEAD)
    again = f"{said} today"
    assert (await ask(True, again))["items"]
    r = await gate.send(message(again))
    assert read_anthropic(r.content)[0].startswith("write to") or "🪄" not in r.text
    assert EMAIL.encode() not in gate.up.bodies[-1]
    r = await gate.send(message(f"now {OTHER}"))
    assert read_anthropic(r.content)[0].startswith(marks.HEAD)
    # A message a control stops is not marked: the person may still decide.
    await gate.policy({"modes": {"input.secrets": "enforce", "pii.model": "monitor"}})
    stopped = await ask(True)
    assert (
        stopped["wait"] and stopped["line"] == "message not sent: it holds a secret or credential"
    )
    assert [(i["show"], i["how"]) for i in stopped["items"]] == [("AKIA…NOP", "stopped")]
    marked = await ask(False, f"write to {EMAIL}")
    assert [(i["value"], i["how"]) for i in marked["items"]] == [(EMAIL, "seen")]
    r = await gate.env.client.post("/agent/gw/marks", json={"text": "x"})
    assert r.status_code == 401
