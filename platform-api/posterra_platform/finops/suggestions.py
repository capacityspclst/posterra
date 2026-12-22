"""Ways to save: concrete suggestions for cutting AI spend, each with what it
would save a month and where to act on it.

Everything looks at the last 30 days, so each saving is a monthly figure.

- **Switch a model**: a shadow test passed its quality bar and the route
  hasn't been switched yet. Saving: the test's projected monthly saving.
- **Test a cheaper model**: a busy cloud alias with no shadow test. Saving
  unknown until a test runs; the spend at stake is shown.
- **Idle seats**: seat plans with fewer people using them than seats paid for.
- **Paid twice**: people paying for an AI app on cards or expenses when the
  company already pays for seats on that app.
- **Buy a team plan**: several people paying for the same AI app on cards
  with no company plan. Saving unknown; it brings the spend under control.
- **Idle GPU**: a model server with a monthly cost and no calls.
- **Repeated calls**: the same prompt sent to the same alias again and again.
  Caching the answer in the app or agent that sends it saves the repeats.
- **Failed calls**: calls that failed but were still billed.

Suggestions someone dismisses stay hidden (settings key finops.dismissed).
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import (
    Alias,
    ExpenseCharge,
    GpuCost,
    Model,
    ModelServer,
    PromptRecord,
    SeatPlan,
    Setting,
    ShadowTest,
    UsageSource,
)
from ..estate import catalog
from ..ledger import compute as ledger
from ..routing import shadow
from ..usage.store import _provider

DISMISSED_KEY = "finops.dismissed"
WINDOW_DAYS = 30
# Below these, a suggestion isn't worth anyone's time
MIN_ALIAS_SPEND_USD = 100.0
MIN_REPEAT_USD = 10.0
MIN_FAILED_USD = 10.0
MIN_CARD_PEOPLE = 3
MAX_RECORDS_SCANNED = 50_000


def _money(n: float) -> str:
    """Dollars for a suggestion's text: whole dollars from $100, cents below."""
    return f"${n:,.0f}" if n >= 100 else f"${n:,.2f}"


def _people(n: int) -> str:
    """ "1 person" or "n people"."""
    return f"{n} {'person' if n == 1 else 'people'}"


def _s(n: int, word: str) -> str:
    """The count and the word, with an s unless the count is 1."""
    return f"{n} {word}{'' if n == 1 else 's'}"


async def dismissed(session: AsyncSession) -> list[str]:
    """The ids of the suggestions an admin has dismissed."""
    row = await session.get(Setting, DISMISSED_KEY)
    try:
        return list(json.loads(row.value)) if row and row.value else []
    except ValueError:
        return []


async def set_dismissed(session: AsyncSession, ids: list[str]) -> None:
    """Save the dismissed suggestion ids, keeping at most 500."""
    row = await session.get(Setting, DISMISSED_KEY) or Setting(key=DISMISSED_KEY)
    row.value = json.dumps(sorted(set(ids))[-500:])
    session.add(row)


def _item(
    sid: str,
    kind: str,
    title: str,
    detail: str,
    saving: float | None,
    *,
    spend: float | None = None,
    confidence: str = "estimated",
    page: str = "",
    action: str = "",
) -> dict[str, Any]:
    """One suggestion as the API returns it. Confidence is measured (from a test or a
    count) or estimated.
    """
    return {
        "id": sid[:100],
        "kind": kind,
        "title": title,
        "detail": detail,
        "monthly_saving_usd": round(saving, 2) if saving is not None else None,
        "spend_usd": round(spend, 2) if spend is not None else None,
        # measured (from a test or a count) | estimated
        "confidence": confidence,
        "page": page,
        "action": action,
    }


async def _models(session: AsyncSession, since: datetime) -> list[dict[str, Any]]:
    """Model suggestions: switch an alias whose shadow test found a cheaper model, or
    test one for busy aliases that have no test yet.
    """
    out = []
    tests = (await session.scalars(select(ShadowTest))).all()
    tested = {t.source_alias for t in tests}
    for t in tests:
        if t.applied_at:
            continue
        r = await shadow.summary(session, t)
        if r["recommendation"] == "switch" and r["projected_monthly_saving"] > 0:
            out.append(
                _item(
                    f"switch:{t.id}",
                    "switch_model",
                    f"Switch {t.source_alias} to {t.candidate_alias}",
                    f"The shadow test scored {round((r['quality'] or 0) * 100)}% quality against a bar of "
                    f"{round(t.quality_bar * 100)}%, at {_money(r['avg_cost_candidate'] * 1000)} per thousand calls "
                    f"instead of {_money(r['avg_cost_current'] * 1000)}. Switching keeps the old models as a fallback "
                    "and can be undone.",
                    r["projected_monthly_saving"],
                    confidence="measured",
                    page="savings",
                    action="Review the test",
                )
            )
    spend = (
        await session.execute(
            select(PromptRecord.model_alias, func.count(), func.coalesce(func.sum(PromptRecord.cost), 0.0))
            .where(PromptRecord.received_at >= since, PromptRecord.model_alias != "")
            .group_by(PromptRecord.model_alias)
        )
    ).all()
    chat = {a.name for a in (await session.scalars(select(Alias).where(Alias.type == "chat"))).all()}
    for alias, n, cost in sorted(spend, key=lambda x: -float(x[2] or 0)):
        cost = float(cost or 0)
        if alias in tested or alias not in chat or cost < MIN_ALIAS_SPEND_USD:
            continue
        where, _ = await shadow.reach(session, alias)
        if where != "cloud":
            continue
        out.append(
            _item(
                f"test:{alias}",
                "test_model",
                f"Try a cheaper model for {alias}",
                f"{alias} cost {_money(cost)} over {_s(int(n), 'call')} in the last 30 days and no cheaper model has "
                "been tried on it. A shadow test replays a sample of its real calls on a cheaper or local model and "
                "shows the saving and the quality before anything changes.",
                None,
                spend=cost,
                page="savings",
                action="Start a shadow test",
            )
        )
    return out


async def _seats(session: AsyncSession, now: datetime, since: datetime) -> list[dict[str, Any]]:
    """Seat suggestions: idle seats on a plan, apps paid for twice (seats and
    expenses), and apps where a team plan would cost less.
    """
    out = []
    today = now.date().isoformat()
    plans = [
        p
        for p in (await session.scalars(select(SeatPlan))).all()
        if (not p.starts_on or p.starts_on <= today) and (not p.ends_on or p.ends_on >= today)
    ]
    for p in plans:
        if p.active_seats is None or p.active_seats >= p.seats or p.price_per_seat_usd <= 0:
            continue
        idle = p.seats - p.active_seats
        out.append(
            _item(
                f"seats:{p.id}:{p.seats}:{p.active_seats}",
                "idle_seats",
                f"Drop {_s(idle, 'idle seat')} on {p.name}",
                f"{p.active_seats} of {p.seats} seats were used in the last 30 days. At "
                f"{_money(p.price_per_seat_usd)} a seat, the unused ones cost {_money(idle * p.price_per_seat_usd)} "
                "a month. Reassign them or reduce the plan at renewal" + (f" ({p.ends_on})." if p.ends_on else "."),
                idle * p.price_per_seat_usd,
                confidence="measured",
                page="ledger",
                action="Open the seat plan",
            )
        )
    # Cards and expenses
    sources = {s.id for s in (await session.scalars(select(UsageSource))).all() if s.enabled}
    charges = (
        await session.scalars(
            select(ExpenseCharge).where(
                ExpenseCharge.day >= since.date().isoformat(),
                ExpenseCharge.currency == "USD",
                ExpenseCharge.app_id != "",
            )
        )
    ).all()
    by_app: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for c in charges:
        if c.source_id in sources:
            by_app[c.app_id][c.employee or c.employee_name or "someone"] += c.amount
    seat_apps = {p.estate_app_id: p for p in plans if p.estate_app_id}
    for app_id, people in by_app.items():
        app = catalog.get(app_id)
        name = app.name if app else app_id
        total = sum(people.values())
        if total <= 0:
            continue
        if app_id in seat_apps:
            p = seat_apps[app_id]
            out.append(
                _item(
                    f"twice:{app_id}",
                    "paid_twice",
                    f"Stop paying twice for {name}",
                    f"{_people(len(people))} paid {_money(total)} for {name} on cards or expenses in the last 30 days, "
                    f"while the company already pays for {p.name}. Give them a seat"
                    + (
                        f" (there are {p.seats - p.active_seats} idle)"
                        if p.active_seats is not None and p.active_seats < p.seats
                        else ""
                    )
                    + " and stop the claims.",
                    total,
                    confidence="measured",
                    page="usage",
                    action="See who pays",
                )
            )
        elif len(people) >= MIN_CARD_PEOPLE:
            out.append(
                _item(
                    f"team:{app_id}",
                    "team_plan",
                    f"Buy a team plan for {name}",
                    f"{_people(len(people))} paid {_money(total)} for {name} on cards or expenses in the last 30 days. "
                    "A company plan is often cheaper per person, and brings admin control, single sign-on and data "
                    "terms. Or move them onto Posterra.",
                    None,
                    spend=total,
                    page="usage",
                    action="See who pays",
                )
            )
    return out


async def _gpu(session: AsyncSession, since: datetime) -> list[dict[str, Any]]:
    """GPU servers that cost money each month but served few or no calls."""
    servers = {s.id: s for s in (await session.scalars(select(ModelServer))).all()}
    costs = [g for g in (await session.scalars(select(GpuCost))).all() if g.server_id in servers and g.monthly_usd > 0]
    if not costs:
        return []
    served = [(m.served_name, m.server_id) for m in (await session.scalars(select(Model))).all()]
    used = set()
    for provider, model in (
        await session.execute(
            select(PromptRecord.provider, PromptRecord.model).where(PromptRecord.received_at >= since).distinct()
        )
    ).all():
        if _provider(provider) == "local":
            used.add(ledger._model_server(model or "", served))
    out = []
    for g in costs:
        if g.server_id in used:
            continue
        s = servers[g.server_id]
        out.append(
            _item(
                f"gpu:{g.server_id}",
                "idle_gpu",
                f"Use or stop {s.name}",
                f"{s.name} costs {_money(g.monthly_usd)} a month and served no calls in the last 30 days. Point an "
                "alias at its models, run a shadow test on it, or scale it down.",
                g.monthly_usd,
                confidence="measured",
                page="models",
                action="Open models",
            )
        )
    return out


async def _calls(session: AsyncSession, since: datetime) -> list[dict[str, Any]]:
    """Call suggestions: repeated prompts that a cache would answer, and failing calls
    that are still billed.
    """
    out = []
    # Repeated prompts: same alias, same messages
    rows = (
        await session.execute(
            select(PromptRecord.model_alias, PromptRecord.prompt, PromptRecord.cost)
            .where(
                PromptRecord.received_at >= since,
                PromptRecord.status == "ok",
                PromptRecord.cost > 0,
                PromptRecord.purged_at.is_(None),
                PromptRecord.prompt.is_not(None),
            )
            .order_by(PromptRecord.id.desc())
            .limit(MAX_RECORDS_SCANNED)
        )
    ).all()
    seen: set[tuple[str, str]] = set()
    repeat: dict[str, list[float]] = defaultdict(lambda: [0, 0.0])
    for alias, prompt, cost in rows:
        if not prompt:
            continue
        h = hashlib.sha256(json.dumps(prompt, sort_keys=True, default=str).encode()).hexdigest()
        if (alias, h) in seen:
            repeat[alias][0] += 1
            repeat[alias][1] += float(cost or 0)
        else:
            seen.add((alias, h))
    for alias, (n, cost) in sorted(repeat.items(), key=lambda x: -x[1][1]):
        if cost < MIN_REPEAT_USD:
            continue
        out.append(
            _item(
                f"repeat:{alias}",
                "repeated_calls",
                f"Cache repeated calls to {alias or 'the gateway'}",
                f"{_s(int(n), 'call')} to {alias or 'the gateway'} in the last 30 days sent exactly the same "
                f"messages as an earlier call, costing {_money(cost)}. Caching the answer in the app or agent "
                "that sends them "
                "saves the repeats. Search the prompt record in Legal discovery to see which apps send them.",
                cost,
                page="discovery",
                action="Find the calls",
            )
        )
    # Failed but billed
    failed = (
        await session.execute(
            select(PromptRecord.key_alias, func.count(), func.coalesce(func.sum(PromptRecord.cost), 0.0))
            .where(PromptRecord.received_at >= since, PromptRecord.status == "failed", PromptRecord.cost > 0)
            .group_by(PromptRecord.key_alias)
        )
    ).all()
    for key, n, cost in sorted(failed, key=lambda x: -float(x[2] or 0)):
        cost = float(cost or 0)
        if cost < MIN_FAILED_USD:
            continue
        who = key or "calls without a key"
        out.append(
            _item(
                f"failed:{key}",
                "failed_calls",
                f"Fix failing calls from {who}",
                f"{_s(int(n), 'call')} from {who} failed in the last 30 days but were still billed, costing "
                f"{_money(cost)}. Timeouts and retries that resend long prompts are the usual cause.",
                cost,
                confidence="measured",
                page="gateway",
                action="Open the key",
            )
        )
    return out


async def suggest(
    session: AsyncSession, now: datetime | None = None, include_dismissed: bool = False
) -> dict[str, Any]:
    """Every way to save found in the last 30 days, biggest saving first, with
    dismissed ones hidden unless asked for, and the totals for those not dismissed.
    """
    now = now or datetime.now(UTC)
    since = now - timedelta(days=WINDOW_DAYS)
    items = [
        *await _models(session, since),
        *await _seats(session, now, since),
        *await _gpu(session, since),
        *await _calls(session, since),
    ]
    hidden = set(await dismissed(session))
    for x in items:
        x["dismissed"] = x["id"] in hidden
    shown = [x for x in items if include_dismissed or not x["dismissed"]]
    shown.sort(key=lambda x: (x["dismissed"], -(x["monthly_saving_usd"] or 0), -(x["spend_usd"] or 0)))
    live = [x for x in items if not x["dismissed"]]
    return {
        "suggestions": shown,
        "totals": {
            "monthly_saving_usd": round(sum(x["monthly_saving_usd"] or 0 for x in live), 2),
            "measured_usd": round(sum(x["monthly_saving_usd"] or 0 for x in live if x["confidence"] == "measured"), 2),
            "count": len(live),
            "dismissed": len(items) - len(live),
        },
    }
