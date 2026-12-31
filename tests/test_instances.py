"""Two instances of the service on one database, sharing a Redis.

The Redis is a fake one in memory, or a real one with ``EVOKAI_TEST_REDIS_URL``.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import sys
import time
import uuid
from asyncio.subprocess import DEVNULL, PIPE
from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic_ai.exceptions import ModelHTTPError

from evokai.core import state as state_dir
from evokai.core.bus import Bus
from evokai.core.config import Settings
from evokai.core.security import Keyring
from evokai.llm.catalog import ModelCatalog
from evokai.main import create_app
from evokai.services import Services, build_services
from evokai.sessions import cancel, follow
from tests.conftest import Env, Script, SharedRedis, Tool, _drop_schema, make_env, parse_sse, types
from tests.test_client_tools import _grant

CHAT = "/agent/v1/session/chat"
EVENTS = "/agent/v1/session/events"
CONVERSATION = "/agent/v1/session/conversation"


class Two:
    """Instance ``a`` (the usual environment) and instance ``b``, on the same database."""

    def __init__(self, a: Env, b: Services, client: httpx.AsyncClient, script: Script) -> None:
        self.a, self.b_svc, self.b, self.b_script = a, b, client, script
        self.redis: SharedRedis


@contextlib.asynccontextmanager
async def _two(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[Two]:
    redis = SharedRedis()
    monkeypatch.setattr("evokai.services.build_shared", lambda *_a: redis.connect())
    async with make_env(tmp_path) as a:
        settings = a.svc.settings.model_copy(
            update={
                "signing_key": a.svc.keyring.signing_key,
                "database_url": a.svc.settings.database_url,
            }
        )
        script = Script()
        http = httpx.AsyncClient(transport=httpx.MockTransport(a.mcp.handler))
        catalog = ModelCatalog(settings.model_allow, settings.aws_region, factory=script.model)
        b = build_services(settings, http=http, catalog=catalog)
        b.keyring.fernet = a.svc.keyring.fernet  # one deployment, one set of keys
        app = create_app(settings, b)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://evokai")
        for svc in (a.svc, b):
            svc.bus.start()
            await asyncio.wait_for(svc.bus.ready.wait(), 5)
        two = Two(a, b, client, script)
        two.redis = redis
        try:
            yield two
        finally:
            await client.aclose()
            await b.close()


@pytest.fixture
async def two(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[Two]:
    async with _two(tmp_path, monkeypatch) as t:
        yield t


def _h(tok: dict[str, Any], accept: str = "text/event-stream") -> dict[str, str]:
    return {
        "Authorization": f"Bearer {tok['token']}",
        "Origin": "http://app.test",
        "Accept": accept,
    }


async def _until(check: Callable[[], Awaitable[Any] | Any], seconds: float = 5) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = check()
        if asyncio.iscoroutine(got):
            got = await got
        if got:
            return got
        await asyncio.sleep(0.02)
    raise AssertionError("it did not happen in time")


def _text(events: list[dict[str, Any]]) -> str:
    return "".join(e["delta"] for e in events if e["type"] == "text")


async def _start(two: Two, tok: dict[str, Any], **body: Any) -> asyncio.Task[list[dict[str, Any]]]:
    """A turn on instance A that waits inside its model."""
    two.a.script.gate = asyncio.Event()
    task = asyncio.create_task(two.a.chat(tok["token"], text="Hello", **body))
    waiting = asyncio.create_task(two.a.script.waiting.wait())
    # The turn can only end first by going wrong: its answer then says why. The time is that of a
    # busy CI machine, not what a turn takes.
    await asyncio.wait({waiting, task}, timeout=30, return_when=asyncio.FIRST_COMPLETED)
    if not waiting.done():
        waiting.cancel()
        if task.done():
            raise AssertionError(f"the turn ended before its model was called: {task.result()}")
        where = io.StringIO()
        for running in asyncio.all_tasks():
            running.print_stack(file=where)
        raise AssertionError(f"the turn did not reach its model in 30 s:\n{where.getvalue()}")
    return task


# Messages between the instances


async def test_the_bus_reaches_the_other_instances_and_brings_answers_back() -> None:
    redis, ring = SharedRedis(), Keyring(Settings(database_url="sqlite+aiosqlite://"))
    buses = [Bus(redis.connect(), ring) for _ in range(3)]
    got: list[tuple[int, Any]] = []

    def record(i: int) -> Callable[[dict[str, Any]], Awaitable[Any]]:
        async def handler(body: dict[str, Any]) -> Any:  # ruff: ignore[unused-async]
            got.append((i, body["n"]))
            return body["n"] * 2

        return handler

    for i, b in enumerate(buses):
        b.on("double", record(i))
        b.start()
        await asyncio.wait_for(b.ready.wait(), 5)
    try:
        assert await buses[0].ask(buses[2].id, "double", {"n": 21}) == 42
        assert got == [(2, 21)]
        buses[0].tell("double", n=1)
        await _until(lambda: len(got) == 3)
        assert sorted(got[1:]) == [(1, 1), (2, 1)]  # never to itself
        assert await buses[0].instances() == 3
        # An instance that is gone answers nothing, at once.
        t0 = time.monotonic()
        assert await buses[0].ask("gone", "double", {"n": 1}, 5) is None
        assert time.monotonic() - t0 < 1
    finally:
        for b in buses:
            await b.close()
            await b.shared.close()


async def test_a_message_not_written_with_the_deployments_key_is_refused() -> None:
    redis, ring = SharedRedis(), Keyring(Settings(database_url="sqlite+aiosqlite://"))
    bus = Bus(redis.connect(), ring)
    got: list[Any] = []

    async def handler(body: dict[str, Any]) -> None:  # ruff: ignore[unused-async]
        got.append(body)

    bus.on("x", handler)
    bus.start()
    await asyncio.wait_for(bus.ready.wait(), 5)
    forger = redis.connect()
    message = {"topic": "x", "body": {"n": 1}, "from": "me", "at": time.time()}
    try:
        await forger.publish("bus:all", json.dumps(message))
        await forger.publish("bus:all", ring.encrypt(json.dumps({**message, "at": 0})))  # replayed
        await forger.publish("bus:all", ring.encrypt(json.dumps(message)))
        await _until(lambda: got)
        assert got == [{"n": 1}]
    finally:
        await bus.close()
        await bus.shared.close()
        await forger.close()


# A turn that runs on another instance


async def test_a_stop_reaches_the_instance_that_runs_the_turn(two: Two) -> None:
    tok = await two.a.token()
    two.a.script.add("function:primary", ["Well, ", "WAIT", "never said"])
    chat = await _start(two, tok)
    conv = (await two.b.get(CONVERSATION, headers=_h(tok))).json()
    turn = conv["runningTurnId"]
    assert turn
    # Another person cannot stop it.
    other = await two.a.token("u2")
    r = await two.b.post(f"/agent/v1/session/turns/{turn}/cancel", headers=_h(other))
    assert r.json()["cancelled"] is False
    r = await two.b.post(f"/agent/v1/session/turns/{turn}/cancel", headers=_h(tok))
    assert r.json()["cancelled"] is True
    assert (await asyncio.wait_for(chat, 5))[-1]["reason"] == "cancelled"
    conv = (await two.b.get(CONVERSATION, headers=_h(tok))).json()
    assert conv["runningTurnId"] is None


async def test_a_question_on_another_instance_supersedes_the_running_turn(two: Two) -> None:
    tok = await two.a.token()
    two.a.script.add("function:primary", ["Well, ", "WAIT", "never said"])
    two.b_script.add("function:primary", ["Second."])
    chat = await _start(two, tok)
    r = await two.b.post(CHAT, json={"text": "Another"}, headers=_h(tok))
    second = parse_sse(r.text)
    assert (_text(second), second[-1]["reason"]) == ("Second.", "end_turn")
    first = await asyncio.wait_for(chat, 5)
    assert first[-1]["reason"] == "superseded"
    # One numbering, whoever wrote.
    assert second[0]["seq"] > first[-1]["seq"]


@pytest.mark.parametrize("accept", ["application/json", "text/event-stream"])
async def test_a_conversation_goes_back_and_forth_between_instances(two: Two, accept: str) -> None:
    tok = await two.a.token()
    for i, (client, script) in enumerate([(two.a.client, two.a.script), (two.b, two.b_script)] * 3):
        script.add("function:primary", [f"Answer {i}."])
        r = await client.post(CHAT, json={"text": f"Question {i}"}, headers=_h(tok, accept))
        assert r.status_code == 200, r.text
        # A reader opens the channel too.
        r = await client.get(EVENTS, headers=_h(tok, "application/json"))
        seqs = [e["seq"] for e in r.json()["events"]]
        assert seqs == list(range(1, len(seqs) + 1))
    conv = (await two.b.get(CONVERSATION, headers=_h(tok))).json()
    assert len(conv["messages"]) == 12


async def test_events_whose_numbers_were_just_taken_go_after_them(two: Two) -> None:
    tok = await two.a.token()
    two.a.script.add("function:primary", ["One."])
    await two.a.chat(tok["token"], text="Hello")
    sid = tok["conversationId"]
    first = await two.a.svc.hub.get(sid)
    second = await two.b_svc.hub.get(sid)
    before = first.seq
    for channel in (first, second):
        channel.publish({"type": "text", "delta": "x"}, "t9")
        channel.publish({"type": "text", "delta": "y"}, "t9")
        await channel.flush()
    stored = await two.a.svc.store.events.after(sid, before)
    assert [e["seq"] for e in stored] == [before + n for n in (1, 2, 3, 4)]
    assert [e["delta"] for e in stored] == ["x", "y", "x", "y"]


async def test_an_erasure_stops_the_turn_of_another_instance(two: Two) -> None:
    tok = await two.a.token()
    two.a.script.add("function:primary", ["Well, ", "WAIT", "never said"])
    chat = await _start(two, tok, resumable=True)
    r = await two.b.post(
        "/agent/v1/privacy/erase",
        json={"subject": "u1"},
        headers={"Authorization": f"Bearer {two.a.admin_key}"},
    )
    assert r.status_code == 200, r.text
    assert (await asyncio.wait_for(chat, 5))[-1]["reason"] == "erased"
    assert await two.redis.keys("turn:") == []


async def test_a_turn_left_by_a_dead_instance_does_not_block_the_next(two: Two) -> None:
    tok = await two.a.token()
    entry = json.dumps({"i": "dead", "t": "t0"})
    await two.b_svc.shared.set(f"turn:{tok['conversationId']}", entry, 45)
    two.a.script.add("function:primary", ["Here."])
    t0 = time.monotonic()
    ev = await two.a.chat(tok["token"], text="Hello")
    assert _text(ev) == "Here."
    assert time.monotonic() - t0 < 3


async def test_a_client_tools_result_reaches_the_instance_that_waits_for_it(two: Two) -> None:
    light = {
        "name": "kiosk_light",
        "description": "Turn the light on or off",
        "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}},
        "wait": True,
    }
    await _grant(two.a, ("client", "session", True))
    tok = await two.a.token(clientTools=[light])
    call = Tool("client_kiosk_light", {"on": True}, "c1")
    two.a.script.add("function:primary", [call], ["It is on."])
    chat = asyncio.create_task(two.a.chat(tok["token"], text="Light, please"))
    await _until(two.a.svc.engine.client_calls.waiting)
    url, body = "/agent/v1/session/tool-results", {"callId": "c1", "result": {"lit": 1}}
    other = await two.a.token("u2")
    assert (await two.b.post(url, json=body, headers=_h(other))).status_code == 404
    r = await two.b.post(url, json=body, headers=_h(tok))
    assert r.status_code == 200, r.text
    assert _text(await asyncio.wait_for(chat, 5)) == "It is on."
    assert (await two.b.post(url, json=body, headers=_h(tok))).status_code == 404  # one use


# Answers that survive their connection


@pytest.mark.parametrize("instance", ["same", "other"])
async def test_a_reload_after_a_step_shows_each_piece_once(two: Two, instance: str) -> None:
    tok = await two.a.token()
    two.a.script.add("function:primary", ["Before."])
    await two.a.chat(tok["token"], text="First")
    two.a.script.add(
        "function:primary",
        ["I look. ", Tool("orders_month", {"period": "2026-10"})],
        ["There are ", "WAIT", "24."],
    )
    chat = await _start(two, tok, resumable=True)
    client = two.a.client if instance == "same" else two.b
    await asyncio.sleep(0.3)
    conv = (await client.get(CONVERSATION, headers=_h(tok))).json()
    assert [m["text"] for m in conv["messages"]] == ["First", "Before.", "Hello"]
    r = client.get(EVENTS, params={"after": conv["lastSeq"]}, headers=_h(tok))
    reading = asyncio.create_task(r)
    await asyncio.sleep(0.1)
    assert two.a.script.gate is not None
    two.a.script.gate.set()
    await asyncio.wait_for(chat, 5)
    events = parse_sse((await asyncio.wait_for(reading, 5)).text)
    assert _text(events) == "I look. There are 24."
    assert {e["turnId"] for e in events} == {conv["runningTurnId"]}


async def test_an_answer_is_followed_from_another_instance_while_it_is_written(two: Two) -> None:
    tok = await two.a.token()
    two.a.script.add(
        "function:primary", [Tool("orders_month", {"period": "2026-10"})], ["WAIT", "Done."]
    )
    chat = await _start(two, tok, resumable=True)
    conv = (await two.b.get(CONVERSATION, headers=_h(tok))).json()
    assert conv["runningTurnId"]
    assert conv["lastSeq"] == 0  # the page builds the answer from its first event
    reading = asyncio.create_task(
        two.b.get(EVENTS, params={"after": conv["lastSeq"]}, headers=_h(tok))
    )
    await asyncio.sleep(0.4)
    # What is written down meanwhile cannot be read without the deployment's key.
    raw = two.redis.connect()
    logs = await two.redis.keys("turn:log:")
    assert len(logs) == 1
    assert "conversation" not in str(await raw.client.xrange(logs[0]))
    assert two.a.script.gate is not None
    two.a.script.gate.set()
    own = await asyncio.wait_for(chat, 5)
    followed = parse_sse((await asyncio.wait_for(reading, 5)).text)
    assert [e["seq"] for e in followed] == [e["seq"] for e in own]
    assert types(followed) == types(own)
    assert _text(followed) == "Done."
    await _until(lambda: two.a.svc.turns.running(tok["conversationId"]) is None)
    left = await two.redis.keys("turn:")
    assert [k for k in left if "turn:read:" not in k] == []
    await raw.close()


class _Page:
    """A browser page reading a stream, that can go away (``httpx``'s ASGI transport cannot)."""

    def __init__(self, svc_client: httpx.AsyncClient, path: str, tok: dict[str, Any], body: Any):
        self.app = cast("Any", svc_client._transport).app
        self.headers = [
            (k.lower().encode(), v.encode())
            for k, v in {**_h(tok), "Content-Type": "application/json", "Host": "evokai"}.items()
        ]
        self.scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": self.headers,
            "client": ("127.0.0.1", 1),
            "server": ("evokai", 80),
        }
        self.body, self.gone, self.sent, self.got = (
            json.dumps(body).encode(),
            asyncio.Event(),
            0,
            "",
        )

    async def _receive(self) -> dict[str, Any]:
        if not self.sent:
            self.sent = True
            return {"type": "http.request", "body": self.body, "more_body": False}
        await self.gone.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: Any) -> None:
        self.got += message.get("body", b"").decode()

    async def run(self) -> None:
        await self.app(self.scope, self._receive, self._send)


async def _leave(env: Env, tok: dict[str, Any], **body: Any) -> _Page:
    """Ask something, get the first event, and close the page while the model is working."""
    env.script.gate = asyncio.Event()
    page = _Page(env.client, CHAT, tok, {"text": "Hello", **body})
    task = asyncio.create_task(page.run())
    await asyncio.wait_for(env.script.waiting.wait(), 5)
    await _until(lambda: "conversation" in page.got)
    page.gone.set()
    await asyncio.wait_for(task, 5)
    return page


@pytest.mark.parametrize("instance", ["same", "other"])
async def test_an_answer_goes_on_after_its_page_reloads(two: Two, instance: str) -> None:
    tok = await two.a.token()
    two.a.script.add("function:primary", ["All ", "WAIT", "of it."])
    await _leave(two.a, tok, resumable=True)
    client = two.a.client if instance == "same" else two.b
    conv = (await client.get(CONVERSATION, headers=_h(tok))).json()
    assert conv["runningTurnId"]
    reading = asyncio.create_task(
        client.get(EVENTS, params={"after": conv["lastSeq"]}, headers=_h(tok))
    )
    await asyncio.sleep(0.3)
    assert two.a.script.gate is not None
    two.a.script.gate.set()
    events = parse_sse((await asyncio.wait_for(reading, 5)).text)
    assert _text(events) == "All of it."
    assert next(e for e in events if e["type"] == "done")["reason"] == "end_turn"
    conv = (await client.get(CONVERSATION, headers=_h(tok))).json()
    assert [m["text"] for m in conv["messages"]] == ["Hello", "All of it."]


async def test_an_answer_nobody_comes_back_for_stops(env: Env) -> None:
    env.svc.settings.resumable_seconds = 0.3
    tok = await env.token()
    env.script.add("function:primary", ["Well, ", "WAIT", "never said"])
    await _leave(env, tok, resumable=True)
    handle = env.svc.turns.running(tok["conversationId"])
    assert handle is not None
    assert not handle.cancelled.is_set()
    await asyncio.wait_for(handle.finished.wait(), 5)
    assert handle.reason == "disconnected"


@pytest.mark.parametrize("seconds", [120, 0])
async def test_without_resumable_closing_the_stream_stops_the_turn(env: Env, seconds: int) -> None:
    env.svc.settings.resumable_seconds = seconds
    tok = await env.token()
    env.script.add("function:primary", ["Well, ", "WAIT", "never said"])
    await _leave(env, tok, resumable=seconds == 0)
    await env.settled(tok["conversationId"])
    row = (await env.client.get(EVENTS, headers=_h(tok, "application/json"))).json()["events"][-1]
    assert (row["type"], row["reason"]) == ("done", "disconnected")


async def test_a_reader_elsewhere_keeps_the_turn_alive(
    two: Two, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(follow, "SIGN_EVERY", 0.1)
    monkeypatch.setattr(cancel, "FOLLOW_TTL", 0.4)
    two.a.svc.settings.resumable_seconds = 0.6
    tok = await two.a.token()
    two.a.script.add("function:primary", ["WAIT", "Still here."])
    await _leave(two.a, tok, resumable=True)
    reading = asyncio.create_task(two.b.get(EVENTS, headers=_h(tok)))
    await asyncio.sleep(1.5)  # well past the time alone
    assert two.a.script.gate is not None
    two.a.script.gate.set()
    assert _text(parse_sse((await asyncio.wait_for(reading, 5)).text)) == "Still here."


async def test_a_follower_lets_go_when_the_instance_that_answers_dies(
    two: Two, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(follow, "SIGN_EVERY", 0.2)
    tok = await two.a.token()
    two.a.script.add("function:primary", ["Half ", "WAIT", "an answer."])
    chat = await _start(two, tok, resumable=True)
    reading = asyncio.create_task(two.b.get(EVENTS, headers=_h(tok)))
    await asyncio.sleep(0.5)
    assert not reading.done()
    await two.a.svc.bus.close()  # as its process ending does
    events = parse_sse((await asyncio.wait_for(reading, 5)).text)
    assert "done" not in types(events)
    conv = (await two.b.get(CONVERSATION, headers=_h(tok))).json()
    assert conv["runningTurnId"] is None
    assert two.a.script.gate is not None
    two.a.script.gate.set()
    await asyncio.wait_for(chat, 5)


# What the console changes


async def test_a_change_reaches_the_other_instances_at_once(two: Two) -> None:
    a, b = two.a.svc, two.b_svc
    app = two.a.app_id
    await b.agents.active(app, "helper")
    assert b.agents._active.get((app, "helper"))
    a.agents.invalidate(app, "helper")
    await _until(lambda: b.agents._active.get((app, "helper")) is None)
    b.mcp._servers.set(app, [])
    a.mcp.forget(app)
    await _until(lambda: b.mcp._servers.get(app) is None)
    b.gateway._apps.set("g1", object())
    a.gateway.forget("g1")
    await _until(lambda: b.gateway._apps.get("g1") is None)


# Models that refuse calls


async def test_a_throttled_model_rests_on_every_instance(two: Two) -> None:
    tok = await two.a.token()
    busy = ModelHTTPError(429, "primary", {"message": "Too many requests"})
    two.a.script.add("function:primary", busy)
    two.a.script.add("function:backup", ["From the backup."])
    assert _text(await two.a.chat(tok["token"], text="Hello")) == "From the backup."
    # Instance B starts from the backup: the primary is not even asked.
    two.b_script.add("function:backup", ["At once."])
    r = await two.b.post(CHAT, json={"text": "Again"}, headers=_h(tok))
    assert _text(parse_sse(r.text)) == "At once."
    assert [name for name, _ in two.b_script.seen] == ["function:backup"]


async def test_when_every_model_rests_the_chain_is_tried_in_order(env: Env) -> None:
    for name in ("function:primary", "function:backup"):
        await env.svc.engine.model_rest.failed(name, ModelHTTPError(429, name, None))
    env.script.add("function:primary", ["The first."])
    tok = await env.token()
    assert _text(await env.chat(tok["token"], text="Hello")) == "The first."


async def test_a_failing_model_rests_at_the_second_failure(env: Env) -> None:
    rest, down = env.svc.engine.model_rest, ModelHTTPError(503, "m", None)
    await rest.failed("m", down)
    assert await rest.resting(["m"]) == set()
    await rest.failed("m", down)
    assert await rest.resting(["m", "n"]) == {"m"}
    await rest.failed("n", ModelHTTPError(400, "n", None))  # its own fault: no rest
    await rest.failed("n", ModelHTTPError(400, "n", None))
    assert await rest.resting(["n"]) == set()


# Caps


async def test_calls_running_now_count_against_the_caps_everywhere(two: Two) -> None:
    from evokai.db.repositories import Who

    who, other = Who(two.a.app_id, "u1"), Who(two.a.app_id, "u2")
    a, b = two.a.svc.engine.holds, two.b_svc.engine.holds
    assert await a.take(who, "r1", 0.5) == (0, 0)
    assert await b.take(who, "r2", 0.25) == (0.5, 0.5)
    assert await b.take(other, "r3", 1) == (0.75, 0)
    assert await a.take(who, "r1", 0.1) == (1.25, 0.25)  # its own hold is replaced
    await a.give(who, "r1")
    await b.give(other, "r3")
    assert await b.take(who, "r4", 0) == (0.25, 0.25)


async def test_a_turn_gives_its_hold_back(two: Two) -> None:
    tok = await two.a.token()
    two.a.script.add("function:primary", ["WAIT", "Hello."])
    chat = await _start(two, tok)
    assert await two.redis.keys("spend:")
    assert two.a.script.gate is not None
    two.a.script.gate.set()
    await chat
    await two.a.settled(tok["conversationId"])
    assert await two.redis.keys("spend:") == []


# Two first starts at the same moment


@pytest.mark.parametrize("links", [True, False])
async def test_instances_started_together_share_one_set_of_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, links: bool
) -> None:
    if not links:

        def refuse(*_a: Any) -> None:
            raise PermissionError("no hard links on this volume")

        monkeypatch.setattr(state_dir.os, "link", refuse)
    settings = Settings(database_url="sqlite+aiosqlite://", state_dir=str(tmp_path / "state"))
    got = await asyncio.gather(
        *(asyncio.to_thread(state_dir.apply_state, settings) for _ in range(12))
    )
    assert len({r.settings.signing_key for r in got}) == 1
    assert len({r.settings.operator_key for r in got}) == 1
    assert sum(r.created for r in got) == 1
    assert [p.name for p in (tmp_path / "state").iterdir()] == ["keys.json"]


@pytest.mark.skipif(not os.environ.get("EVOKAI_TEST_DATABASE_URL"), reason="Postgres only")
async def test_instances_started_together_migrate_one_after_the_other(tmp_path: Path) -> None:
    schema = f"t_{uuid.uuid4().hex[:12]}"
    env = {
        **os.environ,
        "EVOKAI_DATABASE_URL": os.environ["EVOKAI_TEST_DATABASE_URL"],
        "EVOKAI_DATABASE_SCHEMA": schema,
        "EVOKAI_STATE_DIR": str(tmp_path / "state"),
    }
    # What a first start with EVOKAI_AUTO_MIGRATE does before it serves.
    code = (
        "from evokai.cli import _prepare; from evokai.core.config import Settings;"
        "_prepare(Settings(), rotate=False, migrate=True, show_key=False)"
    )
    try:
        started = [
            await asyncio.create_subprocess_exec(
                sys.executable, "-c", code, env=env, stdout=DEVNULL, stderr=PIPE
            )
            for _ in range(3)
        ]
        ended = await asyncio.wait_for(asyncio.gather(*(p.communicate() for p in started)), 90)
        assert [p.returncode for p in started] == [0, 0, 0], [e.decode()[-600:] for _, e in ended]
    finally:
        await _drop_schema(Settings(database_url=env["EVOKAI_DATABASE_URL"]), schema)


async def test_instances_started_together_set_up_the_same_things_once(two: Two) -> None:
    from evokai.agents.bootstrap import BootstrapApp, bootstrap_apps
    from evokai.db.engine import once_more_on_conflict

    apps = [BootstrapApp(id="shared", name="Shared")]
    stores = (two.a.svc.store, two.b_svc.store)
    ids = await asyncio.gather(
        *(once_more_on_conflict(lambda s=s: bootstrap_apps(s, apps)) for s in stores)
    )
    assert ids[0] == ids[1]
