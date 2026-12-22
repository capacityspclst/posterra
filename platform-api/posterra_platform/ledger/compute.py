"""Build one month's AI ledger.

Each line is one cost: who incurred it, what for, how much, and the cost
centre it's charged to. Lines come from:

- **gateway**: calls through Posterra to cloud providers, at the cost the gateway
  recorded (the prompt record);
- **gpu**: calls through Posterra to local models (Ollama, vLLM), charged at each
  model server's monthly cost divided by the tokens it served that month;
- **outside**: usage outside Posterra (AI usage sources). A provider's billed
  cost is shared out over its API keys by their tokens;
- **seats**: per-seat subscriptions, prorated over the days they ran;
- **expenses**: AI vendors paid on corporate cards or claimed on expense
  reports (Concur, Ramp, Brex, statement imports), in US dollars.

Capacity nobody used (a GPU server that served nothing, seats nobody used) is
reported separately so it stays visible instead of being spread thin.
"""

from __future__ import annotations

import calendar
import fnmatch
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import (
    CostCentre,
    CostRule,
    ExpenseCharge,
    GpuCost,
    LedgerInvoice,
    Model,
    ModelServer,
    PromptRecord,
    SeatPlan,
    UsageRow,
    UsageSource,
)
from ..estate import catalog
from ..usage.store import _provider

MATCHES = {
    "workspace": "Workspace",
    "user": "Person",
    "key": "Gateway key",
    "agent": "Agent",
    "outside_principal": "Key, user or app outside Posterra",
    "outside_source": "AI usage source",
    "seat_plan": "Seat plan",
    "expense_vendor": "AI vendor on cards and expenses",
}
CATEGORIES = ("gateway", "gpu", "outside", "seats", "expenses")


@dataclass(frozen=True)
class Month:
    """A calendar month in UTC: its YYYY-MM key, first instant, the first instant of
    the next month, and its length in days.
    """

    key: str  # YYYY-MM
    start: datetime
    end: datetime  # first instant of the next month
    days: int

    @property
    def first_day(self) -> str:
        """The first day as YYYY-MM-DD."""
        return self.start.strftime("%Y-%m-%d")

    @property
    def last_day(self) -> str:
        """The last day as YYYY-MM-DD."""
        return (self.end - timedelta(days=1)).strftime("%Y-%m-%d")


def parse_month(value: str | None) -> Month:
    """The month for a YYYY-MM string, or the current month when none is given. Raises
    ValueError for anything else.
    """
    if value:
        try:
            y, m = (int(x) for x in value.split("-", 1))
            start = datetime(y, m, 1, tzinfo=UTC)
        except ValueError as exc:
            raise ValueError("Give the month as YYYY-MM.") from exc
    else:
        today = datetime.now(UTC)
        start = datetime(today.year, today.month, 1, tzinfo=UTC)
    days = calendar.monthrange(start.year, start.month)[1]
    return Month(start.strftime("%Y-%m"), start, start + timedelta(days=days), days)


def elapsed_fraction(month: Month, now: datetime | None = None) -> float:
    """How much of the month has passed: 1 for past months, 0 for future ones."""
    now = now or datetime.now(UTC)
    if now >= month.end:
        return 1.0
    if now <= month.start:
        return 0.0
    return (now - month.start).total_seconds() / (month.end - month.start).total_seconds()


def _day(value: str) -> date | None:
    """The date at the start of an ISO string, or None if it isn't one."""
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None


def seat_fraction(plan: SeatPlan, month: Month) -> float:
    """The share of the month the plan ran (a whole month if it ran throughout)."""
    first, last = month.start.date(), (month.end - timedelta(days=1)).date()
    a = max(first, _day(plan.starts_on) or first)
    b = min(last, _day(plan.ends_on) or last)
    return max(0, (b - a).days + 1) / month.days


class Rules:
    """The cost rules whose cost centre still exists, in the order they are checked."""

    def __init__(self, rules: list[CostRule], centres: dict[str, CostCentre]):
        self.rules = sorted((r for r in rules if r.cost_centre_id in centres), key=lambda r: (r.position, r.created_at))

    def match(self, attrs: dict[str, Any]) -> CostRule | None:
        """The first rule whose pattern matches the attribute it looks at (case
        ignored, wildcards allowed), or None.
        """
        for r in self.rules:
            values = attrs.get(r.match) or ()
            for value in (values,) if isinstance(values, str) else values:
                if value and fnmatch.fnmatchcase(value.lower(), r.pattern.lower()):
                    return r
        return None


def _model_server(model: str, served: list[tuple[str, str]]) -> str:
    """The model server whose served name this gateway model is (ollama/qwen3:8b -> qwen3:8b)."""
    m = model.lower()
    for name, server in served:
        n = name.lower()
        if m == n or m.endswith("/" + n):
            return server
    return ""


async def build(session: AsyncSession, month: Month, now: datetime | None = None) -> dict[str, Any]:
    """The AI ledger for a month: every cost line (gateway calls, GPU time, outside
    tools, seats and expenses), each charged to a cost centre, then summarised and
    reconciled against the invoices entered.
    """
    centres = {c.id: c for c in (await session.scalars(select(CostCentre))).all()}
    rules = Rules(list((await session.scalars(select(CostRule))).all()), centres)
    lines: list[dict[str, Any]] = []

    def charge(line: dict[str, Any], attrs: dict[str, Any], direct: str = "") -> None:
        """Charge a line to a cost centre: the one given directly if it exists,
        otherwise the first matching rule's.
        """
        rule = None if direct in centres else rules.match(attrs)
        line["cost_centre"] = direct if direct in centres else (rule.cost_centre_id if rule else "")
        line["rule"] = rule.id if rule else ""
        line["cost_usd"] = round(line["cost_usd"], 6)
        # What rules match on, for use cases (value/compute.py); not returned by the API
        line["_match"] = attrs
        lines.append(line)

    # ---------------------------------------------------------------- gateway
    tokens = PromptRecord.prompt_tokens + PromptRecord.completion_tokens
    q = (
        select(
            PromptRecord.workspace,
            PromptRecord.user,
            PromptRecord.key_alias,
            PromptRecord.agent_name,
            PromptRecord.provider,
            PromptRecord.model,
            func.count(),
            func.coalesce(func.sum(tokens), 0),
            func.coalesce(func.sum(PromptRecord.cost), 0.0),
        )
        .where(PromptRecord.received_at >= month.start, PromptRecord.received_at < month.end)
        .group_by(
            PromptRecord.workspace,
            PromptRecord.user,
            PromptRecord.key_alias,
            PromptRecord.agent_name,
            PromptRecord.provider,
            PromptRecord.model,
        )
    )
    gateway = (await session.execute(q)).all()
    remaining_gateway_cost: dict[str, float] = defaultdict(float)
    local: list[tuple[dict[str, Any], dict[str, str]]] = []
    for ws, user, key, agent, provider, model, n, toks, cost in gateway:
        prov = _provider(provider)
        attrs = {"workspace": ws, "user": user, "key": key, "agent": agent}
        line = {
            "category": "gateway",
            "service": "Posterra gateway",
            "provider": prov,
            "model": model,
            "who": user or key or agent or "",
            "user": user,
            "workspace": ws,
            "agent": agent,
            "key": key,
            "requests": int(n),
            "quantity": int(toks),
            "unit": "tokens",
            "cost_usd": float(cost),
        }
        if prov == "local":
            line["category"] = "gpu"
            line["service"] = "Local models"
            local.append((line, attrs))
        else:
            remaining_gateway_cost[prov] += float(cost)
            charge(line, attrs)

    # ---------------------------------------------------------------- GPU
    accrued = elapsed_fraction(month, now)
    servers = {s.id: s for s in (await session.scalars(select(ModelServer))).all()}
    costs = {g.server_id: g for g in (await session.scalars(select(GpuCost))).all() if g.server_id in servers}
    served = [(m.served_name, m.server_id) for m in (await session.scalars(select(Model))).all()]
    server_cost = {sid: g.monthly_usd * accrued for sid, g in costs.items() if g.monthly_usd > 0}
    pool = sum(server_cost.values())
    matched: dict[str, int] = defaultdict(int)
    unmatched = 0
    for line, _ in local:
        sid = _model_server(line["model"], served)
        line["gpu_server"] = sid if sid in server_cost else ""
        if line["gpu_server"]:
            matched[sid] += line["quantity"]
        else:
            unmatched += line["quantity"]
    # Tokens from local models Posterra can't tie to a server share the pool by cost.
    served_tokens = {sid: matched[sid] + (unmatched * c / pool if pool else 0) for sid, c in server_cost.items()}
    rate = {sid: (server_cost[sid] / t if t else 0.0) for sid, t in served_tokens.items()}
    for line, attrs in local:
        sid = line["gpu_server"]
        if sid:
            line["cost_usd"] = line["quantity"] * rate[sid]
        elif pool:
            line["cost_usd"] = sum(line["quantity"] * c / pool * rate[s] for s, c in server_cost.items())
        else:
            line["cost_usd"] = 0.0
        charge(line, attrs)
    gpu = []
    for sid, c in server_cost.items():
        t = served_tokens[sid]
        gpu.append(
            {
                "server_id": sid,
                "server": servers[sid].name,
                "monthly_usd": costs[sid].monthly_usd,
                "accrued_usd": round(c, 2),
                "tokens": round(t),
                "usd_per_million_tokens": round(c / t * 1e6, 4) if t else None,
            }
        )
        if not t and c:
            charge(
                {
                    "category": "gpu",
                    "service": "Local models",
                    "provider": "local",
                    "model": "",
                    "who": "",
                    "description": f"Idle GPU capacity: {servers[sid].name}",
                    "idle": True,
                    "gpu_server": sid,
                    "requests": 0,
                    "quantity": 0,
                    "unit": "tokens",
                    "cost_usd": c,
                },
                {},
            )

    # ---------------------------------------------------------------- outside
    sources = {s.id: s for s in (await session.scalars(select(UsageSource))).all() if s.enabled}
    rows = (
        await session.scalars(select(UsageRow).where(UsageRow.day >= month.first_day, UsageRow.day <= month.last_day))
    ).all()
    by_source: dict[str, list[UsageRow]] = defaultdict(list)
    for r in rows:
        if r.source_id in sources:
            by_source[r.source_id].append(r)
    for sid, rs in sorted(by_source.items()):
        src = sources[sid]
        usage: dict[tuple[str, str, str], dict[str, float]] = defaultdict(
            lambda: {"tokens": 0, "requests": 0, "cost": 0.0}
        )
        for r in rs:
            if r.kind == "usage":
                u = usage[(r.principal, _provider(r.provider), r.model)]
                u["tokens"] += r.input_tokens + r.output_tokens
                u["requests"] += r.requests
                u["cost"] += r.cost_usd
        billed = [r for r in rs if r.kind == "cost"]
        if billed:
            total = sum(r.cost_usd for r in billed)
            prov = _provider(billed[0].provider)
            if src.kind == prov and prov in ("openai", "anthropic") and (src.config or {}).get("includes_posterra"):
                # Apply each provider's monthly gateway cost at most once.
                # Credits are preserved and do not consume the deduction.
                deduction = min(max(total, 0.0), max(remaining_gateway_cost[prov], 0.0))
                total -= deduction
                remaining_gateway_cost[prov] -= deduction
            all_tokens = sum(u["tokens"] for u in usage.values())
            for u in usage.values():
                u["cost"] = total * u["tokens"] / all_tokens if all_tokens else 0.0
            if not all_tokens and total:
                usage[("", prov, "")] = {"tokens": 0, "requests": 0, "cost": total}
        for (principal, prov, model), u in usage.items():
            charge(
                {
                    "category": "outside",
                    "service": src.name,
                    "source_id": sid,
                    "provider": prov,
                    "model": model,
                    "who": principal,
                    "requests": int(u["requests"]),
                    "quantity": int(u["tokens"]),
                    "unit": "tokens",
                    "cost_usd": u["cost"],
                },
                {"outside_principal": principal, "outside_source": (src.name, sid)},
            )

    # ---------------------------------------------------------------- seats
    seats = []
    for p in (await session.scalars(select(SeatPlan).order_by(SeatPlan.name))).all():
        f = seat_fraction(p, month)
        if f <= 0:
            continue
        cost = p.seats * p.price_per_seat_usd * f
        idle = max(0, p.seats - p.active_seats) if p.active_seats is not None else None
        line = {
            "category": "seats",
            "service": p.name,
            "seat_plan_id": p.id,
            "provider": _provider(p.vendor) if p.vendor else "",
            "vendor": p.vendor,
            "model": "",
            "who": "",
            "requests": 0,
            "quantity": p.seats,
            "unit": "seats",
            "cost_usd": cost,
        }
        charge(line, {"seat_plan": p.name}, p.cost_centre_id)
        seats.append(
            {
                "id": p.id,
                "name": p.name,
                "vendor": p.vendor,
                "estate_app_id": p.estate_app_id,
                "seats": p.seats,
                "active_seats": p.active_seats,
                "idle_seats": idle,
                "price_per_seat_usd": p.price_per_seat_usd,
                "cost_usd": round(cost, 2),
                "idle_cost_usd": round(idle * p.price_per_seat_usd * f, 2) if idle is not None else None,
                "cost_centre": line["cost_centre"],
                "starts_on": p.starts_on,
                "ends_on": p.ends_on,
                "notes": p.notes,
            }
        )

    # ---------------------------------------------------------------- expenses
    charges = (
        await session.scalars(
            select(ExpenseCharge).where(ExpenseCharge.day >= month.first_day, ExpenseCharge.day <= month.last_day)
        )
    ).all()
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for c in charges:
        if c.source_id not in sources or c.currency != "USD":
            continue
        g = grouped.setdefault((c.source_id, c.employee, c.app_id), {"n": 0, "cost": 0.0, "provider": c.provider})
        g["n"] += 1
        g["cost"] += c.amount
    for (sid, who, app_id), g in grouped.items():
        src = sources[sid]
        app = catalog.get(app_id)
        vendor = app.name if app else app_id
        charge(
            {
                "category": "expenses",
                "service": src.name,
                "source_id": sid,
                "provider": _provider(g["provider"]) if g["provider"] else "",
                "vendor": app.vendor if app else "",
                "app": vendor,
                "model": "",
                "who": who,
                "requests": 0,
                "quantity": g["n"],
                "unit": "charges",
                "cost_usd": g["cost"],
                "description": f"{vendor} paid on {src.name}: {g['n']} charge{'s' if g['n'] != 1 else ''}",
            },
            {"user": who, "outside_principal": who, "outside_source": (src.name, sid), "expense_vendor": vendor},
        )

    return _summarise(month, lines, centres, gpu, seats, await _reconcile(session, month, lines))


async def _reconcile(session: AsyncSession, month: Month, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Invoices against what Posterra measured for the same vendor and month."""
    invoices = (
        await session.scalars(
            select(LedgerInvoice).where(LedgerInvoice.month == month.key).order_by(LedgerInvoice.vendor)
        )
    ).all()
    measured: dict[str, float] = defaultdict(float)
    for line in lines:
        if line["category"] in ("gateway", "outside", "seats") and line["provider"]:
            measured[line["provider"]] += line["cost_usd"]
    by_vendor: dict[str, list[LedgerInvoice]] = defaultdict(list)
    for inv in invoices:
        by_vendor[_provider(inv.vendor)].append(inv)
    out = []
    for vendor, invs in sorted(by_vendor.items()):
        billed = sum(i.amount_usd for i in invs)
        m = measured.get(vendor, 0.0)
        out.append(
            {
                "vendor": vendor,
                "invoices": [
                    {
                        "id": i.id,
                        "vendor": i.vendor,
                        "amount_usd": i.amount_usd,
                        "reference": i.reference,
                        "notes": i.notes,
                    }
                    for i in invs
                ],
                "invoiced_usd": round(billed, 2),
                "measured_usd": round(m, 2),
                "difference_usd": round(billed - m, 2),
                "difference_pct": round((billed - m) / billed, 4) if billed else None,
            }
        )
    return out


def _summarise(
    month: Month,
    lines: list[dict[str, Any]],
    centres: dict[str, CostCentre],
    gpu: list[dict[str, Any]],
    seats: list[dict[str, Any]],
    reconciliation: list[dict[str, Any]],
) -> dict[str, Any]:
    """Totals by category and by cost centre, the cost per million tokens, GPU and seat
    details and the reconciliation, as the ledger API returns them.
    """
    by_centre: dict[str, dict[str, Any]] = {}
    totals = {c: 0.0 for c in CATEGORIES}
    tokens = {c: 0 for c in ("gateway", "gpu", "outside")}
    for line in lines:
        cat = line["category"]
        totals[cat] += line["cost_usd"]
        if cat in tokens:
            tokens[cat] += line["quantity"]
        cid = line["cost_centre"]
        c = centres.get(cid)
        row = by_centre.setdefault(
            cid,
            {
                "id": cid,
                "name": c.name if c else "Unallocated",
                "code": c.code if c else "",
                "owner": c.owner if c else "",
                **{k: 0.0 for k in CATEGORIES},
                "total_usd": 0.0,
            },
        )
        row[cat] += line["cost_usd"]
        row["total_usd"] += line["cost_usd"]
    for cid, c in centres.items():
        by_centre.setdefault(
            cid,
            {
                "id": cid,
                "name": c.name,
                "code": c.code,
                "owner": c.owner,
                **{k: 0.0 for k in CATEGORIES},
                "total_usd": 0.0,
            },
        )
    rows = [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items()} for r in by_centre.values()]
    rows.sort(key=lambda r: (r["id"] == "", -r["total_usd"], r["name"]))
    total = sum(totals.values())
    unallocated = by_centre.get("", {}).get("total_usd", 0.0)

    def per_m(cost: float, toks: int) -> float | None:
        """The cost per million tokens, or None with no tokens."""
        return round(cost / toks * 1e6, 4) if toks else None

    return {
        "month": month.key,
        "period": {"from": month.first_day, "to": month.last_day},
        "totals": {
            "total_usd": round(total, 2),
            **{f"{k}_usd": round(v, 2) for k, v in totals.items()},
            "unallocated_usd": round(unallocated, 2),
            "allocated_share": round(1 - unallocated / total, 4) if total else None,
            "idle_seats_usd": round(sum(s["idle_cost_usd"] or 0 for s in seats), 2),
            "idle_gpu_usd": round(sum(x["cost_usd"] for x in lines if x.get("idle")), 2),
        },
        "unit_costs": {
            "gateway_cloud_per_million_tokens": per_m(totals["gateway"], tokens["gateway"]),
            "local_per_million_tokens": per_m(
                totals["gpu"] - sum(x["cost_usd"] for x in lines if x.get("idle")), tokens["gpu"]
            ),
            "outside_per_million_tokens": per_m(totals["outside"], tokens["outside"]),
        },
        "by_cost_centre": rows,
        "gpu": gpu,
        "seats": seats,
        "reconciliation": reconciliation,
        "lines": sorted(lines, key=lambda x: -x["cost_usd"]),
    }
