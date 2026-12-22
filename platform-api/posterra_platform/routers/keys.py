"""Central key management: every gateway key in one place.

Admins issue keys to people, workspaces and services, scope them to aliases,
set dollar budgets, rate limits and expiry, and block, rotate or revoke them.
Agent keys (created on publish) appear in the same list and take the same
actions, except revoke: retiring the agent does that.

Built only on LiteLLM's open source API (key generate/update/delete/list,
teams, spend logs). Two features LiteLLM keeps for its enterprise edition are
done here instead:
  - rotation (/key/regenerate): Posterra issues a replacement with the same
    settings and deletes the old key after an optional grace period;
  - audit log: every action is written to the Posterra audit log.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets as pysecrets
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..adapters.keycloak import IdentityError
from ..adapters.kube import slug
from ..adapters.litellm import GatewayError, LiteLLM, tokens_to_budget
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..crypto import encrypt
from ..db import Agent, Alias, ApiKey, AuditEvent, Setting, TeamPolicy, get_session, new_id, now, sessions
from ..deps import adapters
from ..gateway import DEFAULT_LOCAL_PRICE_PER_MTOK, LOCAL_PRICE, local_price, reconcile
from ..governance.keys import policy as key_policy

log = logging.getLogger("posterra.keys")
router = APIRouter(prefix="/api/keys", tags=["keys"])

AGENT = "agent-"
DURATION = r"^\d+[smhd]$"
BUDGETS_MIGRATED = "keys.budgets_in_usd"


class KeyIn(BaseModel):
    """A new gateway key for a person, workspace or service: the aliases it may use,
    its budget and period, rate limits and expiry.
    """

    owner_type: str = Field(pattern="^(user|workspace|service)$")
    owner: str = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=80)
    description: str = Field(default="", max_length=500)
    # Workspace (LiteLLM team) the key's spend counts against. Workspace keys use their own.
    workspace: str = Field(default="", max_length=200)
    models: list[str] = Field(min_length=1)
    budget_usd: float = Field(default=0, ge=0)
    budget_duration: str = Field(default="30d", pattern=DURATION)
    tpm_limit: int = Field(default=0, ge=0)
    rpm_limit: int = Field(default=0, ge=0)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class KeyPatch(BaseModel):
    """Changes to a key. Fields left out stay as they are; the key itself doesn't
    change, so callers don't need a new one.
    """

    description: str | None = Field(default=None, max_length=500)
    models: list[str] | None = None
    budget_usd: float | None = Field(default=None, ge=0)
    budget_duration: str | None = Field(default=None, pattern=DURATION)
    tpm_limit: int | None = Field(default=None, ge=0)
    rpm_limit: int | None = Field(default=None, ge=0)
    blocked: bool | None = None
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class RotateIn(BaseModel):
    # Keep the old key working this long, so callers can switch over.
    """How long the old key keeps working after a rotation (up to 7 days)."""

    grace_minutes: int = Field(default=0, ge=0, le=10080)


class TeamIn(BaseModel):
    """A workspace's limits at the gateway: aliases, budget and period, and rate
    limits.
    """

    models: list[str] = Field(default_factory=list)
    budget_usd: float = Field(default=0, ge=0)
    budget_duration: str = Field(default="30d", pattern=DURATION)
    tpm_limit: int = Field(default=0, ge=0)
    rpm_limit: int = Field(default=0, ge=0)


class PricingIn(BaseModel):
    """The price per million tokens that local model calls count at."""

    local_price_per_mtok: float = Field(ge=0, le=1000)


def team_id(workspace: str) -> str:
    """The gateway team id for a workspace."""
    return f"ws-{slug(workspace, 50)}"


def _hint(key: str) -> str:
    """The first three and last four characters of a key, for recognising it without
    showing it.
    """
    return f"{key[:3]}…{key[-4:]}" if len(key) > 10 else ""


def _aware(dt: datetime | None) -> datetime | None:
    # SQLite hands back naive datetimes; PostgreSQL aware ones.
    """A datetime with UTC attached when the database returned it without a time zone."""
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


async def _check_models(session: AsyncSession, models: list[str]) -> list[str]:
    """The aliases sorted and deduplicated, or a 400 naming any that don't exist. Keys
    are scoped to aliases, never to provider models.
    """
    aliases = {a.name for a in (await session.scalars(select(Alias))).all()}
    models = sorted(set(models))
    unknown = [m for m in models if m not in aliases]
    if unknown:
        raise HTTPException(400, f"Unknown alias: {', '.join(unknown)}. Keys are scoped to gateway aliases.")
    return models


def _status(k: ApiKey, info: dict[str, Any]) -> str:
    """A key's state: active, blocked, frozen (past its expiry), retiring (rotated, in
    its grace period) or revoked.
    """
    if k.status in {"revoked", "retiring"}:
        return k.status
    exp = _aware(k.expires_at)
    # Past its expiry: the gateway refuses it, but it stays on record, frozen,
    # until an admin extends it (the same key works again) or revokes it.
    if exp and exp < now():
        return "frozen"
    if k.status == "blocked" or info.get("blocked"):
        return "blocked"
    return "active"


def access_reasons(k: ApiKey, info: dict[str, Any]) -> list[str]:
    """Why a key can't be used now (revoked, expired, blocked, budget used up), or an
    empty list.
    """
    reasons = []
    if k.status in {"revoked", "retiring"}:
        reasons.append(k.status)
    expiry = _aware(k.expires_at)
    if expiry and expiry <= now():
        reasons.append("expired")
    if k.status == "blocked" or info.get("blocked"):
        reasons.append("blocked")
    if k.budget_usd and info.get("spend") is not None and float(info["spend"]) >= k.budget_usd:
        reasons.append("key_budget_exhausted")
    return reasons


def _view_key(k: ApiKey, info: dict[str, Any]) -> dict[str, Any]:
    """A person, workspace or service key for the Keys table, with its spend from the
    gateway.
    """
    return {
        "id": k.id,
        "kind": k.owner_type,
        "lineage_id": k.lineage_id or k.id,
        "owner": k.owner,
        "name": k.name,
        "description": k.description,
        "workspace": k.workspace,
        "key_alias": _alias(k),
        "key_hint": k.key_hint,
        "models": k.models or [],
        "budget_usd": k.budget_usd,
        "budget_duration": k.budget_duration,
        "spend_usd": round(float(info["spend"]), 4) if info.get("spend") is not None else None,
        "budget_resets_at": info.get("budget_reset_at"),
        "tpm_limit": k.tpm_limit,
        "rpm_limit": k.rpm_limit,
        "expires_at": k.expires_at,
        "status": _status(k, info),
        "access_reasons": access_reasons(k, info),
        "revoke_at": k.revoke_at,
        "replaced_by": k.replaced_by,
        "rotated_from": k.rotated_from,
        "created_by": k.created_by,
        "created_at": k.created_at,
        "can_revoke": True,
    }


def _view_agent(a: Agent, info: dict[str, Any]) -> dict[str, Any]:
    """An agent's key for the Keys table, so agent keys show in the same list."""
    status = "active" if a.status == "published" else "revoked"
    if status == "active" and info.get("blocked"):
        status = "blocked"
    return {
        "id": f"{AGENT}{a.flow_id}",
        "kind": "agent",
        "owner": a.owner,
        "name": a.name,
        "description": "Created when the agent was published",
        "workspace": a.workspace,
        "key_alias": a.key_alias,
        "key_hint": "",
        "models": a.models or [],
        "budget_usd": a.budget_usd,
        "budget_duration": a.budget_duration,
        "spend_usd": round(float(info["spend"]), 4) if info.get("spend") is not None else None,
        "budget_resets_at": info.get("budget_reset_at"),
        "tpm_limit": a.tpm_limit,
        "rpm_limit": a.rpm_limit,
        "expires_at": None,
        "status": status,
        "revoke_at": None,
        "replaced_by": "",
        "rotated_from": "",
        "created_by": a.owner,
        "created_at": a.published_at,
        "last_rotated_at": a.last_rotated_at,
        "flow_id": a.flow_id,
        "can_revoke": False,
    }


def _alias(k: ApiKey) -> str:
    """The key_alias Posterra gives a key at the gateway: owner type, owner, name and
    id.
    """
    return f"{k.owner_type}-{slug(k.owner, 30)}-{slug(k.name or 'key', 30)}-{k.id[:6]}"


def _generate_body(k: ApiKey) -> dict[str, Any]:
    """The gateway's /key/generate body for a key: alias, aliases it may use, budget,
    limits, expiry, workspace team and metadata naming its owner.
    """
    body: dict[str, Any] = {
        "key_alias": _alias(k),
        "models": k.models,
        "max_budget": k.budget_usd or None,
        "budget_duration": k.budget_duration if k.budget_usd else None,
        "tpm_limit": k.tpm_limit or None,
        "rpm_limit": k.rpm_limit or None,
        "metadata": {
            "posterra_owner_type": k.owner_type,
            "posterra_owner": k.owner,
            "posterra_workspace": k.workspace,
            "posterra_key_id": k.lineage_id or k.id,
            "posterra_key_name": k.name,
            "created_by": k.created_by,
        },
    }
    if k.owner_type == "user":
        body["user_id"] = k.owner
    if k.workspace:
        body["team_id"] = team_id(k.workspace)
    exp = _aware(k.expires_at)
    if exp:
        seconds = max(60, int((exp - now()).total_seconds()))
        body["duration"] = f"{seconds}s"
    return {k_: v for k_, v in body.items() if v is not None}


async def _issue(gw: LiteLLM, k: ApiKey) -> str:
    """Create the LiteLLM key for a record; returns the key (shown once)."""
    if k.workspace:
        await gw.ensure_team(team_id(k.workspace), k.workspace)
    created = await gw.generate_key(_generate_body(k))
    key = created["key"]
    k.key_token = created.get("token_id") or created.get("token") or ""
    if not k.key_token:
        k.key_token = (await gw.key_info(key)).get("token", "")
    k.key_hint = _hint(key)
    return key


async def _spend_index(gw: LiteLLM) -> tuple[dict[str, dict[str, Any]], str]:
    """Every gateway key by token hash, with an error message instead when the gateway
    doesn't answer within 15 seconds.
    """
    try:
        async with asyncio.timeout(15):
            rows = await gw.list_keys(max_pages=None)
    except TimeoutError:
        return {}, "The gateway spend lookup timed out."
    except GatewayError as exc:
        return {}, str(exc)
    return {str(r.get("token")): r for r in rows if r.get("token")}, ""


def _load_agent_id(key_id: str) -> str | None:
    """The agent id from an agent key's id, or None for other keys."""
    return key_id[len(AGENT) :] if key_id.startswith(AGENT) else None


# ------------------------------------------------------------------ list
@router.get("")
async def list_keys(
    include_revoked: bool = False,
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Every key, agent keys included, with spend and state (admins only). Revoked keys
    only when asked.
    """
    gw = adapters().gateway
    index, error = await _spend_index(gw)
    keys_query = select(ApiKey).where((ApiKey.owner_type != "agent") | (ApiKey.status == "retiring"))
    agents_query = select(Agent)
    if not include_revoked:
        keys_query = keys_query.where(ApiKey.status != "revoked")
        agents_query = agents_query.where(Agent.status == "published")
    keys = (await session.scalars(keys_query.order_by(ApiKey.created_at.desc()))).all()
    agents = (await session.scalars(agents_query.order_by(Agent.published_at.desc()))).all()
    out = []
    for k in keys:
        if k.owner_type == "agent":  # an agent's old key in its rotation grace period
            if k.status == "retiring":
                v = _view_key(k, index.get(k.key_token, {}))
                v.update(kind="agent", key_alias=k.name, can_revoke=False)
                out.append(v)
            continue
        out.append(_view_key(k, index.get(k.key_token, {})))
    for a in agents:
        out.append(_view_agent(a, index.get(a.key_token, {})))
    return {"keys": out, "gateway_error": error, "checked_at": now()}


# ------------------------------------------------------------------ issue
@router.post("")
async def issue_key(
    body: KeyIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Issue a key at the gateway and return it once. The key policy decides whether it
    must expire and for how long; a user key needs a Posterra user. Audited,
    failures too.
    """
    models = await _check_models(session, body.models)
    rules = await key_policy(session)
    if rules["require_expiry"]:
        if not body.expires_in_days:
            raise HTTPException(400, "The key policy needs every key to expire. Set an expiry.")
        if body.expires_in_days > rules["max_expiry_days"]:
            raise HTTPException(400, f"The key policy allows keys of at most {rules['max_expiry_days']} days.")
    owner = body.owner.strip().lower() if body.owner_type == "user" else body.owner.strip()
    if body.owner_type == "user":
        try:
            users = await adapters().identity.users(owner)
        except IdentityError:
            users = None  # Keycloak unreachable: don't block issuing
        if users is not None and not any(u.get("username") == owner for u in users):
            raise HTTPException(404, f"There is no Posterra user called {owner}.")
    workspace = owner if body.owner_type == "workspace" else body.workspace.strip()
    k = ApiKey(
        id=new_id(),
        name=body.name.strip() or ("default" if body.owner_type != "service" else owner),
        description=body.description,
        owner_type=body.owner_type,
        owner=owner,
        workspace=workspace,
        models=models,
        budget_usd=body.budget_usd,
        budget_duration=body.budget_duration,
        tpm_limit=body.tpm_limit,
        rpm_limit=body.rpm_limit,
        expires_at=now() + timedelta(days=body.expires_in_days) if body.expires_in_days else None,
        created_by=who.username,
    )
    k.lineage_id = k.id
    try:
        key = await _issue(adapters().gateway, k)
    except GatewayError as exc:
        await audit.record(who.username, "keys.issue", k.name, _detail(k), "failed")
        raise HTTPException(502, f"The gateway did not create the key: {exc}") from exc
    session.add(k)
    await session.commit()
    await audit.record(who.username, "keys.issue", f"{k.owner_type}:{k.owner}", _detail(k))
    return {**_view_key(k, {}), "key": key}


def _detail(k: ApiKey, **extra: Any) -> dict[str, Any]:
    """A key's details for the audit log, without the key."""
    return {
        "key_id": k.lineage_id or k.id,
        "name": k.name,
        "owner_type": k.owner_type,
        "owner": k.owner,
        "workspace": k.workspace,
        "models": k.models,
        "budget_usd": k.budget_usd,
        "budget_duration": k.budget_duration,
        "tpm_limit": k.tpm_limit,
        "rpm_limit": k.rpm_limit,
        "expires_at": k.expires_at.isoformat() if k.expires_at else None,
        **extra,
    }


# ------------------------------------------------------------------ change
@router.patch("/{key_id}")
async def update_key(
    key_id: str,
    body: KeyPatch,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Change a key's aliases, budget, limits, block or expiry in place at the gateway.
    Agent keys can't be given an expiry. Audited, failures too.
    """
    if body.models is not None:
        if not body.models:
            raise HTTPException(400, "A key needs at least one alias. Block it instead to stop it working.")
        body.models = await _check_models(session, body.models)
    changes = body.model_dump(exclude_none=True)
    flow_id = _load_agent_id(key_id)
    target: Agent | ApiKey | None
    if flow_id:
        target = await session.get(Agent, flow_id)
        if target is None or not target.key_token or target.status != "published":
            raise HTTPException(404, "This agent has no active gateway key.")
        if body.expires_in_days is not None:
            raise HTTPException(400, "Agent keys don't expire. Retire the agent to end its key.")
        label = f"agent:{target.name}"
    else:
        target = await session.get(ApiKey, key_id)
        if target is None or target.status in {"revoked", "retiring"} or target.owner_type == "agent":
            raise HTTPException(404, "No such active key.")
        label = f"{target.owner_type}:{target.owner}"
    update: dict[str, Any] = {"key": target.key_token}
    if body.models is not None:
        target.models = body.models
        update["models"] = body.models
    if body.budget_usd is not None:
        target.budget_usd = body.budget_usd
        update["max_budget"] = body.budget_usd or None
    if body.budget_duration is not None:
        target.budget_duration = body.budget_duration
        update["budget_duration"] = body.budget_duration
    if body.tpm_limit is not None:
        target.tpm_limit = body.tpm_limit
        update["tpm_limit"] = body.tpm_limit or None
    if body.rpm_limit is not None:
        target.rpm_limit = body.rpm_limit
        update["rpm_limit"] = body.rpm_limit or None
    if body.blocked is not None:
        update["blocked"] = body.blocked
        if isinstance(target, ApiKey):
            target.status = "blocked" if body.blocked else "active"
    if isinstance(target, ApiKey):
        if body.description is not None:
            target.description = body.description
        if body.expires_in_days is not None:
            rules = await key_policy(session)
            if rules["require_expiry"] and body.expires_in_days > rules["max_expiry_days"]:
                raise HTTPException(400, f"The key policy allows keys of at most {rules['max_expiry_days']} days.")
            target.expires_at = now() + timedelta(days=body.expires_in_days)
            update["duration"] = f"{body.expires_in_days}d"
    try:
        if len(update) > 1:
            await adapters().gateway.update_key(update)
    except GatewayError as exc:
        await session.rollback()
        await audit.record(who.username, "keys.update", label, {"key_id": key_id, **changes}, "failed")
        raise HTTPException(502, str(exc)) from exc
    await session.commit()
    action = (
        "keys.block"
        if body.blocked
        else "keys.unblock"
        if body.blocked is False and len(changes) == 1
        else "keys.update"
    )
    await audit.record(who.username, action, label, {"key_id": _lineage(target), **changes})
    return {"updated": key_id}


def _lineage(t: Agent | ApiKey) -> str:
    """The id that stays the same across a key's rotations."""
    return f"{AGENT}{t.flow_id}" if isinstance(t, Agent) else (t.lineage_id or t.id)


@router.post("/{key_id}/rotate")
async def rotate_key(
    key_id: str,
    body: RotateIn | None = None,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Replace a key with a new one that has the same scope and limits."""
    body = body or RotateIn()
    gw = adapters().gateway
    revoke_at = now() + timedelta(minutes=body.grace_minutes) if body.grace_minutes else None
    flow_id = _load_agent_id(key_id)
    if flow_id:
        agent = await session.get(Agent, flow_id)
        if agent is None or agent.status != "published" or not agent.key_token:
            raise HTTPException(404, "This agent has no active gateway key.")
        old_token, old_alias = agent.key_token, agent.key_alias
        base = old_alias.split("-r", 1)[0] if "-r" in old_alias.rsplit("-", 1)[-1] else old_alias
        new_alias = f"{base}-r{pysecrets.token_hex(2)}"
        try:
            info = await gw.key_info(old_token)
            created = await gw.generate_key(
                {
                    "key_alias": new_alias,
                    "models": agent.models,
                    "team_id": info.get("team_id") or team_id(agent.workspace),
                    "max_budget": agent.budget_usd or None,
                    "budget_duration": agent.budget_duration if agent.budget_usd else None,
                    "tpm_limit": agent.tpm_limit or None,
                    "rpm_limit": agent.rpm_limit or None,
                    "metadata": {**(info.get("metadata") or {}), "posterra_key_id": f"{AGENT}{flow_id}"},
                }
            )
        except GatewayError as exc:
            await audit.record(who.username, "keys.rotate", f"agent:{agent.name}", {"key_id": key_id}, "failed")
            raise HTTPException(502, f"The gateway did not create the new key: {exc}") from exc
        agent.key_token = created.get("token_id") or created.get("token") or ""
        if not agent.key_token:
            agent.key_token = (await gw.key_info(created["key"])).get("token", "")
        agent.key_encrypted = encrypt(settings.encryption_key, created["key"])
        agent.key_alias, agent.last_rotated_at = new_alias, now()
        old = ApiKey(
            id=new_id(),
            name=old_alias,
            owner_type="agent",
            owner=flow_id,
            workspace=agent.workspace,
            key_token=old_token,
            models=agent.models,
            status="retiring",
            revoke_at=revoke_at or now(),
            lineage_id=f"{AGENT}{flow_id}",
            created_by=who.username,
        )
        session.add(old)
        await session.commit()
        if not revoke_at:
            await _finish_retiring(session, gw, old)
        await audit.record(
            who.username,
            "keys.rotate",
            f"agent:{agent.name}",
            {"key_id": key_id, "grace_minutes": body.grace_minutes, "new_alias": new_alias},
        )
        # The agent fetches its key at run time, so nothing needs to change in Studio.
        return {"id": key_id, "key": "", "message": f"{agent.name} now uses a new key. Nothing to update in Studio."}

    k = await session.get(ApiKey, key_id)
    if k is None or k.status not in {"active", "blocked"} or k.owner_type == "agent":
        raise HTTPException(404, "No such active key.")
    span = (_aware(k.expires_at) - _aware(k.created_at)) if k.expires_at and k.created_at else None  # type: ignore[operator]
    new = ApiKey(
        id=new_id(),
        name=k.name,
        description=k.description,
        owner_type=k.owner_type,
        owner=k.owner,
        workspace=k.workspace,
        models=list(k.models or []),
        budget_usd=k.budget_usd,
        budget_duration=k.budget_duration,
        tpm_limit=k.tpm_limit,
        rpm_limit=k.rpm_limit,
        expires_at=now() + span if span else None,
        status=k.status,
        rotated_from=k.id,
        lineage_id=k.lineage_id or k.id,
        created_by=who.username,
    )
    try:
        key = await _issue(gw, new)
        if new.status == "blocked":
            await gw.update_key({"key": new.key_token, "blocked": True})
    except GatewayError as exc:
        await audit.record(who.username, "keys.rotate", f"{k.owner_type}:{k.owner}", _detail(k), "failed")
        raise HTTPException(502, f"The gateway did not create the new key: {exc}") from exc
    session.add(new)
    k.status, k.replaced_by, k.revoke_at = "retiring", new.id, revoke_at or now()
    await session.commit()
    if not revoke_at:
        await _finish_retiring(session, gw, k)
    await audit.record(
        who.username,
        "keys.rotate",
        f"{k.owner_type}:{k.owner}",
        _detail(new, replaced=k.id, grace_minutes=body.grace_minutes),
    )
    return {**_view_key(new, {}), "key": key}


@router.post("/{key_id}/revoke")
async def revoke_key(
    key_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Revoke a key at the gateway at once. Agent keys end when the agent is retired,
    so they can only be blocked. Audited.
    """
    if _load_agent_id(key_id):
        raise HTTPException(400, "Agent keys end when the agent is retired. To stop it now, block the key.")
    k = await session.get(ApiKey, key_id)
    if k is None or k.status == "revoked":
        raise HTTPException(404, "No such key.")
    try:
        if k.key_token:
            await adapters().gateway.delete_keys([k.key_token])
    except GatewayError as exc:
        await audit.record(who.username, "keys.revoke", f"{k.owner_type}:{k.owner}", _detail(k), "failed")
        raise HTTPException(502, str(exc)) from exc
    k.status, k.revoked_at = "revoked", now()
    await session.commit()
    await audit.record(who.username, "keys.revoke", f"{k.owner_type}:{k.owner}", _detail(k))
    return {"revoked": key_id}


@router.get("/{key_id}/activity")
async def key_activity(
    key_id: str, session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Recent calls with the key, and every admin action on it (all rotations)."""
    flow_id = _load_agent_id(key_id)
    if flow_id:
        agent = await session.get(Agent, flow_id)
        if agent is None:
            raise HTTPException(404, "No such key.")
        token, lineage = agent.key_token, key_id
    else:
        k = await session.get(ApiKey, key_id)
        if k is None:
            raise HTTPException(404, "No such key.")
        token, lineage = k.key_token, k.lineage_id or k.id
    calls: list[dict[str, Any]] = []
    error = ""
    if token:
        try:
            rows = await adapters().gateway.spend_logs(token, limit=50)
            calls = [
                {
                    "at": r.get("startTime"),
                    "alias": r.get("model_group") or r.get("model"),
                    "model": r.get("model"),
                    "tokens": r.get("total_tokens"),
                    "spend_usd": r.get("spend"),
                    "status": (r.get("metadata") or {}).get("status") or r.get("status"),
                }
                for r in rows
            ]
        except GatewayError as exc:
            error = str(exc)
    events = (
        await session.scalars(
            select(AuditEvent).where(AuditEvent.action.like("keys.%")).order_by(AuditEvent.id.desc()).limit(1000)
        )
    ).all()
    history = [
        {"at": e.at, "actor": e.actor, "action": e.action, "outcome": e.outcome, "detail": e.detail}
        for e in events
        if (e.detail or {}).get("key_id") == lineage
    ][:100]
    return {"calls": calls, "history": history, "error": error}


# ------------------------------------------------------------------ teams
@router.get("/teams")
async def list_teams(
    session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> list[dict[str, Any]]:
    """Every workspace with its gateway limits and spend."""
    names: set[str] = set()
    try:
        names |= {w["name"] for w in await adapters().identity.workspaces()}
    except IdentityError:
        pass
    policies = {p.workspace: p for p in (await session.scalars(select(TeamPolicy))).all()}
    names |= set(policies)
    names |= {a.workspace for a in (await session.scalars(select(Agent))).all() if a.workspace}
    names |= {k.workspace for k in (await session.scalars(select(ApiKey))).all() if k.workspace}
    gw = adapters().gateway

    async def one(ws: str) -> dict[str, Any]:
        """One workspace's limits and spend."""
        p = policies.get(ws)
        info: dict[str, Any] = {}
        with contextlib.suppress(GatewayError):
            info = await gw.team_info(team_id(ws))
        return {
            "workspace": ws,
            "team_id": team_id(ws),
            "models": p.models if p else [],
            "budget_usd": p.budget_usd if p else 0,
            "budget_duration": p.budget_duration if p else "30d",
            "tpm_limit": p.tpm_limit if p else 0,
            "rpm_limit": p.rpm_limit if p else 0,
            "spend_usd": round(float(info["spend"]), 4) if info.get("spend") is not None else None,
            "budget_resets_at": info.get("budget_reset_at"),
            "updated_by": p.updated_by if p else "",
        }

    return list(await asyncio.gather(*(one(ws) for ws in sorted(names))))


@router.put("/teams/{workspace}")
async def set_team(
    workspace: str,
    body: TeamIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Set a workspace's limits at the gateway, creating its team if needed. Audited."""
    models = await _check_models(session, body.models) if body.models else []
    tid = team_id(workspace)
    gw = adapters().gateway
    try:
        await gw.ensure_team(tid, workspace)
        await gw.update_team(
            {
                "team_id": tid,
                # An empty list means every alias (LiteLLM's default for teams).
                "models": models,
                "max_budget": body.budget_usd or None,
                "budget_duration": body.budget_duration if body.budget_usd else None,
                "tpm_limit": body.tpm_limit or None,
                "rpm_limit": body.rpm_limit or None,
            }
        )
    except GatewayError as exc:
        await audit.record(who.username, "keys.team.update", workspace, body.model_dump(), "failed")
        raise HTTPException(502, str(exc)) from exc
    p = await session.get(TeamPolicy, workspace) or TeamPolicy(workspace=workspace, team_id=tid)
    p.models, p.budget_usd, p.budget_duration = models, body.budget_usd, body.budget_duration
    p.tpm_limit, p.rpm_limit, p.updated_by = body.tpm_limit, body.rpm_limit, who.username
    session.add(p)
    await session.commit()
    await audit.record(who.username, "keys.team.update", workspace, body.model_dump())
    return {"workspace": workspace, "team_id": tid}


# ------------------------------------------------------------------ pricing
@router.get("/pricing")
async def get_pricing(session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)) -> dict:
    """The price local model calls count at, and the default."""
    return {"local_price_per_mtok": await local_price(session), "default": DEFAULT_LOCAL_PRICE_PER_MTOK}


@router.put("/pricing")
async def set_pricing(
    body: PricingIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """The price local models count at against dollar budgets."""
    before = await local_price(session)
    row = await session.get(Setting, LOCAL_PRICE) or Setting(key=LOCAL_PRICE)
    row.number, row.flag = body.local_price_per_mtok, True
    session.add(row)
    await session.commit()
    try:
        applied = await reconcile(session, adapters().gateway)
    except GatewayError as exc:
        raise HTTPException(502, f"Saved, but the gateway did not take the change yet: {exc}") from exc
    await audit.record(
        who.username, "keys.pricing.update", "local models", {"before": before, "after": body.local_price_per_mtok}
    )
    return {"local_price_per_mtok": body.local_price_per_mtok, "applied": applied}


# ------------------------------------------------------------------ background
async def _finish_retiring(session: AsyncSession, gw: LiteLLM, k: ApiKey) -> None:
    """Delete a rotated key at the gateway and mark it revoked. When the gateway
    doesn't answer it stays retiring and the next sweep tries again.
    """
    try:
        if k.key_token:
            await gw.delete_keys([k.key_token])
    except GatewayError as exc:
        log.warning("could not delete rotated key %s yet: %s", k.id, exc)
        return
    k.status, k.revoked_at = "revoked", now()
    await session.commit()


async def sweep(gw: LiteLLM) -> int:
    """Delete rotated keys whose grace period is over. Returns how many."""
    done = 0
    async with sessions()() as s:
        rows = (await s.scalars(select(ApiKey).where(ApiKey.status == "retiring"))).all()
        for k in rows:
            if _aware(k.revoke_at) and _aware(k.revoke_at) <= now():  # type: ignore[operator]
                await _finish_retiring(s, gw, k)
                done += k.status == "revoked"
    return done


async def sweep_loop() -> None:
    """Background task: every minute, delete rotated keys whose grace period is over."""
    while True:
        await asyncio.sleep(60)
        try:
            n = await sweep(adapters().gateway)
            if n:
                log.info("revoked %s rotated key(s) after their grace period", n)
        except Exception as exc:  # noqa: BLE001
            log.warning("key sweep failed: %s", exc)


async def migrate_budgets(session: AsyncSession) -> int:
    """Once: agent token budgets (at the old $1 per million) become dollars.
    The gateway already holds the same number, so nothing changes there."""
    done = await session.get(Setting, BUDGETS_MIGRATED)
    if done and done.flag:
        return 0
    n = 0
    for a in (await session.scalars(select(Agent))).all():
        if a.token_budget and not a.budget_usd:
            a.budget_usd = tokens_to_budget(a.token_budget) or 0.0
            n += 1
    session.add(Setting(key=BUDGETS_MIGRATED, flag=True))
    await session.commit()
    return n
