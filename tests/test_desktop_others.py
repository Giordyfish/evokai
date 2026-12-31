"""The AI services blocked on a person's computer, by them and by their company."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from evokai.desktop import others, service
from evokai.gateway.proxy.engine import Engine
from tests.test_desktop_chats import Computer, computer  # ruff: ignore[unused-import] (a fixture)
from tests.test_desktop_company import KEY, URL, Server, acme, join_code, leave, post, pulse, rules  # ruff: ignore[unused-import] (a fixture)
from tests.test_desktop_service import Desk, desk  # ruff: ignore[unused-import] (a fixture)

# ruff: file-ignore[redefined-while-unused] (the fixtures)


@pytest.fixture(autouse=True)
def _any_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(others, "PORT", 0)  # tests run side by side
    monkeypatch.setattr(service, "PORT", 0)


async def pac(desk: Desk) -> str:
    return (await desk.client.get("/agent/v1/desktop/proxy.pac")).text


async def ask(desk: Desk, url: str) -> int:
    """What an app that follows the PAC file gets for a blocked address.

    Returns:
        The status the refusing server answers.
    """
    address = desk.app.state.desktop.others.refuser.address
    async with httpx.AsyncClient(proxy=f"http://{address}", timeout=10) as app:
        try:
            return (await app.get(url)).status_code
        except httpx.ProxyError as e:
            return int(str(e).split(" ")[0])


async def test_a_person_blocks_without_a_certificate(desk: Desk, computer: Computer) -> None:
    view = await desk.put("/ais", {"regions": ["cn"], "services": ["grok"], "allowed": ["qwen"]})
    ais = view["ais"]
    assert (ais["running"], ais["problem"], ais["company"], ais["read"]) == (True, "", None, [])
    assert ais["choice"]["regions"] == ["cn"]
    assert computer.url is not None and computer.trusted == []
    assert view["chats"]["on"] is False and view["chats"]["running"] is False
    text = await pac(desk)
    address = desk.app.state.desktop.others.refuser.address
    assert address and f'return "PROXY {address}"' in text
    assert '"deepseek.com": 1' in text and '"grok.com": 1' in text
    assert "qwen.ai" not in text and "chatgpt.com" not in text and "evokai.check" not in text

    assert await ask(desk, "https://chat.deepseek.com/") == 403
    assert await ask(desk, "http://deepseek.com/") == 403
    assert await ask(desk, "https://example.com/") == 403  # it opens nothing, whoever asks
    assert (await desk.get("/protection"))["ais"]["attempts"] == {"deepseek": 2}

    # The address changes with the choice, so the apps read the file again.
    before = computer.url
    await desk.put("/ais", {"services": ["grok"]})
    assert computer.url != before and "deepseek" not in await pac(desk)
    view = await desk.put("/ais", {})
    assert view["ais"]["running"] is False and computer.url is None
    assert "PROXY" not in await pac(desk)
    assert view["ais"]["attempts"] == {"deepseek": 2}  # kept, until the person clears them
    r = await desk.client.delete("/agent/v1/desktop/activity", headers=desk.operator)
    assert r.status_code == 200
    assert (await desk.get("/protection"))["ais"]["attempts"] == {}


@pytest.mark.usefixtures("computer")
async def test_all_the_others_are_not_those_evokai_reads(desk: Desk) -> None:
    await desk.put("/ais", {"all": True})
    text = await pac(desk)
    assert '"deepseek.com": 1' in text and '"perplexity.ai": 1' in text
    for open_ in ("claude.ai", "chatgpt.com", "huggingface.co", "api.openai.com"):
        assert f'"{open_}": 1' not in text
    r = await desk.client.put(
        "/agent/v1/desktop/ais", headers=desk.operator, json={"services": ["gone"]}
    )
    assert r.status_code == 400 and r.json()["error"] == "ai_service_unknown"


async def test_a_pause_opens_everything_and_quitting_puts_the_network_back(
    desk: Desk, computer: Computer
) -> None:
    await desk.put("/ais", {"all": True})
    view = await desk.put("/pause", {"paused": True, "minutes": 5})
    assert computer.url is None and view["ais"]["running"] is False
    assert view["ais"]["choice"]["all"] is True and "PROXY" not in await pac(desk)
    await desk.put("/pause", {"paused": False})
    assert computer.url is not None
    await desk.app.state.desktop.stop()
    assert computer.url is None
    assert desk.app.state.desktop.others.refuser.address == ""


@pytest.mark.parametrize("problem", ["nss_tools", "refused"])
async def test_a_certificate_that_cannot_be_added_does_not_stop_the_blocking(
    desk: Desk, computer: Computer, problem: str
) -> None:
    computer.problem = problem
    await desk.put("/ais", {"regions": ["cn"]})
    view = await desk.put("/chats", {"on": True})
    assert view["chats"]["problem"] == problem and view["chats"]["on"] is False
    assert view["ais"]["running"] is True and view["ais"]["problem"] == ""
    assert '"deepseek.com": 1' in await pac(desk)


async def test_another_proxy_is_left_alone_and_said(desk: Desk, computer: Computer) -> None:
    computer.problem = "other_proxy"
    view = await desk.put("/ais", {"regions": ["cn"]})
    assert view["ais"]["problem"] == "other_proxy" and view["ais"]["running"] is False
    assert view["ais"]["choice"]["regions"] == ["cn"] and computer.url is None
    computer.problem = ""
    await desk.app.state.desktop.apply()
    assert (await desk.get("/protection"))["ais"]["problem"] == ""
    assert computer.url is not None


async def test_the_chats_and_the_blocked_services_share_the_file(
    desk: Desk, computer: Computer
) -> None:
    await desk.put("/ais", {"services": ["deepseek", "chatgpt"]})
    assert '"chatgpt.com": 1' in await pac(desk)
    view = await desk.put("/chats", {"on": True})
    assert view["chats"]["running"] is True and "openai" in view["ais"]["read"]
    text = await pac(desk)
    engine = desk.app.state.desktop.chats.engine
    assert isinstance(engine, Engine)
    refuser = desk.app.state.desktop.others.refuser.address
    # What is read goes to be read, though it was blocked by name: its own choice decides.
    assert f'if (host == "chatgpt.com") return "PROXY 127.0.0.1:{engine.port}";' in text
    assert '"chatgpt.com": 1' not in text and f'return "PROXY {refuser}";' in text
    # A tool let through is not read, so the block by name holds for it.
    await desk.put("/tools/chatgpt", {"choice": "pass"})
    assert '"chatgpt.com": 1' in await pac(desk)
    await desk.put("/chats", {"on": False})
    text = await pac(desk)
    assert str(engine.port) not in text and '"deepseek.com": 1' in text
    assert computer.url is not None and computer.trusted == []


async def test_a_company_blocks_and_the_person_may_add(
    desk: Desk, acme: Server, computer: Computer
) -> None:
    await desk.put("/ais", {"services": ["deepl"]})
    settings: dict[str, Any] = {
        "providers": ["anthropic"],
        "block_ais": {"all": True, "regions": ["moon"], "services": ["gone"], "allowed": ["deepl"]},
    }
    acme.said = rules(settings=settings)
    await post(desk, "/company", {"code": join_code(URL, KEY)})
    ais = (await desk.get("/protection"))["ais"]
    assert ais["company"]["all"] is True and ais["company"]["regions"] == []
    assert ais["allowed"] == ["anthropic"] and ais["choice"]["services"] == ["deepl"]
    text = await pac(desk)
    assert '"claude.ai": 1' not in text  # the company's own
    assert '"chatgpt.com": 1' in text  # one it does not enable
    assert '"deepl.com": 1' in text  # the person's, over it
    # The person's choice opens nothing the company blocks.
    await desk.put("/ais", {"allowed": ["deepseek"]})
    text = await pac(desk)
    assert '"deepseek.com": 1' in text and '"deepl.com"' not in text
    # A change of the company's arrives; leaving puts back the person's own.
    acme.said = rules(settings={"providers": ["anthropic"]})
    await pulse(desk)
    assert "PROXY" not in await pac(desk) and computer.url is None
    acme.said = rules(settings=settings)
    await pulse(desk)
    assert computer.url is not None
    await leave(desk)
    assert (await desk.get("/protection"))["ais"]["company"] is None
    assert computer.url is None


@pytest.mark.usefixtures("computer")
async def test_the_refusing_server_survives_what_is_not_a_request(desk: Desk) -> None:
    await desk.put("/ais", {"services": ["deepseek"]})
    host, _, port = desk.app.state.desktop.others.refuser.address.partition(":")
    assert host == "127.0.0.1"
    for sent in (b"\r\n\r\n", b"CONNECT [::1 HTTP/1.1\r\n\r\n", b"x" * 40_000, b"\x16\x03\x01"):
        reader, writer = await asyncio.open_connection(host, int(port))
        writer.write(sent)
        writer.write_eof()
        try:
            assert b" 200 " not in await reader.read()
        except ConnectionError:
            pass
        writer.close()
    assert await ask(desk, "https://deepseek.com/") == 403
