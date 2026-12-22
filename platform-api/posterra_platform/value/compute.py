"""What AI bought: cost, outcomes and return per use case for a month.

A use case's cost is the AI ledger lines its rules match (the first use case
whose rules match a line gets it, in order). Its outcomes are counted one of
two ways:

- **manual**: counts people record on the Value page, or another system posts
  to ``POST /api/value/outcomes`` (a ServiceNow flow counting tickets an agent
  resolved, a CRM report of cases deflected);
- **requests**: the model calls on its ledger lines, for use cases where one
  call is one piece of work, such as a summarised document.

Value is outcomes times (the value of one outcome + the minutes it saves at
the hourly cost of the people whose time it saves). Return on investment is
(value - cost) / cost.
"""

from __future__ import annotations

import fnmatch
from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import UseCase, UseCaseOutcome
from ..ledger import compute as ledger

MEASURES = {"manual": "Recorded or posted counts", "requests": "Model calls"}
# What a use case can match ledger lines on (the ledger's own matches)
MATCHES = ledger.MATCHES


def _matches(rules: list[dict[str, Any]], attrs: dict[str, Any]) -> bool:
    """Whether any rule's wildcard pattern matches the attribute it looks at, case
    ignored.
    """
    for r in rules:
        values = attrs.get(r.get("match") or "") or ()
        pattern = str(r.get("pattern") or "").lower()
        for value in (values,) if isinstance(values, str) else values:
            if value and pattern and fnmatch.fnmatchcase(str(value).lower(), pattern):
                return True
    return False


def _ratio(a: float, b: float) -> float | None:
    """a over b, or None when b is 0."""
    return round(a / b, 4) if b else None


async def build(session: AsyncSession, month: ledger.Month) -> dict[str, Any]:
    """The month's use cases with their cost from the ledger, requests, outcomes, value
    and hours saved, the totals and return on spend, and the biggest costs not yet
    assigned to a use case. Return counts only spend whose use case has outcomes and
    a value set.
    """
    cases = (await session.scalars(select(UseCase).order_by(UseCase.position, UseCase.created_at))).all()
    data = await ledger.build(session, month)
    lines = data["lines"]
    cost: dict[str, float] = defaultdict(float)
    requests: dict[str, int] = defaultdict(int)
    by_category: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for line in lines:
        attrs = line.get("_match") or {}
        case = next((c for c in cases if _matches(c.rules or [], attrs)), None)
        cid = case.id if case else ""
        cost[cid] += line["cost_usd"]
        requests[cid] += int(line.get("requests") or 0)
        by_category[cid][line["category"]] += line["cost_usd"]

    recorded: dict[str, float] = defaultdict(float)
    rows = (
        await session.scalars(
            select(UseCaseOutcome).where(UseCaseOutcome.day >= month.first_day, UseCaseOutcome.day <= month.last_day)
        )
    ).all()
    for r in rows:
        recorded[r.use_case_id] += r.count

    out = []
    for c in cases:
        n = float(requests[c.id]) if c.measure == "requests" else recorded[c.id]
        per = (c.value_per_outcome_usd or 0) + (c.minutes_saved_per_outcome or 0) / 60 * (c.hourly_cost_usd or 0)
        value = n * per
        spent = cost[c.id]
        out.append(
            {
                "id": c.id,
                "name": c.name,
                "description": c.description,
                "owner": c.owner,
                "outcome_name": c.outcome_name,
                "measure": c.measure,
                "value_per_outcome_usd": c.value_per_outcome_usd,
                "minutes_saved_per_outcome": c.minutes_saved_per_outcome,
                "hourly_cost_usd": c.hourly_cost_usd,
                "rules": c.rules or [],
                "cost_usd": round(spent, 2),
                "cost_by_category": {k: round(v, 2) for k, v in by_category[c.id].items()},
                "outcomes": round(n, 2),
                "cost_per_outcome_usd": round(spent / n, 4) if n else None,
                "value_usd": round(value, 2),
                "hours_saved": round(n * (c.minutes_saved_per_outcome or 0) / 60, 1),
                "roi": _ratio(value - spent, spent),
                "has_value": per > 0,
            }
        )
    total_cost = sum(cost.values())
    assigned = sum(c["cost_usd"] for c in out)
    value = sum(c["value_usd"] for c in out)
    measured_cost = sum(c["cost_usd"] for c in out if c["has_value"] and c["outcomes"])
    return {
        "month": month.key,
        "period": data["period"],
        "use_cases": out,
        "totals": {
            "ai_cost_usd": round(total_cost, 2),
            "assigned_usd": round(assigned, 2),
            "unassigned_usd": round(total_cost - assigned, 2),
            "assigned_share": _ratio(assigned, total_cost),
            "value_usd": round(value, 2),
            "hours_saved": round(sum(c["hours_saved"] for c in out), 1),
            # Return on the spend that has outcomes and a value set, so use
            # cases still being measured don't drag it down or flatter it
            "roi": _ratio(value - measured_cost, measured_cost),
            "measured_cost_usd": round(measured_cost, 2),
        },
        "unassigned_top": _unassigned(lines, cases),
        "matches": MATCHES,
        "measures": MEASURES,
    }


def _unassigned(lines: list[dict[str, Any]], cases: list[UseCase]) -> list[dict[str, Any]]:
    """The biggest costs no use case covers, by agent, workspace, key or vendor, to start a rule from."""
    sums: dict[tuple[str, str], float] = defaultdict(float)
    for line in lines:
        attrs = line.get("_match") or {}
        if any(_matches(c.rules or [], attrs) for c in cases):
            continue
        for k in ("agent", "workspace", "key", "expense_vendor", "seat_plan", "outside_principal"):
            v = attrs.get(k)
            if isinstance(v, str) and v:
                sums[(k, v)] += line["cost_usd"]
                break
    top = sorted(sums.items(), key=lambda kv: -kv[1])[:8]
    return [{"match": k, "value": v, "cost_usd": round(c, 2)} for (k, v), c in top if c > 0]
