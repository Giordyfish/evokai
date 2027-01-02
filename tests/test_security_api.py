"""What the API's routes accept, keep and count: bodies, sessions, workers, speech, runs."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from evokai.api import hardening
from evokai.db import models as m
from evokai.db.repositories import Who
from evokai.sessions.turns import MAX_QUESTION
from tests.conftest import OPERATOR_KEY, ORIGIN, Env
from tests.some import some
from tests.test_capability_worker import _model_call, _register, _running_token
from tests.test_security_console import CONSOLE, bearer, sign_in
from tests.test_security_sessions import ATTACK

BIG = b'{"x":"' + b"a" * 300_000 + b'"}'


# bodies


async def test_a_large_body_is_read_only_for_somebody_known(env: Env) -> None:
    env.svc.settings.operator_key = OPERATOR_KEY
    door = "/agent/v1/session-tokens"
    for key in ("", "evk_srv_nobody_wrong", "x.y.z"):
        r = await env.client.post(door, content=BIG, headers=bearer(key) if key else {})
        assert r.status_code == 413, key
    for key in (env.server_key, env.admin_key, OPERATOR_KEY):
        r = await env.client.post(door, content=BIG, headers=bearer(key))
        assert r.status_code != 413, key
    await sign_in(env, {"test": "owner"})
    here = {**CONSOLE, "X-Evokai-Application": env.app_id}
    assert (await env.client.post(door, content=BIG, headers=here)).status_code != 413


async def test_an_unknown_sender_s_body_does_not_trickle_in_for_ever(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hardening, "OPEN_SECONDS", 0.2)

    async def slow() -> AsyncIterator[bytes]:
        for _ in range(50):
            yield b" "
            await asyncio.sleep(0.05)

    began = time.monotonic()
    r = await env.client.post("/agent/v1/session-tokens", content=slow())
    assert r.status_code == 408 and time.monotonic() - began < 2


async def test_doors_with_their_own_sign_in_hold_a_bounded_total(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hardening, "OPEN_TOTAL", 350_000)
    read: list[int] = []

    async def app(_scope: Any, receive: Any, send: Any) -> None:
        size, more = 0, True
        while more:
            message = await receive()
            size, more = size + len(message["body"]), message.get("more_body", False)
        read.append(size)
        await send({"type": "http.response.start", "status": 202, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def nobody() -> set[str]:  # ruff: ignore[unused-async]
        return set()

    door = hardening.Hardening(app, base_path="/agent", origins=nobody)
    transport = httpx.ASGITransport(app=door)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        path = "/agent/v1/channels/shop/slack/desk/events"

        async def parts(n: int) -> AsyncIterator[bytes]:  # ruff: ignore[unused-async]
            for _ in range(n):
                yield b"a" * 100_000

        assert (await c.post(path, content=parts(9))).status_code == 503
        for _ in range(3):  # what a request held is free again after it
            assert (await c.post(path, content=parts(5))).status_code == 202
    assert read[1:] == [500_000] * 3


async def test_only_an_upload_of_documents_may_be_huge(env: Env) -> None:
    length = {"content-length": "60000000", **bearer(env.admin_key)}
    for method, door in (
        ("PUT", "/agent/v1/admin/knowledge/kb/documents"),
        ("POST", "/agent/v1/admin/knowledge/kb/x/documents"),
        ("POST", "/agent/v1/admin/agents/helper/try"),
    ):
        r = await env.client.request(method, door, content=b"{}", headers=length)
        assert r.status_code == 413, door


async def test_strangers_do_not_make_the_desktop_look_in_use() -> None:
    state = SimpleNamespace()
    served = []

    async def app(_scope: Any, _receive: Any, _send: Any) -> None:  # ruff: ignore[unused-async]
        served.append(1)

    async def known(headers: dict[str, str]) -> bool:  # ruff: ignore[unused-async]
        return headers.get("x") == "1"

    door = hardening.OwnHost(app, port=18787, vouched=known)
    for value in (b"0", b"1"):
        scope = {
            "type": "http",
            "path": "/agent/v1/gw/openai/v1/models",
            "client": ("127.0.0.1", 5),
            "headers": [(b"host", b"127.0.0.1:18787"), (b"x", value)],
            "app": SimpleNamespace(state=state),
        }
        await door(scope, None, None)  # ty: ignore[invalid-argument-type]
        assert hasattr(state, "used_at") is (value == b"1")
    assert len(served) == 2


# keys and people


async def test_a_live_key_is_not_a_live_key_of_another_application(env: Env) -> None:
    other = await env.svc.store.applications.create("shop", "Shop")
    key = (await env.svc.auth.application(env.admin_key, admin=True)).key_id
    for _ in range(2):  # the second answer comes from the cache
        assert await env.svc.auth.key_alive(key, env.app_id) is True
        assert await env.svc.auth.key_alive(key, other.id) is False


async def test_what_is_erased_leaves_no_person_in_the_security_events(env: Env) -> None:
    async with env.svc.store.db.session() as s:
        s.add(m.SecurityEvent(
            application_id=env.app_id, subject="u1", control="pii.model", rule="email",
            action="masked", mode="enforce",
            severity="low",
            direction="input", snippet="ada", details={"who": "ada@example.com"},
        ))  # fmt: skip
    await env.svc.store.security_events.forget_subject(Who(env.app_id, "u1"))
    async with env.svc.store.db.session() as s:
        row = (await s.execute(sa.select(m.SecurityEvent))).scalars().one()
    assert (row.subject, row.snippet, row.details) == (None, "", {})


async def test_exit_codes_are_tried_five_times_also_when_sent_together(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evokai.api import session_routes

    compared = []

    def compare(code: str, _stored: str) -> bool:
        compared.append(code)
        return code == "right"

    monkeypatch.setattr(session_routes, "code_matches", compare)
    token = (await env.token(exitCode="0000"))["token"]
    door, headers = "/agent/v1/session/exit", {**bearer(token), "Origin": ORIGIN}
    said = await asyncio.gather(
        *(env.client.post(door, json={"code": f"{i:04}"}, headers=headers) for i in range(12))
    )
    assert sorted(r.status_code for r in said) == [403] * 5 + [429] * 7
    assert len(compared) == 5
    assert (await env.client.post(door, json={"code": "right"}, headers=headers)).status_code == 429


# runs


async def test_a_run_keeps_a_conversation_only_where_the_application_allows_it(env: Env) -> None:
    body = {"input": "hi", "subject": "u1", "store": True}
    await env.svc.store.applications.update(env.app_id, storage_mode="external")
    r = await env.client.post(
        "/agent/v1/agents/helper/run", json=body, headers=bearer(env.server_key)
    )
    assert (r.status_code, r.json()["error"]) == (403, "storage_mode_not_granted"), r.text


async def test_a_console_login_s_run_says_no_amount(env: Env) -> None:
    await sign_in(env, {"test": "operator"})
    here = {**CONSOLE, "X-Evokai-Application": env.app_id}
    agent = some(await env.svc.store.agents.active(env.app_id, "helper")).definition
    r = await env.client.put(
        "/agent/v1/admin/agents/helper",
        json={**agent, "channels": ["browser", "server"]},
        headers=bearer(env.admin_key),
    )
    assert r.status_code == 200, r.text
    body = {"input": "hi"}
    env.script.add("function:primary", ["Hello."])
    r = await env.client.post("/agent/v1/agents/helper/run", json=body, headers=here)
    assert r.status_code == 200, r.text
    assert r.json()["usage"]["costUsd"] is None
    env.script.add("function:primary", ["Hello."])
    r = await env.client.post(
        "/agent/v1/agents/helper/run", json=body, headers=bearer(env.server_key)
    )
    assert isinstance(r.json()["usage"]["costUsd"], float)


async def test_the_openai_door_checks_what_a_person_writes(env: Env) -> None:
    r = await env.client.put(
        "/agent/v1/admin/security",
        json={"modes": {"input.injection": "enforce"}},
        headers=bearer(env.admin_key),
    )
    assert r.status_code == 200, r.text
    token = (await env.token())["token"]
    headers = {**bearer(token), "Origin": ORIGIN}
    door = "/agent/v1/openai/chat/completions"

    async def ask(*said: str) -> httpx.Response:
        messages = [{"role": "user", "content": x} for x in said]
        return await env.client.post(
            door, json={"model": "helper", "messages": messages}, headers=headers
        )

    assert (await ask(ATTACK)).status_code == 400
    env.script.add("function:primary", ["Hello."])
    r = await ask(ATTACK, "What time is it?")
    assert r.status_code == 200, r.text
    assert ATTACK not in str(env.script.seen[-1])


def test_a_question_is_cut_at_the_chat_s_own_limit() -> None:
    import inspect

    from evokai.api import agui_routes

    source = inspect.getsource(agui_routes.turn_input)
    assert MAX_QUESTION == 8_000 and source.count("[:MAX_QUESTION]") == 2


def test_a_schema_that_names_itself_many_times_has_an_end() -> None:
    from evokai.tools.typescript import _MAX_NODES, to_typescript

    defs: dict[str, Any] = {"d0": {"type": "string"}}
    for i in range(1, 12):
        defs[f"d{i}"] = {
            "type": "object",
            "properties": {f"p{k}": {"$ref": f"#/$defs/d{i - 1}"} for k in range(6)},
        }
    began = time.process_time()
    text = to_typescript({"$defs": defs, "$ref": "#/$defs/d11"})
    assert len(text) < _MAX_NODES * 60 and time.process_time() - began < 10


# workers


def _asks(content: Any) -> list[dict[str, Any]]:
    return [{"kind": "request", "parts": [{"part_kind": "user-prompt", "content": content}]}]


async def test_a_worker_s_file_addresses_are_not_fetched(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    import evokai.api.worker_routes as routes

    seen: list[Any] = []
    whole = routes._own_content

    def spy(messages: list[Any]) -> list[Any]:
        seen.extend(out := whole(messages))
        return out

    monkeypatch.setattr(routes, "_own_content", spy)
    await _register(env, "worker", worker=True)
    env.script.add("function:primary", ["Seen."])
    picture = {"kind": "image-url", "url": "http://10.0.0.5/private.png"}
    inline = {"kind": "image-url", "url": "data:image/png;base64,iVBORw0KGgo="}
    r = await env.client.post(
        "/agent/v1/workers/model",
        json={"messages": _asks(["Look", picture, inline])},
        headers=bearer(await _running_token(env)),
    )
    assert r.status_code == 200, r.text
    assert "10.0.0.5" not in str(seen) and "BinaryImage" in str(seen)


async def test_a_worker_chooses_no_model_and_no_tool_of_the_provider(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evokai.llm import policy

    given: list[dict[str, Any]] = []
    whole = policy.enforce_settings

    def spy(settings: dict[str, Any]) -> dict[str, Any]:
        given.append(dict(settings))
        return whole(settings)

    monkeypatch.setattr(policy, "enforce_settings", spy)
    await _register(env, "worker", worker=True)
    env.script.add("function:primary", ["Fine."])
    r = await _model_call(
        env,
        await _running_token(env),
        settings={
            "temperature": 0.1,
            "extra_body": {"model": "other"},
            "extra_headers": {"a": "b"},
        },
    )
    assert r.status_code == 200, r.text
    assert given and all("extra_body" not in x and "extra_headers" not in x for x in given)
    assert any("temperature" in x for x in given)
