"""New versions: the release list, the check, what owners see and ask, and the updater."""

from __future__ import annotations

import asyncio
import copy
import io
import json
import os
import sqlite3
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from evokai.core.config import Settings
from evokai.updates import available, channel, database, installable, notice, releases, updater
from evokai.updates.channel import Channel, Request
from evokai.updates.docker import DockerError, Done, frames
from evokai.updates.releases import Release
from tests.conftest import Env

OPERATOR_KEY = "evk_op_updates_tests_operator_key_0123456789"  # gitleaks:allow
OP = {"Authorization": f"Bearer {OPERATOR_KEY}"}
UPDATES = "/agent/v1/console/updates"
INSTALL = f"{UPDATES}/install"


def _item(tag: str, body: str = "", **more: Any) -> dict[str, Any]:
    return {"tag_name": tag, "body": body, "published_at": "2026-12-28T10:00:00Z", **more}


# The release list


def test_only_published_final_releases_count() -> None:
    found = releases.parse([
        _item("v0.9.0"),
        _item("v0.21.0"),
        _item("v0.30.0", prerelease=True),
        _item("v0.31.0", draft=True),
        _item("v0.32.0-rc.1"),
        _item("v0.33.0\n"),
        _item("nightly"),
        _item("v0.21.0", "again"),
        "junk",
        {"tag_name": 7},
    ])
    assert [r.version for r in found] == ["0.21.0", "0.9.0"]
    assert releases.parse({"message": "rate limit"}) == []


def test_versions_compare_as_numbers() -> None:
    found = [Release(v, None, "") for v in ("0.9.9", "0.10.0", "1.0.0", "0.2.0")]
    assert [r.version for r in releases.newer(found, "0.9.9")] == ["1.0.0", "0.10.0"]
    # A release candidate comes before its release; a version nobody knows is told nothing.
    assert [r.version for r in releases.newer(found, "1.0.0rc1")] == ["1.0.0"]
    assert releases.newer(found, "0.0.0") == []
    assert releases.newer(found, "unknown") == []


def test_a_release_page_is_built_here_whatever_the_list_says() -> None:
    [r] = releases.parse([_item("v1.2.3", html_url="https://evil.example/x")])
    assert r.url == "https://github.com/Giordyfish/evokai/releases/tag/v1.2.3"


def test_notes_are_bounded_plain_text() -> None:
    notes = releases.plain(
        "## Added\r\n\r\n- **Bold** `code` and a [link](https://evil.example)\r\n  goes on\r\n"
        "- next\x1b[31m\u202e"
    )
    assert notes == "Added\n\n- Bold code and a link goes on\n- next[31m"
    assert len(releases.plain("word " * 100_000)) <= releases.MAX_NOTES + 4
    assert not releases.plain(None)


def _client(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_the_request_says_nothing_about_the_install() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[_item("v9.0.0")])

    found = releases.fetch("https://api.example.com/releases", _client(answer))
    assert found is not None
    assert [r.version for r in found] == ["9.0.0"]
    [request] = seen
    assert request.headers["user-agent"] == "evokai-update-check"
    assert dict(request.url.params) == {"per_page": "30"}
    assert set(request.headers) <= {"host", "accept", "accept-encoding", "connection", "user-agent"}


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(403, json={"message": "rate limit"}),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"not": "a list"}),
        httpx.Response(200, content=b"[" + b" " * (releases.MAX_BYTES + 10) + b"]"),
        httpx.ConnectError("no network"),
    ],
)
def test_a_list_that_cannot_be_read_is_silence(answer: httpx.Response | Exception) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert releases.fetch("https://api.example.com/releases", _client(handler)) is None


# The one switch


def test_desktop_turns_everything_off() -> None:
    settings = Settings(updates_dir="/updates")
    assert available(settings)
    assert installable(settings)
    assert not installable(Settings())
    object.__setattr__(settings, "desktop", True)
    assert not available(settings)
    assert not installable(settings)


# The service


@pytest.fixture
def owner(env: Env, monkeypatch: pytest.MonkeyPatch) -> Env:
    env.svc.settings.operator_key = OPERATOR_KEY
    for module in ("notice", "routes"):
        monkeypatch.setattr(f"evokai.updates.{module}.__version__", "0.20.0")
    return env


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The release list with 0.22.0, 0.21.0 and the running 0.20.0; how many times it was read."""
    calls: list[str] = []

    def fetch(url: str) -> list[Release]:
        calls.append(url)
        return releases.parse([_item(f"v0.{n}.0", f"Notes {n}") for n in (22, 21, 20)])

    monkeypatch.setattr(releases, "fetch", fetch)
    return calls


async def _get(env: Env) -> dict[str, Any]:
    r = await env.client.get(UPDATES, headers=OP)
    assert r.status_code == 200, r.text
    return r.json()


async def _rows(env: Env, action: str) -> list[Any]:
    return await env.svc.store.audit.query(None, everything=True, action=action, limit=20)


async def test_one_instance_looks_once_every_few_hours(owner: Env, reads: list[str]) -> None:
    assert await notice.look(owner.svc)
    assert not await notice.look(owner.svc)
    assert len(reads) == 1
    turn = owner.svc.store.console_settings.turn
    assert not await turn(notice.TURN, timedelta(hours=6))
    assert await turn(notice.TURN, timedelta(0))
    together = await asyncio.gather(*(turn("another.turn", timedelta(hours=6)) for _ in range(8)))
    assert together.count(True) == 1


async def test_owners_see_the_newer_releases(owner: Env, reads: list[str]) -> None:
    before = await _get(owner)
    assert before["check"] == {"enabled": True, "pinned": False, "at": None}
    assert not before["notice"]
    assert not reads  # opening the console never asks anybody
    await notice.look(owner.svc)
    view = await _get(owner)
    assert view["current"] == "0.20.0"
    assert view["latest"] == "0.22.0"
    assert view["notice"]
    assert view["install"] is None
    assert [(r["version"], r["notes"]) for r in view["releases"]] == [
        ("0.22.0", "Notes 22"),
        ("0.21.0", "Notes 21"),
    ]


async def test_an_update_already_done_is_not_announced(
    owner: Env, reads: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    await notice.look(owner.svc)
    monkeypatch.setattr(notice, "__version__", "0.22.0")
    view = await _get(owner)
    assert reads
    assert view["releases"] == []
    assert not view["notice"]


async def test_no_network_keeps_what_was_known(
    owner: Env, reads: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    await notice.look(owner.svc)
    monkeypatch.setattr(releases, "fetch", lambda _: None)
    monkeypatch.setattr(notice, "CHECK_EVERY", timedelta(0))
    assert not await notice.look(owner.svc)
    assert reads
    assert (await _get(owner))["latest"] == "0.22.0"


async def test_a_skipped_version_is_silent_until_the_next(owner: Env, reads: list[str]) -> None:
    await notice.look(owner.svc)
    r = await owner.client.put(UPDATES, json={"skip": "0.22.0"}, headers=OP)
    assert reads
    assert r.json()["skipped"] == "0.22.0"
    assert not r.json()["notice"]
    r = await owner.client.put(UPDATES, json={"skip": "0.21.0"}, headers=OP)
    assert r.json()["notice"]
    r = await owner.client.put(UPDATES, json={"skip": ""}, headers=OP)
    assert r.json()["skipped"] is None
    r = await owner.client.put(UPDATES, json={"skip": "soon"}, headers=OP)
    assert (r.status_code, r.json()["error"]) == (400, "version")
    assert len(await _rows(owner, "deployment.updates")) == 3


async def test_the_owner_turns_the_check_off(owner: Env, reads: list[str]) -> None:
    await notice.look(owner.svc)
    r = await owner.client.put(UPDATES, json={"check": False}, headers=OP)
    view = r.json()
    assert not view["check"]["enabled"]
    assert view["releases"] == []
    assert not await notice.look(owner.svc)
    assert len(reads) == 1


@pytest.mark.parametrize("pinned", [True, False])
async def test_the_environment_pins_the_check(owner: Env, reads: list[str], pinned: bool) -> None:
    owner.svc.settings.update_check = pinned
    assert (await _get(owner))["check"] == {"enabled": pinned, "pinned": True, "at": None}
    r = await owner.client.put(UPDATES, json={"check": not pinned}, headers=OP)
    assert (r.status_code, r.json()["error"]) == (409, "update_check_pinned")
    assert await notice.look(owner.svc) is pinned
    assert len(reads) == int(pinned)


async def test_only_deployment_owners_reach_it(owner: Env) -> None:
    admin = {"Authorization": f"Bearer {owner.admin_key}"}
    for headers in ({}, admin):
        for method, path in (("GET", UPDATES), ("PUT", UPDATES), ("POST", INSTALL)):
            r = await owner.client.request(method, path, json={"version": "1.0.0"}, headers=headers)
            assert r.status_code in {401, 403}, (method, path, r.status_code)


async def test_desktop_answers_only_that_it_is_off(owner: Env, reads: list[str]) -> None:
    object.__setattr__(owner.svc.settings, "desktop", True)
    assert await _get(owner) == {"available": False}
    for method, path, body in (
        ("PUT", UPDATES, {"check": True}),
        ("POST", INSTALL, {"version": "0.22.0", "confirm": True}),
    ):
        r = await owner.client.request(method, path, json=body, headers=OP)
        assert (r.status_code, r.json()["error"]) == (404, "updates_off")
    await notice.run(owner.svc)  # ends at once
    assert not reads


# Asking for an update


def _shared(tmp_path: Path) -> Channel:
    for folder in ("requests", "status"):
        (tmp_path / folder).mkdir(exist_ok=True)
    return Channel(tmp_path)


def _alive(shared: Channel, problem: str | None = None, **more: Any) -> None:
    data = {"protocol": channel.PROTOCOL, "version": "0.20.0", "at": time.time()}
    channel.write(shared.updater_file, {**data, "problem": problem, **more})


@pytest.fixture
async def shared(owner: Env, reads: list[str], tmp_path: Path) -> Channel:
    made = tmp_path / "updates"
    made.mkdir()
    owner.svc.settings.updates_dir = str(made)
    await notice.look(owner.svc)
    assert reads
    return _shared(made)


async def _install(env: Env, version: str = "0.22.0", confirm: bool = True) -> httpx.Response:
    return await env.client.post(INSTALL, json={"version": version, "confirm": confirm}, headers=OP)


async def test_an_install_without_an_updater_only_gets_the_notice(
    owner: Env, reads: list[str]
) -> None:
    await notice.look(owner.svc)
    r = await _install(owner)
    assert reads
    assert (r.status_code, r.json()["error"]) == (404, "updates_not_installable")


async def test_the_request_holds_a_version_and_nothing_else(owner: Env, shared: Channel) -> None:
    _alive(shared)
    assert (await _get(owner))["install"] == {"ready": True, "reason": None, "update": None}
    r = await _install(owner)
    assert r.status_code == 202, r.text
    install = r.json()["install"]
    assert (install["ready"], install["reason"]) == (False, "busy")
    assert (install["update"]["step"], install["update"]["to"]) == ("asked", "0.22.0")
    asked = json.loads(shared.request_file.read_text())
    assert set(asked) == {"id", "version", "at"}
    assert asked["version"] == "0.22.0"
    [row] = await _rows(owner, "deployment.update")
    assert row.target == f"0.22.0 ({asked['id']})"
    assert (await _install(owner)).json()["error"] == "update_not_ready"


@pytest.mark.parametrize(
    ("version", "confirm", "code"),
    [
        ("0.22.0", False, "confirm_required"),
        ("0.20.0", True, "unknown_version"),
        ("0.19.0", True, "unknown_version"),
        ("0.23.0", True, "unknown_version"),
        ("latest", True, "unknown_version"),
        ("evil/image:0.22.0", True, "unknown_version"),
    ],
)
async def test_only_a_newer_published_release_can_be_asked(
    owner: Env, shared: Channel, version: str, confirm: bool, code: str
) -> None:
    _alive(shared)
    r = await _install(owner, version, confirm)
    assert (r.status_code, r.json()["error"]) == (400, code)
    assert not shared.request_file.exists()


async def test_an_image_in_the_request_is_refused(owner: Env, shared: Channel) -> None:
    _alive(shared)
    body = {"version": "0.22.0", "confirm": True, "image": "evil/image"}
    assert (await owner.client.post(INSTALL, json=body, headers=OP)).status_code == 400


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ({"at": 0}, "silent"),
        ({"protocol": 99}, "protocol"),
        ({"problem": "image"}, "image"),
    ],
)
async def test_an_updater_that_cannot_update_says_why(
    owner: Env, shared: Channel, data: dict[str, Any], reason: str
) -> None:
    _alive(shared, **data)
    assert (await _get(owner))["install"]["reason"] == reason
    r = await _install(owner)
    assert (r.status_code, r.json()["error"]) == (409, "update_not_ready")


async def test_how_an_update_ended_is_audited_once(owner: Env, shared: Channel) -> None:
    assert await notice.note_result(owner.svc) is None
    state = {"id": "0123456789abcdef", "from": "0.20.0", "to": "0.22.0", "step": "wait"}
    channel.write(shared.state_file, state)
    assert await notice.note_result(owner.svc) is None
    error = {"code": "health", "detail": "no answer"}
    channel.write(shared.state_file, {**state, "outcome": "restored", "error": error})
    for _ in range(2):
        assert await notice.note_result(owner.svc) == state["id"]
    [row] = await _rows(owner, "deployment.update.result")
    assert row.after == {"outcome": "restored", "error": error}


async def test_the_outcome_is_audited_before_the_next_request(owner: Env, shared: Channel) -> None:
    _alive(shared)
    done = {"id": "0123456789abcdef", "from": "0.20.0", "to": "0.21.0", "outcome": "restored"}
    channel.write(shared.state_file, done)
    assert (await _install(owner)).status_code == 202
    assert len(await _rows(owner, "deployment.update.result")) == 1


# The channel


def test_what_the_other_side_writes_is_not_trusted(tmp_path: Path) -> None:
    shared = _shared(tmp_path)
    file = shared.request_file
    good = {"id": "0123456789abcdef", "version": "1.2.3", "at": time.time()}
    file.write_text(json.dumps(good))
    assert shared.request() == Request("0123456789abcdef", "1.2.3", good["at"])
    for bad in (
        {**good, "id": "../../etc"},
        {**good, "version": "latest"},
        {**good, "version": "1.2.3@sha256:0"},
        {**good, "at": "now"},
        [good],
        {**good, "pad": "x" * channel.MAX_FILE},
    ):
        file.write_text(json.dumps(bad))
        assert shared.request() is None, bad
    file.unlink()
    secret = tmp_path / "secret.json"
    secret.write_text(json.dumps(good))
    file.symlink_to(secret)
    assert shared.request() is None
    file.unlink()
    os.mkfifo(file)
    assert shared.request() is None


def test_an_old_request_is_not_fresh() -> None:
    now = time.time()
    assert Request("0" * 16, "1.0.0", now - 5).fresh()
    assert not Request("0" * 16, "1.0.0", now - channel.REQUEST_VALID - 1).fresh()


# The updater, against an engine in memory

REPO = "ghcr.io/giordyfish/evokai"
DIGEST = "sha256:" + "d" * 64


class Stopped(BaseException):
    """The updater is killed here."""


class Engine:
    """Docker, as far as the updater uses it: containers, images, tags and one database."""

    def __init__(self) -> None:
        self.images = {
            "img-old": self._image("0.20.0"),
            "img-new": self._image("0.22.0"),
        }
        self.tags = {f"{REPO}:latest": "img-old", updater.COSIGN_IMAGE: "img-cosign"}
        self.remote = {f"{REPO}:0.22.0": DIGEST}
        self.signed = True
        self.boots = True
        self.rows = ["bookshop"]
        self.copies: dict[str, list[str]] = {}
        self.calls: list[str] = []
        self.stop_at: str | None = None
        self.boxes: dict[str, dict[str, Any]] = {}
        env = ["PATH=/bin", "EVOKAI_AUTO_MIGRATE=true", "EVOKAI_DATABASE_URL=sqlite:////data/e.db"]
        self._add(
            "old",
            "shop-evokai-1",
            {
                "Image": f"{REPO}:latest",
                "Hostname": "old",
                "Cmd": ["serve"],
                "Env": env,
                "Labels": {
                    updater.PROJECT: "shop",
                    updater.SERVICE: "evokai",
                    updater.ONEOFF: "False",
                    "org.opencontainers.image.version": "0.20.0",
                },
            },
            "img-old",
        )
        self.boxes["old"]["State"]["Status"] = "running"

    @staticmethod
    def _image(version: str) -> dict[str, Any]:
        labels = {"org.opencontainers.image.version": version}
        return {"Config": {"Env": ["PATH=/bin"], "Cmd": ["serve"], "Labels": labels}}

    def _add(self, id_: str, name: str, config: dict[str, Any], image: str) -> None:
        self.boxes[id_] = {
            "Id": id_,
            "Name": f"/{name}",
            "Image": image,
            "Config": config,
            "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}},
            "Mounts": [{"Type": "volume", "Destination": "/data", "RW": True}],
            "NetworkSettings": {"Networks": {"shop_default": {"Aliases": ["evokai", "old"]}}},
            "State": {"Status": "created"},
            "RestartCount": 0,
        }

    def _call(self, what: str) -> None:
        self.calls.append(what)
        if self.stop_at == what:
            self.stop_at = None
            raise Stopped(what)

    def version_of(self, id_: str) -> str:
        labels = self.images[self.boxes[id_]["Image"]]["Config"]["Labels"]
        return labels["org.opencontainers.image.version"]

    # What the updater calls

    def containers(self, labels: dict[str, str]) -> list[dict[str, Any]]:
        return [
            {"Id": i, "State": b["State"]["Status"]}
            for i, b in self.boxes.items()
            if labels.items() <= b["Config"]["Labels"].items()
        ]

    def container(self, id_: str) -> dict[str, Any] | None:
        named = next((b for b in self.boxes.values() if b.get("Name", "").lstrip("/") == id_), None)
        return copy.deepcopy(self.boxes.get(id_, named))

    def image(self, ref: str) -> dict[str, Any] | None:
        id_ = self.tags.get(ref, ref)
        if id_ == "img-cosign":
            return {"Id": id_}
        return {"Id": id_, **self.images[id_]} if id_ in self.images else None

    def image_for(self, ref: str, _platform: dict[str, Any] | None) -> str | None:
        return f"{ref}-platform" if ref in self.images else None

    def digest(self, ref: str) -> str:
        if ref not in self.remote:
            raise DockerError("manifest unknown", 404)
        return self.remote[ref]

    def pull(self, repository: str, digest: str) -> None:
        self._call("pull")
        self.tags[f"{repository}@{digest}"] = "img-new"

    def tag(self, image: str, repository: str, tag: str) -> None:
        self._call(f"tag {tag}")
        self.tags[f"{repository}:{tag}"] = image

    def untag(self, ref: str) -> None:
        self.tags.pop(ref, None)

    def stop(self, id_: str) -> None:
        self._call("stop")
        self.boxes[id_]["State"]["Status"] = "exited"

    def rename(self, id_: str, name: str) -> None:
        self._call("rename")
        assert f"/{name}" not in [b["Name"] for b in self.boxes.values()]
        self.boxes[id_]["Name"] = f"/{name}"

    def create(self, config: dict[str, Any], name: str) -> str:
        self._call("create")
        assert f"/{name}" not in [b["Name"] for b in self.boxes.values()]
        rest = {k: v for k, v in config.items() if k not in {"HostConfig", "NetworkingConfig"}}
        self._add("new", name, rest, self.tags[config["Image"]])
        return "new"

    def start(self, id_: str) -> None:
        self._call(f"start {id_}")
        self.boxes[id_]["State"]["Status"] = "running"
        if id_ == "new":
            self.rows = ["migrated"]
            if not self.boots:
                self.boxes[id_]["RestartCount"] = 9

    def remove(self, id_: str) -> None:
        self._call(f"remove {id_}")
        self.boxes.pop(id_, None)

    def logs(self, _id: str) -> str:
        return "boom"

    def execute(self, id_: str, _command: list[str], **_: Any) -> Done:
        if self.boxes[id_]["State"]["Status"] != "running" or (id_ == "new" and not self.boots):
            return Done(1, "")
        return Done(0, f"version={self.version_of(id_)}\n")

    def run(self, config: dict[str, Any], timeout: float = 300) -> Done:
        assert timeout
        if config["Image"] == updater.COSIGN_IMAGE:
            self.cosign = config["Cmd"]
            return Done(0 if self.signed else 1, "" if self.signed else "no matching signatures")
        what, _, copy_, _ = config["Cmd"]
        self._call(what)
        assert self.boxes["old"]["State"]["Status"] == "exited"
        if what == "backup":
            self.copies[copy_] = list(self.rows)
        else:
            self.rows = list(self.copies[copy_])
        return Done(0, "")


def _updater(tmp_path: Path, engine: Engine, **settings: Any) -> updater.Updater:
    now = iter(range(0, 10**9, 5))
    return updater.Updater(
        updater.UpdaterSettings(project="shop", **settings),
        engine,  # ty: ignore[invalid-argument-type]
        _shared(tmp_path),
        "https://api.example.com/releases",
        tmp_path / "backups",
        fetch=lambda _: [Release(v, None, "") for v in ("0.22.0", "0.21.0", "0.20.0")],
        sleep=lambda _: None,
        clock=lambda: next(now),
    )


def _ask(version: str = "0.22.0") -> Request:
    return Request("0123456789abcdef", version, time.time())


def _as_before(engine: Engine) -> None:
    """The old version runs under its name, with its data and its tag, and nothing else is left."""
    assert list(engine.boxes) == ["old"]
    assert engine.boxes["old"]["Name"] == "/shop-evokai-1"
    assert engine.boxes["old"]["State"]["Status"] == "running"
    assert engine.rows == ["bookshop"]
    assert engine.tags[f"{REPO}:latest"] == "img-old"


def test_an_update_replaces_the_service(tmp_path: Path) -> None:
    engine = Engine()
    u = _updater(tmp_path, engine)
    u.look()
    assert u.trouble is None
    u.run(_ask())
    state = u.channel.state()
    assert state is not None
    assert (state["outcome"], state["from"], state["to"]) == ("installed", "0.20.0", "0.22.0")
    [new] = engine.boxes.values()
    assert new["Name"] == "/shop-evokai-1"
    assert engine.version_of("new") == "0.22.0"
    # The database is copied after the service stopped and before the new version starts.
    order = [c for c in engine.calls if c in {"stop", "backup", "start new", "remove old"}]
    assert order == ["stop", "backup", "start new", "start new", "remove old"]
    assert list(engine.copies.values()) == [["bookshop"]]
    # Compose keeps the version that runs, and the image before is one tag away.
    assert engine.tags[f"{REPO}:latest"] == "img-new"
    assert engine.tags[f"{REPO}:before-update"] == "img-old"
    assert f"{REPO}@{DIGEST}" in engine.cosign
    who = "https://github.com/Giordyfish/evokai/.github/workflows/release.yml@refs/tags/v0.22.0"
    assert f"--certificate-identity={who}" in engine.cosign


def test_the_new_container_keeps_what_the_person_configured(tmp_path: Path) -> None:
    engine = Engine()
    _updater(tmp_path, engine).run(_ask())
    config = engine.boxes["new"]["Config"]
    assert "EVOKAI_AUTO_MIGRATE=true" in config["Env"]
    assert "PATH=/bin" not in config["Env"]  # the new image's own applies
    assert "Cmd" not in config
    assert "Hostname" not in config
    assert config["Labels"][updater.IMAGE] == "img-new-platform"
    assert "org.opencontainers.image.version" not in config["Labels"]
    assert config["Image"] == f"{REPO}:latest"


def test_a_version_that_does_not_start_is_rolled_back(tmp_path: Path) -> None:
    engine = Engine()
    engine.boots = False
    u = _updater(tmp_path, engine)
    u.run(_ask())
    assert (u.state["outcome"], u.state["error"]["code"]) == ("restored", "start")
    assert "restore" in engine.calls
    _as_before(engine)


def test_an_answer_that_never_comes_is_rolled_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine()
    u = _updater(tmp_path, engine)
    answers = engine.execute
    monkeypatch.setattr(
        engine, "execute", lambda i, c, **k: Done(1, "") if i == "new" else answers(i, c, **k)
    )
    u.run(_ask())
    assert (u.state["outcome"], u.state["error"]["code"]) == ("restored", "health")
    _as_before(engine)


def test_an_image_of_another_version_is_not_installed(tmp_path: Path) -> None:
    engine = Engine()
    engine.images["img-new"] = engine._image("0.21.0")
    u = _updater(tmp_path, engine)
    u.run(_ask())
    assert (u.state["outcome"], u.state["error"]["code"]) == ("refused", "version")
    assert "stop" not in engine.calls
    _as_before(engine)


def test_the_updater_checks_the_version_on_its_own(tmp_path: Path) -> None:
    for version, code in (
        ("0.23.0", "unknown_version"),
        ("0.20.0", "not_newer"),
        ("0.21.0", "registry"),
    ):
        engine = Engine()
        u = _updater(tmp_path, engine)
        u.run(_ask(version))
        assert (u.state["outcome"], u.state["error"]["code"]) == ("refused", code)
        assert engine.calls == []
    engine = Engine()
    engine.signed = False
    u = _updater(tmp_path, engine)
    u.run(_ask())
    assert (u.state["outcome"], u.state["error"]["code"]) == ("refused", "signature")
    assert engine.calls == []


STEPS = ["pull", "stop", "backup", "tag before-update", "rename", "tag latest", "create"]


@pytest.mark.parametrize("at", STEPS)
def test_an_updater_killed_before_the_new_version_starts_goes_back(tmp_path: Path, at: str) -> None:
    engine = Engine()
    engine.stop_at = at
    with pytest.raises(Stopped):
        _updater(tmp_path, engine).run(_ask())
    again = _updater(tmp_path, engine)
    again.recover()
    expected = "refused" if at == "pull" else "restored"
    assert (again.state["outcome"], again.state["error"]["code"]) == (expected, "interrupted")
    _as_before(engine)
    # The same request is not run twice.
    channel.write(
        again.channel.request_file,
        {"id": _ask().id, "version": "0.22.0", "at": time.time()},
    )
    assert again.pending() is None


@pytest.mark.parametrize("at", ["start new", "remove old"])
def test_an_updater_killed_after_the_new_version_started_goes_on(tmp_path: Path, at: str) -> None:
    engine = Engine()
    engine.stop_at = at
    with pytest.raises(Stopped):
        _updater(tmp_path, engine).run(_ask())
    again = _updater(tmp_path, engine)
    again.recover()
    assert again.state["outcome"] == "installed"
    assert list(engine.boxes) == ["new"]
    assert engine.rows == ["migrated"]


def test_a_new_version_compose_made_again_meanwhile_keeps_its_database(tmp_path: Path) -> None:
    engine = Engine()
    engine.stop_at = "start new"
    with pytest.raises(Stopped):
        _updater(tmp_path, engine).run(_ask())
    # ``docker compose up`` makes the container again, without the updater's label.
    engine.boxes["new"]["Config"]["Labels"].pop(updater.UPDATE)
    again = _updater(tmp_path, engine)
    again.recover()
    assert again.state["outcome"] == "installed" and engine.rows == ["migrated"]


@pytest.mark.parametrize("at", ["remove new", "restore", "rename", "start old"])
def test_an_undo_that_was_interrupted_is_finished(tmp_path: Path, at: str) -> None:
    engine = Engine()
    engine.boots = False
    u = _updater(tmp_path, engine)
    if at == "rename":  # the second one: the first sets the old container aside
        start = engine.start

        def armed(id_: str) -> None:
            start(id_)
            engine.stop_at = "rename"

        engine.start = armed
    else:
        engine.stop_at = at
    with pytest.raises(Stopped):
        u.run(_ask())
    again = _updater(tmp_path, engine)
    engine.stop_at = None
    again.recover()
    assert (again.state["outcome"], again.state["error"]["code"]) == ("restored", "start")
    _as_before(engine)


def test_a_restore_that_fails_is_told_as_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = Engine()
    engine.boots = False
    run = engine.run
    monkeypatch.setattr(
        engine,
        "run",
        lambda c, timeout=300: Done(1, "disk full") if "restore" in c["Cmd"] else run(c, timeout),
    )
    u = _updater(tmp_path, engine)
    u.run(_ask())
    assert u.state["outcome"] == "broken"
    assert "disk full" in u.state["error"]["detail"]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"Image": f"{REPO}:0.20.0"}, "image"),
        ({"Image": "ghcr.io/other/evokai:latest"}, "image"),
        ({"Image": f"{REPO}@{DIGEST}"}, "image"),
        ({"Env": ["EVOKAI_DATABASE_URL=sqlite:////data/e.db"]}, "migrate"),
        ({"Env": ["EVOKAI_AUTO_MIGRATE=1", "EVOKAI_DATABASE_URL=sqlite:////tmp/e.db"]}, "database"),
        (
            {"Env": ["EVOKAI_AUTO_MIGRATE=1", "EVOKAI_DATABASE_URL=postgresql://db.example.com/e"]},
            "database",
        ),
        ({"Env": ["EVOKAI_AUTO_MIGRATE=1", "EVOKAI_VOICE_ENABLED=true"]}, "flavour"),
        ({"Env": ["EVOKAI_AUTO_MIGRATE=1", "EVOKAI_STATE_DIR=/state"]}, "storage"),
    ],
)
def test_an_install_the_updater_cannot_update(
    tmp_path: Path, change: dict[str, Any], reason: str
) -> None:
    engine = Engine()
    engine.boxes["old"]["Config"].update(change)
    u = _updater(tmp_path, engine)
    u.look()
    assert u.trouble == reason
    u.run(_ask())
    assert (u.state["outcome"], u.state["error"]["code"]) == ("refused", reason)
    assert engine.calls == []


def test_two_containers_of_the_service_are_not_updated(tmp_path: Path) -> None:
    engine = Engine()
    engine.boxes["other"] = copy.deepcopy(engine.boxes["old"])
    u = _updater(tmp_path, engine)
    u.look()
    assert u.trouble == "service"


def test_image_references_split() -> None:
    assert updater.split("localhost:5000/evokai") == ("localhost:5000/evokai", "latest")
    assert updater.split("localhost:5000/evokai:x") == ("localhost:5000/evokai", "x")
    assert updater.split(f"{REPO}@{DIGEST}") == (REPO, "")


def test_docker_output_is_read_in_frames() -> None:
    raw = b"\x01\0\0\0\0\0\0\x03abc\x02\0\0\0\0\0\0\x02de"
    assert list(frames(io.BytesIO(raw))) == [(1, b"abc"), (2, b"de")]


# The database copies


def _sqlite(what: str, db: Path, copy_: Path, keep: int = 3) -> None:
    command = [sys.executable, "-I", "-c", database.SQLITE, what, str(db), str(copy_), str(keep)]
    subprocess.run(command, check=True, timeout=60)  # ruff: ignore[subprocess-without-shell-equals-true]


def test_a_sqlite_copy_goes_back(tmp_path: Path) -> None:
    db = tmp_path / "evokai.db"
    with sqlite3.connect(db) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE t (x)")
        c.execute("INSERT INTO t VALUES (1)")
    c.close()
    folder = tmp_path / "evokai-backups"
    for n in range(4):
        _sqlite("backup", db, folder / f"evokai-{n}.db")
    assert sorted(p.name for p in folder.iterdir()) == [f"evokai-{n}.db" for n in (1, 2, 3)]
    assert (folder / "evokai-3.db").stat().st_mode & 0o077 == 0
    with sqlite3.connect(db) as c:
        c.execute("DROP TABLE t")
    c.close()
    for _ in range(2):
        _sqlite("restore", db, folder / "evokai-3.db")
    with sqlite3.connect(db) as c:
        assert c.execute("SELECT x FROM t").fetchall() == [(1,)]
    c.close()


class PgServer:
    """A Postgres container as the updater sees it: databases by name."""

    def __init__(self) -> None:
        self.names = {"evokai": "old rows"}
        self.fail_restore = False

    def execute(self, _id: str, command: list[str], timeout: float, **streams: Any) -> Done:
        assert timeout
        if command[0] == "pg_dump" and "-Fc" in command:
            streams["stdout"].write(self.names["evokai"].encode())
        elif command[0] == "pg_restore" and "--create" in command:
            if self.fail_restore:
                self.names["evokai"] = "half"
                return Done(1, "error: disk full")
            assert "evokai" not in self.names
            self.names["evokai"] = streams["stdin"].read().decode()
        elif command[0] == "psql":
            sql = command[-1]
            if "count(*)" in sql:
                return Done(0, str(int(sql.split("'")[1] in self.names)))
            if sql.startswith("ALTER"):
                self.names[sql.split('"')[3]] = self.names.pop(sql.split('"')[1])
            elif sql.startswith("DROP"):
                del self.names[sql.split('"')[1]]
        return Done(0, "")


def test_a_postgres_restore_keeps_the_other_database_until_it_is_done(tmp_path: Path) -> None:
    server = PgServer()
    pg = database.Postgres(
        server,  # ty: ignore[invalid-argument-type]
        lambda: "pg",
        "evokai",
        "evokai",
        tmp_path,
        lambda _: None,
    )
    assert not pg.problem()
    kept = pg.save("evokai-1")
    server.names["evokai"] = "new rows"
    server.fail_restore = True
    with pytest.raises(database.DatabaseError, match="disk full"):
        pg.restore(kept, "u1")
    assert server.names["evokai_failed_u1"] == "new rows"
    server.fail_restore = False
    pg.restore(kept, "u1")
    assert server.names == {"evokai": "old rows"}
