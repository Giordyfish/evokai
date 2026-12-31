"""The pictures of Evokai Desktop's tools: the switch, the download, the company's choice."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest

from evokai.desktop import service
from evokai.desktop.company import CannotJoin, checked
from evokai.gateway import desktops
from evokai.guard import SecurityPolicy, ocr_files
from evokai.identity.models import GatewayPerson
from tests.conftest import Env
from tests.test_desktop_service import Desk, desk  # ruff: ignore[unused-import] (a fixture)
from tests.test_gateway import Upstream, _gateway
from tests.test_pictures import MAIL, Fake, _b64, file, line, opened

DOOR = "/agent/v1/desktop/pictures"


@pytest.fixture
def networks(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The download works, without a network."""
    got: list[Path] = []

    def fetch(folder: Path, progress: Any) -> None:
        got.append(folder)
        progress(ocr_files.SIZE)

    monkeypatch.setattr(ocr_files, "fetch", fetch)
    monkeypatch.setattr(ocr_files, "present", lambda folder: folder in got)
    return got


async def test_on_downloads_once_and_covers_what_is_sent(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    networks: list[Path],
) -> None:
    before = (await desk.get("/protection"))["pictures"]
    assert (before["on"], before["ready"], before["size"]) == (False, False, ocr_files.SIZE)
    await desk.put("/pictures", {"on": True})
    own = service.of(desk.app)
    assert own.pictures.download.task is not None
    await own.pictures.download.task
    now = (await desk.get("/protection"))["pictures"]
    assert (now["on"], now["ready"], now["downloading"]) == (True, True, False)
    reader = desk.app.state.services.guard.pictures
    assert reader.model == str(own.pictures.folder) and len(networks) == 1
    # Another choice of the page leaves this one as it is.
    await desk.put("/hide", {"level": "basic", "secrets": True, "types": None})
    assert (await desk.get("/protection"))["pictures"]["on"]
    reader.use(lambda: Fake(line(MAIL, 20, 20)))
    source = {"type": "base64", "media_type": "image/png", "data": _b64(file())}
    env = json.loads(desk.claude.read_text())["env"]
    written = dict(x.split(": ", 1) for x in env["ANTHROPIC_CUSTOM_HEADERS"].splitlines())
    r = await desk.client.post(
        env["ANTHROPIC_BASE_URL"] + "/v1/messages",
        headers={**written, "x-api-key": "own", "anthropic-version": "2023-06-01"},
        json={
            "model": "claude-sonnet-4-5",
            "max_tokens": 10,
            "messages": [{"role": "user", "content": [{"type": "image", "source": source}]}],
        },
    )
    assert r.status_code == 200, r.text
    (block,) = json.loads(desk.sent[-1].content)["messages"][0]["content"]
    assert max(opened(base64.b64decode(block["source"]["data"])).getpixel((50, 30))) < 20
    await desk.put("/pictures", {"on": False})
    assert reader.model is None and not (await desk.get("/protection"))["pictures"]["on"]
    rows = await desk.app.state.services.store.audit.query(
        None, everything=True, action="desktop.pictures"
    )
    assert sorted(r.after["on"] for r in rows) == [False, True]


async def test_a_download_that_fails_says_why(
    desk: Desk,  # ruff: ignore[redefined-while-unused]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fetch(*_: Any) -> None:
        raise ocr_files.FetchError("no network in tests")

    monkeypatch.setattr(ocr_files, "fetch", fetch)
    await desk.put("/pictures", {"on": True})
    task = service.of(desk.app).pictures.download.task
    assert task is not None
    await task
    now = (await desk.get("/protection"))["pictures"]
    assert (now["on"], now["ready"], now["error"]) == (True, False, "no network in tests")


async def test_nobody_else_changes_it(desk: Desk) -> None:  # ruff: ignore[redefined-while-unused]
    assert (await desk.client.put(DOOR, json={"on": True})).status_code == 401
    key = {"authorization": f"Bearer {service.of(desk.app).key}"}  # a tool's key opens nothing here
    assert (await desk.client.put(DOOR, json={"on": True}, headers=key)).status_code == 401
    assert not (await desk.get("/protection"))["pictures"]["on"]


async def test_an_older_computer_still_understands_a_company_that_reads_pictures(env: Env) -> None:
    gate = await _gateway(env, Upstream())
    await gate.policy({"modes": {"pii.model": "enforce"}, "pii": {"model": {"pictures": True}}})
    gw = await env.svc.store.applications.get(gate.id)
    assert gw is not None
    person = GatewayPerson(gate.id, gate.key_id, "Ada")
    said = json.loads(json.dumps(desktops.rules_for(env.svc, gw, person)))
    model = said["gateway"]["security"]["pii"].get("model") or {}
    assert "pictures" not in model and said["pictures"] == {"system": False, "gateway": True}
    now = checked(said)
    policy = SecurityPolicy.model_validate(now["gateway"]["security"])
    assert policy.pii is not None and policy.pii.model is not None and policy.pii.model.pictures
    assert not ((now["system"]["security"] or {}).get("pii") or {}).get("model")
    for broken in ([], "x", {"pictures": {"gateway": True}, "gateway": 3}):
        with pytest.raises(CannotJoin):
            checked(broken)
