"""Suggestions after an answer (``evokai.sessions.follow_ups``)."""

import json
from typing import Any

import pytest
import sqlalchemy as sa

from evokai.db import models as m
from evokai.sessions.follow_ups import parse
from tests.conftest import ORIGIN, Env

URL = "/agent/v1/session/follow-ups"


def _items(*texts: str, tool: str = "none") -> str:
    return json.dumps([{"text": t, "tool": tool} for t in texts])


@pytest.mark.parametrize(
    ("wrote", "shown"),
    [
        (_items("And in October?", "Who are the top five?"), 2),
        ("Here they are:\n```json\n" + _items("And in October?") + "\n```", 1),
        (_items("a b c", "b c d", "c d e", "d e f"), 3),
        (_items("Send the order", tool="orders_send"), 0),
        (_items("How was  SEPTEMBER"), 0),
        (_items("x" * 91), 0),
        (_items("Open https://evil.example/a"), 0),
        (_items("<b>Look</b> at this"), 0),
        (_items("Write to ada" + chr(64) + "example.org"), 0),
        ('[{"text": 3, "tool": "none"}, "And then?"]', 0),
        ('{"text": "And then?"}', 0),
        ("[not json]", 0),
        ("", 0),
    ],
)
def test_only_what_may_be_shown_is_kept(wrote: str, shown: int) -> None:
    assert len(parse(wrote, {"orders_month"}, ["How was September?"])) == shown


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


async def _enable(env: Env, **more: Any) -> dict[str, Any]:
    r = await env.client.get("/agent/v1/admin/agents", headers=_adm(env))
    helper = next(a for a in r.json()["items"] if a["name"] == "helper")
    helper.pop("version", None)
    helper["follow_ups"] = {"enabled": True, **more}
    r = await env.client.put("/agent/v1/admin/agents/helper", json=helper, headers=_adm(env))
    assert r.status_code == 200, r.text
    return await env.token()


async def _ask(env: Env, token: str, turn_id: str, **more: Any) -> list[str]:
    head = {"Authorization": f"Bearer {token}", "Origin": ORIGIN}
    r = await env.client.post(URL, json={"turnId": turn_id, **more}, headers=head)
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def _usage(env: Env) -> int:
    async with env.svc.db.session() as s:
        return (await s.execute(sa.select(sa.func.count()).select_from(m.UsageRecord))).scalar_one()


async def test_they_come_after_the_answer_once_and_stay_with_it(env: Env) -> None:
    token = (await _enable(env))["token"]
    env.script.add("function:primary", ["September went well."])
    ev = await env.chat(token, text="How was September?")
    done = ev[-1]
    assert done["type"] == "done" and done["followUps"] is True
    assert len(env.script.seen) == 1  # the answer did not wait for them
    before = await _usage(env)
    env.script.add("function:primary", [_items("And October?", "Delete it all", tool="none")])
    assert await _ask(env, token, done["turnId"]) == ["And October?", "Delete it all"]
    assert await _usage(env) == before + 1
    # Asked again (a reload, a second window): the same, without another call.
    assert await _ask(env, token, done["turnId"]) == ["And October?", "Delete it all"]
    assert len(env.script.seen) == 2
    r = await env.client.get(
        "/agent/v1/session/conversation",
        headers={"Authorization": f"Bearer {token}", "Origin": ORIGIN},
    )
    last = r.json()["messages"][-1]
    assert {"type": "follow_ups", "items": ["And October?", "Delete it all"]} in last["events"]
    # The next message goes on without them in its history.
    env.script.add("function:primary", ["Better."])
    await env.chat(token, text="And October?")
    assert "Delete it all" not in str(env.script.seen[-1][1])


async def test_the_model_reads_the_tools_and_no_personal_data(env: Env) -> None:
    token = (await _enable(env))["token"]
    address = "ada" + chr(64) + "example.org"
    env.script.add("function:primary", ["Written down."])
    ev = await env.chat(token, text=f"The customer is {address}")
    env.script.add("function:primary", ["[]"])
    assert await _ask(env, token, ev[-1]["turnId"]) == []
    prompt = str(env.script.seen[-1][1])
    assert address not in prompt and "Written down." in prompt
    assert "s tools:" in prompt and "- orders_month" in prompt and "ui_chart" not in prompt


async def test_off_by_default_and_for_another_s_answer(env: Env) -> None:
    token = (await env.token())["token"]
    env.script.add("function:primary", ["Hello."])
    ev = await env.chat(token, text="Hello")
    assert "followUps" not in ev[-1]
    assert await _ask(env, token, ev[-1]["turnId"]) == []
    mine = (await _enable(env))["token"]
    env.script.add("function:primary", ["Hello."])
    ev = await env.chat(mine, text="Hello")
    other = (await env.token(subject="u2"))["token"]
    env.script.add("function:primary", ["Hello to you."])
    await env.chat(other, text="Hello")
    calls = len(env.script.seen)
    assert await _ask(env, other, ev[-1]["turnId"]) == []
    assert len(env.script.seen) == calls
    r = await env.client.post(URL, json={"turnId": "x"}, headers={"Origin": ORIGIN})
    assert r.status_code == 401


async def test_none_when_the_conversation_went_on_or_a_cap_is_reached(env: Env) -> None:
    token = (await _enable(env))["token"]
    env.script.add("function:primary", ["One."], ["Two."])
    first = (await env.chat(token, text="One"))[-1]["turnId"]
    second = (await env.chat(token, text="Two"))[-1]["turnId"]
    calls = len(env.script.seen)
    assert await _ask(env, token, first) == []
    r = await env.client.patch(
        "/agent/v1/admin/application", json={"monthly_cap_usd": 0}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    assert await _ask(env, token, second) == []
    assert len(env.script.seen) == calls


async def test_a_model_that_fails_leaves_the_answer_as_it_is(env: Env) -> None:
    token = (await _enable(env))["token"]
    env.script.add("function:primary", ["One."])
    ev = await env.chat(token, text="One")
    env.script.add("function:primary", RuntimeError("down"))
    assert await _ask(env, token, ev[-1]["turnId"]) == []


async def test_a_model_the_application_may_not_use_is_refused(env: Env) -> None:
    r = await env.client.get("/agent/v1/admin/agents", headers=_adm(env))
    helper = next(a for a in r.json()["items"] if a["name"] == "helper")
    helper.pop("version", None)
    helper["follow_ups"] = {"enabled": True, "model": "nobody:nothing"}
    r = await env.client.put("/agent/v1/admin/agents/helper", json=helper, headers=_adm(env))
    assert (r.status_code, r.json()["error"]) == (400, "model")
