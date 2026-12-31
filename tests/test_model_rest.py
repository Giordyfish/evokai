"""Models and keys in trouble: what rests, for how long, and who tries them again."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic_ai.exceptions import ModelHTTPError

from evokai.core.shared import MemoryState
from evokai.llm import rest as rest_
from evokai.llm.rest import ModelRest
from tests.conftest import Env
from tests.test_console import CONSOLE, _login
from tests.test_gateway import Gate, Upstream, _gateway, message
from tests.test_model_rules import API_KEY, local, rules

A, B, OTHER = "ollama:a", "ollama:b", "openai:c"


class Clock:
    """The time the rests are counted with (the shared keys keep theirs, which is longer)."""

    def __init__(self) -> None:
        self.now = 1_000_000.0

    def time(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(rest_, "time", c)
    return c


def http(status: int, **headers: str) -> ModelHTTPError:
    said = {k.replace("_", "-"): v for k, v in headers.items()}
    return ModelHTTPError(status, "m", None, headers=said)


@pytest.fixture
def shared() -> MemoryState:
    return MemoryState()


async def test_only_one_call_tries_a_model_again_and_a_good_answer_ends_it(
    clock: Clock, shared: MemoryState
) -> None:
    one, two = ModelRest(shared), ModelRest(shared)  # two instances
    await one.failed(A, http(429, retry_after="20"))
    assert await two.choose([A, OTHER]) == OTHER
    clock.now += 19
    assert await two.resting([A]) == {A}
    clock.now += 2
    assert await one.choose([A, OTHER]) == A  # the trial
    assert await two.choose([A, OTHER]) == OTHER  # meanwhile nobody else goes there
    await one.answered(A)
    assert await two.choose([A, OTHER]) == A
    assert (await two.view())["items"] == []


async def test_a_trial_that_fails_rests_longer_each_time(clock: Clock, shared: MemoryState) -> None:
    rest = ModelRest(shared)
    await rest.failed(A, http(503))
    assert await rest.resting([A]) == set()  # once may be chance
    await rest.failed(A, http(503))
    waits = []
    for _ in range(4):
        (r,) = (await rest.view())["items"]
        waits.append(round(r["until"] - clock.now))
        clock.now = r["until"] + 0.1
        assert await rest.choose([A, OTHER]) == A
        await rest.failed(A, http(503))
    assert waits == [15, 30, 60, 60]


async def test_an_answer_to_a_call_that_began_before_does_not_end_the_rest(
    shared: MemoryState,
) -> None:
    rest = ModelRest(shared)
    await rest.failed(A, http(429))
    await rest.answered(A)
    assert await rest.resting([A]) == {A}


@pytest.mark.parametrize(("status", "why"), [(401, "key"), (402, "quota")])
async def test_a_refused_key_rests_every_model_behind_it(
    clock: Clock, shared: MemoryState, status: int, why: str
) -> None:
    rest = ModelRest(shared)
    await rest.failed(A, http(status))
    assert await rest.resting([A, B, OTHER]) == {A, B}
    assert await rest.choose([A, B, OTHER]) == OTHER
    (r,) = (await rest.view())["items"]
    assert (r["scope"], r["why"]) == ("connection", why)
    clock.now += 61
    assert await rest.choose([B, OTHER]) == B  # one model tries for all of them
    assert await rest.choose([A, OTHER]) == OTHER
    await rest.answered(B)
    assert await rest.resting([A, B]) == set()


async def test_several_models_down_are_a_provider_down_but_throttled_ones_are_not(
    shared: MemoryState,
) -> None:
    rest = ModelRest(shared, connection=lambda m: m.partition(":")[0])
    for name in ("azure:a", "azure:b"):
        await rest.failed(name, http(429))
    assert await rest.resting(["azure:c"]) == set()  # each model has its own rate
    for name in ("openai:a", "openai:b"):
        await rest.failed(name, http(500))
    assert await rest.resting(["openai:c"]) == {"openai:c"}


async def test_a_request_that_is_wrong_never_makes_anything_rest(
    clock: Clock, shared: MemoryState
) -> None:
    rest = ModelRest(shared)
    for _ in range(5):
        await rest.failed(A, http(400))
        await rest.failed(A, http(403))
    assert (await rest.view())["items"] == []
    # As a trial it says nothing of the model: the next call may try too.
    await rest.failed(A, http(429, retry_after="1"))
    clock.now += 2
    assert await rest.choose([A, OTHER]) == A
    await rest.failed(A, http(400))
    assert await rest.choose([A, OTHER]) == A


async def test_a_slow_model_rests_only_where_it_is_asked_for(shared: MemoryState) -> None:
    calm, strict = ModelRest(MemoryState()), ModelRest(shared, slow_seconds=5)
    for rest in (calm, strict):
        for ms in (9000, 9000, 1000, None, 9000):
            await rest.answered(A, ms)
    assert await calm.resting([A]) == set()
    assert await strict.resting([A]) == {A}
    assert (await strict.view())["items"][0]["why"] == "slow"


async def test_when_everything_rests_the_chain_keeps_its_order(shared: MemoryState) -> None:
    rest = ModelRest(shared)
    for name in (A, OTHER):
        await rest.failed(name, http(429))
    assert await rest.choose([A, OTHER]) == A
    assert await rest.choose([OTHER]) == OTHER


async def test_a_value_of_another_version_is_no_rest(shared: MemoryState) -> None:
    await shared.set(f"model:sick:{A}", '{"what": 1}', 60)
    assert await ModelRest(shared).choose([A, OTHER]) == A


async def test_it_is_told_for_alerts(
    clock: Clock, shared: MemoryState, caplog: pytest.LogCaptureFixture
) -> None:
    rest = ModelRest(shared)
    with caplog.at_level(logging.INFO, "evokai.models"):
        await rest.failed(A, http(429, retry_after="3"))
        await rest.failed(A, http(429, retry_after="3"))  # the same trouble: said once
        clock.now += 4
        await rest.answered(A)
    said = [(r.message, r.__dict__["model"], r.__dict__["why"]) for r in caplog.records]
    assert said == [("model_resting", A, "throttled"), ("model_back", A, "throttled")]
    assert [e["event"] for e in (await rest.view())["recent"]] == ["model_back", "model_resting"]


# In a turn, in the console and on a gateway


async def test_a_refused_key_goes_on_with_the_next_model(env: Env) -> None:
    from tests.test_instances import _text

    env.script.add("function:primary", http(401))
    env.script.add("function:backup", ["From the backup."])
    tok = await env.token()
    assert _text(await env.chat(tok["token"], text="Hello")) == "From the backup."
    await _login(env, env.admin_key)
    h = (await env.client.get("/agent/v1/console/health", headers=CONSOLE)).json()
    (r,) = h["models"]["rest"]["items"]
    assert (r["name"], r["why"], r["trial"]) == ("function:primary", "key", False)


async def test_a_rules_models_rest_too(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://models.internal:11434")
    env.svc.catalog.allow = ["ollama:*"]
    asked: list[str] = []

    async def answer(request: httpx.Request) -> httpx.Response:
        model = json.loads(await request.aread())["model"]
        asked.append(model)

        async def said() -> AsyncIterator[bytes]:
            await asyncio.sleep(0)
            yield b'{"content":[]}'

        headers = {"retry-after": "30", "content-type": "application/json"}
        return httpx.Response(429 if model == "busy" else 200, headers=headers, content=said())

    up = Upstream()
    monkeypatch.setattr(up, "handler", answer)
    gate: Gate = await _gateway(env, up)
    await rules(gate, {**local(), "to": ["ollama:busy", "ollama:free"]})
    for _ in range(2):
        assert (await gate.send(message("hi"), **API_KEY)).status_code == 200
    assert asked == ["busy", "free", "free"]
    # Alone, its answer is the tool's to read: never another model's.
    await rules(gate, {**local(), "to": ["ollama:busy"]})
    r = await gate.send(message("hi"), **API_KEY)
    assert (r.status_code, r.headers["retry-after"]) == (429, "30")
