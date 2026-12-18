"""Shadow tests: replay a sample of real calls on a cheaper or local model,
judge the answers side by side, and estimate what switching would save
(docs/savings.md).

Real traffic is read from the prompt record shortly after it happens, so the
caller is never slowed down or affected. Replays and judge calls go through
the gateway with the master key and the posterra-shadow tag; the prompt-record
callback skips them, so they never count as usage or spend.

Data never goes somewhere new: a test's candidate and judge may only reach
the cloud providers the source alias already reaches (or local models).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import statistics
import time
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.litellm import GatewayError
from ..config import get_settings
from ..db import Alias, PromptRecord, ShadowSample, ShadowTest, now, sessions
from ..deps import adapters
from ..gateway import local_price

log = logging.getLogger("posterra.shadow")

TICK_SECONDS = 60
MAX_PROMPT_CHARS = 12_000
MAX_ANSWER_CHARS = 6_000
CHAT_TYPES = ("completion", "acompletion")
JUDGE_SYSTEM = (
    "You compare two answers to the same request. Answer A is from the model in use today; answer B is from a "
    "candidate that might replace it. Judge only whether B serves the user as well as A: correct, complete, "
    "follows the instructions and the format asked for. Ignore length and style unless the request asks for them. "
    'Reply with JSON only: {"score": S, "reason": "one short sentence"} where S is 1 if B is as good as A or '
    "better, 0.5 if B is somewhat worse but still acceptable, and 0 if B is clearly worse, wrong or unusable."
)


# ---------------------------------------------------------------- guard rails
async def reach(session: AsyncSession, alias: str) -> tuple[str, set[str]]:
    """Where an alias's models run (local, cloud or mixed) and their providers."""
    from ..policy import service as policy

    where, providers = await policy.model_location(session, alias)
    return where, set(providers)


async def check_data_stays(session: AsyncSession, source: str, other: str) -> str:
    """'' if `other` reaches nowhere `source` doesn't, else the reason it can't be used."""
    if await session.get(Alias, other) is None:
        return f"There's no alias called {other}."
    s_where, s_prov = await reach(session, source)
    o_where, o_prov = await reach(session, other)
    if o_where == "cloud" and not o_prov <= s_prov:
        extra = ", ".join(sorted(o_prov - s_prov)) or "a cloud provider"
        return f"{other} sends calls to {extra}, which {source} doesn't. Shadow tests never send data somewhere new."
    if o_where == "cloud" and s_where != "cloud":
        return f"{other} reaches cloud models and {source} doesn't. Shadow tests never send data somewhere new."
    return ""


def sampled(record_id: str, test_id: str, rate: float) -> bool:
    """Deterministic sampling, so a restart doesn't change which calls are picked."""
    h = int(hashlib.sha256(f"{test_id}:{record_id}".encode()).hexdigest()[:8], 16)
    return h / 0xFFFFFFFF < rate


def _text(messages: Any) -> str:
    """The text of chat messages, for the judge."""
    out = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(p.get("text", "")) for p in c if isinstance(p, dict))
        out.append(f"{m.get('role', 'user')}: {c}")
    return "\n".join(out)


def _answer(body: dict[str, Any]) -> str:
    """A completion's answer text, with any tool calls as JSON."""
    msg = ((body.get("choices") or [{}])[0].get("message")) or {}
    text = msg.get("content") or ""
    if msg.get("tool_calls"):
        text = (str(text) + "\n" + json.dumps(msg["tool_calls"], default=str)).strip()
    return str(text)


def parse_verdict(text: str) -> tuple[float, str]:
    """The judge's score (0 to 1) and reason from its JSON answer, or ValueError when
    it didn't answer in range.
    """
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError("the judge didn't answer in JSON")
    data = json.loads(m.group(0))
    score = float(data.get("score"))
    if not 0 <= score <= 1:
        raise ValueError("the judge's score is out of range")
    return score, str(data.get("reason") or "")[:500]


def verdict_of(score: float) -> str:
    """A score as a verdict: better or the same from 0.75, acceptable from 0.4, else
    worse.
    """
    return "better_or_same" if score >= 0.75 else "acceptable" if score >= 0.4 else "worse"


# ---------------------------------------------------------------- one sample
async def _cost(session: AsyncSession, alias: str, headers: dict[str, str], usage: dict[str, Any]) -> float:
    """A call's cost: the gateway's own figure when it gives one, else tokens at the
    local price for local models, else 0.
    """
    raw = headers.get("x-litellm-response-cost")
    try:
        if raw not in (None, "", "None"):
            return float(raw)
    except ValueError:
        pass
    where, _ = await reach(session, alias)
    if where == "local":
        return (int(usage.get("total_tokens") or 0)) * await local_price(session) / 1e6
    return 0.0


def _meta(t: ShadowTest, role: str) -> dict[str, Any]:
    """Gateway metadata that marks a shadow call, so the prompt record leaves it out:
    replays and judge calls aren't usage.
    """
    return {
        "posterra_shadow": True,
        "posterra_shadow_test": t.id,
        "tags": ["posterra-shadow", f"posterra-shadow-{role}"],
    }


async def run_one(session: AsyncSession, t: ShadowTest, r: PromptRecord) -> ShadowSample:
    """Replay one recorded call on the test's candidate alias, have the judge compare
    the two answers, and keep the sample with both costs, latencies and the verdict.
    """
    gw = adapters().gateway
    s = ShadowSample(
        test_id=t.id,
        record_id=r.record_id,
        workspace=r.workspace,
        baseline_cost=float(r.cost or 0),
        baseline_tokens=int((r.prompt_tokens or 0) + (r.completion_tokens or 0)),
    )
    if r.started_at and r.ended_at:
        s.baseline_ms = max(0, int((r.ended_at - r.started_at).total_seconds() * 1000))
    max_tokens = min(4000, max(256, int(r.completion_tokens or 0) * 2))
    try:
        started = time.monotonic()
        body, headers = await gw.chat(
            {
                "model": t.candidate_alias,
                "messages": r.prompt,
                "max_tokens": max_tokens,
                "metadata": _meta(t, "candidate"),
            }
        )
        s.candidate_ms = int((time.monotonic() - started) * 1000)
        usage = body.get("usage") or {}
        s.candidate_tokens = int(usage.get("total_tokens") or 0)
        s.candidate_cost = await _cost(session, t.candidate_alias, headers, usage)
        s.candidate_answer = _answer(body)[:MAX_ANSWER_CHARS]
        judge_prompt = (
            f"REQUEST:\n{_text(r.prompt)[-MAX_PROMPT_CHARS:]}\n\n"
            f"ANSWER A (current):\n{(r.response or '')[:MAX_ANSWER_CHARS]}\n\n"
            f"ANSWER B (candidate):\n{s.candidate_answer}"
        )
        jb, _ = await gw.chat(
            {
                "model": t.judge_alias,
                "messages": [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": judge_prompt}],
                "max_tokens": 300,
                "temperature": 0,
                "metadata": _meta(t, "judge"),
            }
        )
        s.score, s.reason = parse_verdict(_answer(jb))
        s.verdict = verdict_of(s.score)
    except (GatewayError, ValueError, TypeError, KeyError) as exc:
        s.verdict, s.error = "error", str(exc)[:500]
    return s


async def push_score(r: PromptRecord, t: ShadowTest, s: ShadowSample) -> None:
    """Attach the judge's score to the original call's trace in Langfuse."""
    st = get_settings()
    if not (st.langfuse_host and st.langfuse_public_key and st.langfuse_secret_key and r.request_id) or s.score is None:
        return
    body = {
        "traceId": r.request_id,
        "name": f"posterra-shadow:{t.candidate_alias}",
        "value": s.score,
        "dataType": "NUMERIC",
        "comment": f"{t.name}: {s.reason}"[:1000],
    }
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            await c.post(
                f"{st.langfuse_host.rstrip('/')}/api/public/scores",
                json=body,
                auth=(st.langfuse_public_key, st.langfuse_secret_key),
            )
    except httpx.HTTPError as exc:
        log.info("Langfuse score not sent: %s", exc.__class__.__name__)


# ---------------------------------------------------------------- the runner
async def tick(session: AsyncSession, t: ShadowTest, limit: int | None = None) -> int:
    """Shadow the next sampled calls of one test. Returns how many ran."""
    limit = limit or get_settings().shadow_calls_per_minute
    q = (
        select(PromptRecord)
        .where(
            PromptRecord.id > t.cursor,
            PromptRecord.model_alias == t.source_alias,
            PromptRecord.status == "ok",
            PromptRecord.purged_at.is_(None),
            PromptRecord.call_type.in_(CHAT_TYPES),
        )
        .order_by(PromptRecord.id)
        .limit(500)
    )
    if t.workspaces:
        q = q.where(PromptRecord.workspace.in_(t.workspaces))
    done = 0
    for r in (await session.scalars(q)).all():
        t.cursor = r.id
        if not r.prompt or not sampled(r.record_id, t.id, t.sample_rate):
            continue
        s = await run_one(session, t, r)
        session.add(s)
        t.samples += 1
        done += 1
        await push_score(r, t, s)
        if t.samples >= t.max_samples:
            t.status, t.message = "done", f"Reached {t.max_samples} samples."
            break
        if done >= limit:
            break
    t.last_run_at = now()
    await session.commit()
    return done


async def run_all() -> int:
    """Run the next batch of samples for every running test. A failing test is logged
    and the others go on. Returns how many samples ran.
    """
    total = 0
    async with sessions()() as session:
        tests = (await session.scalars(select(ShadowTest).where(ShadowTest.status == "running"))).all()
        for t in tests:
            try:
                total += await tick(session, t)
            except Exception as exc:  # noqa: BLE001 - one broken test mustn't stop the others
                log.warning("shadow test %s failed: %s", t.id, exc)
                await session.rollback()
    return total


async def loop() -> None:
    """Background task: run shadow tests every minute."""
    while True:
        await asyncio.sleep(TICK_SECONDS)
        try:
            await run_all()
        except Exception as exc:  # noqa: BLE001
            log.warning("shadow tests failed: %s", exc)


# ---------------------------------------------------------------- results
def _pct(values: list[float], p: float) -> float:
    """The p-th percentile of a list of values (0 for none)."""
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, int(p * len(values)))]


async def summary(session: AsyncSession, t: ShadowTest) -> dict[str, Any]:
    """A test's results: samples scored and failed, verdicts and quality, average cost
    on both aliases and the change, the projected monthly saving, a recommendation,
    and what was saved since it was applied.
    """
    rows = (await session.scalars(select(ShadowSample).where(ShadowSample.test_id == t.id))).all()
    scored = [r for r in rows if r.score is not None]
    errors = sum(1 for r in rows if r.verdict == "error")
    base = [r.baseline_cost for r in scored]
    cand = [r.candidate_cost for r in scored]
    since = now() - timedelta(days=30)
    q = select(func.count()).where(PromptRecord.model_alias == t.source_alias, PromptRecord.received_at >= since)
    if t.workspaces:
        q = q.where(PromptRecord.workspace.in_(t.workspaces))
    monthly_calls = int(await session.scalar(q) or 0)
    avg_base = statistics.fmean(base) if base else 0.0
    avg_cand = statistics.fmean(cand) if cand else 0.0
    quality = statistics.fmean([r.score for r in scored]) if scored else None  # type: ignore[misc]
    enough = len(scored) >= 20
    saving = max(0.0, avg_base - avg_cand)
    if quality is None:
        rec = "waiting"
    elif not enough:
        rec = "collecting"
    elif quality >= t.quality_bar and saving > 0:
        rec = "switch"
    elif quality >= t.quality_bar:
        rec = "no_saving"
    else:
        rec = "keep"
    since_apply = 0
    if t.applied_at:
        since_apply = int(
            await session.scalar(
                select(func.count()).where(
                    PromptRecord.model_alias == t.source_alias, PromptRecord.received_at >= t.applied_at
                )
            )
            or 0
        )
    return {
        "samples": len(rows),
        "scored": len(scored),
        "errors": errors,
        "quality": round(quality, 3) if quality is not None else None,
        "verdicts": {v: sum(1 for r in scored if r.verdict == v) for v in ("better_or_same", "acceptable", "worse")},
        "avg_cost_current": round(avg_base, 6),
        "avg_cost_candidate": round(avg_cand, 6),
        "cost_change": round((avg_cand - avg_base) / avg_base, 3) if avg_base else None,
        "p50_ms_current": round(_pct([r.baseline_ms for r in scored], 0.5)),
        "p50_ms_candidate": round(_pct([r.candidate_ms for r in scored], 0.5)),
        "monthly_calls": monthly_calls,
        "projected_monthly_saving": round(saving * monthly_calls, 2),
        "recommendation": rec,
        "calls_since_applied": since_apply,
        "estimated_saved_since_applied": round(saving * since_apply, 2) if t.applied_at else 0.0,
    }


def test_out(t: ShadowTest) -> dict[str, Any]:
    """A shadow test's settings and state for the console."""
    return {
        "id": t.id,
        "name": t.name,
        "source_alias": t.source_alias,
        "candidate_alias": t.candidate_alias,
        "judge_alias": t.judge_alias,
        "sample_rate": t.sample_rate,
        "max_samples": t.max_samples,
        "workspaces": t.workspaces or [],
        "quality_bar": t.quality_bar,
        "status": t.status,
        "message": t.message,
        "last_run_at": t.last_run_at.isoformat() if t.last_run_at else None,
        "applied_at": t.applied_at.isoformat() if t.applied_at else None,
        "applied_by": t.applied_by,
        "created_by": t.created_by,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }
