"""A small client of the Docker Engine API over its Unix socket (standard library only).

Only what the updater needs. Commands inside a container (``execute``) can take a file as input
and write their output to one, so a database dump never sits in memory.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import socket
import struct
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from typing import IO, Any
from urllib.parse import quote, urlencode

SOCKET = "/var/run/docker.sock"
API = (1, 44)
"""The oldest Engine API this works with: Docker 25."""
API_KNOWN = (1, 49)
"""The newest one it asks for (Docker 28), when the engine has it."""
KEPT = 20_000
"""Bytes of a command's output kept for the logs."""


class DockerError(Exception):
    """The engine refused, or did not answer."""

    def __init__(self, message: str, status: int = 0) -> None:
        """Keep the engine's words.

        Args:
            message: What it said.
            status: The HTTP status, 0 when there was no answer.
        """
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Done:
    """A command that ended."""

    code: int
    output: str
    """The end of what it wrote (what did not go to a file)."""


class _Connection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("docker", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def _version(text: object) -> tuple[int, ...]:
    try:
        return tuple(int(p) for p in str(text).split("."))
    except ValueError:
        return (0,)


def frames(stream: IO[bytes]) -> Iterator[tuple[int, bytes]]:
    """Split the engine's joined output into its streams.

    Yields:
        (1 for stdout or 2 for stderr, bytes).
    """
    while len(head := stream.read(8)) == 8:
        kind, size = struct.unpack(">BxxxL", head)
        while size:
            data = stream.read(min(size, 65_536))
            if not data:
                return
            size -= len(data)
            yield kind, data


class Docker:
    """The engine behind one socket."""

    def __init__(self, path: str = SOCKET) -> None:
        """Nothing is called yet.

        Args:
            path: The socket.
        """
        self.path = path
        self._api = ""

    # Calls

    def _prefix(self) -> str:
        if not self._api:
            v = self._json("GET", "/version", None, 15)
            lowest, highest = _version(v.get("MinAPIVersion")), _version(v.get("ApiVersion"))
            if highest < API:
                raise DockerError(f"Docker API {v.get('ApiVersion')}: Docker 25 or later is needed")
            self._api = "/v" + ".".join(str(n) for n in max(min(API_KNOWN, highest), lowest))
        return self._api

    def _send(
        self, method: str, path: str, body: Any, timeout: float, headers: dict[str, str]
    ) -> tuple[_Connection, http.client.HTTPResponse]:
        conn = _Connection(self.path, timeout)
        data = None if body is None else json.dumps(body).encode()
        if data is not None:
            headers = {"Content-Type": "application/json", **headers}
        try:
            conn.request(method, path, data, headers)
            r = conn.getresponse()
            if r.status >= 400:
                raw = r.read(KEPT).decode("utf-8", "replace")
                with contextlib.suppress(ValueError, AttributeError):
                    raw = json.loads(raw).get("message") or raw
                raise DockerError(raw.strip()[:500], r.status)
        except (OSError, http.client.HTTPException) as e:
            conn.close()
            raise DockerError(f"{type(e).__name__}: {e}") from e
        except DockerError:
            conn.close()
            raise
        return conn, r

    def _json(self, method: str, path: str, body: Any, timeout: float) -> Any:
        conn, r = self._send(method, path, body, timeout, {})
        try:
            raw = r.read()
        except (OSError, http.client.HTTPException) as e:
            raise DockerError(f"{type(e).__name__}: {e}") from e
        finally:
            conn.close()
        return json.loads(raw) if raw.strip() else None

    def call(
        self,
        method: str,
        path: str,
        query: dict[str, Any] | None = None,
        body: Any = None,
        timeout: float = 60,
    ) -> Any:
        """Call the engine.

        Returns:
            The JSON of the answer (None for an empty one); ``DockerError`` on a refusal.
        """
        q = f"?{urlencode(query)}" if query else ""
        return self._json(method, f"{self._prefix()}{path}{q}", body, timeout)

    def _maybe(self, method: str, path: str) -> Any:
        """Call the engine about something that may not exist.

        Returns:
            The JSON of the answer, None when it does not exist.

        Raises:
            DockerError: Another refusal.
        """
        try:
            return self.call(method, path)
        except DockerError as e:
            if e.status == 404:
                return None
            raise

    # Containers

    def containers(self, labels: dict[str, str]) -> list[dict[str, Any]]:
        """Containers with these labels, stopped ones included.

        Returns:
            Their summaries.
        """
        filters = json.dumps({"label": [f"{k}={v}" for k, v in labels.items()]})
        return self.call("GET", "/containers/json", {"all": "1", "filters": filters})

    def container(self, id_: str) -> dict[str, Any] | None:
        """A container's configuration and state.

        Returns:
            What the engine says, or None when there is no such container.
        """
        return self._maybe("GET", f"/containers/{quote(id_)}/json")

    def create(self, config: dict[str, Any], name: str | None = None) -> str:
        """Create a container.

        Returns:
            Its id.
        """
        query = {"name": name} if name else None
        return self.call("POST", "/containers/create", query, config)["Id"]

    def start(self, id_: str) -> None:
        """Start a container (nothing happens when it runs)."""
        self.call("POST", f"/containers/{id_}/start")

    def stop(self, id_: str, seconds: int = 30) -> None:
        """Stop a container, killing it after a grace period."""
        self.call("POST", f"/containers/{id_}/stop", {"t": seconds}, timeout=seconds + 60)

    def rename(self, id_: str, name: str) -> None:
        """Give a container another name."""
        self.call("POST", f"/containers/{id_}/rename", {"name": name})

    def remove(self, id_: str) -> None:
        """Delete a container, running or not (its named volumes stay)."""
        self._maybe("DELETE", f"/containers/{id_}?force=1")

    def logs(self, id_: str, lines: int = 60) -> str:
        """The end of a container's output.

        Returns:
            Its text.
        """
        query = urlencode({"stdout": 1, "stderr": 1, "tail": lines})
        conn, r = self._send("GET", f"{self._prefix()}/containers/{id_}/logs?{query}", None, 30, {})
        try:
            data = b"".join(part for _, part in frames(r))
        finally:
            conn.close()
        return data[-KEPT:].decode("utf-8", "replace")

    def run(self, config: dict[str, Any], timeout: float = 300) -> Done:
        """Run a container to its end and delete it.

        Returns:
            Its exit code and output.
        """
        id_ = self.create(config)
        try:
            self.start(id_)
            code = self.call("POST", f"/containers/{id_}/wait", timeout=timeout)["StatusCode"]
            return Done(code, self.logs(id_))
        finally:
            self.remove(id_)

    def execute(
        self,
        id_: str,
        command: list[str],
        *,
        stdin: IO[bytes] | None = None,
        stdout: IO[bytes] | None = None,
        timeout: float = 60,
    ) -> Done:
        """Run a command inside a running container.

        Args:
            id_: The container.
            command: The command and its arguments (no shell).
            stdin: What it reads.
            stdout: Where its output goes (its errors are always returned).
            timeout: The longest silence allowed, in seconds.

        Returns:
            Its exit code and output.

        Raises:
            DockerError: The engine refused, or the connection broke.
        """
        exec_id = self.call(
            "POST",
            f"/containers/{id_}/exec",
            body={
                "AttachStdin": stdin is not None,
                "AttachStdout": True,
                "AttachStderr": True,
                "Cmd": command,
            },
        )["Id"]
        conn, r = self._send(
            "POST",
            f"{self._prefix()}/exec/{exec_id}/start",
            {"Detach": False, "Tty": False},
            timeout,
            {"Connection": "Upgrade", "Upgrade": "tcp"},
        )
        kept = bytearray()
        feeder = None
        # After the switch the connection carries the command's streams, in both directions.
        stream: IO[bytes] = r.fp if r.status == 101 else r
        try:
            if stdin is not None:
                feeder = threading.Thread(target=self._feed, args=(conn.sock, stdin), daemon=True)
                feeder.start()
            for kind, data in frames(stream):
                if kind == 1 and stdout is not None:
                    stdout.write(data)
                else:
                    kept = (kept + data)[-KEPT:]
        except (OSError, http.client.HTTPException) as e:
            raise DockerError(f"{type(e).__name__}: {e}") from e
        finally:
            conn.close()
            if feeder is not None:
                feeder.join(5)
        code = self.call("GET", f"/exec/{exec_id}/json").get("ExitCode")
        return Done(-1 if code is None else int(code), kept.decode("utf-8", "replace"))

    @staticmethod
    def _feed(sock: socket.socket, source: IO[bytes]) -> None:
        # A command that ends before reading everything closes the connection: its code says why.
        with contextlib.suppress(OSError):
            while data := source.read(65_536):
                sock.sendall(data)
            sock.shutdown(socket.SHUT_WR)

    # Images

    def image(self, ref: str) -> dict[str, Any] | None:
        """An image on this machine.

        Returns:
            What the engine says, or None when it is not here.
        """
        return self._maybe("GET", f"/images/{quote(ref, safe='/:@')}/json")

    def image_for(self, ref: str, platform: dict[str, Any] | None) -> str | None:
        """The id Compose knows an image by: with the containerd image store, its platform's.

        Args:
            ref: The image.
            platform: The platform a container of it runs on, where the engine says so.

        Returns:
            The id, or None when the image is not here.
        """
        path = f"/images/{quote(ref, safe='/:@')}/json"
        if platform:
            path += "?" + urlencode({"platform": json.dumps(platform)})
        found = self._maybe("GET", path)
        return found["Id"] if found else None

    def digest(self, ref: str) -> str:
        """The digest a tag has in its registry now.

        Returns:
            ``sha256:...``.
        """
        found = self.call("GET", f"/distribution/{quote(ref, safe='/:@')}/json", timeout=60)
        return found["Descriptor"]["digest"]

    def pull(self, repository: str, digest: str) -> None:
        """Download an image by its digest.

        Raises:
            DockerError: The registry refused, or the download broke.
        """
        query = urlencode({"fromImage": repository, "tag": digest})
        conn, r = self._send("POST", f"{self._prefix()}/images/create?{query}", None, 900, {})
        try:
            for line in r:
                event = json.loads(line) if line.strip() else {}
                if event.get("error"):
                    raise DockerError(str(event["error"])[:500])
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise DockerError(f"{type(e).__name__}: {e}") from e
        finally:
            conn.close()

    def tag(self, image: str, repository: str, tag: str) -> None:
        """Point a tag of this machine at an image."""
        self.call(
            "POST", f"/images/{quote(image, safe='/:@')}/tag", {"repo": repository, "tag": tag}
        )

    def untag(self, ref: str) -> None:
        """Remove a tag, and the image with it when nothing else uses it."""
        with contextlib.suppress(DockerError):
            self.call("DELETE", f"/images/{quote(ref, safe='/:@')}", timeout=120)
