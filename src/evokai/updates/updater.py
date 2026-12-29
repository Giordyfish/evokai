"""``evokai updater``: the separate program that replaces the service with a new version.

It runs beside a single-server Docker Compose install that opted in (docker-compose.updates.yml)
and alone holds the Docker socket. It listens on nothing: it reads one file that says which
version is wanted (``evokai.updates.channel``) and everything else is its own configuration, so
who controls the service can at most ask for a newer published release.

An update, in order:

1. ``check``: the version is a published release newer than the one running, and the image of that
   version in the registry carries the signature that the release workflow made for that very tag.
2. ``download``: that image, by the digest just verified. The service still runs.
3. ``backup``: the service stops and its database is copied.
4. ``replace``: the old container is set aside (stopped, under another name), a new one takes its
   configuration with the new image, and starts. It migrates the database.
5. ``wait``: it must answer, as the new version, within a time limit.
6. ``finish``: the old container is deleted.

If 4 or 5 fails, ``undo`` deletes the new container, puts the database copy back and starts the
old container again. Every step is written to ``state.json`` before it begins and can be repeated,
so an updater that was stopped half way goes on from there: it undoes what it had begun, or keeps
waiting for a service that had already started.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import signal
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from packaging.version import Version
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from evokai.updates import database, releases
from evokai.updates.channel import PROTOCOL, Channel, Request, write
from evokai.updates.docker import Docker, DockerError
from evokai.version import __version__

log = logging.getLogger("evokai.updater")

PROJECT = "com.docker.compose.project"
SERVICE = "com.docker.compose.service"
IMAGE = "com.docker.compose.image"
ONEOFF = "com.docker.compose.oneoff"
UPDATE = "io.evokai.update"
"""The label of the container an update created: the update's id."""
BEFORE = "before-update"
"""The local tag of the image that ran before the last update."""

ISSUER = "https://token.actions.githubusercontent.com"
COSIGN_IMAGE = (
    "ghcr.io/sigstore/cosign/cosign@"
    "sha256:ad281047f85c5e1fc6ffbc30c2b55be3b07b4032bef715a12122ce5829619aca"
)
"""cosign 2.6.5, the version that signs the images (scripts/sign-image.sh)."""

LOOK_EVERY = 2.0
"""Seconds between two looks at the request file."""
SIGN_EVERY = 30.0
"""Seconds between two signs of life, and between two checks of the install."""
LOOK_AGAIN = 6.0
"""The same, while the install cannot be updated."""
STARTS = 3
"""Restarts of the new container after which it is given up."""

_PINNED = re.compile(r"v?\d+(\.\d+)*([-+.].*)?\Z")

PROBE = """
import os, urllib.request
from importlib.metadata import version
port = os.environ.get("EVOKAI_PORT", "8787")
base = os.environ.get("EVOKAI_BASE_PATH", "/agent").rstrip("/")
urllib.request.urlopen(f"http://127.0.0.1:{port}{base}/health", timeout=5).read()
print("version=" + version("evokai"))
"""


class UpdaterSettings(BaseSettings):
    """The updater's own configuration: never taken from a request."""

    model_config = SettingsConfigDict(
        env_prefix="EVOKAI_UPDATER_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    project: str = ""
    """``EVOKAI_UPDATER_PROJECT``: the Compose project of the service."""
    service: str = "evokai"
    """``EVOKAI_UPDATER_SERVICE``: the service's name in it."""
    image: str = "ghcr.io/giordyfish/evokai"
    """``EVOKAI_UPDATER_IMAGE``: the repository releases are installed from, without a tag."""
    flavour: str = Field(default="", pattern=r"^(|voice|full)$")
    """``EVOKAI_UPDATER_FLAVOUR``: which image of a release: empty (lite), ``voice`` or ``full``."""
    signature: str = Field(default="required", pattern=r"^(required|off)$")
    """``EVOKAI_UPDATER_SIGNATURE``: ``off`` installs images nobody signed (your own mirror)."""
    timeout_seconds: float = Field(default=600, ge=30, le=7_200)
    """``EVOKAI_UPDATER_TIMEOUT_SECONDS``: how long the new version may take to migrate the
    database and answer, before the old one is put back."""
    docker_socket: str = "/var/run/docker.sock"
    """``EVOKAI_UPDATER_DOCKER_SOCKET``: the Docker socket."""


class UpdateError(Exception):
    """An update that cannot go on."""

    def __init__(self, code: str, detail: str = "") -> None:
        """Say why.

        Args:
            code: One of the reasons the console explains.
            detail: The words of what failed, for the person who looks into it.
        """
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code, self.detail = code, detail


def _now() -> str:
    return datetime.now(UTC).isoformat()


def split(ref: str) -> tuple[str, str]:
    """An image reference in two.

    Returns:
        (repository, tag), the tag empty for a digest and ``latest`` when there is none.
    """
    if "@" in ref:
        return ref.partition("@")[0], ""
    head, sep, tag = ref.rpartition(":")
    return (head, tag) if sep and "/" not in tag else (ref, "latest")


def successor(
    old: dict[str, Any], old_image: dict[str, Any], ref: str, compose_image: str, update: str
) -> dict[str, Any]:
    """The configuration of the container that takes the place of another, with a new image.

    What the old container only had from its image is left out, so the new image's own values
    apply; what the person configured stays.

    Args:
        old: The container to replace.
        old_image: Its image.
        ref: The image reference to run.
        compose_image: The id Compose compares with its label, to tell whether to recreate it.
        update: The update's id.

    Returns:
        The body of ``POST /containers/create``.
    """
    config = dict(old["Config"])
    was = old_image.get("Config") or {}
    given = set(was.get("Env") or [])
    config["Env"] = [e for e in config.get("Env") or [] if e not in given]
    labels = was.get("Labels") or {}
    config["Labels"] = {
        **{k: v for k, v in (config.get("Labels") or {}).items() if labels.get(k) != v},
        IMAGE: compose_image,
        UPDATE: update,
    }
    for key in ("Cmd", "Entrypoint", "WorkingDir", "User", "Healthcheck", "StopSignal", "Volumes"):
        if key in config and config[key] == was.get(key):
            del config[key]
    short = old["Id"][:12]
    if config.get("Hostname") == short:
        del config["Hostname"]
    config.pop("MacAddress", None)
    config["Image"] = ref
    networks = {}
    for name, end in (old.get("NetworkSettings", {}).get("Networks") or {}).items():
        kept = {k: end.get(k) for k in ("IPAMConfig", "Links", "DriverOpts") if end.get(k)}
        if aliases := [a for a in end.get("Aliases") or [] if a != short]:
            kept["Aliases"] = aliases
        networks[name] = kept
    return {
        **config,
        "HostConfig": old["HostConfig"],
        "NetworkingConfig": {"EndpointsConfig": networks},
    }


class Updater:
    """Keeps one install's service up to date, on request."""

    def __init__(
        self,
        settings: UpdaterSettings,
        docker: Docker,
        channel: Channel,
        releases_url: str,
        backups: Path,
        *,
        fetch: Callable[[str], list[releases.Release] | None] = releases.fetch,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Nothing is called yet.

        Args:
            settings: The updater's configuration.
            docker: The engine.
            channel: The folders shared with the service.
            releases_url: The release list.
            backups: Where Postgres dumps go.
            fetch: Reads the release list (tests).
            sleep: Waits (tests).
            clock: Measures (tests).
        """
        self.settings, self.docker, self.channel = settings, docker, channel
        self.releases_url, self.backups = releases_url, backups
        self.fetch, self.sleep, self.clock = fetch, sleep, clock
        self.state: dict[str, Any] = channel.state() or {}
        self.trouble: str | None = "starting"
        self._database_ok = ""

    # The install

    def _found(self, service: str) -> list[dict[str, Any]]:
        return self.docker.containers({
            PROJECT: self.settings.project,
            SERVICE: service,
            ONEOFF: "False",
        })

    def _neighbour(self, service: str) -> str | None:
        running = [c for c in self._found(service) if c.get("State") == "running"]
        return running[0]["Id"] if len(running) == 1 else None

    def _service(self) -> dict[str, Any]:
        found = self._found(self.settings.service)
        if len(found) != 1 or found[0].get("State") != "running":
            raise UpdateError("service", f"{len(found)} containers")
        service = self.docker.container(found[0]["Id"])
        if service is None:
            raise UpdateError("service", "gone")
        return service

    def _database(self, service: dict[str, Any]) -> database.Backup:
        how = database.of_service(self.docker, service, self._neighbour, self.backups, self.sleep)
        if how is None:
            raise UpdateError("database")
        return how

    def _ready_database(self, service: dict[str, Any]) -> database.Backup:
        """The database once it answers: after a restart of the machine it may need a moment.

        Returns:
            How to restore it.
        """
        for wait in (2, 5, 10, 20, 40, 60):
            how = database.of_service(
                self.docker, service, self._neighbour, self.backups, self.sleep
            )
            if how is not None and not how.problem():
                return how
            self.sleep(wait)
        return self._database(service)

    def _checked(self) -> dict[str, Any]:
        """The service, when this updater can update it.

        Returns:
            Its container.

        Raises:
            UpdateError: It cannot, and why.
        """
        service = self._service()
        repository, tag = split(service["Config"]["Image"])
        if repository != self.settings.image or not tag or _PINNED.match(tag):
            raise UpdateError("image", service["Config"]["Image"])
        env = database.environment(service)
        truth = {"1", "true", "yes", "on", "t", "y"}
        full = env.get("EVOKAI_IMAGE_FLAVOUR") == "full" and self.settings.flavour != "full"
        voice = env.get("EVOKAI_VOICE_ENABLED", "").lower() in truth and not self.settings.flavour
        if full or voice:
            raise UpdateError("flavour")
        if env.get("EVOKAI_AUTO_MIGRATE", "").lower() not in truth:
            raise UpdateError("migrate")
        state_dir = env.get("EVOKAI_STATE_DIR")
        if state_dir and not database.on_volume(service, state_dir):
            raise UpdateError("storage", state_dir)
        if service["Id"] != self._database_ok:
            if self._database(service).problem():
                raise UpdateError("database")
            self._database_ok = service["Id"]
        return service

    def look(self) -> None:
        """Note whether this install can be updated, for the console."""
        try:
            self._checked()
            self.trouble = None
        except UpdateError as e:
            self.trouble = e.code
        except (DockerError, database.DatabaseError, KeyError, TypeError) as e:
            log.warning("the install cannot be read: %s", e)
            self.trouble = "docker"

    def sign(self) -> None:
        """Say that the updater is here."""
        write(
            self.channel.updater_file,
            {
                "protocol": PROTOCOL,
                "version": __version__,
                "at": time.time(),
                "problem": self.trouble,
            },
        )

    # The journal

    def _note(self, **changes: Any) -> None:
        self.state = {**self.state, **changes}
        write(self.channel.state_file, self.state)

    def _step(self, step: str, **changes: Any) -> None:
        log.info("%s: %s", self.state.get("to"), step)
        self._note(step=step, stepAt=_now(), **changes)

    def _end(self, outcome: str, error: UpdateError | None = None) -> None:
        if error:
            log.error("%s: %s, %s", self.state.get("to"), outcome, error)
        else:
            log.info("%s: %s", self.state.get("to"), outcome)
        reason = {"code": error.code, "detail": error.detail[:500]} if error else None
        self._note(outcome=outcome, error=reason, finishedAt=_now())

    # An update

    def pending(self) -> Request | None:
        """The request to run now.

        Returns:
            One made just now that this updater has not run yet.
        """
        request = self.channel.request()
        if request is None or request.id == self.state.get("id") or not request.fresh():
            return None
        return request

    def run(self, request: Request) -> None:
        """Run a request to its end; what goes wrong is in the state, never raised."""
        self.state = {
            "protocol": PROTOCOL,
            "id": request.id,
            "from": None,
            "to": request.version,
            "startedAt": _now(),
            "finishedAt": None,
            "outcome": None,
            "error": None,
        }
        try:
            self._step("check")
            service, digest = self._check(request.version)
            self._step("download")
            image = self._download(request.version, digest)
        except Exception as e:
            self._end("refused", self._reason(e))
            return
        try:
            self._backup(service)
            self._replace(image)
            self._wait()
        except Exception as e:
            self._undo(self._reason(e))
            return
        self._finish()

    def recover(self) -> None:
        """Bring an update that was interrupted to its end."""
        if not self.state.get("id") or self.state.get("outcome"):
            return
        step = self.state.get("step")
        log.warning("%s: interrupted at %s", self.state.get("to"), step)
        if step in {None, "check", "download"}:
            self._end("refused", UpdateError("interrupted"))
        elif step == "wait":
            try:
                self._wait()
            except Exception as e:
                self._undo(self._reason(e))
                return
            self._finish()
        elif step == "finish":
            self._finish()
        else:
            why = self.state.get("why") or {"code": "interrupted", "detail": ""}
            self._undo(UpdateError(why["code"], why["detail"]))

    @staticmethod
    def _reason(e: Exception) -> UpdateError:
        if isinstance(e, UpdateError):
            return e
        if isinstance(e, DockerError):
            return UpdateError("docker", str(e))
        if isinstance(e, database.DatabaseError):
            return UpdateError("backup", str(e))
        log.error("unexpected", exc_info=e)
        return UpdateError("internal", type(e).__name__)

    def _version(self, id_: str) -> str | None:
        """The version a container answers as.

        Returns:
            Its version, or None while it does not answer.
        """
        try:
            done = self.docker.execute(id_, ["python", "-I", "-c", PROBE], timeout=20)
        except DockerError:
            return None
        m = re.search(r"^version=(\S+)$", done.output, re.MULTILINE)
        return m.group(1) if done.code == 0 and m else None

    def _check(self, version: str) -> tuple[dict[str, Any], str]:
        service = self._checked()
        current = self._version(service["Id"])
        running = releases.running(current or "")
        if running is None:
            raise UpdateError("service", "it does not answer")
        self._note(**{"from": current})
        published = self.fetch(self.releases_url)
        if published is None:
            raise UpdateError("releases")
        if version not in {r.version for r in published}:
            raise UpdateError("unknown_version")
        if Version(version) <= running:
            raise UpdateError("not_newer")
        ref = f"{self.settings.image}:{self._tag(version)}"
        try:
            digest = self.docker.digest(ref)
        except DockerError as e:
            raise UpdateError("registry", str(e)) from e
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise UpdateError("registry", "no digest")
        self._verify(version, digest)
        return service, digest

    def _tag(self, version: str) -> str:
        return f"{version}-{self.settings.flavour}" if self.settings.flavour else version

    def _verify(self, version: str, digest: str) -> None:
        """The digest must be signed by the release workflow, for the tag of this version.

        Raises:
            UpdateError: It is not, or that could not be checked.
        """
        if self.settings.signature == "off":
            log.warning("%s: signature not checked (EVOKAI_UPDATER_SIGNATURE=off)", version)
            return
        who = f"https://github.com/{releases.REPOSITORY}/.github/workflows/release.yml"
        try:
            if self.docker.image(COSIGN_IMAGE) is None:
                self.docker.pull(*COSIGN_IMAGE.split("@"))
            proxies = [f"{k}={v}" for k, v in os.environ.items() if k.lower().endswith("_proxy")]
            done = self.docker.run(
                {
                    "Image": COSIGN_IMAGE,
                    "Cmd": [
                        "verify",
                        f"{self.settings.image}@{digest}",
                        f"--certificate-identity={who}@refs/tags/v{version}",
                        f"--certificate-oidc-issuer={ISSUER}",
                    ],
                    "Env": ["HOME=/tmp", *proxies],
                    "HostConfig": {
                        "ReadonlyRootfs": True,
                        "Tmpfs": {"/tmp": "mode=1777"},  # ruff: ignore[hardcoded-temp-file] (inside the helper)
                        "CapDrop": ["ALL"],
                        "SecurityOpt": ["no-new-privileges"],
                    },
                },
                timeout=120,
            )
        except DockerError as e:
            raise UpdateError("signature", str(e)) from e
        if done.code != 0:
            raise UpdateError("signature", done.output.strip()[-300:])

    def _download(self, version: str, digest: str) -> str:
        """Pull the image by its digest.

        Returns:
            Its id on this machine.

        Raises:
            UpdateError: It did not arrive, or it is not that version.
        """
        try:
            self.docker.pull(self.settings.image, digest)
        except DockerError as e:
            raise UpdateError("download", str(e)) from e
        image = self.docker.image(f"{self.settings.image}@{digest}")
        if image is None:
            raise UpdateError("download", "the image is not here")
        labels = (image.get("Config") or {}).get("Labels") or {}
        if labels.get("org.opencontainers.image.version") != version:
            raise UpdateError("version", "the image says it is another version")
        return image["Id"]

    def _backup(self, service: dict[str, Any]) -> None:
        self._step(
            "backup",
            container=service["Id"],
            name=service["Name"].lstrip("/"),
            image=service["Image"],
            ref=service["Config"]["Image"],
        )
        how = self._database(service)
        self.docker.stop(service["Id"])
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self._note(copy=how.save(f"evokai-{stamp}-{self.state['from']}"))

    def _replace(self, image: str) -> None:
        s = self.state
        self._step("replace")
        old = self.docker.container(s["container"])
        was = self.docker.image(s["image"])
        if old is None or was is None:
            raise UpdateError("service", "gone")
        repository, tag = split(s["ref"])
        # The image kept from the update before this one is not needed any more: without this one
        # stays on the disk for every update. A tag the person gave it keeps it.
        kept = self.docker.image(f"{repository}:{BEFORE}")
        if kept and kept["Id"] != s["image"]:
            digests = [d for d in kept.get("RepoDigests") or [] if d.startswith(f"{repository}@")]
            for ref in (f"{repository}:{BEFORE}", *digests):
                self.docker.untag(ref)
        self.docker.tag(s["image"], repository, BEFORE)
        self.docker.rename(old["Id"], f"{s['name']}-{BEFORE}")
        # Compose starts what this tag names: it must be the running version, also tomorrow.
        self.docker.tag(image, repository, tag)
        platform = (old.get("ImageManifestDescriptor") or {}).get("platform")
        known = self.docker.image_for(image, platform) or image
        new = self.docker.create(successor(old, was, s["ref"], known, s["id"]), s["name"])
        # From here the new version may have changed the database.
        self._step("wait", started=True)
        self.docker.start(new)

    def _new(self) -> str | None:
        found = self.docker.containers({UPDATE: self.state["id"]})
        if found:
            return found[0]["Id"]
        # Compose, run meanwhile, made the container again without the label: it has the name.
        now = self.docker.container(self.state["name"]) if self.state.get("started") else None
        return now["Id"] if now and now["Id"] != self.state["container"] else None

    def _wait(self) -> None:
        """Until the new container answers twice as the new version.

        Raises:
            UpdateError: It stopped, answers as another version, or took too long.
        """
        id_ = self._new()
        if id_ is None:
            raise UpdateError("start", "no container")
        # Interrupted between creating and starting it: starting it again does nothing.
        self.docker.start(id_)
        end, good = self.clock() + self.settings.timeout_seconds, 0
        while self.clock() < end:
            self.sleep(3)
            now = self.docker.container(id_)
            if now is None:
                raise UpdateError("start", "the container is gone")
            if now.get("RestartCount", 0) >= STARTS or now["State"]["Status"] in {"exited", "dead"}:
                raise UpdateError("start", "the new version stops as soon as it starts")
            version = self._version(id_) if now["State"]["Status"] == "running" else None
            if version is not None and version != self.state["to"]:
                raise UpdateError("version", f"it answers as {version}")
            good = good + 1 if version else 0
            if good == 2:
                return
        raise UpdateError("health", f"no answer in {self.settings.timeout_seconds:.0f} seconds")

    def _finish(self) -> None:
        """The new version runs: what is left of the old one goes."""
        self._step("finish")
        with contextlib.suppress(DockerError):
            self.docker.remove(self.state["container"])
        self._end("installed")

    def _undo(self, error: UpdateError) -> None:
        """Put the old version and its database back."""
        self._step("undo", why={"code": error.code, "detail": error.detail[:500]})
        try:
            self._back()
        except Exception as e:
            again = self._reason(e)
            self._end("broken", UpdateError(error.code, f"{error.detail} / {again}"))
            return
        self._end("restored", error)

    def _back(self) -> None:
        s = self.state
        old = self.docker.container(s["container"])
        if old is None:
            raise UpdateError("service", "the old container is gone")
        new = self._new()
        if new is not None:
            log.error("the new version's last lines:\n%s", self.docker.logs(new))
            self.docker.remove(new)
        repository, tag = split(s["ref"])
        self.docker.tag(s["image"], repository, tag)
        if s.get("started") and s.get("copy") and not s.get("copied"):
            self._ready_database(old).restore(s["copy"], s["id"])
            self._note(copied=True)
        if old["Name"].lstrip("/") != s["name"]:
            self.docker.rename(old["Id"], s["name"])
        self.docker.start(old["Id"])
        end = self.clock() + self.settings.timeout_seconds
        while self.clock() < end:
            if self._version(old["Id"]):
                return
            self.sleep(3)
        raise UpdateError("health", "the old version does not answer")

    # The program

    def serve(self, stop: threading.Event) -> None:
        """Recover, then answer requests until stopped."""
        beat = threading.Thread(target=self._beat, args=(stop,), daemon=True)
        beat.start()
        self.recover()
        looked = float("-inf")
        while not stop.is_set():
            # An install that is starting is looked at again soon.
            if self.clock() - looked >= (SIGN_EVERY if self.trouble is None else LOOK_AGAIN):
                was = self.trouble
                self.look()
                looked = self.clock()
                if self.trouble != was:
                    log.info("ready" if self.trouble is None else f"not ready: {self.trouble}")
                    self.sign()
            if (request := self.pending()) is not None:
                self.run(request)
                looked = float("-inf")
            stop.wait(LOOK_EVERY)

    def _beat(self, stop: threading.Event) -> None:
        while True:
            with contextlib.suppress(OSError):
                self.sign()
            if stop.wait(SIGN_EVERY):
                return


def main(updates_dir: str | None, releases_url: str) -> int:
    """``evokai updater``.

    Args:
        updates_dir: ``EVOKAI_UPDATES_DIR``.
        releases_url: ``EVOKAI_UPDATE_RELEASES_URL``.

    Returns:
        Exit code.
    """
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = UpdaterSettings()
    if not updates_dir or not settings.project:
        log.error("EVOKAI_UPDATES_DIR and EVOKAI_UPDATER_PROJECT are needed")
        return 2
    folder = Path(updates_dir)
    stop = threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    updater = Updater(
        settings,
        Docker(settings.docker_socket),
        Channel(folder),
        releases_url,
        folder / "backups",
    )
    log.info("%s", json.dumps({"updater": __version__, **settings.model_dump(mode="json")}))
    updater.serve(stop)
    return 0
