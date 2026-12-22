"""Keep findings, score risk and shape the AI estate views."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import Connection, EstateApp, EstateUse, Setting, now
from . import catalog

STATUSES = ("discovered", "sanctioned", "onboarded", "blocked", "ignored")
DATA_SCOPES = ("Mail.", "Calendars.", "Files.", "Sites.", "Notes.", "Chat.", "ChannelMessage.", "OnlineMeeting")


def _aware(dt: datetime | None) -> datetime | None:
    """The datetime in UTC when it has no time zone, as SQLite returns them."""
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def _parse(value: Any) -> datetime | None:
    """A UTC datetime from a datetime or an ISO string, or None."""
    if isinstance(value, datetime):
        return _aware(value)
    if not value:
        return None
    try:
        return _aware(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except ValueError:
        return None


async def ingest(
    session: AsyncSession,
    observations: list[dict[str, Any]],
    *,
    consent_scan: tuple[Connection, datetime] | None = None,
) -> tuple[int, int]:
    """Merge historical observations and, when complete, replace the tenant's current consent."""
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        # Serialize estate writes, including concurrent imports that discover the same app.
        await session.execute(text("SELECT pg_advisory_xact_lock(7420012)"))
    apps: dict[str, EstateApp] = {a.id: a for a in (await session.scalars(select(EstateApp))).all()}
    uses: dict[tuple[str, str, str], EstateUse] = {
        (u.app_id, u.user, u.source): u for u in (await session.scalars(select(EstateUse))).all()
    }
    seen: set[str] = set()
    new = 0
    stamp = now()
    for o in observations:
        app_id = str(o.get("app_id") or "")[:100]
        if not app_id:
            continue
        known = catalog.get(app_id)
        first = _parse(o.get("first_seen")) or stamp
        last = _parse(o.get("last_seen")) or stamp
        app = apps.get(app_id)
        if app is None:
            app = EstateApp(
                id=app_id,
                name=(known.name if known else str(o.get("app_name") or app_id))[:200],
                category=known.category if known else "unknown",
                status="discovered",
                first_seen=first,
                last_seen=last,
                entra_apps=[],
                scopes=[],
            )
            session.add(app)
            apps[app_id] = app
            new += 1
        seen.add(app_id)
        app.first_seen = min(_aware(app.first_seen) or first, first)
        app.last_seen = max(_aware(app.last_seen) or last, last)
        sp = o.get("entra_sp_id")
        if sp:
            entry = {
                "id": sp,
                "app_id": o.get("entra_app_id") or "",
                "name": o.get("entra_name") or app.name,
                "enabled": bool(o.get("enabled", True)),
            }
            app.entra_apps = [e for e in (app.entra_apps or []) if e.get("id") != sp] + [entry]
        if o.get("source") == "entra-app":
            continue  # the app exists in the tenant; no person to record
        key = (app_id, str(o.get("user") or "")[:300], str(o.get("source") or "")[:120])
        use = uses.get(key)
        if use is None:
            use = EstateUse(
                app_id=key[0], user=key[1], source=key[2], first_seen=first, last_seen=last, events=0, bytes=0
            )
            session.add(use)
            uses[key] = use
        # A rescan of the same window must not double-count: keep the larger.
        use.first_seen = min(_aware(use.first_seen) or first, first)
        use.last_seen = max(_aware(use.last_seen) or last, last)
        use.events = max(use.events or 0, int(o.get("events") or 0))
        use.bytes = max(use.bytes or 0, int(o.get("bytes") or 0))
    if consent_scan is not None:
        connection, started_at = consent_scan
        await _reconcile_consent(session, apps, observations, connection, started_at)
    return len(seen), new


def _tenant_key(connection: Connection) -> str:
    """Which Microsoft tenant a connection reads: its Graph URL, sign-in URL and tenant
    id.
    """
    cfg = connection.config
    return json.dumps(
        [
            str(cfg.get("graph_url") or "https://graph.microsoft.com").rstrip("/").lower(),
            str(cfg.get("login_url") or "https://login.microsoftonline.com").rstrip("/").lower(),
            str(cfg.get("tenant_id") or connection.id).strip().lower(),
        ]
    )


async def _reconcile_consent(
    session: AsyncSession,
    apps: dict[str, EstateApp],
    observations: list[dict[str, Any]],
    connection: Connection,
    started_at: datetime,
) -> None:
    """Replace one tenant's OAuth consent snapshot with this sync's, then set each
    app's scopes and org-wide consent from every tenant's latest snapshot. An older
    sync never overwrites a newer one. Consent saved before snapshots were kept per
    tenant stays until every tenant has synced once.
    """
    setting = await session.get(Setting, "estate.entra_consent_snapshots")
    if setting is None:
        setting = Setting(key="estate.entra_consent_snapshots")
        session.add(setting)
        # Older rows have a combined view with no tenant provenance. Preserve it until
        # each configured Graph tenant has supplied its first complete consent snapshot.
        legacy = {
            app.id: {"scopes": app.scopes or [], "org_consent": bool(app.org_consent)}
            for app in apps.values()
            if app.scopes or app.org_consent
        }
        connections = await session.scalars(select(Connection).where(Connection.type == "microsoft-graph"))
        state = {"tenants": {}, "legacy": legacy, "pending": sorted({_tenant_key(c) for c in connections})}
    else:
        state = json.loads(setting.value)

    tenants = state["tenants"]
    tenant = _tenant_key(connection)
    stamp = started_at.isoformat()
    old = tenants.get(tenant)
    if old and old["started_at"] >= stamp:
        return

    grants: dict[str, dict[str, Any]] = {}
    for observation in observations:
        app_id = str(observation.get("app_id") or "")[:100]
        if observation.get("source") != "entra-consent" or app_id not in apps:
            continue
        entry = grants.setdefault(app_id, {"scopes": [], "org_consent": False})
        entry["scopes"] = sorted(set(entry["scopes"]) | set(observation.get("scopes") or []))
        entry["org_consent"] |= bool(observation.get("org_wide"))
    tenants[tenant] = {"started_at": stamp, "grants": grants}

    state["pending"] = [key for key in state["pending"] if key != tenant]
    if not state["pending"]:
        state["legacy"] = {}
    setting.value = json.dumps(state)

    scopes: dict[str, set[str]] = defaultdict(set)
    org_consent = set()
    for snapshot in [state["legacy"], *(entry["grants"] for entry in tenants.values())]:
        for app_id, grant in snapshot.items():
            scopes[app_id].update(grant["scopes"])
            if grant["org_consent"]:
                org_consent.add(app_id)
    for app in apps.values():
        app.scopes = sorted(scopes.get(app.id, ()))
        app.org_consent = app.id in org_consent


def risk(app: EstateApp, people: int) -> dict[str, Any]:
    """Exposure, 0 to 100, with the reasons a reviewer should read."""
    score = catalog.BASE_RISK.get(app.category, 30)
    reasons = [catalog.CATEGORY_NOTES.get(app.category, "")]
    data = sorted({s for s in (app.scopes or []) if s.startswith(DATA_SCOPES)})
    if data:
        score += 25
        reasons.append(f"Can read company data through Entra ID: {', '.join(data[:6])}.")
    if app.org_consent:
        score += 10
        reasons.append("An admin consented for the whole organisation.")
    if people >= 25:
        score += 15
        reasons.append(f"{people} people use it.")
    elif people >= 5:
        score += 8
        reasons.append(f"{people} people use it.")
    if app.status in ("onboarded", "sanctioned"):
        score -= 30
    if app.status == "blocked":
        score -= 40
    score = max(0, min(100, score))
    level = "high" if score >= 65 else "medium" if score >= 40 else "low"
    return {"score": score, "level": level, "reasons": [r for r in reasons if r]}


async def views(session: AsyncSession) -> list[dict[str, Any]]:
    """Every AI app with the number of people, events and bytes seen and where it was
    seen, as the AI estate page lists them.
    """
    apps = (await session.scalars(select(EstateApp))).all()
    totals = await session.execute(
        select(
            EstateUse.app_id,
            func.count(func.distinct(func.nullif(EstateUse.user, ""))),
            func.sum(EstateUse.events),
            func.sum(EstateUse.bytes),
        ).group_by(EstateUse.app_id)
    )
    by_app = {app_id: (people, events, size) for app_id, people, events, size in totals}
    sources: dict[str, set[str]] = defaultdict(set)
    for app_id, source in await session.execute(select(EstateUse.app_id, EstateUse.source).distinct()):
        sources[app_id].add(source.split(":", 1)[0])
    return [_view(a, *by_app.get(a.id, (0, 0, 0)), sources[a.id]) for a in apps]


def view(app: EstateApp, uses: list[EstateUse]) -> dict[str, Any]:
    """One AI app as the console shows it, from its usage rows."""
    return _view(
        app,
        len({u.user for u in uses if u.user}),
        sum(u.events or 0 for u in uses),
        sum(u.bytes or 0 for u in uses),
        {u.source.split(":", 1)[0] for u in uses},
    )


def _view(app: EstateApp, people: int, events: int, size: int, sources: set[str]) -> dict[str, Any]:
    """An AI app with its catalog details, usage totals, sources, risk and review
    state.
    """
    known = catalog.get(app.id)
    return {
        "id": app.id,
        "name": app.name,
        "vendor": known.vendor if known else "",
        "category": app.category,
        "category_name": catalog.CATEGORIES.get(app.category, app.category),
        "status": app.status,
        "owner": app.owner,
        "notes": app.notes,
        "decided_by": app.decided_by,
        "decided_at": _iso(app.decided_at),
        "first_seen": _iso(app.first_seen),
        "last_seen": _iso(app.last_seen),
        "people": people,
        "events": events,
        "bytes": size,
        "sources": sorted(sources | ({"entra-app"} if app.entra_apps else set())),
        "entra_apps": app.entra_apps or [],
        "scopes": app.scopes or [],
        "org_consent": app.org_consent,
        "onboard": known.onboard if known else "sanction",
        "setup": known.setup if known else "",
        "note": known.note if known and known.note else "",
        "domains": list(known.domains) if known else [],
        "key_id": app.key_id,
        "risk": risk(app, people),
    }


def _iso(dt: datetime | None) -> str | None:
    """An ISO string in UTC, or None."""
    dt = _aware(dt)
    return dt.isoformat() if dt else None
