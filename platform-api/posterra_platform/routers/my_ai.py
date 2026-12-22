"""What Posterra records about you, for everyone who signs in (/api/my-ai).

The console shows it in My workspace on My usage & privacy (the page was
called My AI before 0.7.1).

Your model calls and spend, your keys and their limits, the policies that
apply to you and what they blocked or redacted on your calls, the AI apps
Posterra found you using, and how long your prompts are kept. Metadata only: the
page never shows prompt text, not even your own (docs/my-workspace.md).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import coding_keys
from ..adapters.litellm import GatewayError
from ..auth import Principal, current_principal
from ..config import Settings, get_settings
from ..db import ApiKey, EstateApp, EstateUse, KeyRequest, Policy, PolicyDecision, PromptRecord, get_session, now
from ..deps import adapters
from .dev_tools import RequestIn, request_key, request_view
from .keys import access_reasons, team_id

router = APIRouter(prefix="/api/my-ai", tags=["my-ai"])
DAYS = 30
APP_STATUS = {
    "onboarded": "Moved behind Posterra",
    "sanctioned": "Approved",
    "blocked": "Blocked",
    "discovered": "Not reviewed yet",
    "ignored": "Not tracked",
}


def _names(who: Principal) -> list[str]:
    """The names this person's records may be under: their username and email, lower
    case.
    """
    return sorted({n.lower() for n in (who.username, who.email or "") if n})


@router.get("")
async def my_ai(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(current_principal),
) -> dict[str, Any]:
    """This person's own last 30 days: their gateway usage, their keys, the policies
    that apply and the decisions they hit, the AI apps they were seen using, and
    what the prompt record keeps about them.
    """
    names = _names(who)
    since = now() - timedelta(days=DAYS)
    mine = (func.lower(PromptRecord.user).in_(names), PromptRecord.received_at >= since)

    totals = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(PromptRecord.cost), 0.0),
                func.coalesce(func.sum(PromptRecord.prompt_tokens + PromptRecord.completion_tokens), 0),
            ).where(*mine)
        )
    ).one()
    by_day = (
        await session.execute(
            select(func.date(PromptRecord.received_at), func.count(), func.coalesce(func.sum(PromptRecord.cost), 0.0))
            .where(*mine)
            .group_by(func.date(PromptRecord.received_at))
            .order_by(func.date(PromptRecord.received_at))
        )
    ).all()
    by_model = (
        await session.execute(
            select(
                PromptRecord.model_alias,
                PromptRecord.provider,
                func.count(),
                func.coalesce(func.sum(PromptRecord.cost), 0.0),
            )
            .where(*mine)
            .group_by(PromptRecord.model_alias, PromptRecord.provider)
            .order_by(func.count().desc())
            .limit(10)
        )
    ).all()
    by_app = (
        await session.execute(
            select(
                PromptRecord.agent_name,
                PromptRecord.key_alias,
                func.count(),
                func.coalesce(func.sum(PromptRecord.cost), 0.0),
            )
            .where(*mine)
            .group_by(PromptRecord.agent_name, PromptRecord.key_alias)
            .order_by(func.count().desc())
            .limit(10)
        )
    ).all()

    keys = (
        await session.scalars(
            select(ApiKey).where(
                ApiKey.owner_type == "user",
                func.lower(ApiKey.owner).in_(names),
                ApiKey.status.in_(("active", "retiring", "blocked")),
            )
        )
    ).all()
    key_spend = dict(
        (
            await session.execute(
                select(PromptRecord.posterra_key_id, func.coalesce(func.sum(PromptRecord.cost), 0.0))
                .where(
                    PromptRecord.received_at >= since,
                    PromptRecord.posterra_key_id.in_([k.lineage_id or k.id for k in keys] or [""]),
                )
                .group_by(PromptRecord.posterra_key_id)
            )
        ).all()
    )

    live = (
        await session.scalars(
            select(Policy).where(Policy.mode.in_(("enforce", "monitor")), Policy.version > 0).order_by(Policy.name)
        )
    ).all()
    names_by_id = {p.id: p.name for p in live}
    decisions = (
        await session.scalars(
            select(PolicyDecision)
            .where(func.lower(PolicyDecision.user).in_(names), PolicyDecision.at >= since)
            .order_by(PolicyDecision.at.desc())
            .limit(50)
        )
    ).all()

    uses = (await session.scalars(select(EstateUse).where(func.lower(EstateUse.user).in_(names)))).all()
    apps = {
        a.id: a
        for a in (
            await session.scalars(select(EstateApp).where(EstateApp.id.in_([u.app_id for u in uses] or [""])))
        ).all()
    }
    seen: dict[str, dict[str, Any]] = {}
    for u in uses:
        a = apps.get(u.app_id)
        if a is None or a.status == "ignored":
            continue
        row = seen.setdefault(
            a.id,
            {
                "name": a.name,
                "status": a.status,
                "label": APP_STATUS.get(a.status, a.status),
                "last_seen": None,
                "note": a.notes[:300],
            },
        )
        if u.last_seen and (row["last_seen"] is None or u.last_seen.isoformat() > row["last_seen"]):
            row["last_seen"] = u.last_seen.isoformat()

    return {
        "username": who.username,
        "days": DAYS,
        "usage": {
            "calls": int(totals[0] or 0),
            "spend_usd": round(float(totals[1] or 0.0), 2),
            "tokens": int(totals[2] or 0),
            "by_day": [{"day": str(d)[:10], "calls": n, "spend_usd": round(float(c), 4)} for d, n, c in by_day],
            "by_model": [
                {"alias": m or "(unknown)", "provider": p, "calls": n, "spend_usd": round(float(c), 4)}
                for m, p, n, c in by_model
            ],
            "by_app": [
                {
                    "name": ag or k or "Direct",
                    "kind": "agent" if ag else "key" if k else "direct",
                    "calls": n,
                    "spend_usd": round(float(c), 4),
                }
                for ag, k, n, c in by_app
            ],
        },
        "keys": [
            {
                "id": k.id,
                "name": k.name,
                "hint": k.key_hint,
                "status": k.status,
                "models": list(k.models or []),
                "budget_usd": k.budget_usd,
                "budget_duration": k.budget_duration,
                "spent_30d_usd": round(float(key_spend.get(k.lineage_id or k.id, 0.0)), 2),
                "expires_at": k.expires_at.isoformat() if k.expires_at else None,
            }
            for k in keys
        ],
        "policies": [
            {
                "name": p.name,
                "description": p.description,
                "mode": p.mode,
                "points": list(p.points or []),
            }
            for p in live
        ],
        "decisions": [
            {
                "at": d.at.isoformat(),
                "policy": names_by_id.get(d.policy_id, d.policy_id),
                "mode": d.mode,
                "action": d.action,
                "reasons": [str(r)[:200] for r in (d.reasons or [])][:3],
                "model": d.model,
                "target": d.target,
            }
            for d in decisions
        ],
        "apps": sorted(seen.values(), key=lambda r: r["name"].lower()),
        "record": {
            "enabled": settings.discovery_enabled,
            "retention_days": settings.discovery_retention_days,
        },
    }


async def _owned_key(session: AsyncSession, who: Principal, key_id: str) -> ApiKey:
    """One of this person's own keys, or a 404."""
    key = await session.get(ApiKey, key_id)
    if not key or key.owner_type != "user" or key.owner.lower() not in _names(who):
        raise HTTPException(404, "No such key.")
    return key


@router.get("/keys/{key_id}/access")
async def key_access(
    key_id: str,
    model: str = "",
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(current_principal),
) -> dict:
    """Why this person's key can or can't be used now (and for one model, if given):
    its models, budget, spend and expiry, the models on offer, and any request open
    for it.
    """
    key = await _owned_key(session, who, key_id)
    gateway = adapters().gateway
    info, team = {}, {}
    try:
        info = await gateway.key_info(key.key_token)
    except GatewayError:
        pass
    if key.workspace:
        try:
            team = await gateway.team_info(team_id(key.workspace))
        except GatewayError:
            pass
    reasons = access_reasons(key, info)
    if team.get("max_budget") and team.get("spend") is not None and team["spend"] >= team["max_budget"]:
        reasons.append("workspace_budget_exhausted")
    if model and (
        (key.models and model not in key.models)
        or (team.get("models") and "all-proxy-models" not in team["models"] and model not in team["models"])
    ):
        reasons.append("model_outside_scope")
    req = await session.scalar(
        select(KeyRequest)
        .where(KeyRequest.key_id == key_id, func.lower(KeyRequest.requester) == who.username.lower())
        .order_by(KeyRequest.created_at.desc())
        .limit(1)
    )
    return {
        "reasons": reasons,
        "allowed_models": key.models,
        "budget_usd": key.budget_usd,
        "expires_at": key.expires_at,
        "spend": info.get("spend"),
        "reset": info.get("budget_reset_at"),
        "checked_at": now(),
        "workspace_usage_unknown": bool(key.workspace and not team),
        "models": await coding_keys.offered_models(session, settings),
        "request": request_view(req) if req else None,
    }


@router.post("/keys/{key_id}/requests", status_code=201)
async def request_change(
    key_id: str,
    body: RequestIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(current_principal),
) -> dict:
    """Ask for a change to one of this person's own keys, as a key request."""
    await _owned_key(session, who, key_id)
    return await request_key(body.model_copy(update={"change_key_id": key_id}), session, settings, who)
