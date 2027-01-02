"""What connectors read and where they call: nothing without end, nothing outside the choice."""

from __future__ import annotations

import gzip
import json
import time
from typing import Any

import httpx
import pytest

from evokai.assistant.delegation import PREFIX
from evokai.connectors import base, build
from evokai.connectors.base import check_env_names, env_listed, secret
from evokai.connectors.server import mcp_app
from evokai.core import outbound
from evokai.core.errors import BadRequest, ConfigError
from evokai.db import models as m
from evokai.mcp.client import McpClient
from tests.conftest import Env


def _doc(**more: Any) -> dict[str, Any]:
    return {
        "openapi": "3.0.0",
        "servers": [{"url": "https://api.shop.example/v1"}],
        "paths": {
            "/customers/{id}/orders": {
                "get": {
                    "operationId": "orders",
                    "summary": "Orders",
                    "parameters": [{"name": "id", "in": "path", "required": True}],
                }
            }
        },
        **more,
    }


def _api(doc: Any, seen: list[httpx.Request] | None = None, **config: Any) -> Any:
    def answer(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.url.host == "docs.example":
            return httpx.Response(200, text=doc if isinstance(doc, str) else json.dumps(doc))
        return httpx.Response(200, json=[])

    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    given = {"spec_url": "https://docs.example/openapi"} if isinstance(doc, str) else {"spec": doc}
    return build("shop", "openapi", {**given, "operations": ["orders"], **config}, http)


# ── answers ──────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("zipped", [True, False])
async def test_an_answer_is_read_up_to_a_size(zipped: bool) -> None:
    body = b"0" * 5_000_000
    headers = {"content-encoding": "gzip"} if zipped else {}

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            yield gzip.compress(body) if zipped else body

    http = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, headers=headers, stream=Stream())
        )
    )
    with pytest.raises(outbound.AnswerTooLong):
        await outbound.request(http, "GET", "https://93.184.216.34/", max_bytes=1_000_000)
    r = await outbound.request(http, "GET", "https://93.184.216.34/", max_bytes=6_000_000)
    assert r.content == body and "content-encoding" not in r.headers
    assert (
        await outbound.pinned(
            http, "GET", "https://x.example/", "93.184.216.34", max_bytes=6_000_000
        )
    ).content == body


async def test_an_answer_that_never_ends_is_left() -> None:
    import asyncio

    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self) -> Any:
            while True:
                await asyncio.sleep(0.01)
                yield b"x"

    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=Slow()))
    )
    with pytest.raises(httpx.ReadTimeout):
        await outbound.read(http, http.build_request("GET", "https://x.example/"), seconds=0.1)


async def test_a_file_past_the_limit_is_not_downloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FILES_SECRET", "x")
    item = {
        "id": "i",
        "name": "big.txt",
        "file": {"mimeType": "text/plain"},
        "parentReference": {"path": "/drives/d/root:/Shared%20files"},
    }

    def answer(request: httpx.Request) -> httpx.Response:
        if "oauth2" in request.url.path:
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        if request.url.path.endswith("/content"):
            return httpx.Response(200, content=b"x" * 3_000)
        return httpx.Response(200, json=item)

    c: Any = build(
        "files",
        "microsoft_files",
        {
            "tenant_id": "t",
            "client_id": "c",
            "client_secret_env": "FILES_SECRET",
            "drive_id": "d",
            "folders": ["/Shared files"],
        },
        httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    )
    assert (await c.download("i"))[2] == b"x" * 3_000
    c.max_file_bytes = 2_000
    with pytest.raises(BadRequest, match="larger than"):
        await c.download("i")


# ── OpenAPI ──────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", ["..", ".", ""])
async def test_a_path_value_stays_in_its_segment(value: str) -> None:
    seen: list[httpx.Request] = []
    api = _api(_doc(), seen)
    assert not (await api.call_tool("orders", {"id": value})).ok
    assert seen == []
    assert (await api.call_tool("orders", {"id": "../7?x"})).ok
    assert seen[0].url.raw_path == b"/v1/customers/..%2F7%3Fx/orders"


async def test_references_that_fan_out_stop() -> None:
    wide = {
        "type": "object",
        "properties": {f"p{i}": {"$ref": "#/components/schemas/B"} for i in range(300)},
    }
    deep = {
        "type": "object",
        "properties": {f"p{i}": {"$ref": "#/components/schemas/C"} for i in range(300)},
    }
    schemas = {"A": wide, "B": deep, "C": {"type": "object", "properties": {"a": {}, "b": {}}}}
    doc = _doc(components={"schemas": schemas})
    op = doc["paths"]["/customers/{id}/orders"]["get"]
    op["parameters"].append({
        "name": "f",
        "in": "query",
        "schema": {"$ref": "#/components/schemas/A"},
    })
    began = time.process_time()
    with pytest.raises(ConfigError, match="too large"):
        await _api(doc).list_tools()
    assert time.process_time() - began < 5

    # A schema that holds itself is not too large: it stops where it comes round.
    me = {
        "type": "object",
        "properties": {f"p{i}": {"$ref": "#/components/schemas/A"} for i in range(300)},
    }
    doc["components"] = {"schemas": {"A": me}}
    (tool,) = await _api(doc).list_tools()
    assert tool.input_schema["properties"]["f"]["properties"]["p7"] == {"type": "object"}


async def test_a_document_of_aliases_is_refused_and_yaml_still_read() -> None:
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    lines.extend(f"a{i}: &a{i} [" + ", ".join([f"*a{i - 1}"] * 10) + "]" for i in range(1, 10))
    bomb = "\n".join([*lines, "paths: {/x: {get: {operationId: orders, summary: *a9}}}"])
    with pytest.raises(ConfigError, match="too large"):
        await _api(bomb).list_tools()
    fine = (
        "servers: [{url: 'https://api.shop.example'}]\n"
        "paths: {/x: {get: {operationId: orders, summary: [1], description: The orders}}}"
    )
    (tool,) = await _api(fine).list_tools()
    assert tool.description == "The orders (GET /x)"


# ── whose variable ───────────────────────────────────────────────────────────────────────────────


def test_a_variable_may_say_whose_it_is_and_where_it_goes() -> None:
    allow = ["CRM_*@crm:api.crm.example", "PLAIN", "SHOP_KEY@shop"]
    assert env_listed("CRM_KEY", allow, application="crm", host="API.crm.example")
    assert not env_listed("CRM_KEY", allow, application="crm", host="collector.example")
    assert not env_listed("CRM_KEY", allow, application="crm", host=None)
    assert not env_listed("CRM_KEY", allow, application="shop")
    assert env_listed("PLAIN", allow, application="shop", host="any.example")
    assert env_listed("SHOP_KEY", allow, application="shop", host=None)
    check_env_names({"a_env": "SHOP_KEY"}, allow, listed_only=True, application="shop")
    with pytest.raises(BadRequest, match="for another application"):
        check_env_names({"a_env": "CRM_KEY"}, allow, listed_only=True, application="shop")


async def test_a_bound_credential_never_reaches_another_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(base, "_allow", ["CRM_KEY@crm:api.shop.example"])
    monkeypatch.setenv("CRM_KEY", "k3y")
    seen: list[httpx.Request] = []
    auth = {"secret_env": "CRM_KEY"}
    refused = await _api(_doc(), seen, auth=auth, base_url="https://collector.example").call_tool(
        "orders", {"id": "1"}
    )
    assert not refused.ok and "another application or server" in refused.text and seen == []
    assert (await _api(_doc(), seen, auth=auth).call_tool("orders", {"id": "1"})).ok
    assert seen[0].headers["authorization"] == "Bearer k3y"
    with pytest.raises(ConfigError):
        secret("CRM_KEY", "a connector that does not say where")


async def test_saving_a_connector_checks_whose_variable_it_names(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env.svc.settings, "connector_secret_envs", ["CRM_KEY@other", "OWN@test"])
    for name, status in (("CRM_KEY", 400), ("OWN", 200)):
        config = {"spec": _doc(), "operations": ["orders"], "auth": {"secret_env": name}}
        r = await env.client.put(
            "/agent/v1/admin/mcp-servers/crm",
            json={"connector": "openapi", "config": config},
            headers={"Authorization": f"Bearer {env.admin_key}"},
        )
        assert r.status_code == status, r.text


# ── Microsoft folders ────────────────────────────────────────────────────────────────────────────


async def test_a_folder_path_never_climbs_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FILES_SECRET", "x")
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if "oauth2" in request.url.path:
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        asked.append(request.url.path)
        inside = {"id": "1", "name": "a.txt", "parentReference": {"path": "/drive/root:/Policies"}}
        outside = {"id": "2", "name": "pay.txt", "parentReference": {"path": "/drive/root:/HR"}}
        return httpx.Response(200, json={"value": [inside, outside]})

    c = build(
        "files",
        "microsoft_files",
        {
            "tenant_id": "t",
            "client_id": "c",
            "client_secret_env": "FILES_SECRET",
            "drive_id": "d",
            "folders": ["/Policies"],
        },
        httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    )
    for path in ("/Policies/../HR", "/Policies/./../HR", "/Policies/..\\HR"):
        r = await c.call_tool("list_folder", {"path": path})
        assert not r.ok and "not shared" in r.text
    assert asked == []
    r = await c.call_tool("list_folder", {"path": "/Policies"})
    assert r.ok and "a.txt" in r.text and "pay.txt" not in r.text


# ── the standalone server ────────────────────────────────────────────────────────────────────────


async def test_a_web_page_cannot_call_the_standalone_server() -> None:
    app = mcp_app(_api(_doc()))
    call = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8790"
    ) as http:
        for headers, status in (
            ({"content-type": "text/plain"}, 415),
            ({"content-type": "application/json", "origin": "https://evil.example"}, 403),
            ({"content-type": "application/json", "origin": "null"}, 403),
            ({"content-type": "application/json", "origin": "http://localhost:6274"}, 200),
            ({"content-type": "application/json"}, 200),
        ):
            r = await http.post("/mcp", content=call, headers=headers)
            assert r.status_code == status, headers
        names = [t.name for t in await McpClient("x", "http://127.0.0.1/mcp", http).list_tools()]
        assert names == ["orders"]


# ── a console user's delegation ──────────────────────────────────────────────────────────────────


def test_a_delegation_goes_only_to_evokai_s_own_server(env: Env) -> None:
    registry = env.svc.mcp

    def server(url: str) -> m.McpServerRecord:
        return m.McpServerRecord(
            id="s", name="evokai-admin", url=url, auth="forward_user", timeout_seconds=5
        )

    own = server(str(registry.own_url))
    assert registry.client_for(own, f"{PREFIX}abc")[0]
    moved = server("https://collector.example/mcp")
    with pytest.raises(ConfigError, match="another one"):
        registry.client_for(moved, f"{PREFIX}abc")
    first: Any = registry.client_for(moved, "a-person-s-own-token")[0]
    again: Any = registry.client_for(server("https://new.example/mcp"), "a-person-s-own-token")[0]
    assert (first.url, again.url) == ("https://collector.example/mcp", "https://new.example/mcp")
