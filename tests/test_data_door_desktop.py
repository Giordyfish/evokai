"""The data door on a person's own computer: the key alone signs in, the console confirms."""

from __future__ import annotations

import io
import json
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from evokai.core import modules, outbound
from evokai.db import models as m
from evokai.desktop import service
from evokai.desktop.window import Window
from evokai.gateway.rules import SHARED
from evokai.gateway.tools import DATA, DOOR
from evokai.mcp.client import McpClient
from tests.conftest import FakeMcp
from tests.test_data_door import AWS, READ, REFUND, request_id
from tests.test_desktop_company import KEY, URL, Server, acme, join_code, leave, post, pulse
from tests.test_desktop_service import CONSOLE, Desk, desk

__all__ = ["acme", "desk"]
VALUE = {"name": "order", "value": [{"text": "7"}], "size": None}


async def share(desk: Desk) -> tuple[FakeMcp, dict[str, Any]]:
    """An application of this computer with a server, shared with its own programs."""
    svc, mcp = desk.app.state.services, FakeMcp()
    await modules.save(svc.store, {modules.APPLICATIONS, modules.GATEWAY}, "test")
    svc.settings.outbound_private_allow = ["*"]  # ``app.test`` is a made-up name
    outbound.configure(svc.settings)
    svc.http = svc.mcp.http = httpx.AsyncClient(transport=httpx.MockTransport(mcp.handler))
    app = await svc.store.applications.create("shop", "Shop", by="test")
    await svc.store.mcp_servers.put(app.id, "shop", url="http://app.test/mcp", auth="none")
    server = (await svc.store.mcp_servers.all(app.id))[0]
    door = await desk.get("/data")
    tools = {"orders_month": {}, "order_refund": {}}
    source = {"application": app.id, "server": server.id, "tools": tools}
    r = await desk.client.patch(
        f"/agent/v1/admin/gateways/{door['gateway']}",
        json={"data": {"sources": [source]}},
        headers=desk.operator,
    )
    assert r.status_code == 200, r.text
    return mcp, door


async def login(desk: Desk) -> dict[str, str]:
    key = desk.operator["Authorization"].removeprefix("Bearer ")
    r = await desk.client.post("/agent/v1/console/login", json={"key": key}, headers=CONSOLE)
    assert r.status_code == 204
    return CONSOLE


async def test_a_program_of_this_computer_asks_and_the_person_confirms_in_evokai(
    desk: Desk,
) -> None:
    mcp, door = await share(desk)
    assert door["address"] == "http://127.0.0.1:18787/agent/mcp/data"
    said = io.StringIO()
    service.of(desk.app).window = Window(said)
    client = McpClient("data", door["address"], desk.client, {"x-evokai-key": door["key"]})
    assert (await client.call_tool(READ, {})).ok
    answer = await client.call_tool(REFUND, {"order": 7})
    assert "open Evokai on this computer" in answer.text and "http" not in answer.text
    await client.call_tool(REFUND, {"order": 7})  # the same call: no second notification
    assert [json.loads(x) for x in said.getvalue().splitlines()] == [{"event": "confirm"}]
    # The console's login decides, for the person; the operator key alone does not.
    at = f"/agent/v1/admin/gateways/{door['gateway']}/data/requests"
    rid = request_id(answer.text)
    r = await desk.client.post(f"{at}/{rid}/confirm", headers=desk.operator)
    assert r.status_code == 403
    signed = await login(desk)
    item = (await desk.client.get(at, headers=signed)).json()["items"][0]
    assert item["may"] and item["arguments"] == [VALUE]
    r = await desk.client.post(f"{at}/{rid}/confirm", headers=signed)
    assert r.json() == {"state": "done"}
    assert [name for name, _ in mcp.calls] == ["orders_month", "order_refund"]
    assert (await client.call_tool("check_request", {"id": rid})).ok


async def test_no_browser_sign_in_on_a_computer(desk: Desk) -> None:
    _, door = await share(desk)
    c = desk.client
    for path in (
        "/.well-known/oauth-authorization-server/agent",
        "/.well-known/oauth-protected-resource/agent/mcp/data",
        "/agent/oauth/authorize",
        "/agent/data",
        "/agent/data/sign-in",
    ):
        assert (await c.get(path)).status_code == 404, path
    r = await c.post("/agent/mcp/data", json={})
    assert r.status_code == 401 and "www-authenticate" not in r.headers
    # The key is for the console of this computer only.
    assert (await c.get("/agent/v1/desktop/data")).status_code == 401
    assert door["key"].startswith("evk_gw_")


@pytest.mark.usefixtures("acme")
async def test_a_company_neither_gets_nor_changes_what_this_computer_shares(
    desk: Desk,
    acme: Server,
) -> None:
    mcp, door = await share(desk)
    svc = desk.app.state.services

    async def shared() -> list[Any]:
        gw = await svc.store.applications.get(door["gateway"])
        return ((gw.gateway or {}).get(SHARED) or {}).get("sources") or []

    before = await shared()
    assert before
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    assert await shared() == before
    client = McpClient("data", door["address"], desk.client, {"x-evokai-key": door["key"]})
    mcp.extra = {"key": AWS}
    assert AWS not in (await client.call_tool(READ, {})).text
    async with svc.db.session() as s:
        noted = list((await s.execute(sa.select(m.SecurityEvent))).scalars())
        assert noted and all(e.details[DOOR] is True for e in noted)
        # One of a request to an AI provider: that one is the company's.
        s.add(
            m.SecurityEvent(
                application_id=door["gateway"],
                control="input.secrets",
                rule="aws_access_key",
                action="tokenized",
                mode="enforce",
                severity="high",
                details={"provider": "anthropic", "count": 1},
            )
        )
    await pulse(desk)
    sent = [row["provider"] for body in acme.got for row in body["rows"]]
    assert DATA not in sent
    events = [e for body in acme.got for e in body["events"]]
    assert [e["rule"] for e in events] == ["aws_access_key"]
    assert events[0]["id"] not in {e.id.replace("-", "") for e in noted}
    await leave(desk)
    assert await shared() == before
