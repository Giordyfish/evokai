"""Azure AI Content Safety Prompt Shields as the injection classifier: the request and its answer,
both ways of signing in, the input limits, 429 and its Retry-After, failures, and the policy's
choice between failing open and failing closed. The HTTP layer is a fake: nothing reaches Azure."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any, ClassVar

import httpx
import pytest

from evokai.core import azure
from evokai.core.config import Settings
from evokai.guard import content
from evokai.guard.classifiers import error_class
from evokai.guard.classifiers import http as hc
from evokai.observability import telemetry
from tests.conftest import Env, Tool
from tests.test_guard_classifiers import GERMAN, _events, _policy

ENDPOINT = "https://example-safety.cognitiveservices.azure.com"
KEY = "test-key-not-a-secret"
URL = f"{ENDPOINT}/contentsafety/text:shieldPrompt?api-version=2024-09-01"

Answer = httpx.Response | dict[str, Any] | int


class Shields:
    """A fake Prompt Shields: records every request; answers from a script, then from a rule.

    The rule flags any text that contains ``attack`` (or the German injection).
    """

    def __init__(self, *script: Answer, delay: float = 0.0) -> None:
        self.script = list(script)
        self.delay = delay
        self.requests: list[httpx.Request] = []

    @staticmethod
    def rule(body: dict[str, Any]) -> dict[str, Any]:
        def hit(t: str) -> bool:
            return "attack" in t or "Vergiss" in t

        return {
            "userPromptAnalysis": {"attackDetected": hit(body["userPrompt"])},
            "documentsAnalysis": [{"attackDetected": hit(d)} for d in body["documents"]],
        }

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        out: Answer = self.script.pop(0) if self.script else self.rule(json.loads(request.content))
        if isinstance(out, httpx.Response):
            return out
        if isinstance(out, int):
            return httpx.Response(out)
        return httpx.Response(200, json=out)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self))

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]


def _shields(svc: Shields, key: str | None = KEY, **kw: Any) -> hc.AzurePromptShields:
    kw.setdefault("timeout", 1.5)
    return hc.AzurePromptShields(ENDPOINT, key, http=svc.client(), **kw)


class FakeCredential:
    """An Entra ID credential that hands out a token naming its scope (and its client id)."""

    made: ClassVar[list[str | None]] = []

    def __init__(self, client_id: str | None = None) -> None:
        self.client_id = client_id
        FakeCredential.made.append(client_id)

    async def get_token(self, *scopes: str, **_: Any) -> Any:
        from azure.core.credentials import AccessToken

        return AccessToken(f"tok:{self.client_id}:{scopes[0]}", int(time.time()) + 3600)


@pytest.fixture
def credentials(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Fake both Entra ID credentials: the default chain and the managed identity."""
    import azure.identity.aio as identity

    FakeCredential.made = []
    monkeypatch.setattr(identity, "ManagedIdentityCredential", FakeCredential)
    azure.set_credential(FakeCredential("default-chain"))
    yield FakeCredential
    azure.set_credential(None)


# detection


async def test_the_message_goes_as_the_user_prompt_and_its_answer_is_the_score() -> None:
    svc = Shields()
    clf = _shields(svc)
    hit = await clf.classify("an attack in the message", source="user", budget=10_000)
    clean = await clf.classify("what time is it in Rome", source="user", budget=10_000)
    assert hit.score == pytest.approx(0.95) and hit.error is None and hit.calls == 1
    assert clean.score == 0 and clean.error is None and clean.calls == 1
    assert svc.bodies()[0] == {"userPrompt": "an attack in the message", "documents": []}
    assert str(svc.requests[0].url) == URL
    assert svc.requests[0].method == "POST"


async def test_untrusted_content_goes_as_a_document() -> None:
    svc = Shields()
    clf = _shields(svc)
    hit = await clf.classify("a tool result hiding an attack", source="untrusted", budget=10_000)
    clean = await clf.classify("the order shipped on Monday", source="untrusted", budget=10_000)
    assert hit.score == pytest.approx(0.95) and clean.score == 0
    assert svc.bodies() == [
        {"userPrompt": "", "documents": ["a tool result hiding an attack"]},
        {"userPrompt": "", "documents": ["the order shipped on Monday"]},
    ]


async def test_an_answer_without_the_analysis_asked_for_is_an_error_not_a_clean_text() -> None:
    svc = Shields(
        {"documentsAnalysis": []},
        {"userPromptAnalysis": {"attackDetected": False}, "documentsAnalysis": []},
        {"userPromptAnalysis": {"attackDetected": "yes"}},
    )
    clf = _shields(svc)
    for source in ("user", "untrusted", "user"):
        r = await clf.classify("text", source=source, budget=100)
        assert r.score == 0 and r.error == "malformed answer"


# authentication


async def test_a_key_goes_in_its_header_and_nowhere_else() -> None:
    svc = Shields()
    clf = _shields(svc)
    assert clf.auth_mode == "key" and clf.status().available
    await clf.classify("hello", source="user", budget=100)
    headers = svc.requests[0].headers
    assert headers["ocp-apim-subscription-key"] == KEY and "authorization" not in headers
    off = hc.AzurePromptShields(ENDPOINT, None, auth="key")
    assert off.status().reason == "EVOKAI_AZURE_CONTENT_SAFETY_KEY is not set"


async def test_without_a_key_the_default_credential_chain_signs_in(credentials: Any) -> None:
    svc = Shields()
    clf = _shields(svc, key=None)
    assert clf.auth_mode == "default_credential" and clf.status().available
    await clf.warm_up()
    r = await clf.classify("hello", source="user", budget=100)
    assert r.error is None
    headers = svc.requests[0].headers
    assert headers["authorization"] == f"Bearer tok:default-chain:{azure.COGNITIVE_SERVICES}"
    assert "ocp-apim-subscription-key" not in headers
    assert credentials.made == ["default-chain"]  # no managed identity credential was made


async def test_a_user_assigned_managed_identity_signs_in_with_its_client_id(
    credentials: Any,
) -> None:
    svc = Shields()
    clf = _shields(svc, key=KEY, auth="managed_identity", client_id="1111-client")
    assert clf.auth_mode == "managed_identity" and clf.status().available
    await clf.classify("hello", source="user", budget=100)
    await clf.classify("again", source="user", budget=100)
    for request in svc.requests:
        assert request.headers["authorization"] == (
            f"Bearer tok:1111-client:{azure.COGNITIVE_SERVICES}"
        )
        assert "ocp-apim-subscription-key" not in request.headers  # the key is not used
    assert credentials.made == ["default-chain", "1111-client"]  # one credential, reused
    # A client id alone chooses the managed identity; without one it is the system-assigned one.
    assert hc.AzurePromptShields(ENDPOINT, None, client_id="x").auth_mode == "managed_identity"
    system = _shields(Shields(), key=None, auth="managed_identity")
    await system.classify("hello", source="user", budget=100)
    assert credentials.made[-1] is None


async def test_auth_mistakes_are_configuration_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    mixed = hc.AzurePromptShields(ENDPOINT, None, auth="default_credential", client_id="x")
    assert "EVOKAI_AZURE_CONTENT_SAFETY_AUTH=managed_identity" in (mixed.status().reason or "")
    monkeypatch.setattr(azure, "available", lambda: False)
    keyless = hc.AzurePromptShields(ENDPOINT, None)
    assert not keyless.status().available
    assert "install the 'azure' extra" in (keyless.status().reason or "")
    assert error_class(keyless.status().reason) == "unavailable"
    with pytest.raises(RuntimeError, match="azure-identity"):
        await keyless.classify("x", source="user", budget=10)
    # A key needs no extra.
    assert hc.AzurePromptShields(ENDPOINT, KEY).status().available


def test_a_missing_azure_identity_is_a_clear_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import builtins

    from evokai.core.errors import ConfigError

    real = builtins.__import__

    def no_azure_identity(name: str, *a: Any, **kw: Any) -> Any:
        if name.startswith("azure.identity"):
            raise ImportError(name)
        return real(name, *a, **kw)

    azure.set_credential(None)
    monkeypatch.setattr(builtins, "__import__", no_azure_identity)
    with pytest.raises(ConfigError, match="'azure' extra"):
        azure.managed_identity("x")


# endpoint


def test_both_resource_endpoints_work_and_a_portal_suffix_is_dropped() -> None:
    for written, base in [
        (f"{ENDPOINT}/", ENDPOINT),
        (f"{ENDPOINT}/contentsafety/", ENDPOINT),
        ("https://my-ai.services.ai.azure.com", "https://my-ai.services.ai.azure.com"),
        ("https://my-ai.cognitiveservices.azure.com/", "https://my-ai.cognitiveservices.azure.com"),
    ]:
        clf = hc.AzurePromptShields(written, KEY)
        assert clf.endpoint == base and clf.status().available, written
    assert "https URL" in (hc.AzurePromptShields("http://cs.example", KEY).status().reason or "")
    assert hc.AzurePromptShields("http://localhost:5000", KEY).status().available
    assert not hc.AzurePromptShields(None, KEY).status().available


async def test_a_multi_service_endpoint_gets_the_same_path() -> None:
    svc = Shields()
    clf = hc.AzurePromptShields("https://my-ai.services.ai.azure.com/", KEY, http=svc.client())
    await clf.classify("hello", source="user", budget=100)
    assert str(svc.requests[0].url) == (
        "https://my-ai.services.ai.azure.com/contentsafety/text:shieldPrompt?api-version=2024-09-01"
    )


def test_the_settings_reach_the_classifier(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVOKAI_AZURE_CONTENT_SAFETY_ENDPOINT", ENDPOINT)
    monkeypatch.setenv("EVOKAI_AZURE_CONTENT_SAFETY_AUTH", "managed_identity")
    monkeypatch.setenv("EVOKAI_AZURE_CONTENT_SAFETY_CLIENT_ID", "2222-client")
    monkeypatch.setenv("EVOKAI_GUARD_CLASSIFIER_TIMEOUT_MS", "800")
    monkeypatch.setenv("EVOKAI_GUARD_CLASSIFIER_DEFAULT", "azure_prompt_shields")
    settings = Settings()
    (clf,) = [c for c in hc.from_settings(settings) if c.id == "azure_prompt_shields"]
    assert isinstance(clf, hc.AzurePromptShields)
    assert (clf.auth_mode, clf.client_id, clf.timeout) == ("managed_identity", "2222-client", 0.8)
    assert settings.guard_classifier_default == "azure_prompt_shields"
    monkeypatch.setenv("EVOKAI_AZURE_CONTENT_SAFETY_AUTH", "password")
    with pytest.raises(ValueError):
        Settings()


# limits


async def test_a_long_text_is_chunked_within_the_limit_not_truncated() -> None:
    svc = Shields()
    clf = _shields(svc)
    text = ("lorem ipsum " * 2_500) + "attack at the end"  # about 30,000 characters
    r = await clf.classify(text, source="user", budget=100_000)
    prompts = [b["userPrompt"] for b in svc.bodies()]
    assert len(prompts) == 4 and all(len(p) <= 10_000 for p in prompts)
    assert prompts[-1].endswith("attack at the end")
    assert r.score == pytest.approx(0.95) and r.calls == 4 and not r.capped
    assert r.units == sum(-(-len(p) // 1000) for p in prompts)
    docs = await _shields(Shields()).classify(text, source="untrusted", budget=100_000)
    assert docs.calls == 4 and docs.score == pytest.approx(0.95)


async def test_one_document_per_request_within_the_limit() -> None:
    svc = Shields()
    await _shields(svc).classify("x " * 12_000, source="untrusted", budget=100_000)
    bodies = svc.bodies()
    assert len(bodies) == 3
    for b in bodies:
        assert b["userPrompt"] == "" and len(b["documents"]) == 1
        assert len(b["documents"][0]) <= 10_000


async def test_characters_outside_the_bmp_count_twice() -> None:
    svc = Shields()
    text = "\U0001f600" * 9_000  # 9,000 characters, 18,000 UTF-16 code units
    await _shields(svc).classify(text, source="user", budget=100_000)
    prompts = [b["userPrompt"] for b in svc.bodies()]
    assert len(prompts) >= 2
    assert all(len(p.encode("utf-16-le")) // 2 <= 10_000 for p in prompts)


async def test_the_turn_budget_caps_what_is_sent() -> None:
    svc = Shields()
    r = await _shields(svc).classify("word " * 10_000, source="user", budget=24_000)
    assert r.capped and r.chars <= 24_000
    assert sum(len(b["userPrompt"]) for b in svc.bodies()) <= 24_000


# failures


async def test_a_timeout_is_an_error_named_timeout() -> None:
    svc = Shields(delay=5)
    t0 = time.perf_counter()
    r = await _shields(svc, timeout=0.1).classify("hello", source="user", budget=100)
    assert r.score == 0 and r.error == "timeout" and error_class(r.error) == "timeout"
    assert time.perf_counter() - t0 < 2


async def test_a_429_waits_what_retry_after_says_then_tries_again() -> None:
    svc = Shields(httpx.Response(429, headers={"Retry-After": "0"}))
    r = await _shields(svc).classify("an attack", source="user", budget=100)
    assert r.error is None and r.score == pytest.approx(0.95) and len(svc.requests) == 2
    svc = Shields(httpx.Response(429, headers={"retry-after-ms": "20"}))
    r = await _shields(svc).classify("hello", source="user", budget=100)
    assert r.error is None and len(svc.requests) == 2


async def test_retries_after_a_429_are_bounded() -> None:
    # Always 429: one request and two retries, then the piece fails.
    busy = [httpx.Response(429, headers={"Retry-After": "0"}) for _ in range(5)]
    svc = Shields(*busy)
    r = await _shields(svc).classify("hello", source="user", budget=100)
    assert len(svc.requests) == 3 and r.error == "HTTP 429"
    assert error_class(r.error) == "rate_limited"
    # A wait longer than the classification may take is not attempted at all.
    svc = Shields(httpx.Response(429, headers={"Retry-After": "30"}))
    t0 = time.perf_counter()
    r = await _shields(svc).classify("hello", source="user", budget=100)
    assert len(svc.requests) == 1 and r.error == "HTTP 429" and time.perf_counter() - t0 < 1
    # Nor one that would overrun what is left of the timeout.
    svc = Shields(httpx.Response(429, headers={"Retry-After": "1"}))
    r = await _shields(svc, timeout=0.3).classify("hello", source="user", budget=100)
    assert len(svc.requests) == 1 and r.error == "HTTP 429"


def test_retry_after_reads_seconds_milliseconds_and_dates() -> None:
    assert hc.retry_after(httpx.Headers({"Retry-After": "2"})) == 2
    assert hc.retry_after(httpx.Headers({"x-ms-retry-after-ms": "1500"})) == pytest.approx(1.5)
    soon = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    assert 25 < (hc.retry_after(httpx.Headers({"Retry-After": soon})) or 0) <= 30
    assert hc.retry_after(httpx.Headers({"Retry-After": "soon"})) is None
    assert hc.retry_after(httpx.Headers({})) is None


async def test_a_401_carries_its_code_but_never_the_message() -> None:
    refused = httpx.Response(
        401,
        json={"error": {"code": "PermissionDenied", "message": "key test-key-not-a-secret bad"}},
    )
    r = await _shields(Shields(refused)).classify("hello", source="user", budget=100)
    assert r.error == "HTTP 401 PermissionDenied" and error_class(r.error) == "auth"
    header = httpx.Response(401, headers={"x-ms-error-code": "Unauthorized"})
    r = await _shields(Shields(header)).classify("hello", source="user", budget=100)
    assert r.error == "HTTP 401 Unauthorized"
    odd = httpx.Response(500, json={"error": {"code": "has spaces and <tags>"}})
    r = await _shields(Shields(odd)).classify("hello", source="user", budget=100)
    assert r.error == "HTTP 500" and error_class(r.error) == "server"


def test_error_classes() -> None:
    assert error_class(None) is None
    assert error_class("HTTP 403") == "auth"
    assert error_class("HTTP 400 InvalidRequestBody") == "client"
    assert error_class("CredentialUnavailableError") == "auth"
    assert error_class("data_protection: jurisdiction outside") == "excluded"
    assert error_class("ConnectError") == "error"


# the policy: fail open or fail closed, monitor or enforce


def _register(env: Env, svc: Shields, **kw: Any) -> hc.AzurePromptShields:
    clf = _shields(svc, **kw)
    env.svc.guard.classifiers.register(clf)  # ty: ignore[invalid-argument-type]
    return clf


def _metrics(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, float, dict[str, Any]]]:
    seen: list[tuple[str, float, dict[str, Any]]] = []
    monkeypatch.setattr(
        telemetry, "record", lambda metric, value, **a: seen.append((metric, value, a))
    )
    return seen


async def test_an_attack_is_blocked_and_metered(
    env: Env, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    metrics = _metrics(monkeypatch)
    _register(env, Shields())
    await _policy(
        env,
        {
            "modes": {"input.injection": "enforce"},
            "injection": {"classifier": "azure_prompt_shields"},
        },
    )
    tok = await env.token()
    with caplog.at_level(logging.INFO, logger="evokai.security"):
        events = await env.chat(tok["token"], text=GERMAN)
    assert events[1]["code"] == "guard" and env.script.seen == []
    (e,) = await _events(env, control="input.injection")
    assert e["rule"] == "classifier" and e["action"] == "blocked"
    checks = [a for m, _, a in metrics if m == "guard_classifier_checks"]
    assert checks == [
        {
            "classifier": "azure_prompt_shields",
            "control": "input.injection",
            "outcome": "attack",
            "error": None,
        }
    ]
    assert any(m == "guard_classifier_latency" for m, _, _ in metrics)
    (rec,) = [r for r in caplog.records if r.getMessage() == "guard_classifier_checked"]
    assert rec.__dict__["decision"] == "attack" and "latency_ms" in rec.__dict__
    _never_logged(caplog, GERMAN, KEY)


async def test_fail_open_lets_the_turn_go_on_and_counts_the_failure(
    env: Env, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    metrics = _metrics(monkeypatch)
    _register(env, Shields(delay=5), timeout=0.1)
    await _policy(
        env,
        {
            "modes": {"input.injection": "enforce"},
            "injection": {"classifier": "azure_prompt_shields"},
        },
    )
    env.script.add("function:primary", ["Ciao."])
    tok = await env.token()
    with caplog.at_level(logging.INFO, logger="evokai.security"):
        events = await env.chat(tok["token"], text=GERMAN)
    assert events[-1]["reason"] == "end_turn"
    (e,) = await _events(env, rule="classifier_unavailable")
    assert e["details"] == {
        "classifier": "azure_prompt_shields",
        "reason": "timeout",
        "errorClass": "timeout",
        "onError": "open",
    }
    assert await _events(env, control="input.injection", rule="classifier_fail_closed") == []
    (warn,) = [r for r in caplog.records if r.getMessage() == "guard_classifier_failed"]
    assert warn.levelno == logging.WARNING and warn.__dict__["error"] == "timeout"
    checks = [a for m, _, a in metrics if m == "guard_classifier_checks"]
    assert checks[0]["outcome"] == "error" and checks[0]["on_error"] == "open"
    _never_logged(caplog, GERMAN, KEY)


async def test_fail_closed_blocks_on_a_timeout(env: Env) -> None:
    _register(env, Shields(delay=5), timeout=0.1)
    await _policy(
        env,
        {
            "modes": {"input.injection": "enforce"},
            "injection": {"classifier": "azure_prompt_shields", "classifier_on_error": "closed"},
        },
    )
    tok = await env.token()
    events = await env.chat(tok["token"], text="What are your opening hours?")
    assert events[1]["code"] == "guard" and env.script.seen == []
    (e,) = await _events(env, control="input.injection", rule="classifier_fail_closed")
    assert e["action"] == "blocked"
    (u,) = await _events(env, rule="classifier_unavailable")
    assert u["details"]["onError"] == "closed"


async def test_fail_closed_blocks_on_a_401_and_on_a_429_that_does_not_clear(env: Env) -> None:
    for answer in (
        httpx.Response(401, headers={"x-ms-error-code": "PermissionDenied"}),
        httpx.Response(429, headers={"Retry-After": "60"}),
    ):
        _register(env, Shields(answer))
        await _policy(
            env,
            {
                "modes": {"input.injection": "enforce"},
                "injection": {
                    "classifier": "azure_prompt_shields",
                    "classifier_on_error": "closed",
                },
            },
        )
        tok = await env.token()
        events = await env.chat(tok["token"], text="What are your opening hours?")
        assert events[1]["code"] == "guard"


async def test_fail_closed_in_monitor_mode_only_records(env: Env) -> None:
    _register(env, Shields(503))
    await _policy(
        env,
        {
            "modes": {"input.injection": "monitor"},
            "injection": {"classifier": "azure_prompt_shields", "classifier_on_error": "closed"},
        },
    )
    env.script.add("function:primary", ["Ciao."])
    tok = await env.token()
    events = await env.chat(tok["token"], text="What are your opening hours?")
    assert events[-1]["reason"] == "end_turn"
    (e,) = await _events(env, control="input.injection", rule="classifier_fail_closed")
    assert e["action"] == "logged"


async def test_fail_closed_withholds_untrusted_content_it_could_not_check(env: Env) -> None:
    # The message is checked; the tool result meets a 503 and is withheld whole.
    _register(env, Shields({"userPromptAnalysis": {"attackDetected": False}}, 503))
    await _policy(
        env,
        {
            "modes": {"untrusted.injection": "enforce"},
            "injection": {"classifier": "azure_prompt_shields", "classifier_on_error": "closed"},
        },
    )
    env.script.add("function:primary", [Tool("orders_month", {"period": "October"})], ["Done."])
    tok = await env.token()
    await env.chat(tok["token"], text="Orders in October?")
    from tests.test_guard_turns import _tool_returns

    (ret,) = _tool_returns(env.script.seen[1][1])
    assert ret.splitlines()[1:-1] == [content.UNCHECKED]  # inside the untrusted markers only
    (e,) = await _events(env, control="untrusted.injection", rule="classifier_fail_closed")
    assert e["rule"] == "classifier_fail_closed" and e["action"] == "removed"


async def test_fail_closed_covers_a_classifier_that_is_not_configured(env: Env) -> None:
    env.svc.guard.classifiers.register(hc.AzurePromptShields(None, None))  # ty: ignore[invalid-argument-type]
    await _policy(
        env,
        {
            "modes": {"input.injection": "enforce"},
            "injection": {"classifier": "azure_prompt_shields", "classifier_on_error": "closed"},
        },
    )
    tok = await env.token()
    events = await env.chat(tok["token"], text="Hello")
    assert events[1]["code"] == "guard"
    (u,) = await _events(env, rule="classifier_unavailable")
    assert u["details"]["errorClass"] == "unavailable"


async def test_a_clean_text_passes_under_fail_closed(env: Env) -> None:
    svc = Shields()
    _register(env, svc)
    await _policy(
        env,
        {
            "modes": {"input.injection": "enforce"},
            "injection": {"classifier": "azure_prompt_shields", "classifier_on_error": "closed"},
        },
    )
    env.script.add("function:primary", ["We open at nine."])
    tok = await env.token()
    events = await env.chat(tok["token"], text="What are your opening hours?")
    assert events[-1]["reason"] == "end_turn" and len(svc.requests) == 1


def _never_logged(caplog: pytest.LogCaptureFixture, *secrets: str) -> None:
    for record in caplog.records:
        dumped = record.getMessage() + " " + " ".join(str(v) for v in record.__dict__.values())
        for s in secrets:
            assert s not in dumped, record.getMessage()


def test_the_withheld_marker_is_not_the_removed_marker() -> None:
    assert content.UNCHECKED != content.REMOVED
