"""Savings: shadow tests that try real calls on a cheaper or local model, judge
the answers, and switch the route when quality holds (docs/savings.md)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..adapters.litellm import GatewayError
from ..auth import Principal, require_admin
from ..db import Alias, PromptRecord, ShadowSample, ShadowTest, get_session, now
from ..deps import adapters
from ..gateway import reconcile
from ..routing import shadow

router = APIRouter(prefix="/api/savings", tags=["savings"])


async def _get(session: AsyncSession, test_id: str) -> ShadowTest:
    """A shadow test by id, or a 404."""
    t = await session.get(ShadowTest, test_id)
    if t is None:
        raise HTTPException(404, "That shadow test doesn't exist.")
    return t


async def _full(session: AsyncSession, t: ShadowTest) -> dict[str, Any]:
    """A test with its results."""
    return {**shadow.test_out(t), "results": await shadow.summary(session, t)}


@router.get("")
async def overview(
    session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Every shadow test with its results, the chat aliases with where their models
    run, and totals: tests running and applied, projected monthly saving and saved
    since applied (admins only).
    """
    tests = (await session.scalars(select(ShadowTest).order_by(ShadowTest.created_at.desc()))).all()
    out = [await _full(session, t) for t in tests]
    aliases = []
    since = now() - timedelta(days=30)
    volume = dict(
        (
            await session.execute(
                select(PromptRecord.model_alias, func.count())
                .where(PromptRecord.received_at >= since)
                .group_by(PromptRecord.model_alias)
            )
        ).all()
    )
    cost = dict(
        (
            await session.execute(
                select(PromptRecord.model_alias, func.coalesce(func.sum(PromptRecord.cost), 0.0))
                .where(PromptRecord.received_at >= since)
                .group_by(PromptRecord.model_alias)
            )
        ).all()
    )
    for a in (await session.scalars(select(Alias).where(Alias.type == "chat").order_by(Alias.name))).all():
        where, providers = await shadow.reach(session, a.name)
        aliases.append(
            {
                "name": a.name,
                "location": where,
                "providers": sorted(providers),
                "calls_30d": int(volume.get(a.name, 0)),
                "cost_30d": round(float(cost.get(a.name, 0.0)), 2),
            }
        )
    return {
        "tests": out,
        "aliases": aliases,
        "totals": {
            "projected_monthly_saving": round(
                sum(
                    t["results"]["projected_monthly_saving"]
                    for t in out
                    if t["results"]["recommendation"] == "switch" and not t["applied_at"]
                ),
                2,
            ),
            "saved_since_applied": round(sum(t["results"]["estimated_saved_since_applied"] for t in out), 2),
            "running": sum(t["status"] == "running" for t in out),
            "applied": sum(bool(t["applied_at"]) for t in out),
        },
    }


class TestIn(BaseModel):
    """A shadow test: the alias to test, the cheaper or local alias to try, the judge,
    the share of calls to sample, how many samples, which workspaces, the quality
    bar, and how many past days to replay for quick results.
    """

    name: str = Field(default="", max_length=200)
    source_alias: str = Field(min_length=1, max_length=100)
    candidate_alias: str = Field(min_length=1, max_length=100)
    judge_alias: str = Field(min_length=1, max_length=100)
    sample_rate: float = Field(default=0.1, gt=0, le=1)
    max_samples: int = Field(default=200, ge=10, le=5000)
    workspaces: list[str] = Field(default_factory=list, max_length=50)
    quality_bar: float = Field(default=0.9, ge=0.5, le=1)
    # Also shadow calls from the last few days, so results come sooner
    backfill_days: int = Field(default=1, ge=0, le=7)


@router.post("/tests", status_code=201)
async def create_test(
    body: TestIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Start a shadow test. All three aliases must be chat aliases the policies let a
    test use. Audited.
    """
    if body.candidate_alias == body.source_alias:
        raise HTTPException(400, "Pick a different alias to try.")
    for name in (body.source_alias, body.candidate_alias, body.judge_alias):
        a = await session.get(Alias, name)
        if a is None or a.type != "chat":
            raise HTTPException(400, f"{name} isn't a chat alias.")
    for other, role in ((body.candidate_alias, "candidate"), (body.judge_alias, "judge")):
        if why := await shadow.check_data_stays(session, body.source_alias, other):
            raise HTTPException(400, f"The {role} can't be used: {why}")
    start = now() - timedelta(days=body.backfill_days)
    first = await session.scalar(select(func.min(PromptRecord.id)).where(PromptRecord.received_at >= start))
    last = await session.scalar(select(func.max(PromptRecord.id)))
    cursor = (first - 1) if body.backfill_days and first else (last or 0)
    t = ShadowTest(
        name=body.name.strip() or f"{body.source_alias} → {body.candidate_alias}",
        source_alias=body.source_alias,
        candidate_alias=body.candidate_alias,
        judge_alias=body.judge_alias,
        sample_rate=body.sample_rate,
        max_samples=body.max_samples,
        workspaces=body.workspaces,
        quality_bar=body.quality_bar,
        cursor=cursor,
        created_by=who.username,
    )
    session.add(t)
    await session.commit()
    await audit.record(who.username, "savings.test.create", t.id, body.model_dump())
    return await _full(session, t)


@router.get("/tests/{test_id}")
async def get_test(
    test_id: str, session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """A test with its latest 200 samples."""
    t = await _get(session, test_id)
    rows = (
        await session.scalars(
            select(ShadowSample).where(ShadowSample.test_id == test_id).order_by(ShadowSample.id.desc()).limit(200)
        )
    ).all()
    return {
        **await _full(session, t),
        "samples": [
            {
                "id": s.id,
                "record_id": s.record_id,
                "at": s.at.isoformat() if s.at else None,
                "workspace": s.workspace,
                "score": s.score,
                "verdict": s.verdict,
                "reason": s.reason,
                "error": s.error,
                "cost_current": s.baseline_cost,
                "cost_candidate": s.candidate_cost,
                "ms_current": s.baseline_ms,
                "ms_candidate": s.candidate_ms,
                "candidate_answer": s.candidate_answer[:1500],
            }
            for s in rows
        ],
    }


class StatusIn(BaseModel):
    """Run or pause a test."""

    status: str = Field(pattern="^(running|paused)$")


@router.post("/tests/{test_id}/status")
async def set_status(
    test_id: str, body: StatusIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Run or pause a test; running a finished test again allows 100 more samples.
    Audited.
    """
    t = await _get(session, test_id)
    if body.status == "running" and t.samples >= t.max_samples:
        t.max_samples = t.samples + 100
    t.status, t.message = body.status, ""
    await session.commit()
    await audit.record(who.username, "savings.test.status", test_id, {"status": body.status})
    return await _full(session, t)


@router.post("/tests/{test_id}/run")
async def run_now(
    test_id: str, session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Shadow the next sampled calls now instead of waiting for the next minute."""
    t = await _get(session, test_id)
    if t.status != "running":
        raise HTTPException(409, "Resume the test first.")
    ran = await shadow.tick(session, t)
    return {"ran": ran, **await _full(session, t)}


@router.delete("/tests/{test_id}")
async def delete_test(
    test_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete a test and its samples. An applied route change must be undone first.
    Audited.
    """
    t = await _get(session, test_id)
    if t.applied_at:
        raise HTTPException(409, "Undo the route change before deleting this test.")
    for s in (await session.scalars(select(ShadowSample).where(ShadowSample.test_id == test_id))).all():
        await session.delete(s)
    await session.delete(t)
    await session.commit()
    await audit.record(who.username, "savings.test.delete", test_id, {"name": t.name})
    return {"ok": True}


# ------------------------------------------------------------------ route change
class ApplyIn(BaseModel):
    # Switch even though Posterra doesn't recommend it yet (recorded in the audit log)
    """Switch even though Posterra doesn't recommend it yet (recorded in the audit
    log).
    """

    anyway: bool = False


def _snap(a: Alias | None) -> dict[str, Any] | None:
    """An alias's models and fallbacks, kept so a route change can be undone."""
    return None if a is None else {"model_ids": list(a.model_ids or []), "fallbacks": list(a.fallbacks or [])}


@router.post("/tests/{test_id}/apply")
async def apply(
    test_id: str, body: ApplyIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Point the source alias at the candidate's models. The old models stay as
    a fallback alias (<source>-previous), and Undo puts everything back."""
    t = await _get(session, test_id)
    if t.applied_at:
        raise HTTPException(409, "This route change is already applied.")
    applied = (
        await session.scalars(
            select(ShadowTest).where(ShadowTest.source_alias == t.source_alias, ShadowTest.id != t.id)
        )
    ).all()
    if any(x.applied_at for x in applied):
        raise HTTPException(409, f"Another test already changed {t.source_alias}. Undo it first.")
    res = await shadow.summary(session, t)
    if res["recommendation"] != "switch" and not body.anyway:
        raise HTTPException(
            409, "Posterra doesn't recommend this switch yet. Switch anyway on purpose, or wait for results."
        )
    source = await session.get(Alias, t.source_alias)
    cand = await session.get(Alias, t.candidate_alias)
    if source is None or cand is None:
        raise HTTPException(409, "One of the aliases no longer exists.")
    prev_name = f"{t.source_alias}-previous"[:100]
    prev = await session.get(Alias, prev_name)
    t.applied_before = {"source": _snap(source), "previous_name": prev_name, "previous": _snap(prev)}
    if prev is None:
        prev = Alias(name=prev_name, type="chat")
        session.add(prev)
    prev.description = f"What {t.source_alias} used before a shadow-tested switch to {t.candidate_alias}"
    prev.model_ids, prev.fallbacks = list(source.model_ids or []), [f for f in source.fallbacks or [] if f != prev_name]
    source.model_ids, source.fallbacks = list(cand.model_ids or []), [prev_name]
    t.applied_at, t.applied_by = now(), who.username
    if t.status == "running":
        t.status, t.message = "done", "Route switched."
    await session.commit()
    try:
        await reconcile(session, adapters().gateway)
    except GatewayError as exc:
        await audit.record(who.username, "savings.apply", test_id, {"error": str(exc)}, "failed")
        raise HTTPException(502, f"Switched in Posterra, but the gateway didn't take it yet: {exc}") from exc
    await audit.record(
        who.username,
        "savings.apply",
        test_id,
        {
            "alias": t.source_alias,
            "to": t.candidate_alias,
            "quality": res["quality"],
            "projected_monthly_saving": res["projected_monthly_saving"],
            "recommended": res["recommendation"] == "switch",
        },
    )
    return await _full(session, t)


@router.post("/tests/{test_id}/undo")
async def undo(
    test_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Put the alias back as it was before the route change. Audited."""
    t = await _get(session, test_id)
    if not t.applied_at:
        raise HTTPException(409, "This route change isn't applied.")
    before = t.applied_before or {}
    source = await session.get(Alias, t.source_alias)
    if source is not None and before.get("source"):
        source.model_ids, source.fallbacks = before["source"]["model_ids"], before["source"]["fallbacks"]
    prev = await session.get(Alias, before.get("previous_name", ""))
    if prev is not None:
        if before.get("previous"):
            prev.model_ids, prev.fallbacks = before["previous"]["model_ids"], before["previous"]["fallbacks"]
        else:
            await session.delete(prev)
    t.applied_at, t.applied_by, t.applied_before = None, "", {}
    await session.commit()
    try:
        await reconcile(session, adapters().gateway)
    except GatewayError as exc:
        raise HTTPException(502, f"Undone in Posterra, but the gateway didn't take it yet: {exc}") from exc
    await audit.record(who.username, "savings.undo", test_id, {"alias": t.source_alias})
    return await _full(session, t)
