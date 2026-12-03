"""The gateway proxy as two or more replicas: shared state, heartbeats, draining, bounds, metrics.

Two ``ProxyService`` instances on one database stand for two replicas: whatever one learns, the
other must see. Behind Azure Container Apps' TCP ingress every connection comes from the
environment's Envoy, so an address stands for nobody unless ``EVOKAI_PROXY_ADDRESS_IDENTITY=on``.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from evokai.core.util import utcnow
from evokai.gateway import service as gateway_service
from evokai.gateway.proxy import identity, status
from evokai.gateway.proxy.adapters import Request
from evokai.gateway.proxy.service import ProxyService
from evokai.observability import telemetry
from tests import proxy_fixtures as fx
from tests.conftest import Env
from tests.test_gateway_proxy import OP, PROXY, Gate, _gate, cli_message, cookie, req, stack

ENVOY = "100.100.0.144"
"""What a replica sees as every PC's address behind Container Apps' TCP ingress (measured on the
stage proxy on 2026-12-02: connections came from 100.100.0.144 and 100.100.0.67)."""
KEY = identity.Key("anthropic", "credential", fx.ACCESS_TOKEN)


@pytest.fixture
async def gate(env: Env) -> Gate:
    return await _gate(env)


async def replica(gate: Gate) -> ProxyService:
    """A second proxy instance on the same database."""
    other = ProxyService(gate.env.svc)
    await other.refresh()
    return other


def bridge_upgrade(path: str = "/bridge", client: str = ENVOY) -> Request:
    return Request("GET", "bridge.claudeusercontent.com", path, [], b"", client=client)


async def bridge_frame(proxy: ProxyService, upgrade: Request, text: str = "plain file") -> Any:
    adapter = proxy.frame_adapter("bridge.claudeusercontent.com", "/bridge")
    assert adapter is not None
    return await proxy.frame(upgrade, adapter, fx.bridge_result(text))


def cowork_request(path: str | None = None) -> Request:
    return req(
        "POST",
        "claude.ai",
        path or f"/v1/code/sessions/{fx.SESSION}/events",
        fx.cowork_body("hello"),
        cookie=cookie(),
    )


async def test_a_cowork_session_learned_by_one_replica_names_the_bridge_on_another(
    gate: Gate,
) -> None:
    a, b = gate.proxy, await replica(gate)
    await gate.learn_desktop()  # Ada's session cookie, bound through replica A
    await a.session_accepted(cowork_request())
    # Replica B: a bridge naming that session is Ada's, wherever it comes from.
    ok = await bridge_frame(b, bridge_upgrade(f"/bridge?session_id={fx.SESSION}"))
    assert ok.replace is None and not ok.drop
    # A session nobody used with a known cookie names nobody: refused (block is the default).
    other = await bridge_frame(b, bridge_upgrade("/bridge?session_id=cse_nobodys0000"))
    assert other.replace is not None and b"does not recognise" in other.replace
    # Without a session and with address identity off, the envoy address stands for nobody.
    assert (await bridge_frame(b, bridge_upgrade())).replace is not None


async def test_a_session_is_bound_only_for_a_known_cookie(gate: Gate) -> None:
    # Nobody bound this cookie: using a session with it binds nothing.
    await gate.proxy.session_accepted(cowork_request())
    assert await gate.proxy.book.session(fx.SESSION) is None
    await gate.learn_desktop()
    await gate.proxy.session_accepted(cowork_request())
    found = await (await replica(gate)).book.session(fx.SESSION)
    assert found is not None and found.email == fx.EMAIL


async def test_addresses_stand_for_nobody_unless_switched_on(env: Env) -> None:
    gate = await _gate(env)
    b = await replica(gate)
    await gate.learn_cli()
    assert (await gate.send(cli_message("hello"))).verdict is None
    # Off (the default): nothing is kept by address, on either replica.
    assert await gate.proxy.book.recent("10.0.0.5", gate.proxy.clock()) == []
    assert await b.book.at_address("10.0.0.5", b.clock()) is None
    page = await b.check_page(req("GET", "evokai.check", "/"), tls=True)
    assert b"not shown here" in page.body
    assert gate.proxy.book.addresses.count() == 0
    # On: what replica A saw from an address, replica B finds (through the database).
    env.svc.settings.proxy_address_identity = "on"
    a2, b2 = ProxyService(env.svc), ProxyService(env.svc)
    await a2.refresh()
    await b2.refresh()
    seen = await a2.book.lookup(identity.anthropic_key(f"Bearer {fx.ACCESS_TOKEN}", "") or KEY)
    assert seen is not None
    await a2.book.seen("10.0.0.9", seen, a2.clock())
    found = await b2.book.at_address("10.0.0.9", b2.clock())
    assert found is not None and found.email == fx.EMAIL
    assert [x.email for x in await b2.book.recent("10.0.0.9", b2.clock())] == [fx.EMAIL]
    page = await b2.check_page(req("GET", "evokai.check", "/"), tls=True)
    assert b"a***@example.com" not in page.body  # req() comes from 10.0.0.5, not .9
    assert await b2.book.at_address("10.0.0.9", b2.clock() + 3600) is None  # 15 minutes at most


async def test_heartbeats_show_each_replica_and_forget_the_dead(gate: Gate) -> None:
    env = gate.env
    svc = env.svc
    await status.beat(svc, gate.proxy, 3128, "proxy-a", connections=3)
    await status.beat(svc, gate.proxy, 3128, "proxy-b", state=status.DRAINING, connections=1)
    await status.beat(svc, gate.proxy, 3128, "proxy-c", state=status.STOPPED)
    now = utcnow()

    async def old(name: str, ago: timedelta, sites: dict | None = None) -> None:
        value = {"at": (now - ago).isoformat(), "providers": [], "port": 3128}
        if sites is not None:
            value["sites"] = sites
        await svc.store.console_settings.put(status.HEARTBEAT_KEY + name, value, "proxy")

    await old("proxy-silent", timedelta(seconds=status.STALE_SECONDS + 5))
    await old("proxy-gone", timedelta(hours=2))
    today = now.date().isoformat()
    await old("proxy-counted", timedelta(hours=2), {today: {"x.example.com": {"block": 4}}})
    await old("proxy-ancient", timedelta(days=8), {today: {"x.example.com": {"block": 1}}})
    beats = {b["instance"]: b for b in await status.heartbeats(svc.db)}
    assert {k: (v["state"], v["running"]) for k, v in beats.items()} == {
        "proxy-a": ("running", True),
        "proxy-b": ("draining", True),
        "proxy-c": ("stopped", False),
        "proxy-silent": ("silent", False),
        "proxy-gone": ("silent", False),
        "proxy-counted": ("silent", False),
    }
    assert beats["proxy-a"]["connections"] == 3 and beats["proxy-a"]["pcs24h"] is None
    v = (await env.client.get(PROXY, headers=OP)).json()
    assert v["running"] is True
    assert {i["instance"] for i in v["instances"]} == {
        "proxy-a",
        "proxy-b",
        "proxy-c",
        "proxy-silent",
    }
    assert v["sites"] == {"x.example.com": {"block": 4}}  # a dead replica's counts still count
    # Pruning: the long gone without counts, and anything past the week.
    assert await status.prune(svc.db) == 2
    left = {b["instance"] for b in await status.heartbeats(svc.db)}
    assert "proxy-gone" not in left and "proxy-counted" in left


def test_a_dead_proxy_shows_within_half_a_minute() -> None:
    assert status.STALE_SECONDS <= 30 and status.HEARTBEAT_SECONDS * 3 <= status.STALE_SECONDS


async def test_records_beyond_the_bound_are_dropped_not_held(
    gate: Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gateway_service, "MAX_PENDING_WRITES", 2)
    gws = gate.env.svc.gateway
    release = asyncio.Event()

    async def slow() -> None:
        await release.wait()

    for _ in range(5):
        gws._later(slow())
    assert len(gws._writes) == 2 and gws.dropped == 3
    release.set()
    assert await gws.idle(5)


class FakeInstrument:
    def __init__(self) -> None:
        self.values: list[tuple[float, dict]] = []

    def add(self, value: float, attrs: dict) -> None:
        self.values.append((value, attrs))

    def record(self, value: float, attrs: dict) -> None:
        self.values.append((value, attrs))


@pytest.fixture
def metrics(monkeypatch: pytest.MonkeyPatch) -> dict[str, FakeInstrument]:
    names = ("proxy_verdicts", "proxy_refusals", "proxy_upstream_ms", "proxy_connections")
    fakes = {n: FakeInstrument() for n in names}
    monkeypatch.setattr(telemetry, "_meter_instruments", dict(fakes))
    return fakes


async def test_refusals_and_verdicts_are_counted(
    tmp_path: Path, metrics: dict[str, FakeInstrument]
) -> None:
    async with stack(tmp_path) as s, s.client() as pc:
        await s.gate.policy({"modes": {"input.secrets": "enforce"}})
        auth = {"authorization": f"Bearer {fx.ACCESS_TOKEN}", "user-agent": fx.CLI_UA}
        await pc.get("https://api.anthropic.com/api/oauth/profile", headers=auth)
        await pc.post(
            "https://api.anthropic.com/v1/messages", json=fx.messages_body("hi"), headers=auth
        )
        await pc.post(
            "https://api.anthropic.com/v1/messages",
            json=fx.messages_body(f"k {fx.SECRET}"),
            headers=auth,
        )
    outcomes = sorted(a["outcome"] for _, a in metrics["proxy_verdicts"].values)
    assert outcomes == ["answered", "forwarded"]
    assert [a["reason"] for _, a in metrics["proxy_refusals"].values] == ["input.secrets"]
    assert [a.get("surface") for _, a in metrics["proxy_upstream_ms"].values] == ["claude_code"]
    opened = sum(v for v, _ in metrics["proxy_connections"].values if v > 0)
    assert opened >= 1 and sum(v for v, _ in metrics["proxy_connections"].values) == 0


async def test_draining_refuses_new_connections_and_lets_open_ones_finish(tmp_path: Path) -> None:
    async with stack(tmp_path) as s:
        engine = s.engine
        engine.drain_seconds = 10
        reader, writer = await asyncio.open_connection("127.0.0.1", engine.port)
        get = b"GET http://evokai.check/ HTTP/1.1\r\nHost: evokai.check\r\n\r\n"
        writer.write(get)
        await writer.drain()
        first = await asyncio.wait_for(reader.read(65536), 5)
        assert b" 200 " in first.split(b"\r\n")[0]
        engine.stop()
        assert engine.state()[0] == "draining"
        for _ in range(50):  # the listening socket closes at once
            try:
                _, w = await asyncio.open_connection("127.0.0.1", engine.port)
            except OSError:
                break
            w.close()
            await asyncio.sleep(0.05)
        else:
            pytest.fail("the proxy still accepts connections while draining")
        # The open connection is still served.
        writer.write(get)
        await writer.drain()
        again = await asyncio.wait_for(reader.read(65536), 5)
        assert b" 200 " in again.split(b"\r\n")[0]
        assert engine.connections >= 1
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        # Nothing left open: it exits well before the drain time.
        for _ in range(100):
            if engine.master is not None and engine.connections == 0:
                break
            await asyncio.sleep(0.05)
        assert engine.connections == 0
