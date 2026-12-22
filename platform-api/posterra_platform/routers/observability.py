"""Observability: AIOps destinations, the collector's health, and alerts.

Admins manage destinations here (console: Observability page). Every change
is stored as desired state, then applied: the Platform API renders the
collector overlay and Secret, writes them through the Kubernetes API and rolls
the collector. Secrets are write-only, as on the Connections page.

Alertmanager posts alerts to /internal/alerts; they are stored and forwarded
to every alert destination (ServiceNow, PagerDuty, Teams, webhook).
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import re
from datetime import timedelta
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from .. import observability as O
from ..adapters.kube import KubeError
from ..addons import HOW
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..crypto import decrypt, encrypt
from ..db import AlertEvent, ObservabilityDestination, Setting, get_session, now, sessions
from ..deps import adapters

router = APIRouter(tags=["observability"])
log = logging.getLogger("posterra.observability")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$")
APPLIED = "observability.applied_hash"
SEEDED = "observability.seeded"


class DestinationIn(BaseModel):
    """A destination's name, settings (secrets included), the signals it receives and
    whether it is on.
    """

    name: str = Field(min_length=1, max_length=200)
    settings: dict[str, Any] = Field(default_factory=dict)
    signals: list[str] = Field(default_factory=list)
    enabled: bool = True


class DestinationCreate(DestinationIn):
    """A new destination: the settings plus its type and optional id."""

    id: str = Field(default="", max_length=40)
    type: str


class DestinationPatch(BaseModel):
    """Changes to a destination. Fields left out stay as they are; an empty secret
    keeps the stored one.
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    settings: dict[str, Any] | None = None
    signals: list[str] | None = None
    enabled: bool | None = None


class TestIn(BaseModel):
    """Settings to test before saving. With id, empty secret fields use that
    destination's stored secrets.
    """

    type: str
    settings: dict[str, Any] = Field(default_factory=dict)
    signals: list[str] = Field(default_factory=list)
    # Use the stored secrets of this destination for fields left empty
    id: str = ""


# ------------------------------------------------------------------ helpers
def _secrets(row: ObservabilityDestination, key: str) -> dict[str, str]:
    """A destination's decrypted secrets."""
    return json.loads(decrypt(key, row.secrets_encrypted)) if row.secrets_encrypted else {}


def _store_secrets(row: ObservabilityDestination, key: str, values: dict[str, str]) -> None:
    """Merge secrets into a destination and encrypt them. Empty values keep what is
    stored, because secret fields are write-only in the console.
    """
    current = _secrets(row, key)
    for k, v in values.items():
        if v == "":
            continue  # empty = keep what's stored (write-only fields)
        current[k] = v
    row.secrets_encrypted = encrypt(key, json.dumps(current)) if current else ""


def to_dest(row: ObservabilityDestination, key: str) -> O.Dest:
    """A stored destination with its secrets, ready to configure or test."""
    return O.Dest(
        id=row.id,
        type=row.type,
        values={**(row.config or {}), **_secrets(row, key)},
        signals=list(row.signals or []),
        enabled=row.enabled,
    )


def _view(row: ObservabilityDestination, key: str, stats: dict[str, dict[str, float]] | None = None) -> dict[str, Any]:
    """A destination for the console: settings, which secrets are set (never their
    values), its last test and what the collector has sent to it.
    """
    t = O.TYPES.get(row.type)
    stored = _secrets(row, key)
    out = {
        "id": row.id,
        "name": row.name,
        "type": row.type,
        "type_name": t.name if t else row.type,
        "settings": dict(row.config or {}),
        "secrets_set": {f.name: bool(stored.get(f.name)) for f in (t.fields if t else ()) if f.secret},
        "signals": list(row.signals or []),
        "enabled": row.enabled,
        "created_by": row.created_by,
        "updated_at": row.updated_at,
        "last_test": {
            "at": row.last_test_at,
            "ok": row.last_test_ok,
            "message": row.last_test_message,
        }
        if row.last_test_at
        else None,
    }
    if stats is not None and t and any(s in O.TELEMETRY for s in row.signals or []):
        out["stats"] = O.stats_for(to_dest(row, key), stats)
    return out


def _default_signals(type_: str) -> list[str]:
    """Every signal a destination type takes."""
    return list(O.get_type(type_).signals)


async def _all(session: AsyncSession, key: str) -> list[O.Dest]:
    """Every stored destination with its secrets."""
    rows = (await session.scalars(select(ObservabilityDestination))).all()
    return [to_dest(r, key) for r in rows]


async def apply(session: AsyncSession, settings: Settings, force: bool = False) -> dict[str, Any]:
    """Render the enabled destinations and hand them to the collector."""
    dests = await _all(session, settings.encryption_key)
    overlay, env = O.render(dests, settings.otel_persistent_queue)
    digest = O.config_hash(overlay, env)
    current = await session.get(Setting, APPLIED)
    if current and current.value == digest and not force:
        return {"applied": False, "hash": digest, "message": "The collector already has this configuration."}
    kube = adapters().kube
    if not kube.available:
        return {"applied": False, "hash": digest, "message": "Not running in Kubernetes; nothing to apply."}
    await kube.apply(
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {
                "name": settings.otel_destinations_secret,
                "labels": {"app.kubernetes.io/part-of": "posterra"},
            },
            "type": "Opaque",
            # data, not stringData: server-side apply then removes keys of
            # destinations that were deleted.
            "data": {k: base64.b64encode(v.encode()).decode() for k, v in env.items()},
        }
    )
    await kube.apply(
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {
                "name": settings.otel_destinations_configmap,
                "labels": {"app.kubernetes.io/part-of": "posterra"},
            },
            # JSON is valid YAML; the collector merges this over its base config.
            "data": {"destinations.yaml": json.dumps(overlay, indent=2, sort_keys=True) if overlay else "{}"},
        }
    )
    await kube.restart(settings.otel_collector_deployment, digest)
    if current:
        current.value = digest
    else:
        session.add(Setting(key=APPLIED, value=digest))
    await session.commit()
    return {"applied": True, "hash": digest, "message": "The collector is restarting with the new destinations."}


async def _apply_logged(session: AsyncSession, settings: Settings, who: str) -> dict[str, Any]:
    """Apply destinations to the collector and audit it. A Kubernetes error is
    reported, not raised: the destination is saved either way.
    """
    try:
        result = await apply(session, settings)
    except KubeError as exc:
        await audit.record(who, "observability.apply", "collector", {"error": str(exc)[:300]}, "failed")
        return {"applied": False, "message": f"Saved, but the collector wasn't updated: {exc}"[:400]}
    if result.get("applied"):
        await audit.record(who, "observability.apply", "collector", {"hash": result["hash"]})
    return result


def _check_settings(settings: Settings) -> None:
    """409 when observability is turned off in the chart."""
    if not settings.observability_enabled:
        raise HTTPException(409, "Dashboards, an add-on, aren't turned on in this installation. " + HOW)


# ------------------------------------------------------------------ status
async def _collector(settings: Settings) -> tuple[dict[str, Any], dict[str, dict[str, float]]]:
    """Whether the OpenTelemetry collector is healthy, and its exporter stats from its
    own metrics.
    """
    info: dict[str, Any] = {"ok": False, "message": ""}
    stats: dict[str, dict[str, float]] = {}
    try:
        async with httpx.AsyncClient(timeout=5.0) as c:
            r = await c.get(settings.otel_collector_health_url)
            info["ok"] = r.status_code == 200
            info["message"] = "Running" if info["ok"] else f"Health check answered {r.status_code}"
            m = await c.get(settings.otel_collector_metrics_url)
            if m.status_code == 200:
                stats = O.exporter_stats(m.text)
    except httpx.HTTPError as exc:
        info["message"] = f"Not reachable: {exc.__class__.__name__}"
    info["exporters"] = stats
    return info, stats


@router.get("/api/observability")
async def status(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """The Observability page: the collector's health, every destination with its
    stats, what was last applied and the destination types (admins only).
    """
    if not settings.observability_enabled:
        return {"enabled": False, "destinations": [], "catalog": O.catalog()}
    collector, stats = await _collector(settings)
    rows = (await session.scalars(select(ObservabilityDestination).order_by(ObservabilityDestination.name))).all()
    applied = await session.get(Setting, APPLIED)
    return {
        "enabled": True,
        "collector": collector,
        "applied_hash": applied.value if applied else "",
        "links": {"grafana": settings.grafana_public_url, "traces": settings.traces_public_url},
        "destinations": [_view(r, settings.encryption_key, stats) for r in rows],
        "catalog": O.catalog(),
    }


@router.get("/api/observability/catalog")
async def get_catalog(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Every destination type for the Add destination form."""
    return O.catalog()


# ------------------------------------------------------------- destinations
@router.post("/api/observability/destinations", status_code=201)
async def create(
    body: DestinationCreate,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Create a destination and apply it to the collector. Audited."""
    _check_settings(settings)
    row = await _create(session, settings, body, who.username)
    result = await _apply_logged(session, settings, who.username)
    return {**_view(row, settings.encryption_key), "apply": result}


async def _create(
    session: AsyncSession, settings: Settings, body: DestinationCreate, who: str
) -> ObservabilityDestination:
    """Validate and store a new destination; its id comes from the name unless given.
    Audited.
    """
    try:
        t = O.get_type(body.type)
    except O.DestinationError as exc:
        raise HTTPException(400, str(exc)) from exc
    dest_id = body.id or re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")[:40]
    if not ID_RE.match(dest_id):
        raise HTTPException(400, "The id must be 3 to 40 lowercase letters, digits or hyphens.")
    if await session.get(ObservabilityDestination, dest_id):
        raise HTTPException(409, f"A destination with id {dest_id} already exists.")
    config, secrets = O.split_values(t.type, body.settings)
    signals = body.signals or _default_signals(t.type)
    try:
        O.check(O.Dest(dest_id, t.type, {**config, **secrets}, signals, body.enabled))
    except O.DestinationError as exc:
        raise HTTPException(400, str(exc)) from exc
    row = ObservabilityDestination(
        id=dest_id, name=body.name, type=t.type, config=config, signals=signals, enabled=body.enabled, created_by=who
    )
    _store_secrets(row, settings.encryption_key, secrets)
    session.add(row)
    await session.commit()
    await audit.record(who, "observability.destination.create", dest_id, {"type": t.type, "signals": signals})
    return row


@router.patch("/api/observability/destinations/{dest_id}")
async def update(
    dest_id: str,
    body: DestinationPatch,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Change a destination and apply it to the collector. Audited."""
    _check_settings(settings)
    row = await session.get(ObservabilityDestination, dest_id)
    if row is None:
        raise HTTPException(404, "No such destination.")
    if body.name is not None:
        row.name = body.name
    if body.signals is not None:
        row.signals = body.signals
    if body.enabled is not None:
        row.enabled = body.enabled
    if body.settings is not None:
        config, secrets = O.split_values(row.type, body.settings)
        row.config = {**(row.config or {}), **config}
        _store_secrets(row, settings.encryption_key, secrets)
    try:
        O.check(to_dest(row, settings.encryption_key))
    except O.DestinationError as exc:
        await session.rollback()
        raise HTTPException(400, str(exc)) from exc
    row.updated_at = now()
    await session.commit()
    changed = sorted(k for k, v in body.model_dump(exclude_none=True).items() if k != "settings") + (
        ["settings"] if body.settings else []
    )
    await audit.record(who.username, "observability.destination.update", dest_id, {"changed": changed})
    result = await _apply_logged(session, settings, who.username)
    return {**_view(row, settings.encryption_key), "apply": result}


@router.delete("/api/observability/destinations/{dest_id}")
async def delete(
    dest_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Delete a destination and apply the change to the collector. Audited."""
    _check_settings(settings)
    row = await session.get(ObservabilityDestination, dest_id)
    if row is None:
        raise HTTPException(404, "No such destination.")
    await session.delete(row)
    await session.commit()
    await audit.record(who.username, "observability.destination.delete", dest_id, {"type": row.type})
    return {"deleted": dest_id, "apply": await _apply_logged(session, settings, who.username)}


async def _record_test(session: AsyncSession, row: ObservabilityDestination, ok: bool, message: str) -> None:
    """Keep a test's result on the destination."""
    row.last_test_at, row.last_test_ok, row.last_test_message = now(), ok, message[:1000]
    await session.commit()


@router.post("/api/observability/destinations/{dest_id}/test")
async def test_saved(
    dest_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Test a saved destination for real and keep the result. Audited."""
    row = await session.get(ObservabilityDestination, dest_id)
    if row is None:
        raise HTTPException(404, "No such destination.")
    ok, message = await O.probe(to_dest(row, settings.encryption_key))
    await _record_test(session, row, ok, message)
    await audit.record(who.username, "observability.destination.test", dest_id, {"ok": ok}, "ok" if ok else "failed")
    return {"ok": ok, "message": message}


@router.post("/api/observability/test")
async def test_form(
    body: TestIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Test settings before saving them. Empty secret fields use the stored ones."""
    try:
        config, secrets = O.split_values(body.type, body.settings)
    except O.DestinationError as exc:
        raise HTTPException(400, str(exc)) from exc
    values = {**config, **{k: v for k, v in secrets.items() if v}}
    if body.id and (row := await session.get(ObservabilityDestination, body.id)) and row.type == body.type:
        values = {**(row.config or {}), **_secrets(row, settings.encryption_key), **values}
    ok, message = await O.probe(
        O.Dest(body.id or "test", body.type, values, body.signals or _default_signals(body.type))
    )
    return {"ok": ok, "message": message}


@router.post("/api/observability/apply")
async def apply_now(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Push the collector configuration again even if nothing changed. Audited."""
    _check_settings(settings)
    try:
        result = await apply(session, settings, force=True)
    except KubeError as exc:
        raise HTTPException(502, str(exc)) from exc
    await audit.record(who.username, "observability.apply", "collector", {"hash": result["hash"], "forced": True})
    return result


# ------------------------------------------------------------------ alerts
@router.get("/api/observability/alerts")
async def alerts(
    limit: int = Query(default=50, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> list[dict[str, Any]]:
    """Recent alerts Posterra received and where each was delivered."""
    rows = (await session.scalars(select(AlertEvent).order_by(AlertEvent.id.desc()).limit(limit))).all()
    return [
        {
            "id": r.id,
            "at": r.at,
            "name": r.name,
            "status": r.status,
            "severity": r.severity,
            "summary": r.summary,
            "labels": r.labels,
            "delivered": r.delivered,
        }
        for r in rows
    ]


# Alertmanager re-sends a firing alert every 4 hours (repeat_interval in the
# chart) and sends "resolved" when it clears. An alert whose last word is older
# than three of those was lost on the way, not still firing.
FIRING_WITHIN = timedelta(hours=12)


@router.get("/api/observability/alerts/firing")
async def firing_alerts(
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> list[dict[str, Any]]:
    """Alerts firing now, for the console header: one per alert, newest first.

    An alert counts when its latest event is "firing" and arrived in the last 12
    hours. The history from /api/observability/alerts can't answer this: an alert
    that fired and then resolved still has its "firing" events in it.
    """
    since = now() - FIRING_WITHIN
    latest = (
        select(func.max(AlertEvent.id))
        .where(AlertEvent.at >= since)
        .group_by(AlertEvent.fingerprint, AlertEvent.name)
        .scalar_subquery()
    )
    rows = (
        await session.scalars(
            select(AlertEvent)
            .where(AlertEvent.id.in_(latest), AlertEvent.status == "firing")
            .order_by(AlertEvent.id.desc())
        )
    ).all()
    return [
        {
            "id": r.id,
            "at": r.at,
            "name": r.name,
            "status": r.status,
            "severity": r.severity,
            "summary": r.summary,
            "labels": r.labels,
            "delivered": r.delivered,
        }
        for r in rows
    ]


async def require_alert_token(
    authorization: str = Header(default=""), settings: Settings = Depends(get_settings)
) -> None:
    """Only Alertmanager, with the internal token, may post alerts."""
    token = authorization.removeprefix("Bearer ").strip()
    if not settings.internal_token or not hmac.compare_digest(token, settings.internal_token):
        raise HTTPException(401, "internal token required")


@router.post("/internal/alerts", dependencies=[Depends(require_alert_token)])
async def receive_alerts(
    payload: dict[str, Any],
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Alertmanager webhook (format version 4)."""
    dests = await _all(session, settings.encryption_key)
    external = str(payload.get("externalURL") or "")
    out = []
    for raw in payload.get("alerts") or []:
        a = O.Alert.from_alertmanager(raw, external)
        if settings.grafana_public_url and not a.url:
            a.url = settings.grafana_public_url
        delivered = await O.deliver_alert(dests, a)
        session.add(
            AlertEvent(
                name=a.name[:200],
                status=a.status[:20],
                severity=a.severity[:20],
                summary=a.summary[:2000],
                fingerprint=a.fingerprint[:100],
                labels=a.labels,
                delivered=delivered,
            )
        )
        log.info("alert %s %s delivered to %s", a.name, a.status, ", ".join(delivered) or "no destinations")
        out.append({"alert": a.name, "status": a.status, "delivered": delivered})
    await session.commit()
    return {"received": len(out), "alerts": out}


# ----------------------------------------------------------------- startup
async def seed(session: AsyncSession, settings: Settings) -> int:
    """Create the chart's destinations once (first start with observability on)."""
    if await session.get(Setting, SEEDED):
        return 0
    items = json.loads(settings.observability_seed or "[]")
    n = 0
    for item in items:
        try:
            body = DestinationCreate(**item)
            if await session.get(ObservabilityDestination, body.id or ""):
                continue
            await _create(session, settings, body, "chart")
            n += 1
        except (HTTPException, ValueError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            log.warning("destination %s from the chart not created: %s", item.get("id") or item.get("name"), detail)
    session.add(Setting(key=SEEDED, value=str(n)))
    await session.commit()
    return n


async def startup() -> None:
    """At start: create the AIOps destinations the chart lists, then apply destinations
    to the collector, retrying while Kubernetes isn't ready.
    """
    settings = get_settings()
    async with sessions()() as s:
        try:
            if n := await seed(s, settings):
                log.info("created %s AIOps destination(s) from the chart", n)
        except Exception as exc:  # noqa: BLE001
            log.warning("AIOps destinations from the chart not created: %s", exc)
    # Keep trying until the collector has the desired destinations.
    delay = 5
    while True:
        try:
            async with sessions()() as s:
                result = await apply(s, settings)
            log.info("collector destinations: %s", result["message"])
            break
        except Exception as exc:  # noqa: BLE001
            log.warning("collector destinations not applied yet (%s); retrying in %ss", exc, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 120)
    await O.spend_loop(adapters().gateway.list_keys, settings.spend_metrics_interval)
