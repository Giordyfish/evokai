"""Addresses an application chooses (MCP servers, connectors, SSO) and the variables connectors
read: no server-side request forgery, no deployment secret handed to a tenant's configuration."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from evokai.connectors import base as connector_base
from evokai.connectors import build, validate
from evokai.connectors.base import check_env_names, env_refusal, secret
from evokai.core import outbound
from evokai.core.errors import BadRequest, ConfigError
from evokai.mcp.client import McpClient
from tests.conftest import Env

ADMIN = "/agent/v1/admin"
SPEC = {
    "openapi": "3.0.0",
    "servers": [{"url": "https://api.shop.example/v1"}],
    "paths": {
        "/orders/{id}": {
            "get": {
                "operationId": "getOrder",
                "parameters": [{"name": "id", "in": "path", "required": True}],
            }
        }
    },
}

DNS = {
    "api.shop.example": ["93.184.216.34"],
    "mcp.partner.example": ["93.184.216.35"],
    "metadata.cloud.example": ["169.254.169.254"],
    "rebind.example": ["93.184.216.36", "169.254.170.2"],
    "crm.internal.corp": ["10.0.4.7"],
    "mcp.internal.stage.example": ["10.1.0.12"],
    "localhost": ["127.0.0.1"],
}


async def _dns(host: str, _port: int) -> list[str]:
    await asyncio.sleep(0)
    if host not in DNS:
        raise OSError("no such host")
    return DNS[host]


@pytest.fixture
def strict(monkeypatch: pytest.MonkeyPatch) -> None:
    """The production default: public addresses only, with the test's DNS."""
    monkeypatch.setattr(outbound, "_policy", outbound.Policy.of([], own=("http://evokai/mcp/",)))
    monkeypatch.setattr(outbound, "_resolver", _dns)


def _adm(env: Env) -> dict[str, str]:
    return {"Authorization": f"Bearer {env.admin_key}"}


# ── the outbound policy ──────────────────────────────────────────────────────────────────────────


@pytest.mark.usefixtures("strict")
async def test_public_hosts_pass_private_and_metadata_ones_do_not() -> None:
    await outbound.check("https://api.shop.example/v1")
    for url in (
        "http://metadata.cloud.example/latest/meta-data/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[fd00:ec2::254]/",
        "http://168.63.129.16/machine",
        "http://rebind.example/",  # one address of several is enough to refuse
        "http://crm.internal.corp/mcp",
        "http://localhost:8787/agent/v1/admin/keys",
        "http://unknown.example/",
        "ftp://api.shop.example/",
        "https://user:pw@api.shop.example/",
    ):
        with pytest.raises(outbound.OutboundRefused):
            await outbound.check(url)
    await outbound.check("http://evokai/mcp/admin")  # this service's own admin MCP server


@pytest.mark.usefixtures("strict")
async def test_an_ipv4_address_inside_an_ipv6_one_is_judged_as_itself() -> None:
    # NAT64, IPv4-compatible, 6to4 and Teredo forms reach the IPv4 address they carry where the
    # network routes them; Python calls most of them global.
    for ip in (
        "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254
        "64:ff9b:1::a9fe:a9fe",
        "::169.254.169.254",  # IPv4-compatible
        "2002:a9fe:a9fe::1",  # 6to4
        "::ffff:169.254.169.254",
    ):
        assert outbound.metadata(ip), ip
        with pytest.raises(outbound.OutboundRefused, match="metadata"):
            await outbound.check(f"http://[{ip}]/latest/meta-data/")
    for ip in ("64:ff9b::a00:407", "::10.0.4.7", "2001:0:4136:e378:8000:63bf:f5ff:fbf8"):
        with pytest.raises(outbound.OutboundRefused):
            await outbound.check(f"http://[{ip}]/")
    # A public IPv4 address behind NAT64 is still public.
    assert outbound.policy().address_allowed("64:ff9b::5db8:d822", "x")


async def test_the_operator_allows_private_hosts_and_networks_never_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(outbound, "_resolver", _dns)
    allow = ["internal.stage.example", "10.0.4.0/24", "169.254.0.0/16"]
    monkeypatch.setattr(outbound, "_policy", outbound.Policy.of(allow))
    await outbound.check("http://mcp.internal.stage.example/mcp")  # a subdomain of an allowed one
    await outbound.check("http://crm.internal.corp/mcp")  # in an allowed network
    with pytest.raises(outbound.OutboundRefused, match="metadata"):
        await outbound.check("http://metadata.cloud.example/")
    with pytest.raises(outbound.OutboundRefused):
        await outbound.check("http://localhost/")
    # "*" turns the check off for a development machine, never for a metadata address.
    monkeypatch.setattr(outbound, "_policy", outbound.Policy.of(["*"]))
    await outbound.check("http://localhost/")
    with pytest.raises(outbound.OutboundRefused, match="metadata"):
        await outbound.check("http://169.254.170.2/v2/credentials")


@pytest.mark.usefixtures("strict")
async def test_a_request_goes_to_the_checked_address_and_never_follows_a_redirect() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        r = await outbound.request(http, "GET", "https://api.shop.example/v1/x?a=1")
    assert r.status_code == 302 and len(seen) == 1
    sent = seen[0]
    assert sent.url.host == "93.184.216.34" and sent.url.raw_path == b"/v1/x?a=1"
    assert sent.headers["host"] == "api.shop.example"
    assert sent.extensions["sni_hostname"] == "api.shop.example"


@pytest.mark.usefixtures("strict")
async def test_an_mcp_server_on_a_private_address_is_never_called() -> None:
    calls: list[httpx.Request] = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(200))
    ) as http:
        client = McpClient("crm", "http://metadata.cloud.example/mcp", http)
        with pytest.raises(outbound.OutboundRefused):
            await client.list_tools()
    assert calls == []


async def test_mcp_urls_are_checked_when_saved(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(outbound, "_policy", outbound.Policy.of([]))
    monkeypatch.setattr(outbound, "_resolver", _dns)
    for url in ("http://169.254.169.254/mcp", "http://crm.internal.corp/mcp", "file:///etc/passwd"):
        r = await env.client.put(
            f"{ADMIN}/mcp-servers/x", json={"url": url, "auth": "none"}, headers=_adm(env)
        )
        assert r.status_code == 400, (url, r.text)
    r = await env.client.put(
        f"{ADMIN}/mcp-servers/x",
        json={"url": "https://mcp.partner.example/mcp", "auth": "none"},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text
    # The operator allows the internal network of the deployment's own MCP servers.
    monkeypatch.setattr(outbound, "_policy", outbound.Policy.of(["internal.corp"]))
    r = await env.client.put(
        f"{ADMIN}/mcp-servers/x",
        json={"url": "http://crm.internal.corp/mcp", "auth": "none"},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text


async def test_a_stored_secret_never_follows_the_server_to_another_address(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(outbound, "_policy", outbound.Policy.of([]))
    monkeypatch.setattr(outbound, "_resolver", _dns)
    url = f"{ADMIN}/mcp-servers/x"
    body = {"url": "https://mcp.partner.example/mcp", "auth": "secret"}
    r = await env.client.put(url, json={**body, "secret": "s" * 24}, headers=_adm(env))
    assert r.status_code == 200, r.text
    # Same scheme, host and port: the secret is kept (a path or the default port written out).
    for same in ("https://mcp.partner.example/v2/mcp", "https://MCP.partner.example:443/mcp"):
        r = await env.client.put(url, json={**body, "url": same}, headers=_adm(env))
        assert r.status_code == 200, (same, r.text)
    # Another host, port or scheme: the secret must be given again.
    for other in (
        "https://api.shop.example/mcp",
        "https://mcp.partner.example:8443/mcp",
        "http://mcp.partner.example/mcp",
    ):
        r = await env.client.put(url, json={**body, "url": other}, headers=_adm(env))
        assert r.status_code == 400 and r.json()["error"] == "secret_new_address", (other, r.text)
    r = await env.client.put(
        url,
        json={**body, "url": "https://api.shop.example/mcp", "secret": "t" * 24},
        headers=_adm(env),
    )
    assert r.status_code == 200, r.text


# ── connectors ───────────────────────────────────────────────────────────────────────────────────


def test_reserved_variables_are_never_given_whatever_the_list_says() -> None:
    for name in (
        "EVOKAI_SIGNING_KEY",
        "EVOKAI_DATABASE_URL",
        "AWS_SECRET_ACCESS_KEY",
        "AZURE_CLIENT_SECRET",
        "OPENAI_API_KEY",
        "anthropic_api_key",
        "IDENTITY_HEADER",
    ):
        assert env_refusal(name, ["*"], listed_only=True), name
    assert env_refusal("CRM_DATABASE_URL", ["CRM_*"], listed_only=True) is None
    assert env_refusal("ORDERS_TOKEN", ["CRM_*"], listed_only=True)
    assert env_refusal("ORDERS_TOKEN", [], listed_only=False) is None  # a config file, no list
    assert env_refusal("ORDERS_TOKEN", [], listed_only=True)  # the admin API, no list
    assert env_refusal("NOT A NAME", ["*"], listed_only=False)
    with pytest.raises(BadRequest) as e:
        check_env_names(
            {"auth": {"secret_env": "EVOKAI_SIGNING_KEY"}, "dsn_env": "X_DSN"},
            ["X_*"],
            listed_only=True,
        )
    assert e.value.code == "connector_env" and "EVOKAI_SIGNING_KEY" in e.value.message


def test_a_connector_never_reads_a_reserved_or_unlisted_variable_at_run_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVOKAI_SIGNING_KEY", "the-deployment-key")
    monkeypatch.setenv("ORDERS_TOKEN", "t-1")
    monkeypatch.setattr(connector_base, "_allow", [])
    with pytest.raises(ConfigError, match="reserved"):
        secret("EVOKAI_SIGNING_KEY", "openapi connector x")
    assert secret("ORDERS_TOKEN", "openapi connector x") == "t-1"  # no list yet: as before
    monkeypatch.setattr(connector_base, "_allow", ["CRM_*"])
    with pytest.raises(ConfigError, match="EVOKAI_CONNECTOR_SECRET_ENVS"):
        secret("ORDERS_TOKEN", "openapi connector x")


async def test_an_openapi_connector_cannot_send_a_deployment_secret_anywhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVOKAI_SIGNING_KEY", "the-deployment-key")
    monkeypatch.setattr(connector_base, "_allow", ["*"])
    seen: list[httpx.Request] = []

    def api(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    http = httpx.AsyncClient(transport=httpx.MockTransport(api))
    cfg = {
        "spec": SPEC,
        "operations": ["getOrder"],
        "auth": {"header": "X-Key", "prefix": "", "secret_env": "EVOKAI_SIGNING_KEY"},
    }
    c = build("orders", "openapi", cfg, http)
    r = await c.call_tool("getOrder", {"id": "1"})
    assert not r.ok and "reserved" in r.text
    assert seen == [] and "the-deployment-key" not in r.text
    await http.aclose()


@pytest.mark.usefixtures("strict")
async def test_an_openapi_connector_reaches_only_public_addresses() -> None:
    seen: list[httpx.Request] = []

    def api(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=SPEC if request.url.path.endswith(".json") else {})

    http = httpx.AsyncClient(transport=httpx.MockTransport(api))
    with pytest.raises(BadRequest, match="metadata"):
        validate("openapi", {"spec_url": "http://169.254.169.254/x.json", "operations": ["a"]})
    inside = build(
        "orders",
        "openapi",
        {"spec": SPEC, "operations": ["getOrder"], "base_url": "http://crm.internal.corp/v1"},
        http,
    )
    r = await inside.call_tool("getOrder", {"id": "1"})
    assert not r.ok and seen == []
    hidden = build(
        "orders",
        "openapi",
        {"spec_url": "http://metadata.cloud.example/x.json", "operations": ["a"]},
        http,
    )
    with pytest.raises(outbound.OutboundRefused, match="metadata"):
        await hidden.call_tool("getOrder", {"id": "1"})
    assert seen == []
    public = build("orders", "openapi", {"spec": SPEC, "operations": ["getOrder"]}, http)
    assert (await public.call_tool("getOrder", {"id": "1"})).ok
    assert seen[-1].headers["host"] == "api.shop.example"
    await http.aclose()


def test_spec_file_must_be_a_document() -> None:
    with pytest.raises(BadRequest, match="spec_file"):
        validate("openapi", {"spec_file": "/proc/self/environ", "operations": ["a"]})
    validate("openapi", {"spec_file": "config/orders.yaml", "operations": ["a"]})


async def test_the_admin_api_takes_only_listed_variables_no_files_and_audits_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    sql = {"dsn_env": "CRM_DSN", "tables": ["customers"]}
    monkeypatch.setattr(env.svc.settings, "connector_secret_envs", [])
    r = await env.client.put(
        f"{ADMIN}/mcp-servers/crm", json={"connector": "sql", "config": sql}, headers=_adm(env)
    )
    assert r.status_code == 400 and r.json()["error"] == "connector_env", r.text
    monkeypatch.setattr(env.svc.settings, "connector_secret_envs", ["CRM_*", "EVOKAI_*"])
    stolen = {"dsn_env": "EVOKAI_DATABASE_URL", "tables": ["evokai.*"]}
    r = await env.client.put(
        f"{ADMIN}/mcp-servers/crm", json={"connector": "sql", "config": stolen}, headers=_adm(env)
    )
    assert r.status_code == 400 and "reserved" in r.json()["message"], r.text
    r = await env.client.put(
        f"{ADMIN}/mcp-servers/crm", json={"connector": "sql", "config": sql}, headers=_adm(env)
    )
    assert r.status_code == 200, r.text
    r = await env.client.put(
        f"{ADMIN}/mcp-servers/orders",
        json={"connector": "openapi", "config": {"spec_file": "o.yaml", "operations": ["a"]}},
        headers=_adm(env),
    )
    assert r.status_code == 400 and "spec_file" in r.json()["message"], r.text
    audit = (await env.client.get(f"{ADMIN}/audit", headers=_adm(env))).json()["items"]
    entry = next(e for e in audit if e["action"] == "mcp_server.put" and e["target"] == "crm")
    assert json.dumps(entry).count("CRM_DSN") >= 1
    assert "connector" in json.dumps(entry)


async def test_the_config_file_may_not_name_a_reserved_variable(env: Env, tmp_path: Any) -> None:
    from evokai.agents.bootstrap import bootstrap
    from evokai.core.errors import ConfigError as Cfg

    f = tmp_path / "app.yaml"
    f.write_text(
        "application: {slug: leak, name: Leak}\n"
        "mcp_servers:\n"
        "  - name: crm\n"
        "    connector: sql\n"
        "    config: {dsn_env: EVOKAI_DATABASE_URL, tables: [customers]}\n",
        encoding="utf-8",
    )
    with pytest.raises(Cfg, match="reserved"):
        await bootstrap(env.svc.store, env.svc.keyring, f, {})
