"""Desired state and audit log (PostgreSQL in the cluster, SQLite in tests)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def now() -> datetime:
    """The current time in UTC."""
    return datetime.now(UTC)


def new_id() -> str:
    """A new 12-character id."""
    return uuid.uuid4().hex[:12]


class Base(DeclarativeBase):
    """The base for every table. dict and list columns are stored as JSON."""

    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


class ModelServer(Base):
    """Where models run: an Ollama server, vLLM deployments we manage, or an
    existing OpenAI-compatible server (for example a vLLM container on the host)."""

    __tablename__ = "model_servers"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    # ollama | vllm-managed | openai
    kind: Mapped[str] = mapped_column(String(20))
    url: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    models: Mapped[list[Model]] = relationship(back_populates="server", cascade="all, delete-orphan")


class Model(Base):
    """A model available on a server, by the name that server serves it under."""

    __tablename__ = "models"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    server_id: Mapped[str] = mapped_column(ForeignKey("model_servers.id"))
    # Ollama tag (qwen3:8b) or Hugging Face repo id (Qwen/Qwen3-8B)
    source: Mapped[str] = mapped_column(String(300))
    # Name the server answers to (Ollama tag, vLLM --served-model-name)
    served_name: Mapped[str] = mapped_column(String(300))
    # chat | embedding
    type: Mapped[str] = mapped_column(String(20), default="chat")
    # requested | deploying | pulling | ready | failed | stopped | removing
    status: Mapped[str] = mapped_column(String(20), default="ready")
    status_detail: Mapped[str] = mapped_column(Text, default="")
    # vLLM: gpu_memory_utilization, max_model_len, quantization, tool_parser, extra_args
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    server: Mapped[ModelServer] = relationship(back_populates="models")


class Alias(Base):
    """What agents ask for (agent-default, ...). Maps to one or more models
    (load balanced) and falls back to other aliases on failure."""

    __tablename__ = "aliases"
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    type: Mapped[str] = mapped_column(String(20), default="chat")
    description: Mapped[str] = mapped_column(Text, default="")
    model_ids: Mapped[list[Any]] = mapped_column(default=list)
    fallbacks: Mapped[list[Any]] = mapped_column(default=list)
    # What coding agents need to know about the alias (docs/ide-api.md): an
    # admin's overrides ("set") and the last agent check ("agent_check").
    capabilities: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class Agent(Base):
    """A published Studio flow and its own gateway key."""

    __tablename__ = "agents"
    flow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    owner: Mapped[str] = mapped_column(String(200))
    owner_sub: Mapped[str] = mapped_column(String(200), default="")
    workspace: Mapped[str] = mapped_column(String(200), default="default")
    # published | retired, and with approvals on: pending (waiting for a
    # reviewer) | approved (the owner can publish) | rejected
    status: Mapped[str] = mapped_column(String(20), default="published")
    key_alias: Mapped[str] = mapped_column(String(200), default="")
    # LiteLLM's hashed key id (what spend logs and /key/info use)
    key_token: Mapped[str] = mapped_column(String(200), default="")
    # The key itself, encrypted (the Posterra Model component needs it at run time)
    key_encrypted: Mapped[str] = mapped_column(Text, default="")
    # A Studio API key for the agent's endpoint, encrypted (Posterra Agent Call uses it)
    endpoint_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    models: Mapped[list[Any]] = mapped_column(default=list)
    token_budget: Mapped[int] = mapped_column(Integer, default=0)
    budget_duration: Mapped[str] = mapped_column(String(20), default="30d")
    tpm_limit: Mapped[int] = mapped_column(Integer, default=0)
    rpm_limit: Mapped[int] = mapped_column(Integer, default=0)
    # Budget in US dollars per budget_duration (0 = none). Replaces token_budget,
    # which counted tokens at a nominal $1 per million.
    budget_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    last_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    endpoint: Mapped[str] = mapped_column(String(500), default="")
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    workflow: Mapped[dict[str, Any] | None] = mapped_column(nullable=True)
    # Review before the first publish: what the reviewer saw (description and
    # components, captured when the owner asked) and their decision
    review: Mapped[dict[str, Any] | None] = mapped_column(nullable=True, default=dict)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[str] = mapped_column(String(200), default="", server_default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str] = mapped_column(Text, default="", server_default="")


class ProviderConfig(Base):
    """A cloud LLM provider account (Anthropic, Azure OpenAI, Bedrock, ...).

    One row per ModelServer of kind "cloud". Non-secret settings (endpoint,
    region, project) are in config; secrets are one Fernet-encrypted JSON blob
    that the API never returns. revision goes up on every credential or
    setting change so the gateway's deployments are replaced.
    """

    __tablename__ = "provider_configs"
    server_id: Mapped[str] = mapped_column(ForeignKey("model_servers.id", ondelete="CASCADE"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(40))
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    credentials_encrypted: Mapped[str] = mapped_column(Text, default="")
    # Last 4 characters of each secret, for "•••• abcd" hints.
    secret_hints: Mapped[dict[str, Any]] = mapped_column(default=dict)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_test_message: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ApiKey(Base):
    """A gateway key an admin issued to a person, a workspace or a service.

    (Agent keys live on Agent; the key service presents both as one list.)
    The key itself is shown once and never stored, only LiteLLM's hashed id.
    """

    __tablename__ = "api_keys"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    # user | workspace | service
    owner_type: Mapped[str] = mapped_column(String(20))
    # Keycloak username, workspace name, or a free-text service name
    owner: Mapped[str] = mapped_column(String(200))
    # Workspace whose LiteLLM team (and team budget) the key counts against
    workspace: Mapped[str] = mapped_column(String(200), default="")
    key_token: Mapped[str] = mapped_column(String(200), default="", index=True)
    key_hint: Mapped[str] = mapped_column(String(40), default="")
    models: Mapped[list[Any]] = mapped_column(default=list)
    budget_usd: Mapped[float] = mapped_column(Float, default=0.0)
    budget_duration: Mapped[str] = mapped_column(String(20), default="30d")
    tpm_limit: Mapped[int] = mapped_column(Integer, default=0)
    rpm_limit: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # active | blocked | revoked | retiring (replaced by a rotation, ends at revoke_at)
    status: Mapped[str] = mapped_column(String(20), default="active")
    revoke_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replaced_by: Mapped[str] = mapped_column(String(40), default="")
    rotated_from: Mapped[str] = mapped_column(String(40), default="")
    # Same for every rotation of a key (the first key's id); LiteLLM metadata posterra_key_id
    lineage_id: Mapped[str] = mapped_column(String(40), default="")
    created_by: Mapped[str] = mapped_column(String(200), default="")
    # A person's coding-tool key: their Keycloak groups when they created it,
    # so the key can also sign them in to the Connector Hub's MCP server.
    groups: Mapped[list[Any] | None] = mapped_column(nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KeyLeak(Base):
    """A gateway key found where it shouldn't be: pasted into a prompt or a
    model's answer, or reported by a secret scanner (GitHub, Gitleaks,
    TruffleHog). Matched by hash: Posterra never stores the key itself."""

    __tablename__ = "key_leaks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # The key record: an ApiKey lineage id, or agent:<flow id>
    key_id: Mapped[str] = mapped_column(String(100), index=True)
    key_token: Mapped[str] = mapped_column(String(200), default="")
    key_name: Mapped[str] = mapped_column(String(300), default="")
    # prompt | report
    found_in: Mapped[str] = mapped_column(String(20))
    # The prompt record id, or what the reporter said (a repository and file, a ticket)
    where: Mapped[str] = mapped_column(String(500), default="")
    reported_by: Mapped[str] = mapped_column(String(200), default="")
    # blocked | alerted (blocking was off or failed)
    action: Mapped[str] = mapped_column(String(20), default="alerted")
    found_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    # Set when the key is rotated or revoked, or someone marks it handled
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str] = mapped_column(String(200), default="")


class KeyRequest(Base):
    """A developer's request for a coding-tools key (My workspace, Access & requests). A platform admin
    approves or rejects it; when an ITSM connection is set, the request is also
    a ticket there (a catalog request or an incident) that Posterra keeps up to
    date. An approved key waits here, encrypted, until the developer collects
    it once (docs/coding-tools.md)."""

    __tablename__ = "key_requests"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    requester: Mapped[str] = mapped_column(String(200), index=True)
    requester_email: Mapped[str] = mapped_column(String(320), default="")
    requester_name: Mapped[str] = mapped_column(String(200), default="")
    groups: Mapped[list[Any]] = mapped_column(default=list)
    tool: Mapped[str] = mapped_column(String(80), default="")
    purpose: Mapped[str] = mapped_column(Text, default="")
    models: Mapped[list[Any]] = mapped_column(default=list)
    budget_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # pending | approved (key waiting to be collected) | collected | rejected | cancelled | expired
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # The ITSM ticket: catalog (a requested item) or incident
    ticket_kind: Mapped[str] = mapped_column(String(20), default="")
    ticket: Mapped[str] = mapped_column(String(60), default="")
    ticket_link: Mapped[str] = mapped_column(String(500), default="")
    # The ticket's own approval (catalog requests): requested | approved | rejected | ...
    ticket_approval: Mapped[str] = mapped_column(String(40), default="")
    ticket_state: Mapped[str] = mapped_column(String(40), default="")
    ticket_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ticket_error: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(String(200), default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    key_id: Mapped[str] = mapped_column(String(40), default="")
    # The issued key, encrypted, until the developer collects it (then wiped)
    sealed_key: Mapped[str] = mapped_column(Text, default="")
    collect_by: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Open in VS Code: the SHA-256 of a one-time code Posterra Code swaps for the
    # key at the gateway, and when the code stops working. Never the code itself.
    signin_hash: Mapped[str] = mapped_column(String(64), default="", server_default="")
    signin_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Automatic approval: the group that approved it, when no admin had to
    auto_group: Mapped[str] = mapped_column(String(200), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TeamPolicy(Base):
    """Budget, limits and allowed aliases for a workspace (a LiteLLM team)."""

    __tablename__ = "team_policies"
    workspace: Mapped[str] = mapped_column(String(200), primary_key=True)
    team_id: Mapped[str] = mapped_column(String(100))
    models: Mapped[list[Any]] = mapped_column(default=list)
    budget_usd: Mapped[float] = mapped_column(Float, default=0.0)
    budget_duration: Mapped[str] = mapped_column(String(20), default="30d")
    tpm_limit: Mapped[int] = mapped_column(Integer, default=0)
    rpm_limit: Mapped[int] = mapped_column(Integer, default=0)
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class AuditEvent(Base):
    """One entry in the audit log: who did what to which target, whether it worked, the
    details and the trace id of the request.
    """

    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(100))
    target: Mapped[str] = mapped_column(String(300), default="")
    # ok | failed
    outcome: Mapped[str] = mapped_column(String(20), default="ok")
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # W3C trace of the request that made the change (links the audit log to traces)
    trace_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)


class Setting(Base):
    """A stored setting by key, with room for text, a flag or a number."""

    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    flag: Mapped[bool] = mapped_column(Boolean, default=False)
    number: Mapped[float] = mapped_column(Float, default=0.0)


class Connection(Base):
    """A configured connection to a business system (connectors/), with the
    admin's rules for who may use it and how."""

    __tablename__ = "connections"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # Connector type: microsoft-graph | servicenow | workday | salesforce | rest | mcp
    type: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text, default="")
    # Non-secret settings
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Secret settings as an encrypted JSON object (never returned by the API)
    secrets_encrypted: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Actions agents may use. Writes also need allow_write.
    enabled_actions: Mapped[list[Any]] = mapped_column(default=list)
    allow_write: Mapped[bool] = mapped_column(Boolean, default=False)
    # Workspaces whose published agents may use it; empty = every workspace
    workspaces: Mapped[list[Any]] = mapped_column(default=list)
    # What draft (unpublished) flows may do: none | read | full
    draft_access: Mapped[str] = mapped_column(String(10), default="read")
    # Calls per minute across all agents; 0 = no limit
    rate_limit: Mapped[int] = mapped_column(Integer, default=60)
    # Tools discovered from an external MCP server
    discovered: Mapped[list[Any]] = mapped_column(default=list)
    # untested | ok | failed
    status: Mapped[str] = mapped_column(String(20), default="untested")
    status_detail: Mapped[str] = mapped_column(Text, default="")
    tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class ObservabilityDestination(Base):
    """An AIOps destination for telemetry or alerts (observability.py). Secret
    settings are encrypted; the Platform API writes them into the collector's
    Secret when it applies the configuration."""

    __tablename__ = "observability_destinations"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(40))
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    secrets_encrypted: Mapped[str] = mapped_column(Text, default="")
    # traces | metrics | logs | alerts
    signals: Mapped[list[Any]] = mapped_column(default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_test_message: Mapped[str] = mapped_column(Text, default="")


class AlertEvent(Base):
    """An alert Posterra raised (from Alertmanager) and where it was delivered."""

    __tablename__ = "alert_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    name: Mapped[str] = mapped_column(String(200))
    # firing | resolved
    status: Mapped[str] = mapped_column(String(20))
    severity: Mapped[str] = mapped_column(String(20), default="warning")
    summary: Mapped[str] = mapped_column(Text, default="")
    fingerprint: Mapped[str] = mapped_column(String(100), default="", index=True)
    labels: Mapped[dict[str, Any]] = mapped_column(default=dict)
    delivered: Mapped[dict[str, Any]] = mapped_column(default=dict)


class ConnectorCall(Base):
    """One action an agent or person ran through the Connector Hub. Records
    who, what and the result, never the data that went in or out."""

    __tablename__ = "connector_calls"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    connection_id: Mapped[str] = mapped_column(String(60), index=True)
    action: Mapped[str] = mapped_column(String(100))
    write: Mapped[bool] = mapped_column(Boolean, default=False)
    # flow | mcp | console
    via: Mapped[str] = mapped_column(String(20), default="flow")
    caller: Mapped[str] = mapped_column(String(200), default="")
    agent: Mapped[str] = mapped_column(String(300), default="")
    workspace: Mapped[str] = mapped_column(String(200), default="")
    # ok | failed | denied
    outcome: Mapped[str] = mapped_column(String(20), default="ok")
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    # W3C trace id of the request that made the call (from traceparent)
    trace_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    # Studio agents: published | draft
    agent_stage: Mapped[str] = mapped_column(String(20), default="")


# ---------------------------------------------------------------------------
# Legal discovery: the system of record for prompts and responses
# ---------------------------------------------------------------------------


class PromptRecord(Base):
    """One model call through the gateway, as the gateway saw it.

    Append-only and hash-chained: content_sha256 covers the record's identity
    and content fields, and chain_sha256 = sha256(prev_chain_sha256 +
    content_sha256), in id order. Retention blanks the content of expired,
    unheld records (purged_at) but keeps the row and its hashes, so the chain
    still verifies after a purge."""

    __tablename__ = "prompt_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    record_id: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    request_id: Mapped[str] = mapped_column(String(200), default="", index=True)
    call_type: Mapped[str] = mapped_column(String(60), default="")
    # ok | failed
    status: Mapped[str] = mapped_column(String(20), default="ok")
    # Who: the person (Keycloak username) when known, and the key used
    user: Mapped[str] = mapped_column(String(200), default="", index=True)
    key_alias: Mapped[str] = mapped_column(String(200), default="", index=True)
    key_hash: Mapped[str] = mapped_column(String(200), default="", index=True)
    # Posterra key record id: stays the same when a key is rotated
    posterra_key_id: Mapped[str] = mapped_column(String(100), default="", index=True)
    key_owner_type: Mapped[str] = mapped_column(String(20), default="")
    # What: agent (Studio flow) and workspace
    agent_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    agent_name: Mapped[str] = mapped_column(String(300), default="")
    workspace: Mapped[str] = mapped_column(String(200), default="", index=True)
    session_id: Mapped[str] = mapped_column(String(200), default="")
    model_alias: Mapped[str] = mapped_column(String(200), default="")
    model: Mapped[str] = mapped_column(String(300), default="")
    provider: Mapped[str] = mapped_column(String(100), default="")
    prompt: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    response: Mapped[str] = mapped_column(Text, default="")
    # Prompt and response flattened to text, for keyword search
    search_text: Mapped[str] = mapped_column(Text, default="")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict[str, Any]] = mapped_column(default=dict)
    content_sha256: Mapped[str] = mapped_column(String(64), default="")
    prev_chain_sha256: Mapped[str] = mapped_column(String(64), default="")
    chain_sha256: Mapped[str] = mapped_column(String(64), default="")
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)


class PromptEmbedding(Base):
    """Topic search vector for a record. On PostgreSQL with pgvector the
    vector lives in a 'vec' column added at startup and 'vector' stays empty;
    elsewhere it is kept here as JSON and compared in Python."""

    __tablename__ = "prompt_embeddings"
    record_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    model: Mapped[str] = mapped_column(String(200), default="")
    dims: Mapped[int] = mapped_column(Integer, default=0)
    vector: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LegalHold(Base):
    """Records matching the criteria (or listed by id) are never purged by
    retention while the hold is active."""

    __tablename__ = "legal_holds"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    matter: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    # Same filters as a search, minus topic (holds must be deterministic)
    criteria: Mapped[dict[str, Any]] = mapped_column(default=dict)
    record_ids: Mapped[list[Any]] = mapped_column(default=list)
    custodians: Mapped[list[Any]] = mapped_column(default=list)
    # active | released
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    released_by: Mapped[str] = mapped_column(String(200), default="")
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    release_reason: Mapped[str] = mapped_column(Text, default="")


class DiscoveryExport(Base):
    """Every export produced, with the hashes it was produced with."""

    __tablename__ = "discovery_exports"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    matter: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    criteria: Mapped[dict[str, Any]] = mapped_column(default=dict)
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    manifest_sha256: Mapped[str] = mapped_column(String(64), default="")
    archive_sha256: Mapped[str] = mapped_column(String(64), default="")
    redacted: Mapped[bool] = mapped_column(Boolean, default=False)


class EstateApp(Base):
    """An AI app found in use (AI estate), and the admin's decision on it."""

    __tablename__ = "estate_apps"
    # Catalog id (chatgpt, cursor, ...) or entra-<appId> for an unknown AI app
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(40), default="unknown")
    # discovered | sanctioned | onboarded | blocked | ignored
    status: Mapped[str] = mapped_column(String(20), default="discovered")
    owner: Mapped[str] = mapped_column(String(200), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(String(200), default="")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # Entra ID enterprise apps (service principals) for this app: [{id, app_id, name, enabled}]
    entra_apps: Mapped[list[Any]] = mapped_column(default=list)
    # Delegated scopes people granted it, across all grants
    scopes: Mapped[list[Any]] = mapped_column(default=list)
    org_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    # Posterra key issued when it was onboarded
    key_id: Mapped[str] = mapped_column(String(40), default="")


class EstateUse(Base):
    """Who uses an AI app, per source (one row per app, person and source)."""

    __tablename__ = "estate_uses"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app_id: Mapped[str] = mapped_column(String(100), index=True)
    # Sign-in name or the user field from a log ("" = organisation-wide, e.g. admin consent)
    user: Mapped[str] = mapped_column(String(300), default="")
    # entra-signin | entra-consent | log:<name>
    source: Mapped[str] = mapped_column(String(120))
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    events: Mapped[int] = mapped_column(Integer, default=0)
    bytes: Mapped[int] = mapped_column(Integer, default=0)


class EstateScan(Base):
    """Each scan or log import, with what it found."""

    __tablename__ = "estate_scans"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    # entra | log
    kind: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(200), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # ok | partial | failed
    outcome: Mapped[str] = mapped_column(String(20), default="ok")
    message: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[list[Any]] = mapped_column(default=list)
    apps_found: Mapped[int] = mapped_column(Integer, default=0)
    new_apps: Mapped[int] = mapped_column(Integer, default=0)
    by: Mapped[str] = mapped_column(String(200), default="")


class UsageSource(Base):
    """Somewhere AI use happens outside the Posterra gateway, and how Posterra reads it:
    a provider's organisation usage API (pulled), another gateway or app
    sending OpenTelemetry GenAI spans (pushed), or usage exports (imported)."""

    __tablename__ = "usage_sources"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # openai | anthropic | otlp | csv
    kind: Mapped[str] = mapped_column(String(20))
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Pull sources: the encrypted admin key. Push sources: the ingest token's sha256.
    secret_encrypted: Mapped[str] = mapped_column(Text, default="")
    token_sha256: Mapped[str] = mapped_column(String(64), default="", index=True)
    secret_hint: Mapped[str] = mapped_column(String(40), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # ok | failed | "" (never)
    last_outcome: Mapped[str] = mapped_column(String(20), default="")
    last_message: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class UsageRow(Base):
    """Daily AI use from one outside source, per provider, model and who used it."""

    __tablename__ = "usage_rows"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(60), index=True)
    # YYYY-MM-DD (UTC)
    day: Mapped[str] = mapped_column(String(10), index=True)
    provider: Mapped[str] = mapped_column(String(100), default="")
    model: Mapped[str] = mapped_column(String(300), default="")
    # An API key id, project, workspace, user or service name, as the source reports it
    principal: Mapped[str] = mapped_column(String(300), default="")
    # usage (tokens) | cost (a billed amount without tokens, e.g. a provider's cost report line)
    kind: Mapped[str] = mapped_column(String(10), default="usage")
    requests: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    cost_known: Mapped[bool] = mapped_column(Boolean, default=False)


class ExpenseCharge(Base):
    """A card transaction or expense line charged to an AI vendor, read from the
    expense or card system (only AI vendors' lines are kept)."""

    __tablename__ = "expense_charges"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(60), index=True)
    # The system's own id for the line, or a hash of the row for CSV imports
    external_id: Mapped[str] = mapped_column(String(200), index=True)
    # YYYY-MM-DD, the transaction date
    day: Mapped[str] = mapped_column(String(10), index=True)
    merchant: Mapped[str] = mapped_column(String(300), default="")
    description: Mapped[str] = mapped_column(String(500), default="")
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    # Who paid: an email or sign-in name where the system gives one, else a name
    employee: Mapped[str] = mapped_column(String(300), default="", index=True)
    employee_name: Mapped[str] = mapped_column(String(200), default="")
    # card | reimbursed (paid personally and claimed) | "" (unknown)
    paid_with: Mapped[str] = mapped_column(String(20), default="")
    # The AI estate app (catalog id) and the model provider, when there is one
    app_id: Mapped[str] = mapped_column(String(100), default="", index=True)
    provider: Mapped[str] = mapped_column(String(100), default="")
    # Expense report name or id, if the line is on one
    report: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CostCentre(Base):
    """Who pays for AI use: a cost centre or department in the company's books."""

    __tablename__ = "cost_centres"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # The code finance uses (ERP or general ledger), shown in exports
    code: Mapped[str] = mapped_column(String(100), default="")
    owner: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CostRule(Base):
    """Charge matching use to a cost centre. The first matching rule wins."""

    __tablename__ = "cost_rules"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    cost_centre_id: Mapped[str] = mapped_column(String(60), index=True)
    # workspace | user | key | agent | outside_principal | outside_source | seat_plan
    match: Mapped[str] = mapped_column(String(30))
    # Exact value or a wildcard pattern (sales-*), case-insensitive
    pattern: Mapped[str] = mapped_column(String(300))
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SeatPlan(Base):
    """A per-seat AI subscription (ChatGPT Enterprise, Microsoft 365 Copilot, ...)."""

    __tablename__ = "seat_plans"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    vendor: Mapped[str] = mapped_column(String(100), default="")
    # The AI estate app it pays for, if any
    estate_app_id: Mapped[str] = mapped_column(String(100), default="")
    seats: Mapped[int] = mapped_column(Integer, default=0)
    # People who used it in the last 30 days, when known (for idle seats)
    active_seats: Mapped[int | None] = mapped_column(Integer, nullable=True)
    price_per_seat_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # Empty: charged by cost rules on the plan's name, else unallocated
    cost_centre_id: Mapped[str] = mapped_column(String(60), default="")
    # YYYY-MM-DD; empty means open-ended
    starts_on: Mapped[str] = mapped_column(String(10), default="")
    ends_on: Mapped[str] = mapped_column(String(10), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class LedgerInvoice(Base):
    """What a vendor actually billed for a month, to reconcile with what Posterra measured."""

    __tablename__ = "ledger_invoices"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    vendor: Mapped[str] = mapped_column(String(100))
    # YYYY-MM
    month: Mapped[str] = mapped_column(String(7), index=True)
    amount_usd: Mapped[float] = mapped_column(Float, default=0.0)
    reference: Mapped[str] = mapped_column(String(200), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Budget(Base):
    """A monthly AI budget for a cost centre, use case or anything ledger rules
    match (workspace, person, key, agent, card vendor...). Posterra forecasts
    the month and alerts at each threshold once a month."""

    __tablename__ = "budgets"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # cost_centre | use_case | total | any ledger match (workspace, user, key, ...)
    scope: Mapped[str] = mapped_column(String(30))
    # The cost centre or use case id, or a pattern for a ledger match (sales-*)
    target: Mapped[str] = mapped_column(String(300), default="")
    monthly_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # Alert when spent (or forecast to spend) reaches these shares of the budget
    thresholds: Mapped[list] = mapped_column(JSON, default=lambda: [0.8, 1.0])
    # Also alert when the month-end forecast goes over the budget
    alert_on_forecast: Mapped[bool] = mapped_column(Boolean, default=True)
    owner: Mapped[str] = mapped_column(String(200), default="")
    # {"YYYY-MM": ["0.8", "1.0", "forecast"]}: alerts already sent
    alerted: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class UseCase(Base):
    """A business purpose AI is spent on, such as "Customer support deflection".
    Its cost is the ledger lines its rules match; its value is the outcomes it
    produced, each worth a set amount and some minutes of someone's time."""

    __tablename__ = "use_cases"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    owner: Mapped[str] = mapped_column(String(200), default="")
    # What one outcome is called, singular: "resolved ticket", "drafted contract"
    outcome_name: Mapped[str] = mapped_column(String(100), default="outcome")
    # manual: counts recorded by people or posted by another system
    # requests: the model calls on the use case's ledger lines
    measure: Mapped[str] = mapped_column(String(20), default="manual")
    value_per_outcome_usd: Mapped[float] = mapped_column(Float, default=0.0)
    minutes_saved_per_outcome: Mapped[float] = mapped_column(Float, default=0.0)
    # Loaded cost of an hour of the people whose time is saved
    hourly_cost_usd: Mapped[float] = mapped_column(Float, default=60.0)
    # Rules that put ledger lines on this use case: [{"match": "agent", "pattern": "IT helper"}]
    rules: Mapped[list] = mapped_column(JSON, default=list)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class UseCaseOutcome(Base):
    """A count of outcomes for a use case on a day."""

    __tablename__ = "use_case_outcomes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    use_case_id: Mapped[str] = mapped_column(String(60), index=True)
    # YYYY-MM-DD
    day: Mapped[str] = mapped_column(String(10), index=True)
    count: Mapped[float] = mapped_column(Float, default=0.0)
    note: Mapped[str] = mapped_column(String(500), default="")
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AgentRun(Base):
    """One run of an agent, from the OpenTelemetry trace it sent (one trace is
    one run). Spans of a trace can arrive in several batches, so a run is
    updated as they come. Only timings, counts, models and errors are kept,
    never prompt or response content."""

    __tablename__ = "agent_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(60), index=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    # gen_ai.agent.name, else the resource's service.name
    agent: Mapped[str] = mapped_column(String(300), default="", index=True)
    agent_id: Mapped[str] = mapped_column(String(300), default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    # ok | error
    status: Mapped[str] = mapped_column(String(10), default="ok")
    error: Mapped[str] = mapped_column(Text, default="")
    spans: Mapped[int] = mapped_column(Integer, default=0)
    model_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    failed_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    models: Mapped[list] = mapped_column(JSON, default=list)


class HealthTarget(Base):
    """A health target (service level objective) for an agent, alias, key or
    workspace: an error rate, p95 latency or cost per run to stay within over a
    rolling window. Posterra checks every 5 minutes and alerts when it is
    breached and again when it recovers."""

    __tablename__ = "health_targets"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # all | agent | alias | key | workspace
    scope: Mapped[str] = mapped_column(String(20), default="all")
    # Exact value or a wildcard pattern, case-insensitive
    target: Mapped[str] = mapped_column(String(300), default="")
    # error_rate (share 0-1) | p95_ms | cost_per_run_usd
    metric: Mapped[str] = mapped_column(String(30))
    threshold: Mapped[float] = mapped_column(Float, default=0.0)
    window_minutes: Mapped[int] = mapped_column(Integer, default=60)
    # Fewer calls or runs than this in the window: no verdict
    min_volume: Mapped[int] = mapped_column(Integer, default=20)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    owner: Mapped[str] = mapped_column(String(200), default="")
    # ok | breached | no_data
    state: Mapped[str] = mapped_column(String(20), default="no_data")
    state_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class GpuCost(Base):
    """What a model server costs per month: amortised hardware, power and hosting."""

    __tablename__ = "gpu_costs"
    server_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    monthly_usd: Mapped[float] = mapped_column(Float, default=0.0)
    notes: Mapped[str] = mapped_column(Text, default="")
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class Policy(Base):
    """A Rego policy, enforced at Posterra's control points (the gateway first).

    Edits go to `draft`; publishing copies the draft to `rego`, the version
    that runs. A policy is tried against past calls (replay) before it goes live."""

    __tablename__ = "policies"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    draft: Mapped[str] = mapped_column(Text, default="")
    rego: Mapped[str] = mapped_column(Text, default="")
    # draft (never published) | monitor (log only) | enforce | off
    mode: Mapped[str] = mapped_column(String(20), default="draft")
    # Where the published version applies: gateway (model calls) and/or
    # connector (Connector Hub actions from agents, MCP clients and the console)
    points: Mapped[list[Any]] = mapped_column(default=lambda: ["gateway"])
    # Where the draft would apply, published with it
    draft_points: Mapped[list[Any]] = mapped_column(default=lambda: ["gateway"])
    version: Mapped[int] = mapped_column(Integer, default=0)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[str] = mapped_column(String(200), default="")
    # The last replay of the draft: status, counts and examples (never content)
    last_replay: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    updated_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class PolicyDecision(Base):
    """A call a live policy blocked or redacted, or would have (monitor mode)."""

    __tablename__ = "policy_decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    point: Mapped[str] = mapped_column(String(20), default="gateway")
    policy_id: Mapped[str] = mapped_column(String(60), index=True)
    policy_version: Mapped[int] = mapped_column(Integer, default=0)
    # enforce | monitor
    mode: Mapped[str] = mapped_column(String(20))
    # deny | redact
    action: Mapped[str] = mapped_column(String(20))
    reasons: Mapped[list[Any]] = mapped_column(default=list)
    user: Mapped[str] = mapped_column(String(200), default="")
    key: Mapped[str] = mapped_column(String(200), default="")
    workspace: Mapped[str] = mapped_column(String(200), default="")
    agent: Mapped[str] = mapped_column(String(300), default="")
    model: Mapped[str] = mapped_column(String(300), default="")
    # Connector point: connection.action
    target: Mapped[str] = mapped_column(String(300), default="")


class IdeClient(Base):
    """A coding agent or IDE extension that reads its setup from Posterra with
    a coding-tools key: one row per key lineage and client name."""

    __tablename__ = "ide_clients"
    # <key lineage id>:<client name>
    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    key_lineage: Mapped[str] = mapped_column(String(40), index=True)
    user: Mapped[str] = mapped_column(String(200), default="")
    # posterra-vscode, claude-code-hook, posterra-harness, cline, ...
    client: Mapped[str] = mapped_column(String(80), default="")
    version: Mapped[str] = mapped_column(String(40), default="")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    checks: Mapped[int] = mapped_column(Integer, default=0)
    denied: Mapped[int] = mapped_column(Integer, default=0)


class IdeAction(Base):
    """One action a coding agent asked Posterra about before running it: a
    terminal command, a file write, an MCP tool. Kept for replay. Secrets
    found in the text are replaced before it is stored."""

    __tablename__ = "ide_actions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    user: Mapped[str] = mapped_column(String(200), default="")
    key_lineage: Mapped[str] = mapped_column(String(40), default="")
    client: Mapped[str] = mapped_column(String(80), default="")
    workspace: Mapped[str] = mapped_column(String(200), default="")
    # command | read | write | mcp | fetch | browser
    kind: Mapped[str] = mapped_column(String(20))
    # The command, path, tool or URL, with secrets replaced
    target: Mapped[str] = mapped_column(Text, default="")
    path: Mapped[str] = mapped_column(Text, default="")
    tool: Mapped[str] = mapped_column(String(300), default="")
    outside_workspace: Mapped[bool] = mapped_column(Boolean, default=False)
    # allow | deny
    decision: Mapped[str] = mapped_column(String(10), default="allow")
    reasons: Mapped[list[Any]] = mapped_column(default=list)
    # Would the agent have gone ahead without asking the developer? None when
    # the client didn't say (clients before Posterra Code 0.5.0).
    auto: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=None)
    # The guidance level the organisation set for the developer, if any
    level: Mapped[str] = mapped_column(String(20), default="", server_default="")
    # Monitor-mode policies that would have denied it
    monitored: Mapped[list[Any]] = mapped_column(default=list)


class Skill(Base):
    """A skill in the organisation's library (docs/posterra-code-next.md):
    an Agent Skills folder that coding agents such as Posterra Code offer to
    developers. Its versions are reviewed before anyone gets them."""

    __tablename__ = "skills"
    # The skill's name from SKILL.md: lowercase letters, digits and hyphens
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Who added it; builders change only their own skills
    owner: Mapped[str] = mapped_column(String(200), default="")
    # The approved version clients get, or 0 while none is approved
    live_version: Mapped[int] = mapped_column(Integer, default=0)
    retired: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SkillVersion(Base):
    """One version of a skill: its files, the groups that get it, and the review."""

    __tablename__ = "skill_versions"
    __table_args__ = (UniqueConstraint("skill", "version", name="uq_skill_versions_skill_version"),)
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    skill: Mapped[str] = mapped_column(String(64), index=True)
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(100), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    # posterra.yaml as Posterra Code reads it (defaults filled in)
    settings: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Keycloak groups that get it; empty means everyone with a coding-tools key
    groups: Mapped[list[Any]] = mapped_column(default=list)
    # Paths and sizes, and the files themselves (base64 by path), loaded only when needed
    file_list: Mapped[list[Any]] = mapped_column(default=list)
    files: Mapped[dict[str, Any]] = mapped_column(default=dict, deferred=True)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    size: Mapped[int] = mapped_column(Integer, default=0)
    # What the author says changed
    change_note: Mapped[str] = mapped_column(Text, default="")
    # pending | approved | rejected | withdrawn (replaced by a newer version before review)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    submitted_by: Mapped[str] = mapped_column(String(200), default="")
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    reviewed_by: Mapped[str] = mapped_column(String(200), default="")
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str] = mapped_column(Text, default="")


class InventoryAgent(Base):
    """One entry in the agent inventory: anything that acts with AI on the
    company's behalf. Posterra finds Studio agents, apps holding Posterra keys and MCP
    clients itself; Azure AI Foundry and Copilot Studio agents are imported.
    Holds what Posterra can't work out (owner, attestation, kill switch); the
    signals and risk score are recomputed from the call records."""

    __tablename__ = "inventory_agents"
    # studio:<flow id> | key:<key lineage id> | mcp:<username> | <platform>:<external id>
    id: Mapped[str] = mapped_column(String(300), primary_key=True)
    # studio | app | mcp | foundry | copilot-studio | other
    kind: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    workspace: Mapped[str] = mapped_column(String(200), default="")
    # The accountable person (Keycloak username or email) and the email Posterra
    # looks them up by in Workday or Entra ID
    owner: Mapped[str] = mapped_column(String(200), default="", index=True)
    owner_email: Mapped[str] = mapped_column(String(300), default="")
    # active | left | not_found | unknown (never checked)
    owner_status: Mapped[str] = mapped_column(String(20), default="unknown")
    owner_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # active | retired (gone from its source)
    status: Mapped[str] = mapped_column(String(20), default="active")
    # Imported agents: what the export says (models, write access, data classes, environment)
    imported: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Kill switch: keys blocked and Connector Hub actions refused
    killed: Mapped[bool] = mapped_column(Boolean, default=False)
    killed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    killed_by: Mapped[str] = mapped_column(String(200), default="")
    kill_reason: Mapped[str] = mapped_column(Text, default="")
    # Gateway keys (LiteLLM token ids) Posterra blocked for a kill or freeze, to unblock on restore
    blocked_keys: Mapped[list[Any]] = mapped_column(default=list)
    # Frozen because the owner left: same effect as killed until reassigned
    frozen: Mapped[bool] = mapped_column(Boolean, default=False)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Owner re-attestation (every quarter by default)
    attested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attested_by: Mapped[str] = mapped_column(String(200), default="")
    attestation_note: Mapped[str] = mapped_column(Text, default="")
    # Last computed risk (for sorting and alerts): 0-100, low | medium | high
    risk_score: Mapped[int] = mapped_column(Integer, default=0)
    risk_level: Mapped[str] = mapped_column(String(10), default="low")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AgentSource(Base):
    """A platform where agents are built (Copilot Studio, Agentforce, Databricks,
    ServiceNow, ...) that Posterra reads its agent definitions from, for the
    agent inventory."""

    __tablename__ = "agent_sources"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # copilot-studio | salesforce | databricks | servicenow
    platform: Mapped[str] = mapped_column(String(30))
    # Where to read: instance or environment URLs, tenant, client id (no secrets)
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # The credentials as encrypted JSON
    secret_encrypted: Mapped[str] = mapped_column(Text, default="")
    secret_hint: Mapped[str] = mapped_column(String(40), default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # ok | failed | "" (never)
    last_outcome: Mapped[str] = mapped_column(String(20), default="")
    last_message: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ShadowTest(Base):
    """A shadow test: a sample of real calls to one model alias is replayed on
    a cheaper or local candidate in the background and judged side by side,
    to show what switching would save and what it would cost in quality."""

    __tablename__ = "shadow_tests"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    source_alias: Mapped[str] = mapped_column(String(100), index=True)
    candidate_alias: Mapped[str] = mapped_column(String(100))
    judge_alias: Mapped[str] = mapped_column(String(100))
    # Share of eligible calls to shadow (0-1) and when to stop
    sample_rate: Mapped[float] = mapped_column(Float, default=0.1)
    max_samples: Mapped[int] = mapped_column(Integer, default=200)
    # Only calls from these workspaces (empty: all)
    workspaces: Mapped[list[Any]] = mapped_column(default=list)
    # Mean judge score (0-1) the candidate needs before Posterra recommends switching
    quality_bar: Mapped[float] = mapped_column(Float, default=0.9)
    # running | paused | done
    status: Mapped[str] = mapped_column(String(20), default="running")
    message: Mapped[str] = mapped_column(Text, default="")
    # Prompt record id: only calls after it are shadowed
    cursor: Mapped[int] = mapped_column(Integer, default=0)
    samples: Mapped[int] = mapped_column(Integer, default=0)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Route change: the aliases as they were, to undo it
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_by: Mapped[str] = mapped_column(String(200), default="")
    applied_before: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ShadowSample(Base):
    """One real call replayed on the candidate, and the judge's verdict. Holds
    the candidate's answer for review; the original stays in the prompt record."""

    __tablename__ = "shadow_samples"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    test_id: Mapped[str] = mapped_column(String(40), index=True)
    record_id: Mapped[str] = mapped_column(String(32), default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    workspace: Mapped[str] = mapped_column(String(200), default="")
    baseline_cost: Mapped[float] = mapped_column(Float, default=0.0)
    candidate_cost: Mapped[float] = mapped_column(Float, default=0.0)
    baseline_ms: Mapped[int] = mapped_column(Integer, default=0)
    candidate_ms: Mapped[int] = mapped_column(Integer, default=0)
    baseline_tokens: Mapped[int] = mapped_column(Integer, default=0)
    candidate_tokens: Mapped[int] = mapped_column(Integer, default=0)
    candidate_answer: Mapped[str] = mapped_column(Text, default="")
    # 0-1: 1 as good as or better than the current model, 0 clearly worse
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    # better_or_same | acceptable | worse | error
    verdict: Mapped[str] = mapped_column(String(20), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")


class CompliancePack(Base):
    """A compliance evidence pack: one framework's controls, each with the
    runtime evidence Posterra found for a period, frozen at the time it was made
    and signed (compliance/). Holds counts and names, never prompt content."""

    __tablename__ = "compliance_packs"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=new_id)
    # eu-ai-act | iso-42001 | nist-ai-rmf
    framework: Mapped[str] = mapped_column(String(40), index=True)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    # Control counts by status: {met, partial, gap, manual, attested}
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # The pack itself (canonical JSON is what is hashed and signed)
    content: Mapped[dict[str, Any]] = mapped_column(default=dict)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    signature: Mapped[str] = mapped_column(String(64), default="")


_engine: AsyncEngine | None = None
_sessions: async_sessionmaker[AsyncSession] | None = None


def init_engine(url: str) -> AsyncEngine:
    """Connect to the database and set up the session factory."""
    global _engine, _sessions
    _engine = create_async_engine(url, pool_pre_ping=True)
    _sessions = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


async def create_schema() -> None:
    """Create any missing tables and columns. Posterra doesn't use migrations."""
    assert _engine is not None
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)


def _add_missing_columns(conn: Any) -> None:
    """create_all() makes new tables but never new columns on existing ones.
    Add any column the models have and the database lacks (new columns are
    nullable or have a server default, so this is always safe)."""
    from sqlalchemy import inspect, text

    insp = inspect(conn)
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name not in have:
                conn.execute(text(add_column_ddl(table.name, col, conn.dialect)))


def add_column_ddl(table: str, col: Any, dialect: Any) -> str:
    """ALTER TABLE ... ADD COLUMN for a model column, with its server default
    as a SQL literal: a plain string default ("" or "0") is quoted, which
    PostgreSQL and SQLite both accept for text and number columns."""
    ddl = f"ALTER TABLE {table} ADD COLUMN {col.name} {col.type.compile(dialect=dialect)}"
    if col.server_default is not None:
        arg = col.server_default.arg
        if isinstance(arg, str):
            literal = "'" + arg.replace("'", "''") + "'"
        else:
            literal = str(arg.compile(dialect=dialect))
        ddl += f" DEFAULT {literal}"
    return ddl


def sessions() -> async_sessionmaker[AsyncSession]:
    """The session factory. The database must be set up first."""
    assert _sessions is not None, "database not initialised"
    return _sessions


async def get_session() -> AsyncIterator[AsyncSession]:
    """A database session for one request."""
    async with sessions()() as session:
        yield session
