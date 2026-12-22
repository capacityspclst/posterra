"""Read-only tools the AIOps copilot uses to answer questions about Posterra.

Each tool reads Posterra's own records (the prompt record's metadata, the
Connector Hub call log, alerts, policy decisions, the audit log and the agent
inventory) and returns a small JSON result. None of them reads prompt or
response text, and none of them changes anything: the copilot can only
propose an incident, which an admin then opens.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import AlertEvent, ApiKey, AuditEvent, ConnectorCall, InventoryAgent, PolicyDecision, PromptRecord, now

MAX_DAYS = 90
GROUPS = {
    "workspace": PromptRecord.workspace,
    "alias": PromptRecord.model_alias,
    "model": PromptRecord.model,
    "provider": PromptRecord.provider,
    "user": PromptRecord.user,
    "key": PromptRecord.key_alias,
    "agent": PromptRecord.agent_name,
}


def _days(v: Any, default: int) -> int:
    """A number of days from a tool argument, between 1 and MAX_DAYS, else the default."""
    try:
        return max(1, min(MAX_DAYS, int(v)))
    except (TypeError, ValueError):
        return default


def _day(v: Any) -> str:
    """The date part of a value, as YYYY-MM-DD."""
    return str(v)[:10] if v is not None else ""


def _start_of(d: date) -> datetime:
    """Midnight UTC at the start of a day."""
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _money(v: Any) -> float:
    """A cost rounded to four decimal places."""
    return round(float(v or 0.0), 4)


# ---------------------------------------------------------------- tools
async def spend_by_day(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: calls and spend per day for the last days (14 by default)."""
    days = _days(a.get("days"), 14)
    q = (
        select(
            func.date(PromptRecord.received_at),
            func.count(),
            func.coalesce(func.sum(PromptRecord.cost), 0.0),
            func.coalesce(func.sum(PromptRecord.prompt_tokens + PromptRecord.completion_tokens), 0),
        )
        .where(PromptRecord.received_at >= now() - timedelta(days=days))
        .group_by(func.date(PromptRecord.received_at))
        .order_by(func.date(PromptRecord.received_at))
    )
    for field in ("workspace", "alias", "user", "provider"):
        if a.get(field):
            q = q.where(GROUPS[field] == str(a[field]))
    rows = (await session.execute(q)).all()
    failed = dict(
        (
            await session.execute(
                select(func.date(PromptRecord.received_at), func.count())
                .where(PromptRecord.received_at >= now() - timedelta(days=days), PromptRecord.status == "failed")
                .group_by(func.date(PromptRecord.received_at))
            )
        ).all()
    )
    return {
        "days": [
            {"day": _day(d), "calls": n, "spend_usd": _money(c), "tokens": int(t or 0), "failed": int(failed.get(d, 0))}
            for d, n, c, t in rows
        ]
    }


async def explain_spend_change(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Compare one day with the average of the days before it, by every dimension."""
    try:
        day = date.fromisoformat(str(a.get("day") or "")[:10])
    except ValueError:
        day = (now() - timedelta(days=1)).date()
    base_days = _days(a.get("baseline_days"), 7)
    d0, d1 = _start_of(day), _start_of(day) + timedelta(days=1)
    b0 = d0 - timedelta(days=base_days)

    async def totals(start: datetime, end: datetime) -> tuple[int, float]:
        """Calls and spend between two times."""
        n, c = (
            await session.execute(
                select(func.count(), func.coalesce(func.sum(PromptRecord.cost), 0.0)).where(
                    PromptRecord.received_at >= start, PromptRecord.received_at < end
                )
            )
        ).one()
        return int(n or 0), float(c or 0.0)

    day_calls, day_spend = await totals(d0, d1)
    base_calls, base_spend = await totals(b0, d0)
    out: dict[str, Any] = {
        "day": day.isoformat(),
        "baseline": f"average of the {base_days} days before",
        "spend_usd": _money(day_spend),
        "baseline_spend_usd": _money(base_spend / base_days),
        "calls": day_calls,
        "baseline_calls": round(base_calls / base_days, 1),
        "contributors": {},
    }
    for name, col in GROUPS.items():
        if name == "model":
            continue
        cur = dict(
            (
                await session.execute(
                    select(col, func.coalesce(func.sum(PromptRecord.cost), 0.0))
                    .where(PromptRecord.received_at >= d0, PromptRecord.received_at < d1)
                    .group_by(col)
                )
            ).all()
        )
        base = dict(
            (
                await session.execute(
                    select(col, func.coalesce(func.sum(PromptRecord.cost), 0.0))
                    .where(PromptRecord.received_at >= b0, PromptRecord.received_at < d0)
                    .group_by(col)
                )
            ).all()
        )
        rows = []
        for k in set(cur) | set(base):
            now_v, was = float(cur.get(k, 0.0)), float(base.get(k, 0.0)) / base_days
            rows.append(
                {
                    "name": k or "(none)",
                    "spend_usd": _money(now_v),
                    "baseline_usd": _money(was),
                    "change_usd": _money(now_v - was),
                }
            )
        rows.sort(key=lambda r: -abs(r["change_usd"]))
        out["contributors"][name] = rows[:5]
    changes = (
        await session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.at >= d0 - timedelta(days=2), AuditEvent.at < d1, ~AuditEvent.action.startswith("discovery.")
            )
            .order_by(AuditEvent.at.desc())
            .limit(15)
        )
    ).all()
    out["changes_around_then"] = [
        {"at": e.at.isoformat(), "actor": e.actor, "action": e.action, "target": e.target} for e in changes
    ]
    return out


async def top_spenders(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: the biggest spenders over the last days, by workspace (the default),
    alias, model, provider, person, key or agent.
    """
    days = _days(a.get("days"), 30)
    by = str(a.get("by") or "workspace")
    col = GROUPS.get(by, PromptRecord.workspace)
    rows = (
        await session.execute(
            select(col, func.count(), func.coalesce(func.sum(PromptRecord.cost), 0.0))
            .where(PromptRecord.received_at >= now() - timedelta(days=days))
            .group_by(col)
            .order_by(func.coalesce(func.sum(PromptRecord.cost), 0.0).desc())
            .limit(10)
        )
    ).all()
    return {
        "by": by,
        "days": days,
        "top": [{"name": k or "(none)", "calls": n, "spend_usd": _money(c)} for k, n, c in rows],
    }


async def failures(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: failed calls over the last days (7 by default) with the failure rate, by
    alias and provider, and the most common errors.
    """
    days = _days(a.get("days"), 7)
    since = now() - timedelta(days=days)
    total = int(
        await session.scalar(select(func.count()).select_from(PromptRecord).where(PromptRecord.received_at >= since))
        or 0
    )
    model = (
        await session.execute(
            select(PromptRecord.model_alias, PromptRecord.provider, func.count())
            .where(PromptRecord.received_at >= since, PromptRecord.status == "failed")
            .group_by(PromptRecord.model_alias, PromptRecord.provider)
            .order_by(func.count().desc())
            .limit(10)
        )
    ).all()
    errors = (
        await session.execute(
            select(func.substr(PromptRecord.error, 1, 160), func.count())
            .where(PromptRecord.received_at >= since, PromptRecord.status == "failed")
            .group_by(func.substr(PromptRecord.error, 1, 160))
            .order_by(func.count().desc())
            .limit(5)
        )
    ).all()
    actions = (
        await session.execute(
            select(ConnectorCall.connection_id, ConnectorCall.action, ConnectorCall.outcome, func.count())
            .where(ConnectorCall.at >= since, ConnectorCall.outcome != "ok")
            .group_by(ConnectorCall.connection_id, ConnectorCall.action, ConnectorCall.outcome)
            .order_by(func.count().desc())
            .limit(10)
        )
    ).all()
    traces = (
        await session.scalars(
            select(ConnectorCall.trace_id)
            .where(ConnectorCall.at >= since, ConnectorCall.outcome == "failed", ConnectorCall.trace_id != "")
            .order_by(ConnectorCall.id.desc())
            .limit(5)
        )
    ).all()
    return {
        "days": days,
        "model_calls": total,
        "failed_model_calls": [{"alias": m, "provider": p, "failed": n} for m, p, n in model],
        "top_errors": [{"error": e, "count": n} for e, n in errors],
        "connector_problems": [{"connection": c, "action": x, "outcome": o, "count": n} for c, x, o, n in actions],
        "failed_action_trace_ids": list(traces),
    }


async def recent_alerts(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: alerts that fired in the last days."""
    days = _days(a.get("days"), 7)
    rows = (
        await session.scalars(
            select(AlertEvent)
            .where(AlertEvent.at >= now() - timedelta(days=days))
            .order_by(AlertEvent.at.desc())
            .limit(30)
        )
    ).all()
    return {
        "alerts": [
            {
                "at": r.at.isoformat(),
                "name": r.name,
                "status": r.status,
                "severity": r.severity,
                "summary": r.summary[:300],
            }
            for r in rows
        ]
    }


async def recent_changes(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: changes from the audit log in the last days, optionally for one area.
    Legal discovery actions are left out.
    """
    days = _days(a.get("days"), 7)
    q = select(AuditEvent).where(
        AuditEvent.at >= now() - timedelta(days=days), ~AuditEvent.action.startswith("discovery.")
    )
    if a.get("area"):
        q = q.where(AuditEvent.action.startswith(f"{a['area']}."))
    rows = (await session.scalars(q.order_by(AuditEvent.at.desc()).limit(40))).all()
    return {
        "changes": [
            {
                "at": e.at.isoformat(),
                "actor": e.actor,
                "action": e.action,
                "target": e.target,
                "outcome": e.outcome,
                "trace_id": e.trace_id,
            }
            for e in rows
        ]
    }


async def policy_activity(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: policy decisions in the last days, by policy, point, mode and action."""
    days = _days(a.get("days"), 7)
    rows = (
        await session.execute(
            select(
                PolicyDecision.policy_id, PolicyDecision.point, PolicyDecision.mode, PolicyDecision.action, func.count()
            )
            .where(PolicyDecision.at >= now() - timedelta(days=days))
            .group_by(PolicyDecision.policy_id, PolicyDecision.point, PolicyDecision.mode, PolicyDecision.action)
            .order_by(func.count().desc())
            .limit(20)
        )
    ).all()
    return {"decisions": [{"policy": p, "point": pt, "mode": m, "action": x, "count": n} for p, pt, m, x, n in rows]}


async def agent_risks(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: the riskiest live agents in the inventory, with their risk score and
    level, owner and whether the owner still works here, and whether the agent is
    frozen or switched off.
    """
    rows = (
        await session.scalars(
            select(InventoryAgent)
            .where(InventoryAgent.status == "active")
            .order_by(InventoryAgent.risk_score.desc())
            .limit(10)
        )
    ).all()
    return {
        "note": "Scores as of the last time the Agents page was opened.",
        "agents": [
            {
                "name": r.name,
                "kind": r.kind,
                "owner": r.owner,
                "owner_status": r.owner_status,
                "risk_score": r.risk_score,
                "risk_level": r.risk_level,
                "state": "killed" if r.killed else "frozen" if r.frozen else "active",
            }
            for r in rows
        ],
    }


async def budgets(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: keys with a budget and how much of it they spent in the last 30 days,
    fullest first (up to 15).
    """
    keys = (await session.scalars(select(ApiKey).where(ApiKey.status == "active", ApiKey.budget_usd > 0))).all()
    since = now() - timedelta(days=30)
    spend: dict[str, float] = defaultdict(float)
    for kid, c in (
        await session.execute(
            select(PromptRecord.posterra_key_id, func.coalesce(func.sum(PromptRecord.cost), 0.0))
            .where(PromptRecord.received_at >= since, PromptRecord.posterra_key_id != "")
            .group_by(PromptRecord.posterra_key_id)
        )
    ).all():
        spend[kid] += float(c)
    rows = []
    for k in keys:
        used = spend.get(k.lineage_id or k.id, 0.0)
        rows.append(
            {
                "key": k.name,
                "owner": k.owner,
                "budget_usd": k.budget_usd,
                "period": k.budget_duration,
                "spent_30d_usd": _money(used),
                "share": round(used / k.budget_usd, 2),
            }
        )
    rows.sort(key=lambda r: -r["share"])
    return {"keys": rows[:15]}


async def agent_health(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: agent runs, errors and latency over the last hours (24 by default, at most
    a week), with health targets.
    """
    from . import reliability

    d = await reliability.overview(session, max(1, min(168, int(a.get("hours") or 24))))
    return {
        "totals": d["totals"],
        "agents": d["agents"][:15],
        "aliases_without_fallback": [x["alias"] for x in d["aliases"] if not x["fallbacks"] and x["calls"]],
        "failed_runs": d["failed_runs"][:10],
        "targets": [
            {k: t[k] for k in ("name", "metric", "threshold", "state", "last_value", "window_minutes")}
            for t in d["targets"]
        ],
    }


async def ways_to_save(session: AsyncSession, a: dict[str, Any]) -> dict[str, Any]:
    """Tool: the top ten ways to save and their monthly savings."""
    from ..finops import suggestions

    d = await suggestions.suggest(session)
    keep = ("title", "detail", "monthly_saving_usd", "spend_usd", "confidence")
    return {"totals": d["totals"], "suggestions": [{k: x[k] for k in keep} for x in d["suggestions"][:10]]}


Tool = Callable[[AsyncSession, dict[str, Any]], Awaitable[dict[str, Any]]]

DAYS = {"type": "integer", "description": "How many days back to look (1 to 90)."}
TOOLS: dict[str, tuple[Tool, str, dict[str, Any]]] = {
    "spend_by_day": (
        spend_by_day,
        "Model calls, spend in USD, tokens and failures per day. "
        "Optionally only one workspace, alias, user or provider.",
        {
            "days": DAYS,
            "workspace": {"type": "string"},
            "alias": {"type": "string"},
            "user": {"type": "string"},
            "provider": {"type": "string"},
        },
    ),
    "explain_spend_change": (
        explain_spend_change,
        "Why spend on one day differs from the days before: the biggest changes by workspace, alias, "
        "provider, user, key and "
        "agent, and the admin changes made around then.",
        {"day": {"type": "string", "description": "YYYY-MM-DD"}, "baseline_days": DAYS},
    ),
    "top_spenders": (
        top_spenders,
        "The biggest spenders over a period.",
        {"days": DAYS, "by": {"type": "string", "enum": list(GROUPS)}},
    ),
    "failures": (
        failures,
        "Failed model calls by alias and provider, the commonest errors, Connector Hub actions that failed or were "
        "refused, and trace ids of recent failed actions.",
        {"days": DAYS},
    ),
    "recent_alerts": (recent_alerts, "Alerts Posterra raised (firing and resolved).", {"days": DAYS}),
    "recent_changes": (
        recent_changes,
        "Admin changes from the audit log: aliases, keys, policies, models, connections, agents.",
        {
            "days": DAYS,
            "area": {
                "type": "string",
                "description": "Optional area such as gateway, keys, policy, models, connection, inventory, savings.",
            },
        },
    ),
    "policy_activity": (
        policy_activity,
        "What policies blocked, redacted or flagged, by policy and point.",
        {"days": DAYS},
    ),
    "agent_risks": (agent_risks, "The riskiest agents in the inventory, with owner and state.", {}),
    "budgets": (budgets, "Keys with a spending limit and how much of it they used in the last 30 days.", {}),
    "agent_health": (
        agent_health,
        "How agents and model aliases are running: runs from agent traces, error rates, p50 and p95 latency, cost "
        "per run, recent failed runs, aliases with no fallback, and health targets that are breached.",
        {"hours": {"type": "integer", "description": "How many hours back to look (1 to 168)."}},
    ),
    "ways_to_save": (
        ways_to_save,
        "Ways to cut AI spend found in the last 30 days (cheaper models, idle seats and GPUs, people paying twice "
        "on cards, repeated and failed calls), each with what it would save a month.",
        {},
    ),
}

INCIDENT_TOOL = {
    "type": "function",
    "function": {
        "name": "propose_incident",
        "description": "Propose a ServiceNow incident for an admin to review and open. "
        "Use it when the admin asks to raise "
        "an incident or when you find an ongoing problem that needs one. It doesn't open anything by itself.",
        "parameters": {
            "type": "object",
            "properties": {
                "short_description": {"type": "string", "description": "One line, under 160 characters."},
                "description": {"type": "string", "description": "What happened, the evidence, and what to check."},
                "urgency": {"type": "string", "enum": ["1", "2", "3"]},
            },
            "required": ["short_description", "description"],
        },
    },
}


def definitions() -> list[dict[str, Any]]:
    """Every tool in OpenAI function-calling form, for the copilot's model."""
    return [
        {
            "type": "function",
            "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props}},
        }
        for name, (_, desc, props) in TOOLS.items()
    ] + [INCIDENT_TOOL]
