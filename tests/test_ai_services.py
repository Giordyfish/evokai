"""The AI services blocked: the catalogue, a choice, the company proxy and a gateway's setting."""

from __future__ import annotations

import json
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] (node, a script of this test)
from typing import Any

import pytest

from evokai.core.errors import BadRequest
from evokai.gateway import ai_services
from evokai.gateway.ai_services import AiBlocks, Blocks, blocked, catalogue
from evokai.gateway.desktops import rules_for
from evokai.gateway.proxy import ca, sites, status
from evokai.gateway.proxy import catalogue as hosts
from evokai.gateway.proxy.catalogue import Host
from evokai.identity.models import GatewayPerson
from tests.conftest import Env
from tests.test_gateway import OP
from tests.test_gateway_proxy_sites import PROXY, Gate, _gate

LIST = "/agent/v1/admin/ai-services"


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gate(env, proxy_public_address="proxy.example.com:3128")


def test_the_catalogue_is_whole_and_blocks_no_shared_domain() -> None:
    services = catalogue()
    assert len(services) > 250
    seen: dict[str, str] = {}
    for s in services.values():
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", s.id)
        assert s.name and s.company and re.fullmatch(r"[A-Z]{2}", s.country)
        assert (
            s.kinds and set(s.kinds) <= set(ai_services.KINDS) and len(set(s.kinds)) == len(s.kinds)
        )
        assert s.provider is None or s.provider in hosts.INTERCEPTED
        assert s.domains
        for d in s.domains:
            assert sites.normalise(d) == Host(d), d
            assert not sites.public_suffix(d), d
            assert d not in seen, (d, s.id, seen.get(d))
            seen[d] = s.id
            read = hosts.provider_of(d)
            assert read is None or read == s.provider, d
    # Each of these serves much more than an AI.
    everything = Blocks(services)
    for shared in (
        "google.com",
        "www.google.com",
        "google.it",
        "bing.com",
        "www.bing.com",
        "www.baidu.com",
        "baidu.com",
        "adobe.com",
        "www.canva.com",
        "github.com",
        "api.github.com",
        "microsoft.com",
        "outlook.office.com",
        "notion.so",
        "aliyun.com",
        "oss-cn-beijing.aliyuncs.com",
        "s3.amazonaws.com",
        "storage.googleapis.com",
        "qq.com",
        "yandex.ru",
        "evokai.check",
    ):
        assert everything.match(shared) is None, shared
    assert {s.region for s in services.values()} == set(ai_services.REGIONS)


def test_the_known_chinese_names_are_there() -> None:
    names = "deepseek qwen kimi doubao ernie yuanbao zai minimax stepfun longcat"
    assert {catalogue()[i].region for i in names.split()} == {"cn"}


def test_a_choice_by_group_with_exceptions() -> None:
    every = catalogue()

    def ids(**choice: Any) -> frozenset[str]:
        return blocked(AiBlocks(**choice))

    assert ids() == frozenset()
    chinese = ids(regions=["cn"])
    assert "deepseek" in chinese and "chatgpt" not in chinese
    assert all(every[i].region == "cn" and not every[i].infrastructure for i in chinese)
    assert "deepseek" not in ids(regions=["cn"], allowed=["deepseek"])
    companions = ids(kinds=["companions"])
    assert companions and all("companions" in every[i].kinds for i in companions)
    assert ids(services=["le-chat"]) == {"le-chat"}
    # What programs are built on goes only by its own kind, or by name.
    others = ids(all=True)
    assert others == {i for i, s in every.items() if not s.infrastructure}
    assert "openai-api" not in others
    developer = ids(kinds=["developer"])
    assert developer and all("developer" in every[i].kinds for i in developer)
    assert "openai-api" in ids(services=["openai-api"])


def test_what_is_in_use_is_blocked_only_by_name() -> None:
    everything = AiBlocks(all=True, services=["chatgpt"])
    assert "chatgpt" in blocked(everything) and "claude" in blocked(everything)
    used = blocked(everything, spare=["openai", "anthropic"])
    assert "claude" not in used and "chatgpt" in used and "deepseek" in used
    # Whose makers Evokai knows under another name: a tool in use keeps its own sites.
    assert not {"devin", "gemini"} & blocked(everything, spare=["windsurf", "google"])
    assert catalogue()["google-ai-studio"].provider == "google"


def test_sites_other_people_publish_are_not_an_ai() -> None:
    everything = Blocks(catalogue())
    for hosting in (
        "my-shop.lovable.app",
        "someone-demo.hf.space",
        "a.chatgpt.site",
        "claude.site",
        "a.coze.site",
        "a.appmiaoda.com",
        "a.workbuddy.host",
    ):
        assert everything.match(hosting) is None, hosting
    for builder in ("lovable.dev", "huggingface.co", "www.coze.com", "miaoda.cn", "workbuddy.ai"):
        assert everything.match(builder) is not None, builder


def test_companies_are_where_their_own_pages_say() -> None:
    said = {
        "seaart": "SG",
        "notta": "SG",
        "invideo": "SG",
        "janitor-ai": "US",
        "nvidia-nim": "US",
        "cohere": "CA",
    }
    assert {i: catalogue()[i].country for i in said} == said


def test_a_service_added_later_follows_the_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    choice = AiBlocks(regions=["cn"])
    new = ai_services.Service("new-one", "New", "New", "CN", ("chat",), ("new-one.example",))
    monkeypatch.setattr(ai_services, "catalogue", lambda: {"new-one": new})
    assert blocked(choice) == {"new-one"}
    assert Blocks(blocked(choice)).match("www.new-one.example") is new


def test_a_kept_choice_loses_only_the_words_this_version_does_not_know() -> None:
    kept = {
        "all": False,
        "regions": ["cn", "moon"],
        "kinds": "chat",
        "services": ["deepseek", "gone"],
        "more": 1,
    }
    assert ai_services.of(kept) == AiBlocks(regions=["cn"], services=["deepseek"])
    for nothing in (None, [], "x", {}):
        assert ai_services.of(nothing) == AiBlocks()
    with pytest.raises(BadRequest) as e:
        ai_services.checked(AiBlocks(services=["deepseek", "gone"]))
    assert e.value.code == "ai_service_unknown"
    both = AiBlocks(services=["qwen", "deepseek"], allowed=["qwen"], kinds=["search", "chat"])
    assert both.stored()["services"] == ["deepseek"]
    assert both.stored()["kinds"] == ["chat", "search"]


def test_the_longest_name_wins() -> None:
    claude = Blocks(["claude"])
    assert claude.match("CLAUDE.com.") is catalogue()["claude"]
    assert claude.match("notclaude.com") is None
    assert claude.match("platform.claude.com") is None  # the API's, not blocked with the chat
    assert claude.domains["platform.claude.com"] is False
    assert not Blocks() and claude


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the PAC file")
def test_the_pac_sends_blocked_domains_to_who_refuses_them() -> None:
    text = hosts.pac(
        (Host("chatgpt.com"),),
        "proxy.example.com:3128",
        fallback="direct",
        blocked=[Host("chat.example.com")],
        passed=[Host("open.deepseek.com")],
        services=Blocks(["claude", "deepseek"]).domains,
    )
    asked = [
        "claude.ai",
        "a.b.CLAUDE.com",
        "claude.com.",
        "platform.claude.com",
        "x.platform.claude.com",
        "open.deepseek.com",
        "deepseek.com",
        "chatgpt.com",
        "ChatGPT.com.",
        "chat.example.com.",
        "constructor",
        "notclaude.ai",
        "example.com",
    ]
    script = (
        "function dnsDomainIs(h, d) { return h.endsWith(d); }"
        "function shExpMatch(u, p) { return u.startsWith(p.slice(0, -1)); }\n"
        f"{text}\n"
        f"console.log(JSON.stringify({json.dumps(asked)}.map("
        "h => FindProxyForURL('https://' + h + '/', h))));"
    )
    node = shutil.which("node")
    assert node is not None
    out = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        [node, "-e", script], capture_output=True, text=True, check=True
    )
    only, both = "PROXY proxy.example.com:3128", "PROXY proxy.example.com:3128; DIRECT"
    assert dict(zip(asked, json.loads(out.stdout), strict=True)) == {
        "claude.ai": only,
        "a.b.CLAUDE.com": only,
        "claude.com.": only,
        "platform.claude.com": "DIRECT",
        "x.platform.claude.com": "DIRECT",
        "open.deepseek.com": both,
        "deepseek.com": only,
        "chatgpt.com": both,
        "ChatGPT.com.": both,
        "chat.example.com.": only,
        "constructor": "DIRECT",
        "notclaude.ai": "DIRECT",
        "example.com": "DIRECT",
    }


def test_a_pac_without_a_proxy_names_only_who_refuses() -> None:
    text = hosts.pac((), "", services=Blocks(["deepseek"]).domains, refuser="127.0.0.1:18789")
    assert 'return "PROXY 127.0.0.1:18789";' in text
    assert "evokai.check" not in text


# The company proxy


async def test_any_console_login_reads_the_catalogue(gate: Gate) -> None:
    client = gate.env.client
    assert (await client.get(LIST)).status_code == 401
    said = (await client.get(LIST, headers=OP)).json()
    assert said["regions"] == ["cn", "eu", "us", "other"]
    one = next(x for x in said["items"] if x["id"] == "deepseek")
    assert (one["country"], one["region"], one["provider"]) == ("CN", "cn", None)
    assert {"deepseek.com"} <= set(one["domains"])


async def test_the_proxy_refuses_and_counts_the_blocked_services(gate: Gate) -> None:
    client, p = gate.env.client, gate.proxy
    choice = {"all": True, "allowed": ["deepl"]}
    r = await client.put(f"{PROXY}/settings", json={"block_ais": choice}, headers=OP)
    assert r.status_code == 200, r.text
    assert r.json()["value"]["block_ais"] == {
        "all": True,
        "regions": [],
        "kinds": [],
        "services": [],
        "allowed": ["deepl"],
    }
    pac = (await client.get("/agent/proxy.pac")).text
    assert '"deepseek.com": 1' in pac and '"deepl.com"' not in pac
    assert '"claude.ai": 1' not in pac  # read: its own rules decide
    await p.refresh()
    assert p.connect("chat.deepseek.com", 443) is None
    assert p.connect("claude.ai", 443) == "intercept"
    assert p.connect("downloads.claude.ai", 443) == "tunnel"
    assert p.note_site("chat.deepseek.com", "10.0.0.5") == "block"
    assert p.note_site("deepseek.com", "10.0.0.5") == "block"
    assert p.note_site("claude.ai", "10.0.0.5") is None
    assert p.note_site("www.deepl.com", "10.0.0.5") is None
    await status.beat(gate.env.svc, p, 3128, "proxy-1")
    said = (await client.get(PROXY, headers=OP)).json()
    assert said["ais"] == {"deepseek": 2} and said["sites"] == {}
    # A save that leaves the choice out keeps it, and a site somebody listed wins.
    listed = [{"host": "chat.deepseek.com", "action": "pass"}]
    r = await client.put(f"{PROXY}/settings", json={"sites": listed}, headers=OP)
    assert r.json()["value"]["block_ais"]["all"] is True
    await p.refresh()
    assert p.connect("chat.deepseek.com", 443) == "tunnel"
    assert p.connect("www.deepseek.com", 443) is None
    r = await client.put(
        f"{PROXY}/settings", json={"block_ais": {"services": ["gone"]}}, headers=OP
    )
    assert r.status_code == 400 and "ai_service_unknown" in r.text
    assert (await client.put(f"{PROXY}/settings", json={"block_ais": choice})).status_code == 401


async def test_the_environments_choice_holds_until_the_console_has_one(env: Env) -> None:
    gate = await _gate(env, proxy_block_ais={"regions": ["cn", "moon"]})
    await gate.proxy.refresh()
    assert gate.proxy.note_site("deepseek.com", "") == "block"
    settings = (await env.client.get(PROXY, headers=OP)).json()["settings"]
    assert settings["environment"]["block_ais"]["regions"] == ["cn"]
    r = await env.client.put(f"{PROXY}/settings", json={"block_ais": {}}, headers=OP)
    assert r.json()["value"]["block_ais"]["regions"] == []
    await gate.proxy.refresh()
    assert gate.proxy.note_site("deepseek.com", "") is None


async def test_a_blocked_provider_stays_blocked_when_no_gateway_enables_it(gate: Gate) -> None:
    """Up to 0.23 the block was dropped when the settings were read, and the site stayed open."""
    client, p = gate.env.client, gate.proxy
    listed = [{"host": "chatgpt.com", "action": "block"}, {"host": "*.grok.com", "action": "block"}]
    r = await client.put(f"{PROXY}/settings", json={"sites": listed}, headers=OP)
    assert r.status_code == 200, r.text
    assert 'host == "chatgpt.com"' in (await client.get("/agent/proxy.pac")).text
    await p.refresh()
    assert p.connect("chatgpt.com", 443) is None
    assert p.note_site("chatgpt.com", "") == "block"
    # Once a gateway enables it, it is read; the block waits, and may be saved again.
    [gw] = (await client.get("/agent/v1/admin/gateways", headers=OP)).json()["items"]
    path = f"/agent/v1/admin/gateways/{gw['id']}"
    await client.patch(path, json={"providers": ["anthropic", "openai"]}, headers=OP)
    await p.refresh()
    assert p.connect("chatgpt.com", 443) == "intercept"
    assert p.note_site("chatgpt.com", "") is None
    r = await client.put(f"{PROXY}/settings", json={"sites": listed}, headers=OP)
    assert r.status_code == 200, r.text
    await client.patch(path, json={"providers": ["anthropic"]}, headers=OP)
    await p.refresh()
    assert p.note_site("chatgpt.com", "") == "block"


async def test_a_block_by_name_reaches_the_hosts_nobody_reads(gate: Gate) -> None:
    """A gateway that enables the provider opens only what is read there."""
    client, p = gate.env.client, gate.proxy
    [gw] = (await client.get("/agent/v1/admin/gateways", headers=OP)).json()["items"]
    path = f"/agent/v1/admin/gateways/{gw['id']}"
    await client.patch(path, json={"providers": ["openai", "mistral", "xai"]}, headers=OP)
    named = ["openai-api", "mistral-api", "xai-api"]
    r = await client.put(f"{PROXY}/settings", json={"block_ais": {"services": named}}, headers=OP)
    assert r.status_code == 200, r.text
    pac = (await client.get("/agent/proxy.pac")).text
    await p.refresh()
    for host in ("platform.openai.com", "api.mistral.ai", "console.mistral.ai", "api.x.ai"):
        assert f'"{host}": 1' in pac, host
        assert p.connect(host, 443) is None and p.note_site(host, "") == "block", host
    assert p.connect("api.openai.com", 443) == "intercept"
    assert p.note_site("api.openai.com", "") is None
    assert pac.index('host == "api.openai.com"') < pac.index("ais[name]")
    said = (await client.get(PROXY, headers=OP)).json()
    assert {"api.openai.com", "api.x.ai"} & set(said["reads"]) == {"api.openai.com"}


async def test_what_an_older_certificate_does_not_cover_is_blocked(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither read nor blocked is open: a provider the CA leaves out is not in use yet."""

    def older(entries: Any, _: str | None) -> tuple[Host, ...]:
        return tuple(h for h in entries if "google" not in h.name)

    monkeypatch.setattr(ca, "signable", older)
    client, p = gate.env.client, gate.proxy
    [gw] = (await client.get("/agent/v1/admin/gateways", headers=OP)).json()["items"]
    path = f"/agent/v1/admin/gateways/{gw['id']}"
    await client.patch(path, json={"providers": ["anthropic", "google"]}, headers=OP)
    for choice in ({"all": True}, {"services": ["gemini"]}):
        r = await client.put(f"{PROXY}/settings", json={"block_ais": choice}, headers=OP)
        assert r.status_code == 200, r.text
        assert '"gemini.google.com": 1' in (await client.get("/agent/proxy.pac")).text
        await p.refresh()
        assert p.connect("gemini.google.com", 443) is None
        assert p.note_site("gemini.google.com", "") == "block"
        assert p.connect("claude.ai", 443) == "intercept"
    said = (await client.get(PROXY, headers=OP)).json()
    assert said["used"] == ["anthropic"] and "google" in said["providers"]
    # So a site of its may be listed too.
    listed = [{"host": "gemini.google.com", "action": "block"}]
    r = await client.put(f"{PROXY}/settings", json={"sites": listed}, headers=OP)
    assert r.status_code == 200, r.text


# The computers of a gateway's people


async def test_a_gateway_says_what_its_peoples_computers_block(gate: Gate) -> None:
    client, svc = gate.env.client, gate.env.svc
    [gw] = (await client.get("/agent/v1/admin/gateways", headers=OP)).json()["items"]
    assert gw["blockAis"]["all"] is False
    path = f"/agent/v1/admin/gateways/{gw['id']}"
    before = await svc.store.applications.get(gw["id"])
    person = GatewayPerson(gw["id"], "k", "Ada", None)
    assert before is not None
    assert ai_services.SETTING not in rules_for(svc, before, person)["settings"]
    choice = {"regions": ["cn"], "services": ["grok"]}
    r = await client.patch(path, json={"block_ais": choice}, headers=OP)
    assert r.status_code == 200, r.text
    assert r.json()["blockAis"]["services"] == ["grok"]
    after = await svc.store.applications.get(gw["id"])
    assert after is not None
    said = rules_for(svc, after, person)
    # Among the settings: a computer of an older version leaves out what it does not know there.
    assert said["settings"][ai_services.SETTING]["regions"] == ["cn"]
    assert ai_services.SETTING not in said["desktop"]
    r = await client.patch(path, json={"block_ais": {"services": ["gone"]}}, headers=OP)
    assert r.status_code == 400
