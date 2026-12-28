"""Key requests (Keys page): developers' requests for a coding-tools key, for a
platform admin to approve or reject, and where those requests go in ITSM.

An admin issues a key, or Posterra does for groups an admin chose for automatic
approval: a new-key request from someone in one of them, asking for no more than
the budget per person, is approved at once with that budget. Approving can
narrow or widen the models and set the budget and lifetime; afterwards the admin
changes them on the key itself (PATCH /api/keys/{id}) and the developer keeps
the same key.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit, coding_keys, skills
from ..adapters.litellm import GatewayError
from ..auth import Principal, require_admin
from ..coding_keys import KEY_NAME
from ..config import Settings, get_settings
from ..db import ApiKey, Connection, KeyRequest, get_session, new_id, now
from ..deps import adapters
from .dev_tools import request_view
from .keys import DURATION, KeyPatch, _check_models, _detail, _issue, update_key

router = APIRouter(prefix="/api/key-requests", tags=["keys"])
# Tickets checked each time the page loads; the rest wait for the background check.
REFRESH_MAX = 25


class ApproveIn(BaseModel):
    """An admin's approval: the models, budget, period and lifetime of the key (the
    request's when left out), a note, and a reason when approving ahead of
    ServiceNow.
    """

    models: list[str] | None = None
    budget_usd: float | None = Field(default=None, ge=0)
    budget_duration: str | None = Field(default=None, pattern=DURATION)
    expires_in_days: int | None = Field(default=None, ge=0, le=3650)
    note: str = Field(default="", max_length=2000)
    # Approve in Posterra while the ITSM ticket still waits for its approval.
    # Needs a reason, which goes on the ticket and in the audit log.
    override_reason: str = Field(default="", max_length=500)


OVERRIDE_MIN = 10


class AutoIn(BaseModel):
    """Automatic approval: the groups (none turns it off) and the budget per person
    each new key starts with (left out, it stays as it is)."""

    groups: list[str] = Field(default_factory=list, max_length=50)
    budget_usd: float | None = Field(default=None, gt=0, le=100000)
    budget_duration: str | None = Field(default=None, pattern=DURATION)


class RejectIn(BaseModel):
    """Why a request is turned down; the developer sees it."""

    note: str = Field(min_length=1, max_length=2000)


class ItsmIn(BaseModel):
    """Where key requests go: a ServiceNow connection (none for Posterra only), the
    catalog item to order (none for an incident), and whether to wait for
    ServiceNow's approvals.
    """

    connection: str = Field(default="", max_length=200)
    catalog_item: str = Field(default="", max_length=100)
    wait_for_approval: bool = True


def _admin_view(r: KeyRequest, cfg: dict[str, Any], current: ApiKey | None) -> dict[str, Any]:
    """A key request for the Approvals page: the request, its ticket, whether it waits
    for ServiceNow, and the requester's current key.
    """
    waiting = coding_keys.waiting_on_itsm(r, cfg)
    return {
        **request_view(r),
        "requester": r.requester,
        "requester_name": r.requester_name,
        "requester_email": r.requester_email,
        "ticket_state": r.ticket_state,
        "ticket_error": r.ticket_error,
        "key_id": r.key_id,
        "waiting_on_itsm": waiting,
        "can_approve": r.status == "pending" and not waiting,
        # An admin can approve ahead of ITSM, with a reason.
        "can_override": r.status == "pending" and waiting,
        "current_key": None
        if current is None
        else {
            "id": current.id,
            "hint": current.key_hint,
            "status": current.status,
            "models": current.models,
            "budget_usd": current.budget_usd,
            "budget_duration": current.budget_duration,
            "expires_at": current.expires_at,
        },
    }


def _itsm_view(cfg: dict[str, Any], conns: list[Connection]) -> dict[str, Any]:
    """The key request settings with the ServiceNow connections to choose from."""
    return {
        **cfg,
        "connections": [{"id": c.id, "name": c.name, "enabled": c.enabled} for c in conns],
    }


async def _servicenow(session: AsyncSession) -> list[Connection]:
    """Every ServiceNow connection."""
    return list(
        (
            await session.scalars(select(Connection).where(Connection.type == "servicenow").order_by(Connection.name))
        ).all()
    )


@router.get("")
async def list_requests(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Pending key requests (checking ServiceNow for new approvals first), recent
    decisions and the settings (admins only).
    """
    cfg = await coding_keys.itsm_config(session, settings)
    pending = (
        await session.scalars(select(KeyRequest).where(KeyRequest.status == "pending").order_by(KeyRequest.created_at))
    ).all()
    # Check ServiceNow for approvals that came in since the last look.
    changed = False
    for r in [r for r in pending if coding_keys.waiting_on_itsm(r, cfg)][:REFRESH_MAX]:
        changed |= await coding_keys.refresh_ticket(r, settings, cfg)
    if changed:
        await session.commit()
    recent = (
        await session.scalars(
            select(KeyRequest)
            .where(KeyRequest.status != "pending")
            .order_by(KeyRequest.decided_at.desc().nulls_last(), KeyRequest.created_at.desc())
            .limit(20)
        )
    ).all()

    async def current(r: KeyRequest) -> ApiKey | None:
        """The key a request is about, or the requester's newest key."""
        if r.key_id:
            return await session.get(ApiKey, r.key_id)
        keys = await coding_keys.keys_of(session, r.requester)
        return max(keys, key=lambda x: x.created_at) if keys else None

    budget_usd, budget_duration = await coding_keys.person_budget(session, settings)
    return {
        "auto": await _auto_view(session),
        "pending": [_admin_view(r, cfg, await current(r)) for r in pending if r.status == "pending"],
        "recent": [_admin_view(r, cfg, None) for r in recent],
        "itsm": _itsm_view(cfg, await _servicenow(session)),
        "offered_models": await coding_keys.offered_models(session, settings),
        "defaults": {
            "budget_usd": budget_usd,
            "budget_duration": budget_duration,
            "days": settings.dev_key_days,
            "collect_days": settings.dev_key_collect_days,
        },
    }


@router.put("/itsm")
async def set_itsm(
    body: ItsmIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Save where key requests go. Audited."""
    ref, item = body.connection.strip(), body.catalog_item.strip()
    if ref:
        conn = await session.get(Connection, ref)
        if conn is None or conn.type != "servicenow":
            raise HTTPException(400, "Choose a ServiceNow connection.")
    await coding_keys.save_itsm(session, ref, item if ref else "", body.wait_for_approval)
    await session.commit()
    cfg = await coding_keys.itsm_config(session, settings)
    await audit.record(
        who.username,
        "keys.request_itsm",
        ref or "none",
        {"connection": ref, "catalog_item": cfg["catalog_item"], "wait_for_approval": body.wait_for_approval},
    )
    return _itsm_view(cfg, await _servicenow(session))


async def _auto_view(session: AsyncSession) -> dict[str, Any]:
    """The automatic-approval groups, with the groups seen on key requests and
    coding-tools keys to choose from."""
    seen: set[str] = set()
    for groups in (
        await session.scalars(select(KeyRequest.groups).order_by(KeyRequest.created_at.desc()).limit(500))
    ).all():
        seen.update(str(g).lstrip("/") for g in groups or [])
    for groups in (await session.scalars(select(ApiKey.groups).where(ApiKey.name == KEY_NAME))).all():
        seen.update(str(g).lstrip("/") for g in groups or [])
    return {"groups": await coding_keys.auto_groups(session), "groups_seen": sorted(g for g in seen if g)}


@router.put("/auto")
async def set_auto(
    body: AutoIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Choose the groups whose new-key requests are approved automatically, and the
    budget per person their keys start with. Audited."""
    groups = sorted({g.strip().lstrip("/") for g in body.groups if g and g.strip()})
    bad = [g for g in groups if len(g) > 200 or not skills.GROUP_RE.match(g)]
    if bad:
        raise HTTPException(400, f"'{bad[0][:60]}' isn't a group name. Use the name or path shown in Keycloak.")
    usd, duration = await coding_keys.person_budget(session, settings)
    usd = usd if body.budget_usd is None else body.budget_usd
    duration = body.budget_duration or duration
    if groups and usd <= 0:
        # Keys with no budget limit always need an admin.
        raise HTTPException(400, "Automatic approval needs a budget per person. Set one above $0.")
    await coding_keys.save_auto_groups(session, groups)
    budget_changed = False
    if body.budget_usd is not None or body.budget_duration is not None:
        budget_changed = await coding_keys.save_person_budget(session, usd, duration)
    await session.commit()
    await audit.record(who.username, "keys.auto_approve", "keys", {"groups": groups})
    usd, duration = await coding_keys.person_budget(session, settings)
    if budget_changed:
        await audit.record(
            who.username, "keys.person_budget", "keys", {"budget_usd": usd, "budget_duration": duration, "via": "keys"}
        )
    return {**await _auto_view(session), "budget_usd": usd, "budget_duration": duration}


async def _pending(session: AsyncSession, request_id: str) -> KeyRequest:
    """A pending request, locked for the decision; 404 or 409 otherwise."""
    r = await session.scalar(select(KeyRequest).where(KeyRequest.id == request_id).with_for_update())
    if r is None:
        raise HTTPException(404, "No such key request.")
    if r.status != "pending":
        raise HTTPException(409, f"This request is already {r.status}.")
    return r


@router.post("/{request_id}/approve")
async def approve(
    request_id: str,
    body: ApproveIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Issue the key. It waits, encrypted, for the developer to collect it once."""
    r = await _pending(session, request_id)
    cfg = await coding_keys.itsm_config(session, settings)
    if coding_keys.waiting_on_itsm(r, cfg):
        await coding_keys.refresh_ticket(r, settings, cfg)
        await session.commit()
        if r.status != "pending":
            raise HTTPException(409, f"{r.ticket} was {r.status} in ServiceNow, so this request is closed.")
    override = ""
    if coding_keys.waiting_on_itsm(r, cfg):
        override = body.override_reason.strip()
        if len(override) < OVERRIDE_MIN:
            raise HTTPException(
                409,
                f"{r.ticket} is still waiting for its approval in ServiceNow. To approve in Posterra now, "
                f"give a reason of at least {OVERRIDE_MIN} characters; it goes on the ticket and in the audit log.",
            )
    ahead = (
        f" Approved in Posterra before {r.ticket} was approved in ServiceNow. Reason: {override}" if override else ""
    )
    models = await _check_models(session, body.models if body.models is not None else r.models)
    if not models:
        raise HTTPException(400, "A key needs at least one alias.")
    days = settings.dev_key_days if body.expires_in_days is None else body.expires_in_days
    if r.key_id:
        target = await session.get(ApiKey, r.key_id)
        if (
            not target
            or target.owner.lower() not in {r.requester.lower(), (r.requester_email or "").lower()}
            or target.owner_type != "user"
            or target.status != "active"
        ):
            raise HTTPException(409, "The requested key is no longer available for changes.")
        patch = KeyPatch(
            models=models,
            budget_usd=body.budget_usd,
            budget_duration=body.budget_duration,
            expires_in_days=body.expires_in_days or None,
        )
        r.status, r.decided_by, r.decided_at, r.note = "updated", who.username, now(), body.note.strip()
        await update_key(target.id, patch, session, who)
        await coding_keys.note_ticket(
            r,
            settings,
            comment="Approved. Your existing key was updated.",
            work_note=f"Approved by {who.username}.{ahead}",
            close="done",
        )
        await session.commit()
        await _record_override(who.username, r, override)
        await audit.record(
            who.username, "keys.request_approve", f"user:{r.requester}", coding_keys.detail(r, key_id=target.id)
        )
        return _admin_view(r, cfg, target)
    budget_usd, budget_duration = await coding_keys.person_budget(session, settings)
    k = await issue_key(
        session,
        settings,
        r,
        models=models,
        budget_usd=budget_usd if body.budget_usd is None else body.budget_usd,
        budget_duration=body.budget_duration or budget_duration,
        days=days,
        note=body.note.strip(),
        by=who.username,
        ahead=ahead,
    )
    await _record_override(who.username, r, override)
    return _admin_view(r, cfg, k)


async def issue_key(
    session: AsyncSession,
    settings: Settings,
    r: KeyRequest,
    *,
    models: list[str],
    budget_usd: float,
    budget_duration: str,
    days: int,
    note: str,
    by: str,
    ahead: str = "",
    group: str = "",
) -> ApiKey:
    """Issue a new key for an approved request, by an admin or automatically: create it
    at the gateway, revoke the requester's old ones, seal it for them to collect, close
    the ticket and audit. Raises (and changes nothing) if the gateway doesn't create it.
    group is the automatic-approval group, when no admin approved it.
    """
    approver = f"automatically for members of {group}" if group else by
    k = ApiKey(
        id=new_id(),
        name=KEY_NAME,
        description=f"Coding tools. Approved {'' if group else 'by '}{approver}"
        + (f" ({r.ticket})" if r.ticket else ""),
        owner_type="user",
        owner=r.requester,
        workspace="",
        models=models,
        budget_usd=budget_usd,
        budget_duration=budget_duration,
        expires_at=now() + timedelta(days=days) if days else None,
        created_by=by,
        groups=list(r.groups or []),
    )
    k.lineage_id = k.id
    old = await coding_keys.keys_of(session, r.requester)
    try:
        key = await _issue(adapters().gateway, k)
    except GatewayError as exc:
        await audit.record(by, "keys.issue", f"user:{k.owner}", _detail(k, coding_tools=True), "failed")
        raise HTTPException(502, f"The gateway did not create the key: {exc}") from exc
    try:
        await coding_keys.revoke([x for x in old if x.status != "blocked"])
    except GatewayError as exc:
        # The new key exists; leave the old one for the admin to revoke on the Keys page.
        r.ticket_error = f"The old key wasn't revoked: {exc}"
    session.add(k)
    r.status, r.decided_by, r.decided_at, r.note, r.auto_group = "approved", by, now(), note, group
    r.key_id, r.sealed_key, r.collect_by = k.id, coding_keys.seal(settings, key), coding_keys.collect_window(settings)
    budget = f"${k.budget_usd:g} every {k.budget_duration}" if k.budget_usd else "no budget limit"
    await coding_keys.note_ticket(
        r,
        settings,
        comment="Approved. Collect your key in Posterra under My workspace, Access & requests, within "
        f"{settings.dev_key_collect_days} days." + (f" Note: {r.note}" if r.note else ""),
        work_note=f"Approved in Posterra {'' if group else 'by '}{approver}. Key {k.key_hint} issued for "
        f"{', '.join(models)}, {budget}. The key itself is never put in this ticket.{ahead}",
        close="done",
    )
    await session.commit()
    extra = {"automatic": group} if group else {}
    await audit.record(
        by,
        "keys.issue",
        f"user:{k.owner}",
        _detail(k, coding_tools=True, request_id=r.id, ticket=r.ticket, replaced=[x.id for x in old], **extra),
    )
    await audit.record(by, "keys.request_approve", f"user:{r.requester}", coding_keys.detail(r, key_id=k.id, **extra))
    return k


async def _record_override(username: str, r: KeyRequest, reason: str) -> None:
    """Audit an approval made ahead of ServiceNow, with the reason."""
    if reason:
        await audit.record(
            username,
            "keys.request_override_itsm",
            f"user:{r.requester}",
            {**coding_keys.detail(r), "reason": reason},
        )


@router.post("/{request_id}/reject")
async def reject(
    request_id: str,
    body: RejectIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Turn down a request with a note, closing its ticket with the note. Audited."""
    r = await _pending(session, request_id)
    r.status, r.decided_by, r.decided_at, r.note = "rejected", who.username, now(), body.note.strip()
    await coding_keys.note_ticket(
        r,
        settings,
        comment=f"Not approved: {r.note}",
        work_note=f"Rejected in Posterra by {who.username}.",
        close="refused",
    )
    await session.commit()
    await audit.record(who.username, "keys.request_reject", f"user:{r.requester}", coding_keys.detail(r))
    cfg = await coding_keys.itsm_config(session, settings)
    return _admin_view(r, cfg, None)
