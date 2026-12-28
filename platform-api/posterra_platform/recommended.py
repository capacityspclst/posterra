"""Recommended setup (S1 in docs/runs-itself.md): the settings a company of 50 to
500 people starts with, applied in one click from the console's setup checklist.

Each item says whether it is already in place, from the live settings, so the
list is never out of date. Applying turns on only the items asked for, one at a
time: one that fails (the policy engine not answering, say) doesn't stop the
rest. Nothing is ever turned off, and every change is audited the same way as
when an admin makes it on its own page.

Items that need parts Posterra doesn't have yet (the emergency stop's
break-glass key, scheduled backups) are listed as coming, so the admin sees the
whole recommendation.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import audit, coding_keys
from .config import Settings
from .db import Policy, Setting, now
from .policy import service
from .policy.engine import TEMPLATES, PolicyError
from .routers.agents import APPROVAL_KEY, approval_required

AUDIENCE = "a company of 50 to 500 people"
SECRETS = next(t for t in TEMPLATES if t["id"] == "block-secrets")
# What the Block secrets template checks: a live policy that does is the item done.
SECRETS_SIGNAL = "input.detections.secrets"
BUDGET_USD = 50.0
BUDGET_DURATION = "30d"
APPLICABLE = ("secrets", "approval", "budget")


class ApplyError(Exception):
    """An item that couldn't be applied, with a message for the admin."""


async def _secrets_policy(session: AsyncSession) -> Policy | None:
    """The published policy that blocks secrets: live ones first, else one switched off."""
    rows = (await session.scalars(select(Policy).where(Policy.rego.contains(SECRETS_SIGNAL)))).all()
    live = [p for p in rows if p.mode in ("monitor", "enforce")]
    return (live or rows or [None])[0]


def _duration_words(d: str) -> str:
    """30d as "30 days", 12h as "12 hours"."""
    unit = {"s": "second", "m": "minute", "h": "hour", "d": "day"}.get(d[-1:], "")
    n = d[:-1]
    return f"{n} {unit}{'' if n == '1' else 's'}" if unit and n.isdigit() else d


async def state(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    """Each recommended item, whether it's in place, and what applying it does."""
    policy = await _secrets_policy(session)
    secrets_on = policy is not None and policy.mode in ("monitor", "enforce")
    approval_on = await approval_required(session, settings)
    budget_usd, budget_duration = await coding_keys.person_budget(session, settings)
    studio = settings.studio_enabled
    items = [
        {
            "id": "secrets",
            "title": "Block secrets, in monitor mode",
            "what": (
                "Watches every model call, connector action and coding-agent action for API keys, tokens, "
                "private keys and passwords, and logs what it would have blocked. Nothing is blocked until you "
                "switch it to enforce on the Policies page."
            ),
            "state": "done" if secrets_on else "todo",
            "now": f"On, in {policy.mode} mode ({policy.name})." if secrets_on and policy else "",
            "page": "policies",
        },
        {
            "id": "approval",
            "title": "Approval before publishing",
            "what": (
                "A reviewer approves each agent before it's first published. Admins can still publish "
                "directly." + ("" if studio else " It applies when Studio, the agent builder, is turned on.")
            ),
            "state": "done" if approval_on else "todo",
            "now": "On." if approval_on else "",
            "page": "approvals",
        },
        {
            "id": "budget",
            "title": "A budget per person",
            "what": (
                "Each person's key for coding tools starts with a spending limit that resets every period. "
                "Keys people already have keep theirs; change one under Gateway, Keys and budgets."
            ),
            "state": "done" if budget_usd > 0 else "todo",
            "now": f"${budget_usd:g} every {_duration_words(budget_duration)}." if budget_usd > 0 else "",
            "page": "gateway",
            "budget_usd": budget_usd if budget_usd > 0 else BUDGET_USD,
            "budget_duration": budget_duration if budget_usd > 0 else BUDGET_DURATION,
        },
        {
            "id": "break-glass",
            "title": "An emergency-stop break-glass key",
            "what": "A named key that keeps working during an emergency stop, for the people who fix things.",
            "state": "later",
            "now": "Comes with the emergency stop.",
        },
        {
            "id": "backups",
            "title": "A backup schedule",
            "what": "Encrypted backups every night, with a weekly test restore that proves they work.",
            "state": "later",
            "now": "Comes with proven backups in 0.9.",
        },
    ]
    applicable = [i for i in items if i["id"] in APPLICABLE]
    return {
        "audience": AUDIENCE,
        "items": items,
        "done": sum(i["state"] == "done" for i in applicable),
        "of": len(applicable),
    }


async def _apply_secrets(session: AsyncSession, who: str) -> str:
    """Turn on blocking secrets in monitor mode: switch the existing policy back on, or
    publish one from the template. An admin's own drafts are never touched.
    """
    policy = await _secrets_policy(session)
    if policy is not None and policy.mode in ("monitor", "enforce"):
        return f"Already on, in {policy.mode} mode."
    if policy is not None:
        before, policy.mode = policy.mode, "monitor"
        await session.commit()
        await audit.record(
            who, "policy.mode", policy.id, {"from": before, "to": "monitor", "version": policy.version, "via": "setup"}
        )
        await _sync(session)
        return f"Turned {policy.name} back on, in monitor mode."
    base, n = "block-secrets", 2
    pid = base
    while await session.get(Policy, pid):
        pid, n = f"{base}-{n}", n + 1
    try:
        err = await service.engine().check(pid, SECRETS["rego"])
    except PolicyError as exc:
        raise ApplyError(str(exc)) from exc
    if err:
        raise ApplyError(f"The policy engine refused the template: {err}")
    points = sorted(SECRETS["points"])
    p = Policy(
        id=pid,
        name=SECRETS["name"],
        description=SECRETS["description"],
        draft=SECRETS["rego"],
        rego=SECRETS["rego"],
        draft_points=points,
        points=points,
        mode="monitor",
        version=1,
        published_at=now(),
        published_by=who,
        created_by=who,
        updated_by=who,
    )
    session.add(p)
    await session.commit()
    sha = service.draft_sha(p.rego)
    await audit.record(who, "policy.create", pid, {"template": SECRETS["id"], "sha": sha, "via": "setup"})
    # Monitor mode only logs, so it goes live without a replay first.
    await audit.record(
        who,
        "policy.publish",
        pid,
        {"mode": "monitor", "version": 1, "sha": sha, "points": points, "replayed": False, "via": "setup"},
    )
    await _sync(session)
    return "Published Block secrets in monitor mode."


async def _sync(session: AsyncSession) -> None:
    """Push the live policies to the engine, or say it didn't take them yet."""
    try:
        await service.sync(session, force=True)
    except PolicyError as exc:
        raise ApplyError(f"Saved, but the policy engine didn't take it yet: {exc}") from exc


async def _apply_approval(session: AsyncSession, settings: Settings, who: str) -> str:
    """Turn on approval before publishing."""
    if await approval_required(session, settings):
        return "Already on."
    row = await session.get(Setting, APPROVAL_KEY)
    if row is None:
        row = Setting(key=APPROVAL_KEY)
        session.add(row)
    row.flag = True
    await session.commit()
    await audit.record(who, "agents.approval_setting", "agents", {"required": True, "via": "setup"})
    return "Turned on."


async def _apply_budget(session: AsyncSession, who: str, usd: float, duration: str) -> str:
    """Set the budget each person's coding-tools key starts with."""
    row = await session.get(Setting, coding_keys.BUDGET_SETTING)
    if row is not None and (row.number, row.value) == (usd, duration):
        return f"Already ${usd:g} every {_duration_words(duration)}."
    if row is None:
        row = Setting(key=coding_keys.BUDGET_SETTING)
        session.add(row)
    row.number, row.value = usd, duration
    await session.commit()
    await audit.record(
        who, "keys.person_budget", "keys", {"budget_usd": usd, "budget_duration": duration, "via": "setup"}
    )
    return f"New keys start with ${usd:g} every {_duration_words(duration)}."


async def apply(
    session: AsyncSession,
    settings: Settings,
    who: str,
    items: list[str] | None,
    budget_usd: float = BUDGET_USD,
    budget_duration: str = BUDGET_DURATION,
) -> dict[str, Any]:
    """Apply the items asked for (all that apply when none are named), each on its own.
    Returns the new state and what happened to each item.
    """
    wanted = [i for i in APPLICABLE if items is None or i in items]
    results: dict[str, dict[str, Any]] = {}
    for item in wanted:
        try:
            if item == "secrets":
                message = await _apply_secrets(session, who)
            elif item == "approval":
                message = await _apply_approval(session, settings, who)
            else:
                message = await _apply_budget(session, who, budget_usd, budget_duration)
            results[item] = {"ok": True, "message": message}
        except ApplyError as exc:
            await session.rollback()
            results[item] = {"ok": False, "message": str(exc)}
    return {**await state(session, settings), "results": results}
