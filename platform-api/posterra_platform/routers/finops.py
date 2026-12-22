"""FinOps: budgets, the month-end forecast and unusual spend (finops/compute.py),
and ways to save (finops/suggestions.py).

Every hour Posterra checks each budget and the last day's spend. It sends an
alert to the alert destinations on the Observability page (Teams, ServiceNow,
PagerDuty, a webhook) and to the console's alerts bell:

- when a budget's spend crosses one of its thresholds, once per threshold a month;
- when its month-end forecast goes over the budget, once a month;
- for each unusual day of spend, once.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from .. import observability as O
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..db import AlertEvent, Budget, Setting, get_session, sessions
from ..finops import compute
from ..finops import suggestions as ways
from ..ledger import compute as ledger

log = logging.getLogger("posterra.finops")
router = APIRouter(prefix="/api/finops", tags=["finops"])

MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"
SETTINGS_KEY = "finops.min_anomaly_usd"
CHECK_EVERY_SECONDS = 3600


class BudgetIn(BaseModel):
    """A monthly budget: what it covers (all spend, a cost centre, a workspace, a
    provider and so on, see compute.SCOPES), the amount, the shares of it that
    alert, whether to alert on the forecast, and its owner.
    """

    name: str = Field(default="", max_length=200)
    scope: str
    target: str = Field(default="", max_length=300)
    monthly_usd: float = Field(gt=0, le=100_000_000)
    thresholds: list[float] = Field(default_factory=lambda: [0.8, 1.0], max_length=5)
    alert_on_forecast: bool = True
    owner: str = Field(default="", max_length=200)

    @field_validator("scope")
    @classmethod
    def known(cls, v: str) -> str:
        """Refuse a scope the budget calculation doesn't know."""
        if v not in compute.SCOPES:
            raise ValueError(f"scope must be one of {', '.join(compute.SCOPES)}")
        return v

    @field_validator("thresholds")
    @classmethod
    def shares(cls, v: list[float]) -> list[float]:
        """Thresholds are shares of the budget between 0 and 2 (0.8 is 80%), sorted and
        deduplicated.
        """
        if any(t <= 0 or t > 2 for t in v):
            raise ValueError("thresholds are shares of the budget, like 0.8 for 80%")
        return sorted(set(round(t, 4) for t in v))


class SettingsIn(BaseModel):
    """The smallest day's spend, in dollars, that can count as unusual."""

    min_anomaly_usd: float = Field(ge=1, le=1_000_000)


def _month(value: str | None) -> ledger.Month:
    """The month from the query string, or a 400 the console can show."""
    try:
        return ledger.parse_month(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _slug(text: str) -> str:
    """A budget id from its name: lower case, hyphens, at most 50 characters."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "budget"


async def min_anomaly(session: AsyncSession) -> float:
    """The smallest unusual day's spend worth an alert: the admin's setting, else the
    default.
    """
    row = await session.get(Setting, SETTINGS_KEY)
    return row.number if row and row.number > 0 else compute.MIN_ANOMALY_USD


@router.get("")
async def overview(
    month: str | None = Query(default=None, pattern=MONTH),
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Budgets for the month with spend so far and forecasts to month end, and days of
    unusual spend (admins only).
    """
    return await compute.overview(session, _month(month), await min_anomaly(session))


@router.post("/budgets", status_code=201)
async def create_budget(
    body: BudgetIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Create a budget; it needs a target unless it covers all spend. Audited."""
    if body.scope != "total" and not body.target.strip():
        raise HTTPException(400, "Say what the budget is for.")
    name = body.name.strip() or (body.target.strip() if body.scope != "total" else "All AI spend")
    base = bid = _slug(name)
    n = 1
    while await session.get(Budget, bid) is not None:
        n += 1
        bid = f"{base}-{n}"
    session.add(Budget(id=bid, **{**body.model_dump(), "name": name}, created_by=who.username))
    await session.commit()
    await audit.record(who.username, "finops.budget.create", bid, {"name": name, "monthly_usd": body.monthly_usd})
    return {"id": bid}


@router.put("/budgets/{budget_id}")
async def update_budget(
    budget_id: str,
    body: BudgetIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Replace a budget's settings. Audited."""
    b = await session.get(Budget, budget_id)
    if b is None:
        raise HTTPException(404, "That budget doesn't exist.")
    for k, v in body.model_dump().items():
        if k == "name" and not str(v).strip():
            continue
        setattr(b, k, v)
    await session.commit()
    await audit.record(who.username, "finops.budget.update", budget_id, {"monthly_usd": body.monthly_usd})
    return {"id": budget_id}


@router.delete("/budgets/{budget_id}")
async def delete_budget(
    budget_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete a budget. Audited."""
    b = await session.get(Budget, budget_id)
    if b is None:
        raise HTTPException(404, "That budget doesn't exist.")
    await session.delete(b)
    await session.commit()
    await audit.record(who.username, "finops.budget.delete", budget_id, {"name": b.name})
    return {"ok": True}


@router.put("/settings")
async def update_settings(
    body: SettingsIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Set the smallest unusual day's spend. Audited."""
    row = await session.get(Setting, SETTINGS_KEY) or Setting(key=SETTINGS_KEY)
    row.number = body.min_anomaly_usd
    session.add(row)
    await session.commit()
    await audit.record(who.username, "finops.settings", "", body.model_dump())
    return body.model_dump()


@router.get("/suggestions")
async def suggestions(
    include_dismissed: bool = False,
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Ways to save: what each would save a month and where to act on it."""
    return await ways.suggest(session, include_dismissed=include_dismissed)


class DismissIn(BaseModel):
    """Hide (or show again) an unusual-spend finding."""

    dismissed: bool = True


@router.post("/suggestions/{suggestion_id}/dismiss")
async def dismiss_suggestion(
    suggestion_id: str,
    body: DismissIn | None = None,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Hide a suggestion (or show it again with {"dismissed": false})."""
    hide = body.dismissed if body else True
    ids = set(await ways.dismissed(session))
    if hide:
        ids.add(suggestion_id[:100])
    else:
        ids.discard(suggestion_id)
    await ways.set_dismissed(session, list(ids))
    await session.commit()
    await audit.record(who.username, "finops.suggestion." + ("dismiss" if hide else "restore"), suggestion_id, {})
    return {"id": suggestion_id, "dismissed": hide}


@router.post("/check")
async def check_now(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Check budgets and unusual spend now and send any alerts due."""
    sent = await check(session, settings)
    await audit.record(who.username, "finops.check", "", {"alerts": len(sent)})
    return {"alerts": sent}


# ------------------------------------------------------------------ alerts
def _money(n: float) -> str:
    """Dollars for an alert: whole dollars from $100, cents below."""
    return f"${n:,.0f}" if n >= 100 else f"${n:,.2f}"


async def _send(session: AsyncSession, settings: Settings, a: O.Alert) -> dict[str, str]:
    """Send an alert to every enabled alert destination. Returns where it went and what
    happened; an unreadable destination list is logged, not raised.
    """
    from .observability import _all

    try:
        dests = await _all(session, settings.encryption_key)
    except Exception as exc:  # noqa: BLE001
        log.warning("alert destinations unreadable: %s", exc)
        dests = []
    delivered = await O.deliver_alert(dests, a)
    session.add(
        AlertEvent(
            name=a.name,
            status=a.status,
            severity=a.severity,
            summary=a.summary[:2000],
            fingerprint=a.fingerprint[:100],
            labels=a.labels,
            delivered=delivered,
        )
    )
    return delivered


async def check(session: AsyncSession, settings: Settings, now: datetime | None = None) -> list[dict[str, Any]]:
    """The hourly budget check: alert once per budget and threshold crossed this month,
    once when the forecast says a budget will be exceeded, and once per unusual
    day's spend. Returns the alerts sent.
    """
    now = now or datetime.now(UTC)
    month = ledger.parse_month(now.strftime("%Y-%m"))
    data = await ledger.build(session, month, now)
    sent: list[dict[str, Any]] = []
    rows = {b.id: b for b in (await session.scalars(select(Budget))).all()}
    for b in await compute.budgets(session, month, data, now):
        row = rows[b["id"]]
        done = list((row.alerted or {}).get(month.key, []))
        due: list[tuple[str, str, str]] = []
        for t in b["thresholds"]:
            if b["used"] is not None and b["used"] >= t and str(t) not in done:
                due.append(
                    (
                        str(t),
                        "critical" if t >= 1 else "warning",
                        f"{b['name']} has spent {_money(b['spent_usd'])}, {round(b['used'] * 100)}% of its "
                        f"{_money(b['monthly_usd'])} AI budget for {month.key}.",
                    )
                )
        if b["alert_on_forecast"] and b["status"] == "will_exceed" and "forecast" not in done:
            due.append(
                (
                    "forecast",
                    "warning",
                    f"{b['name']} is on course to spend {_money(b['forecast_usd'])} this month, over its "
                    f"{_money(b['monthly_usd'])} AI budget ({_money(b['spent_usd'])} so far).",
                )
            )
        for key, severity, summary in due:
            a = O.Alert(
                name="AIBudget",
                status="firing",
                severity=severity,
                summary=summary,
                fingerprint=f"budget:{b['id']}:{month.key}:{key}",
                labels={"budget": b["id"], "scope": b["scope"], "target": b["target"], "month": month.key, "kind": key},
                starts_at=now.isoformat(),
                url=f"{settings.console_public_url.rstrip('/')}/finops",
            )
            delivered = await _send(session, settings, a)
            done.append(key)
            sent.append({"alert": a.name, "summary": summary, "delivered": delivered})
        if due:
            row.alerted = {**(row.alerted or {}), month.key: done}
    # Unusual spend: each anomaly once
    known = set(
        (
            await session.scalars(
                select(AlertEvent.fingerprint).where(
                    AlertEvent.name == "AIUnusualSpend", AlertEvent.at >= now.replace(day=1) - timedelta(days=31)
                )
            )
        ).all()
    )
    for x in await compute.anomalies(session, now.date(), await min_anomaly(session), days=2):
        fp = f"anomaly:{x['match']}:{x['value']}:{x['day']}"[:100]
        if fp in known:
            continue
        times = f"{x['times']}× " if x["times"] else ""
        summary = (
            f"Unusual AI spend on {x['day']}: {x['match_name']} {x['value']} spent {_money(x['spent_usd'])}, "
            f"{times}its usual {_money(x['usual_usd'])} a day."
        )
        a = O.Alert(
            name="AIUnusualSpend",
            status="firing",
            severity="warning",
            summary=summary,
            fingerprint=fp,
            labels={"match": x["match"], "value": x["value"], "day": x["day"]},
            starts_at=now.isoformat(),
        )
        delivered = await _send(session, settings, a)
        sent.append({"alert": a.name, "summary": summary, "delivered": delivered})
    await session.commit()
    return sent


async def check_loop() -> None:
    """Check budgets and unusual spend every hour."""
    while True:
        await asyncio.sleep(300)
        try:
            async with sessions()() as session:
                sent = await check(session, get_settings())
                if sent:
                    log.info("finops: %d alert(s) sent", len(sent))
        except Exception as exc:  # noqa: BLE001
            log.warning("finops check: %s", exc)
        await asyncio.sleep(CHECK_EVERY_SECONDS - 300)
