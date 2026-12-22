"""FinOps: budgets, the month-end forecast and unusual spend.

- **Forecast**: the AI ledger so far this month, projected to the month end.
  Seats are a fixed cost for the month; everything else runs at the rate so
  far (month to date ÷ the share of the month that has passed).
- **Budgets**: a monthly amount for a cost centre, a use case, all AI spend,
  or anything ledger rules match (a workspace, person, key, agent, card
  vendor...). Each shows spent, forecast, and whether it will run over.
- **Unusual spend**: each day's spend per workspace, key, outside source and
  card vendor, compared with the 14 days before. A day well above its usual
  range (three standard deviations, at least double the average, and at
  least the minimum dollar change) is flagged.
"""

from __future__ import annotations

import fnmatch
import statistics
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import Budget, CostCentre, ExpenseCharge, PromptRecord, UsageRow, UsageSource, UseCase
from ..estate import catalog
from ..ledger import compute as ledger
from ..value import compute as value

SCOPES = {
    "total": "All AI spend",
    "cost_centre": "Cost centre",
    "use_case": "Use case",
    **ledger.MATCHES,
}
BASELINE_DAYS = 14
MIN_ANOMALY_USD = 25.0


def forecast(data: dict[str, Any], month: ledger.Month, now: datetime | None = None) -> dict[str, Any]:
    """Month to date and the month-end forecast for a ledger month."""
    elapsed = ledger.elapsed_fraction(month, now)
    total = data["totals"]["total_usd"]
    fixed = data["totals"].get("seats_usd", 0.0)
    return {
        "month_to_date_usd": round(total, 2),
        "forecast_usd": round(project(total, fixed, elapsed), 2),
        "elapsed": round(elapsed, 4),
        "days_left": max(0, (month.end - (now or datetime.now(UTC))).days) if elapsed < 1 else 0,
    }


def project(spent: float, fixed: float, elapsed: float) -> float:
    """The month's spend projected from how much of it has passed. Fixed costs count in
    full; the rest grows in step with the month.
    """
    if elapsed <= 0:
        return fixed
    if elapsed >= 1:
        return spent
    return fixed + (spent - fixed) / elapsed


def _matches(pattern: str, values: Any) -> bool:
    """Whether any of the values matches a wildcard pattern, case ignored."""
    p = pattern.lower()
    for v in (values,) if isinstance(values, str) else values or ():
        if v and fnmatch.fnmatchcase(str(v).lower(), p):
            return True
    return False


async def budgets(
    session: AsyncSession, month: ledger.Month, data: dict[str, Any], now: datetime | None = None
) -> list[dict[str, Any]]:
    """Every budget for the month with what was spent and the forecast, and its status:
    over, will exceed, near its alert threshold, or fine.
    """
    rows = (await session.scalars(select(Budget).order_by(Budget.name))).all()
    if not rows:
        return []
    elapsed = ledger.elapsed_fraction(month, now)
    centres = {c.id: c.name for c in (await session.scalars(select(CostCentre))).all()}
    cases: dict[str, dict[str, Any]] = {}
    if any(b.scope == "use_case" for b in rows):
        cases = {c["id"]: c for c in (await value.build(session, month))["use_cases"]}
    case_names = {c.id: c.name for c in (await session.scalars(select(UseCase))).all()}
    out = []
    for b in rows:
        if b.scope == "total":
            spent = data["totals"]["total_usd"]
            fixed = data["totals"].get("seats_usd", 0.0)
            label = "All AI spend"
        elif b.scope == "cost_centre":
            row = next((c for c in data["by_cost_centre"] if c["id"] == b.target), None)
            spent = row["total_usd"] if row else 0.0
            fixed = row["seats"] if row else 0.0
            label = centres.get(b.target, "Unallocated" if not b.target else b.target)
        elif b.scope == "use_case":
            c = cases.get(b.target) or {}
            spent = c.get("cost_usd", 0.0)
            fixed = (c.get("cost_by_category") or {}).get("seats", 0.0)
            label = case_names.get(b.target, b.target)
        else:
            hit = [x for x in data["lines"] if _matches(b.target, (x.get("_match") or {}).get(b.scope))]
            spent = sum(x["cost_usd"] for x in hit)
            fixed = sum(x["cost_usd"] for x in hit if x["category"] == "seats")
            label = f"{SCOPES.get(b.scope, b.scope)}: {b.target}"
        fc = project(spent, fixed, elapsed)
        used = spent / b.monthly_usd if b.monthly_usd else None
        projected = fc / b.monthly_usd if b.monthly_usd else None
        status = (
            "over"
            if used is not None and used >= 1
            else "will_exceed"
            if projected is not None and projected > 1
            else "near"
            if used is not None and used >= min(b.thresholds or [0.8])
            else "ok"
        )
        out.append(
            {
                "id": b.id,
                "name": b.name,
                "scope": b.scope,
                "target": b.target,
                "target_name": label,
                "monthly_usd": b.monthly_usd,
                "thresholds": b.thresholds or [],
                "alert_on_forecast": b.alert_on_forecast,
                "owner": b.owner,
                "spent_usd": round(spent, 2),
                "forecast_usd": round(fc, 2),
                "used": round(used, 4) if used is not None else None,
                "forecast_share": round(projected, 4) if projected is not None else None,
                "status": status,
                "alerted": (b.alerted or {}).get(month.key, []),
            }
        )
    return out


# ------------------------------------------------------------------ unusual spend
async def daily_spend(session: AsyncSession, first: date, last: date) -> dict[tuple[str, str], dict[str, float]]:
    """Spend per day for each workspace, gateway key, outside source and card vendor."""
    series: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    start = datetime(first.year, first.month, first.day, tzinfo=UTC)
    end = datetime(last.year, last.month, last.day, tzinfo=UTC) + timedelta(days=1)
    day = func.date(PromptRecord.received_at)
    q = (
        select(day, PromptRecord.workspace, PromptRecord.key_alias, func.coalesce(func.sum(PromptRecord.cost), 0.0))
        .where(PromptRecord.received_at >= start, PromptRecord.received_at < end)
        .group_by(day, PromptRecord.workspace, PromptRecord.key_alias)
    )
    for d, ws, key, cost in (await session.execute(q)).all():
        d = d.isoformat() if isinstance(d, date) else str(d)[:10]
        if ws:
            series[("workspace", ws)][d] += float(cost or 0)
        if key:
            series[("key", key)][d] += float(cost or 0)
    sources = {s.id: s.name for s in (await session.scalars(select(UsageSource))).all() if s.enabled}
    rows = (
        await session.execute(
            select(UsageRow.day, UsageRow.source_id, func.sum(UsageRow.cost_usd))
            .where(UsageRow.day >= first.isoformat(), UsageRow.day <= last.isoformat(), UsageRow.kind == "cost")
            .group_by(UsageRow.day, UsageRow.source_id)
        )
    ).all()
    billed = {(d, sid) for d, sid, _ in rows}
    for d, sid, cost in rows:
        if sid in sources:
            series[("outside_source", sources[sid])][d] += float(cost or 0)
    # Sources without a bill: their usage rows carry the cost
    for d, sid, cost in (
        await session.execute(
            select(UsageRow.day, UsageRow.source_id, func.sum(UsageRow.cost_usd))
            .where(UsageRow.day >= first.isoformat(), UsageRow.day <= last.isoformat(), UsageRow.kind == "usage")
            .group_by(UsageRow.day, UsageRow.source_id)
        )
    ).all():
        if sid in sources and (d, sid) not in billed:
            series[("outside_source", sources[sid])][d] += float(cost or 0)
    for d, app_id, cost in (
        await session.execute(
            select(ExpenseCharge.day, ExpenseCharge.app_id, func.sum(ExpenseCharge.amount))
            .where(
                ExpenseCharge.day >= first.isoformat(),
                ExpenseCharge.day <= last.isoformat(),
                ExpenseCharge.currency == "USD",
                ExpenseCharge.source_id.in_(list(sources)),
            )
            .group_by(ExpenseCharge.day, ExpenseCharge.app_id)
        )
    ).all():
        app = catalog.get(app_id)
        series[("expense_vendor", app.name if app else app_id)][d] += float(cost or 0)
    return series


async def anomalies(
    session: AsyncSession, today: date | None = None, min_usd: float = MIN_ANOMALY_USD, days: int = 7
) -> list[dict[str, Any]]:
    """Unusual days among the last `days` full days, newest first."""
    today = today or datetime.now(UTC).date()
    last = today - timedelta(days=1)
    first = last - timedelta(days=days - 1 + BASELINE_DAYS)
    series = await daily_spend(session, first, last)
    out = []
    for (kind, name), by_day in series.items():
        for i in range(days):
            d = last - timedelta(days=i)
            spent = by_day.get(d.isoformat(), 0.0)
            if spent < min_usd:
                continue
            base = [by_day.get((d - timedelta(days=k)).isoformat(), 0.0) for k in range(1, BASELINE_DAYS + 1)]
            mean = statistics.fmean(base)
            sd = statistics.pstdev(base)
            if spent - mean >= min_usd and spent >= 2 * mean and spent > mean + 3 * sd:
                out.append(
                    {
                        "day": d.isoformat(),
                        "match": kind,
                        "match_name": SCOPES.get(kind, kind),
                        "value": name,
                        "spent_usd": round(spent, 2),
                        "usual_usd": round(mean, 2),
                        "times": round(spent / mean, 1) if mean else None,
                    }
                )
    out.sort(key=lambda a: (a["day"], a["spent_usd"] - a["usual_usd"]), reverse=True)
    return out


async def overview(session: AsyncSession, month: ledger.Month, min_usd: float = MIN_ANOMALY_USD) -> dict[str, Any]:
    """The month's FinOps view: the forecast, spend by category, budgets and how many
    are at risk, and spending anomalies for the current month.
    """
    data = await ledger.build(session, month)
    bs = await budgets(session, month, data)
    current = month.key == datetime.now(UTC).strftime("%Y-%m")
    return {
        "month": month.key,
        "forecast": forecast(data, month),
        "by_category": {k: data["totals"].get(f"{k}_usd", 0.0) for k in ledger.CATEGORIES},
        "budgets": bs,
        "totals": {
            "budgeted_usd": round(sum(b["monthly_usd"] for b in bs if b["scope"] != "total"), 2),
            "at_risk": sum(1 for b in bs if b["status"] in ("over", "will_exceed")),
        },
        "anomalies": await anomalies(session, min_usd=min_usd) if current else [],
        "scopes": SCOPES,
        "min_anomaly_usd": min_usd,
    }
