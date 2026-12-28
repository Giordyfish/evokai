"""Code interpreters: where ``code_run`` executes Python, isolated from Evokai and the network.

Two implementations. AgentCore takes a session per call; Azure takes one per call too, unless the
caller names a session to keep (``code_run`` names one per conversation, so the files of one call
are there for the next; a conversation is one person's, so one person's data never meets
another's):

- Amazon Bedrock AgentCore Code Interpreter (``EVOKAI_CODE_SANDBOX=agentcore``, the default): start,
  write the input files, execute, list and read ``output/``, stop. The AWS-managed interpreter
  ``aws.codeinterpreter.v1`` runs in sandbox network mode (no internet; the session has no
  execution role, so no AWS resource either).
- Azure Container Apps dynamic sessions, a Python code interpreter session pool
  (``EVOKAI_CODE_SANDBOX=azure``, :class:`ContainerAppsInterpreter`): each session is isolated by a
  Hyper-V boundary; Evokai reaches the pool's management endpoint with a Microsoft Entra ID token of
  its managed identity (Azure ContainerApps Session Executor role). It can also read back the
  documents the code saved (``delivers_files``), for the person to download.

boto3 is synchronous: a call runs in a thread. Past the timeout the session is stopped from
another thread, which ends the execution server side; what the sandbox printed until then is lost.

No local fallback is shipped: running untrusted model-written code in Evokai's own container, or a
container next to it, is not made safe by this module (see ``docs/code.md``).
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

log = logging.getLogger("evokai.sandbox")

EU_PREFIX = "eu-"
"""Only regions whose name starts with this are used."""
OUTPUT_DIR = "output"
INPUT_DIR = "input"
IMAGE_TYPES = frozenset({"image/png", "image/jpeg"})
TEXT_TYPES = frozenset({
    "text/csv",
    "text/plain",
    "text/markdown",
    "application/json",
    "text/tab-separated-values",
})
TEXT_SUFFIXES = (".csv", ".txt", ".md", ".json", ".tsv")
MAX_IMAGES = 3
MAX_IMAGE_BYTES = 512 * 1024
MAX_TEXT_FILES = 4


@dataclass
class OutputFile:
    """A file the code left in ``output/``."""

    name: str
    media_type: str
    text: str | None = None
    data: bytes | None = None

    @property
    def size(self) -> int:
        """Bytes (or characters of a text).

        Returns:
            The size.
        """
        return len(self.data) if self.data is not None else len(self.text or "")


@dataclass
class Execution:
    """What one call did."""

    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    error: bool = False
    timed_out: bool = False
    files: list[OutputFile] = field(default_factory=list)
    """Images and text files read back (within the caps)."""
    delivered: list[OutputFile] = field(default_factory=list)
    """Files of ``output/`` read back whole for the person (bytes), as the call's
    ``deliver`` policy allows."""
    undelivered: list[str] = field(default_factory=list)
    """Files the person would get but that are over the policy's size or count."""
    skipped: list[str] = field(default_factory=list)
    """Output files listed but not read (another type, or over the caps)."""
    session_ms: int = 0
    """From the session's start to its stop: what is billed."""
    execution_ms: int = 0
    session_id: str = ""
    new_session: bool = True
    """Whether the call started its session (a kept one found from an earlier call: False)."""


class Interpreter(Protocol):
    """A place to run code.

    An interpreter may also name its entry in the provider catalog (``processor``, for the data
    protection profile) and the model its usage records carry (``usage_model``); without them it
    is taken for AgentCore.
    """

    kind: str
    region: str
    identifier: str

    async def run(
        self,
        code: str,
        files: Sequence[tuple[str, str | bytes]],
        *,
        timeout: float,
        session: str | None = None,
        deliver: Any = None,
    ) -> Execution:
        """Run Python with some input files; collect stdout, stderr and ``output/``.

        ``session`` and ``deliver`` are used only by an interpreter that says so
        (``keeps_sessions``, ``delivers_files``); others run a fresh session and ignore them.
        """
        ...


def eu_region(region: str | None) -> bool:
    """Whether a region is in the EU (the only ones the sandbox runs in).

    Returns:
        True for ``eu-*``.
    """
    return bool(region) and str(region).startswith(EU_PREFIX)


def _media_type(name: str, given: str | None) -> str:
    if given:
        return given
    lower = name.lower()
    if lower.endswith(".png"):
        return "image/png"
    if lower.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if lower.endswith(".csv"):
        return "text/csv"
    if lower.endswith(".json"):
        return "application/json"
    return "text/plain" if lower.endswith(TEXT_SUFFIXES) else "application/octet-stream"


def _is_text(name: str, media: str) -> bool:
    return media in TEXT_TYPES or media.startswith("text/") or name.lower().endswith(TEXT_SUFFIXES)


class AgentCoreInterpreter:
    """Amazon Bedrock AgentCore Code Interpreter, one session per call."""

    kind = "agentcore"
    processor = "agentcore-code-interpreter"
    usage_model = "agentcore:code-interpreter"

    def __init__(
        self,
        region: str,
        identifier: str = "aws.codeinterpreter.v1",
        *,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        """Configure the interpreter (the client is made on first use).

        Args:
            region: An EU region where AgentCore built-in tools are available.
            identifier: The code interpreter (the AWS-managed one by default).
            client_factory: Makes the ``bedrock-agentcore`` client (tests pass a fake).

        Raises:
            ValueError: A region outside the EU.
        """
        if not eu_region(region):
            raise ValueError(f"code interpreter region must be in the EU, not {region}")
        self.region = region
        self.identifier = identifier
        self._factory = client_factory
        self._client: Any = None
        self._lock = threading.Lock()

    @property
    def client(self) -> Any:
        """The ``bedrock-agentcore`` client (thread-safe, one per process).

        Returns:
            The client.
        """
        with self._lock:
            if self._client is None:
                self._client = self._factory() if self._factory else self._make_client()
            return self._client

    def _make_client(self) -> Any:
        import boto3
        from botocore.config import Config

        return boto3.client(
            "bedrock-agentcore",
            region_name=self.region,
            config=Config(
                connect_timeout=5,
                read_timeout=900,
                retries={"total_max_attempts": 2, "mode": "standard"},
                max_pool_connections=16,
            ),
        )

    async def run(
        self,
        code: str,
        files: Sequence[tuple[str, str | bytes]],
        *,
        timeout: float,
        session: str | None = None,
        deliver: Any = None,
    ) -> Execution:
        """Run Python in a fresh session.

        Args:
            code: The Python source.
            files: (name, text) written under ``input/`` first (bytes are read as UTF-8).
            timeout: Seconds for the whole call; past it the session is stopped.
            session: Ignored: every call has its own session here.
            deliver: Ignored: only images and text files come back.

        Returns:
            The execution (``timed_out`` when the timeout stopped it).
        """
        del session, deliver
        files = [
            (n, t if isinstance(t, str) else bytes(t).decode("utf-8", "replace")) for n, t in files
        ]
        out = Execution()
        state: dict[str, Any] = {}
        t0 = time.perf_counter()
        session_seconds = int(timeout) + 30
        task = asyncio.ensure_future(
            asyncio.to_thread(self._run, code, files, out, state, session_seconds)
        )
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout)
        except TimeoutError:
            state["cancel"] = True
            out.timed_out = True
            out.error = True
        finally:
            if "stopped" not in state and state.get("session"):
                await asyncio.to_thread(self._stop, state)
            if not task.done():
                task.add_done_callback(_consume)
        out.session_ms = round(state.get("ms", (time.perf_counter() - t0) * 1000))
        return out

    def _invoke(self, session: str, name: str, arguments: dict[str, Any]) -> list[dict[str, Any]]:
        r = self.client.invoke_code_interpreter(
            codeInterpreterIdentifier=self.identifier,
            sessionId=session,
            name=name,
            arguments=arguments,
        )
        results = []
        for event in r.get("stream") or []:
            if "result" in event:
                results.append(event["result"])
            else:
                problem = next(iter(event), "unknown")
                raise RuntimeError(f"code interpreter stream: {problem}")
        return results

    def _run(
        self,
        code: str,
        files: list[tuple[str, Any]],
        out: Execution,
        state: dict[str, Any],
        session_seconds: int,
    ) -> None:
        state["t0"] = time.perf_counter()
        started = self.client.start_code_interpreter_session(
            codeInterpreterIdentifier=self.identifier,
            name="evokai-code-run",
            sessionTimeoutSeconds=session_seconds,
        )
        state["session"] = out.session_id = str(started["sessionId"])
        try:
            if state.get("cancel"):
                return  # the call timed out while the session started
            if files:
                self._invoke(
                    out.session_id,
                    "writeFiles",
                    {"content": [{"path": f"{INPUT_DIR}/{n}", "text": t} for n, t in files]},
                )
            for result in self._invoke(
                out.session_id, "executeCode", {"language": "python", "code": code}
            ):
                if state.get("cancel"):
                    return
                sc = result.get("structuredContent") or {}
                out.stdout += str(sc.get("stdout") or "")
                out.stderr += str(sc.get("stderr") or "")
                if sc.get("exitCode") is not None:
                    out.exit_code = int(sc["exitCode"])
                out.execution_ms += round(float(sc.get("executionTime") or 0) * 1000)
                if not sc:
                    out.stdout += "".join(
                        str(c.get("text") or "")
                        for c in result.get("content") or []
                        if c.get("type") == "text"
                    )
                out.error = out.error or bool(result.get("isError"))
            self._collect(out)
        finally:
            self._stop(state)

    def _collect(self, out: Execution) -> None:
        """Read back the images and text files of ``output/`` (within the caps)."""
        listed = []
        for result in self._invoke(out.session_id, "listFiles", {"directoryPath": OUTPUT_DIR}):
            if result.get("isError"):
                return  # no output directory
            for c in result.get("content") or []:
                if c.get("type") not in {"resource_link", "resource"}:
                    continue
                uri = str(c.get("uri") or (c.get("resource") or {}).get("uri") or "")
                name = str(c.get("name") or uri.rsplit("/", 1)[-1])
                if name and c.get("description") != "Directory":
                    listed.append((name, _media_type(name, c.get("mimeType"))))
        wanted: list[str] = []
        images = texts = 0
        for name, media in sorted(listed):
            if media in IMAGE_TYPES and images < MAX_IMAGES:
                images += 1
                wanted.append(name)
            elif _is_text(name, media) and texts < MAX_TEXT_FILES:
                texts += 1
                wanted.append(name)
            else:
                out.skipped.append(name)
        if not wanted:
            return
        paths = [f"{OUTPUT_DIR}/{n}" for n in wanted]
        for result in self._invoke(out.session_id, "readFiles", {"paths": paths}):
            for c in result.get("content") or []:
                res = c.get("resource") or {}
                name = str(res.get("uri") or "").rsplit("/", 1)[-1]
                media = _media_type(name, res.get("mimeType"))
                blob = res.get("blob")
                if media in IMAGE_TYPES:
                    data = blob if isinstance(blob, bytes | bytearray) else None
                    if data is None or len(data) > MAX_IMAGE_BYTES:
                        out.skipped.append(name)
                        continue
                    out.files.append(OutputFile(name, media, data=bytes(data)))
                elif res.get("text") is not None:
                    out.files.append(OutputFile(name, media, text=str(res["text"])))
                elif isinstance(blob, bytes | bytearray):
                    out.files.append(
                        OutputFile(name, media, text=bytes(blob).decode("utf-8", "replace"))
                    )

    def _stop(self, state: dict[str, Any]) -> None:
        if "stopped" in state or not state.get("session"):
            return
        state["stopped"] = True
        state["ms"] = (time.perf_counter() - state.get("t0", time.perf_counter())) * 1000
        try:
            self.client.stop_code_interpreter_session(
                codeInterpreterIdentifier=self.identifier, sessionId=state["session"]
            )
        except Exception as e:
            log.warning("code_session_not_stopped", extra={"error": type(e).__name__})


def _consume(task: asyncio.Future[Any]) -> None:
    """Swallow the result of a call abandoned at its timeout (its session is already stopped)."""
    if not task.cancelled():
        task.exception()


AZURE_EUROPE = frozenset({
    "austriaeast", "belgiumcentral", "denmarkeast", "francecentral", "francesouth",
    "germanynorth", "germanywestcentral", "italynorth", "northeurope", "norwayeast", "norwaywest",
    "polandcentral", "spaincentral", "swedencentral", "switzerlandnorth", "switzerlandwest",
    "uksouth", "ukwest", "westeurope",
})  # fmt: skip
"""Azure regions in Europe (https://learn.microsoft.com/en-us/azure/reliability/regions-list),
the only ones the Azure sandbox runs in (like ``eu-*`` on AWS)."""

SESSIONS_API = "2025-10-02-preview"
"""Executions (``/executions``) and files (``/files``) of the code interpreter session pool."""
SESSION_API = "2025-02-02-preview"
"""Deleting a session (``DELETE /session``)."""
WORKDIR = "/mnt/data"
"""Where a session's files live; ``input/`` and ``output/`` are made under it."""
DELIVERED_DIR = "delivered"
"""Where a kept session moves what ``output/`` held before the next call (the code may reuse it)."""
MAX_TEXT_BYTES = 1_000_000
"""Bytes of a text file of ``output/`` read back for the model (it gets the first 4,000
characters of it anyway)."""

_PREPARE = """
import os as _o, shutil as _s
_w = {work!r}
_m = _o.path.join(_w, ".evokai-session")
print("new" if not _o.path.exists(_m) else "kept")
open(_m, "a").close()
for _d in ("input", "output", {delivered!r}):
    _o.makedirs(_o.path.join(_w, _d), exist_ok=True)
for _n in _o.listdir(_o.path.join(_w, "output")):
    _src, _dst = _o.path.join(_w, "output", _n), _o.path.join(_w, {delivered!r}, _n)
    if _o.path.isdir(_dst) and not _o.path.islink(_dst):
        _s.rmtree(_dst)
    elif _o.path.lexists(_dst):
        _o.remove(_dst)
    _s.move(_src, _dst)
_o.chdir(_w)
"""
"""Run before every call: the folders, an empty ``output/`` (what a kept session's earlier calls
left there moves to ``delivered/``), and the working directory. It prints ``new`` in a session
it has not prepared before (what an hour of the pool's price is charged on)."""

_OK = ("success", "succeeded")


def azure_region_of(endpoint: str) -> str:
    """The Azure region of a session pool's management endpoint.

    ``https://<region>.dynamicsessions.io/subscriptions/.../sessionPools/<name>``.

    Returns:
        The region (lower case), or an empty string.
    """
    host = (urlsplit(endpoint).hostname or "").lower()
    return host.split(".", 1)[0] if host.endswith(".dynamicsessions.io") else ""


class SessionPoolError(RuntimeError):
    """The session pool answered with an error (its HTTP status, never its body)."""

    def __init__(self, message: str, status: int = 0) -> None:
        """Keep the status.

        Args:
            message: What failed (the status, never the pool's body).
            status: The HTTP status.
        """
        super().__init__(message)
        self.status = status


class PoolFull(SessionPoolError):
    """The pool has no room for another session.

    It answered 429 when the session was allocated (its ``maxConcurrentSessions`` are all in
    use). Nothing ran and nothing was allocated.
    """


class ContainerAppsInterpreter:
    """Azure Container Apps dynamic sessions (Python code interpreter).

    A call runs in a new session that is deleted at its end, or, when the caller names one, in
    that session, which is kept: the next call with the same identifier finds the files (and the
    Python state) the earlier ones left, until the pool's cooldown ends it.

    REST, verified against a live pool in Italy North on 13 December 2026:

    - ``POST {pool}/executions?api-version=2025-10-02-preview&identifier=<id>`` with
      ``{"codeInputType": "inline", "executionType": "synchronous", "code": ...}`` answers
      ``{"status": "Succeeded", "result": {"stdout", "stderr", "executionResult",
      "executionTimeInMilliseconds"}}``;
    - ``POST {pool}/files?...&path=input`` (multipart, field ``file``) writes a file under
      ``/mnt/data/input``; ``GET {pool}/files?...&path=output`` lists a folder
      (``{"value": [{"name", "type", "sizeInBytes"}]}``); ``GET {pool}/files/<name>/content?...
      &path=output`` reads one (the pool refuses symlinks and ``..``);
    - ``DELETE {pool}/session?api-version=2025-02-02-preview&identifier=<id>`` ends a session;
    - the first request naming a new session answers 429 when the pool's ``maxConcurrentSessions``
      are all allocated (``PoolFull``).

    Bearer token for ``https://dynamicsessions.io/.default``. Output goes through the files API, not
    printed: an execution's output is rate limited (about 1 MB a second). An execution runs at
    most 220 seconds.
    https://learn.microsoft.com/en-us/azure/container-apps/sessions-code-interpreter
    """

    kind = "azure-sessions"
    processor = "azure-container-apps-sessions"
    usage_model = "azure:container-apps-sessions"
    keeps_sessions = True
    """A caller may name a session that outlives the call (one per conversation)."""
    delivers_files = True
    """Binary files of ``output/`` (documents) can be read back for the person."""
    takes_files = True
    """Binary files can be put under ``input/`` (the person's attachments, as they are)."""

    def __init__(
        self, endpoint: str, *, http: Any = None, token: Any = None, workdir: str = WORKDIR
    ) -> None:
        """Bind the session pool.

        Args:
            endpoint: The pool's management endpoint (``poolManagementEndpoint``).
            http: An ``httpx.AsyncClient`` (tests pass a mock transport).
            token: An async callable returning a bearer token (default: the managed identity).
            workdir: The sessions' file folder (``/mnt/data``; a test pool may use another).

        Raises:
            ValueError: The endpoint is not https, or not a session pool in a European region.
        """
        self.endpoint = endpoint.rstrip("/")
        self.region = azure_region_of(self.endpoint)
        if urlsplit(self.endpoint).scheme != "https":
            raise ValueError("the session pool endpoint must be https")
        if self.region not in AZURE_EUROPE:
            raise ValueError(
                "the session pool must be in a European Azure region, not "
                f"{self.region or endpoint}"
            )
        self.identifier = self.endpoint.rsplit("/", 1)[-1]
        self.workdir = workdir
        self._http = http
        self._token = token
        self._busy: dict[str, int] = {}

    @property
    def http(self) -> Any:
        """The HTTP client (made on first use).

        Returns:
            The client.
        """
        if self._http is None:
            import httpx

            self._http = httpx.AsyncClient(timeout=httpx.Timeout(240.0, connect=10.0))
        return self._http

    async def _headers(self) -> dict[str, str]:
        if self._token is None:
            from evokai.core.azure import DYNAMIC_SESSIONS, token_provider

            self._token = token_provider(DYNAMIC_SESSIONS)
        return {"Authorization": f"Bearer {await self._token()}"}

    @staticmethod
    def _check(r: Any) -> None:
        if r.status_code >= 400:
            raise SessionPoolError(f"session pool: HTTP {r.status_code}", r.status_code)

    def in_use(self, session: str) -> bool:
        """Whether a call of this process is running in a session now (never ended for room).

        Returns:
            True while a call runs in it.
        """
        return self._busy.get(session, 0) > 0

    async def _execute(self, session: str, code: str) -> dict[str, Any]:
        r = await self.http.post(
            f"{self.endpoint}/executions",
            params={"api-version": SESSIONS_API, "identifier": session},
            json={"codeInputType": "inline", "executionType": "synchronous", "code": code},
            headers=await self._headers(),
        )
        self._check(r)
        body = dict(r.json() or {})
        result = dict(body.get("result") or {})
        return {"status": str(body.get("status") or ""), **result}

    async def _upload(self, session: str, name: str, data: bytes) -> None:
        r = await self.http.post(
            f"{self.endpoint}/files",
            params={"api-version": SESSIONS_API, "identifier": session, "path": INPUT_DIR},
            files={"file": (name, data, "application/octet-stream")},
            headers=await self._headers(),
        )
        self._check(r)

    async def _list(self, session: str) -> list[tuple[str, int]]:
        r = await self.http.get(
            f"{self.endpoint}/files",
            params={"api-version": SESSIONS_API, "identifier": session, "path": OUTPUT_DIR},
            headers=await self._headers(),
        )
        self._check(r)
        return [
            (str(f.get("name") or ""), int(f.get("sizeInBytes") or 0))
            for f in (r.json() or {}).get("value") or []
            if f.get("type") == "file" and f.get("name")
        ]

    async def _read(self, session: str, name: str, most: int) -> bytes | None:
        """A file of ``output/``, or None when it is larger than ``most`` bytes.

        The listing's size is only what the file was then: a kept session may still be writing
        it, so the read stops past the cap instead of holding whatever comes.

        Returns:
            The bytes, or None.
        """
        async with self.http.stream(
            "GET",
            f"{self.endpoint}/files/{quote(name, safe='')}/content",
            params={"api-version": SESSIONS_API, "identifier": session, "path": OUTPUT_DIR},
            headers=await self._headers(),
        ) as r:
            self._check(r)
            data = bytearray()
            async for chunk in r.aiter_bytes():
                data += chunk
                if len(data) > most:
                    return None
        return bytes(data)

    async def run(
        self,
        code: str,
        files: Sequence[tuple[str, str | bytes]],
        *,
        timeout: float,
        session: str | None = None,
        deliver: Any = None,
    ) -> Execution:
        """Run Python in a session.

        Args:
            code: The Python source.
            files: (name, text or bytes) written under ``input/`` first.
            timeout: Seconds for the whole call; past it a new session is deleted (a kept one
                is left to the pool's cooldown).
            session: A session to use and keep (its identifier); None: a new one, deleted.
            deliver: What the person may get (``evokai.sandbox.files.FilePolicy``): those files
                of ``output/`` are read back whole, as bytes.

        Returns:
            The execution (``timed_out`` when the timeout stopped it).

        Raises:
            PoolFull: The pool had no room for the session (nothing ran, nothing to delete).
        """
        out = Execution(session_id=session or f"evokai-{uuid.uuid4().hex}")
        t0 = time.perf_counter()
        full = False
        self._busy[out.session_id] = self._busy.get(out.session_id, 0) + 1
        try:
            await asyncio.wait_for(self._run(out, code, files, deliver), timeout)
        except PoolFull:
            full = True
            raise
        except TimeoutError:
            out.timed_out = True
            out.error = True
        except Exception as e:
            out.error = True
            out.stderr += f"\n[sandbox error: {str(e)[:200]}]"
        finally:
            left = self._busy.pop(out.session_id, 1) - 1
            if left:
                self._busy[out.session_id] = left
            if session is None and not full:
                await self.end(out.session_id)
        out.session_ms = round((time.perf_counter() - t0) * 1000)
        return out

    async def _run(
        self,
        out: Execution,
        code: str,
        files: Sequence[tuple[str, str | bytes]],
        deliver: Any,
    ) -> None:
        ident = out.session_id
        try:
            # The first request names the session: a new one is allocated here, or refused.
            prepared = await self._execute(
                ident, _PREPARE.format(work=self.workdir, delivered=DELIVERED_DIR)
            )
        except SessionPoolError as e:
            if e.status == 429:
                raise PoolFull(str(e), e.status) from None
            raise
        if prepared["status"].lower() not in _OK:
            raise RuntimeError("the session could not be prepared")
        out.new_session = str(prepared.get("stdout") or "").strip() != "kept"
        for name, content in files:
            data = content.encode("utf-8") if isinstance(content, str) else bytes(content)
            await self._upload(ident, name, data)
        p = await self._execute(ident, code)
        out.stdout = str(p.get("stdout") or "")
        result = p.get("executionResult")
        if result not in (None, ""):
            sep = "" if not out.stdout or out.stdout.endswith("\n") else "\n"
            out.stdout += sep + str(result)
        out.stderr = str(p.get("stderr") or "")
        out.execution_ms = int(p.get("executionTimeInMilliseconds") or 0)
        out.error = p["status"].lower() not in _OK
        await self._collect(out, deliver)

    async def _collect(self, out: Execution, deliver: Any) -> None:
        """Read back ``output/``: images and texts within the caps, and the person's files."""
        images = texts = delivered = 0
        for name, size in sorted(await self._list(out.session_id)):
            media = _media_type(name, None)
            for_person = deliver is not None and deliver.wants(name)
            as_image = media in IMAGE_TYPES and images < MAX_IMAGES and size <= MAX_IMAGE_BYTES
            as_text = _is_text(name, media) and texts < MAX_TEXT_FILES and size <= MAX_TEXT_BYTES
            if for_person and (delivered >= deliver.max_files or size > deliver.max_bytes):
                out.undelivered.append(name)
                for_person = False
            if not (as_image or as_text or for_person):
                if name not in out.undelivered:
                    out.skipped.append(name)
                continue
            most = max(
                deliver.max_bytes if for_person else 0,
                MAX_IMAGE_BYTES if as_image else 0,
                MAX_TEXT_BYTES if as_text else 0,
            )
            data = await self._read(out.session_id, name, most)
            if data is None:
                (out.undelivered if for_person else out.skipped).append(name)
                continue
            if for_person:
                delivered += 1
                out.delivered.append(OutputFile(name, media, data=data))
            if as_image and len(data) <= MAX_IMAGE_BYTES:
                images += 1
                out.files.append(OutputFile(name, media, data=data))
            elif as_text and len(data) <= MAX_TEXT_BYTES:
                texts += 1
                out.files.append(OutputFile(name, media, text=data.decode("utf-8", "replace")))

    async def end(self, session: str) -> bool:
        """Delete a session (best effort: the pool's cooldown ends it anyway).

        Returns:
            Whether the pool deleted it (False: not there any more, or not reached).
        """
        try:
            r = await self.http.delete(
                f"{self.endpoint}/session",
                params={"api-version": SESSION_API, "identifier": session},
                headers=await self._headers(),
            )
        except Exception as e:
            log.warning("code_session_not_stopped", extra={"error": type(e).__name__})
            return False
        return r.is_success
