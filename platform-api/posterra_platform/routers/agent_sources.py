"""Agent discovery sources (Agents page): platforms where people build agents
that Posterra reads agent definitions from on a schedule (inventory/discovery.py).

Each read adds or updates the platform's agents in the inventory and retires
the ones that are gone from it. Owners an admin set, attestations and kill
decisions stay as they are.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..crypto import decrypt, encrypt
from ..db import AgentSource, get_session, now, sessions
from ..inventory import discovery, service

log = logging.getLogger("posterra.inventory.discovery")
router = APIRouter(prefix="/api/inventory/sources", tags=["inventory"])
SYNC_EVERY_SECONDS = 6 * 3600
PLATFORM_PATTERN = "^(" + "|".join(re.escape(p) for p in discovery.PLATFORMS) + ")$"
# Settings that aren't secret, per platform
CONFIG_FIELDS = {
    "copilot-studio": ("tenant_id", "client_id", "environments"),
    "salesforce": ("instance_url", "client_id"),
    "databricks": ("host", "client_id"),
    "servicenow": ("instance_url", "username"),
    "bedrock": ("access_key_id", "regions"),
    "vertex": ("project_id", "locations"),
    "foundry": ("tenant_id", "client_id", "projects"),
}
REQUIRED = {
    "copilot-studio": ("tenant_id", "client_id", "environments"),
    "salesforce": ("instance_url",),
    "databricks": ("host",),
    "servicenow": ("instance_url", "username"),
    "bedrock": ("access_key_id", "regions"),
    "vertex": ("project_id",),
    "foundry": ("tenant_id", "client_id", "projects"),
}


class SourceIn(BaseModel):
    """A platform to discover agents on (Copilot Studio, Agentforce, Databricks,
    ServiceNow, Bedrock, Vertex AI or Foundry), with the settings and credentials
    that platform needs.
    """

    platform: str = Field(pattern=PLATFORM_PATTERN)
    name: str = Field(default="", max_length=200)
    tenant_id: str = Field(default="", max_length=200)
    client_id: str = Field(default="", max_length=500)
    instance_url: str = Field(default="", max_length=500)
    host: str = Field(default="", max_length=500)
    username: str = Field(default="", max_length=200)
    environments: list[str] = Field(default_factory=list, max_length=50)
    access_key_id: str = Field(default="", max_length=200)
    regions: list[str] = Field(default_factory=list, max_length=50)
    project_id: str = Field(default="", max_length=200)
    locations: list[str] = Field(default_factory=list, max_length=50)
    projects: list[str] = Field(default_factory=list, max_length=50)
    # Secrets: client_secret (Copilot Studio, Salesforce, Foundry), access_token (Salesforce),
    # token (Databricks PAT or service principal secret), password (ServiceNow),
    # secret_access_key (Bedrock), service_account_json (Vertex AI)
    client_secret: str = Field(default="", max_length=4000)
    access_token: str = Field(default="", max_length=4000)
    token: str = Field(default="", max_length=4000)
    password: str = Field(default="", max_length=500)
    secret_access_key: str = Field(default="", max_length=500)
    service_account_json: str = Field(default="", max_length=20000)


class SourcePatch(BaseModel):
    """Changes to a discovery source. Fields left out stay as they are; secrets left
    out are kept.
    """

    name: str | None = Field(default=None, max_length=200)
    enabled: bool | None = None
    tenant_id: str | None = Field(default=None, max_length=200)
    client_id: str | None = Field(default=None, max_length=500)
    instance_url: str | None = Field(default=None, max_length=500)
    host: str | None = Field(default=None, max_length=500)
    username: str | None = Field(default=None, max_length=200)
    environments: list[str] | None = Field(default=None, max_length=50)
    access_key_id: str | None = Field(default=None, max_length=200)
    regions: list[str] | None = Field(default=None, max_length=50)
    project_id: str | None = Field(default=None, max_length=200)
    locations: list[str] | None = Field(default=None, max_length=50)
    projects: list[str] | None = Field(default=None, max_length=50)
    client_secret: str | None = Field(default=None, max_length=4000)
    access_token: str | None = Field(default=None, max_length=4000)
    token: str | None = Field(default=None, max_length=4000)
    password: str | None = Field(default=None, max_length=500)
    secret_access_key: str | None = Field(default=None, max_length=500)
    service_account_json: str | None = Field(default=None, max_length=20000)


SECRET_FIELDS = ("client_secret", "access_token", "token", "password", "secret_access_key", "service_account_json")


def _hint(secret: str) -> str:
    """A hint of a stored secret: 'key file' for a JSON key, else its last four
    characters.
    """
    if secret.lstrip().startswith("{"):
        return "key file"
    return f"…{secret[-4:]}" if len(secret) > 8 else "set"


def _out(s: AgentSource, agents: int = 0) -> dict[str, Any]:
    """A discovery source for the console: settings, a secret hint (never the secret),
    its last sync and how many agents it found.
    """
    return {
        "id": s.id,
        "name": s.name,
        "platform": s.platform,
        "platform_name": discovery.PLATFORMS.get(s.platform, s.platform),
        "config": s.config or {},
        "secret_hint": s.secret_hint,
        "enabled": s.enabled,
        "agents": agents,
        "last_sync_at": s.last_sync_at.isoformat() if s.last_sync_at else None,
        "last_outcome": s.last_outcome,
        "last_message": s.last_message,
        "created_by": s.created_by,
    }


def _config(platform: str, given: dict[str, Any], old: dict[str, Any] | None = None) -> dict[str, Any]:
    """The platform's settings from the request over the old ones, checked: required
    fields, https:// addresses, AWS regions and Google Cloud locations.
    """
    cfg = dict(old or {})
    for k in CONFIG_FIELDS[platform]:
        v = given.get(k)
        if v is None:
            continue
        cfg[k] = [x.strip().rstrip("/") for x in v if x.strip()] if isinstance(v, list) else str(v).strip().rstrip("/")
    required = REQUIRED[platform]
    missing = [k.replace("_", " ") for k in required if not cfg.get(k)]
    if missing:
        raise HTTPException(400, f"Add the {', '.join(missing)}.")
    for k in ("instance_url", "host"):
        if cfg.get(k) and not str(cfg[k]).startswith("https://"):
            raise HTTPException(400, f"The {k.replace('_', ' ')} must start with https://.")
    for k in ("environments", "projects"):
        for e in cfg.get(k) or []:
            if not e.startswith("https://"):
                raise HTTPException(
                    400, f"{'Environment' if k == 'environments' else 'Project'} URLs must start with https://."
                )
    for r in cfg.get("regions") or []:
        if not re.fullmatch(r"[a-z]{2}(-[a-z]+)+-\d", r):
            raise HTTPException(400, f"{r} isn't an AWS region. Use names like us-east-1.")
    for r in cfg.get("locations") or []:
        if not re.fullmatch(r"[a-z]+(-[a-z]+)*\d*", r):
            raise HTTPException(400, f"{r} isn't a Google Cloud location. Use names like us-central1.")
    return cfg


def _secret(platform: str, given: dict[str, Any], old: dict[str, str] | None = None) -> dict[str, str]:
    """The platform's credentials from the request over the stored ones; 400 naming
    what is missing.
    """
    secret = {**(old or {}), **{k: str(v).strip() for k, v in given.items() if k in SECRET_FIELDS and v}}
    ok = {
        "copilot-studio": bool(secret.get("client_secret")),
        "salesforce": bool(secret.get("client_secret") or secret.get("access_token")),
        "databricks": bool(secret.get("token")),
        "servicenow": bool(secret.get("password")),
        "bedrock": bool(secret.get("secret_access_key")),
        "vertex": bool(secret.get("service_account_json")),
        "foundry": bool(secret.get("client_secret")),
    }[platform]
    if not ok:
        need = {
            "copilot-studio": "the app's client secret",
            "salesforce": "the connected app's client secret, or an access token",
            "databricks": "a personal access token, or the service principal's secret",
            "servicenow": "the integration user's password",
            "bedrock": "the IAM user's secret access key",
            "vertex": "the service account's JSON key",
            "foundry": "the app's client secret",
        }[platform]
        raise HTTPException(400, f"Add {need}.")
    return secret


def _read_secret(settings: Settings, s: AgentSource) -> dict[str, str]:
    """A source's decrypted credentials, or an empty dict."""
    if not s.secret_encrypted:
        return {}
    try:
        v = json.loads(decrypt(settings.encryption_key, s.secret_encrypted))
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def _slug(text: str) -> str:
    """A source id from its name: lower case, hyphens, at most 50 characters."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "source"


async def _counts(session: AsyncSession) -> dict[str, int]:
    """How many active inventory agents each source brought in."""
    from ..db import InventoryAgent

    out: dict[str, int] = {}
    for r in (await session.scalars(select(InventoryAgent).where(InventoryAgent.status == "active"))).all():
        src = (r.imported or {}).get("source")
        if src:
            out[src] = out.get(src, 0) + 1
    return out


async def _get(session: AsyncSession, source_id: str) -> AgentSource:
    """A discovery source by id, or a 404."""
    s = await session.get(AgentSource, source_id)
    if s is None:
        raise HTTPException(404, "That discovery source doesn't exist.")
    return s


@router.get("")
async def list_sources(
    session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Every discovery source and the platforms Posterra can read (admins only)."""
    counts = await _counts(session)
    sources = (await session.scalars(select(AgentSource).order_by(AgentSource.name))).all()
    return {"sources": [_out(s, counts.get(s.id, 0)) for s in sources], "platforms": discovery.PLATFORMS}


@router.post("", status_code=201)
async def create_source(
    body: SourceIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Add a discovery source with its credentials encrypted. Audited."""
    given = body.model_dump()
    cfg = _config(body.platform, given)
    secret = _secret(body.platform, given)
    name = body.name.strip() or discovery.PLATFORMS[body.platform]
    base, sid, n = _slug(name), _slug(name), 1
    while await session.get(AgentSource, sid) is not None:
        n += 1
        sid = f"{base}-{n}"
    s = AgentSource(
        id=sid,
        name=name,
        platform=body.platform,
        config=cfg,
        secret_encrypted=encrypt(settings.encryption_key, json.dumps(secret)),
        secret_hint=_hint(next(iter(secret.values()), "")),
        created_by=who.username,
    )
    session.add(s)
    await session.commit()
    await audit.record(who.username, "inventory.source.create", sid, {"platform": body.platform, "name": name})
    return _out(s)


@router.patch("/{source_id}")
async def update_source(
    source_id: str,
    body: SourcePatch,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Change a discovery source. Audited."""
    s = await _get(session, source_id)
    given = body.model_dump()
    if body.name is not None and body.name.strip():
        s.name = body.name.strip()
    if body.enabled is not None:
        s.enabled = body.enabled
    s.config = _config(s.platform, given, s.config)
    if any(given.get(k) for k in SECRET_FIELDS):
        secret = _secret(s.platform, given, _read_secret(settings, s))
        s.secret_encrypted = encrypt(settings.encryption_key, json.dumps(secret))
        s.secret_hint = _hint(next((given[k] for k in SECRET_FIELDS if given.get(k)), ""))
    await session.commit()
    changed = [k for k, v in given.items() if v is not None and k not in SECRET_FIELDS]
    changed += [k for k in SECRET_FIELDS if given.get(k)]
    await audit.record(who.username, "inventory.source.update", source_id, {"changed": changed})
    return _out(s, (await _counts(session)).get(s.id, 0))


@router.delete("/{source_id}")
async def delete_source(
    source_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Stop reading the platform. Its agents stay in the inventory, marked retired."""
    s = await _get(session, source_id)
    await service.upsert_imported(session, s.platform, [], retire_missing=True, source=s.id)
    await session.delete(s)
    await session.commit()
    await audit.record(who.username, "inventory.source.delete", source_id, {"platform": s.platform})
    return {"ok": True}


async def sync_source(session: AsyncSession, s: AgentSource, settings: Settings) -> tuple[bool, str]:
    """Read a source's agents into the inventory, retiring its agents that are gone,
    and keep the result on the source. Errors are kept, not raised.
    """
    try:
        found = await discovery.discover(s.platform, s.config or {}, _read_secret(settings, s))
        domain = (await service.get_config(session))["owner_domain"]
        rows = [service.imported_row(s.platform, {**a, "source": s.id}, domain) for a in found]
        c = await service.upsert_imported(session, s.platform, rows, retire_missing=True, source=s.id)
        ok = True
        msg = f"Found {len(rows)} agent{'s' if len(rows) != 1 else ''}: {c['added']} new, {c['retired']} gone."
    except discovery.DiscoveryError as exc:
        ok, msg = False, str(exc)
    except Exception as exc:  # noqa: BLE001
        ok, msg = False, f"Unexpected error: {exc.__class__.__name__}"
        log.warning("agent discovery from %s failed: %s", s.id, exc)
    s.last_sync_at, s.last_outcome, s.last_message = now(), "ok" if ok else "failed", msg
    await session.commit()
    return ok, msg


@router.post("/{source_id}/sync")
async def sync(
    source_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Read a source now. Audited; 502 with the reason when it fails."""
    s = await _get(session, source_id)
    ok, msg = await sync_source(session, s, settings)
    await audit.record(who.username, "inventory.source.sync", source_id, {"message": msg}, "ok" if ok else "failed")
    if not ok:
        raise HTTPException(502, msg)
    return _out(s, (await _counts(session)).get(s.id, 0))


async def discovery_loop() -> None:
    """Read every enabled source every 6 hours."""
    while True:
        await asyncio.sleep(120)
        try:
            settings = get_settings()
            async with sessions()() as session:
                for s in (await session.scalars(select(AgentSource).where(AgentSource.enabled.is_(True)))).all():
                    last = s.last_sync_at
                    if last is not None and last.tzinfo is None:
                        last = last.replace(tzinfo=now().tzinfo)
                    if last is not None and (now() - last).total_seconds() < SYNC_EVERY_SECONDS:
                        continue
                    ok, msg = await sync_source(session, s, settings)
                    if not ok:
                        log.warning("agent source %s: %s", s.id, msg)
        except Exception as exc:  # noqa: BLE001
            log.warning("agent discovery loop: %s", exc)
