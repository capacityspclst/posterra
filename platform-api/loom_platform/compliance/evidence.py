"""Collect runtime evidence for a period from what Posterra already records.

Every section is counts, names and settings. Nothing here reads prompt or
response text, and legal-hold matters and custodians stay out (only counts).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import records
from ..config import get_settings
from ..db import (
    Agent,
    AlertEvent,
    Alias,
    ApiKey,
    AuditEvent,
    Connection,
    ConnectorCall,
    DiscoveryExport,
    EstateApp,
    EstateUse,
    LegalHold,
    ModelServer,
    ObservabilityDestination,
    Policy,
    PolicyDecision,
    PromptRecord,
    ShadowSample,
    ShadowTest,
)
from ..inventory import service as inventory

# Audit actions worth listing one by one in a pack (changes to oversight and control)
NOTABLE = (
    "policy.publish",
    "policy.mode",
    "policy.delete",
    "inventory.kill",
    "inventory.freeze",
    "inventory.restore",
    "inventory.unfreeze",
    "inventory.attest",
    "inventory.update",
    "agents.publish",
    "agents.retire",
    "keys.revoke",
    "savings.apply",
    "savings.undo",
    "estate.decide",
    "estate.block",
    "estate.onboard",
    "connection.update",
)
MAX_ROWS = 500


def _iso(dt: datetime | None) -> str | None:
    """A datetime as ISO 8601, or None."""
    return dt.isoformat() if dt else None


async def _count(session: AsyncSession, q: Any) -> int:
    """A count query's result as an int."""
    return int(await session.scalar(q) or 0)


async def collect(session: AsyncSession, start: datetime, end: datetime, verify_chain: bool = False) -> dict[str, Any]:
    """Every figure the compliance checks rate from, for the period: inventory,
    policies, the prompt record (with a full chain check when asked), audit,
    incidents, usage, keys and their hygiene, the AI estate, shadow-test evaluation
    and connectors.
    """
    return {
        "inventory": await _inventory(session),
        "policies": await _policies(session, start, end),
        "record": await _record(session, start, end, verify_chain),
        "audit": await _audit(session, start, end),
        "incidents": await _incidents(session, start, end),
        "usage": await _usage(session, start, end),
        "keys": await _keys(session),
        "estate": await _estate(session),
        "evaluation": await _evaluation(session, start, end),
        "connectors": await _connectors(session, start, end),
    }


# ---------------------------------------------------------------- sections
async def _inventory(session: AsyncSession) -> dict[str, Any]:
    """Inventory evidence: active agents by kind, owners and owners who left, risk
    levels, attestation and agents switched off or frozen.
    """
    agents = [a for a in await inventory.listing(session) if a["status"] == "active"]
    cfg = await inventory.get_config(session)
    return {
        "total": len(agents),
        "by_kind": dict(Counter(a["kind"] for a in agents)),
        "with_owner": sum(bool(a["owner"]) for a in agents),
        "no_owner": sum(not a["owner"] for a in agents),
        "owner_left": sum(a["owner_status"] == "left" for a in agents),
        "owner_not_found": sum(a["owner_status"] == "not_found" for a in agents),
        "owner_checked": sum(a["owner_status"] in ("active", "left", "not_found") for a in agents),
        "attested_current": sum(bool(a["attested_at"]) and not a["attestation_overdue"] for a in agents),
        "attestation_overdue": sum(a["attestation_overdue"] for a in agents),
        "attest_days": cfg["attest_days"],
        "hr_sources": len(cfg["hr_connections"]),
        "high_risk": sum(a["risk_level"] == "high" for a in agents),
        "medium_risk": sum(a["risk_level"] == "medium" for a in agents),
        "switched_off": sum(a["killed"] or a["frozen"] for a in agents),
        "agents": [
            {
                "name": a["name"],
                "kind": a["kind"],
                "workspace": a["workspace"],
                "owner": a["owner"],
                "owner_status": a["owner_status"],
                "risk_score": a["risk_score"],
                "risk_level": a["risk_level"],
                "risk_reasons": [r["reason"] for r in a["risk_reasons"][:3]],
                "state": a["state"],
                "attested_at": a["attested_at"],
                "attestation_overdue": a["attestation_overdue"],
            }
            for a in agents[:MAX_ROWS]
        ],
    }


async def _policies(session: AsyncSession, start: datetime, end: datetime) -> dict[str, Any]:
    """Policy evidence: live policies by mode and point, replays, and decisions in the
    period.
    """
    rows = (await session.scalars(select(Policy).order_by(Policy.name))).all()
    live = [p for p in rows if p.mode in ("enforce", "monitor") and p.version > 0]
    decisions = (
        await session.execute(
            select(PolicyDecision.mode, PolicyDecision.action, PolicyDecision.point, func.count())
            .where(PolicyDecision.at >= start, PolicyDecision.at < end)
            .group_by(PolicyDecision.mode, PolicyDecision.action, PolicyDecision.point)
        )
    ).all()
    blocked = sum(n for mode, action, _, n in decisions if mode == "enforce" and action == "deny")
    redacted = sum(n for mode, action, _, n in decisions if mode == "enforce" and action == "redact")
    flagged = sum(n for mode, _, _, n in decisions if mode == "monitor")
    by_point: Counter[str] = Counter()
    for _, _, point, n in decisions:
        by_point[point] += n
    return {
        "total": len(rows),
        "live": len(live),
        "enforce": sum(p.mode == "enforce" for p in live),
        "monitor": sum(p.mode == "monitor" for p in live),
        "at_gateway": sum("gateway" in (p.points or []) for p in live),
        "at_connector": sum("connector" in (p.points or []) for p in live),
        "replayed": sum((p.last_replay or {}).get("status") == "done" for p in live),
        "blocked": blocked,
        "redacted": redacted,
        "flagged": flagged,
        "decisions_by_point": dict(by_point),
        "list": [
            {
                "name": p.name,
                "mode": p.mode,
                "points": list(p.points or []),
                "version": p.version,
                "published_at": _iso(p.published_at),
                "published_by": p.published_by,
                "replayed_days": (p.last_replay or {}).get("days")
                if (p.last_replay or {}).get("status") == "done"
                else None,
            }
            for p in rows
        ],
    }


async def _record(session: AsyncSession, start: datetime, end: datetime, verify_chain: bool) -> dict[str, Any]:
    """Prompt record evidence: whether it is on, records in the period and in all,
    retention, legal holds, purges and, when asked, the chain check.
    """
    settings = get_settings()
    period = (PromptRecord.received_at >= start, PromptRecord.received_at < end)
    first = await session.scalar(select(func.min(PromptRecord.received_at)))
    holds = (await session.scalars(select(LegalHold))).all()
    out: dict[str, Any] = {
        "enabled": settings.discovery_enabled,
        "retention_days": settings.discovery_retention_days,
        "total": await _count(session, select(func.count()).select_from(PromptRecord)),
        "in_period": await _count(session, select(func.count()).select_from(PromptRecord).where(*period)),
        "first_record_at": _iso(first),
        "purged": await _count(
            session, select(func.count()).select_from(PromptRecord).where(PromptRecord.purged_at.is_not(None))
        ),
        "active_holds": sum(h.status == "active" for h in holds),
        "holds_released_in_period": sum(
            h.status == "released" and h.released_at is not None and start <= inventory.aware(h.released_at) < end
            for h in holds
        ),
        "exports_in_period": await _count(
            session,
            select(func.count())
            .select_from(DiscoveryExport)
            .where(DiscoveryExport.created_at >= start, DiscoveryExport.created_at < end),
        ),
        "chain": None,
    }
    if verify_chain:
        v = await records.verify_chain(session)
        out["chain"] = {
            "ok": v["ok"],
            "checked": v["checked"],
            "purged": v["purged"],
            "head": v["head"],
            "problems": len(v["problems"]),
            "verified_at": v["verified_at"],
        }
    return out


async def _audit(session: AsyncSession, start: datetime, end: datetime) -> dict[str, Any]:
    """Audit evidence: events in the period by area and outcome, who made them, and
    notable changes.
    """
    period = (AuditEvent.at >= start, AuditEvent.at < end)
    rows = (await session.execute(select(AuditEvent.action, AuditEvent.outcome, AuditEvent.actor).where(*period))).all()
    by_area: Counter[str] = Counter(a.split(".", 1)[0] for a, _, _ in rows)
    notable = (
        await session.scalars(
            select(AuditEvent)
            .where(*period, AuditEvent.action.in_(NOTABLE))
            .order_by(AuditEvent.at.desc())
            .limit(MAX_ROWS)
        )
    ).all()
    return {
        "events": len(rows),
        "failed": sum(o == "failed" for _, o, _ in rows),
        "actors": len({a for _, _, a in rows}),
        "by_area": dict(by_area.most_common()),
        "first_event_at": _iso(await session.scalar(select(func.min(AuditEvent.at)))),
        "notable": [
            {"at": _iso(e.at), "actor": e.actor, "action": e.action, "target": e.target, "outcome": e.outcome}
            for e in notable
        ],
    }


async def _incidents(session: AsyncSession, start: datetime, end: datetime) -> dict[str, Any]:
    """Incident evidence: alerts that fired, alert destinations, and agents switched
    off or frozen.
    """
    alerts = (
        await session.scalars(
            select(AlertEvent)
            .where(AlertEvent.at >= start, AlertEvent.at < end, AlertEvent.status == "firing")
            .order_by(AlertEvent.at.desc())
        )
    ).all()
    actions = dict(
        (
            await session.execute(
                select(AuditEvent.action, func.count())
                .where(
                    AuditEvent.at >= start,
                    AuditEvent.at < end,
                    AuditEvent.action.in_(("inventory.kill", "inventory.freeze", "inventory.leaver_check")),
                )
                .group_by(AuditEvent.action)
            )
        ).all()
    )
    dests = (await session.scalars(select(ObservabilityDestination).where(ObservabilityDestination.enabled))).all()
    return {
        "alerts": len(alerts),
        "critical": sum(a.severity == "critical" for a in alerts),
        "alert_names": dict(Counter(a.name for a in alerts).most_common(20)),
        "agents_switched_off": int(actions.get("inventory.kill", 0)),
        "agents_frozen_leaver": int(actions.get("inventory.freeze", 0)),
        "leaver_checks": int(actions.get("inventory.leaver_check", 0)),
        "alert_destinations": sum("alerts" in (d.signals or []) for d in dests),
        "telemetry_destinations": len(dests),
        "list": [
            {"at": _iso(a.at), "name": a.name, "severity": a.severity, "summary": a.summary[:300]}
            for a in alerts[:MAX_ROWS]
        ],
    }


async def _usage(session: AsyncSession, start: datetime, end: datetime) -> dict[str, Any]:
    """Usage evidence: calls, failures and providers in the period, and telemetry
    destinations.
    """
    period = (PromptRecord.received_at >= start, PromptRecord.received_at < end)
    rows = (
        await session.execute(
            select(
                PromptRecord.provider,
                PromptRecord.status,
                func.count(),
                func.coalesce(func.sum(PromptRecord.cost), 0.0),
            )
            .where(*period)
            .group_by(PromptRecord.provider, PromptRecord.status)
        )
    ).all()
    calls = sum(n for _, _, n, _ in rows)
    failed = sum(n for _, s, n, _ in rows if s == "failed")
    providers: Counter[str] = Counter()
    for p, _, n, _ in rows:
        providers[p or "unknown"] += n
    servers = (await session.scalars(select(ModelServer))).all()
    unattributed = await _count(
        session, select(func.count()).select_from(PromptRecord).where(*period, PromptRecord.workspace == "")
    )
    return {
        "calls": calls,
        "failed": failed,
        "failure_rate": round(failed / calls, 4) if calls else 0.0,
        "spend_usd": round(sum(float(c) for _, _, _, c in rows), 2),
        "providers": dict(providers.most_common()),
        "unattributed_calls": unattributed,
        "model_servers": {
            "cloud": sum(s.kind == "cloud" for s in servers),
            "local": sum(s.kind != "cloud" for s in servers),
        },
        "aliases": await _count(session, select(func.count()).select_from(Alias)),
    }


async def _keys(session: AsyncSession) -> dict[str, Any]:
    """Key evidence: active keys and agent keys, and how many have a budget."""
    keys = (await session.scalars(select(ApiKey).where(ApiKey.status.in_(("active", "retiring"))))).all()
    agents = (await session.scalars(select(Agent).where(Agent.status == "published"))).all()
    return {
        "active": len(keys),
        "with_budget": sum(k.budget_usd > 0 for k in keys),
        "with_expiry": sum(k.expires_at is not None for k in keys),
        "agent_keys": len(agents),
        "agent_keys_with_budget": sum(a.budget_usd > 0 for a in agents),
        "blocked": await _count(session, select(func.count()).select_from(ApiKey).where(ApiKey.status == "blocked")),
        **await _key_hygiene(session),
    }


async def _key_hygiene(session: AsyncSession) -> dict[str, Any]:
    """Key hygiene evidence: findings, leaked keys still open and the key policy."""
    from ..db import KeyLeak
    from ..governance import keys as governance

    h = await governance.hygiene(session)
    return {
        "policy": h["policy"],
        "hygiene": h["totals"],
        "open_leaks": await _count(
            session, select(func.count()).select_from(KeyLeak).where(KeyLeak.resolved_at.is_(None))
        ),
        "leaks_found": await _count(session, select(func.count()).select_from(KeyLeak)),
    }


async def _estate(session: AsyncSession) -> dict[str, Any]:
    """AI estate evidence: apps found and how many are still undecided."""
    apps = (await session.scalars(select(EstateApp))).all()
    return {
        "apps": len(apps),
        "by_status": dict(Counter(a.status for a in apps)),
        "undecided": sum(a.status == "discovered" for a in apps),
        "people": await _count(session, select(func.count(func.distinct(EstateUse.user))).where(EstateUse.user != "")),
        "list": [
            {"name": a.name, "category": a.category, "status": a.status, "decided_by": a.decided_by}
            for a in sorted(apps, key=lambda a: a.name.lower())[:MAX_ROWS]
        ],
    }


async def _evaluation(session: AsyncSession, start: datetime, end: datetime) -> dict[str, Any]:
    """Evaluation evidence: shadow tests, those running and applied, and answers judged
    in the period.
    """
    tests = (await session.scalars(select(ShadowTest))).all()
    scored = (
        await session.execute(
            select(func.count(), func.avg(ShadowSample.score)).where(
                ShadowSample.at >= start, ShadowSample.at < end, ShadowSample.score.is_not(None)
            )
        )
    ).one()
    return {
        "tests": len(tests),
        "running": sum(t.status == "running" for t in tests),
        "applied": sum(t.applied_at is not None for t in tests),
        "scored_in_period": int(scored[0] or 0),
        "mean_score": round(float(scored[1]), 3) if scored[1] is not None else None,
    }


async def _connectors(session: AsyncSession, start: datetime, end: datetime) -> dict[str, Any]:
    """Connector evidence: live connections, write access, draft access and calls in
    the period.
    """
    conns = (await session.scalars(select(Connection))).all()
    live = [c for c in conns if c.enabled]
    calls = (
        await session.execute(
            select(ConnectorCall.write, ConnectorCall.outcome, func.count())
            .where(ConnectorCall.at >= start, ConnectorCall.at < end)
            .group_by(ConnectorCall.write, ConnectorCall.outcome)
        )
    ).all()
    return {
        "total": len(conns),
        "enabled": len(live),
        "allow_write": sum(c.allow_write for c in live),
        "draft_access": dict(Counter(c.draft_access for c in live)),
        "rate_limited": sum(c.rate_limit > 0 for c in live),
        "workspace_scoped": sum(bool(c.workspaces) for c in live),
        "calls": sum(n for _, _, n in calls),
        "writes": sum(n for w, _, n in calls if w),
        "denied": sum(n for _, o, n in calls if o == "denied"),
        "list": [
            {
                "name": c.name,
                "type": c.type,
                "allow_write": c.allow_write,
                "draft_access": c.draft_access,
                "rate_limit": c.rate_limit,
                "workspaces": list(c.workspaces or []),
            }
            for c in live[:MAX_ROWS]
        ],
    }
