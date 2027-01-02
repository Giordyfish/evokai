"""Everything the API needs, built once per process (never per request)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from evokai import audit_chain
from evokai.agents.registry import AgentRegistry
from evokai.audio.speech.continuity import SpeechMemory
from evokai.core import changes
from evokai.core.bus import Bus
from evokai.core.changes import Bell
from evokai.core.config import Settings
from evokai.core.security import Keyring
from evokai.core.shared import SharedState, build_shared
from evokai.db.engine import Database
from evokai.db.repositories import Store
from evokai.guard import Guard
from evokai.guard.logfilter import configure as configure_log_masking
from evokai.identity.auth import Authenticator
from evokai.llm.catalog import ModelCatalog
from evokai.llm.content_rules import ContentRules
from evokai.mcp.registry import McpRegistry
from evokai.sessions.cancel import TurnRegistry
from evokai.sessions.events import ChannelHub
from evokai.sessions.turns import TurnEngine


@dataclass
class Services:
    """Process-wide services."""

    settings: Settings
    db: Database
    store: Store
    keyring: Keyring
    auth: Authenticator
    http: httpx.AsyncClient
    agents: AgentRegistry
    mcp: McpRegistry
    catalog: ModelCatalog
    hub: ChannelHub
    turns: TurnRegistry
    engine: TurnEngine
    guard: Guard
    shared: SharedState = field(default_factory=lambda: build_shared(None))
    """State every instance shares: rate counters, running turns, sign-in codes (Redis when
    ``EVOKAI_REDIS_URL`` is set, else this process's memory)."""
    changed: Bell = field(default_factory=Bell)
    """Rung when the gateways' rules change, on whichever instance (``evokai.core.changes``)."""
    bus: Any = None
    """Messages between the instances (``evokai.core.bus.Bus``)."""

    @property
    def models(self) -> ContentRules:
        """The language models as an application may use them, behind its rules on models."""
        return self.engine.models

    voice: Any = None
    """The WebRTC voice server, created on the first voice offer when voice is enabled."""
    speech_streams: set[tuple[str, str, str]] = field(default_factory=set)
    """Sessions streaming speech recognition in this process (one socket per session)."""
    speech_memory: SpeechMemory = field(default_factory=SpeechMemory)
    """Each conversation's recent server speech, so the next synthesis follows it (this process,
    two hours, never stored)."""
    evals: Any = None
    """The eval runs (``evokai.evals.runner.EvalService``)."""
    knowledge: Any = None
    """Knowledge bases: ingestion, search, links (``evokai.knowledge.service.KnowledgeService``)."""
    memory: Any = None
    """Long-term memory: consent, consolidation, recall, episodes (``evokai.memory.service``)."""
    redteam: Any = None
    """Red team runs and the publish gate (``evokai.evals.redteam.service.RedTeamService``)."""
    improvements: Any = None
    """Proposed changes to agents (``evokai.quality.improving.ImprovementService``)."""
    costs: Any = None
    """Forecasts, alerts and model recommendations (``evokai.costs.service.CostService``)."""
    workflows: Any = None
    durable: Any = None
    """Durable agent steps on pgtask (``evokai.workflows.durable``)."""
    """Durable workflows: runs, workers, schedules, approvals
    (``evokai.workflows.engine.WorkflowService``)."""
    code: Any = None
    """Isolated code execution (``evokai.sandbox.tool.CodeService``)."""
    connections: Any = None
    """Per-user OAuth connections (``evokai.connections.service.ConnectionService``)."""
    approvals: Any = None
    """Tool calls that wait for a manager (``evokai.sessions.approvals.CallApprovals``)."""
    alerts: Any = None
    """Security alerts (``evokai.guard.alerts.SecurityAlerts``)."""
    channels: Any = None
    """E-mail, Teams and Slack (``evokai.channels.service.ChannelService``)."""
    gateway: Any = None
    """The gateways' doors for coding tools (``evokai.gateway.service.GatewayService``)."""
    modules_on: frozenset[str] | None = None
    """The modules whose background jobs run in this process (``evokai.module_jobs``); None
    until the first start."""
    housekeeping: dict[str, Any] = field(default_factory=dict)
    """The purge job's last run: lastRunAt, deleted, nextRunAt, error (epoch seconds)."""

    async def close(self) -> None:
        """Stop running turns and eval runs, then release connections."""
        if self.improvements is not None:
            await self.improvements.close()
        if self.evals is not None:
            await self.evals.close()
        if self.redteam is not None:
            await self.redteam.close()
        if self.costs is not None:
            await self.costs.close()
        if self.knowledge is not None:
            await self.knowledge.close()
        if self.workflows is not None:
            await self.workflows.close()
        if self.durable is not None:
            await self.durable.close()
        if self.channels is not None:
            await self.channels.close()
        await self.turns.drain()
        await self.engine.source_checks.close()
        await self.engine.questions.close()
        self.guard.classifiers.close()
        self.guard.detector.close()
        if self.voice is not None:
            await self.voice.close()
        if self.gateway is not None:
            await self.gateway.close()
        await self.http.aclose()
        if self.bus is not None:
            await self.bus.close()
        await self.shared.close()
        await self.db.close()


def build_services(
    settings: Settings,
    *,
    http: httpx.AsyncClient | None = None,
    catalog: ModelCatalog | None = None,
    embeddings: Any = None,
    code_interpreter: Any = None,
) -> Services:
    """Build the services.

    Args:
        settings: Deployment settings.
        http: HTTP client (tests pass a mock transport).
        catalog: Model catalog (tests pass fake models).
        embeddings: Embedding catalog (``evokai.knowledge.embeddings.EmbeddingCatalog``; tests).
        code_interpreter: The code sandbox (tests pass a fake); else from the settings.

    Returns:
        The services.
    """
    from evokai import inheritance
    from evokai.core import modules

    modules.configure(settings)
    inheritance.set_deployment(settings)
    from evokai.connectors import base as connector_base
    from evokai.core import outbound

    outbound.configure(settings)
    connector_base.configure(settings)
    http = http or httpx.AsyncClient(
        timeout=httpx.Timeout(30, connect=5), limits=httpx.Limits(max_connections=100)
    )
    db = Database(settings)
    store = Store(db)
    keyring = Keyring(settings)
    store.audit.keys = audit_chain.Keys.of(keyring)
    agents = AgentRegistry(store)
    shared = build_shared(settings.redis_url, settings.redis_prefix)
    mcp = McpRegistry(http, store, keyring, shared)
    from evokai.llm import providers

    provider_catalog = providers.configure(
        settings.providers_file, settings.aws_region, settings.price_eur_usd
    )
    catalog = catalog or ModelCatalog(
        settings.model_allow, settings.aws_region, providers=provider_catalog
    )
    hub = ChannelHub(store)
    bus = Bus(shared, keyring)
    turns = TurnRegistry(bus)
    guard = Guard(store, settings, keyring, shared)
    configure_log_masking(settings.guard_enabled)
    engine = TurnEngine(
        store=store,
        hub=hub,
        turns=turns,
        agents=agents,
        mcp=mcp,
        catalog=catalog,
        settings=settings,
        keyring=keyring,
        guard=guard,
        shared=shared,
        bus=bus,
    )
    built = Services(
        settings=settings,
        db=db,
        store=store,
        keyring=keyring,
        auth=Authenticator(
            store,
            keyring,
            shared,
            revocation_ttl=settings.session_token_max_ttl + 300,
            settings=settings,
        ),
        http=http,
        agents=agents,
        mcp=mcp,
        catalog=catalog,
        hub=hub,
        turns=turns,
        engine=engine,
        guard=guard,
        shared=shared,
        bus=bus,
    )
    from evokai.evals.runner import EvalService

    built.evals = EvalService(built)
    mcp.policy = guard.policy
    mcp.changes.events = guard.store_events
    mcp.own_url = f"{settings.internal_base}/mcp/admin"
    from evokai.knowledge.service import KnowledgeService

    built.knowledge = KnowledgeService(built, embeddings)
    engine.knowledge = built.knowledge
    from evokai.memory.service import MemoryService

    built.memory = MemoryService(built)
    engine.memory = built.memory
    from evokai.evals.redteam.service import RedTeamService

    built.redteam = RedTeamService(built)
    from evokai.quality.improving import ImprovementService

    built.improvements = ImprovementService(built)
    from evokai.costs.service import CostService

    built.costs = CostService(built)
    from evokai.workflows.engine import WorkflowService

    built.workflows = WorkflowService(built)
    from evokai.workflows.durable import DurableAgents

    built.durable = DurableAgents(built)
    from evokai.sandbox.tool import CodeService

    built.code = engine.code = CodeService(settings, code_interpreter)
    from evokai.connections.service import ConnectionService

    built.connections = ConnectionService(
        store=store, keyring=keyring, http=http, shared=shared, settings=settings
    )
    mcp.connections = built.connections
    from evokai.guard.alerts import SecurityAlerts

    built.alerts = SecurityAlerts(built)
    from evokai.channels.service import ChannelService
    from evokai.sessions.approvals import CallApprovals

    built.channels = ChannelService(built)
    built.approvals = engine.approvals = CallApprovals(built)
    from evokai.gateway.service import GatewayService

    built.gateway = GatewayService(built)
    changes.connect(built)
    return built
