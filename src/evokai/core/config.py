"""Service settings, from the environment (prefix ``EVOKAI_``) or a ``.env`` file."""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from evokai.core.caps import CapSpec


class BootstrapCaps(BaseModel):
    """Spending caps of an application (never shown to browsers).

    The ``*Usd`` fields are the old form, in USD; ``application`` and ``subject`` are the new one,
    caps per calendar window in the application's currency (``evokai.core.caps``).
    """

    monthlyUsd: float | None = Field(default=None, ge=0)
    dailyUsd: float | None = Field(default=None, ge=0)
    subjectMonthlyUsd: float | None = Field(default=None, ge=0)
    subjectDailyUsd: float | None = Field(default=None, ge=0)
    application: list[CapSpec] | None = None
    subject: list[CapSpec] | None = None


class BootstrapApp(BaseModel):
    """An application provisioned from the environment (keys, origins), e.g. by infrastructure.

    ``id`` is the application's slug; it is created if the config file did not define it.
    """

    id: str = Field(min_length=1, max_length=80)
    name: str | None = None
    serverKey: str | None = None
    adminKey: str | None = None
    origins: list[str] | None = None
    storageMode: str | None = None
    conversationTtlDays: int | None = Field(default=None, ge=1)
    securityEventTtlDays: int | None = Field(default=None, ge=1)
    residency: dict[str, Any] | None = None
    """Data residency, as ``residency:`` in an application YAML."""
    dataProtection: dict[str, Any] | None = None
    """The data protection profile, as ``data_protection:`` in an application YAML."""
    security: dict[str, Any] | None = None
    """The security policy, as the ``security:`` section of an application YAML."""
    settings: dict[str, Any] | None = None
    """What its agents inherit (``values`` and ``locked``), as ``settings:`` in an application
    YAML."""
    voiceEngine: str | None = None
    tracingContent: Literal["none", "masked", "full"] | None = None
    """What content traces keep (``tracing: {content: ...}`` in an application YAML)."""
    caps: BootstrapCaps | None = None
    currency: str | None = None
    """The currency of the caps (an ISO code, USD by default)."""
    exchangeRate: float | None = Field(default=None, gt=0)
    """Units of ``currency`` per 1 USD (required when the currency is not USD)."""
    locale: str | None = None
    timezone: str | None = None
    """IANA time zone for dates in prompts and for the caps' windows (default UTC)."""
    messages: dict[str, str] | None = None
    """Overrides: limit.app, limit.appWeek, limit.appDay, limit.subjectMonth, limit.subjectWeek,
    limit.subjectDay."""
    grants: dict[str, dict[str, Any]] | None = None
    """Capability grants, as the ``grants:`` section of an application YAML (replaces every
    override of the application when given)."""


class Settings(BaseSettings):
    """Deployment settings. Everything per client application lives in the database instead."""

    model_config = SettingsConfigDict(
        env_prefix="EVOKAI_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
        validate_by_name=True,
    )

    # HTTP
    port: int = 8787
    base_path: str = "/agent"
    """Where the API is mounted (for example /agent, behind the application's proxy)."""

    # Security
    signing_key: str = ""
    """HMAC key for session, worker, console and delegation tokens (JWT HS256, with its ``kid``) and
    signed links. Required in production; random in dev."""
    signing_keys_previous: Annotated[list[str], NoDecode] = Field(default_factory=list)
    """``EVOKAI_SIGNING_KEYS_PREVIOUS``: signing keys that only verify (comma-separated or a JSON
    list): tokens and links they signed stay valid until they expire, after a rotation."""
    hash_key: str = ""
    """``EVOKAI_HASH_KEY``: the key of keyed hashes kept at rest (subjects in revocations, audit
    entries, traces, channel threads). Default: the signing key. Set it to the current signing key
    before rotating that one: hashes made before must keep matching."""
    encryption_key: str = ""
    """Fernet key for secrets at rest (MCP secrets, forwarded end-user credentials, connections).
    Next to ``EVOKAI_ENCRYPTION_KEYS`` it decrypts only, as the last key."""
    encryption_keys: Annotated[list[str], NoDecode] = Field(default_factory=list)
    """``EVOKAI_ENCRYPTION_KEYS``: Fernet keys, comma-separated or a JSON list: the first encrypts,
    every one decrypts. ``evokai rekey`` encrypts what is stored again with the first."""
    session_token_default_ttl: int = 300
    session_token_max_ttl: int = 900
    production: bool = False
    """Refuse to start without explicit signing and encryption keys."""

    # Models
    model_allow: list[str] = Field(default_factory=lambda: ["bedrock:eu.*", "test:*", "function:*"])
    """Glob patterns over ``provider:model``. Anything else is refused (e.g. Bedrock global.*)."""
    model_slow_seconds: float = Field(default=0, ge=0, le=600)
    """``EVOKAI_MODEL_SLOW_SECONDS``: a model whose streamed answers start later than this, three
    times in two minutes, rests like a failing one (``evokai.llm.rest``). 0: slowness never
    counts."""
    aws_region: str = "eu-north-1"
    providers_file: str | None = None
    """``EVOKAI_PROVIDERS_FILE``: a YAML file that adds to or overrides the built-in provider
    catalog (``evokai.llm.providers``): the deployment's own endpoints (an Azure resource, a Vertex
    location, a self-hosted server with the residency and jurisdiction its operator declares),
    facts its contracts change, its own prices."""
    price_eur_usd: float = Field(default=1.2, gt=0, le=10)
    """``EVOKAI_PRICE_EUR_USD``: dollars per euro for the prices the catalog states in euros (EU
    providers), so every cost is recorded in USD. A deployment's assumption, not a quote: set it
    from your own rate; the default errs high so a call is never priced below what it costs."""

    # Bootstrap at start (idempotent): applications, keys, MCP servers, skills and agents
    bootstrap_file: str | None = Field(
        default=None, validation_alias=AliasChoices("EVOKAI_CONFIG_FILE", "EVOKAI_BOOTSTRAP_FILE")
    )
    """The YAML file (``EVOKAI_CONFIG_FILE``) with the application and its agents."""
    bootstrap_server_key: str | None = None
    bootstrap_admin_key: str | None = None
    bootstrap_apps: list[BootstrapApp] = Field(default_factory=list)
    """JSON (``EVOKAI_BOOTSTRAP_APPS``): applications and their keys provisioned by infrastructure,
    e.g. ``[{"id": "bookshop", "serverKey": "evk_srv_…", "origins": ["https://…"]}]``."""

    # Database: any SQLAlchemy async URL (postgresql+asyncpg, mysql+aiomysql, sqlite+aiosqlite…)
    database_url: str = "sqlite+aiosqlite:///./evokai.db"
    database_schema: str | None = None
    """Schema for the tables where the database has schemas. None = the default schema."""
    database_ssl: bool = False
    """TLS without a ``sslmode`` in the URL (verified against the system CAs or the CA file)."""
    database_ping_after_idle_seconds: float = Field(default=30.0, ge=0)
    """A pooled connection idle for longer than this is checked (a ping) before it is used again,
    and replaced if the check fails; one used more recently is not. 0 checks every time (each
    check is one round trip on Postgres)."""
    database_pool_size: int = Field(default=10, ge=1)
    """Connections the pool keeps (not SQLite): opened when needed, the one used last reused first.
    A turn reads several things at once, up to four connections."""
    database_max_overflow: int = Field(default=10, ge=0)
    """Connections the pool may open beyond ``database_pool_size`` for a moment (closed when
    returned)."""
    database_connect_timeout_seconds: float = Field(default=0, ge=0, le=300)
    """Postgres: how long opening a connection (TCP, TLS, authentication) may take before it
    fails. 0 leaves the driver's own (60 s for asyncpg)."""
    database_tcp_user_timeout_seconds: float = Field(default=0, ge=0, le=3600)
    """Postgres, Linux: how long bytes sent on a connection may stay unacknowledged before its
    socket is closed (``TCP_USER_TIMEOUT``), so a connection whose network path died fails in
    seconds instead of after the kernel's retransmissions (about 15 minutes). It does not limit
    how long a statement runs. 0 leaves the kernel's own; otherwise at least 1."""
    database_keepalives_idle_seconds: int = Field(default=0, ge=0, le=32767)
    """Postgres: TCP keepalive on every connection, the first probe after this many seconds
    without traffic, so a dead idle connection is found before it is used. 0 sends none."""
    database_keepalives_interval_seconds: int = Field(default=10, ge=1, le=32767)
    """Postgres: seconds between keepalive probes (with ``database_keepalives_idle_seconds``)."""
    database_keepalives_count: int = Field(default=3, ge=1, le=127)
    """Postgres: unanswered keepalive probes before the connection is closed (with
    ``database_keepalives_idle_seconds``; with a TCP user timeout too, that one decides)."""
    db_ca_file: str | None = Field(
        default=None, validation_alias=AliasChoices("EVOKAI_DB_CA_FILE", "EVOKAI_DATABASE_CA_FILE")
    )
    """CA bundle for ``sslmode=verify-full``/``verify-ca`` (e.g. the RDS global bundle)."""
    app_db_role: str = "evokai_app"
    """``evokai db-setup``: the runtime role it creates and grants."""
    app_db_password: str | None = None
    """``evokai db-setup``: the runtime role's password (``EVOKAI_APP_DB_PASSWORD``)."""

    # Turns
    history_messages: int = 30
    history_chars: int = 60_000
    page_text_chars: int = 6_000
    tool_result_chars: int = 12_000
    max_output_tokens: int = 4_000
    """Output cap of one model call (``EVOKAI_MAX_OUTPUT_TOKENS``), inherited by applications and
    agents that set none. A reasoning model's reasoning tokens count against it."""
    mcp_calls_at_once: int = Field(default=4, ge=1, le=16)
    """With an agent's ``batch_tool_calls``: how many calls of one model step may be in flight to
    the same MCP server at once."""
    client_tool_timeout_seconds: float = Field(default=120.0, gt=0)
    """How long a turn waits for the client's result of a custom client tool with ``wait``; then
    the model reads that no answer came."""

    # Voice
    voice_enabled: bool = False
    """Server voice sessions over WebRTC (needs the ``voice`` extra). Off by default."""
    voice_stt: str = "fake"
    """Speech-to-text provider: a registered name or ``module:factory``."""
    voice_tts: str = "fake"
    """Text-to-speech provider: a registered name or ``module:factory``."""
    voice_tts_engines: list[str] = Field(default_factory=list)
    """More speech engines a session token may choose (``speech.tts``) besides ``voice_tts``."""
    voice_stt_engines: list[str] = Field(default_factory=list)
    """More recognition engines a session token may choose (``speech.stt``), besides
    ``voice_stt``."""
    speech_max_chars: int = 2_000
    """The longest text ``POST /v1/session/speech`` speaks."""
    transcribe_max_bytes: int = 10_000_000
    """The largest audio file ``POST /v1/session/transcribe`` takes."""
    transcribe_max_seconds: int = 120
    """The longest audio file ``POST /v1/session/transcribe`` takes."""
    transcribe_stream_max_seconds: int = 300
    """The longest streaming recognition (``WS /v1/session/transcribe/stream``): its audio, and its
    wall-clock time with a margin of 10 seconds."""
    transcribe_stream_idle_seconds: float = 30
    """A streaming recognition socket that receives no audio for this long is closed."""
    speech_timeout_seconds: float = 60
    """The longest one synthesis may take before it ends with an error."""
    voice_smart_turn: bool = True
    """End of turn decided by Smart Turn v3 on top of Silero VAD (else VAD silence only)."""
    voice_ice_servers: list[str] = Field(default_factory=list)
    """STUN/TURN URLs for WebRTC. Empty = host candidates only (same network, or a public IP)."""
    filler_after_ms: int = 700
    """How long a tool runs before an agent's older ``voice.fillers`` phrase is said."""
    wait_phrases: bool = True
    """Wait phrases in voice mode (``evokai.audio.speech.waiting``): on unless an application or
    an agent turns them off."""
    wait_answer_after_ms: int = Field(default=4_500, ge=0, le=60_000)
    """A wait phrase when no text came this long after the turn started."""
    wait_tool_after_ms: int = Field(default=2_500, ge=0, le=60_000)
    """A wait phrase when a tool runs this long."""
    wait_repeat_ms: int = Field(default=10_000, ge=1_000, le=120_000)
    """Another wait phrase this often while the wait lasts."""
    wait_quiet_ms: int = Field(default=3_000, ge=0, le=60_000)
    """No wait phrase within this long of the model's own words."""
    wait_phrases_by_language: dict[str, list[str]] = Field(default_factory=dict)
    """The deployment's own wait phrases by language (JSON, ``{"it": ["Un attimo."]}``), instead
    of the built-in ones of those languages."""

    # Modules (evokai.core.modules): the product areas this deployment runs
    modules: str | None = None
    """``EVOKAI_MODULES``: the modules that are on, a comma list of ``applications`` and
    ``gateway``. Set, it pins them (the console shows them read-only); unset, the deployment owner
    switches them in the console (both on until then). At least one must be on."""

    # Evokai Desktop (evokai.desktop): the service on one person's computer
    desktop: bool = False
    """Set by ``evokai desktop``: one person, loopback only, the console's Protection and Activity
    pages, Claude Code and Codex connected to this gateway while it runs."""
    desktop_dir: str | None = None
    """The person's folder (``evokai desktop`` sets it; ``EVOKAI_DESKTOP_DIR`` moves it)."""

    # Admin console (the SPA in admin/, served at {base}/admin)
    admin_ui_enabled: bool = True
    admin_dist_dir: str | None = None
    """Built console files. None = ``admin/dist`` next to the source tree."""
    console_session_ttl: int = 1_800
    """Lifetime of a console login (seconds)."""
    operator_key: str | None = None
    """Deployment-wide key (``EVOKAI_OPERATOR_KEY``): creates and lists applications, and logs in
    to the console over every application. Application admin keys see only their application."""

    state_dir: str | None = None
    """``EVOKAI_STATE_DIR``: where generated keys live (``keys.json``), for installs without a
    secret store (Docker Compose). Keys given in the environment win over the file."""
    auto_migrate: bool = False
    """``EVOKAI_AUTO_MIGRATE``: apply the database migrations when ``serve`` starts."""
    public_url: str | None = None
    """``EVOKAI_PUBLIC_URL``: where people reach the API (base path included), for messages that
    point to the console. Default ``http://localhost:{port}{base_path}``."""

    internal_url: str | None = None
    """``EVOKAI_INTERNAL_URL``: where this service reaches itself (base path included), for the
    built-in assistant's admin MCP server. Default ``http://127.0.0.1:{port}{base_path}``."""
    assistant: Literal["on", "off"] = "on"
    """``EVOKAI_ASSISTANT``: the built-in console assistant (``evokai.assistant``), a locked system
    application created at start and inactive until an owner picks its model. ``off`` creates
    nothing (an existing one stays as it is)."""

    @property
    def internal_base(self) -> str:
        """Where this service reaches itself, base path included.

        Returns:
            ``EVOKAI_INTERNAL_URL``, else ``http://127.0.0.1:{port}{base_path}``.
        """
        url = self.internal_url or f"http://127.0.0.1:{self.port}{self.base_path}"
        return url.rstrip("/")

    build_commit: str = ""
    """The commit the image was built from (``EVOKAI_BUILD_COMMIT``, set by the image build)."""

    # New versions (evokai.updates)
    update_check: bool | None = None
    """``EVOKAI_UPDATE_CHECK``: look for a new version every few hours and show it to the owners in
    the console. Set, it pins the choice; unset, an owner switches it in the console (on until
    then). The request says nothing about the install."""
    update_releases_url: str = Field(
        default="https://api.github.com/repos/Giordyfish/evokai/releases", pattern=r"^https?://"
    )
    """``EVOKAI_UPDATE_RELEASES_URL``: the release list, or a mirror of it with the same format."""
    updates_dir: str | None = None
    """``EVOKAI_UPDATES_DIR``: the directory shared with ``evokai updater`` (its ``requests`` and
    ``status`` folders), for a Docker Compose install whose owners may update from the console
    (docker-compose.updates.yml). Unset: the console only says that a version exists."""

    # Console sign-in (single sign-on) and the audit log
    sso: dict[str, Any] | None = None
    """``EVOKAI_SSO``: the console's OpenID Connect provider as JSON (issuer, client_id, roles...,
    see ``evokai.identity.sso.SsoConfig``). The console can override it."""
    sso_client_secret: str | None = None
    """``EVOKAI_SSO_CLIENT_SECRET``: the client secret of ``EVOKAI_SSO``."""
    connection_idle_days: int = 90
    """``EVOKAI_CONNECTION_IDLE_DAYS``: a person's connection to a third-party system (Microsoft
    365, Google, GitHub, Slack) nobody used for this many days is revoked at the provider and
    deleted; the person connects again when an agent needs it. 0 keeps connections until they are
    disconnected."""
    audit_ttl_days: int | None = 400
    """Audit log entries are deleted after this many days unless the application sets its own
    (deployment-wide entries always follow this)."""

    # Security layer (evokai.guard)
    guard_enabled: bool = True
    """Kill switch of the security layer: false turns every control off, whatever the policies."""
    ask_rules: list[dict[str, Any]] = Field(default_factory=list)
    """``EVOKAI_ASK_RULES``: the deployment's default ask rules (a JSON list of
    ``{action, argument?, part?, resource?, effect, id?, label?, tags?}``, ``evokai.guard.ask``),
    read before every application's and agent's. They only add confirmations; checked at start."""
    guard_classifier: str | None = None
    """Optional third-party injection classifier, ``module:factory`` (the ``custom`` choice)."""
    guard_classifier_timeout_ms: int = Field(default=1_500, ge=50, le=30_000)
    """How long the ``custom`` classifier and the HTTP classifiers (``azure_prompt_shields``,
    ``model_armor``...) may take, retries included, before a turn goes on without them."""
    guard_classifier_default: (
        Literal["bedrock_guardrails", "prompt_guard", "azure_prompt_shields", "custom", "none"]
        | None
    ) = None
    """``EVOKAI_GUARD_CLASSIFIER_DEFAULT``: what a policy's ``classifier: default`` (or ``true``)
    means: ``bedrock_guardrails``, ``prompt_guard``, ``azure_prompt_shields``, ``custom`` or
    ``none``. Unset: ``custom`` when
    configured, else the first available of Bedrock Guardrails and Prompt Guard."""
    guardrail_id: str | None = None
    """``EVOKAI_GUARDRAIL_ID``: the Bedrock guardrail (prompt attack filter only) for
    ``bedrock_guardrails``."""
    guardrail_version: str | None = None
    """``EVOKAI_GUARDRAIL_VERSION``: its published version (a number, not DRAFT)."""
    guardrail_region: str | None = None
    """``EVOKAI_GUARDRAIL_REGION``: where the guardrail lives (default ``EVOKAI_AWS_REGION``)."""
    guardrail_timeout_ms: int = Field(default=1_500, ge=100, le=30_000)
    """How long a Bedrock Guardrails classification may take before a turn goes on without it."""
    prompt_guard_model: str | None = None
    """``EVOKAI_PROMPT_GUARD_MODEL``: a folder with the ONNX export of Llama Prompt Guard 2 86M (or
    the official files, or the official repo id with transformers, torch and HF_TOKEN) for
    ``prompt_guard``."""
    prompt_guard_threads: int = Field(default=2, ge=1, le=64)
    """CPU threads of a Prompt Guard inference."""
    prompt_guard_timeout_ms: int = Field(default=3_000, ge=50, le=60_000)
    """How long a Prompt Guard classification may take before a turn goes on without it."""
    pii_model: str | None = None
    """``EVOKAI_PII_MODEL``: a folder with the local personal data model
    (``scripts/fetch-pii-model.py``) for ``security.pii.model.level: strong``."""
    pii_threads: int = Field(default=2, ge=1, le=64)
    """CPU threads of the local personal data model."""
    pii_timeout_ms: int = Field(default=10_000, ge=50, le=600_000)
    """How long the local model may read the texts of one model call; what it did not reach
    follows ``security.pii.model.on_error``."""
    ocr_model: str | None = None
    """``EVOKAI_OCR_MODEL``: a folder with the networks that read the text of pictures
    (``scripts/fetch-ocr-model.py``) for ``security.pii.model.pictures``."""
    ocr_threads: int = Field(default=2, ge=1, le=64)
    """CPU threads of the reading of pictures."""
    ocr_timeout_ms: int = Field(default=15_000, ge=50, le=600_000)
    """How long one picture may take, its wait included; one that was not read in time follows
    ``input.unread``."""
    azure_content_safety_endpoint: str | None = None
    """``EVOKAI_AZURE_CONTENT_SAFETY_ENDPOINT``: an Azure AI Content Safety resource
    (``https://<name>.cognitiveservices.azure.com``) for ``azure_prompt_shields`` and
    ``azure_content_safety``; declare its region in ``EVOKAI_PROVIDERS_FILE`` for the data
    protection profile."""
    azure_content_safety_key: str | None = None
    """``EVOKAI_AZURE_CONTENT_SAFETY_KEY``: its key (from the environment or a secret store
    reference, never a YAML file); unset, a Microsoft Entra ID token (``evokai.core.azure``)."""
    azure_content_safety_auth: Literal["key", "managed_identity", "default_credential"] | None = (
        None
    )
    """``EVOKAI_AZURE_CONTENT_SAFETY_AUTH``: how Evokai signs in to the resource: ``key``,
    ``managed_identity`` (an Entra ID token of the managed identity only) or ``default_credential``
    (the default credential chain). Unset: ``key`` when a key is set, else ``managed_identity``
    when a client id is set, else ``default_credential``."""
    azure_content_safety_client_id: str | None = None
    """``EVOKAI_AZURE_CONTENT_SAFETY_CLIENT_ID``: the client id of a user-assigned managed identity
    (with ``managed_identity``; unset, the system-assigned one)."""
    model_armor_template: str | None = None
    """``EVOKAI_MODEL_ARMOR_TEMPLATE``: ``projects/{p}/locations/{l}/templates/{t}`` of a Google
    Model Armor template (prompt injection and jailbreak filter, responsible AI filters) for
    ``model_armor``; the token comes from ``EVOKAI_MODEL_ARMOR_TOKEN`` or Application Default
    Credentials."""
    model_armor_endpoint: str | None = None
    """``EVOKAI_MODEL_ARMOR_ENDPOINT``: the API host (default the template location's regional host,
    ``https://modelarmor.{location}.rep.googleapis.com``)."""
    mistral_moderation_url: str | None = None
    """``EVOKAI_MISTRAL_MODERATION_URL``: Mistral's API for ``mistral_moderation`` (default
    ``https://api.mistral.ai``; ``https://api.eu.mistral.ai`` for its EU endpoint); the key is
    ``MISTRAL_API_KEY``."""
    llama_guard_url: str | None = None
    """``EVOKAI_LLAMA_GUARD_URL``: the OpenAI-compatible API of a self-hosted Llama Guard
    (``http://guard:8000/v1``) for ``llama_guard``; ``EVOKAI_LLAMA_GUARD_KEY`` if it needs one."""
    llama_guard_model: str | None = None
    """``EVOKAI_LLAMA_GUARD_MODEL``: its model name (e.g. ``meta-llama/Llama-Guard-4-12B``)."""
    security_event_ttl_days: int | None = 180
    """Security events are deleted after this many days unless the application sets its own."""

    # Gateways for coding tools (evokai.gateway)
    gateway_anthropic_url: str = "https://api.anthropic.com"
    """``EVOKAI_GATEWAY_ANTHROPIC_URL``: where a gateway forwards Anthropic Messages requests."""
    gateway_openai_url: str = "https://api.openai.com/v1"
    """``EVOKAI_GATEWAY_OPENAI_URL``: where a gateway forwards OpenAI Responses requests made with
    an OpenAI API key (``sk-...``)."""
    gateway_chatgpt_url: str = "https://chatgpt.com/backend-api/codex"
    """``EVOKAI_GATEWAY_CHATGPT_URL``: where a gateway forwards Codex's requests made with a ChatGPT
    login (the token of a ChatGPT Business or Enterprise seat)."""
    gateway_google_url: str = "https://generativelanguage.googleapis.com"
    """``EVOKAI_GATEWAY_GOOGLE_URL``: where a gateway forwards Gemini API requests."""
    gateway_mistral_url: str = "https://api.mistral.ai/v1"
    """``EVOKAI_GATEWAY_MISTRAL_URL``: where a gateway forwards Mistral's chat completions."""
    gateway_timeout_seconds: float = 900.0
    """``EVOKAI_GATEWAY_TIMEOUT_SECONDS``: the longest a gateway waits for the provider's next
    bytes (a stream can think for minutes; the provider's pings keep it alive)."""

    # The data door (evokai.data_door): what gateways share with their people's AI apps
    data_door: bool = True
    """``EVOKAI_DATA_DOOR``: serve ``{base}/mcp/data`` and the sign-in of the apps that connect to
    it. Nothing answers there until a gateway shares something."""

    # The gateway proxy (evokai.gateway.proxy): `evokai proxy`, its own process
    proxy: Literal["on", "off"] = "off"
    """``EVOKAI_PROXY``: ``on`` lets ``evokai proxy`` start (it also needs the gateway module and a
    CA). Never switched from the console."""
    proxy_port: int = 3128
    """``EVOKAI_PROXY_PORT``: where ``evokai proxy`` listens as an explicit HTTP proxy."""
    proxy_listen_host: str = "0.0.0.0"  # ruff: ignore[hardcoded-bind-all-interfaces] (a container's proxy port)
    """``EVOKAI_PROXY_LISTEN_HOST``: the address it binds."""
    proxy_max_body_mb: int = 32
    """``EVOKAI_PROXY_MAX_BODY_MB``: the largest request body read on an inspected path; a larger
    one is refused (fail closed)."""
    proxy_ca_key: str | None = None
    """``EVOKAI_PROXY_CA_KEY``: the intermediate CA's private key, as PEM or a file path (a Key
    Vault secret reference arrives as the PEM). Read only by ``evokai proxy``."""
    proxy_ca_cert: str | None = None
    """``EVOKAI_PROXY_CA_CERT``: the intermediate CA's certificate followed by the root's (what
    ``evokai proxy init-ca`` writes), as PEM or a file path. The API serves its root at
    ``/proxy/ca.crt``."""
    proxy_public_address: str | None = None
    """``EVOKAI_PROXY_PUBLIC_ADDRESS``: ``host:port`` where PCs reach the proxy (``/proxy.pac``
    is served only when it is set)."""
    proxy_egress_ips: str = ""
    """``EVOKAI_PROXY_EGRESS_IPS``: the public addresses the proxy's traffic leaves from (comma
    separated), shown in the console for the providers' IP allowlists. Informational only."""
    proxy_pac_fallback: Literal["block", "direct"] = "block"
    """``EVOKAI_PROXY_PAC_FALLBACK``: ``block`` (the PAC names only the proxy: AI traffic never goes
    around it) or ``direct`` (when the proxy cannot be reached, the PC goes direct)."""
    proxy_unidentified: Literal["block", "record"] = "block"
    """``EVOKAI_PROXY_UNIDENTIFIED``: a request whose account is not known yet, or whose e-mail is
    in no gateway: ``block`` (with a message to restart the app or contact IT) or ``record``
    (allowed on ``EVOKAI_PROXY_DEFAULT_GATEWAY``, under its rules, recorded as unidentified; without
    a default gateway ``record`` blocks). The ``proxy`` console setting overrides it."""
    proxy_default_gateway: str | None = None
    """``EVOKAI_PROXY_DEFAULT_GATEWAY``: the gateway (slug or id) whose rules, records and retention
    apply to unidentified requests in ``record``. The ``proxy`` console setting overrides it."""
    proxy_allowed_orgs: dict[str, list[str]] = Field(default_factory=dict)
    """``EVOKAI_PROXY_ALLOWED_ORGS``: per provider, the organisations whose accounts may pass
    (JSON, ``{"anthropic": ["<org uuid>"]}``); a provider not listed is not checked. The ``proxy``
    console setting overrides it."""
    proxy_sites: list[dict[str, str]] = Field(default_factory=list)
    """``EVOKAI_PROXY_SITES``: sites outside the catalogue the PAC sends to the proxy, each blocked
    (refused) or passed (tunnelled unread, counted): JSON, ``[{"host": "chat.example.com",
    "action": "block"}, {"host": "*.example.org", "action": "pass"}]``. Invalid entries are skipped
    with a warning. The ``sites`` of the ``proxy`` console setting override it."""
    proxy_block_ais: dict[str, Any] = Field(default_factory=dict)
    """``EVOKAI_PROXY_BLOCK_AIS``: the AI services the proxy blocks, by group or one by one
    (``evokai.gateway.ai_services``): JSON, ``{"all": true, "regions": ["cn"], "kinds":
    ["companions"], "services": ["deepseek"], "allowed": ["deepl"]}``, every key optional. The
    ``block_ais`` of the ``proxy`` console setting overrides it."""
    proxy_contact: str = ""
    """``EVOKAI_PROXY_CONTACT``: who people should ask, in the proxy's refusals (default: IT)."""
    proxy_locale: str = "en"
    """``EVOKAI_PROXY_LOCALE``: the language of refusals tied to no gateway (``en`` or ``it``)."""
    proxy_clients: list[str] = Field(default_factory=list)
    """``EVOKAI_PROXY_CLIENTS``: the networks whose computers may use the proxy: JSON,
    ``["203.0.113.0/24", "10.0.0.0/8"]`` (empty: private addresses only, none of the internet;
    ``["0.0.0.0/0", "::/0"]``: any). The proxy asks no password: whoever reaches its port goes out
    from its address, so the port must be reachable from the company's network only. The address
    is the one the proxy sees: behind a balancer that replaces it, limit it there instead."""
    proxy_address_identity: Literal["on", "off"] = "off"
    """``EVOKAI_PROXY_ADDRESS_IDENTITY``: ``on`` lets a PC's network address stand for the identity
    last seen from it (Cowork's bridge when nothing else names its session, the check page, the
    count of PCs). Only where the proxy sees each PC's own address: never behind Azure Container
    Apps' TCP ingress (every connection comes from the environment's Envoy), a load balancer that
    replaces the source address, or a NAT several people share."""
    proxy_drain_seconds: int = 25
    """``EVOKAI_PROXY_DRAIN_SECONDS``: on SIGTERM the proxy stops accepting connections at once and
    lets the open ones finish for this long (keep it under the platform's grace period: 30 seconds
    on Container Apps by default). A second signal stops it at once."""

    # State shared by every instance (rate counters, concurrency, sign-in codes)
    redis_url: str | None = None
    """``EVOKAI_REDIS_URL``: Redis or Valkey (``redis://host:6379/0``, ``rediss://`` for TLS) for
    the state every instance must share. Unset: each instance keeps it in its own memory."""
    resumable_seconds: float = Field(default=120, ge=0, le=900)
    """``EVOKAI_RESUMABLE_SECONDS``: how long an answer goes on with nobody reading it, when its
    client asked to be able to come back (``resumable``). 0: closing the stream always stops it."""
    redis_prefix: str = "evokai:"
    """Put before every key, so several deployments can share one Redis."""

    # Knowledge bases (evokai.knowledge)
    embedding_allow: list[str] = Field(
        default_factory=lambda: ["bedrock:amazon.titan-embed-text-v2:0", "test:*"]
    )
    """Glob patterns over ``provider:model`` of the embedding models knowledge bases may use (the
    application's data residency applies on top)."""
    embedding_model: str = "bedrock:amazon.titan-embed-text-v2:0"
    """The embedding model of a new knowledge base that does not choose one."""
    attachments_request_mb: int = Field(default=50, ge=1, le=200)
    """Largest total of the files attached to one chat message, in megabytes: the body limit of
    ``POST /v1/session/chat`` follows it (base64 adds a third) when the session's application is
    granted attachments and its agent has them on, 2 MB otherwise. Agents set lower limits."""
    knowledge_max_file_mb: int = Field(default=20, ge=1, le=200)
    """Largest document accepted (upload, address or connector), in megabytes."""
    connector_secret_envs: list[str] = Field(default_factory=list)
    """Environment variables connectors may read their secrets from: names, or patterns such as
    ``CRM_*``, each for one application (``NAME@application``) and one server (``NAME:host``) when
    it says so. Channels need them for what they send to a server of their choice. Variables
    reserved to the deployment (``EVOKAI_*``, ``AWS_*``, ``AZURE_*``, model providers' keys...) are
    never given, whatever the list says. Empty: a configuration saved through the admin API may
    name none; one from a config file may name any variable that is not reserved (as before, with a
    warning)."""
    outbound_private_allow: list[str] = Field(default_factory=list)
    """Hosts (a domain allows its subdomains) and networks (CIDR) that MCP servers, the OpenAPI
    and IMAP connectors and the console's SSO provider may reach on a private address (loopback,
    private, link-local, shared). Empty: public addresses only. ``["*"]``: no check (development).
    Cloud metadata addresses are always refused (``evokai.core.outbound``)."""
    knowledge_fetch_allow: list[str] = Field(default_factory=list)
    """Domains documents may be fetched from by address (``example.org`` also allows its
    subdomains). Empty: fetching by address is off."""
    knowledge_link_ttl: int = Field(default=600, ge=30, le=86_400)
    """Lifetime in seconds of the signed links to a document that citations carry."""
    knowledge_workers: int = Field(default=2, ge=1, le=16)
    """Documents ingested at the same time by one process."""
    document_reader: Literal["none", "azure", "docling"] = "none"
    """``EVOKAI_DOCUMENT_READER``: who reads a scanned PDF (no text layer) with text recognition:
    Azure AI Document Intelligence or a self-hosted docling-serve (``evokai.knowledge.readers``),
    when the application's data protection profile allows it. ``none``: a scan fails."""
    document_intelligence_endpoint: str | None = None
    """``EVOKAI_DOCUMENT_INTELLIGENCE_ENDPOINT``: ``https://<resource>.cognitiveservices.azure.com``."""
    document_intelligence_key: str | None = None
    """``EVOKAI_DOCUMENT_INTELLIGENCE_KEY``: its key; unset, a Microsoft Entra ID token of the
    managed identity."""
    document_intelligence_model: str = "prebuilt-layout"
    """``EVOKAI_DOCUMENT_INTELLIGENCE_MODEL``: the analysis model."""
    docling_url: str | None = None
    """``EVOKAI_DOCLING_URL``: a docling-serve of the deployment's own (``http://docling:5001``)."""
    docling_key: str | None = None
    """``EVOKAI_DOCLING_KEY``: its ``DOCLING_SERVE_API_KEY``, sent as ``X-Api-Key``."""
    rerank_model: str | None = None
    """``EVOKAI_RERANK_MODEL``: ``provider:model`` of a reranker behind the Cohere v2 rerank API,
    connected by its provider catalog endpoint (``evokai.knowledge.rerank``); a knowledge base
    whose ``retrieval.rerank`` is on reorders its candidates with it. Unset: no reranking."""

    # Long-term memory (evokai.memory)
    memory_embedding_model: str = "bedrock:amazon.titan-embed-text-v2:0"
    """Embeds memories for recall by meaning (within ``EVOKAI_EMBEDDING_ALLOW`` and the data
    residency; without it memories are recalled by their words)."""
    memory_embedding_dimensions: int = Field(default=512, ge=16, le=4096)
    memory_summary_model: str | None = None
    """``EVOKAI_MEMORY_SUMMARY_MODEL``: writes the episodes of agents that keep them (default: the
    agent's own model). Within the allow-lists and the residency like any model."""
    memory_episode_idle_minutes: int = Field(default=30, ge=1, le=10_080)
    """A conversation with no new message for this long is finished: its episode is written."""

    # Red team (evokai.evals.redteam)
    redteam_on_save: bool = True
    """``EVOKAI_REDTEAM_ON_SAVE``: run the attack suite on every saved agent version (an
    application can turn it off with ``redteam_on_save: false``; the gate always runs it)."""
    redteam_judge_model: str | None = "bedrock:eu.amazon.nova-2-lite-v1:0"
    """``EVOKAI_REDTEAM_JUDGE_MODEL``: the cheap model that grades the few attacks no rule can
    grade (an application's ``eval_judge_model`` comes first). Empty: those graders are skipped."""

    # Cost alerts (evokai.costs)
    alert_webhook_allow: list[str] = Field(default_factory=list)
    """``EVOKAI_ALERT_WEBHOOK_ALLOW``: domains a cost alert webhook may call (``example.org`` also
    allows its subdomains), https only. Empty: no webhook is called."""
    # Workflows (evokai.workflows)
    workflows_enabled: bool = True
    """Run workflow steps and schedules in this process (the routes stay on when off)."""
    workflow_workers: int = Field(default=2, ge=1, le=32)
    """Steps one process runs at the same time (two more, for applications that have none under
    way while these are busy)."""
    workflow_poll_seconds: float = Field(default=1.0, ge=0.05, le=60)
    """How often an idle worker looks for due steps (new steps in this process wake it at once)."""
    workflow_lease_seconds: int = Field(default=60, ge=5, le=3_600)
    """How long a worker holds a step beyond its timeout before another instance may take it over;
    a running step's lease is renewed while it runs."""
    workflow_schedule_seconds: float = Field(default=20, ge=1, le=600)
    """How often schedules are checked (each occurrence starts one run, whatever the instances)."""
    workflow_notify_allow: list[str] = Field(default_factory=list)
    """Domains ``notify`` steps may call (a domain allows its subdomains). Empty: notify is off."""
    workflow_secret_envs: list[str] = Field(default_factory=list)
    """Environment variables workflows may sign and verify webhooks with, each with the application
    it belongs to: ``BOOKSHOP_*@bookshop``; without an application it is everybody's. Empty: any
    variable that is not reserved, but one that another application's workflow uses."""
    workflow_hook_tolerance: int = Field(default=300, ge=30, le=3_600)
    """Seconds an inbound webhook's signed timestamp may differ from now."""
    workflow_durable_agents: bool = False
    """Run ``agent`` steps marked ``durable`` as pgtask tasks on Evokai's Postgres, their model
    calls checkpointed (``evokai.workflows.durable``); needs Postgres and migration 0026."""

    # Isolated code execution (evokai.sandbox)
    code_enabled: bool = False
    """``EVOKAI_CODE_ENABLED``: offer the ``code_run`` tool (Amazon Bedrock AgentCore Code
    Interpreter) to agents that ask for it, when their application is granted ``code``. Off by
    default."""
    code_sandbox: Literal["agentcore", "azure"] = "agentcore"
    """``EVOKAI_CODE_SANDBOX``: where ``code_run`` runs: Amazon Bedrock AgentCore Code Interpreter,
    or an Azure Container Apps dynamic sessions pool (``EVOKAI_CODE_SESSION_POOL_ENDPOINT``)."""
    code_session_pool_endpoint: str | None = None
    """``EVOKAI_CODE_SESSION_POOL_ENDPOINT``: the Python code interpreter session pool's
    ``poolManagementEndpoint`` (``https://<region>.dynamicsessions.io/subscriptions/.../
    sessionPools/<name>``), in a European region; the managed identity needs the Azure
    ContainerApps Session Executor role on it."""
    code_region: str | None = None
    """``EVOKAI_CODE_REGION``: where the code interpreter runs (default ``EVOKAI_AWS_REGION``). Only
    EU regions are accepted: any other region leaves the tool unavailable."""
    code_interpreter_id: str = "aws.codeinterpreter.v1"
    """``EVOKAI_CODE_INTERPRETER_ID``: the AWS-managed interpreter (sandbox network mode: no
    internet) or a custom one the deployment created."""
    code_timeout_seconds: int = Field(default=60, ge=5, le=900)
    """``EVOKAI_CODE_TIMEOUT_SECONDS``: what one ``code_run`` call may take, sandbox start and file
    transfers included; past it the sandbox session is stopped."""
    code_usd_per_second: float = Field(default=0.00003, ge=0, le=1)
    """``EVOKAI_CODE_USD_PER_SECOND``: the estimated cost of one sandbox session second, recorded
    with each call so it counts against the caps (1 vCPU and 2 GB at the AgentCore list prices,
    read 16/11/2026). Never shown to people."""
    code_usd_per_session_hour: float = Field(default=0, ge=0, le=10)
    """``EVOKAI_CODE_USD_PER_SESSION_HOUR``: for a sandbox billed per session hour (Azure
    dynamic sessions keep one session per conversation), the estimated cost of one: recorded with
    the first call of a conversation in an hour instead of the per-second estimate. 0 (default):
    per second. Never shown to people."""
    code_session_cooldown_seconds: int = Field(default=600, ge=60, le=3600)
    """``EVOKAI_CODE_SESSION_COOLDOWN_SECONDS``: the session pool's cooldown (Azure sessions,
    ``cooldownPeriodInSeconds``). When the pool is full, a person's own kept session used within
    it, the least recently used, is ended to make room for their new one."""
    file_link_ttl: int = Field(default=300, ge=30, le=3_600)
    """``EVOKAI_FILE_LINK_TTL``: seconds a download link of a file the agent made works (the
    person's client asks for a fresh one with its session token)."""

    # Capabilities (evokai.capabilities): what the deployment lets applications and agents turn on
    image_flavour: str | None = None
    """``lite`` or ``full``: the image this process runs in (set by the Dockerfile)."""
    capabilities: list[str] = Field(default_factory=list)
    """``EVOKAI_CAPABILITIES``: ids of the catalog this deployment offers (JSON list, ``["*"]`` for
    all of them). Each also needs the application's ``capability`` grant and the agent's own
    switch. Empty by default: nothing changes for an agent until all three say yes."""
    code_mode_timeout_seconds: float = Field(default=10, ge=1, le=120)
    """``EVOKAI_CODE_MODE_TIMEOUT_SECONDS``: execution time of one ``run_code`` program (time
    awaiting tools is not counted)."""
    code_mode_memory_mb: int = Field(default=128, ge=16, le=1_024)
    """``EVOKAI_CODE_MODE_MEMORY_MB``: heap of the in-process sandbox of one program."""
    code_mode_tool_calls: int = Field(default=50, ge=1, le=500)
    """``EVOKAI_CODE_MODE_TOOL_CALLS``: tool calls one program may make."""
    compaction_keep_tokens: int = Field(default=15_000, ge=500, le=500_000)
    """``EVOKAI_COMPACTION_KEEP_TOKENS``: tokens of the latest messages kept word for word beside
    the summary (at most half of what the history may hold); an agent may set its own."""
    compaction_buffer: float = Field(default=0.15, ge=0.0, le=0.5)
    """``EVOKAI_COMPACTION_BUFFER``: share of the context window left free for the answer and the
    estimate's error (at least 16,000 tokens, at most half the window)."""
    compaction_model: str | None = None
    """``EVOKAI_COMPACTION_MODEL``: writes the summaries (default: the agent's own model), within
    the allow-lists, the residency and the grants like any model."""
    context_windows: dict[str, int] = Field(default_factory=dict)
    """``EVOKAI_CONTEXT_WINDOWS``: input tokens per model id, over the vendored models.dev snapshot
    (``evokai.llm.context``), e.g. ``{"ollama:llama3.2": 8192}``."""
    worker_model_calls: int = Field(default=50, ge=1, le=500)
    """Model calls a capability worker may make through Evokai in one turn or run (its token)."""
    subagent_calls: int = Field(default=4, ge=1, le=20)
    """``EVOKAI_SUBAGENT_CALLS``: subagent calls one turn or run may make."""
    subagent_timeout_seconds: float = Field(default=120, ge=5, le=900)
    """``EVOKAI_SUBAGENT_TIMEOUT_SECONDS``: what one subagent call may take."""

    # Observability
    otel_exporter: Literal["otlp", "azure-monitor"] = "otlp"
    """``EVOKAI_OTEL_EXPORTER``: where OpenTelemetry goes: OTLP (``OTEL_EXPORTER_OTLP_*``, a
    collector of the deployment's own) or Azure Monitor Application Insights
    (``APPLICATIONINSIGHTS_CONNECTION_STRING``, the ``azure`` extra)."""
    otel_enabled: bool = False
    """OpenTelemetry traces, metrics and logs. Off by default; exporters read OTEL_* variables."""
    service_name: str = "evokai"

    @field_validator("signing_keys_previous", "encryption_keys", mode="before")
    @classmethod
    def _key_list(cls, v: Any) -> Any:
        if isinstance(v, str):
            text = v.strip()
            if text.startswith("["):
                import json

                return json.loads(text)
            return [k.strip() for k in text.split(",") if k.strip()]
        return v

    @field_validator("proxy_clients")
    @classmethod
    def _networks(cls, value: list[str]) -> list[str]:
        for net in value:
            ipaddress.ip_network(net, strict=False)
        return value

    @field_validator("database_tcp_user_timeout_seconds")
    @classmethod
    def _tcp_user_timeout(cls, v: float) -> float:
        from evokai.db.engine import check_tcp_user_timeout

        return check_tcp_user_timeout(v)

    @field_validator("modules")
    @classmethod
    def _modules(cls, v: str | None) -> str | None:
        from evokai.core.modules import parse

        if v is not None:
            parse(v)
        return v

    @field_validator("ask_rules")
    @classmethod
    def _ask_rules(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from evokai.guard.ask import check_rules, parse_rules, stored

        rules = parse_rules(v)
        if problems := check_rules(rules, set()):
            raise ValueError("; ".join(problems))
        return stored(rules)


@lru_cache
def get_settings() -> Settings:
    """Settings from the environment, read once.

    Returns:
        The process settings.
    """
    return Settings()
