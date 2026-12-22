"""AIOps: how agents and models are running, and health targets.

Two sources:

- **Agent runs**, from OpenTelemetry traces agents send to an OpenTelemetry
  usage source (usage/otlp.py `runs`). One trace is one run: how long it took,
  whether it failed, its model and tool calls, tokens and cost.
- **Gateway calls**, from the prompt record: every call through Posterra, with
  its latency, status and cost, by agent, alias, key and workspace.

Health targets (service level objectives) hold an error rate, p95 latency or
cost per run within a rolling window. The router checks them every 5 minutes
and alerts on breach and recovery (routers/aiops.py).
"""

from __future__ import annotations

import fnmatch
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import AgentRun, Alias, HealthTarget, InventoryAgent, PromptRecord

SCOPES = {
    "all": "Everything",
    "agent": "Agent",
    "alias": "Model alias",
    "key": "Gateway key",
    "workspace": "Workspace",
}
METRICS = {
    "error_rate": "Error rate",
    "p95_ms": "p95 latency",
    "cost_per_run_usd": "Cost per run",
}
GATEWAY_COLUMNS = {
    "agent": PromptRecord.agent_name,
    "alias": PromptRecord.model_alias,
    "key": PromptRecord.key_alias,
    "workspace": PromptRecord.workspace,
}
MAX_ROWS = 200_000


def pct(values: list[float], p: float) -> float | None:
    """The p-th percentile (0 to 1) of the values, or None with none."""
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, int(p * len(values)))]


def _ms(a: datetime | None, b: datetime | None) -> float | None:
    """Milliseconds from a to b, or None if either is missing."""
    if a is None or b is None:
        return None
    return max(0.0, (b - a).total_seconds() * 1000)


def _match(pattern: str, value: str) -> bool:
    """Whether a value matches a wildcard pattern, case ignored."""
    return bool(value) and fnmatch.fnmatchcase(value.lower(), pattern.lower())


def _as_utc(d: datetime) -> datetime:
    """The datetime in UTC when it has no time zone, as SQLite returns them."""
    return d if d.tzinfo else d.replace(tzinfo=UTC)


# ------------------------------------------------------------------ storing runs
async def store_runs(session: AsyncSession, source_id: str, runs: list[dict[str, Any]]) -> int:
    """Add runs from an export, merging spans of a trace that arrived earlier."""
    if not runs:
        return 0
    ids = [r["trace_id"] for r in runs]
    existing = {
        r.trace_id: r
        for r in (
            await session.scalars(select(AgentRun).where(AgentRun.source_id == source_id, AgentRun.trace_id.in_(ids)))
        ).all()
    }
    for r in runs:
        start = datetime.fromtimestamp(r["start"] / 1e9, UTC) if r["start"] else datetime.now(UTC)
        end = datetime.fromtimestamp(r["end"] / 1e9, UTC) if r["end"] else start
        row = existing.get(r["trace_id"])
        if row is None:
            row = AgentRun(source_id=source_id, trace_id=r["trace_id"], started_at=start, ended_at=end, models=[])
            for k in ("spans", "model_calls", "tool_calls", "failed_calls", "input_tokens", "output_tokens"):
                setattr(row, k, 0)
            row.cost_usd, row.status, row.error, row.agent, row.agent_id = 0.0, "ok", "", "", ""
            session.add(row)
            existing[r["trace_id"]] = row
        else:
            start = min(start, _as_utc(row.started_at))
            end = max(end, _as_utc(row.ended_at))
        row.started_at, row.ended_at = start, end
        row.duration_ms = int((end - start).total_seconds() * 1000)
        for k in ("spans", "model_calls", "tool_calls", "failed_calls", "input_tokens", "output_tokens"):
            setattr(row, k, (getattr(row, k) or 0) + r[k])
        row.cost_usd = (row.cost_usd or 0.0) + r["cost_usd"]
        # A span naming the agent wins over the service name another batch used
        if r["agent"] and (r["named"] or not row.agent):
            row.agent = r["agent"]
        row.agent_id = row.agent_id or r["agent_id"]
        if r["status"] == "error":
            row.status, row.error = "error", row.error or r["error"]
        row.models = list(dict.fromkeys([*(row.models or []), *r["models"]]))[:20]
    return len(runs)


# ------------------------------------------------------------------ measuring
def _stats(
    durations: list[float], total: int, errors: int, cost: float, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Count, errors, error rate, p50 and p95 duration and cost for a group of runs or
    calls.
    """
    p50, p95 = pct(durations, 0.5), pct(durations, 0.95)
    return {
        "count": total,
        "errors": errors,
        "error_rate": round(errors / total, 4) if total else None,
        "p50_ms": round(p50) if p50 is not None else None,
        "p95_ms": round(p95) if p95 is not None else None,
        "cost_usd": round(cost, 4),
        "cost_per_run_usd": round(cost / total, 4) if total else None,
        **(extra or {}),
    }


async def run_stats(session: AsyncSession, since: datetime, agent: str = "") -> dict[str, dict[str, Any]]:
    """Per agent, from traced runs."""
    q = select(AgentRun).where(AgentRun.started_at >= since).limit(MAX_ROWS)
    groups: dict[str, list[AgentRun]] = defaultdict(list)
    for r in (await session.scalars(q)).all():
        if agent and not _match(agent, r.agent):
            continue
        groups[r.agent].append(r)
    out = {}
    for name, rs in groups.items():
        out[name] = _stats(
            [float(r.duration_ms) for r in rs],
            len(rs),
            sum(r.status == "error" for r in rs),
            sum(r.cost_usd for r in rs),
            {
                "model_calls": sum(r.model_calls for r in rs),
                "tool_calls": sum(r.tool_calls for r in rs),
                "failed_calls": sum(r.failed_calls for r in rs),
                "last_run": max(_as_utc(r.started_at) for r in rs).isoformat(),
            },
        )
    return out


async def call_stats(
    session: AsyncSession, since: datetime, by: str | None, pattern: str = ""
) -> dict[str, dict[str, Any]]:
    """Gateway calls grouped by agent, alias, key or workspace (or all together when by is None)."""
    col = GATEWAY_COLUMNS[by] if by else PromptRecord.model_alias
    q = (
        select(col, PromptRecord.status, PromptRecord.started_at, PromptRecord.ended_at, PromptRecord.cost)
        .where(PromptRecord.received_at >= since)
        .limit(MAX_ROWS)
    )
    groups: dict[str, list[tuple[str, float | None, float]]] = defaultdict(list)
    for value, status, a, b, cost in (await session.execute(q)).all():
        value = value or ""
        if by and pattern and not _match(pattern, value):
            continue
        groups[value if by else ""].append((status, _ms(a, b), float(cost or 0)))
    return {
        k: _stats(
            [d for _, d, _ in rows if d is not None],
            len(rows),
            sum(s == "failed" for s, _, _ in rows),
            sum(c for _, _, c in rows),
        )
        for k, rows in groups.items()
    }


def _combine(parts: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Several groups' stats as one (percentiles from the largest group, an approximation)."""
    parts = [p for p in parts if p["count"]]
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    total = sum(p["count"] for p in parts)
    errors = sum(p["errors"] for p in parts)
    cost = sum(p["cost_usd"] for p in parts)
    p95 = max((p["p95_ms"] for p in parts if p["p95_ms"] is not None), default=None)
    return {
        "count": total,
        "errors": errors,
        "error_rate": round(errors / total, 4),
        "p50_ms": None,
        "p95_ms": p95,
        "cost_usd": round(cost, 4),
        "cost_per_run_usd": round(cost / total, 4),
    }


async def measure(session: AsyncSession, t: HealthTarget, now: datetime | None = None) -> dict[str, Any] | None:
    """The stats a target is judged on, over its window. Agents are judged on
    their traced runs when they send traces, else on their gateway calls."""
    since = (now or datetime.now(UTC)) - timedelta(minutes=t.window_minutes)
    if t.scope == "agent":
        runs = await run_stats(session, since, t.target)
        if runs:
            return _combine(list(runs.values()))
        return _combine(list((await call_stats(session, since, "agent", t.target)).values()))
    if t.scope == "all":
        return (await call_stats(session, since, None)).get("")
    return _combine(list((await call_stats(session, since, t.scope, t.target)).values()))


def verdict(t: HealthTarget, stats: dict[str, Any] | None) -> tuple[str, float | None]:
    """ok | breached | no_data, and the measured value."""
    if not stats or stats["count"] < max(1, t.min_volume):
        return "no_data", (stats or {}).get(t.metric)
    value = stats.get(t.metric)
    if value is None:
        return "no_data", None
    return ("breached" if value > t.threshold else "ok"), value


def target_out(t: HealthTarget) -> dict[str, Any]:
    """A health target as the console shows it."""
    return {
        "id": t.id,
        "name": t.name,
        "scope": t.scope,
        "target": t.target,
        "metric": t.metric,
        "threshold": t.threshold,
        "window_minutes": t.window_minutes,
        "min_volume": t.min_volume,
        "enabled": t.enabled,
        "owner": t.owner,
        "state": t.state,
        "state_since": t.state_since.isoformat() if t.state_since else None,
        "last_value": t.last_value,
        "checked_at": t.checked_at.isoformat() if t.checked_at else None,
    }


# ------------------------------------------------------------------ overview
async def overview(session: AsyncSession, hours: int = 24, now: datetime | None = None) -> dict[str, Any]:
    """Reliability over the last few hours: totals and an hourly series, stats by agent
    and by alias, recent failed runs, and each health target with its scope and how
    it is doing.
    """
    now = now or datetime.now(UTC)
    since = now - timedelta(hours=hours)
    runs = await run_stats(session, since)
    by_agent = await call_stats(session, since, "agent")
    by_alias = await call_stats(session, since, "alias")
    overall = (await call_stats(session, since, None)).get("")
    owners = {a.name: a.owner for a in (await session.scalars(select(InventoryAgent))).all()}

    agents = []
    for name in sorted(set(runs) | {k for k in by_agent if k}):
        r, g = runs.get(name), by_agent.get(name)
        agents.append(
            {
                "agent": name,
                "owner": owners.get(name, ""),
                "traced": r is not None,
                "runs": r,
                "calls": g,
            }
        )
    agents.sort(key=lambda a: -((a["runs"] or a["calls"] or {}).get("count") or 0))

    aliases = []
    for a in (await session.scalars(select(Alias).where(Alias.type == "chat").order_by(Alias.name))).all():
        s = by_alias.get(a.name)
        aliases.append({"alias": a.name, "fallbacks": a.fallbacks or [], "calls": s})
    no_fallback = [a for a in aliases if not a["fallbacks"] and a["calls"] and a["calls"]["count"]]

    # Calls and failures per hour, gateway and traced runs together
    series: dict[str, dict[str, float]] = defaultdict(lambda: {"calls": 0, "failed": 0, "runs": 0, "failed_runs": 0})
    for received, status in (
        await session.execute(
            select(PromptRecord.received_at, PromptRecord.status)
            .where(PromptRecord.received_at >= since)
            .limit(MAX_ROWS)
        )
    ).all():
        h = _as_utc(received).strftime("%Y-%m-%dT%H:00")
        series[h]["calls"] += 1
        series[h]["failed"] += status == "failed"
    failed_runs = []
    for r in (
        await session.scalars(
            select(AgentRun).where(AgentRun.started_at >= since).order_by(AgentRun.started_at.desc()).limit(MAX_ROWS)
        )
    ).all():
        h = _as_utc(r.started_at).strftime("%Y-%m-%dT%H:00")
        series[h]["runs"] += 1
        if r.status == "error":
            series[h]["failed_runs"] += 1
            if len(failed_runs) < 20:
                failed_runs.append(
                    {
                        "trace_id": r.trace_id,
                        "agent": r.agent,
                        "at": _as_utc(r.started_at).isoformat(),
                        "duration_ms": r.duration_ms,
                        "error": r.error[:300],
                        "model_calls": r.model_calls,
                        "tool_calls": r.tool_calls,
                        "failed_calls": r.failed_calls,
                    }
                )
    hours_list = [(since + timedelta(hours=i + 1)).strftime("%Y-%m-%dT%H:00") for i in range(hours)]
    targets = [target_out(t) for t in (await session.scalars(select(HealthTarget).order_by(HealthTarget.name))).all()]
    all_runs = _combine(list(runs.values()))
    return {
        "hours": hours,
        "totals": {
            "runs": all_runs,
            "calls": overall,
            "agents": len(agents),
            "traced_agents": len(runs),
            "targets_breached": sum(t["state"] == "breached" and t["enabled"] for t in targets),
            "aliases_without_fallback": len(no_fallback),
        },
        "by_hour": [
            {"hour": h, **series.get(h, {"calls": 0, "failed": 0, "runs": 0, "failed_runs": 0})} for h in hours_list
        ],
        "agents": agents,
        "aliases": aliases,
        "failed_runs": failed_runs,
        "targets": targets,
        "scopes": SCOPES,
        "metrics": METRICS,
    }
