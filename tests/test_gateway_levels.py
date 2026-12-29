"""``pii.model.level`` on a gateway: names and addresses hidden from the provider of a coding tool.

The same levels as an application's (``evokai.guard.extras``), over the whole request of a tool
that sends its history again every time, with the values put back in the answer.
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest

from evokai.gateway import levels, masking
from evokai.guard.config import resolve
from evokai.guard.detector import PiiDetector
from tests.conftest import Env
from tests.test_gateway import Gate, _gateway, message
from tests.test_gateway_masking import EMAIL, TOKEN, Echo, read_anthropic

LIGHT = {
    "modes": {"pii.model": "enforce", "input.secrets": "enforce"},
    "gateway": {"action": "mask"},
    "pii": {"model": {"level": "light"}},
}


def of(level: str = "light", **model: Any) -> Any:
    policy = {**LIGHT, "pii": {"model": {"level": level, **model}}}
    return resolve(policy)


def body(*texts: str) -> dict[str, Any]:
    roles = ("user", "assistant")
    return {
        "model": "claude-x",
        "messages": [{"role": roles[i % 2], "content": t} for i, t in enumerate(texts)],
    }


async def masked(data: dict[str, Any], policy: Any, *, own: tuple[str, ...] = ()) -> str:
    from evokai.gateway import checks

    plan = checks.mask_plan(policy, key=b"k" * 32, own=own)
    assert plan is not None
    out = await masking.mask("anthropic", data, plan, levels.open_(policy, own), PiiDetector(None))
    return json.dumps(data if out.body is None else json.loads(out.body), ensure_ascii=False)


async def test_a_name_is_hidden_everywhere_once_something_introduces_it() -> None:
    out = await masked(
        body("Gentile Olivia Marsh, abita in via Roma 12", "Ok.", "Scrivi a Olivia"), of()
    )
    assert "Olivia" not in out and "Marsh" not in out and "via Roma" not in out
    assert "[PERSON_NAME_" in out or "[NAME_" in out


async def test_code_is_not_taken_for_people() -> None:
    code = (
        "@dataclass\nclass Order:\n    host: str = '127.0.0.1'\n\n@router.get('/x')\n"
        "def cache(user): ...  # reads via generateContent for supported Gemini 2\n"
    )
    assert "@dataclass" in code and json.loads(await masked(body(code), of())) == body(code)


async def test_a_type_left_out_on_a_gateway_comes_back_when_the_policy_names_it() -> None:
    out = await masked(body("server at 10.1.2.3"), of(types=["device"]))
    assert "10.1.2.3" not in out


async def test_the_person_s_own_name_is_left_as_written() -> None:
    out = await masked(body("My name is Ada Lovelace"), of(), own=("Ada Lovelace",))
    assert "Ada Lovelace" in out


async def test_secrets_and_identifiers_are_still_hidden_at_a_level() -> None:
    key = "AKIAABCDEFGHIJKLMNOP"  # gitleaks:allow (a fake key of the tests)
    out = await masked(body(f"key {key} mail {EMAIL}, dear Olivia Marsh"), of())
    assert "AKIA" not in out and EMAIL not in out and "Olivia" not in out


async def test_the_same_history_masks_to_the_same_bytes() -> None:
    first = await masked(body("dear Olivia Marsh", "ok"), of())
    second = await masked(body("dear Olivia Marsh", "ok", "and now?"), of())
    assert TOKEN.findall(first) == TOKEN.findall(second)[: len(TOKEN.findall(first))]


async def test_a_text_read_before_is_not_read_again() -> None:
    text = "dear Olivia Marsh, " + "the quick brown fox jumps over it. " * 9_000
    t0 = time.perf_counter()
    await masked(body(text), of())
    first = time.perf_counter() - t0
    t0 = time.perf_counter()
    out = await masked(body(text), of())
    assert time.perf_counter() - t0 < first and "Olivia" not in out


def test_the_memory_of_read_texts_holds_no_text() -> None:
    memo = levels.Memo()
    memo.put("", "dear Olivia Marsh", [(5, 17, "person_name", True)], [])
    assert "Olivia" not in repr(vars(memo))


PROSE = (
    "From: Olivia Marsh <olivia@acme.example>\nTo: office@acme.example\nSubject: Renewal\n\n"
    "Hello,\nI am writing about contract no. 44/2026 (it ends on 31/03). Phone 333/1234567.\n",
    "Art. 3 (Term). This contract lasts 12 (twelve) months from 01/01/2027 and renews unless "
    "a notice is sent by registered mail at least 30 (thirty) days before (see art. 5/b).",
    "# Meeting, 12 March\n\n- **Olivia** will call the bank (before Friday)\n- Next: 19 March\n",
    "we met with Olivia yesterday",
)
CODE = (
    "     1\tdef f(a):\n     2\t    return a + 1\n",
    "a {\n  color: red;\n}\n",
    "2026-12-01T10:00:00Z INFO worker=3 job=mail status=ok took=12ms\n" * 3,
    "  'nav.home': 'Home page of the application',\n  'nav.people': 'People and their keys',\n",
    "--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n-import os\n+import sys\n",
)


def test_prose_and_code_are_told_apart() -> None:
    assert [levels.is_code(t) for t in PROSE] == [False] * len(PROSE)
    assert [levels.is_code(t) for t in CODE] == [True] * len(CODE)


class Fake:
    def __init__(self) -> None:
        self.read: list[str] = []

    def find(self, text: str) -> list[tuple[int, int, str]]:
        self.read.append(text)
        at = text.find("Olivia")
        return [(at, at + 6, "person_name")] if at >= 0 else []


async def test_strong_reads_prose_with_the_local_model_and_leaves_code_to_the_rules() -> None:
    from evokai.gateway import checks

    fake = Fake()
    detector = PiiDetector(None, loader=lambda: fake)
    data = body("we met with Olivia yesterday about the renewal of the contract")
    code = "def f(a, b):\n    return {a: [b(x) for x in a.items()]}\n" * 40
    data["messages"].append({"role": "user", "content": code})
    policy = of("strong")
    plan = checks.mask_plan(policy, key=b"k" * 32)
    assert plan is not None
    out = await masking.mask("anthropic", data, plan, levels.open_(policy, ()), detector)
    assert out.body is not None and b"Olivia" not in out.body
    assert all("return" not in t for t in fake.read)


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gateway(env, Echo())


async def test_a_text_the_model_could_not_read_is_held_when_the_policy_says_closed(
    gate: Gate,
) -> None:
    closed = {"level": "strong", "on_error": "closed"}
    await gate.policy({**LIGHT, "pii": {"model": closed}})
    r = await gate.send(message("we met with Olivia yesterday about the renewal"))
    assert r.status_code == 451 and "could not be checked" in r.text
    assert not gate.up.calls


async def test_the_door_hides_a_name_and_gives_it_back(gate: Gate) -> None:
    await gate.policy(LIGHT)
    r = await gate.send(message("dear Olivia Marsh"))
    assert r.status_code == 200, r.text
    sent = gate.up.bodies[-1].decode()
    assert "Olivia" not in sent and TOKEN.search(sent)
    said, tool = read_anthropic(r.content)
    assert "Olivia Marsh" in said and "Olivia Marsh" in tool
    (event,) = await gate.events()
    assert event.control == "pii.model" and event.details["types"] == {"person_name": 1}


async def test_a_level_in_monitor_counts_and_changes_nothing(gate: Gate) -> None:
    await gate.policy({**LIGHT, "modes": {"input.secrets": "enforce"}})
    key = "AKIAABCDEFGHIJKLMNOP"  # gitleaks:allow (a fake key of the tests)
    await gate.send(message(f"dear Olivia Marsh, the key is {key}"))
    sent = gate.up.bodies[-1].decode()
    assert "Olivia Marsh" in sent and "AKIA" not in sent


async def test_a_level_that_refuses_names_what_it_found(gate: Gate) -> None:
    await gate.policy({**LIGHT, "gateway": {"action": "refuse"}})
    r = await gate.send(message("dear Olivia Marsh"))
    assert r.status_code == 451 and "person_name" in r.text and "Olivia" not in r.text
