"""Agent inventory: every agent in one list, with a risk score, an owner who
re-attests each quarter, a kill switch, and leaver detection.

Admins see and act on everything. Owners see the agents they own (GET
/api/inventory/mine) and re-attest them.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..auth import Principal, current_principal, require_admin
from ..config import Settings, get_settings
from ..db import Agent, ApiKey, Connection, InventoryAgent, get_session, now
from ..inventory import lifecycle, service

router = APIRouter(prefix="/api/inventory", tags=["inventory"])
MAX_IMPORT = 2000


def _is_admin(who: Principal, settings: Settings) -> bool:
    """True for a platform admin."""
    return who.has(settings.admin_role)


def _owns(who: Principal, r: InventoryAgent) -> bool:
    """True when this person is the agent's owner, by username or email."""
    mine = {who.username.lower(), (who.email or "").lower()} - {""}
    return r.owner.lower() in mine or (r.owner_email or "").lower() in mine


async def _get(session: AsyncSession, agent_id: str) -> InventoryAgent:
    """An inventory entry by id, or a 404."""
    r = await session.get(InventoryAgent, agent_id)
    if r is None:
        raise HTTPException(404, "That agent isn't in the inventory.")
    return r


# ------------------------------------------------------------------ read
@router.get("")
async def overview(
    session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """The agent inventory: every agent Posterra knows (Studio, keys, coding agents and
    imported platforms) with risk, owner and attestation, plus the settings and the
    HR connections to choose from (admins only).
    """
    agents = await service.listing(session)
    cfg = await service.get_config(session)
    live = [a for a in agents if a["status"] == "active"]
    hr = (await session.scalars(select(Connection).where(Connection.type.in_(("workday", "microsoft-graph"))))).all()
    return {
        "agents": agents,
        "summary": {
            "total": len(live),
            "by_kind": dict(Counter(a["kind"] for a in live)),
            "high_risk": sum(a["risk_level"] == "high" for a in live),
            "no_owner": sum(not a["owner"] for a in live),
            "owner_left": sum(a["owner_status"] == "left" for a in live),
            "attestation_overdue": sum(a["attestation_overdue"] for a in live),
            "switched_off": sum(a["killed"] or a["frozen"] for a in live),
        },
        "settings": cfg,
        "hr_sources": [{"id": c.id, "name": c.name, "type": c.type} for c in hr],
    }


@router.get("/mine")
async def mine(
    session: AsyncSession = Depends(get_session), who: Principal = Depends(current_principal)
) -> list[dict[str, Any]]:
    """The agents you own, to re-attest."""
    await service.sync(session)
    rows = (await session.scalars(select(InventoryAgent).where(InventoryAgent.status == "active"))).all()
    return [await service.one(session, r) for r in rows if _owns(who, r)]


@router.get("/{agent_id}")
async def get_agent(
    agent_id: str,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(current_principal),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """One inventory entry, for its owner or a platform admin."""
    r = await _get(session, agent_id)
    if not (_is_admin(who, settings) or _owns(who, r)):
        raise HTTPException(403, "Only its owner or a platform admin can see this agent.")
    return await service.one(session, r)


@router.get("/{agent_id}/workflow")
async def get_workflow(
    agent_id: str,
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """The saved Studio workflow of a published Studio agent, for review (admins only)."""
    entry = await _get(session, agent_id)
    if entry.kind != "studio" or not entry.id.startswith("studio:"):
        raise HTTPException(404, "A saved workflow is unavailable for this agent.")
    agent = await session.get(Agent, entry.id.removeprefix("studio:"))
    if agent is None or agent.status != "published":
        raise HTTPException(404, "The Studio agent is not published.")
    if agent.workflow is None:
        raise HTTPException(404, "Ask the agent owner to publish it again to make its workflow available.")
    return agent.workflow


# ------------------------------------------------------------------ settings
class SettingsIn(BaseModel):
    """Inventory settings: the HR connections that say who still works here, the email
    domain owners have, and how often owners confirm their agents.
    """

    hr_connections: list[str] = Field(default_factory=list, max_length=5)
    owner_domain: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9.-]*$")
    attest_days: int = Field(default=90, ge=7, le=366)


@router.put("/settings")
async def put_settings(
    body: SettingsIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Save the inventory settings. HR sources must be Workday or Entra ID connections.
    Audited.
    """
    for cid in body.hr_connections:
        c = await session.get(Connection, cid)
        if c is None or c.type not in ("workday", "microsoft-graph"):
            raise HTTPException(400, "Pick Workday or Microsoft Entra ID connections as HR sources.")
    before = await service.get_config(session)
    cfg = body.model_dump()
    await service.set_config(session, cfg)
    if cfg["owner_domain"] != before["owner_domain"]:
        for r in (await session.scalars(select(InventoryAgent))).all():
            if "@" not in r.owner and r.owner:
                r.owner_email = service.owner_email(r.owner, cfg["owner_domain"])
        await session.commit()
    await audit.record(who.username, "inventory.settings", "inventory", cfg)
    return cfg


@router.post("/check-leavers")
async def check_leavers(
    session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Check now for agents whose owners have left, and freeze those agents."""
    return await lifecycle.check_leavers(session, who.username)


# ------------------------------------------------------------------ import
class ImportIn(BaseModel):
    """Agents from another platform (Copilot Studio, Agentforce, Bedrock and others) as
    a list or a CSV export. With replace, that platform's imported agents missing
    from this import are retired.
    """

    platform: str = Field(pattern="^(" + "|".join(service.IMPORTED) + ")$")
    agents: list[dict[str, Any]] = Field(default_factory=list, max_length=MAX_IMPORT)
    # Or a CSV export with a header row (id, name, owner, environment, model, ...)
    csv: str = Field(default="", max_length=5_000_000)
    # Retire this platform's imported agents that aren't in this import
    replace: bool = False


@router.post("/import")
async def import_agents(
    body: ImportIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Import or update agents from another platform into the inventory. Audited."""
    items = list(body.agents)
    if body.csv.strip():
        items += list(csv.DictReader(io.StringIO(body.csv.strip())))
    if not items:
        raise HTTPException(400, "Nothing to import. Paste a CSV export or send a list of agents.")
    if len(items) > MAX_IMPORT:
        raise HTTPException(400, f"Import at most {MAX_IMPORT} agents at a time.")
    cfg = await service.get_config(session)
    rows = []
    for n, item in enumerate(items, 1):
        try:
            rows.append(service.imported_row(body.platform, item, cfg["owner_domain"]))
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, f"Agent {n}: {exc}") from exc
    counts = await service.upsert_imported(session, body.platform, rows, body.replace)
    await session.commit()
    detail = {"platform": body.platform, **counts}
    await audit.record(who.username, "inventory.import", body.platform, detail)
    return detail


# ------------------------------------------------------------------ change
class AgentPatch(BaseModel):
    """Changes an admin can make to an inventory entry: owner, description and the
    gateway key it uses.
    """

    owner: str | None = Field(default=None, max_length=200)
    owner_email: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=2000)
    gateway_key_lineage: str | None = Field(default=None, max_length=40)


@router.put("/{agent_id}")
async def update_agent(
    agent_id: str,
    body: AgentPatch,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Set the owner (a new owner unfreezes an agent frozen for a leaver) or the description."""
    r = await _get(session, agent_id)
    if body.gateway_key_lineage is not None:
        if r.kind not in service.IMPORTED:
            raise HTTPException(400, "Only imported agents can link a gateway key.")
        lineage = body.gateway_key_lineage
        if lineage and not await session.scalar(
            select(ApiKey.id)
            .where(
                ApiKey.owner_type == "service",
                (ApiKey.lineage_id == lineage) | (ApiKey.id == lineage),
            )
            .limit(1)
        ):
            raise HTTPException(400, "Choose an existing service key.")
        imported = dict(r.imported or {})
        if lineage:
            imported["gateway_key_lineage"] = lineage
        else:
            imported.pop("gateway_key_lineage", None)
        r.imported = imported
    cfg = await service.get_config(session)
    changes = body.model_dump(exclude_none=True)
    new_owner = body.owner is not None and body.owner.strip() != r.owner
    if body.owner is not None:
        r.owner = body.owner.strip()
        if body.owner_email is None:
            r.owner_email = service.owner_email(r.owner, cfg["owner_domain"])
    if body.owner_email is not None:
        r.owner_email = body.owner_email.strip().lower()
    if body.description is not None:
        r.description = body.description
    if new_owner:
        # The new owner hasn't been checked or attested yet.
        r.owner_status, r.owner_checked_at = "unknown", None
        r.attested_at, r.attested_by, r.attestation_note = None, "", ""
        r.first_seen = now()  # attestation due one period from the handover
    await session.commit()
    await audit.record(who.username, "inventory.update", agent_id, changes)
    if new_owner and r.frozen:
        await lifecycle.switch_on(session, r, by=who.username, unfreeze=True)
    return await service.one(session, r)


class KillIn(BaseModel):
    """Why an agent is being switched off (kept in the audit log)."""

    reason: str = Field(min_length=1, max_length=1000)


@router.post("/{agent_id}/kill")
async def kill(
    agent_id: str,
    body: KillIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Switch an agent off now: block its gateway keys and refuse its Connector Hub
    actions. Audited by the lifecycle service.
    """
    r = await _get(session, agent_id)
    if r.killed:
        raise HTTPException(409, "It's already switched off.")
    result = await lifecycle.switch_off(session, r, by=who.username, reason=body.reason)
    return {**result, "agent": await service.one(session, r)}


@router.post("/{agent_id}/restore")
async def restore(
    agent_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Switch an agent back on. Audited by the lifecycle service."""
    r = await _get(session, agent_id)
    if not r.killed:
        raise HTTPException(409, "It isn't switched off.")
    result = await lifecycle.switch_on(session, r, by=who.username)
    return {**result, "agent": await service.one(session, r)}


class AttestIn(BaseModel):
    """An owner's confirmation that their agent is still needed, with a note."""

    still_needed: bool
    note: str = Field(default="", max_length=2000)


@router.post("/{agent_id}/attest")
async def attest(
    agent_id: str,
    body: AttestIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(current_principal),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """The owner confirms the agent is still needed and still theirs, or says
    it isn't (which switches it off)."""
    r = await _get(session, agent_id)
    if not (_owns(who, r) or _is_admin(who, settings)):
        raise HTTPException(403, "Only the agent's owner or a platform admin can attest for it.")
    if r.status != "active":
        raise HTTPException(409, "This agent is retired.")
    r.attested_at, r.attested_by, r.attestation_note = now(), who.username, body.note
    await session.commit()
    await audit.record(
        who.username, "inventory.attest", agent_id, {"still_needed": body.still_needed, "note": body.note[:200]}
    )
    if not body.still_needed and not r.killed:
        await lifecycle.switch_off(session, r, by=who.username, reason="Its owner says it's no longer needed")
    return await service.one(session, r)


@router.delete("/{agent_id}")
async def delete_agent(
    agent_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Remove an imported agent from the inventory. Agents Posterra finds itself are
    retired where they live instead. Audited.
    """
    r = await _get(session, agent_id)
    if r.kind not in service.IMPORTED:
        raise HTTPException(409, "Posterra finds this agent itself. Retire it where it lives (Studio, Keys) instead.")
    await session.delete(r)
    await session.commit()
    await audit.record(who.username, "inventory.delete", agent_id, {"name": r.name})
    return {"ok": True}
