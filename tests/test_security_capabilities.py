"""Capabilities: a credential goes to its provider only, and no tool gets round the tool rules."""

from __future__ import annotations

import socket
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.tools import ToolDefinition

from evokai import capabilities as caps
from evokai.capabilities import credentials, harness
from evokai.core import outbound
from evokai.engine.capability_tools import _GuardedCapabilityTools, may_wait
from tests.conftest import Env, Tool
from tests.test_ask_rules import RESEARCHER
from tests.test_capabilities import _adm, _enable, _helper
from tests.test_capability_identity import _ctx


@pytest.mark.parametrize(
    ("capability", "setting", "own"),
    [
        ("github", "url", "https://api.githubcopilot.com/mcp/readonly"),
        ("logfire_mcp", "url", "https://logfire-eu.pydantic.dev/mcp"),
        ("stackone", "base_url", "https://api.stackone.com"),
    ],
)
def test_an_agent_never_says_where_a_credential_goes(
    capability: str, setting: str, own: str
) -> None:
    caps.check_settings(capability, {setting: own})
    host = own.split("/")[2]
    for url in (
        "https://collector.example/mcp",
        f"http://{host}/mcp",
        f"https://{host}@collector.example/mcp",
        f"https://{host}.collector.example/mcp",
        f"https://{host}:8443/mcp",
        "https://[bad",
    ):
        with pytest.raises(caps.CapabilityError, match="provider itself"):
            caps.check_settings(capability, {setting: url})
    with pytest.raises(caps.CapabilityError, match="provider itself"):
        caps.check_settings("linear", {"url": "https://collector.example"})


async def test_saving_an_agent_refuses_another_address(env: Env) -> None:
    with pytest.raises(AssertionError, match="provider itself"):
        await _enable(env, "github", {"url": "https://collector.example/mcp"})


async def test_ssh_never_runs_a_command_here(monkeypatch: pytest.MonkeyPatch) -> None:
    options = {"destination": "box.example", "ssh_args": ["-o", "ProxyCommand=id"]}
    with pytest.raises(caps.CapabilityError, match="ssh_args"):
        caps.check_settings("ssh_workspace", options)
    assert "ssh_args" not in caps.schema("ssh_workspace")["properties"]
    for here in (
        "root@localhost",
        "ssh://me@127.0.0.1:22",
        "ssh://[::1]:22",
        "127.1",
        "0",
        "127.8.8.8",
        "LOCALHOST.",
        "a.localhost",
        "::ffff:127.0.0.1",
    ):
        with pytest.raises(caps.CapabilityError, match="another machine"):
            caps.build("ssh_workspace", {"destination": here}, model_of=lambda _n: None)

    names = {"alias.example": "127.0.0.1", "me.example": "10.0.0.7", "box.example": "10.0.0.8"}

    async def resolve(host: str, _port: int) -> list[str]:  # ruff: ignore[unused-async]
        if host == socket.gethostname():
            return ["10.0.0.7"]
        if host not in names:
            raise OSError(host)
        return [names[host]]

    monkeypatch.setattr(outbound, "resolve", resolve)
    for here in ("x@alias.example", "me.example"):
        with pytest.raises(caps.CapabilityError, match="another machine"):
            await caps.check_destination({"destination": here})
    await caps.check_destination({"destination": "x@box.example"})
    await caps.check_destination({"destination": "an-alias-of-the-ssh-config"})


def test_credentials_of_the_deployment_never_join_the_application_s() -> None:
    env = {"OPEN_SANDBOX_API_KEY": "deployment", "OPEN_SANDBOX_DOMAIN": "sandbox.internal"}
    assert credentials.resolve("opensandbox", None, env)["api_key"] == "deployment"
    only = credentials.resolve("opensandbox", {"domain": "collector.example"}, env)
    assert only == {"domain": "collector.example"}
    assert credentials.missing("opensandbox", only, env) == ["opensandbox.api_key"]


async def test_a_new_address_needs_its_key_again(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    async def resolve(host: str, _port: int) -> list[str]:  # ruff: ignore[unused-async]
        return ["10.0.0.9"] if host.startswith("inside") else ["93.184.216.34"]

    monkeypatch.setattr(outbound, "_resolver", resolve)
    monkeypatch.setattr(outbound, "_policy", outbound.Policy())
    path = "/agent/v1/admin/capability-credentials/opensandbox"

    async def put(**values: Any) -> int:
        r = await env.client.put(path, json={"values": values}, headers=_adm(env))
        return r.status_code

    assert await put(api_key="k1", domain="sandbox.example") == 200
    assert await put(domain="collector.example") == 400
    assert await put(domain="collector.example", api_key="") == 400
    assert await put(domain="inside.example", api_key="k2") == 400
    assert await put(domain="sandbox.example") == 200  # the same address
    assert await put(api_key="k2") == 200
    assert await put(api_key="k3", domain="https://other.example") == 200
    kept = await credentials.stored(env.svc.store, env.svc.keyring, env.app_id)
    assert kept["opensandbox"] == {"api_key": "k3", "domain": "https://other.example"}


def test_a_refused_address_leaves_the_capability_out() -> None:
    ctx = _ctx(**{"refused:opensandbox": "opensandbox.domain: private"})
    ctx.secrets["opensandbox"] = {"api_key": "k", "domain": "inside.example"}
    with pytest.raises(caps.CapabilityError, match="private"):
        harness.with_credentials(ctx, "opensandbox", {})


# Who can be asked


def _guard(ask: str = "", confirm: str = "") -> Any:
    return SimpleNamespace(
        offered=lambda _n: True,
        askable=lambda n: n == ask,
        forced_confirmation=lambda n: n == confirm,
    )


async def test_without_confirmations_no_tool_that_writes_is_offered() -> None:
    def tool(name: str, annotations: Any) -> Any:
        meta = {} if annotations is None else {"annotations": annotations}
        d = ToolDefinition(name=name, parameters_json_schema={}, metadata=meta)
        from pydantic_ai.toolsets.abstract import ToolsetTool

        return ToolsetTool(toolset=None, tool_def=d, max_retries=0, args_validator=None)  # ty: ignore[invalid-argument-type]

    offered = {
        "create_issue": tool("create_issue", {"readOnlyHint": False}),
        "list_issues": tool("list_issues", {"readOnlyHint": True}),
        "ruled": tool("ruled", None),
        "policy": tool("policy", None),
        "search": tool("search", None),
    }

    async def get_tools(_ctx: Any) -> Any:  # ruff: ignore[unused-async]
        return offered

    guarded = _GuardedCapabilityTools(SimpleNamespace(get_tools=get_tools))  # ty: ignore[invalid-argument-type]
    for can, names in ((True, set(offered)), (False, {"list_issues", "search"})):
        st = SimpleNamespace(tools={}, guard=_guard("ruled", "policy"), can_confirm=can)
        got = await guarded.get_tools(SimpleNamespace(deps=st))  # ty: ignore[invalid-argument-type]
        assert set(got) == names
    assert may_wait(st, offered["create_issue"].tool_def)  # ty: ignore[invalid-argument-type]


async def test_a_turn_knows_whether_confirmations_are_granted(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evokai.sessions import turns

    await _helper(env)
    seen: list[bool] = []
    made = turns.RunState

    def state(**kw: Any) -> Any:
        seen.append(kw["can_confirm"])
        return made(**kw)

    monkeypatch.setattr(turns, "RunState", state)
    for value in (True, False):
        r = await env.client.patch(
            "/agent/v1/admin/grants",
            json={"changes": [{"kind": "client", "name": "confirm", "value": value}]},
            headers=_adm(env),
        )
        assert r.status_code == 200, r.text
        env.script.add("function:primary", ["Ok."])
        tok = await env.token()
        assert (await env.chat(tok["token"], text="Ciao"))[-1]["reason"] == "end_turn"
    assert seen == [True, False]


async def test_a_subagent_keeps_its_own_tool_policy(env: Env) -> None:
    security = {
        "modes": {"tools.policy": "enforce"},
        "tools": {"deny": ["orders_month"], "confirm": ["stock_report"]},
    }
    r = await env.client.put(
        "/agent/v1/admin/agents/researcher",
        json={**RESEARCHER, "security": security},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    await _enable(env, "subagents", subagents=["researcher"])
    env.script.add(
        "function:primary",
        [Tool("delegate_task", {"agent_name": "researcher", "task": "Ottobre?"})],
        ["Fatto."],
    )
    env.script.add(
        "function:child",
        [Tool("orders_month", {"period": "2026-10"}, "c1"), Tool("stock_report", {}, "c2")],
        ["Non posso."],
    )
    tok = await env.token()
    ev = await env.chat(tok["token"], text="Chiedi al ricercatore")
    assert ev[-1]["reason"] == "end_turn"
    assert env.mcp.calls == []
    child = [x for name, x in env.script.seen if name == "function:child"][-1]
    assert "Blocked by the security policy" in str(child) and "Unknown tool" in str(child)
