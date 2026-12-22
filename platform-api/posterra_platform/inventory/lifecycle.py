"""Kill switch, leaver freeze and owner re-attestation for the agent inventory.

Switching an agent off (killed) or freezing it because its owner left both:
- block its gateway keys in LiteLLM (a Studio agent's key, every live key of an app);
- make the Connector Hub refuse its actions (Studio agent or MCP client; see hub.switched_off).
Imported agents run outside Posterra: Posterra records the decision and the admin turns
the agent off in Foundry or Copilot Studio.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..adapters.litellm import GatewayError
from ..config import get_settings
from ..db import Agent, ApiKey, Connection, InventoryAgent, now, sessions
from ..deps import adapters
from . import service

log = logging.getLogger("posterra.inventory")
CHECK_HOURS = 24


def _keys(session_rows: tuple[Agent | None, list[ApiKey]]) -> list[str]:
    """The gateway keys to block for an inventory entry: a published Studio agent's
    key, or an app's active and blocked keys.
    """
    agent, keys = session_rows
    if agent is not None:
        return [agent.key_token] if agent.key_token and agent.status == "published" else []
    return [k.key_token for k in keys if k.key_token and k.status in ("active", "blocked")]


async def _targets(session: AsyncSession, r: InventoryAgent) -> tuple[Agent | None, list[ApiKey]]:
    """The Studio agent or the keys behind an inventory entry."""
    ref = r.id.split(":", 1)[1]
    if r.kind == "studio":
        return await session.get(Agent, ref), []
    if r.kind in ("app", "ide"):
        keys = (await session.scalars(select(ApiKey).where((ApiKey.lineage_id == ref) | (ApiKey.id == ref)))).all()
        return None, list(keys)
    return None, []


async def _set_blocked(tokens: list[str], blocked: bool) -> list[str]:
    """Block or unblock gateway keys; returns the errors."""
    gw = adapters().gateway
    errors = []
    for t in tokens:
        try:
            if gw is None:
                raise GatewayError("the gateway isn't configured")
            await gw.update_key({"key": t, "blocked": blocked})
        except GatewayError as exc:
            errors.append(f"key …{t[-6:]}: {exc}")
    return errors


async def switch_off(session: AsyncSession, r: InventoryAgent, *, by: str, reason: str, freeze: bool = False) -> dict:
    """Kill (or freeze) an agent: block its keys and refuse its Connector Hub actions."""
    agent, keys = await _targets(session, r)
    tokens = _keys((agent, keys))
    errors = await _set_blocked(tokens, True)
    for k in keys:
        if k.status == "active":
            k.status = "blocked"
    r.blocked_keys = sorted(set(r.blocked_keys or []) | set(tokens))
    if freeze:
        r.frozen, r.frozen_at = True, now()
    else:
        r.killed, r.killed_at, r.killed_by, r.kill_reason = True, now(), by, reason
    await session.commit()
    await audit.record(
        by,
        "inventory.freeze" if freeze else "inventory.kill",
        r.id,
        {"name": r.name, "reason": reason, "keys_blocked": len(tokens) - len(errors), "errors": errors},
        "ok" if not errors else "partial",
    )
    return {"keys_blocked": len(tokens) - len(errors), "errors": errors, "outside_posterra": r.kind in service.IMPORTED}


async def switch_on(session: AsyncSession, r: InventoryAgent, *, by: str, unfreeze: bool = False) -> dict:
    """Undo a kill (or, with unfreeze, a leaver freeze). Keys stay blocked while the other still holds."""
    was = {"killed": r.killed, "frozen": r.frozen}
    if unfreeze:
        r.frozen, r.frozen_at = False, None
    else:
        r.killed, r.killed_at, r.killed_by, r.kill_reason = False, None, "", ""
    errors: list[str] = []
    tokens = list(r.blocked_keys or [])
    if not (r.killed or r.frozen) and tokens:
        errors = await _set_blocked(tokens, False)
        _, keys = await _targets(session, r)
        for k in keys:
            if k.key_token in tokens and k.status == "blocked":
                k.status = "active"
        r.blocked_keys = []
    await session.commit()
    await audit.record(
        by,
        "inventory.unfreeze" if unfreeze else "inventory.restore",
        r.id,
        {"name": r.name, "was": was, "keys_unblocked": len(tokens) - len(errors) if not (r.killed or r.frozen) else 0},
        "ok" if not errors else "partial",
    )
    return {"errors": errors}


# ---------------------------------------------------------------- leavers
async def _people(conn: Connection, emails: list[str], by: str, session: AsyncSession) -> dict[str, dict[str, str]]:
    """Whether each owner still works here, from a directory connection, through the
    Connector Hub when there is a separate one.
    """
    from ..connectors import hub

    settings = get_settings()
    if settings.connector_hub_url:
        async with httpx.AsyncClient(timeout=120) as client:
            r = await client.post(
                f"{settings.connector_hub_url.rstrip('/')}/internal/hub/connections/{conn.id}/people-status",
                json={"emails": emails, "caller": {"via": "console", "name": by, "admin": True}},
                headers={"X-Posterra-Internal-Token": settings.internal_token},
            )
        if r.status_code >= 400:
            raise RuntimeError(f"{conn.name}: {r.text[:200]}")
        return r.json()
    caller = hub.Caller(via="console", name=by, admin=True)
    return await hub.people_status(
        session, conn, emails, caller, settings.encryption_key, settings.connector_secret_dir
    )


def combine(answers: list[str]) -> str | None:
    """Several HR sources: left if any says so, else active if any knows them."""
    if "left" in answers:
        return "left"
    if "active" in answers:
        return "active"
    if answers and all(a == "not_found" for a in answers):
        return "not_found"
    return None


async def check_leavers(session: AsyncSession, by: str = "posterra") -> dict[str, Any]:
    """Look up every owner in Workday and/or Entra ID. Agents whose owner has
    left are frozen: keys blocked and Connector Hub actions refused, until an
    admin gives them a new owner."""
    await service.sync(session)
    cfg = await service.get_config(session)
    conns = [c for cid in cfg["hr_connections"] if (c := await session.get(Connection, cid)) is not None]
    if not conns:
        return {"checked": 0, "left": 0, "frozen": 0, "sources": [], "errors": ["No HR source chosen."]}
    rows = (
        await session.scalars(
            select(InventoryAgent).where(InventoryAgent.status == "active", InventoryAgent.owner_email != "")
        )
    ).all()
    emails = sorted({r.owner_email for r in rows})
    answers: dict[str, list[str]] = {e: [] for e in emails}
    errors = []
    for c in conns:
        try:
            got = await _people(c, emails, by, session)
        except Exception as exc:  # noqa: BLE001 - report it, keep the other source
            errors.append(f"{c.name}: {exc}"[:300])
            continue
        for e, v in got.items():
            if e in answers and v.get("status") in ("active", "left", "not_found"):
                answers[e].append(v["status"])
            elif v.get("status") == "error":
                errors.append(f"{c.name}: {v.get('detail', '')}"[:300])
    left = frozen = 0
    to_freeze = []
    for r in rows:
        status = combine(answers.get(r.owner_email, []))
        if status is None:
            continue
        r.owner_status, r.owner_checked_at = status, now()
        if status == "left":
            left += 1
            if not r.frozen:
                to_freeze.append(r)
    await session.commit()
    for r in to_freeze:
        await switch_off(session, r, by=by, reason=f"Owner {r.owner} has left", freeze=True)
        frozen += 1
    detail = {"checked": len(emails), "left": left, "frozen": frozen, "sources": [c.name for c in conns]}
    await audit.record(by, "inventory.leaver_check", "inventory", {**detail, "errors": errors[:5]})
    return {**detail, "errors": sorted(set(errors))[:20]}


async def leaver_loop() -> None:
    """Check owners once a day."""
    while True:
        await asyncio.sleep(CHECK_HOURS * 3600)
        try:
            async with sessions()() as session:
                await check_leavers(session)
        except Exception as exc:  # noqa: BLE001
            log.warning("leaver check failed: %s", exc)
