"""Key governance: hygiene of every gateway key, the key policy, and leaked
keys (governance/keys.py).

Every hour Posterra closes leaks of keys that were rotated or revoked since,
scans new prompt records for keys, and alerts the Observability destinations:
AIKeyLeaked (critical) for each leaked key, and AIKeyExpiring when a key
enters its warning period and again when it expires and is frozen.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from .. import observability as O
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..db import AlertEvent, KeyLeak, get_session, sessions
from ..governance import keys as G
from .finops import _send

log = logging.getLogger("posterra.keys.governance")
router = APIRouter(prefix="/api/key-governance", tags=["key governance"])
CHECK_EVERY_SECONDS = 3600


class PolicyIn(BaseModel):
    """The key policy: how old and how idle a key may get, when to warn, whether keys
    must expire and how far out, whether a leaked key is blocked at once, and
    whether prompts are scanned for keys.
    """

    max_age_days: int = Field(ge=0, le=3650)
    warn_days: int = Field(ge=1, le=365)
    idle_days: int = Field(ge=0, le=3650)
    require_expiry: bool
    max_expiry_days: int = Field(ge=1, le=3650)
    auto_block_leaked: bool
    scan_prompts: bool


class LeakReport(BaseModel):
    # The key as found, or its SHA-256 (what LiteLLM stores)
    """A leaked key reported by a person or a scanner: the key or its SHA-256, and
    where it was found.
    """

    key: str = Field(default="", max_length=300)
    key_sha256: str = Field(default="", pattern=r"^([0-9a-f]{64})?$")
    where: str = Field(default="", max_length=500)


@router.get("")
async def overview(
    session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Every gateway key with its hygiene findings, the key policy, and the 50 latest
    leaks (admins only).
    """
    d = await G.hygiene(session)
    leaks = (await session.scalars(select(KeyLeak).order_by(KeyLeak.found_at.desc()).limit(50))).all()
    d["leaks"] = [G.leak_out(x) for x in leaks]
    d["totals"]["open_leaks"] = sum(x.resolved_at is None for x in leaks)
    return d


@router.put("/policy")
async def update_policy(
    body: PolicyIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Save the key policy. Audited."""
    p = await G.save_policy(session, body.model_dump())
    await session.commit()
    await audit.record(who.username, "keys.policy", "", p)
    return p


@router.post("/leaks/report", status_code=201)
async def report_leak(
    body: LeakReport,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Report a key found somewhere it shouldn't be (a repository, a ticket, a chat).
    Secret scanners can call this with the key or its SHA-256."""
    h = body.key_sha256 or (G.token_hash(body.key.strip()) if body.key.strip() else "")
    if not h:
        raise HTTPException(400, "Give the key, or its SHA-256.")
    matched = await G.match_keys(session, {h})
    if not matched:
        await audit.record(who.username, "keys.leak.report", "", {"matched": False, "where": body.where})
        raise HTTPException(404, "That isn't a live key Posterra issued. Nothing to block.")
    key = matched[h]
    p = await G.policy(session)
    leak, new = await G.record_leak(
        session, key, "report", body.where or "reported", who.username, p["auto_block_leaked"]
    )
    await session.flush()
    if new:
        await _leak_alert(session, settings, leak)
    await session.commit()
    await audit.record(
        who.username, "keys.leak.report", key["id"], {"where": body.where, "action": leak.action, "new": new}
    )
    return G.leak_out(leak)


@router.post("/leaks/{leak_id}/resolve")
async def resolve_leak(
    leak_id: int, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Mark a leak as dealt with. Audited the first time."""
    leak = await session.get(KeyLeak, leak_id)
    if leak is None:
        raise HTTPException(404, "No such leak.")
    if leak.resolved_at is None:
        leak.resolved_at, leak.resolved_by = datetime.now(UTC), who.username
        await session.commit()
        await audit.record(who.username, "keys.leak.resolve", leak.key_id, {"leak": leak_id})
    return G.leak_out(leak)


@router.post("/check")
async def check_now(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Scan for leaked keys and send any key alerts due, now."""
    sent = await check(session, settings)
    await audit.record(who.username, "keys.check", "", {"alerts": len(sent)})
    return {"alerts": sent}


# ------------------------------------------------------------------ alerts
def _url(settings: Settings) -> str:
    """The Key governance page in the console, for alert links."""
    return f"{settings.console_public_url.rstrip('/')}/key-governance"


async def _leak_alert(session: AsyncSession, settings: Settings, leak: KeyLeak) -> dict[str, Any]:
    """Send a critical AIKeyLeaked alert for a new leak, saying where it was found and
    whether Posterra blocked the key.
    """
    where = (
        "in a prompt or a model's answer (prompt record " + leak.where + ")"
        if leak.found_in == "prompt"
        else (f"by {leak.reported_by}: {leak.where}")
    )
    summary = f"Gateway key {leak.key_name} was found {where}. " + (
        "Posterra blocked it. Rotate it: the owner gets a new secret, with the same name, models, budget and limits."
        if leak.action == "blocked"
        else "Rotate it now: the owner gets a new secret with the same settings."
    )
    a = O.Alert(
        name="AIKeyLeaked",
        status="firing",
        severity="critical",
        summary=summary,
        fingerprint=f"key-leak:{leak.id}",
        labels={"key": leak.key_id, "found_in": leak.found_in, "action": leak.action},
        starts_at=datetime.now(UTC).isoformat(),
        url=_url(settings),
    )
    delivered = await _send(session, settings, a)
    return {"alert": a.name, "summary": summary, "delivered": delivered}


async def check(session: AsyncSession, settings: Settings, now: datetime | None = None) -> list[dict[str, Any]]:
    """Close leaks whose key was rotated, scan prompts for keys if the policy says so,
    and send an AIKeyExpiring warning once per key, expiry date and finding. Returns
    the alerts sent.
    """
    now = now or datetime.now(UTC)
    p = await G.policy(session)
    sent: list[dict[str, Any]] = []
    await G.resolve_rotated(session)
    if p["scan_prompts"]:
        for key, record_id in await G.scan_prompts(session):
            leak, new = await G.record_leak(session, key, "prompt", record_id, "prompt scan", p["auto_block_leaked"])
            await session.flush()
            if new:
                sent.append(await _leak_alert(session, settings, leak))
    known = set(
        (
            await session.scalars(
                select(AlertEvent.fingerprint).where(
                    AlertEvent.name == "AIKeyExpiring", AlertEvent.at >= now - timedelta(days=400)
                )
            )
        ).all()
    )
    for k in (await G.hygiene(session, now))["keys"]:
        for f in k["findings"]:
            if f["code"] not in ("expiring", "frozen"):
                continue
            fp = f"key-expiry:{k['id']}:{(k['expires_at'] or '')[:10]}:{f['code']}"[:100]
            if fp in known:
                continue
            summary = f"Gateway key {k['name']} ({k['kind']}: {k['owner']}): {f['detail']}"
            a = O.Alert(
                name="AIKeyExpiring",
                status="firing",
                severity="warning",
                summary=summary,
                fingerprint=fp,
                labels={"key": k["id"], "owner": k["owner"], "kind": k["kind"], "finding": f["code"]},
                starts_at=now.isoformat(),
                url=_url(settings),
            )
            delivered = await _send(session, settings, a)
            sent.append({"alert": a.name, "summary": summary, "delivered": delivered})
    await session.commit()
    return sent


async def check_loop() -> None:
    """Scan for leaked keys and send key alerts every hour."""
    while True:
        await asyncio.sleep(240)
        try:
            async with sessions()() as session:
                sent = await check(session, get_settings())
                if sent:
                    log.info("key governance: %d alert(s) sent", len(sent))
        except Exception as exc:  # noqa: BLE001
            log.warning("key governance check: %s", exc)
        await asyncio.sleep(CHECK_EVERY_SECONDS - 240)
