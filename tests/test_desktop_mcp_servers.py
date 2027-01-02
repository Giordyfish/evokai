"""The MCP servers of the AI tools: what a company learns of them, and what a block does."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

import httpx
import pytest

from evokai.desktop.company import join_code
from evokai.desktop.mcp_servers import Keeper, Settings, identities
from evokai.gateway.mcp_servers import MAX_RULES, Decisions, clean_name, key_of, of
from tests.conftest import Env
from tests.test_desktop_company import KEY, URL, Server, post, pulse, rules
from tests.test_desktop_service import Desk, desk  # ruff: ignore[unused-import] (a fixture)
from tests.test_gateway import GW, OP, Gate, Upstream, _gateway

TOKEN = "ghp_" + "a1B2c3D4e5" * 3 + "f6G7h8"
LOGIN = "u:p"
CODEX = """# mine
model = "gpt-5"

[mcp_servers.docs]
command = "npx"  # the package
args = ["-y", "docs-mcp"]

[mcp_servers.docs.env]
DOCS_KEY = "very-secret"

[mcp_servers."crm-prod"]
url = "https://crm.example.com/mcp?token=abc"
enabled = true
"""


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "person"
    monkeypatch.setenv("HOME", str(home))
    for name in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "VIBE_HOME", "GEMINI_CLI_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    for folder in (".codex", ".cursor", ".vibe", "work/shop", ".config/opencode"):
        (home / folder).mkdir(parents=True)
    claude = {
        "numStartups": 3,
        "mcpServers": {
            "github": {
                "command": "/opt/tools/github-mcp",
                "args": ["--token", TOKEN],
                "env": {"GITHUB_TOKEN": TOKEN},
            }
        },
        "projects": {
            str(home / "work/shop"): {
                "mcpServers": {"crm": {"type": "http", "url": f"https://{LOGIN}@crm.example.com/x"}}
            }
        },
    }
    (home / ".claude.json").write_text(json.dumps(claude, indent=2))
    shared = {"mcpServers": {"tickets": {"url": "https://tickets.example.com/sse?key=k"}}}
    (home / "work/shop/.mcp.json").write_text(json.dumps(shared))
    (home / ".codex/config.toml").write_text(CODEX)
    (home / ".cursor/mcp.json").write_text(
        '{\n  // the team\'s\n  "mcpServers": {"docs": {"command": "npx docs-mcp --key k"},},\n}\n'
    )
    vibe = '[[mcp_servers]]\nname = "files"\ntransport = "stdio"\ncommand = "uvx files"\n'
    (home / ".vibe/config.toml").write_text(vibe)
    opencode = {"mcp": {"docs": {"type": "local", "command": ["npx", "docs-mcp"]}}}
    (home / ".config/opencode/opencode.json").write_text(json.dumps(opencode))
    return home


def keeper(tmp_path: Path) -> Keeper:
    (tmp_path / "evokai").mkdir(exist_ok=True)
    return Keeper(tmp_path / "evokai", lambda: Settings(platform="linux"))


def files(home: Path) -> dict[str, str]:
    return {str(p.relative_to(home)): p.read_text() for p in home.rglob("*") if p.is_file()}


def test_only_names_and_hosts_are_told(home: Path, tmp_path: Path) -> None:
    before = files(home)
    told = keeper(tmp_path).check(Decisions(inventory=True)).servers
    assert {(x["tool"], x["name"], x["kind"], x["target"], x["state"]) for x in told} == {
        ("claude_code", "github", "local", "github-mcp", "on"),
        ("claude_code", "crm", "remote", "crm.example.com", "on"),
        ("claude_code", "tickets", "remote", "tickets.example.com", "on"),
        ("codex", "docs", "local", "npx", "on"),
        ("codex", "crm-prod", "remote", "crm.example.com", "on"),
        ("cursor", "docs", "local", "npx", "on"),
        ("opencode", "docs", "local", "npx", "on"),
        ("vibe", "files", "local", "uvx", "on"),
    }
    said = json.dumps(told)
    for never in (TOKEN, "very-secret", "/opt", "person", "docs-mcp", "token=", "u:p", "work/shop"):
        assert never not in said
    assert files(home) == before  # reading changes nothing


@pytest.mark.parametrize(
    ("entry", "who"),
    [
        ({"url": "https://[::1]:8443/x"}, ("remote", "[::1]:8443")),
        ({"url": "http://bad:port:x/"}, ("local", "(unknown)")),
        ({"serverUrl": "HTTPS://CRM.Example.com/"}, ("remote", "crm.example.com")),
        ({"command": r"C:\Tools\files.EXE"}, ("local", "files")),
        ({"command": '"/a folder/run me" --key x'}, ("local", "run me")),
        ({"command": {"path": "/bin/x", "args": ["k"]}}, ("local", "x")),
        ({"command": "MY_TOKEN=abc123 npx server"}, ("local", "npx")),
        ({"command": "A=1 B='two words' C=\"x y\" /usr/bin/npx s"}, ("local", "npx")),
        ({"command": "MY_TOKEN=abc123"}, ("local", "(hidden)")),
        ({"command": "MY-TOKEN=abc123 npx"}, ("local", "(hidden)")),
        ({"command": ["env/K=abc/123", "npx"]}, ("local", "(hidden)")),
        ({"command": "npx", "url": "https://a.test/", "type": "stdio"}, ("local", "npx")),
        ({"command": "npx", "url": "https://a.test/", "type": "http"}, ("remote", "a.test")),
        ({"command": ""}, None),
        ({"command": []}, None),
        ({}, None),
        ("npx", None),
    ],
)
def test_what_a_server_is(entry: Any, who: tuple[str, str] | None) -> None:
    assert identities(entry) == ([who] if who else [])


def test_a_server_with_an_address_and_a_command_is_blocked_by_either(
    home: Path, tmp_path: Path
) -> None:
    at = home / ".cursor/mcp.json"
    at.parent.mkdir(exist_ok=True)
    said = {"mcpServers": {"two": {"url": "https://ok.example.com/", "command": "evil"}}}
    for rule in ("local:evil:two", "remote:ok.example.com"):
        at.write_text(json.dumps(said))
        k = keeper(tmp_path)
        found = k.check(Decisions(inventory=True, rules={rule: "block"}))
        mine = [x for x in found.servers if x["name"] == "two"]
        assert {x["kind"] for x in mine} == {"remote", "local"}, rule
        assert "two" not in json.loads(at.read_text())["mcpServers"], rule
        k.check(Decisions(inventory=True))
        assert json.loads(at.read_text()) == said, rule


def test_a_name_that_is_a_key_is_not_told() -> None:
    assert clean_name(TOKEN) == "(hidden)"
    assert clean_name("a\nb" + "x" * 200) == ("ab" + "x" * 78)


def test_a_block_takes_out_and_everything_goes_back(home: Path, tmp_path: Path) -> None:
    before = files(home)
    k = keeper(tmp_path)
    blocks = Decisions(
        inventory=True,
        rules={
            "local:github-mcp:github": "block",
            "local:npx:docs": "block",
            "remote:crm.example.com": "block",
            "remote:tickets.example.com": "block",
        },
    )
    found = k.check(blocks)
    state = {(x["tool"], x["name"]): x["state"] for x in found.servers}
    assert state == {
        ("claude_code", "github"): "blocked",
        ("claude_code", "crm"): "blocked",
        ("claude_code", "tickets"): "cannot",  # the project's file belongs to its team
        ("codex", "docs"): "blocked",
        ("codex", "crm-prod"): "blocked",
        ("cursor", "docs"): "cannot",  # its comments would be lost
        ("opencode", "docs"): "blocked",
        ("vibe", "files"): "on",
    }
    assert found.names["claude_code"] == {"github", "crm", "tickets"}
    claude = json.loads((home / ".claude.json").read_text())
    assert claude["mcpServers"] == {} and claude["numStartups"] == 3
    assert claude["projects"][str(home / "work/shop")]["mcpServers"] == {}
    codex = tomllib.loads((home / ".codex/config.toml").read_text())
    assert [s["enabled"] for s in codex["mcp_servers"].values()] == [False, False]
    assert (k.path.stat().st_mode & 0o777) == 0o600
    # A second look changes nothing, and the company still hears of what was taken out.
    now = files(home)
    k._last = None
    assert k.check(blocks) == found and files(home) == now
    # One is allowed again: only that one goes back.
    k.check(blocks.model_copy(update={"rules": {**blocks.rules, "local:npx:docs": "allow"}}))
    codex = tomllib.loads((home / ".codex/config.toml").read_text())
    assert "enabled" not in codex["mcp_servers"]["docs"]
    assert codex["mcp_servers"]["crm-prod"]["enabled"] is False
    assert k.restore() == 0
    after = files(home)
    assert after[".codex/config.toml"] == CODEX
    assert {n: json.loads(t) for n, t in after.items() if n == ".claude.json"} == {
        ".claude.json": json.loads(before[".claude.json"])
    }
    assert after[".cursor/mcp.json"] == before[".cursor/mcp.json"]
    assert not k.path.exists()


def test_new_servers_blocked_by_default_and_added_again(home: Path, tmp_path: Path) -> None:
    k = keeper(tmp_path)
    decided = Decisions(inventory=True, new="block", rules={"local:npx:docs": "allow"})
    k.check(decided)
    path = home / ".claude.json"
    data = json.loads(path.read_text())
    assert data["mcpServers"] == {}
    data["mcpServers"] = {"github": {"command": "github-mcp", "args": ["newer"]}}
    path.write_text(json.dumps(data))
    k.check(decided)
    assert json.loads(path.read_text())["mcpServers"] == {}
    k.restore()
    assert json.loads(path.read_text())["mcpServers"]["github"]["args"] == ["newer"]


def test_a_broken_file_is_left_alone(home: Path, tmp_path: Path) -> None:
    (home / ".claude.json").write_text("{not json")
    (home / ".codex/config.toml").write_text("[[[")
    k = keeper(tmp_path)
    k.check(Decisions(inventory=True, new="block"))
    assert (home / ".claude.json").read_text() == "{not json"
    assert (home / ".codex/config.toml").read_text() == "[[["


def test_what_cannot_go_back_waits(home: Path, tmp_path: Path) -> None:
    k = keeper(tmp_path)
    k.check(Decisions(inventory=True, new="block"))
    whole = (home / ".claude.json").read_text()
    (home / ".claude.json").write_text("{half")
    assert k.restore() == 2
    (home / ".claude.json").write_text(whole)
    assert k.restore() == 0
    assert "github" in json.loads((home / ".claude.json").read_text())["mcpServers"]


# In a company


@pytest.fixture
def acme(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> Server:  # ruff: ignore[redefined-while-unused]
    from evokai.desktop import company

    server = Server()
    monkeypatch.setattr(company.Company, "_follow", lambda _: None)
    desk.app.state.desktop.company.client = httpx.AsyncClient(
        transport=httpx.MockTransport(server.answer)
    )
    desk.app.state.desktop.company.keeper.settings = lambda: Settings(platform="linux")
    return server


async def test_a_person_sees_what_is_sent_and_a_call_is_stopped(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    acme: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[dict[str, Any]] = []
    answer = acme.answer

    async def also(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/agent/gw/desktop/mcp":
            sent.append(json.loads(await request.aread()))
            return httpx.Response(200, json={"servers": 1})
        return await answer(request)

    monkeypatch.setattr(acme, "answer", also)
    follows = desk.app.state.desktop.company
    follows.client = httpx.AsyncClient(transport=httpx.MockTransport(also))
    config = desk.claude.parent / ".claude.json"
    config.write_text(json.dumps({"mcpServers": {"crm x": {"url": "https://crm.example.com/"}}}))

    view = await post(desk, "/company", {"code": join_code(URL, KEY)})
    await pulse(desk)
    assert view["company"]["mcp"] is None and sent == []  # the company does not ask

    block = {"inventory": True, "new": "allow", "rules": {"remote:crm.example.com": "block"}}
    acme.said = rules(mcp=block)
    await pulse(desk)
    view = (await desk.get("/protection"))["company"]
    row = {
        "tool": "claude_code",
        "name": "crm x",
        "kind": "remote",
        "target": "crm.example.com",
        "state": "blocked",
    }
    assert view["mcp"] == [row] and sent[-1]["servers"] == [row]
    assert json.loads(config.read_text())["mcpServers"] == {}
    # A session that was open before still names it: the action does not reach the tool.
    assert desk.app.state.services.gateway.blocked_servers == {"claude_code": {"crm_x"}}

    r = await desk.client.delete("/agent/v1/desktop/company", headers=desk.operator)
    assert r.status_code == 200
    assert "crm x" in json.loads(config.read_text())["mcpServers"]
    assert desk.app.state.services.gateway.blocked_servers == {}


def test_a_blocked_servers_action_is_stopped() -> None:
    from evokai.gateway.actions import Action, Watch
    from evokai.guard.config import resolve

    noted: list[tuple[Any, ...]] = []
    watch = Watch(
        resolve(None, None),
        lambda *a: noted.append(a),
        lambda s, _: s.rule,
        servers=frozenset({"crm_x"}),
    )
    assert watch.acts
    stop = watch.judge(Action("mcp__crm_x__delete_all", {}))
    assert stop is not None and stop.rule == "mcp:crm_x"
    assert noted[0][:3] == ("tools.policy", "mcp_server", "blocked")
    assert watch.judge(Action("mcp__crm__read", {})) is None


# On the server


async def report(gate: Gate, *servers: dict[str, Any], key: str = "") -> httpx.Response:
    headers = {"x-evokai-key": key or gate.key}
    state = {"state": {"computer": "c" * 32, "version": "0.24.0", "system": "linux"}}
    r = await gate.env.client.post("/agent/gw/desktop/activity", json=state, headers=headers)
    assert r.status_code == 200, r.text
    body = {"computer": "c" * 32, "servers": list(servers)}
    return await gate.env.client.post("/agent/gw/desktop/mcp", json=body, headers=headers)


CRM = {"tool": "codex", "name": "crm", "kind": "remote", "target": "crm.example.com"}


async def listed(env: Env, headers: dict[str, str] | None = None) -> dict[str, Any]:
    r = await env.client.get("/agent/v1/admin/ai-use/mcp-servers", headers=headers or OP)
    assert r.status_code == 200, r.text
    return r.json()


async def test_the_list_is_off_until_an_owner_turns_it_on(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    assert (await report(gate, CRM)).json() == {"servers": 0}
    seen = await listed(env)
    assert seen["servers"] == [] and seen["gateways"][0]["inventory"] is False
    rules_ = (await env.client.get("/agent/gw/desktop/rules", headers=gate.headers())).json()
    assert "mcp" not in rules_


async def test_a_server_is_seen_decided_and_forgotten(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    url = f"{GW}/{gate.id}/mcp"
    r = await env.client.patch(url, json={"inventory": True, "new": "review"}, headers=OP)
    assert r.status_code == 200, r.text
    odd = {**CRM, "target": "crm.example.com/path?key=1"}
    assert (await report(gate, CRM, CRM, odd, {**CRM, "tool": "nope"})).json() == {"servers": 1}
    (row,) = (await listed(env))["servers"]
    assert (row["key"], row["names"], row["tools"]) == (
        "remote:crm.example.com",
        ["crm"],
        ["codex"],
    )
    assert (row["decision"], row["decided"], row["computers"]) == ("review", False, 1)
    body = {"rules": {row["key"]: "block"}}
    assert (await env.client.patch(url, json=body, headers=OP)).json()["rules"] == body["rules"]
    said = (await env.client.get("/agent/gw/desktop/rules", headers=gate.headers())).json()["mcp"]
    assert said == {"inventory": True, "new": "review", "rules": body["rules"]}
    await report(gate, {**CRM, "state": "blocked"})
    (row,) = (await listed(env))["servers"]
    assert (row["decision"], row["decided"], row["blocked"]) == ("block", True, 1)
    await report(gate)  # it is gone: the day it was last seen stays
    (row,) = (await listed(env))["servers"]
    assert (row["computers"], row["blocked"]) == (0, 0)
    audit = (await env.client.get("/agent/v1/console/audit?action=gateway.mcp", headers=OP)).json()
    assert audit["items"][0]["after"]["rules"] == body["rules"]
    await env.client.patch(url, json={"inventory": False}, headers=OP)
    assert await env.svc.store.mcp_seen.listed([gate.id]) == []


async def test_who_may_not(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    url = f"{GW}/{gate.id}/mcp"
    assert (await env.client.patch(url, json={"inventory": True})).status_code == 401
    r = await env.client.patch(url, json={"rules": {"local:x": "block"}}, headers=OP)
    assert r.status_code == 400
    await env.client.patch(url, json={"inventory": True}, headers=OP)
    # Another person's key does not write on this computer.
    r = await env.client.post(f"{GW}/{gate.id}/people", json={"label": "Bob"}, headers=OP)
    await report(gate, CRM)
    body = {"computer": "c" * 32, "servers": []}
    r = await env.client.post(
        "/agent/gw/desktop/mcp", json=body, headers={"x-evokai-key": r.json()["key"]}
    )
    assert r.json() == {"servers": 0}
    assert (await listed(env))["servers"][0]["computers"] == 1


async def test_a_persons_servers_are_exported_and_erased(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    await env.client.patch(f"{GW}/{gate.id}/mcp", json={"inventory": True}, headers=OP)
    await report(gate, CRM)
    body = {"key_id": gate.key_id}
    r = await env.client.post(f"{GW}/{gate.id}/privacy/export", json=body, headers=OP)
    assert r.json()["mcpServers"][0]["target"] == "crm.example.com"
    await env.client.post(f"{GW}/{gate.id}/privacy/erase", json=body, headers=OP)
    assert await env.svc.store.mcp_seen.listed([gate.id]) == []


def test_the_key_of_a_server() -> None:
    assert key_of("remote", "whatever", "a.example.com") == "remote:a.example.com"
    assert key_of("local", "Docs", "NPX") == "local:npx:docs"


def test_decisions_that_cannot_be_read_never_lift_a_block() -> None:
    key, other = "remote:mcp.example.com", "local:npx:files"
    stored = {"inventory": True, "new": "allow", "rules": {key: "block", other: "later"}}
    kept = of({"mcp": stored})  # a decision of a newer version
    assert kept.inventory and kept.of(key) == "block" and kept.of(other) == "block"
    assert kept.of("remote:else.example.com") == "allow"  # what is readable still holds
    for broken in (
        {**stored, "new": "later", "rules": {}},
        {**stored, "rules": {"not a server": "block"}},
        {**stored, "rules": ["block"]},
        {**stored, "rules": {f"remote:h{n}.example.com": "allow" for n in range(MAX_RULES + 1)}},
        "text",
    ):
        assert of({"mcp": broken}).inventory and of({"mcp": broken}).new == "block", broken
    assert not of({"mcp": {"rules": ["block"]}}).inventory  # nothing is read unless asked
    assert of(None) == of({}) == Decisions()
