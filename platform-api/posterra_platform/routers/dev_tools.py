"""Coding tools through Posterra (My workspace, Access & requests): a developer's key for Cline, Continue,
Cursor, Claude Code and other coding agents.

Developers don't create keys. They request one here; the request goes to the
organisation's ITSM (when set) and a platform admin approves or rejects it on
the Keys page (routers/key_requests.py), unless the developer is in a group the
admin chose for automatic approval and asks for no more than the budget per
person: then Posterra approves it at once. An approved key is collected here
once. The key reaches the gateway's aliases with the same policies, budget,
ledger and prompt record as the rest of Posterra, and it also signs the
developer in to the Connector Hub's MCP server with their own workspaces.
Open in VS Code collects it straight into Posterra Code instead: the console
gets a vscode:// link with a one-time code, and the extension swaps the code
for the key at the gateway (POST /api/ide/sign-in, routers/ide.py), so the key
never travels in the link.
Admins change its models and budget in place on the Keys page; the developer
keeps the same key (docs/coding-tools.md).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit, coding_keys
from ..adapters.litellm import GatewayError
from ..auth import Principal, require_builder
from ..coding_keys import KEY_NAME, ItsmError, aware, key_token
from ..config import Settings, get_settings
from ..db import ApiKey, KeyRequest, PromptRecord, get_session, now
from ..deps import adapters
from .keys import _detail, access_reasons

router = APIRouter(prefix="/api/my-ai", tags=["my-ai"])
__all__ = ["KEY_NAME", "collect", "key_token", "principal_for_key", "router", "signin_hash"]

# Open in VS Code: Posterra Code's link handler, and how long its one-time code works.
VSCODE_SIGNIN = "vscode://posterra.posterra-code/sign-in"
SIGNIN_MINUTES = 10


class RequestIn(BaseModel):
    """A request for a coding-tool key, or for a change to the key named in
    change_key_id: the tool, why, the models and a budget.
    """

    change_key_id: str = Field(default="", max_length=40)
    tool: str = Field(default="", max_length=80)
    purpose: str = Field(min_length=10, max_length=2000)
    models: list[str] = Field(default_factory=list, max_length=20)
    budget_usd: float = Field(default=0, ge=0, le=100000)


def request_view(r: KeyRequest) -> dict[str, Any]:
    """A key request as the person who made it sees it."""
    return {
        "id": r.id,
        "status": r.status,
        "change_request": bool(r.key_id and r.status in {"pending", "updated"}),
        "tool": r.tool,
        "purpose": r.purpose,
        "models": r.models,
        "budget_usd": r.budget_usd,
        "ticket": r.ticket,
        "ticket_kind": r.ticket_kind,
        "ticket_link": r.ticket_link,
        "ticket_approval": r.ticket_approval,
        "decided_by": r.decided_by,
        "auto_group": r.auto_group,
        "decided_at": r.decided_at,
        "note": r.note,
        "collect_by": r.collect_by,
        "collected_at": r.collected_at,
        "created_at": r.created_at,
    }


async def _latest_request(session: AsyncSession, who: Principal) -> KeyRequest | None:
    """This person's newest key request, or None."""
    return (
        await session.scalars(
            select(KeyRequest)
            .where(func.lower(KeyRequest.requester) == who.username.lower())
            .order_by(KeyRequest.created_at.desc())
            .limit(1)
        )
    ).first()


@router.get("/coding-tools")
async def coding_tools(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """This person's Coding tools card: their newest key with its spend, budget and
    anything blocking it, their latest request, the models on offer, where requests
    are tracked, and how to set up each tool.
    """
    keys = await coding_keys.keys_of(session, who.username)
    k = max(keys, key=lambda x: x.created_at) if keys else None
    offered = await coding_keys.offered_models(session, settings)
    spent = 0.0
    if k:
        spent = float(
            (
                await session.execute(
                    select(func.coalesce(func.sum(PromptRecord.cost), 0.0)).where(
                        PromptRecord.posterra_key_id == (k.lineage_id or k.id),
                        PromptRecord.received_at >= now() - timedelta(days=30),
                    )
                )
            ).scalar()
            or 0.0
        )
    info = {}
    if k:
        try:
            info = await adapters().gateway.key_info(k.key_token)
        except GatewayError:
            pass
    req = await _latest_request(session, who)
    # Only show a closed request for a while; an open one always.
    if (
        req
        and req.status not in coding_keys.OPEN
        and aware(req.decided_at or req.created_at) < now() - timedelta(days=14)
    ):
        req = None
    if req and req.status == "collected" and k is not None:
        req = None
    cfg = await coding_keys.itsm_config(session, settings)
    budget_usd, budget_duration = await coding_keys.person_budget(session, settings)
    group = coding_keys.auto_group(who.groups, await coding_keys.auto_groups(session)) if budget_usd > 0 else ""
    return {
        # Whether a new-key request from this person is approved at once, and up to what budget
        "auto": {"group": group, "budget_usd": budget_usd, "budget_duration": budget_duration},
        # The key's own aliases once it has one (an admin may have changed them)
        **coding_keys.setup(settings, list(k.models) if k else offered),
        "offered_models": offered,
        "itsm": {"kind": cfg["kind"], "name": cfg["connection_name"]},
        "request": request_view(req) if req else None,
        "key": None
        if k is None
        else {
            "id": k.id,
            "hint": k.key_hint,
            "access_reasons": access_reasons(k, info),
            "spend_usd": info.get("spend"),
            "budget_resets_at": info.get("budget_reset_at"),
            "checked_at": now(),
            "status": k.status,
            "models": k.models,
            "created_at": k.created_at,
            "expires_at": k.expires_at,
            "budget_usd": k.budget_usd,
            "budget_duration": k.budget_duration,
            "spent_30d_usd": round(spent, 2),
        },
    }


@router.post("/coding-tools/requests", status_code=201)
async def request_key(
    body: RequestIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """Ask for a coding-tools key. A platform admin decides; with ITSM set, this
    also opens the ticket there."""
    if (await session.scalars(select(KeyRequest).where(coding_keys.open_request_filter(who.username)))).first():
        raise HTTPException(409, "You already have a key request open.")
    if not body.change_key_id and any(k.status == "blocked" for k in await coding_keys.keys_of(session, who.username)):
        raise HTTPException(403, "Your coding-tools key is blocked. Ask a platform admin about it.")
    offered = await coding_keys.offered_models(session, settings)
    if not offered:
        raise HTTPException(409, "No model aliases are set up yet. Ask a platform admin to add one.")
    unknown = [m for m in body.models if m not in offered]
    if unknown:
        raise HTTPException(400, f"You can't ask for {', '.join(unknown)}. Choose from {', '.join(offered)}.")
    cfg = await coding_keys.itsm_config(session, settings)
    if cfg["problem"]:
        raise HTTPException(
            503, "Key requests can't be taken right now: the ITSM hand-off isn't working. Ask a platform admin."
        )
    r = coding_keys.new_request(
        requester=who.username.lower(),
        requester_email=who.email,
        requester_name=who.name,
        groups=sorted(who.groups),
        tool=body.tool.strip(),
        purpose=body.purpose.strip(),
        models=sorted(set(body.models)) or offered,
        budget_usd=body.budget_usd,
    )
    if body.change_key_id:
        target = await session.get(ApiKey, body.change_key_id)
        owners = {s.lower() for s in (who.username, who.email) if s}
        if not target or target.owner_type != "user" or target.owner.lower() not in owners or target.status != "active":
            raise HTTPException(409, "This key is no longer available for changes.")
        r.key_id = body.change_key_id
    if cfg["kind"]:
        try:
            await coding_keys.open_ticket(r, cfg, settings)
        except ItsmError as exc:
            await audit.record(who.username, "keys.request", f"user:{r.requester}", coding_keys.detail(r), "failed")
            raise HTTPException(502, f"{cfg['connection_name']} didn't take the request: {exc}") from exc
    session.add(r)
    await session.commit()
    await audit.record(who.username, "keys.request", f"user:{r.requester}", coding_keys.detail(r))
    await _approve_automatically(session, settings, r, body.budget_usd)
    return request_view(r)


async def _approve_automatically(session: AsyncSession, settings: Settings, r: KeyRequest, asked_usd: float) -> None:
    """Approve a new-key request at once when the requester is in a group an admin
    chose for automatic approval and asks for no more than the budget per person.
    The key gets that budget. A request for a change to a key, or for more, waits for
    an admin; so does every request while there's no budget per person, and this one
    if the gateway can't create the key now.
    """
    from .key_requests import issue_key

    group = coding_keys.auto_group(r.groups or [], await coding_keys.auto_groups(session))
    budget_usd, budget_duration = await coding_keys.person_budget(session, settings)
    # Never without a budget limit: a key with none always needs an admin.
    if not group or r.key_id or budget_usd <= 0 or asked_usd > budget_usd:
        return
    try:
        await issue_key(
            session,
            settings,
            r,
            models=r.models,
            budget_usd=budget_usd,
            budget_duration=budget_duration,
            days=settings.dev_key_days,
            note=f"Approved automatically for members of {group}.",
            by="posterra",
            group=group,
        )
    except HTTPException:
        # Nothing was changed: the request waits for an admin.
        await session.rollback()
        await session.refresh(r)


async def _own_request(session: AsyncSession, who: Principal, request_id: str) -> KeyRequest:
    """One of this person's key requests, or a 404 (also when it is someone else's)."""
    r = await session.get(KeyRequest, request_id)
    if r is None or r.requester.lower() != who.username.lower():
        raise HTTPException(404, "No such key request.")
    return r


@router.delete("/coding-tools/requests/{request_id}")
async def cancel_request(
    request_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """Withdraw a request still waiting for approval, noting it on the ticket. Audited."""
    r = await _own_request(session, who, request_id)
    if r.status != "pending":
        raise HTTPException(409, "Only a request that is still waiting can be withdrawn.")
    r.status, r.decided_by, r.decided_at = "cancelled", who.username, now()
    await coding_keys.note_ticket(
        r,
        settings,
        comment="Withdrawn by the requester in Posterra.",
        work_note=f"{who.username} withdrew the key request in Posterra.",
        close="withdrawn",
    )
    await session.commit()
    await audit.record(who.username, "keys.request_cancel", f"user:{r.requester}", coding_keys.detail(r))
    return request_view(r)


def check_collectable(r: KeyRequest) -> None:
    """Raise unless this request has an approved key waiting to be collected."""
    if r.status == "collected":
        raise HTTPException(410, "This key was already collected. If you lost it, revoke it and request a new one.")
    if r.status != "approved" or not r.sealed_key:
        raise HTTPException(409, "There is no approved key to collect on this request.")
    if r.collect_by and aware(r.collect_by) <= now():
        raise HTTPException(410, "The time to collect this key has passed. Request a new one.")


async def collect(
    session: AsyncSession, settings: Settings, r: KeyRequest, actor: str, **audit_extra: Any
) -> dict[str, Any]:
    """Hand over the approved key once: wipe it and any sign-in code, audit, and
    return the key with its setup. The request must be collectable."""
    key = coding_keys.unseal(settings, r.sealed_key)
    k = await session.get(ApiKey, r.key_id)
    r.status, r.sealed_key, r.collected_at = "collected", "", now()
    r.signin_hash, r.signin_expires = "", None
    await session.commit()
    await audit.record(
        actor, "keys.collect", f"user:{r.requester}", coding_keys.detail(r, key_id=r.key_id, **audit_extra)
    )
    models = list(k.models) if k else r.models
    return {
        **coding_keys.setup(settings, models),
        "key": key,
        "hint": k.key_hint if k else "",
        "expires_at": k.expires_at if k else None,
    }


@router.post("/coding-tools/requests/{request_id}/collect")
async def collect_key(
    request_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """The approved key, once. Posterra forgets it afterwards."""
    r = await _own_request(session, who, request_id)
    check_collectable(r)
    return await collect(session, settings, r, who.username)


def signin_hash(code: str) -> str:
    """What Posterra keeps of a one-time sign-in code."""
    return hashlib.sha256(code.encode()).hexdigest()


@router.post("/coding-tools/requests/{request_id}/vscode")
async def vscode_link(
    request_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """A link that opens VS Code and signs Posterra Code in with the approved key.
    The link holds the gateway address, a one-time code and whose key it is, never
    the key; a new link replaces the last one. The key stays waiting until Posterra
    Code swaps the code for it (POST /api/ide/sign-in). Posterra Code shows the name
    before signing in and refuses the key if the gateway answers for someone else,
    so a link made with a colleague's code shows the colleague's name or fails."""
    r = await _own_request(session, who, request_id)
    check_collectable(r)
    gateway = settings.gateway_public_url.rstrip("/")
    if not gateway:
        raise HTTPException(409, "Posterra doesn't know the gateway's address. Ask a platform admin to set it.")
    code = secrets.token_urlsafe(32)
    expires = now() + timedelta(minutes=SIGNIN_MINUTES)
    if r.collect_by and aware(r.collect_by) < expires:
        expires = aware(r.collect_by)
    r.signin_hash, r.signin_expires = signin_hash(code), expires
    await session.commit()
    await audit.record(who.username, "keys.vscode_link", f"user:{r.requester}", coding_keys.detail(r, key_id=r.key_id))
    return {
        "link": f"{VSCODE_SIGNIN}?{urlencode({'gateway': gateway, 'user': r.requester, 'code': code})}",
        "gateway_url": gateway,
        "expires_at": expires,
    }


@router.delete("/coding-tools/key")
async def revoke_key(
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """A developer can always switch their own key off (for example if it leaked)."""
    old = [k for k in await coding_keys.keys_of(session, who.username) if k.status != "blocked"]
    if not old:
        raise HTTPException(404, "You don't have a coding-tools key.")
    try:
        await coding_keys.revoke(old)
    except GatewayError as exc:
        raise HTTPException(502, str(exc)) from exc
    await session.commit()
    for k in old:
        await audit.record(who.username, "keys.revoke", f"user:{k.owner}", _detail(k, coding_tools=True))
    return {"revoked": len(old)}


async def principal_for_key(session: AsyncSession, settings: Settings, key: str) -> Principal | None:
    """Who a coding-tools key belongs to, for the Connector Hub's MCP server.
    Only live, unexpired coding-tools keys count."""
    from ..ide import coding_key, key_problem

    k = await coding_key(session, key)
    if k is None or key_problem(k):
        return None
    return Principal(
        sub=f"key:{k.lineage_id or k.id}",
        username=k.owner,
        email="",
        name="",
        roles=frozenset({settings.builder_role}),
        groups=frozenset(k.groups or []),
        token="",
    )
