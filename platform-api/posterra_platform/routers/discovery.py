"""Legal discovery: search, review, hold and export prompt records.

Only people with a compliance role (settings.discovery_roles, default
posterra-compliance) can use any of this; platform admin alone is not enough.
Every call is written to the audit log with the matter it was made for.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import records as R
from ..audit import record as audit
from ..auth import Principal, require_compliance, require_internal
from ..config import Settings, get_settings
from ..db import AuditEvent, DiscoveryExport, LegalHold, PromptRecord, get_session, new_id, now, sessions
from ..deps import adapters
from ..export import build_export, sign

log = logging.getLogger("posterra.discovery")

router = APIRouter(tags=["discovery"])

MATTER = Field(min_length=2, max_length=200, description="Case or matter this is for (audited)")


# ---------------------------------------------------------------------------
# Ingest from the gateway
# ---------------------------------------------------------------------------


class IngestBody(BaseModel):
    """Prompt records the gateway's logging callback sends, at most 500 a call."""

    records: list[dict[str, Any]] = Field(default_factory=list, max_length=500)


@router.post("/internal/prompt-records", dependencies=[Depends(require_internal)])
async def ingest(body: IngestBody, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Append prompt records to the hash chain (internal: the gateway only). Returns
    how many were stored and the new chain head.
    """
    recs = await R.append(session, body.records)
    return {"stored": len(recs), "head": recs[-1].chain_sha256 if recs else None}


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class Filters(BaseModel):
    """What to look for in the prompt record: people, keys, agents, workspaces, models,
    a date range, text and the call's outcome. Shared by search, holds and exports.
    """

    users: list[str] = Field(default_factory=list)
    keys: list[str] = Field(default_factory=list)
    agents: list[str] = Field(default_factory=list)
    workspaces: list[str] = Field(default_factory=list)
    models: list[str] = Field(default_factory=list)
    date_from: str | None = None
    date_to: str | None = None
    text: str = Field(default="", max_length=500)
    status: str = ""

    def criteria(self) -> R.Criteria:
        """These filters as the record store's search criteria."""
        return R.Criteria.from_dict(self.model_dump())


class SearchBody(Filters):
    """A search: the matter it is for (audited), the filters, and optionally a topic to
    find by meaning with its minimum similarity.
    """

    matter: str = MATTER
    topic: str = Field(default="", max_length=2000, description="Find records about this, by meaning")
    min_score: float = Field(default=0.45, ge=0, le=1)
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)
    include_purged: bool = False


class HoldBody(BaseModel):
    """A new legal hold: its name, matter and description, and the filters and/or
    record ids it keeps.
    """

    name: str = Field(min_length=2, max_length=200)
    matter: str = MATTER
    description: str = Field(default="", max_length=4000)
    criteria: Filters = Field(default_factory=Filters)
    record_ids: list[str] = Field(default_factory=list, max_length=10000)
    custodians: list[str] = Field(default_factory=list)


class HoldRecordsBody(BaseModel):
    """Records to add to or take out of a hold by id."""

    add: list[str] = Field(default_factory=list, max_length=10000)
    remove: list[str] = Field(default_factory=list, max_length=10000)


class ReleaseBody(BaseModel):
    """Why a hold is being released (kept in the audit log)."""

    reason: str = Field(min_length=3, max_length=4000)


class ExportBody(Filters):
    """What to export for a matter: filters, a topic, a hold, or record ids, and
    whether purged records are listed too.
    """

    matter: str = MATTER
    topic: str = Field(default="", max_length=2000)
    min_score: float = Field(default=0.45, ge=0, le=1)
    record_ids: list[str] = Field(default_factory=list, max_length=10000)
    hold_id: str = ""
    redact_pii: bool = False
    include_purged: bool = True


class VerifyManifestBody(BaseModel):
    """An export's manifest.json and its signature, to check they belong together and
    came from this install.
    """

    manifest: str = Field(min_length=2, max_length=2_000_000)
    signature: str = Field(min_length=64, max_length=200)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _topic_vector(topic: str, settings: Settings) -> list[float]:
    """The embedding of a search topic, or 503 when the embedding model doesn't answer."""
    try:
        vecs = await adapters().gateway.embed(settings.discovery_embedding_alias, [topic])
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            503, f"Topic search needs the '{settings.discovery_embedding_alias}' embedding model, which didn't answer."
        ) from exc
    if not vecs:
        raise HTTPException(503, "The embedding model returned nothing.")
    return vecs[0]


async def _holds_covering(session: AsyncSession, record_ids: list[str]) -> dict[str, list[dict[str, str]]]:
    """For each record id, the active holds that cover it (by filter or by id)."""
    out: dict[str, list[dict[str, str]]] = {rid: [] for rid in record_ids}
    if not record_ids:
        return out
    dialect = R.dialect_of(session)
    for h in await R.active_holds(session):
        hit = (
            await session.scalars(
                select(PromptRecord.record_id).where(
                    PromptRecord.record_id.in_(record_ids), R.hold_condition(h, dialect)
                )
            )
        ).all()
        for rid in hit:
            out[rid].append({"id": h.id, "name": h.name, "matter": h.matter})
    return out


def _hold_dict(h: LegalHold, count: int | None = None) -> dict[str, Any]:
    """A hold as the console shows it, with how many records it covers when that was
    counted.
    """
    return {
        "id": h.id,
        "name": h.name,
        "matter": h.matter,
        "description": h.description,
        "criteria": h.criteria,
        "record_ids": h.record_ids,
        "custodians": h.custodians,
        "status": h.status,
        "created_by": h.created_by,
        "created_at": h.created_at,
        "released_by": h.released_by,
        "released_at": h.released_at,
        "release_reason": h.release_reason,
        "records": count,
    }


async def _hold_count(session: AsyncSession, h: LegalHold) -> int:
    """How many records a hold covers now."""
    cond = R.hold_condition(h, R.dialect_of(session))
    return int(await session.scalar(select(func.count()).select_from(PromptRecord).where(cond)) or 0)


async def _get_hold(session: AsyncSession, hold_id: str) -> LegalHold:
    """A hold by id, or a 404."""
    h = await session.get(LegalHold, hold_id)
    if h is None:
        raise HTTPException(404, "No such legal hold.")
    return h


# ---------------------------------------------------------------------------
# Overview and pickers
# ---------------------------------------------------------------------------


@router.get("/api/discovery/overview")
async def overview(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_compliance),
) -> dict[str, Any]:
    """Totals for the Legal discovery page (compliance officers only): records kept and
    purged, records waiting for the topic index, the oldest record, active holds,
    retention and its next run, and whether topic search is available.
    """
    count = func.count()
    total = await session.scalar(select(count).select_from(PromptRecord)) or 0
    purged = await session.scalar(select(count).select_from(PromptRecord).where(PromptRecord.purged_at.is_not(None)))
    pending = await session.scalar(
        select(count)
        .select_from(PromptRecord)
        .where(PromptRecord.embedded_at.is_(None), PromptRecord.purged_at.is_(None))
    )
    oldest = await session.scalar(select(func.min(PromptRecord.received_at)).where(PromptRecord.purged_at.is_(None)))
    holds = await session.scalar(select(count).select_from(LegalHold).where(LegalHold.status == "active"))
    preview = await R.retention_preview(session, settings.discovery_retention_days)
    await audit(who.username, "discovery.overview", "", {})
    return {
        "records": int(total),
        "purged": int(purged or 0),
        "awaiting_topic_index": int(pending or 0),
        "oldest_record": oldest,
        "active_holds": int(holds or 0),
        "retention_days": settings.discovery_retention_days,
        "retention_next_run": preview,
        "topic_search": {
            "alias": settings.discovery_embedding_alias,
            "engine": "pgvector" if R.pgvector_ready() else "in-app (slow)",
        },
        "roles": settings.discovery_roles,
        "export_max_records": settings.discovery_export_max_records,
    }


@router.get("/api/discovery/facets")
async def facets(session: AsyncSession = Depends(get_session), who: Principal = Depends(require_compliance)) -> dict:
    """The distinct users, keys, agents, models and workspaces in the record, for the
    search filters.
    """

    async def distinct(col: Any) -> list[str]:
        """Up to 1,000 distinct non-empty values of one column, sorted."""
        rows = (await session.scalars(select(col).where(col != "").distinct().order_by(col).limit(1000))).all()
        return [r for r in rows if r]

    agents = (
        await session.execute(
            select(PromptRecord.agent_id, func.max(PromptRecord.agent_name))
            .where(PromptRecord.agent_id != "")
            .group_by(PromptRecord.agent_id)
            .limit(1000)
        )
    ).all()
    await audit(who.username, "discovery.facets", "", {})
    return {
        "users": await distinct(PromptRecord.user),
        "keys": await distinct(PromptRecord.key_alias),
        "workspaces": await distinct(PromptRecord.workspace),
        "models": await distinct(PromptRecord.model_alias),
        "agents": [{"id": a, "name": n or a} for a, n in agents],
    }


# ---------------------------------------------------------------------------
# Search and review
# ---------------------------------------------------------------------------


@router.post("/api/discovery/search")
async def search(
    body: SearchBody,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_compliance),
) -> dict[str, Any]:
    """Search the prompt record for a matter: by filters, and by meaning when a topic
    is given. Each hit shows whether it verifies and which holds cover it. Audited
    with the matter.
    """
    crit = body.criteria()
    vec = await _topic_vector(body.topic, settings) if body.topic.strip() else None
    rows, total = await R.search(
        session,
        crit,
        topic_vector=vec,
        min_score=body.min_score,
        limit=body.limit,
        offset=body.offset,
        include_purged=body.include_purged,
    )
    holds = await _holds_covering(session, [r.record_id for r, _ in rows])
    hits = []
    for r, score in rows:
        d = R.record_dict(r, full=False)
        d["snippet"] = R.snippet(r.search_text, body.text or "")
        d["score"] = round(score, 4) if score is not None else None
        d["holds"] = holds.get(r.record_id, [])
        hits.append(d)
    await audit(
        who.username,
        "discovery.search",
        body.matter,
        {
            "matter": body.matter,
            "criteria": crit.to_dict(),
            "topic": body.topic,
            "min_score": body.min_score if body.topic else None,
            "offset": body.offset,
            "total": total,
            "returned": [h["record_id"] for h in hits],
        },
    )
    return {"total": total, "hits": hits, "topic_engine": "pgvector" if R.pgvector_ready() else "in-app"}


@router.get("/api/discovery/records/{record_id}")
async def view_record(
    record_id: str,
    matter: str = Query(min_length=2, max_length=200),
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_compliance),
) -> dict[str, Any]:
    """One record in full, prompt and response included, with its verification and
    holds. Every view is audited with the matter, including attempts on records that
    don't exist.
    """
    r = await session.scalar(select(PromptRecord).where(PromptRecord.record_id == record_id))
    if r is None:
        await audit(who.username, "discovery.view", record_id, {"matter": matter}, outcome="failed")
        raise HTTPException(404, "No such record.")
    d = R.record_dict(r)
    d["verification"] = R.verify_record(r)
    d["holds"] = (await _holds_covering(session, [record_id]))[record_id]
    await audit(who.username, "discovery.view", record_id, {"matter": matter, "user": r.user, "agent": r.agent_id})
    return d


@router.get("/api/discovery/integrity")
async def integrity(session: AsyncSession = Depends(get_session), who: Principal = Depends(require_compliance)) -> dict:
    """Recompute the whole hash chain and report the first break, if any. Audited."""
    result = await R.verify_chain(session)
    await audit(
        who.username,
        "discovery.integrity",
        "",
        {"ok": result["ok"], "checked": result["checked"], "problems": len(result["problems"])},
        outcome="ok" if result["ok"] else "failed",
    )
    return result


# ---------------------------------------------------------------------------
# Legal holds
# ---------------------------------------------------------------------------


@router.get("/api/discovery/holds")
async def list_holds(
    session: AsyncSession = Depends(get_session), who: Principal = Depends(require_compliance)
) -> list:
    """Every legal hold, newest first, with record counts for active ones. Audited."""
    holds = (await session.scalars(select(LegalHold).order_by(LegalHold.created_at.desc()))).all()
    out = [_hold_dict(h, await _hold_count(session, h) if h.status == "active" else None) for h in holds]
    await audit(who.username, "discovery.holds.list", "", {})
    return out


@router.post("/api/discovery/holds")
async def create_hold(
    body: HoldBody, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_compliance)
) -> dict[str, Any]:
    """Create a legal hold. It needs at least one filter or record id, so it can't hold
    everything by mistake. Held records are never purged. Audited.
    """
    crit = body.criteria.criteria()
    if crit.is_empty() and not body.record_ids:
        raise HTTPException(400, "A hold needs at least one filter or record, so it can't hold everything by mistake.")
    h = LegalHold(
        id=new_id(),
        name=body.name,
        matter=body.matter,
        description=body.description,
        criteria=crit.to_dict(),
        record_ids=sorted(set(body.record_ids)),
        custodians=sorted(set(body.custodians)),
        created_by=who.username,
    )
    session.add(h)
    await session.flush()
    count = await _hold_count(session, h)
    await audit(
        who.username,
        "discovery.hold.create",
        h.name,
        {"hold_id": h.id, "matter": h.matter, "criteria": h.criteria, "records": count, "custodians": h.custodians},
        session=session,
    )
    await session.commit()
    return _hold_dict(h, count)


@router.post("/api/discovery/holds/{hold_id}/records")
async def change_hold_records(
    hold_id: str,
    body: HoldRecordsBody,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_compliance),
) -> dict[str, Any]:
    """Add records to or remove them from an active hold by id. Audited."""
    h = await _get_hold(session, hold_id)
    if h.status != "active":
        raise HTTPException(400, "This hold has been released.")
    ids = (set(h.record_ids or []) | set(body.add)) - set(body.remove)
    if not ids and R.Criteria.from_dict(h.criteria or {}).is_empty():
        raise HTTPException(400, "A hold needs at least one filter or record. Release it instead.")
    h.record_ids = sorted(ids)
    await audit(
        who.username,
        "discovery.hold.records",
        h.name,
        {"hold_id": h.id, "matter": h.matter, "added": body.add, "removed": body.remove},
        session=session,
    )
    await session.commit()
    return _hold_dict(h, await _hold_count(session, h))


@router.post("/api/discovery/holds/{hold_id}/release")
async def release_hold(
    hold_id: str,
    body: ReleaseBody,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_compliance),
) -> dict[str, Any]:
    """Release an active hold with a reason; its records follow the normal retention
    again. Audited.
    """
    h = await _get_hold(session, hold_id)
    if h.status != "active":
        raise HTTPException(400, "This hold is already released.")
    count = await _hold_count(session, h)
    h.status, h.released_by, h.released_at, h.release_reason = "released", who.username, now(), body.reason
    await audit(
        who.username,
        "discovery.hold.release",
        h.name,
        {"hold_id": h.id, "matter": h.matter, "reason": body.reason, "records": count},
        session=session,
    )
    await session.commit()
    return _hold_dict(h)


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


@router.post("/api/discovery/export")
async def export(
    body: ExportBody,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_compliance),
) -> Response:
    """Build a signed export for a matter as a zip: the records, a manifest with each
    file's hash, its signature, and the chain of custody (every discovery action for
    the matter so far). Refused with 413 above discovery_export_max_records, so
    large exports are split. Audited.
    """
    cap = settings.discovery_export_max_records
    criteria: dict[str, Any] = {}
    if body.hold_id:
        h = await _get_hold(session, body.hold_id)
        cond = R.hold_condition(h, R.dialect_of(session))
        rows = list(
            (await session.scalars(select(PromptRecord).where(cond).order_by(PromptRecord.id).limit(cap + 1))).all()
        )
        criteria = {"hold_id": h.id, "hold": h.name, "hold_criteria": h.criteria, "hold_record_ids": len(h.record_ids)}
    elif body.record_ids:
        rows = list(
            (
                await session.scalars(
                    select(PromptRecord)
                    .where(PromptRecord.record_id.in_(body.record_ids))
                    .order_by(PromptRecord.id)
                    .limit(cap + 1)
                )
            ).all()
        )
        criteria = {"record_ids": sorted(body.record_ids)}
    else:
        crit = body.criteria()
        if crit.is_empty() and not body.topic.strip():
            raise HTTPException(400, "Choose some filters, a hold or records to export.")
        vec = await _topic_vector(body.topic, settings) if body.topic.strip() else None
        found, _ = await R.search(
            session, crit, topic_vector=vec, min_score=body.min_score, limit=cap + 1, include_purged=body.include_purged
        )
        rows = sorted((r for r, _ in found), key=lambda r: r.id)
        criteria = {**crit.to_dict(), **({"topic": body.topic, "min_score": body.min_score} if body.topic else {})}
    if len(rows) > cap:
        raise HTTPException(
            413, f"That's more than {cap} records. Narrow the filters (for example by date) and export in parts."
        )

    export_id = new_id()
    at = now()
    # Chain of custody: every discovery action taken for this matter so far.
    custody_rows = [
        e
        for e in (
            await session.scalars(
                select(AuditEvent).where(AuditEvent.action.startswith("discovery.")).order_by(AuditEvent.id)
            )
        ).all()
        if e.target == body.matter or (e.detail or {}).get("matter") == body.matter
    ]
    custody = [
        {
            "at": R._ts(e.at),
            "actor": e.actor,
            "action": e.action,
            "target": e.target,
            "outcome": e.outcome,
            "detail": e.detail,
        }
        for e in custody_rows
    ]
    custody.append(
        {
            "at": R._ts(at),
            "actor": who.username,
            "action": "discovery.export",
            "target": body.matter,
            "outcome": "ok",
            "detail": {
                "export_id": export_id,
                "records": len(rows),
                "criteria": criteria,
                "pii_redacted": body.redact_pii,
            },
        }
    )
    archive, manifest = build_export(
        export_id=export_id,
        matter=body.matter,
        exported_by=who.username,
        exported_at=at,
        criteria=criteria,
        records=rows,
        custody=custody,
        encryption_key=settings.encryption_key,
        redact_pii=body.redact_pii,
    )
    archive_sha = hashlib.sha256(archive).hexdigest()
    session.add(
        DiscoveryExport(
            id=export_id,
            matter=body.matter,
            created_by=who.username,
            created_at=at,
            criteria=criteria,
            record_count=len(rows),
            manifest_sha256=manifest["manifest_sha256"],
            archive_sha256=archive_sha,
            redacted=body.redact_pii,
        )
    )
    await audit(
        who.username,
        "discovery.export",
        body.matter,
        {
            "matter": body.matter,
            "export_id": export_id,
            "records": len(rows),
            "criteria": criteria,
            "manifest_sha256": manifest["manifest_sha256"],
            "archive_sha256": archive_sha,
            "pii_redacted": body.redact_pii,
        },
        session=session,
    )
    await session.commit()
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in body.matter)[:60]
    return Response(
        archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="posterra-discovery-{safe}-{export_id}.zip"',
            "X-Posterra-Export-Id": export_id,
            "X-Posterra-Archive-Sha256": archive_sha,
            "Access-Control-Expose-Headers": "X-Posterra-Export-Id, X-Posterra-Archive-Sha256, Content-Disposition",
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/discovery/exports")
async def list_exports(
    session: AsyncSession = Depends(get_session), who: Principal = Depends(require_compliance)
) -> list:
    """The latest 500 exports with their matter, size and manifest hash. Audited."""
    rows = (await session.scalars(select(DiscoveryExport).order_by(DiscoveryExport.created_at.desc()).limit(500))).all()
    await audit(who.username, "discovery.exports.list", "", {})
    return [
        {
            "id": e.id,
            "matter": e.matter,
            "created_by": e.created_by,
            "created_at": e.created_at,
            "criteria": e.criteria,
            "records": e.record_count,
            "manifest_sha256": e.manifest_sha256,
            "archive_sha256": e.archive_sha256,
            "pii_redacted": e.redacted,
        }
        for e in rows
    ]


@router.post("/api/discovery/exports/verify")
async def verify_manifest(
    body: VerifyManifestBody,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_compliance),
) -> dict[str, Any]:
    """Check that a manifest.json was signed by this installation and matches
    an export we recorded."""
    data = body.manifest.encode()
    good = hmac.compare_digest(sign(settings.encryption_key, data), body.signature.strip())
    sha = hashlib.sha256(data).hexdigest()
    known = await session.scalar(select(DiscoveryExport).where(DiscoveryExport.manifest_sha256 == sha))
    await audit(
        who.username,
        "discovery.export.verify",
        known.matter if known else "",
        {"signature_ok": good, "manifest_sha256": sha, "export_id": known.id if known else None},
        outcome="ok" if good and known else "failed",
    )
    return {
        "signature_ok": good,
        "recorded": bool(known),
        "export_id": known.id if known else None,
        "exported_by": known.created_by if known else None,
        "exported_at": known.created_at if known else None,
    }


# ---------------------------------------------------------------------------
# Discovery audit trail (for compliance officers; admins see it redacted)
# ---------------------------------------------------------------------------


@router.get("/api/discovery/audit")
async def discovery_audit(
    limit: int = Query(default=200, ge=1, le=2000),
    matter: str | None = None,
    actor: str | None = None,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_compliance),
) -> list[dict[str, Any]]:
    """Discovery actions from the audit log, newest first, optionally for one matter or
    one person.
    """
    q = select(AuditEvent).where(AuditEvent.action.startswith("discovery.")).order_by(AuditEvent.id.desc()).limit(limit)
    if matter:
        # Same rule as the export's custody.json: record views, holds and
        # integrity checks name the matter in their detail, not their target.
        q = q.where(or_(AuditEvent.target == matter, AuditEvent.detail["matter"].as_string() == matter))
    if actor:
        q = q.where(AuditEvent.actor == actor)
    rows = (await session.scalars(q)).all()
    return [
        {
            "id": e.id,
            "at": e.at,
            "actor": e.actor,
            "action": e.action,
            "target": e.target,
            "outcome": e.outcome,
            "detail": e.detail,
        }
        for e in rows
    ]


# ---------------------------------------------------------------------------
# Background jobs: topic index and retention
# ---------------------------------------------------------------------------


async def index_pending_once(settings: Settings) -> int:
    """Embed a batch of records that aren't in the topic index yet."""
    async with sessions()() as s:
        rows = (
            await s.scalars(
                select(PromptRecord)
                .where(PromptRecord.embedded_at.is_(None), PromptRecord.purged_at.is_(None))
                .order_by(PromptRecord.id)
                .limit(settings.discovery_embedding_batch)
            )
        ).all()
        if not rows:
            return 0
        inputs = [(r.search_text or " ")[: settings.discovery_embedding_chars] for r in rows]
        vecs = await adapters().gateway.embed(settings.discovery_embedding_alias, inputs)
        if len(vecs) != len(rows):
            raise RuntimeError(f"asked for {len(rows)} embeddings, got {len(vecs)}")
        dims = settings.discovery_embedding_dims
        for r, v in zip(rows, vecs, strict=True):
            if R.pgvector_ready() and len(v) != dims:
                raise RuntimeError(
                    f"the embedding model returns {len(v)} numbers, the index expects {dims} "
                    "(set platform.discovery.embeddingDims)"
                )
            await R.store_embedding(s, r.record_id, settings.discovery_embedding_alias, v)
            r.embedded_at = now()
        await s.commit()
        return len(rows)


async def index_loop() -> None:
    """Background task: embed new records for topic search. Runs quickly while there is
    a backlog, idles at 15 seconds, and backs off up to 10 minutes while the
    embedding model is down.
    """
    settings = get_settings()
    delay = 5.0
    while True:
        try:
            n = await index_pending_once(settings)
            delay = 0.5 if n else 15.0
        except Exception as exc:  # noqa: BLE001
            log.warning("topic index paused: %s", exc)
            delay = min(max(delay * 2, 30.0), 600.0)
        await asyncio.sleep(delay)


async def retention_once(settings: Settings) -> dict[str, Any]:
    """Purge prompt and response text older than the retention period, except held
    records, and audit what was purged.
    """
    async with sessions()() as s:
        result = await R.purge_expired(s, settings.discovery_retention_days)
    if result["purged"] or result["held"]:
        await audit(
            "posterra-retention", "discovery.retention.purge", "", {**result, "days": settings.discovery_retention_days}
        )
    return result


async def retention_loop() -> None:
    """Background task: run retention a minute after start, then every
    discovery_retention_interval_hours. Failures are logged and audited.
    """
    settings = get_settings()
    await asyncio.sleep(60)
    while True:
        try:
            await retention_once(settings)
        except Exception as exc:  # noqa: BLE001
            log.warning("retention run failed: %s", exc)
            await audit(
                "posterra-retention", "discovery.retention.purge", "", {"error": str(exc)[:300]}, outcome="failed"
            )
        await asyncio.sleep(timedelta(hours=settings.discovery_retention_interval_hours).total_seconds())
