"""AI operations: how agents and models are running (aiops/reliability.py),
and health targets with alerts.

Every 5 minutes Posterra measures each health target over its window. When a
target is breached it sends an AIHealthTarget alert to the Observability
destinations and the console's alerts bell, and a resolved alert when it
recovers.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from .. import observability as O
from ..aiops import reliability as R
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..db import AgentRun, HealthTarget, get_session, sessions
from .finops import _send

log = logging.getLogger("posterra.aiops")
router = APIRouter(prefix="/api/aiops", tags=["aiops"])
CHECK_EVERY_SECONDS = 300


class TargetIn(BaseModel):
    """A health target: what it covers (everything, an agent, alias, key or workspace),
    the metric (error rate, p95 latency or cost per run) and its threshold, the
    window it is measured over, the least traffic worth judging, and its owner.
    """

    name: str = Field(default="", max_length=200)
    scope: str = "all"
    target: str = Field(default="", max_length=300)
    metric: str
    threshold: float = Field(gt=0, le=10_000_000)
    window_minutes: int = Field(default=60, ge=5, le=7 * 24 * 60)
    min_volume: int = Field(default=20, ge=1, le=1_000_000)
    enabled: bool = True
    owner: str = Field(default="", max_length=200)

    @field_validator("scope")
    @classmethod
    def known_scope(cls, v: str) -> str:
        """Refuse a scope the reliability calculation doesn't know."""
        if v not in R.SCOPES:
            raise ValueError(f"scope must be one of {', '.join(R.SCOPES)}")
        return v

    @field_validator("metric")
    @classmethod
    def known_metric(cls, v: str) -> str:
        """Refuse a metric the reliability calculation doesn't know."""
        if v not in R.METRICS:
            raise ValueError(f"metric must be one of {', '.join(R.METRICS)}")
        return v


def _check_body(body: TargetIn) -> None:
    """A target needs what it is for unless it covers everything, and an error rate is
    a share (0.05 is 5%).
    """
    if body.scope != "all" and not body.target.strip():
        raise HTTPException(400, "Say which agent, alias, key or workspace the target is for.")
    if body.metric == "error_rate" and body.threshold > 1:
        raise HTTPException(400, "An error rate is a share: 0.05 is 5%.")


def _slug(text: str) -> str:
    """A target id from its name: lower case, hyphens, at most 50 characters."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "target"


def default_name(body: TargetIn) -> str:
    """A target's name when none is given: what it covers and its metric."""
    what = "Everything" if body.scope == "all" else body.target.strip()
    return f"{what}: {R.METRICS[body.metric].lower()}"


@router.get("")
async def overview(
    hours: int = Query(default=24, ge=1, le=168),
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """AI operations for the last hours: agent runs, errors, latency and cost, health
    targets and fallbacks (admins only).
    """
    return await R.overview(session, hours)


@router.get("/runs")
async def list_runs(
    agent: str = Query(default="", max_length=300),
    status: str = Query(default="", pattern="^(ok|error)?$"),
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Recent agent runs, newest first, optionally for one agent or status."""
    q = select(AgentRun).order_by(AgentRun.started_at.desc()).limit(limit)
    if agent:
        q = q.where(AgentRun.agent == agent)
    if status:
        q = q.where(AgentRun.status == status)
    return {
        "runs": [
            {
                "trace_id": r.trace_id,
                "agent": r.agent,
                "agent_id": r.agent_id,
                "source_id": r.source_id,
                "started_at": R._as_utc(r.started_at).isoformat(),
                "duration_ms": r.duration_ms,
                "status": r.status,
                "error": r.error,
                "model_calls": r.model_calls,
                "tool_calls": r.tool_calls,
                "failed_calls": r.failed_calls,
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
                "cost_usd": round(r.cost_usd, 6),
                "models": r.models or [],
            }
            for r in (await session.scalars(q)).all()
        ]
    }


@router.post("/targets", status_code=201)
async def create_target(
    body: TargetIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Create a health target. Audited."""
    _check_body(body)
    name = body.name.strip() or default_name(body)
    base = tid = _slug(name)
    n = 1
    while await session.get(HealthTarget, tid) is not None:
        n += 1
        tid = f"{base}-{n}"
    t = HealthTarget(id=tid, **{**body.model_dump(), "name": name}, created_by=who.username)
    session.add(t)
    await session.commit()
    await audit.record(who.username, "aiops.target.create", tid, {"metric": body.metric, "threshold": body.threshold})
    return R.target_out(t)


@router.put("/targets/{target_id}")
async def update_target(
    target_id: str,
    body: TargetIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Replace a health target's settings. Audited."""
    _check_body(body)
    t = await session.get(HealthTarget, target_id)
    if t is None:
        raise HTTPException(404, "That health target doesn't exist.")
    for k, v in body.model_dump().items():
        if k == "name" and not str(v).strip():
            continue
        setattr(t, k, v)
    # Judged afresh on the next check
    t.state, t.state_since, t.last_value = "no_data", None, None
    await session.commit()
    await audit.record(who.username, "aiops.target.update", target_id, {"threshold": body.threshold})
    return R.target_out(t)


@router.delete("/targets/{target_id}")
async def delete_target(
    target_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete a health target. Audited."""
    t = await session.get(HealthTarget, target_id)
    if t is None:
        raise HTTPException(404, "That health target doesn't exist.")
    await session.delete(t)
    await session.commit()
    await audit.record(who.username, "aiops.target.delete", target_id, {"name": t.name})
    return {"ok": True}


@router.post("/check")
async def check_now(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Measure every health target now and send any alerts due."""
    sent = await check(session, settings)
    await audit.record(who.username, "aiops.check", "", {"alerts": len(sent)})
    return {"alerts": sent}


# ------------------------------------------------------------------ alerts
def show(metric: str, v: float | None) -> str:
    """A metric's value for an alert: a percentage, milliseconds or seconds, or
    dollars.
    """
    if v is None:
        return "n/a"
    if metric == "error_rate":
        return f"{v * 100:.1f}%"
    if metric == "p95_ms":
        return f"{v / 1000:.1f} s" if v >= 1000 else f"{v:.0f} ms"
    return f"${v:,.4f}" if v < 1 else f"${v:,.2f}"


async def check(session: AsyncSession, settings: Settings, now: datetime | None = None) -> list[dict[str, Any]]:
    """The health target check: measure each enabled target and alert when it starts
    breaching and when it recovers. Too little traffic keeps an open breach open
    instead of calling it recovered.
    """
    now = now or datetime.now(UTC)
    sent: list[dict[str, Any]] = []
    for t in (await session.scalars(select(HealthTarget).where(HealthTarget.enabled.is_(True)))).all():
        state, value = R.verdict(t, await R.measure(session, t, now))
        before = t.state
        t.last_value, t.checked_at = value, now
        if state == "no_data":
            # Too little traffic to judge: keep a breach open rather than declaring recovery
            if before != "breached":
                t.state = "no_data"
            continue
        if state == before:
            continue
        t.state, t.state_since = state, now
        if state == "ok" and before != "breached":
            continue
        firing = state == "breached"
        label = R.METRICS[t.metric].lower()
        where = "everything through Posterra" if t.scope == "all" else f"{R.SCOPES[t.scope].lower()} {t.target}"
        summary = (
            f"{t.name}: {label} for {where} is {show(t.metric, value)} over the last {t.window_minutes} minutes, "
            f"above its target of {show(t.metric, t.threshold)}."
            if firing
            else f"{t.name} is back within target: {label} is {show(t.metric, value)} "
            f"(target {show(t.metric, t.threshold)})."
        )
        a = O.Alert(
            name="AIHealthTarget",
            status="firing" if firing else "resolved",
            severity="critical" if firing and t.metric == "error_rate" else "warning",
            summary=summary,
            fingerprint=f"health:{t.id}",
            labels={"target": t.id, "scope": t.scope, "value": t.target, "metric": t.metric},
            starts_at=now.isoformat(),
            url=f"{settings.console_public_url.rstrip('/')}/aiops",
        )
        delivered = await _send(session, settings, a)
        sent.append({"alert": a.name, "status": a.status, "summary": summary, "delivered": delivered})
    await session.commit()
    return sent


async def check_loop() -> None:
    """Measure health targets every 5 minutes."""
    while True:
        await asyncio.sleep(CHECK_EVERY_SECONDS)
        try:
            async with sessions()() as session:
                sent = await check(session, get_settings())
                if sent:
                    log.info("aiops: %d health alert(s) sent", len(sent))
        except Exception as exc:  # noqa: BLE001
            log.warning("aiops check: %s", exc)
