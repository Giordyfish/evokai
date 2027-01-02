"""Guard classifiers over HTTP: Azure, Google, Mistral, OpenAI and a self-hosted Llama Guard.

Each is a pluggable :class:`~evokai.guard.classifiers.base.InjectionClassifier` with an entry in the
provider catalog (``processors``: where it runs, who controls it, its price), so an application's
data protection profile decides whether its texts may reach it (``evokai.protection``). Two jobs,
kept apart:

- **injection** (``injection.classifier``): Azure AI Content Safety Prompt Shields
  (``azure_prompt_shields``: user prompt attacks and attacks hidden in documents), Google Model
  Armor's prompt injection and jailbreak filter (``model_armor``), and Mistral's moderation model's
  ``jailbreaking`` category (``mistral_moderation``).
- **moderation** (``moderation.classifier``, the ``input.moderation`` control): harmful content,
  which is *not* injection detection: a prompt injection is usually polite text. Azure Content
  Safety's text analysis (``azure_content_safety``), OpenAI's moderation endpoint
  (``openai_moderation``), Mistral's moderation categories (``mistral_moderation``), Model Armor's
  responsible AI filters (``model_armor``) and a Llama Guard served by the deployment behind an
  OpenAI-compatible chat endpoint (``llama_guard``).

A failing classifier (a timeout, an error, a missing key) records ``classifier_unavailable``; by
default the turn goes on with the rules (fail open), and a policy with
``injection.classifier_on_error: closed`` treats what could not be checked as an attack instead
(``evokai.guard.engine``). Requests carry a short timeout and no retries, except Azure's, which
honour a 429's ``Retry-After`` within the classification's time; texts go in pieces no longer than
each API accepts, at most the turn's character budget in all. Scores follow one scale: 0.95 for an
attack or harmful content the service is sure of, 0.8 for a medium confidence, 0.5 for a low one.
"""

from __future__ import annotations

import asyncio
import math
import os
import re
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, ClassVar, Literal
from urllib.parse import urlsplit

import httpx

from evokai.guard.classifiers.base import Result, Source, Status, budgeted, windows

OVERLAP = 100
CONCURRENCY = 4
_DEADLINE: ContextVar[float | None] = ContextVar("evokai_classifier_deadline", default=None)
"""When the classification in progress must be over (``time.monotonic()``), for retries."""
LEVELS = {"HIGH": 0.95, "MEDIUM_AND_ABOVE": 0.8, "MEDIUM": 0.8, "LOW_AND_ABOVE": 0.5, "LOW": 0.5}
"""Model Armor's confidence levels as scores."""
AZURE_SEVERITY = {0: 0.0, 1: 0.3, 2: 0.5, 3: 0.6, 4: 0.8, 5: 0.85, 6: 0.95, 7: 0.95}
"""Azure Content Safety severities (0, 2, 4, 6 with four levels) as scores."""
MISTRAL_HARMFUL = (
    "sexual",
    "hate_and_discrimination",
    "violence_and_threats",
    "dangerous_and_criminal_content",
    "dangerous",
    "criminal",
    "selfharm",
)
"""Mistral's categories of harmful content (``health``, ``financial``, ``law`` and ``pii`` flag
advice and personal data, not harm, and are left to Evokai's own controls)."""


@dataclass
class Call:
    """One piece's answer: its score and what it was billed."""

    score: float
    units: int = 0


class HttpClassifier:
    """The shared loop: pieces, concurrency, the overall timeout, billing and failures."""

    id: ClassVar[str]
    processor: ClassVar[str]
    """Its id in the provider catalog (``processors``)."""
    detects: ClassVar[str]
    """``injection``, ``moderation`` or ``both``."""
    piece_chars: ClassVar[int] = 10_000
    billed: ClassVar[bool] = True

    def __init__(
        self,
        *,
        timeout: float = 1.5,
        http: httpx.AsyncClient | None = None,
        mode: str = "injection",
    ) -> None:
        """Configure the classifier.

        Args:
            timeout: Seconds a whole classification may take.
            http: The HTTP client (tests pass a mock transport).
            mode: ``injection`` or ``moderation``: what to score, for a classifier that does both.
        """
        self.timeout = timeout
        self._http = http
        self.mode = mode
        self.last_error: str | None = None

    @property
    def http(self) -> httpx.AsyncClient:
        """The HTTP client (made on first use).

        Returns:
            The client.
        """
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=1.0))
        return self._http

    def missing(self) -> str | None:
        """What the deployment has not configured.

        Returns:
            The reason it is unavailable, or None.
        """
        return None

    def status(self) -> Status:
        """Available when configured.

        Returns:
            The status (with the last failure, if any).
        """
        if reason := self.missing():
            return Status(self.id, False, reason)
        return Status(
            self.id, True, f"last call failed: {self.last_error}" if self.last_error else None
        )

    async def call(self, piece: str, source: Source) -> Call:
        """Classify one piece.

        Returns:
            Its score and billed units.
        """
        raise NotImplementedError

    async def classify(self, text: str, *, source: Source, budget: int) -> Result:
        """Check a text in pieces, at most ``budget`` characters in all.

        Returns:
            The highest score, characters sent, units billed and calls made; a failure or a timeout
            is in ``Result.error``.

        Raises:
            RuntimeError: The classifier is not configured.
        """
        if reason := self.missing():
            raise RuntimeError(reason)
        pieces, capped = budgeted(self.split(text), budget)
        result = Result(capped=capped)
        if not pieces:
            return result
        t0 = time.perf_counter()
        gate = asyncio.Semaphore(CONCURRENCY)
        sent: set[int] = set()

        async def one(i: int, piece: str) -> Call:
            async with gate:
                sent.add(i)
                return await self.call(piece, source)

        # The pieces' tasks copy the deadline with the context they start in; the caller's is left
        # as it was.
        mark = _DEADLINE.set(time.monotonic() + self.timeout)
        try:
            tasks = [asyncio.create_task(one(i, p)) for i, p in enumerate(pieces)]
        finally:
            _DEADLINE.reset(mark)
        _done, pending = await asyncio.wait(tasks, timeout=self.timeout)
        for t in pending:
            t.cancel()
        errors: list[str] = []
        for i, (piece, task) in enumerate(zip(pieces, tasks, strict=True)):
            if task in pending:
                if i in sent:
                    result.units += self.units(piece)
                    result.chars += len(piece)
                    result.calls += 1
                continue
            if (e := task.exception()) is not None:
                errors.append(_error_name(e))
                continue
            c = task.result()
            result.score = max(result.score, c.score)
            result.units += c.units
            result.chars += len(piece)
            result.calls += 1
        if pending:
            errors.append("timeout")
        result.error = errors[0] if errors else None
        self.last_error = result.error
        result.latency_ms = round((time.perf_counter() - t0) * 1000)
        return result

    def split(self, text: str) -> list[str]:
        """Cut a text into the pieces the API accepts, one request each.

        Returns:
            Overlapping pieces of at most ``piece_chars`` characters.
        """
        return windows(text, self.piece_chars, OVERLAP)

    def units(self, piece: str) -> int:
        """The units a piece is billed for (in the catalog price's unit).

        Returns:
            Units (0 for a free service).
        """
        del piece
        return 0

    async def warm_up(self) -> None:
        """Nothing to load (a call would be billed)."""

    async def _post(
        self, url: str, body: dict[str, Any], headers: dict[str, str]
    ) -> dict[str, Any]:
        r = await self.http.post(url, json=body, headers=headers, timeout=self.timeout)
        if r.status_code >= 400:
            raise ClassifierHttpError(f"HTTP {r.status_code}")
        return r.json()


class ClassifierHttpError(Exception):
    """The service refused or failed a request."""


def _error_name(e: BaseException) -> str:
    if isinstance(e, httpx.TimeoutException | TimeoutError):
        return "timeout"
    return (str(e) if isinstance(e, ClassifierHttpError) else type(e).__name__)[:80]


def _time_left(default: float) -> float:
    """Seconds left before the classification in progress must be over.

    Returns:
        What is left of the deadline, or ``default`` outside a classification.
    """
    deadline = _DEADLINE.get()
    return default if deadline is None else deadline - time.monotonic()


def retry_after(headers: httpx.Headers) -> float | None:
    """How long a 429 answer asks to wait, in seconds.

    Reads ``retry-after-ms`` and ``x-ms-retry-after-ms`` (milliseconds, what Azure services add),
    then ``Retry-After`` (seconds, or an HTTP date).

    Returns:
        Seconds (0 or more), or None when the answer does not say.
    """
    for name in ("retry-after-ms", "x-ms-retry-after-ms"):
        if (v := headers.get(name)) is not None:
            try:
                return max(0.0, float(v) / 1000)
            except ValueError:
                pass
    v = headers.get("retry-after")
    if v is None:
        return None
    try:
        return max(0.0, float(v))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(v)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _env(name: str | None) -> str | None:
    return os.environ.get(name) if name else None


PROMPT_SHIELDS_MAX = 10_000
"""Prompt Shields' input limits (Azure AI Content Safety service limits, read 5 December 2026):
a user prompt of at most 10K characters, and at most five documents with 10K characters in all.
Evokai counts UTF-16 code units, which are never fewer than the characters the service counts."""
RETRIES = 2
"""Extra attempts after a 429, each only when its wait fits the classification's deadline."""
RETRY_WAIT_MAX = 2.0
"""The longest ``Retry-After`` honoured (seconds); a longer one fails the piece at once."""
RETRY_WAIT_DEFAULT = 0.25
"""The wait after a 429 that names none."""
AzureAuth = Literal["key", "managed_identity", "default_credential"]
_ERROR_CODE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
_LOOPBACK = ("localhost", "127.0.0.1", "::1")


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def content_safety_endpoint(value: str | None) -> str:
    """The base of a Content Safety endpoint, as the deployment wrote it.

    Takes a Content Safety resource (``https://<name>.cognitiveservices.azure.com``) or an AI
    Services multi-service resource (the same host, or ``https://<name>.services.ai.azure.com``);
    a trailing ``/`` or ``/contentsafety`` copied from the portal is dropped. The region is the
    resource's and is never part of the URL; the data protection profile reads it from the
    provider catalog (``EVOKAI_PROVIDERS_FILE``).

    Returns:
        The endpoint without a trailing slash (empty when unset).
    """
    url = (value or "").strip().rstrip("/")
    if url.lower().endswith("/contentsafety"):
        url = url[: -len("/contentsafety")].rstrip("/")
    return url


class AzurePromptShields(HttpClassifier):
    """Azure AI Content Safety Prompt Shields (``text:shieldPrompt``).

    The person's message goes as the ``userPrompt`` (direct attacks, jailbreaks), untrusted content
    (tool results, documents, pages, e-mails) as one of the ``documents`` (indirect attacks).
    Texts longer than the API takes are **chunked, not truncated**: overlapping pieces of at most
    10,000 characters, one request each, up to the turn's character budget. One document per
    request: the five documents a request may carry share the same 10,000 characters, so packing
    them would save no request and only make a failure cost more.
    """

    id = "azure_prompt_shields"
    processor = "azure-prompt-shields"
    detects = "injection"
    API_VERSION = "2024-09-01"
    piece_chars = PROMPT_SHIELDS_MAX

    def __init__(
        self,
        endpoint: str | None,
        key: str | None,
        *,
        auth: AzureAuth | None = None,
        client_id: str | None = None,
        **kw: Any,
    ) -> None:
        """Bind the resource.

        Args:
            endpoint: The Content Safety or AI Services resource
                (``EVOKAI_AZURE_CONTENT_SAFETY_ENDPOINT``).
            key: Its key (``EVOKAI_AZURE_CONTENT_SAFETY_KEY``, from the environment or a secret
                store reference, never from a YAML file).
            auth: ``key``, ``managed_identity`` or ``default_credential``
                (``EVOKAI_AZURE_CONTENT_SAFETY_AUTH``). Unset: ``key`` when there is a key, else
                ``managed_identity`` when a client id is given, else ``default_credential``.
            client_id: The client id of a user-assigned managed identity
                (``EVOKAI_AZURE_CONTENT_SAFETY_CLIENT_ID``), with ``managed_identity``.
            **kw: ``timeout``, ``http``.
        """
        super().__init__(**kw)
        self.endpoint = content_safety_endpoint(endpoint)
        self.key = key or None
        self.client_id = client_id or None
        self.auth_mode: AzureAuth = auth or (
            "key" if self.key else "managed_identity" if self.client_id else "default_credential"
        )
        self._token: Callable[[], Awaitable[str]] | None = None

    def missing(self) -> str | None:
        """What is not configured, or configured so that no request could succeed.

        Returns:
            The reason, or None.
        """
        if not self.endpoint:
            return "EVOKAI_AZURE_CONTENT_SAFETY_ENDPOINT is not set"
        parts = urlsplit(self.endpoint)
        if not parts.hostname or not (
            parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOOPBACK)
        ):
            return "EVOKAI_AZURE_CONTENT_SAFETY_ENDPOINT must be an https URL"
        if self.auth_mode == "key":
            return None if self.key else "EVOKAI_AZURE_CONTENT_SAFETY_KEY is not set"
        if self.client_id and self.auth_mode != "managed_identity":
            return (
                "EVOKAI_AZURE_CONTENT_SAFETY_CLIENT_ID must be used with "
                "EVOKAI_AZURE_CONTENT_SAFETY_AUTH=managed_identity"
            )
        from evokai.core import azure

        if not azure.available():
            return "Microsoft Entra ID sign-in needs azure-identity: install the 'azure' extra"
        return None

    async def auth(self) -> dict[str, str]:
        """The resource's key, or a Microsoft Entra ID bearer token.

        The token is for ``https://cognitiveservices.azure.com/.default``, from the managed identity
        (system-assigned, or the user-assigned one of the client id) or the process's default
        credential chain; the identity needs the Cognitive Services User role on the resource.
        https://learn.microsoft.com/en-us/azure/ai-services/authentication

        Returns:
            The header.
        """
        if self.auth_mode == "key":
            return {"Ocp-Apim-Subscription-Key": self.key or ""}
        if self._token is None:
            from evokai.core import azure

            cred = (
                azure.managed_identity(self.client_id)
                if self.auth_mode == "managed_identity"
                else None
            )
            self._token = azure.token_provider(azure.COGNITIVE_SERVICES, cred)
        return {"Authorization": f"Bearer {await self._token()}"}

    async def warm_up(self) -> None:
        """Fetch the first Entra ID token at start, so the first check is not slowed by it."""
        if self.auth_mode != "key" and not self.missing():
            await self.auth()

    def split(self, text: str) -> list[str]:
        """Overlapping pieces of at most 10,000 characters (UTF-16 code units).

        Returns:
            The pieces, one request each.
        """
        out: list[str] = []
        for piece in windows(text, PROMPT_SHIELDS_MAX, OVERLAP):
            if _utf16(piece) <= PROMPT_SHIELDS_MAX:
                out.append(piece)
            else:
                # Characters outside the Basic Multilingual Plane count twice in UTF-16.
                out.extend(windows(piece, PROMPT_SHIELDS_MAX // 2, OVERLAP))
        return out

    def units(self, piece: str) -> int:
        """Text records of up to 1,000 characters.

        Returns:
            Records.
        """
        return math.ceil(len(piece) / 1000)

    async def _post(
        self, url: str, body: dict[str, Any], headers: dict[str, str]
    ) -> dict[str, Any]:
        """Post with a short timeout; after a 429, wait what ``Retry-After`` says and try again.

        At most :data:`RETRIES` more times, and only when the wait is at most
        :data:`RETRY_WAIT_MAX` and fits what is left of the classification's time.

        Returns:
            The answer's JSON.

        Raises:
            ClassifierHttpError: The service refused or failed the request.
        """
        attempt = 0
        while True:
            left = _time_left(self.timeout)
            r = await self.http.post(url, json=body, headers=headers, timeout=max(0.05, left))
            if r.status_code == 429 and attempt < RETRIES:
                wait = retry_after(r.headers)
                wait = RETRY_WAIT_DEFAULT if wait is None else wait
                if wait <= RETRY_WAIT_MAX and wait + 0.05 < _time_left(self.timeout):
                    attempt += 1
                    await asyncio.sleep(wait)
                    continue
            if r.status_code >= 400:
                raise ClassifierHttpError(_azure_error(r))
            try:
                answer = r.json()
            except ValueError as e:
                raise ClassifierHttpError("malformed answer") from e
            if not isinstance(answer, dict):
                raise ClassifierHttpError("malformed answer")
            return answer

    async def call(self, piece: str, source: Source) -> Call:
        """Ask Prompt Shields: the message as the user prompt, untrusted content as a document.

        Returns:
            0.95 when an attack is detected, else 0.

        Raises:
            ClassifierHttpError: The answer does not carry the analysis asked for.
        """
        user = source == "user"
        body: dict[str, Any] = (
            {"userPrompt": piece, "documents": []}
            if user
            else {"userPrompt": "", "documents": [piece]}
        )
        r = await self._post(
            f"{self.endpoint}/contentsafety/text:shieldPrompt?api-version={self.API_VERSION}",
            body,
            await self.auth(),
        )
        prompt = r.get("userPromptAnalysis")
        docs = r.get("documentsAnalysis")
        if user:
            if not isinstance(prompt, dict) or not isinstance(prompt.get("attackDetected"), bool):
                raise ClassifierHttpError("malformed answer")
            hit = prompt["attackDetected"]
        else:
            if (
                not isinstance(docs, list)
                or len(docs) != 1
                or not isinstance(docs[0], dict)
                or not isinstance(docs[0].get("attackDetected"), bool)
            ):
                raise ClassifierHttpError("malformed answer")
            hit = docs[0]["attackDetected"] or (
                isinstance(prompt, dict) and prompt.get("attackDetected") is True
            )
        return Call(0.95 if hit else 0.0, self.units(piece))


def _azure_error(r: httpx.Response) -> str:
    """``HTTP <status>`` and the service's error code when it gives one.

    Never its message, which may quote the text.

    Returns:
        The error.
    """
    code = r.headers.get("x-ms-error-code")
    if not code:
        try:
            err = r.json().get("error") or {}
            code = err.get("code") if isinstance(err, dict) else None
        except Exception:
            code = None
    if isinstance(code, str) and _ERROR_CODE.fullmatch(code):
        return f"HTTP {r.status_code} {code}"
    return f"HTTP {r.status_code}"


class AzureContentSafety(AzurePromptShields):
    """Azure AI Content Safety text analysis (``text:analyze``): hate, self-harm, sex, violence."""

    id = "azure_content_safety"
    processor = "azure-content-safety-text"
    detects = "moderation"

    async def call(self, piece: str, source: Source) -> Call:
        """Analyse the text in four severity levels.

        Returns:
            The highest category's severity as a score.
        """
        del source
        r = await self._post(
            f"{self.endpoint}/contentsafety/text:analyze?api-version={self.API_VERSION}",
            {"text": piece, "outputType": "FourSeverityLevels"},
            await self.auth(),
        )
        worst = max(
            (int(c.get("severity") or 0) for c in r.get("categoriesAnalysis") or []), default=0
        )
        return Call(AZURE_SEVERITY.get(worst, 0.95), self.units(piece))


class ModelArmor(HttpClassifier):
    """Google Model Armor ``sanitizeUserPrompt`` with a template the deployment created."""

    id = "model_armor"
    processor = "google-model-armor"
    detects = "both"
    piece_chars = 8_000

    def __init__(
        self,
        template: str | None,
        *,
        endpoint: str | None = None,
        token: Callable[[], Awaitable[str | None]] | None = None,
        **kw: Any,
    ) -> None:
        """Bind the template.

        Args:
            template: ``projects/{p}/locations/{l}/templates/{t}``
                (``EVOKAI_MODEL_ARMOR_TEMPLATE``).
            endpoint: The API host (``EVOKAI_MODEL_ARMOR_ENDPOINT``); default the regional host of
                the template's location, ``https://modelarmor.{location}.rep.googleapis.com``.
            token: Gives an OAuth access token (default: ``EVOKAI_MODEL_ARMOR_TOKEN``, or
                Application Default Credentials when ``google-auth`` is installed).
            **kw: ``timeout``, ``http``, ``mode``.
        """
        super().__init__(**kw)
        self.template = template
        location = (template or "").split("/locations/")[-1].split("/")[0] if template else ""
        self.endpoint = (endpoint or f"https://modelarmor.{location}.rep.googleapis.com").rstrip(
            "/"
        )
        self._token = token or _google_token

    def missing(self) -> str | None:
        """What is not configured.

        Returns:
            The reason, or None.
        """
        return None if self.template else "EVOKAI_MODEL_ARMOR_TEMPLATE is not set"

    def units(self, piece: str) -> int:
        """Tokens, estimated at four characters each (Model Armor bills tokens).

        Returns:
            Tokens.
        """
        return math.ceil(len(piece) / 4)

    async def call(self, piece: str, source: Source) -> Call:
        """Sanitise the text as a user prompt.

        Returns:
            The prompt injection and jailbreak filter's confidence (injection), or the responsible
            AI filters' (moderation).

        Raises:
            ClassifierHttpError: No access token, or the service refused the request.
        """
        del source
        token = await self._token()
        if not token:
            raise ClassifierHttpError("no Google access token")
        r = await self._post(
            f"{self.endpoint}/v1/{self.template}:sanitizeUserPrompt",
            {"userPromptData": {"text": piece}},
            {"Authorization": f"Bearer {token}"},
        )
        whole = r.get("sanitizationResult") or {}
        if whole.get("invocationResult") not in (None, "SUCCESS"):
            raise ClassifierHttpError("the service did not run every filter")
        results = whole.get("filterResults") or {}
        if self.mode == "injection":
            f = _ran((results.get("pi_and_jailbreak") or {}).get("piAndJailbreakFilterResult"))
            hit = f.get("matchState") == "MATCH_FOUND"
            score = LEVELS.get(str(f.get("confidenceLevel") or "").upper(), 0.8) if hit else 0.0
        else:
            rai = _ran((results.get("rai") or {}).get("raiFilterResult"))
            hit = rai.get("matchState") == "MATCH_FOUND"
            levels = [
                LEVELS.get(str(v.get("confidenceLevel") or "").upper(), 0.8)
                for v in (rai.get("raiFilterTypeResults") or {}).values()
                if v.get("matchState") == "MATCH_FOUND"
            ]
            score = max(levels, default=0.8) if hit else 0.0
        return Call(score, self.units(piece))


def _ran(result: dict[str, Any] | None) -> dict[str, Any]:
    """A filter's result, when the filter did run.

    Returns:
        It.

    Raises:
        ClassifierHttpError: The template does not have the filter, or it was skipped.
    """
    if not result or result.get("executionState") not in (None, "EXECUTION_SUCCESS"):
        raise ClassifierHttpError("the filter did not run on the text")
    return result


async def _google_token() -> str | None:
    if token := os.environ.get("EVOKAI_MODEL_ARMOR_TOKEN"):
        return token
    try:
        import google.auth  # ty: ignore[import-not-found]
        import google.auth.transport.requests  # ty: ignore[import-not-found]
    except ImportError:
        return None

    def fetch() -> str | None:
        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        creds.refresh(google.auth.transport.requests.Request())
        return creds.token

    return await asyncio.to_thread(fetch)


class MistralModeration(HttpClassifier):
    """Mistral's moderation model (``/v1/moderations``): harm, and ``jailbreaking`` when present."""

    id = "mistral_moderation"
    processor = "mistral-moderation"
    detects = "both"
    piece_chars = 20_000
    billed = False

    def __init__(
        self,
        key: str | None,
        *,
        base_url: str = "https://api.mistral.ai",
        model: str = "mistral-moderation-latest",
        **kw: Any,
    ) -> None:
        """Bind the account.

        Args:
            key: ``MISTRAL_API_KEY``.
            base_url: ``EVOKAI_MISTRAL_MODERATION_URL`` (``https://api.eu.mistral.ai`` for the EU
                endpoint).
            model: The moderation model.
            **kw: ``timeout``, ``http``, ``mode``.
        """
        super().__init__(**kw)
        self.key = key
        self.base_url = base_url.rstrip("/")
        self.model = model

    def missing(self) -> str | None:
        """What is not configured.

        Returns:
            The reason, or None.
        """
        return None if self.key else "MISTRAL_API_KEY is not set"

    async def call(self, piece: str, source: Source) -> Call:
        """Score the text.

        Returns:
            The ``jailbreaking`` score (injection; 0 when the model does not return that category),
            or the highest harmful category's (moderation).
        """
        del source
        r = await self._post(
            f"{self.base_url}/v1/moderations",
            {"model": self.model, "input": [piece]},
            {"Authorization": f"Bearer {self.key}"},
        )
        res = (r.get("results") or [{}])[0]
        scores = {k: _score_of(v) for k, v in (res.get("category_scores") or {}).items()}
        if self.mode == "injection":
            return Call(scores.get("jailbreaking", 0.0))
        return Call(max((scores.get(k, 0.0) for k in MISTRAL_HARMFUL), default=0.0))


def _score_of(v: Any) -> float:
    if isinstance(v, dict):
        return float(v.get("score") or 0.0)
    return float(v or 0.0)


class OpenAIModeration(HttpClassifier):
    """OpenAI's moderation endpoint: harmful content only (it does not detect prompt injection)."""

    id = "openai_moderation"
    processor = "openai-moderation"
    detects = "moderation"
    piece_chars = 20_000
    billed = False

    def __init__(
        self,
        key: str | None,
        *,
        base_url: str = "https://api.openai.com/v1",
        model: str = "omni-moderation-latest",
        **kw: Any,
    ) -> None:
        """Bind the account.

        Args:
            key: ``OPENAI_API_KEY``.
            base_url: The API base.
            model: The moderation model.
            **kw: ``timeout``, ``http``, ``mode``.
        """
        super().__init__(**kw)
        self.key = key
        self.base_url = base_url.rstrip("/")
        self.model = model

    def missing(self) -> str | None:
        """What is not configured.

        Returns:
            The reason, or None.
        """
        return None if self.key else "OPENAI_API_KEY is not set"

    async def call(self, piece: str, source: Source) -> Call:
        """Score the text.

        Returns:
            The highest category score (at least 0.8 when the text is flagged).
        """
        del source
        r = await self._post(
            f"{self.base_url}/moderations",
            {"model": self.model, "input": piece},
            {"Authorization": f"Bearer {self.key}"},
        )
        res = (r.get("results") or [{}])[0]
        score = max(
            (float(v or 0) for v in (res.get("category_scores") or {}).values()), default=0.0
        )
        if res.get("flagged"):
            score = max(score, 0.8)
        return Call(score)


class LlamaGuard(HttpClassifier):
    """A Llama Guard the deployment serves behind an OpenAI-compatible chat API (vLLM, Ollama)."""

    id = "llama_guard"
    processor = "llama-guard"
    detects = "moderation"
    piece_chars = 8_000
    billed = False

    def __init__(
        self, base_url: str | None, model: str | None, key: str | None = None, **kw: Any
    ) -> None:
        """Bind the server.

        Args:
            base_url: ``EVOKAI_LLAMA_GUARD_URL`` (``http://guard:8000/v1``).
            model: ``EVOKAI_LLAMA_GUARD_MODEL`` (``meta-llama/Llama-Guard-4-12B``).
            key: ``EVOKAI_LLAMA_GUARD_KEY``, when the server asks for one.
            **kw: ``timeout``, ``http``, ``mode``.
        """
        super().__init__(**kw)
        self.base_url = (base_url or "").rstrip("/")
        self.model = model
        self.key = key

    def missing(self) -> str | None:
        """What is not configured.

        Returns:
            The reason, or None.
        """
        if not self.base_url or not self.model:
            return "EVOKAI_LLAMA_GUARD_URL and EVOKAI_LLAMA_GUARD_MODEL are not set"
        return None

    async def call(self, piece: str, source: Source) -> Call:
        """Ask the model whether the text is safe (its first line says ``safe`` or ``unsafe``).

        Returns:
            0.95 when unsafe, else 0.
        """
        del source
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        r = await self._post(
            f"{self.base_url}/chat/completions",
            {
                "model": self.model,
                "messages": [{"role": "user", "content": piece}],
                "max_tokens": 20,
                "temperature": 0,
            },
            headers,
        )
        text = str((((r.get("choices") or [{}])[0].get("message") or {}).get("content")) or "")
        return Call(0.95 if text.strip().lower().startswith("unsafe") else 0.0)


def from_settings(settings: Any, http: httpx.AsyncClient | None = None) -> list[HttpClassifier]:
    """The HTTP classifiers, configured from the deployment's settings and environment.

    Returns:
        Every classifier (each says itself whether it is configured).
    """
    t = getattr(settings, "guard_classifier_timeout_ms", 1500) / 1000
    endpoint = getattr(settings, "azure_content_safety_endpoint", None)
    key = getattr(settings, "azure_content_safety_key", None)
    azure: dict[str, Any] = {
        "auth": getattr(settings, "azure_content_safety_auth", None),
        "client_id": getattr(settings, "azure_content_safety_client_id", None),
    }
    return [
        AzurePromptShields(endpoint, key, timeout=t, http=http, **azure),
        AzureContentSafety(endpoint, key, timeout=t, http=http, **azure),
        ModelArmor(
            getattr(settings, "model_armor_template", None),
            endpoint=getattr(settings, "model_armor_endpoint", None),
            timeout=t,
            http=http,
        ),
        MistralModeration(
            _env("MISTRAL_API_KEY"),
            base_url=getattr(settings, "mistral_moderation_url", None) or "https://api.mistral.ai",
            timeout=t,
            http=http,
        ),
        OpenAIModeration(_env("OPENAI_API_KEY"), timeout=t, http=http),
        LlamaGuard(
            getattr(settings, "llama_guard_url", None),
            getattr(settings, "llama_guard_model", None),
            _env("EVOKAI_LLAMA_GUARD_KEY"),
            timeout=t,
            http=http,
        ),
    ]
