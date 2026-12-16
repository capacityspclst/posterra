"""AI estate: find every AI app people use, then sanction, onboard or block it.

- Scan an Entra ID connection (enterprise apps, consent grants, sign-ins).
  The scan runs in the Connector Hub, like every call to a business system.
- Import a proxy, firewall or DNS log export.
- Decide per app. *Onboard* issues a Posterra gateway key and shows the steps that
  point the tool at Posterra, so its use gets budgets, policy and the legal record.
  *Block* can also turn off the app's sign-in in Entra ID.

Every decision is in the audit log. People's names stay in the console; the
operations pipeline only ever sees counts.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..connectors import hub
from ..connectors.base import ConnectorError
from ..db import AuditEvent, Connection, EstateApp, EstateScan, EstateUse, get_session, now
from ..estate import catalog, logs, setup, store
from . import keys as keys_router
from .connections import _hub_post

router = APIRouter(prefix="/api/estate", tags=["ai-estate"])


class ScanIn(BaseModel):
    """Scan an Entra ID connection's sign-ins and consents for the last days (at most
    30).
    """

    connection_id: str = Field(min_length=1, max_length=60)
    days: int = Field(default=30, ge=1, le=30)


class ImportIn(BaseModel):
    """A web proxy, firewall or DNS log export to find AI apps in, and where it came from."""

    source: str = Field(default="proxy log", min_length=1, max_length=100)
    content: str = Field(min_length=1)


class DecideIn(BaseModel):
    """An admin's decision about an app (sanctioned, blocked, ignored or back to
    discovered), its owner and notes.
    """

    status: str | None = Field(default=None, pattern="^(discovered|sanctioned|onboarded|blocked|ignored)$")
    owner: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)


class BlockIn(BaseModel):
    """Why an app is blocked, and optionally the Entra ID connection to turn its
    sign-in off through.
    """

    reason: str = Field(default="", max_length=500)
    # Also turn off the app's sign-in in Entra ID through this connection
    connection_id: str = Field(default="", max_length=60)


class OnboardIn(BaseModel):
    """The Posterra key an app gets when it is moved behind Posterra: owner, aliases,
    budget and expiry.
    """

    owner_type: str = Field(default="workspace", pattern="^(user|workspace|service)$")
    owner: str = Field(min_length=1, max_length=200)
    workspace: str = Field(default="", max_length=200)
    models: list[str] = Field(min_length=1)
    budget_usd: float = Field(default=0, ge=0)
    budget_duration: str = Field(default="30d", pattern=keys_router.DURATION)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


async def _app(session: AsyncSession, app_id: str) -> EstateApp:
    """An AI estate app by id, or a 404."""
    app = await session.get(EstateApp, app_id)
    if app is None:
        raise HTTPException(404, "That app isn't in the AI estate.")
    return app


async def _uses(session: AsyncSession, app_id: str) -> list[EstateUse]:
    """Who used an app, from every scan and import."""
    return list((await session.scalars(select(EstateUse).where(EstateUse.app_id == app_id))).all())


def _scan_out(s: EstateScan) -> dict[str, Any]:
    """A scan or import for the console: where from, when, by whom and what it found."""
    return {
        "id": s.id,
        "kind": s.kind,
        "source": s.source,
        "started_at": store._iso(s.started_at),
        "finished_at": store._iso(s.finished_at),
        "outcome": s.outcome,
        "message": s.message,
        "steps": s.steps or [],
        "apps_found": s.apps_found,
        "new_apps": s.new_apps,
        "by": s.by,
    }


# ------------------------------------------------------------------ read
@router.get("/catalog")
async def get_catalog(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The AI apps Posterra recognises, and their categories."""
    return {"apps": [a.public() for a in catalog.APPS], "categories": catalog.CATEGORIES}


@router.get("")
async def overview(session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)) -> dict:
    """The AI estate: every app found, riskiest undecided first, people using AI,
    recent scans and the connections that can scan (admins only).
    """
    apps = await store.views(session)
    apps.sort(key=lambda a: (a["status"] != "discovered", -a["risk"]["score"], -a["people"], a["name"].lower()))
    people = await session.scalar(select(func.count(EstateUse.user.distinct())).where(EstateUse.user != ""))
    scans = (await session.scalars(select(EstateScan).order_by(EstateScan.started_at.desc()).limit(10))).all()
    conns = (
        await session.scalars(select(Connection).where(Connection.type == "microsoft-graph").order_by(Connection.name))
    ).all()
    counts = {s: sum(1 for a in apps if a["status"] == s) for s in store.STATUSES}
    return {
        "summary": {
            "apps": len(apps),
            "people": people,
            "undecided_high_risk": sum(1 for a in apps if a["status"] == "discovered" and a["risk"]["level"] == "high"),
            "onboardable": sum(1 for a in apps if a["status"] == "discovered" and a["onboard"] == "gateway"),
            "by_status": counts,
        },
        "apps": apps,
        "scans": [_scan_out(s) for s in scans],
        "entra_connections": [
            {
                "id": c.id,
                "name": c.name,
                "enabled": c.enabled,
                "can_block": c.allow_write and "disable_enterprise_app" in (c.enabled_actions or []),
            }
            for c in conns
        ],
    }


@router.get("/apps/{app_id}")
async def app_detail(
    app_id: str, session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """One app with the people using it, how and when, and its risk."""
    app = await _app(session, app_id)
    uses = await _uses(session, app_id)
    people: dict[str, dict[str, Any]] = {}
    for u in uses:
        p = people.setdefault(
            u.user, {"user": u.user, "sources": [], "events": 0, "bytes": 0, "first_seen": None, "last_seen": None}
        )
        p["sources"] = sorted(set(p["sources"]) | {u.source})
        p["events"] += u.events or 0
        p["bytes"] += u.bytes or 0
        f, last = store._iso(u.first_seen), store._iso(u.last_seen)
        p["first_seen"] = min(x for x in (p["first_seen"], f) if x) if (p["first_seen"] or f) else None
        p["last_seen"] = max(x for x in (p["last_seen"], last) if x) if (p["last_seen"] or last) else None
    events = (
        await session.scalars(
            select(AuditEvent).where(AuditEvent.target == f"estate:{app_id}").order_by(AuditEvent.at.desc()).limit(50)
        )
    ).all()
    history = [
        {"at": store._iso(e.at), "actor": e.actor, "action": e.action, "outcome": e.outcome, "detail": e.detail}
        for e in events
    ]
    view = store.view(app, uses)
    known = catalog.get(app_id)
    return {
        **view,
        "people_detail": sorted(people.values(), key=lambda p: (p["user"] == "", -p["events"], p["user"])),
        "catalog": known.public() if known else None,
        "history": history,
    }


# ------------------------------------------------------------------ find
@router.post("/scan")
async def scan_entra(
    body: ScanIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Scan an Entra ID connection for AI apps people sign in to or consented to.
    Audited, failures too.
    """
    conn = await session.get(Connection, body.connection_id)
    if conn is None or conn.type != "microsoft-graph":
        raise HTTPException(404, "Pick a Microsoft Entra ID connection to scan.")
    scan = EstateScan(kind="entra", source=conn.name, by=who.username, started_at=now())
    try:
        if settings.connector_hub_url:
            result = await _hub_post(
                settings,
                f"/internal/hub/connections/{conn.id}/ai-estate-scan",
                {"days": body.days, "caller": {"via": "console", "name": who.username, "admin": True}},
                request,
            )
        else:
            caller = hub.Caller(via="console", name=who.username, admin=True, trace=hub.trace_headers(request.headers))
            result = await hub.scan_estate(
                session, conn, body.days, caller, settings.encryption_key, settings.connector_secret_dir
            )
    except ConnectorError as exc:
        scan.outcome, scan.message, scan.finished_at = "failed", str(exc), now()
        session.add(scan)
        await session.commit()
        await audit.record(who.username, "estate.scan", conn.id, {"error": str(exc)}, "failed")
        raise HTTPException(exc.status if exc.status in (400, 403, 404, 429, 503) else 502, str(exc)) from exc
    except HTTPException as exc:
        scan.outcome, scan.message, scan.finished_at = "failed", str(exc.detail), now()
        session.add(scan)
        await session.commit()
        await audit.record(who.username, "estate.scan", conn.id, {"error": str(exc.detail)}, "failed")
        raise
    steps = result.get("steps") or []
    complete = {step["step"] for step in steps if step.get("ok")}
    consent_scan = (conn, scan.started_at) if {"Enterprise apps", "Consent grants"} <= complete else None
    found, new = await store.ingest(session, result.get("observations") or [], consent_scan=consent_scan)
    failed = [s for s in steps if not s.get("ok")]
    scan.outcome = "ok" if not failed else ("failed" if len(failed) == len(steps) else "partial")
    scan.steps, scan.apps_found, scan.new_apps, scan.finished_at = steps, found, new, now()
    scan.message = f"Found {found} AI app{'s' if found != 1 else ''}, {new} new."
    session.add(scan)
    await session.commit()
    detail = {"days": body.days, "apps": found, "new": new, "failed_steps": [s.get("step") for s in failed]}
    await audit.record(who.username, "estate.scan", conn.id, detail, "failed" if scan.outcome == "failed" else "ok")
    return _scan_out(scan)


@router.post("/import")
async def import_log(
    body: ImportIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Find AI apps in a pasted log export. Audited."""
    source = body.source.strip()
    try:
        observations, stats = logs.parse(body.content, source)
    except logs.LogError as exc:
        raise HTTPException(400, str(exc)) from exc
    found, new = await store.ingest(session, observations)
    scan = EstateScan(
        kind="log",
        started_at=now(),
        source=source,
        by=who.username,
        finished_at=now(),
        apps_found=found,
        new_apps=new,
        steps=[
            {
                "step": "Log import",
                "ok": True,
                "count": stats["matched"],
                "message": f"Read {stats['lines']} lines ({stats['format']}); {stats['matched']} reached AI apps.",
            }
        ],
        message=f"Found {found} AI app{'s' if found != 1 else ''}, {new} new.",
    )
    session.add(scan)
    await session.commit()
    await audit.record(who.username, "estate.import", source, {**stats, "new": new})
    return _scan_out(scan)


# ------------------------------------------------------------------ decide
@router.patch("/apps/{app_id}")
async def decide(
    app_id: str,
    body: DecideIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Record a decision about an app, its owner or notes. Onboarding goes through
    Onboard, which issues the key. Audited.
    """
    app = await _app(session, app_id)
    before = app.status
    if body.status == "onboarded" and not app.key_id:
        raise HTTPException(400, "Onboard an app with Onboard, which issues its Posterra key.")
    if body.status is not None and body.status != app.status:
        app.status, app.decided_by, app.decided_at = body.status, who.username, now()
    if body.owner is not None:
        app.owner = body.owner.strip()
    if body.notes is not None:
        app.notes = body.notes
    await session.commit()
    await audit.record(
        who.username,
        "estate.decide",
        f"estate:{app_id}",
        {"from": before, "to": app.status, "owner": app.owner},
    )
    return store.view(app, await _uses(session, app_id))


@router.post("/apps/{app_id}/block")
async def block(
    app_id: str,
    body: BlockIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Block an app, and optionally turn off its sign-in in Entra ID through a
    connection. Audited.
    """
    app = await _app(session, app_id)
    results: list[dict[str, Any]] = []
    if body.connection_id:
        conn = await session.get(Connection, body.connection_id)
        if conn is None or conn.type != "microsoft-graph":
            raise HTTPException(404, "Pick a Microsoft Entra ID connection.")
        if not app.entra_apps:
            raise HTTPException(400, f"{app.name} has no enterprise app in Entra ID to turn off.")
        updated = [dict(e) for e in app.entra_apps]
        for e in updated:
            args = {"service_principal_id": e["id"], "enabled": False}
            try:
                if settings.connector_hub_url:
                    await _hub_post(
                        settings,
                        f"/internal/hub/connections/{conn.id}/invoke",
                        {
                            "action": "disable_enterprise_app",
                            "args": args,
                            "caller": {"via": "console", "name": who.username, "admin": True},
                        },
                        request,
                    )
                else:
                    caller = hub.Caller(
                        via="console", name=who.username, admin=True, trace=hub.trace_headers(request.headers)
                    )
                    await hub.invoke(
                        session,
                        conn,
                        "disable_enterprise_app",
                        args,
                        caller,
                        settings.encryption_key,
                        settings.connector_secret_dir,
                    )
                e["enabled"] = False
                results.append({"entra_app": e["name"], "ok": True, "message": "Sign-in turned off in Entra ID."})
            except (ConnectorError, HTTPException) as exc:
                msg = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
                results.append({"entra_app": e["name"], "ok": False, "message": msg})
        app.entra_apps = updated
    app.status, app.decided_by, app.decided_at = "blocked", who.username, now()
    if body.reason:
        app.notes = (app.notes + "\n" if app.notes else "") + f"Blocked: {body.reason}"
    await session.commit()
    ok = all(r["ok"] for r in results)
    await audit.record(
        who.username,
        "estate.block",
        f"estate:{app_id}",
        {"reason": body.reason, "entra": results},
        "ok" if ok else "failed",
    )
    return {**store.view(app, await _uses(session, app_id)), "entra_results": results}


@router.post("/apps/{app_id}/onboard")
async def onboard(
    app_id: str,
    body: OnboardIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Move an app behind Posterra: issue it a gateway key so its calls go through
    Posterra. Only apps that can use a gateway. Audited.
    """
    app = await _app(session, app_id)
    known = catalog.get(app_id)
    if known is None or known.onboard != "gateway":
        raise HTTPException(
            400,
            f"{app.name} runs on its own service, so Posterra can't carry its traffic. Sanction or block it instead.",
        )
    issued = await keys_router.issue_key(
        keys_router.KeyIn(
            owner_type=body.owner_type,
            owner=body.owner,
            name=f"{app.name} (onboarded)"[:80],
            description=f"Onboarded from the AI estate page: {app.name} now goes through Posterra.",
            workspace=body.workspace,
            models=body.models,
            budget_usd=body.budget_usd,
            budget_duration=body.budget_duration,
            expires_in_days=body.expires_in_days,
        ),
        session,
        who,
    )
    app = await _app(session, app_id)
    app.status, app.key_id, app.decided_by, app.decided_at = "onboarded", issued["id"], who.username, now()
    if not app.owner:
        app.owner = body.owner
    await session.commit()
    await audit.record(
        who.username,
        "estate.onboard",
        f"estate:{app_id}",
        {"key_id": issued["id"], "owner_type": body.owner_type, "owner": body.owner, "models": issued["models"]},
    )
    return {
        "app": store.view(app, await _uses(session, app_id)),
        "key": issued["key"],
        "key_id": issued["id"],
        "steps": setup.steps(known.setup, settings.gateway_public_url, issued["key"], issued["models"]),
    }


@router.get("/apps/{app_id}/steps")
async def app_steps(
    app_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """What to do about an app: setup steps (with a key placeholder) or sanction advice."""
    app = await _app(session, app_id)
    view = store.view(app, await _uses(session, app_id))
    known = catalog.get(app_id)
    if known and known.onboard == "gateway":
        return {
            "onboard": True,
            "steps": setup.steps(known.setup, settings.gateway_public_url, "<your Posterra key>", []),
        }
    return {"onboard": False, "steps": setup.sanction_steps(view)}
