"""Azure Container Apps dynamic sessions for code_run, Azure Monitor, and their catalog facts.

No Azure account: the session pool's calls are tested in ``tests/test_code_files.py`` against a
pool that runs the code for real; here, regions and the catalog facts.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from evokai.llm import providers as pc
from evokai.observability import telemetry
from evokai.protection import DataProtection, insights_region, processor_verdict
from evokai.sandbox import interpreter as it
from evokai.sandbox.tool import CodeService

POOL = (
    "https://swedencentral.dynamicsessions.io/subscriptions/0000/resourceGroups/rg/"
    "sessionPools/evokai-python"
)
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


async def _token() -> str:
    await asyncio.sleep(0)
    return "tok-sessions"


def test_only_european_session_pools_and_the_code_service() -> None:
    assert it.azure_region_of(POOL) == "swedencentral"
    assert it.azure_region_of("https://example.org/pool") == ""
    with pytest.raises(ValueError, match="European"):
        it.ContainerAppsInterpreter(POOL.replace("swedencentral", "eastus"))

    def settings(**kw: Any) -> Any:
        base = {
            "code_enabled": True,
            "code_sandbox": "azure",
            "code_session_pool_endpoint": POOL,
            "code_region": None,
            "aws_region": "eu-north-1",
            "code_timeout_seconds": 60,
            "code_usd_per_second": 0.00003,
            "code_interpreter_id": "aws.codeinterpreter.v1",
        }
        return SimpleNamespace(**{**base, **kw})

    svc = CodeService(settings())
    assert svc.available and svc.region == "swedencentral"
    assert svc.processor == "azure-container-apps-sessions"
    assert svc.usage_model == "azure:container-apps-sessions"
    assert svc.status()["sandbox"] == "azure-sessions"
    missing = CodeService(settings(code_session_pool_endpoint=None))
    assert not missing.available and "SESSION_POOL_ENDPOINT" in (missing.problem or "")
    us = CodeService(settings(code_session_pool_endpoint=POOL.replace("swedencentral", "westus")))
    assert not us.available and "European" in (us.problem or "")
    aws = CodeService(settings(code_sandbox="agentcore"))
    assert aws.processor == "agentcore-code-interpreter"
    assert aws.usage_model == "agentcore:code-interpreter"


def _dp(**rule: Any) -> dict[str, Any]:
    return {"data_protection": DataProtection.model_validate(rule).stored()}


def test_the_session_pool_and_azure_monitor_are_judged_in_their_region(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cat = pc.ProviderCatalog.load()
    f = cat.processor_facts("azure-container-apps-sessions", region="swedencentral")
    assert f is not None and (f.geography, f.countries) == ("eu", ["SE"])
    assert f.entity.controlled_from == "US"
    eu = _dp(residency={"geographies": ["eu"]})
    assert processor_verdict(eu, "azure-container-apps-sessions", region="swedencentral").allowed
    assert not processor_verdict(
        _dp(jurisdiction=["eu"]), "azure-container-apps-sessions", region="swedencentral"
    ).allowed

    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    assert insights_region() == "unknown"
    assert not processor_verdict(eu, "azure-monitor", region=insights_region()).allowed
    monkeypatch.setenv(
        "APPLICATIONINSIGHTS_CONNECTION_STRING",
        "InstrumentationKey=00000000-0000-0000-0000-000000000000;"
        "IngestionEndpoint=https://westeurope-5.in.applicationinsights.azure.com/;"
        "LiveEndpoint=https://westeurope.livediagnostics.monitor.azure.com/",
    )
    assert insights_region() == "westeurope"
    assert processor_verdict(eu, "azure-monitor", region="westeurope").allowed


def test_the_azure_monitor_exporter_needs_its_connection_string(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL", "true")
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    assert telemetry.exporters("azure-monitor") is None
    monkeypatch.setenv(
        "APPLICATIONINSIGHTS_CONNECTION_STRING",
        "InstrumentationKey=00000000-0000-0000-0000-000000000000;"
        "IngestionEndpoint=https://swedencentral-1.in.applicationinsights.azure.com/",
    )
    made = telemetry.exporters("azure-monitor")
    assert made is not None
    spans, metrics, sampler = made
    assert type(spans).__name__ == "AzureMonitorTraceExporter"
    assert type(metrics).__name__ == "AzureMonitorMetricExporter"
    assert type(sampler).__name__ == "ApplicationInsightsSampler"
    spans.shutdown()
    metrics.shutdown()
    otlp = telemetry.exporters("otlp")
    assert otlp is not None and type(otlp[0]).__name__ == "OTLPSpanExporter" and otlp[2] is None
