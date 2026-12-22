"""Keep outside usage rows and compare them with Posterra's own gateway record."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import PromptRecord, UsageRow, UsageSource

KEY = ("day", "provider", "model", "principal", "kind")


async def replace_window(session: AsyncSession, source_id: str, rows: list[dict[str, Any]], first_day: str) -> int:
    """A pull reports whole days: replace what we had for those days."""
    await session.execute(delete(UsageRow).where(UsageRow.source_id == source_id, UsageRow.day >= first_day))
    for r in _merge(rows):
        session.add(UsageRow(source_id=source_id, **r))
    return len(rows)


async def add(session: AsyncSession, source_id: str, rows: list[dict[str, Any]]) -> int:
    """Pushed spans and imports add to what's there."""
    if not rows:
        return 0
    days = sorted({r["day"] for r in rows})
    existing = (
        await session.scalars(select(UsageRow).where(UsageRow.source_id == source_id, UsageRow.day.in_(days)))
    ).all()
    index = {tuple(getattr(e, k) for k in KEY): e for e in existing}
    for r in _merge(rows):
        e = index.get(tuple(r[k] for k in KEY))
        if e is None:
            e = UsageRow(source_id=source_id, **r)
            session.add(e)
            index[tuple(r[k] for k in KEY)] = e
            continue
        e.requests += r["requests"]
        e.input_tokens += r["input_tokens"]
        e.output_tokens += r["output_tokens"]
        e.cost_usd += r["cost_usd"]
        e.cost_known = e.cost_known or r["cost_known"]
    return len(rows)


def _merge(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows with the same day, provider, model, person and kind (usage or cost) added
    together. Rows with no day are dropped.
    """
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r in rows:
        r = {
            "day": str(r.get("day") or "")[:10],
            "provider": str(r.get("provider") or "")[:100],
            "model": str(r.get("model") or "")[:300],
            "principal": str(r.get("principal") or "")[:300],
            "kind": r.get("kind") or "usage",
            "requests": int(r.get("requests") or 0),
            "input_tokens": int(r.get("input_tokens") or 0),
            "output_tokens": int(r.get("output_tokens") or 0),
            "cost_usd": float(r.get("cost_usd") or 0.0),
            "cost_known": bool(r.get("cost_known")),
        }
        if not r["day"]:
            continue
        k = tuple(r[x] for x in KEY)
        if k in out:
            for f in ("requests", "input_tokens", "output_tokens", "cost_usd"):
                out[k][f] += r[f]
            out[k]["cost_known"] = out[k]["cost_known"] or r["cost_known"]
        else:
            out[k] = r
    return list(out.values())


def first_day(days: int) -> str:
    """The first day of a period of this many days ending today, as YYYY-MM-DD."""
    return (datetime.now(UTC) - timedelta(days=max(1, days) - 1)).strftime("%Y-%m-%d")


def _provider(name: str) -> str:
    """One name per provider, whatever each source calls it."""
    n = (name or "").lower()
    for k, v in (
        ("azure", "azure"),
        ("bedrock", "aws.bedrock"),
        ("vertex", "gcp.vertex_ai"),
        ("gemini", "gcp.gemini"),
        ("anthropic", "anthropic"),
        ("openai", "openai"),
        ("mistral", "mistral_ai"),
        ("groq", "groq"),
        ("xai", "x_ai"),
        ("ollama", "local"),
        ("hosted_vllm", "local"),
        ("vllm", "local"),
    ):
        if k in n:
            return v
    return n or "unknown"


async def _posterra(session: AsyncSession, since: datetime) -> dict[tuple[str, str], dict[str, float]]:
    """Gateway usage by normalised provider and UTC day."""
    timestamp = PromptRecord.received_at
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        timestamp = func.timezone("UTC", timestamp)
    day = func.date(timestamp)
    query = (
        select(
            PromptRecord.provider,
            day,
            func.count(),
            func.coalesce(func.sum(PromptRecord.prompt_tokens + PromptRecord.completion_tokens), 0),
            func.coalesce(func.sum(PromptRecord.cost), 0.0),
        )
        .where(PromptRecord.received_at >= since)
        .group_by(PromptRecord.provider, day)
    )
    amounts: dict[tuple[str, str], dict[str, float]] = defaultdict(
        lambda: {"requests": 0, "tokens": 0, "cost_usd": 0.0}
    )
    for provider, date, requests, tokens, cost in (await session.execute(query)).all():
        entry = amounts[_provider(provider), str(date)[:10]]
        entry["requests"] += requests
        entry["tokens"] += int(tokens)
        entry["cost_usd"] += float(cost)
    return amounts


def _share(posterra: float, outside: float) -> float | None:
    """Posterra's share of the total, or None when there is none."""
    total = posterra + outside
    return round(posterra / total, 4) if total > 0 else None


async def overview(session: AsyncSession, days: int) -> dict[str, Any]:
    """AI usage over the last few days, through Posterra and outside it: totals, a
    daily series, and breakdowns by source, provider, model and person, with the
    providers used both ways.
    """
    start = first_day(days)
    since = datetime.fromisoformat(start).replace(tzinfo=UTC)
    gateway = await _posterra(session, since)
    sources = {s.id: s for s in (await session.scalars(select(UsageSource))).all()}
    rows = (await session.scalars(select(UsageRow).where(UsageRow.day >= start))).all()

    # Only the marked organisation's own rows can contain duplicate gateway usage.
    overlap: dict[tuple[str, str], dict[str, dict[str, float]]] = defaultdict(dict)
    removed_providers: set[str] = set()

    by_source: dict[str, dict[str, Any]] = {}
    by_provider: dict[str, dict[str, float]] = defaultdict(
        lambda: {"posterra_tokens": 0, "posterra_cost_usd": 0.0, "outside_tokens": 0, "outside_cost_usd": 0.0}
    )
    by_day: dict[str, dict[str, float]] = defaultdict(
        lambda: {"posterra_tokens": 0, "posterra_cost_usd": 0.0, "outside_tokens": 0, "outside_cost_usd": 0.0}
    )
    who: dict[tuple[str, str, str], dict[str, Any]] = {}
    models: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: {"tokens": 0, "cost_usd": 0.0, "requests": 0})
    for r in rows:
        src = sources.get(r.source_id)
        if src is None or not src.enabled:
            continue
        tokens = r.input_tokens + r.output_tokens
        prov = _provider(r.provider)
        s = by_source.setdefault(
            r.source_id,
            {
                "id": src.id,
                "name": src.name,
                "kind": src.kind,
                "requests": 0,
                "tokens": 0,
                "cost_usd": 0.0,
                "cost_known": False,
            },
        )
        s["requests"] += r.requests
        s["tokens"] += tokens
        s["cost_usd"] += r.cost_usd
        s["cost_known"] = s["cost_known"] or r.cost_known
        by_provider[prov]["outside_tokens"] += tokens
        by_provider[prov]["outside_cost_usd"] += r.cost_usd
        by_day[r.day]["outside_tokens"] += tokens
        by_day[r.day]["outside_cost_usd"] += r.cost_usd
        if src.kind in ("openai", "anthropic") and prov == src.kind and (src.config or {}).get("includes_posterra"):
            shared = overlap[prov, r.day].setdefault(src.id, {"tokens": 0, "cost_usd": 0.0})
            shared["tokens"] += tokens
            shared["cost_usd"] += r.cost_usd
        if r.kind == "usage":
            m = models[(prov, r.model)]
            m["tokens"] += tokens
            m["requests"] += r.requests
            m["cost_usd"] += r.cost_usd
            if r.principal:
                w = who.setdefault(
                    (r.source_id, prov, r.principal),
                    {
                        "source": src.name,
                        "provider": prov,
                        "principal": r.principal,
                        "tokens": 0,
                        "requests": 0,
                        "cost_usd": 0.0,
                    },
                )
                w["tokens"] += tokens
                w["requests"] += r.requests
                w["cost_usd"] += r.cost_usd

    for (provider, day), amount in gateway.items():
        provider_total = by_provider[provider]
        daily_total = by_day[day]
        for totals in (provider_total, daily_total):
            totals["posterra_tokens"] += amount["tokens"]
            totals["posterra_cost_usd"] += amount["cost_usd"]

        # Spend the gateway deduction once per provider and UTC day, even if
        # more than one organisation is configured to include Posterra's key.
        remaining = amount.copy()
        for source_id, shared in sorted(overlap.get((provider, day), {}).items()):
            source = by_source[source_id]
            for field in ("tokens", "cost_usd"):
                deduction = min(max(remaining[field], 0), max(shared[field], 0))
                if not deduction:
                    continue
                remaining[field] -= deduction
                source[field] -= deduction
                provider_total[f"outside_{field}"] -= deduction
                daily_total[f"outside_{field}"] -= deduction
                removed = source.setdefault("posterra_removed", {"tokens": 0, "cost_usd": 0.0})
                removed[field] += deduction
                removed_providers.add(provider)

    posterra_tokens = sum(v["tokens"] for v in gateway.values())
    posterra_cost = sum(v["cost_usd"] for v in gateway.values())
    posterra_requests = sum(v["requests"] for v in gateway.values())
    out_tokens = sum(v["outside_tokens"] for v in by_provider.values())
    out_cost = sum(v["outside_cost_usd"] for v in by_provider.values())
    out_requests = sum(s["requests"] for s in by_source.values())
    return {
        "period": {"days": days, "from": start},
        "totals": {
            "posterra": {"requests": posterra_requests, "tokens": posterra_tokens, "cost_usd": round(posterra_cost, 4)},
            "outside": {"requests": out_requests, "tokens": out_tokens, "cost_usd": round(out_cost, 4)},
            "share_through_posterra": {
                "by_cost": _share(posterra_cost, out_cost),
                "by_tokens": _share(posterra_tokens, out_tokens),
            },
        },
        "daily": [{"day": d, **{k: round(v, 4) for k, v in by_day[d].items()}} for d in sorted(by_day)],
        "by_source": sorted(by_source.values(), key=lambda s: (-s["cost_usd"], -s["tokens"])),
        "by_provider": sorted(
            ({"provider": p, **{k: round(x, 4) for k, x in v.items()}} for p, v in by_provider.items()),
            key=lambda p: (
                -(p["posterra_cost_usd"] + p["outside_cost_usd"]) - (p["posterra_tokens"] + p["outside_tokens"]) / 1e9
            ),
        ),
        "top_models": sorted(
            ({"provider": p, "model": m, **v} for (p, m), v in models.items()), key=lambda x: -x["tokens"]
        )[:15],
        "top_principals": sorted(who.values(), key=lambda x: (-x["cost_usd"], -x["tokens"]))[:20],
        "overlap_providers": sorted(removed_providers),
    }
