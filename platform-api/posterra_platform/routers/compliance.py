"""Compliance: EU AI Act, ISO/IEC 42001 and NIST AI RMF controls rated from
Posterra's runtime records, and signed evidence packs (docs/compliance.md).

Platform admins and compliance officers (the legal discovery roles) can use it.
Packs hold counts and names from the records, never prompt content.
"""

from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..auth import Principal, current_principal, is_compliance
from ..compliance import evidence, packs
from ..compliance.frameworks import FRAMEWORKS, Framework, rate, summarise
from ..config import Settings, get_settings
from ..db import CompliancePack, get_session, now

router = APIRouter(prefix="/api/compliance", tags=["compliance"])
MAX_DAYS = 400


async def require_assessor(
    who: Principal = Depends(current_principal), settings: Settings = Depends(get_settings)
) -> Principal:
    """Let platform admins and compliance officers through; anyone else gets a 403."""
    if not (who.has(settings.admin_role) or is_compliance(who, settings)):
        raise HTTPException(403, "Only platform admins and compliance officers can do this.")
    return who


def _fw(framework_id: str) -> Framework:
    """The framework with this id, or a 404."""
    fw = FRAMEWORKS.get(framework_id)
    if fw is None:
        raise HTTPException(404, "Posterra doesn't have that framework.")
    return fw


def _period(days: int) -> tuple[datetime, datetime]:
    """The start and end of the last `days` days, or a 400 if that is outside 1 to
    MAX_DAYS.
    """
    if not 1 <= days <= MAX_DAYS:
        raise HTTPException(400, f"Pick a period of 1 to {MAX_DAYS} days.")
    end = now()
    return end - timedelta(days=days), end


@router.get("")
async def overview(
    days: int = 90, session: AsyncSession = Depends(get_session), _: Principal = Depends(require_assessor)
) -> dict[str, Any]:
    """Every framework rated on the live evidence (the hash chain is checked when a pack is made)."""
    start, end = _period(days)
    out = []
    ev = await evidence.collect(session, start, end)
    notes = await packs.get_notes(session)
    for fw in FRAMEWORKS.values():
        controls = rate(fw, ev, notes)
        out.append(
            {
                "id": fw.id,
                "name": fw.name,
                "short": fw.short,
                "scope": fw.scope,
                "summary": summarise(controls),
                "controls": controls,
            }
        )
    recent = (await session.scalars(select(CompliancePack).order_by(CompliancePack.created_at.desc()).limit(50))).all()
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat(), "days": days},
        "frameworks": out,
        "evidence": ev,
        "packs": [packs.pack_out(p) for p in recent],
    }


class NoteIn(BaseModel):
    """The note on a control. Empty text removes it."""

    text: str = Field(default="", max_length=4000)


@router.put("/frameworks/{framework_id}/controls/{control_id}/note")
async def set_note(
    framework_id: str,
    control_id: str,
    body: NoteIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_assessor),
) -> dict[str, Any]:
    """A note for what Posterra can't see: a training record, a notice to users, an impact assessment."""
    fw = _fw(framework_id)
    if control_id not in {c.id for c in fw.controls}:
        raise HTTPException(404, "That control isn't in this framework.")
    note = await packs.set_note(session, f"{fw.id}/{control_id}", body.text, who.username)
    await audit.record(who.username, "compliance.note", f"{fw.id}/{control_id}", {"cleared": note is None})
    return {"note": note}


class PackIn(BaseModel):
    """Which framework to build an evidence pack for, and how many days back it covers."""

    framework: str
    days: int = Field(default=90, ge=1, le=MAX_DAYS)


@router.post("/packs", status_code=201)
async def create_pack(
    body: PackIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_assessor),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Build and sign an evidence pack for a framework over the last few days, and keep
    it. A 503 means the pack can't be signed. Audited.
    """
    fw = _fw(body.framework)
    start, end = _period(body.days)
    try:
        p = await packs.build(session, fw, start, end, who.username, settings.encryption_key)
    except RuntimeError as exc:
        raise HTTPException(503, f"Can't sign the pack: {exc}") from exc
    await audit.record(
        who.username,
        "compliance.pack",
        p.id,
        {"framework": fw.id, "days": body.days, "summary": p.summary, "sha256": p.sha256},
    )
    return packs.pack_out(p, full=True)


@router.get("/packs")
async def list_packs(
    session: AsyncSession = Depends(get_session), _: Principal = Depends(require_assessor)
) -> list[dict[str, Any]]:
    """The 200 newest evidence packs, without their content."""
    rows = (await session.scalars(select(CompliancePack).order_by(CompliancePack.created_at.desc()).limit(200))).all()
    return [packs.pack_out(p) for p in rows]


async def _pack(session: AsyncSession, pack_id: str) -> CompliancePack:
    """The evidence pack with this id, or a 404."""
    p = await session.get(CompliancePack, pack_id)
    if p is None:
        raise HTTPException(404, "That pack doesn't exist.")
    return p


@router.get("/packs/{pack_id}")
async def get_pack(
    pack_id: str, session: AsyncSession = Depends(get_session), _: Principal = Depends(require_assessor)
) -> dict[str, Any]:
    """One evidence pack with its full content."""
    return packs.pack_out(await _pack(session, pack_id), full=True)


@router.get("/packs/{pack_id}/download")
async def download(
    pack_id: str,
    format: str = "html",
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_assessor),
) -> Any:
    """The evidence pack as an HTML report or, with format=json, the signed JSON that
    verify checks. Audited.
    """
    p = await _pack(session, pack_id)
    stamp = (p.period_end or datetime.now(UTC)).strftime("%Y-%m-%d")
    name = f"posterra-{p.framework}-{stamp}-{p.id}"
    await audit.record(who.username, "compliance.download", p.id, {"format": format})
    if format == "json":
        return JSONResponse(
            {"pack_id": p.id, "sha256": p.sha256, "signature": p.signature, "content": p.content},
            headers={"Content-Disposition": f'attachment; filename="{name}.json"'},
        )
    if format != "html":
        raise HTTPException(400, "format is html or json.")
    return HTMLResponse(packs.render_html(p), headers={"Content-Disposition": f'attachment; filename="{name}.html"'})


class VerifyIn(BaseModel):
    """A downloaded JSON pack: its hash, signature and content, and the pack id if
    known.
    """

    sha256: str
    signature: str
    content: dict[str, Any]
    pack_id: str = ""


@router.post("/packs/verify")
async def verify(
    body: VerifyIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_assessor),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Check a downloaded pack (the JSON file) was made here and hasn't changed."""
    try:
        sha, sig = packs.sign(settings.encryption_key, body.content)
    except RuntimeError as exc:
        raise HTTPException(503, f"Can't check signatures: {exc}") from exc
    result = {
        "content_ok": hmac.compare_digest(sha, body.sha256.strip()),
        "signature_ok": hmac.compare_digest(sig, body.signature.strip()),
        "on_record": False,
    }
    if body.pack_id:
        p = await session.get(CompliancePack, body.pack_id)
        result["on_record"] = p is not None and hmac.compare_digest(p.sha256, sha)
    result["ok"] = result["content_ok"] and result["signature_ok"]
    await audit.record(who.username, "compliance.verify", body.pack_id, result, "ok" if result["ok"] else "failed")
    return result


@router.delete("/packs/{pack_id}")
async def delete_pack(
    pack_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_assessor)
) -> dict[str, Any]:
    """Delete an evidence pack. Audited, with its framework and hash."""
    p = await _pack(session, pack_id)
    await session.delete(p)
    await session.commit()
    await audit.record(who.username, "compliance.pack.delete", pack_id, {"framework": p.framework, "sha256": p.sha256})
    return {"ok": True}
