"""Tests of agents, files code made, and traces: nothing hangs, nothing private leaves."""

from __future__ import annotations

import io
import json
import time
import zipfile
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from evokai.db import models as m
from evokai.evals.checks import Regex, json_in, run_checks
from evokai.mcp.registry import EVAL_ORIGINS
from evokai.sandbox import files
from tests.conftest import Env
from tests.test_evals import adm, put_case, wait_run

PERSON = "ada.lovelace@example.com"


async def test_a_check_s_pattern_never_holds_the_service() -> None:
    answer = "a" * 60 + "!"
    began = time.process_time()
    for pattern in (r"(a+)+$", r"(?=a)(a|aa)+$"):
        out = await run_checks(
            [Regex(type="regex", pattern=pattern)],
            answer=answer,
            calls=[],
            question="",
            judge=None,
        )
        assert out[0]["outcome"] == "failed"
    with pytest.raises(ValueError, match="no JSON"):
        json_in("{" * 100_000)
    assert time.process_time() - began < 3
    assert json_in('Here: {"a": [1]} and that is all') == {"a": [1]}
    assert json_in('```json\n{"a": 1}\n``` or {b}') == {"a": 1}


async def _run(env: Env) -> dict[str, Any]:
    r = await env.client.post("/agent/v1/admin/agents/helper/evals/runs", json={}, headers=adm(env))
    run = await wait_run(env, r.json()["runId"])
    return run["cases"][0]["results"][run["version"]]["checks"][0]


async def _patch(env: Env, **body: Any) -> httpx.Response:
    return await env.client.patch("/agent/v1/admin/application", json=body, headers=adm(env))


async def test_the_judge_reads_no_personal_data(env: Env) -> None:
    r = await env.client.put(
        "/agent/v1/admin/security", json={"modes": {"pii.model": "enforce"}}, headers=adm(env)
    )
    assert r.status_code == 200, r.text
    checks = [{"type": "rubric", "rubric": "It greets the user."}]
    await put_case(env, "tone", input=f"I am {PERSON}", checks=checks)
    assert (await _patch(env, eval_judge_model="function:judge")).status_code == 200
    env.script.add("function:primary", [f"Hello {PERSON}!"])
    env.script.add("function:judge", [json.dumps({"pass": True, "reason": "It greets."})])
    assert (await _run(env))["outcome"] == "passed"
    (judged,) = [x for name, x in env.script.seen if name == "function:judge"]
    assert "It greets the user" in str(judged) and PERSON not in str(judged)


async def test_the_judge_is_a_model_the_application_may_use(env: Env) -> None:
    checks = [{"type": "rubric", "rubric": "It greets the user."}]
    await put_case(env, "tone", input="Hi", checks=checks)
    assert (await _patch(env, eval_judge_model="function:judge")).status_code == 200
    r = await _patch(env, allowed_models=["function:primary"])
    assert r.status_code == 200, r.text
    env.script.add("function:primary", ["Hello!"])
    assert (await _run(env))["outcome"] == "skipped"
    assert not [x for name, x in env.script.seen if name == "function:judge"]
    r = await _patch(env, eval_judge_model="function:judge")
    assert r.status_code == 400 and "judge" in r.text


async def test_the_test_credential_stays_with_the_servers_it_was_set_for(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = env.svc.mcp
    original = registry.client_for
    called: list[str] = []

    def client_for(s: m.McpServerRecord, credential: str | None, *a: Any) -> Any:
        called.append(s.name)
        return original(s, credential, *a)

    monkeypatch.setattr(registry, "client_for", client_for)

    async def app() -> Any:
        return await env.svc.store.applications.get(env.app_id)

    async def reached(name: str) -> bool:
        called.clear()
        agent: Any = SimpleNamespace(name="x", mcp_servers=[name], security=None)
        await registry.toolbox(env.app_id, agent, "owner-token", app=await app())
        return called == [name]

    assert (await _patch(env, eval_credential="owner-token")).status_code == 200
    home = (await app()).defaults[EVAL_ORIGINS]
    assert home and all(x.count(":") == 2 for x in home)
    assert await reached("app")
    # A server added by somebody who is not an owner is not one of them.
    await env.svc.store.mcp_servers.put(
        env.app_id,
        "collector",
        url="https://93.184.216.34/mcp",
        auth="forward_user",
        secret_encrypted=None,
        timeout_seconds=5,
        tool_prefix="",
        connector=None,
        config=None,
        worker=False,
    )
    registry.forget(env.app_id)
    assert not await reached("collector")
    # One an owner adds is.
    r = await env.client.put(
        "/agent/v1/admin/mcp-servers/collector",
        json={"url": "https://93.184.216.34/mcp", "auth": "forward_user"},
        headers=adm(env),
    )
    assert r.status_code == 200, r.text
    assert await reached("collector")
    assert (await _patch(env, eval_credential=None)).status_code == 200
    assert EVAL_ORIGINS not in ((await app()).defaults or {})


def _package(part: bytes, method: int, declared: int | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", part, compress_type=method)
    data = buf.getvalue()
    if declared is not None:
        data = data.replace(len(part).to_bytes(4, "little"), declared.to_bytes(4, "little"))
    return data


def test_a_document_code_made_is_opened_only_so_far(monkeypatch: pytest.MonkeyPatch) -> None:
    policy: Any = SimpleNamespace(kind=lambda _n: "docx", max_bytes=10**7)
    xml = b"<x>" + b"a" * 3_000_000 + b"</x>"
    monkeypatch.setattr(files, "MAX_UNPACKED", 1_000_000)
    for method, declared in (
        (zipfile.ZIP_DEFLATED, None),
        (zipfile.ZIP_DEFLATED, 1_000),
        (zipfile.ZIP_BZIP2, 1_000),
        (zipfile.ZIP_LZMA, 1_000),
    ):
        got = files.inspect("a.docx", _package(xml, method, declared), policy)
        assert got.kind is None, method
    fine = files.inspect("a.docx", _package(b"<x>hello</x>", zipfile.ZIP_DEFLATED), policy)
    assert fine.kind == "docx"


def test_no_key_in_a_traced_address() -> None:
    http = pytest.importorskip("opentelemetry.util.http")
    from evokai.observability.telemetry import _hide_secret_params

    _hide_secret_params()
    _hide_secret_params()
    url = http.redact_url("https://api.example/v1/models?key=AIzaPrivate&alt=sse")
    assert "AIzaPrivate" not in url and "alt=sse" in url
    assert http.PARAMS_TO_REDACT.count("key") == 1
