"""Keep AI charges from card and expense systems, and summarise them."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import ExpenseCharge, PromptRecord, UsageSource
from ..estate import catalog
from ..estate import store as estate_store


async def save(session: AsyncSession, source: UsageSource, charges: list[dict[str, Any]], first_day: str = "") -> int:
    """Add or update charges by the system's id. A pull reports the whole window,
    so lines that disappeared from it (deleted or refunded away) go too."""
    existing = {
        c.external_id: c
        for c in (await session.scalars(select(ExpenseCharge).where(ExpenseCharge.source_id == source.id))).all()
    }
    ids = set()
    for c in charges:
        if not c.get("external_id") or not c.get("day"):
            continue
        ids.add(c["external_id"])
        row = existing.get(c["external_id"])
        if row is None:
            row = ExpenseCharge(source_id=source.id, **c)
            session.add(row)
            existing[c["external_id"]] = row
        else:
            for k, v in c.items():
                setattr(row, k, v)
    if first_day:
        gone = [x.id for x in existing.values() if x.day >= first_day and x.external_id not in ids and x.id]
        if gone:
            await session.execute(delete(ExpenseCharge).where(ExpenseCharge.id.in_(gone)))
    await session.flush()
    await _to_estate(session, source, [c for c in charges if c.get("employee")])
    return len(ids)


async def _to_estate(session: AsyncSession, source: UsageSource, charges: list[dict[str, Any]]) -> None:
    """A person paying an AI vendor is a person using that app: show it in AI estate."""
    obs = []
    for c in charges:
        if not catalog.get(c["app_id"]):
            continue
        when = datetime.fromisoformat(c["day"]).replace(tzinfo=UTC)
        obs.append(
            {
                "app_id": c["app_id"],
                "user": c["employee"],
                "source": f"expense:{source.name}"[:120],
                "first_seen": when,
                "last_seen": when,
                "events": 1,
            }
        )
    # One observation per person and app, with the number of charges as events
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for o in obs:
        k = (o["app_id"], o["user"])
        m = merged.get(k)
        if m is None:
            merged[k] = dict(o)
        else:
            m["first_seen"] = min(m["first_seen"], o["first_seen"])
            m["last_seen"] = max(m["last_seen"], o["last_seen"])
            m["events"] += 1
    if merged:
        await estate_store.ingest(session, list(merged.values()))


async def overview(session: AsyncSession, start: str) -> dict[str, Any]:
    """AI charges since start (YYYY-MM-DD) from enabled sources. Totals are in
    US dollars; charges in other currencies are counted apart. Each person says
    whether they also used Posterra in the period (by username or email)."""
    sources = {s.id: s for s in (await session.scalars(select(UsageSource))).all()}
    rows = (
        await session.scalars(
            select(ExpenseCharge).where(ExpenseCharge.day >= start).order_by(ExpenseCharge.day.desc())
        )
    ).all()
    rows = [r for r in rows if r.source_id in sources and sources[r.source_id].enabled]
    since = datetime.fromisoformat(start).replace(tzinfo=UTC)
    users = {
        (u or "").lower()
        for u in (
            await session.scalars(select(PromptRecord.user).where(PromptRecord.received_at >= since).distinct())
        ).all()
        if u
    }
    usd = [r for r in rows if r.currency == "USD"]
    other: dict[str, float] = defaultdict(float)
    for r in rows:
        if r.currency != "USD":
            other[r.currency] += r.amount

    by_vendor: dict[str, dict[str, Any]] = {}
    by_person: dict[str, dict[str, Any]] = {}
    by_day: dict[str, float] = defaultdict(float)
    by_source: dict[str, dict[str, Any]] = {}
    for r in rows:
        b = by_source.setdefault(r.source_id, {"id": r.source_id, "charges": 0, "cost_usd": 0.0})
        b["charges"] += 1
        b["cost_usd"] += r.amount if r.currency == "USD" else 0.0
    for r in usd:
        app = catalog.get(r.app_id)
        v = by_vendor.setdefault(
            r.app_id,
            {
                "app_id": r.app_id,
                "name": app.name if app else r.app_id,
                "vendor": app.vendor if app else "",
                "provider": r.provider,
                "charges": 0,
                "people": set(),
                "cost_usd": 0.0,
            },
        )
        v["charges"] += 1
        v["cost_usd"] += r.amount
        if r.employee:
            v["people"].add(r.employee)
        who = r.employee or ""
        p = by_person.setdefault(
            who,
            {
                "employee": who,
                "name": r.employee_name,
                "charges": 0,
                "cost_usd": 0.0,
                "apps": set(),
                "uses_posterra": bool(who) and (who in users or who.split("@", 1)[0] in users),
            },
        )
        p["charges"] += 1
        p["cost_usd"] += r.amount
        p["apps"].add(app.name if app else r.app_id)
        by_day[r.day] += r.amount

    def done(d: dict[str, Any]) -> dict[str, Any]:
        """A group's totals ready for the API: the number of people, the apps sorted,
        and the cost rounded.
        """
        out = dict(d)
        for k in ("people", "apps"):
            if k in out:
                out[k] = len(out[k]) if k == "people" else sorted(out[k])
        out["cost_usd"] = round(out["cost_usd"], 2)
        return out

    return {
        "charges": len(rows),
        "cost_usd": round(sum(r.amount for r in usd), 2),
        "people": len({r.employee for r in rows if r.employee}),
        "unassigned": sum(1 for r in rows if not r.employee),
        "other_currencies": {k: round(v, 2) for k, v in sorted(other.items())},
        "by_vendor": sorted((done(v) for v in by_vendor.values()), key=lambda x: -x["cost_usd"]),
        "by_person": sorted((done(p) for p in by_person.values()), key=lambda x: -x["cost_usd"])[:25],
        "by_source": [{**b, "cost_usd": round(b["cost_usd"], 2)} for b in by_source.values()],
        "by_day": [{"day": d, "cost_usd": round(by_day[d], 2)} for d in sorted(by_day)],
        "recent": [
            {
                "id": r.id,
                "day": r.day,
                "merchant": r.merchant,
                "amount": r.amount,
                "currency": r.currency,
                "employee": r.employee,
                "employee_name": r.employee_name,
                "paid_with": r.paid_with,
                "app_id": r.app_id,
                "app_name": (catalog.get(r.app_id).name if catalog.get(r.app_id) else r.app_id),
                "source": sources[r.source_id].name,
                "report": r.report,
            }
            for r in rows[:100]
        ],
    }
