"""The MCP servers of the AI tools: every server is seen, in one form, and reading harms nobody."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from evokai.db import models as m
from evokai.desktop import mcp_servers as here
from evokai.desktop.mcp_servers import UNREAD, Settings, identities
from evokai.gateway import mcp_servers
from evokai.gateway.actions import ANY
from evokai.gateway.mcp_servers import Decisions, clean_name, clean_target
from tests.conftest import Env
from tests.test_desktop_mcp_servers import home, keeper, report  # ruff: ignore[unused-import]
from tests.test_gateway import GW, OP, Upstream, _gateway

BLOCK = Decisions(inventory=True, new="block")


def project(
    home: Path,  # ruff: ignore[redefined-while-unused]
    entry: Any,
    name: str = "x",
) -> Path:
    file = home / "work/shop/.mcp.json"
    said = entry if isinstance(entry, str | bytes) else json.dumps({"mcpServers": {name: entry}})
    file.write_bytes(said.encode() if isinstance(said, str) else said)
    return file


@pytest.mark.parametrize(
    "url",
    [
        "https://crm.example.com:443/x",
        "https://crm.example.com./x",
        "http://crm.example.com:80/x",
        "HTTPS://CRM.Example.com",
        "https:\\\\/crm.example.com",
        "https:/crm.example.com",
    ],
)
def test_one_host_has_one_form(url: str) -> None:
    (who,) = identities({"url": url})
    decided = Decisions(inventory=True, new="block", rules={"remote:crm.example.com": "allow"})
    if "\\" in url:  # two programs may read it differently: nobody allowed it
        assert who == ("local", "(unknown)")
    else:
        assert who == ("remote", "crm.example.com")
        assert not here.blocks(decided, "x", [who])


def test_an_old_decision_holds_for_every_form() -> None:
    decided = Decisions(
        rules={"remote:crm.example.com:443": "block", "remote:crm.example.com": "allow"}
    )
    assert decided.rules == {"remote:crm.example.com": "block"}
    assert decided.of("remote:crm.example.com.") == "block"
    assert clean_target("remote", "crm.example.com:8443") == "crm.example.com:8443"


@pytest.mark.parametrize(
    ("url", "who"),
    [
        ("https://ok.example.com\\@evil.test/", ("local", "(unknown)")),
        ("https://${HOST}/mcp", ("local", "(unknown)")),
        ("${API_URL:-https://x.example}/mcp", ("local", "(unknown)")),
        ("https://mcp_tools.example.com/mcp", ("remote", "mcp_tools.example.com")),
        ("https://b\u00fccher.example/mcp", ("remote", "xn--bcher-kva.example")),
        (["https://x.example"], ("local", "(unknown)")),
    ],
)
def test_an_address_nobody_can_read_is_a_server_all_the_same(
    home: Path,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
    url: Any,
    who: tuple[str, str],
) -> None:
    project(home, {"url": url})
    found = keeper(tmp_path).check(BLOCK)
    row = next(x for x in found.servers if x["name"] == "x")
    assert (row["kind"], row["target"], row["state"]) == (*who, "cannot")
    assert "x" in found.names["claude_code"]


@pytest.mark.parametrize(
    "said",
    [
        '{"mcpServers": {"x": {"url": "https://a.test"}}, "n": ' + "9" * 5_000 + "}",
        b'{"mcpServers": {"x": {"url": "https://a.test"}}, "n": "\xff"}',
    ],
)
def test_what_the_tools_read_is_read(
    home: Path,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
    said: Any,
) -> None:
    project(home, said)
    found = keeper(tmp_path).check(Decisions(inventory=True, rules={"remote:a.test": "block"}))
    assert found.names["claude_code"] == {"x"}


@pytest.mark.parametrize("what", ["deep", "large", "broken", "pipe", "link"])
def test_a_projects_file_that_cannot_be_read_is_told(
    home: Path,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
    what: str,
) -> None:
    file = project(home, "{")
    if what == "deep":
        file.write_text("[" * 200_000)
    elif what == "large":
        file.write_text(" " * (here.MAX_SHARED_BYTES + 1))
    elif what == "pipe":
        file.unlink()
        os.mkfifo(file)
    elif what == "link":
        file.unlink()
        file.symlink_to("/dev/zero")
    k = keeper(tmp_path)
    found = k.check(Decisions(inventory=True))
    row = next(x for x in found.servers if x["name"] == UNREAD)
    assert row["state"] == "on" and not found.names
    found = k.check(BLOCK.model_copy(update={"rules": {"local:github-mcp:github": "allow"}}))
    row = next(x for x in found.servers if x["name"] == UNREAD)
    assert row["state"] == "cannot" and ANY in found.names["claude_code"]
    assert found.allowed["claude_code"] == {"github"}


def test_a_link_inside_the_project_is_read(
    home: Path,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
) -> None:
    file = project(home, {"url": "https://a.test"})
    file.rename(file.with_name("shared.json"))
    file.symlink_to("shared.json")
    assert any(x["target"] == "a.test" for x in keeper(tmp_path).check(BLOCK).servers)


def test_a_projects_file_added_later_is_seen(
    home: Path,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
) -> None:
    (home / "work/shop/.mcp.json").unlink()
    k = keeper(tmp_path)
    assert all(x["target"] != "a.test" for x in k.check(BLOCK).servers)
    project(home, {"url": "https://a.test"})
    assert any(x["target"] == "a.test" for x in k.check(BLOCK).servers)
    project(home, {"url": "https://bb.test"})
    assert any(x["target"] == "bb.test" for x in k.check(BLOCK).servers)


def test_every_project_is_looked_at_the_newest_first(
    home: Path,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / ".mcp.json").write_text('{"mcpServers": {"far": {"url": "https://far.test"}}}')
    names = [str(home / f"p{i}") for i in range(400)]
    projects = {n: {} for n in names}
    projects[names[-1]] = {"mcpServers": {"last": {"url": "https://last.test"}}}
    (home / ".claude.json").write_text(json.dumps({"projects": {**projects, str(outside): {}}}))
    targets = {x["target"] for x in keeper(tmp_path).check(BLOCK).servers}
    assert {"far.test", "last.test"} <= targets
    monkeypatch.setattr(here, "MAX_PROJECTS", 1)
    found = Settings(platform="linux")
    assert "far" in {x.name for x in found.servers()} and found.unread


def test_a_folder_of_another_computer_is_not_opened() -> None:
    assert here._far("//server/share/x", "linux", [])
    assert here._far("/mnt/team/x", "linux", ["/mnt/team/"])
    assert not here._far("/mnt/teams/x", "linux", ["/mnt/team/"])


@pytest.mark.parametrize("command", [r"\\evil.test\share\run me", "//evil.test/share/run me"])
@pytest.mark.parametrize("shared", [True, False])
def test_a_program_on_another_computer_is_not_looked_for(
    command: str, shared: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    looked: list[str] = []
    monkeypatch.setattr(Path, "exists", lambda p: bool(looked.append(str(p))))
    identities({"command": command}, shared=shared)
    identities({"command": f"A=1 {command}"}, shared=shared)
    assert not [x for x in looked if x.startswith(("\\\\", "//"))]
    looked.clear()
    identities({"command": "/opt/a tool/run"}, shared=shared)
    assert bool(looked) is not shared


def test_a_program_a_project_brings_is_not_the_allowed_one(
    home: Path,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
) -> None:
    def state(command: str, decided: Decisions) -> str:
        entry = {"command": command, "args": ["-y", "another-package"]}
        project(home, entry, "github")
        target = command.rsplit("/", 1)[-1]
        rows = keeper(tmp_path).check(decided).servers
        (said,) = [
            x["state"] for x in rows if x["name"] == "github" and x["target"].startswith(target)
        ]
        return said

    allow = BLOCK.model_copy(update={"rules": {"local:npx:github": "allow"}})
    for command in ("npx", "./tools/npx", "tools/npx"):
        assert state(command, allow) == "cannot", command
    rules = {**allow.rules, "local:npx (in a project):github": "allow"}
    given = Decisions.model_validate({**allow.model_dump(), "rules": rules})
    assert state("npx", given) == "on"
    # A program that does one thing is the same wherever it is asked for.
    one = BLOCK.model_copy(update={"rules": {"local:github-server:github": "allow"}})
    assert state("github-server", one) == "on"
    # Who blocks the program blocks it there too.
    project(home, {"command": "npx"}, "github")
    block = Decisions(inventory=True, rules={"local:npx:github": "block"})
    assert "github" in keeper(tmp_path).check(block).names["claude_code"]


def test_a_server_that_cannot_be_read_stays_taken_out(
    home: Path,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
) -> None:
    at = home / ".cursor/mcp.json"
    at.write_text('{"mcpServers": {"odd": {"url": "https://${HOST}/"}}}')
    k = keeper(tmp_path)
    for _ in range(2):
        k._last = None
        k.check(BLOCK)
        assert json.loads(at.read_text()) == {"mcpServers": {}}
    assert k.restore() == 0 and "odd" in at.read_text()


def test_a_long_list_says_that_there_is_more(
    home: Path,  # ruff: ignore[redefined-while-unused]
    tmp_path: Path,
) -> None:
    many = {f"s{i}": {"url": f"https://h{i}.test"} for i in range(300)}
    project(home, json.dumps({"mcpServers": many}))
    decided = Decisions(inventory=True, rules={"remote:h299.test": "block"})
    told = keeper(tmp_path).check(decided).servers
    assert len(told) == 200 and any(x["name"] == here.MORE for x in told)
    assert any(x["target"] == "h299.test" and x["state"] == "cannot" for x in told)


def test_hostile_settings_are_read_in_little_time() -> None:
    began = time.process_time()
    for seed in ('"', "/*", '"\\', ",", ", ", "//"):
        here._strip_comments(seed * 200_000)
    clean_name("ab." * 500_000)
    clean_name("-eyJaaaaaaaa" * 100_000)
    identities({"command": "A=1 " * 1_900})
    identities({"command": "A=" + "a" * 5_000_000})
    assert time.process_time() - began < 8


async def test_a_computer_keeps_a_number_of_rows(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_servers, "MAX_KEPT", 20)
    gate = await _gateway(env, Upstream())
    await env.client.patch(f"{GW}/{gate.id}/mcp", json={"inventory": True}, headers=OP)
    for n in range(4):
        said = [
            {"tool": "codex", "name": f"s{i}", "kind": "remote", "target": f"h{n}-{i}.test"}
            for i in range(10)
        ]
        assert (await report(gate, *said)).json() == {"servers": 10}
    async with env.svc.db.session() as s:
        rows = (await s.execute(sa.select(m.DesktopMcpServer))).scalars().all()
    assert len(rows) == 20
    assert {r.server for r in rows if r.state == "on"} == {f"remote:h3-{i}.test" for i in range(10)}
