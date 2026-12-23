"""Settings, read from the environment (set by the Helm chart)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every setting of the Platform API, read from POSTERRA_* environment variables that
    the Helm chart sets.
    """

    model_config = SettingsConfigDict(env_prefix="POSTERRA_", extra="ignore")

    # Storage
    database_url: str = "sqlite+aiosqlite:///./posterra-platform.db"
    # Fernet key that encrypts agent gateway keys at rest.
    encryption_key: str = ""

    # Sign-in (Keycloak access token forwarded by oauth2-proxy)
    oidc_issuer: str = ""
    oidc_jwks_url: str = ""
    oidc_audience: str = "posterra-oauth2-proxy"
    admin_role: str = "posterra-platform-admin"
    builder_role: str = "posterra-builder"
    # Reviewers approve or reject agents before their first publish
    reviewer_role: str = "posterra-reviewer"
    # Development only: accept unsigned tokens. Never set in a cluster.
    auth_insecure_dev: bool = False

    # Shared secret for calls from Posterra components inside Langflow.
    internal_token: str = ""

    # LiteLLM gateway
    litellm_url: str = "http://posterra-litellm:4000"
    litellm_master_key: str = ""
    # Shared builder key used by draft (unpublished) agents.
    builder_gateway_key: str = ""

    # Keycloak admin API (service account of the posterra-platform-api client)
    keycloak_url: str = "http://posterra-keycloak:8080"
    keycloak_realm: str = "posterra"
    keycloak_client_id: str = "posterra-platform-api"
    keycloak_client_secret: str = ""

    # Langflow (Studio). Studio is an add-on (docs/install/add-ons.md): the chart sets
    # studio_enabled to false when langflow.enabled is off, and the console then says
    # how to turn it on instead of calling a service that isn't there.
    studio_enabled: bool = True
    langflow_url: str = "http://posterra-langflow:7860"
    # Studio's break-glass superuser, used only for Studio's catalog policy.
    langflow_superuser: str = ""
    langflow_superuser_password: str = ""
    # Approved Studio catalog (JSON): {"components": [...], "templates": [...],
    # "providers": [...]}. Empty means the built-in default (catalog.py).
    studio_catalog: str = ""
    studio_public_url: str = "http://studio.posterra.localtest.me"
    # This console, linked from Studio's header for admins
    console_public_url: str = "http://console.posterra.localtest.me"
    gateway_public_url: str = "http://gateway.posterra.localtest.me"

    # Kubernetes (model deployments and health)
    namespace: str = "posterra"
    release: str = "posterra"
    kube_api: str = "https://kubernetes.default.svc"
    vllm_image: str = "docker.io/vllm/vllm-openai:v0.11.0"
    vllm_runtime_class: str = ""
    vllm_storage_class: str = ""
    vllm_cache_size: str = "100Gi"
    gpu_resource: str = "nvidia.com/gpu"

    # Components probed by the health page: JSON list of {name, url, kind, component}
    health_targets: str = "[]"
    # Health page service actions (restart). Admins only, always audited.
    service_actions_enabled: bool = True
    # Components (app.kubernetes.io/component) that can't be restarted from the console
    service_restart_protected: list[str] = Field(default_factory=list)
    # Initial gateway setup from the chart values (JSON), applied once.
    seed: str = "{}"

    # Agent defaults on publish
    agent_default_models: list[str] = Field(default_factory=lambda: ["agent-default", "agent-fast", "embed-default"])
    # 0 = no budget. US dollars per budget period.
    agent_default_budget_usd: float = 0.0
    # Deprecated: tokens at the old nominal $1 per million (used if budget_usd is 0).
    agent_default_token_budget: int = 0
    agent_default_budget_duration: str = "30d"
    agent_default_tpm: int = 0
    agent_default_rpm: int = 0
    # Agents need a reviewer's approval before they are first published. This is
    # the starting value: an admin can change it on the console's Approvals page.
    agent_approval_required: bool = False
    # Coding tools (My workspace > Access & requests). Developers
    # request a key; a platform admin approves it. These are what a request
    # offers and what approving it starts from (the admin can change them):
    # the aliases (those that exist; all chat aliases if none do), the budget
    # per budget duration (0 = none) and how long the key lasts.
    dev_key_models: list[str] = Field(
        default_factory=lambda: ["agent-default", "agent-fast", "agent-reasoning", "agent-frontier", "embed-default"]
    )
    dev_key_budget_usd: float = 0.0
    dev_key_budget_duration: str = "30d"
    dev_key_days: int = 90
    # Days the developer has to collect an approved key before it is revoked.
    dev_key_collect_days: int = 7
    # Coding agents and the Posterra IDE extension (docs/ide-api.md): how
    # often clients read their setup again, and how long the actions they
    # asked Posterra about are kept for policy replay.
    ide_refresh_seconds: int = 60
    ide_action_days: int = 90
    # ITSM hand-off of key requests: a ServiceNow connection (id or name).
    # With a catalog item (its sys_id) each request orders it, and Posterra
    # waits for that item's approval before an admin can approve; without one,
    # each request opens an incident. Empty = requests stay in Posterra. These
    # are starting values: an admin can change them on the Keys page.
    key_request_connection: str = ""
    key_request_catalog_item: str = ""
    key_request_wait_for_approval: bool = True
    # How often pending tickets are checked for their approval, in seconds.
    key_request_poll_seconds: int = 120

    # Legal discovery (prompt records, holds, export). Only people with one of
    # discovery_roles can use it; platform admins don't get it automatically.
    discovery_enabled: bool = True
    discovery_roles: list[str] = Field(default_factory=lambda: ["posterra-compliance"])
    # Days a prompt record's content is kept. 0 = keep forever. Records under
    # an active legal hold are never purged.
    discovery_retention_days: int = 365
    discovery_retention_interval_hours: float = 6.0
    # Topic search: embedding alias on the gateway and its vector size (bge-m3: 1024).
    discovery_embedding_alias: str = "embed-default"
    discovery_embedding_dims: int = 1024
    discovery_embedding_batch: int = 16
    # Characters of a record embedded for topic search (bge-m3 reads ~8k tokens).
    discovery_embedding_chars: int = 6000
    discovery_export_max_records: int = 5000

    console_dir: str = "/app/console"

    # Connector Hub. Empty URL: the Platform API runs connector actions itself
    # (development and tests). In the cluster the Hub is its own Deployment and
    # the only Posterra service allowed to reach business systems.
    connector_hub_url: str = ""
    # Where the Connector Hub asks for policy decisions before each action: the
    # Platform API. Empty decides in-process (no separate Hub).
    policy_check_url: str = ""
    # What the Hub does when the policy check can't answer: run the action
    # anyway (true) or refuse it.
    policy_fail_open: bool = True
    # Mounted Secret with values that connections reference as ${secret:name}
    connector_secret_dir: str = "/var/run/posterra/connector-secrets"
    # Where MCP clients reach the Hub (shown on the Connections page)
    connectors_public_url: str = "http://connectors.posterra.localtest.me"
    # Keycloak identity provider alias for Entra ID sign-in (matches the chart)
    connectors_entra_alias: str = "entra"
    # Connections created once on first start (JSON list, same shape as
    # POST /api/connections). The chart uses it for the demo connections to
    # the mock systems.
    connectors_seed: str = "[]"
    # Public Keycloak URL, for the redirect URI shown in the Entra ID wizard
    auth_public_url: str = "http://auth.posterra.localtest.me"

    # Langfuse, for shadow-test scores (shown next to the gateway's traces).
    # Empty: scores stay in Posterra only.
    langfuse_host: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    # Calls each shadow test replays per minute at most
    shadow_calls_per_minute: int = 20
    # AIOps copilot: the chat alias it asks by default (a local alias keeps
    # Posterra's operational data on site; the console can change it)
    copilot_alias: str = "agent-default"

    # Policies: the OPA server (a sidecar) that runs them. Empty runs them
    # in-process on rego-cpp (development and tests).
    opa_url: str = ""
    # Most past calls one replay looks at (the newest first).
    policy_replay_max_records: int = 20000

    # Observability (docs/observability.md). The chart turns it on together
    # with the OpenTelemetry Collector; tracing itself is configured by the
    # standard OTEL_* environment variables.
    observability_enabled: bool = False
    # Secret for posterra.user.pseudo_id (HMAC of a person's name in telemetry)
    telemetry_salt: str = ""
    # Collector objects the Platform API manages (AIOps destinations)
    otel_collector_deployment: str = "posterra-otel-collector"
    otel_destinations_configmap: str = "posterra-otel-collector-destinations"
    otel_destinations_secret: str = "posterra-otel-destinations"
    # Whether the collector has a persistent queue (file_storage extension)
    otel_persistent_queue: bool = False
    # Collector's own endpoints, for the Observability page
    otel_collector_health_url: str = "http://posterra-otel-collector:13133/"
    otel_collector_metrics_url: str = "http://posterra-otel-collector:8888/metrics"
    # Links shown on the console
    grafana_public_url: str = ""
    traces_public_url: str = ""
    # AIOps destinations created once on first start (JSON list, same shape as
    # POST /api/observability/destinations)
    observability_seed: str = "[]"
    # Seconds between gateway spend snapshots exported as metrics
    spend_metrics_interval: int = 60


@lru_cache
def get_settings() -> Settings:
    """The settings for this process, read once."""
    return Settings()
