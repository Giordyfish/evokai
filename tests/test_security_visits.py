"""Shared pages and their directory, speech caps, the assistant's own limits, the log of speech."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest

from evokai.api import assistant_routes, speech_routes
from evokai.core.errors import AppError
from evokai.db import models as m
from evokai.db.repositories import Who
from tests.conftest import Env, Tool
from tests.test_console_sso import (
    FakeIdp,
    _person,
    idp,
)
from tests.test_redteam import INSTRUCTIONS, _put_target, _settings, _wait_tasks
from tests.test_scim import ADA, Directory, sd
from tests.test_security_console import CONSOLE, bearer, sign_in
from tests.test_shared_pages import _go, _open, _share, _visitor

__all__ = ["idp", "sd"]


async def test_who_leaves_the_company_leaves_its_pages(sd: Directory, idp: FakeIdp) -> None:
    ada = await sd.user(ADA)
    page = await _share(sd.env, signIn=True)
    async with _visitor(sd.env) as browser:
        await _go(idp, browser, page, _person(ADA, []))
        assert (await _open(browser, page)).status_code == 200
        await sd.off(ada["id"])
        assert (await _open(browser, page)).status_code == 401
        # Nor by signing in again: the provider may still know them.
        assert "error=" in await _go(idp, browser, page, _person(ADA, []))
        assert (await _open(browser, page)).status_code == 401


@pytest.mark.usefixtures("idp")
async def test_refused_sign_ins_do_not_fill_the_log(env: Env) -> None:
    async def written() -> int:
        rows = await env.svc.store.audit.query(None, everything=True, limit=200)
        return sum("login_failed" in x.action or "login_refused" in x.action for x in rows)

    door = "/agent/v1/console/sso/callback"
    for _ in range(15):  # nobody began these
        r = await env.client.get(door, params={"code": "x", "state": "y"})
        assert r.headers["location"].endswith("sso_error=state")
    assert await written() == 0
    for _ in range(15):
        await env.client.get("/agent/v1/console/sso/start")
        await env.client.get(door, params={"code": "x", "state": "y"})
    assert 0 < await written() <= 10


async def test_speech_requests_sent_together_see_each_other(env: Env) -> None:
    token = (await env.token(limits={"subject_daily_usd": 0.10}))["token"]
    s = await env.svc.auth.session(token)
    app = await env.svc.store.applications.get(env.app_id)

    async def ask() -> str | None:
        try:
            return await speech_routes._cap(env.svc, app, s, None, 0.04)
        except AppError as e:
            assert e.code == "limit"
            return None

    held = [x for x in await asyncio.gather(*(ask() for _ in range(6))) if x]
    assert len(held) == 2
    for x in held:
        await env.svc.engine.holds.give(s.who, x)
    assert await ask()


def test_the_speech_library_never_writes_what_people_say(
    capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    loguru = pytest.importorskip("loguru")
    from evokai.observability.logging import LogSettings, logger, setup_logging

    handlers, level, spread = list(logger.handlers), logger.level, logger.propagate
    try:
        setup_logging(LogSettings())
        logger.propagate = True
        with caplog.at_level(logging.INFO, logger=logger.name):
            loguru.logger.debug("heard: my card is 4111")
            loguru.logger.warning("could not say: my card is 4111")
        out = capfd.readouterr()
        assert "4111" not in out.err + out.out + caplog.text
        assert "speech_library" in caplog.text
    finally:
        logger.handlers, logger.propagate = handlers, spread
        logger.setLevel(level)


def test_one_person_does_not_use_up_the_assistant_for_everybody() -> None:
    app = m.Application(slug="evokai-assistant", name="A", monthly_cap_usd=20, defaults={})
    limits = assistant_routes._one_persons(app)
    assert limits is not None and limits.subject_monthly_usd == pytest.approx(5)
    app.defaults = {"subject_monthly_usd": 2}
    assert assistant_routes._one_persons(app) is None, "an owner's own cap stays"


async def test_a_viewer_reads_only_their_own_use_of_the_assistant(env: Env) -> None:
    from evokai.assistant.bootstrap import SLUG, ensure_assistant

    await ensure_assistant(env.svc.store, env.svc.keyring, env.svc.settings)
    system = await env.svc.store.applications.by_slug(SLUG)
    assert system is not None
    user = await sign_in(env, {SLUG: "viewer"})
    for subject in (f"console:{user.id}", "console:somebody-else"):
        await env.svc.store.usage.record(
            Who(system.id, subject), [], kind="llm", model="x", cost_micro_usd=900
        )
    here = {**CONSOLE, "X-Evokai-Application": system.id}
    r = await env.client.get("/agent/v1/usage", params={"groupBy": "subject"}, headers=here)
    assert r.status_code == 200, r.text
    assert "somebody-else" not in r.text and user.id in r.text
    r = await env.client.get(
        "/agent/v1/usage",
        params={"groupBy": "subject", "subject": "console:somebody-else"},
        headers=here,
    )
    assert "somebody-else" not in r.text


async def test_a_waiting_call_is_masked_in_the_console_like_its_conversation(env: Env) -> None:
    r = await env.client.put(
        "/agent/v1/admin/security",
        json={"modes": {"pii.history": "enforce"}},
        headers=bearer(env.admin_key),
    )
    assert r.status_code == 200, r.text
    args = {"id": 7, "note": "write to ada.lovelace@example.com"}
    env.script.add("function:primary", [Tool("order_refund", args)])
    made = await env.token()
    events = await env.chat(made["token"], text="Refund")
    assert any(e["type"] == "confirm" for e in events)
    door = f"/agent/v1/conversations/{made['conversationId']}"
    await sign_in(env, {"test": "viewer"})
    r = await env.client.get(
        door,
        params={"subject": "u1"},
        headers={**CONSOLE, "X-Evokai-Application": env.app_id},
    )
    assert r.status_code == 200, r.text
    assert r.json()["pending"] and "ada.lovelace" not in str(r.json()["pending"])


async def test_a_partial_red_team_run_publishes_nothing(env: Env) -> None:
    await _put_target(env)
    await _settings(env, redteam_gate="enforce", redteam_min_score=90)
    app = await env.svc.store.applications.get(env.app_id)
    assert app is not None
    record = await env.svc.store.agents.version(
        env.app_id, "target", (await _pending(env))["version"]
    )
    assert record is not None and record.publish_state == "pending"
    run = m.EvalRun(agent_name="target", version=record.version)
    for whole, state in ((False, "pending"), (True, None)):
        await env.svc.redteam._gate(app, run, {"score": 100}, "done", whole=whole)
        now = await env.svc.store.agents.version(env.app_id, "target", record.version)
        assert now is not None and now.publish_state == state
    await _wait_tasks(env)


async def _pending(env: Env) -> dict[str, Any]:
    async def never(*_a: Any, **_k: Any) -> None:
        await asyncio.sleep(0)

    whole, env.svc.redteam._execute = env.svc.redteam._execute, never
    try:
        return await _put_target(env, INSTRUCTIONS + " New.")
    finally:
        env.svc.redteam._execute = whole
