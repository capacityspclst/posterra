"""Coding-tools keys: what a developer's key is, and the request flow that
gets them one.

Developers don't create keys. They request one in My workspace (Access &
requests); a platform admin approves or rejects the request on Approvals, and only then does Posterra
issue the key. When an admin points key requests at a ServiceNow connection,
each request is also a ticket there: a catalog request (its own approvals
run, and Posterra waits for them) or an incident. Posterra keeps the ticket
up to date and closes it. The approved key waits, encrypted, until the
developer collects it once on the same page (docs/coding-tools.md).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import UTC, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import audit
from .adapters.litellm import GatewayError
from .config import Settings, get_settings
from .connectors import hub
from .connectors.base import ConnectorError
from .crypto import decrypt, encrypt
from .db import Alias, ApiKey, Connection, KeyRequest, Setting, new_id, now, sessions
from .deps import adapters

log = logging.getLogger("posterra.coding_keys")
KEY_NAME = "coding tools"
ITSM_SETTING = "keys.request_itsm"
# The budget each person's coding-tools key starts with, as an admin set it
# (number: US dollars, 0 for none; value: the period), else as installed.
BUDGET_SETTING = "keys.person_budget"
# Groups whose requests for a new key are approved without an admin (Keys page).
AUTO_SETTING = "keys.auto_approve"
OPEN = ("pending", "approved")
SN_USER_MISSING = "no ServiceNow user"


class ItsmError(Exception):
    """ServiceNow refused or didn't answer while Posterra raised or followed a key
    request ticket.
    """


def key_token(key: str) -> str:
    """LiteLLM's id for a key: the SHA-256 of the key itself."""
    return hashlib.sha256(key.encode()).hexdigest()


def aware(dt: Any) -> Any:
    """A datetime with UTC attached when the database returned it without a time zone."""
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


async def save_person_budget(session: AsyncSession, usd: float, duration: str) -> bool:
    """Set the budget each person's new coding-tools key starts with. Returns whether it
    changed. The caller commits and audits."""
    row = await session.get(Setting, BUDGET_SETTING)
    if row is not None and (row.number, row.value) == (usd, duration):
        return False
    if row is None:
        row = Setting(key=BUDGET_SETTING)
        session.add(row)
    row.number, row.value = usd, duration
    return True


async def auto_groups(session: AsyncSession) -> list[str]:
    """The groups whose new-key requests are approved automatically (none by default)."""
    row = await session.get(Setting, AUTO_SETTING)
    try:
        groups = json.loads(row.value) if row and row.value else []
    except ValueError:
        groups = []
    return [g for g in groups if isinstance(g, str) and g] if isinstance(groups, list) else []


async def save_auto_groups(session: AsyncSession, groups: list[str]) -> None:
    """Save the automatic-approval groups. The caller commits and audits."""
    row = await session.get(Setting, AUTO_SETTING)
    if row is None:
        row = Setting(key=AUTO_SETTING)
        session.add(row)
    row.value = json.dumps(groups)


def auto_group(mine: list[str] | set[str] | frozenset[str], groups: list[str]) -> str:
    """The first automatic-approval group this person is in, or "". Groups match as
    Keycloak paths without the leading slash, as guidance levels and skills do."""
    have = {str(g).lstrip("/") for g in mine}
    return next((g for g in groups if g.lstrip("/") in have), "")


async def person_budget(session: AsyncSession, settings: Settings) -> tuple[float, str]:
    """The budget a person's new coding-tools key starts with, and its period: as an
    admin last set it (the recommended setup does), else as installed.
    """
    row = await session.get(Setting, BUDGET_SETTING)
    if row is None:
        return settings.dev_key_budget_usd, settings.dev_key_budget_duration
    return row.number, row.value or settings.dev_key_budget_duration


async def offered_models(session: AsyncSession, settings: Settings) -> list[str]:
    """Aliases a developer can ask for (an admin may grant others)."""
    aliases = (await session.scalars(select(Alias))).all()
    names = {a.name for a in aliases}
    wanted = [m for m in settings.dev_key_models if m in names]
    return wanted or sorted(a.name for a in aliases if a.type == "chat")


async def keys_of(session: AsyncSession, username: str) -> list[ApiKey]:
    """A person's live coding-tools keys (normally one)."""
    return list(
        (
            await session.scalars(
                select(ApiKey).where(
                    ApiKey.owner_type == "user",
                    func.lower(ApiKey.owner) == username.lower(),
                    ApiKey.name == KEY_NAME,
                    ApiKey.status.in_(("active", "blocked", "retiring")),
                )
            )
        ).all()
    )


async def revoke(keys: list[ApiKey]) -> None:
    """Delete keys at the gateway and mark them revoked."""
    tokens = [k.key_token for k in keys if k.key_token]
    if tokens:
        await adapters().gateway.delete_keys(tokens)
    for k in keys:
        k.status, k.revoked_at = "revoked", now()


def setup(settings: Settings, models: list[str]) -> dict[str, Any]:
    """What a developer's tools need besides their key: the gateway address, its OpenAI
    base URL, the MCP server address and the models on the key.
    """
    gateway = settings.gateway_public_url.rstrip("/")
    return {
        "gateway_url": gateway,
        "openai_base_url": f"{gateway}/v1",
        "mcp_url": f"{settings.connectors_public_url.rstrip('/')}/mcp",
        "models": models,
        "chat_models": [m for m in models if not m.startswith("embed")],
    }


# ------------------------------------------------------------------ ITSM
async def itsm_config(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    """Where key requests go, as an admin last set it on the Keys page, else as installed."""
    row = await session.get(Setting, ITSM_SETTING)
    saved: dict[str, Any] = {}
    if row and row.value:
        try:
            saved = json.loads(row.value)
        except ValueError:
            saved = {}
    ref = str(saved.get("connection", settings.key_request_connection) or "").strip()
    item = str(saved.get("catalog_item", settings.key_request_catalog_item) or "").strip()
    wait = bool(saved.get("wait_for_approval", settings.key_request_wait_for_approval))
    out: dict[str, Any] = {
        "connection": ref,
        "connection_id": "",
        "connection_name": "",
        "catalog_item": item,
        "wait_for_approval": wait,
        "kind": "",
        "problem": "",
    }
    if not ref:
        return out
    conn = (
        await session.get(Connection, ref)
        or (await session.scalars(select(Connection).where(func.lower(Connection.name) == ref.lower()))).first()
    )
    if conn is None:
        out["problem"] = f"There is no connection called {ref}."
    elif conn.type != "servicenow":
        out["problem"] = f"{conn.name} isn't a ServiceNow connection."
    elif not conn.enabled:
        out["problem"] = f"The {conn.name} connection is switched off."
    if conn is not None:
        out.update(connection_id=conn.id, connection_name=conn.name)
    if not out["problem"]:
        out["kind"] = "catalog" if item else "incident"
    return out


async def save_itsm(session: AsyncSession, connection: str, catalog_item: str, wait: bool) -> None:
    """Save where key requests go in ServiceNow: the connection, the catalog item and
    whether to wait for ServiceNow's own approvals.
    """
    row = await session.get(Setting, ITSM_SETTING) or Setting(key=ITSM_SETTING)
    row.value = json.dumps({"connection": connection, "catalog_item": catalog_item, "wait_for_approval": wait})
    session.add(row)


async def _itsm(settings: Settings, conn_id: str, action: str, args: dict[str, Any], who: str) -> dict[str, Any]:
    """Run a ServiceNow action as Posterra itself (via "platform")."""
    from .routers.connections import _hub_post

    try:
        if settings.connector_hub_url:
            from fastapi import HTTPException

            try:
                out = await _hub_post(
                    settings,
                    f"/internal/hub/connections/{conn_id}/invoke",
                    {"action": action, "args": args, "caller": {"via": "platform", "name": who}},
                    None,
                )
            except HTTPException as exc:
                raise ItsmError(str(exc.detail)) from exc
            return out.get("result") or {}
        async with sessions()() as s:
            conn = await s.get(Connection, conn_id)
            if conn is None:
                raise ItsmError("The ITSM connection no longer exists.")
            result = await hub.invoke(
                s,
                conn,
                action,
                args,
                hub.Caller(via="platform", name=who),
                settings.encryption_key,
                settings.connector_secret_dir,
            )
            return result if isinstance(result, dict) else {}
    except ConnectorError as exc:
        raise ItsmError(str(exc)) from exc


def _ticket_text(r: KeyRequest, settings: Settings) -> str:
    """The text of a key request's ticket: who asks, for which tool and models, the
    budget and why. Never the key.
    """
    budget = f"${r.budget_usd:g} every {settings.dev_key_budget_duration}" if r.budget_usd else "no limit asked for"
    return "\n".join(
        [
            f"{r.requester_name or r.requester} ({r.requester}) asks for a Posterra key for their coding tools.",
            f"Tool: {r.tool or 'not given'}",
            f"Models: {', '.join(r.models) or 'the standard set'}",
            f"Budget: {budget}",
            f"What for: {r.purpose}",
            "",
            "A Posterra platform admin approves or rejects it on the Approvals page: "
            f"{settings.console_public_url.rstrip('/')}/approvals#key-requests . Posterra issues the key only then, "
            "never through this ticket, and closes the ticket.",
        ]
    )


async def open_ticket(r: KeyRequest, cfg: dict[str, Any], settings: Settings) -> None:
    """Open the request's ticket. Raises ItsmError if ServiceNow didn't take it."""
    text = _ticket_text(r, settings)
    who = r.requester_email or r.requester
    if cfg["kind"] == "catalog":
        args: dict[str, Any] = {
            "item": cfg["catalog_item"],
            "requested_for": who,
            "description": text,
            "variables": {
                "posterra_request": r.id,
                "tool": r.tool,
                "purpose": r.purpose,
                "models": ", ".join(r.models),
                "budget_usd": str(r.budget_usd or ""),
            },
        }
        try:
            out = await _itsm(settings, cfg["connection_id"], "order_item", args, "key requests")
        except ItsmError as exc:
            if SN_USER_MISSING not in str(exc):
                raise
            # The person has no ServiceNow account under that name: order it
            # without them (the description says who it is for).
            args.pop("requested_for")
            out = await _itsm(settings, cfg["connection_id"], "order_item", args, "key requests")
        row = out.get("result") or {}
        r.ticket_approval = str(row.get("approval") or "")
    else:
        out = await _itsm(
            settings,
            cfg["connection_id"],
            "create_incident",
            {
                "short_description": f"Posterra coding-tools key for {r.requester_name or r.requester}",
                "description": text,
                "urgency": "3",
                "impact": "3",
                "caller": who,
            },
            "key requests",
        )
        row = out.get("result") or {}
    r.ticket_kind = cfg["kind"]
    r.ticket = str(row.get("number") or "")
    r.ticket_state = str(row.get("state") or "")
    r.ticket_link = str(out.get("link") or "")
    r.ticket_checked_at = now()


async def note_ticket(r: KeyRequest, settings: Settings, *, comment: str, work_note: str, close: str) -> None:
    """Add to and close the request's ticket. Failures are kept on the request, not raised.
    close: done | refused | withdrawn"""
    if not r.ticket:
        return
    cfg = await _cfg()
    if not cfg["connection_id"]:
        r.ticket_error = "The ITSM connection is no longer set, so the ticket wasn't updated."
        return
    if r.ticket_kind == "catalog":
        action = "update_requested_item"
        state = {"done": "closed complete", "refused": "closed incomplete", "withdrawn": "closed skipped"}[close]
    else:
        action = "update_incident"
        state = {"done": "resolved", "refused": "canceled", "withdrawn": "canceled"}[close]
    args = {"number": r.ticket, "comments": comment, "work_notes": work_note, "state": state}
    try:
        out = await _itsm(settings, cfg["connection_id"], action, args, "key requests")
        r.ticket_state = str((out.get("result") or {}).get("state") or r.ticket_state)
        r.ticket_error = ""
    except ItsmError as exc:
        r.ticket_error = f"Couldn't update {r.ticket}: {exc}"[:1000]


async def _cfg() -> dict[str, Any]:
    """The current ServiceNow settings for key requests."""
    async with sessions()() as s:
        return await itsm_config(s, get_settings())


async def refresh_ticket(r: KeyRequest, settings: Settings, cfg: dict[str, Any]) -> bool:
    """Read a pending catalog request's approval from ServiceNow. Returns True if
    the request changed. A rejection there rejects the request here."""
    if r.status != "pending" or r.ticket_kind != "catalog" or not r.ticket or not cfg["connection_id"]:
        return False
    try:
        out = await _itsm(settings, cfg["connection_id"], "get_requested_item", {"number": r.ticket}, "key requests")
    except ItsmError as exc:
        r.ticket_error = f"Couldn't read {r.ticket}: {exc}"[:1000]
        r.ticket_checked_at = now()
        return True
    row = out.get("result") or {}
    before = (r.ticket_approval, r.ticket_state, r.status)
    r.ticket_approval = str(row.get("approval") or "")
    r.ticket_state = str(row.get("state") or "")
    r.ticket_checked_at, r.ticket_error = now(), ""
    if r.ticket_approval == "rejected":
        r.status, r.decided_by, r.decided_at = "rejected", "ServiceNow", now()
        r.note = r.note or f"Not approved in ServiceNow ({r.ticket})."
        await audit.record("ServiceNow", "keys.request_reject", f"user:{r.requester}", detail(r))
    elif r.ticket_state in ("4", "7"):
        r.status, r.decided_by, r.decided_at = "cancelled", "ServiceNow", now()
        r.note = r.note or f"{r.ticket} was closed in ServiceNow."
        await audit.record("ServiceNow", "keys.request_cancel", f"user:{r.requester}", detail(r))
    return (r.ticket_approval, r.ticket_state, r.status) != before


def waiting_on_itsm(r: KeyRequest, cfg: dict[str, Any]) -> bool:
    """True while a request waits for its ServiceNow catalog approvals before an admin
    can decide.
    """
    return (
        r.status == "pending"
        and r.ticket_kind == "catalog"
        and bool(r.ticket)
        and cfg.get("wait_for_approval", True)
        and r.ticket_approval != "approved"
    )


def detail(r: KeyRequest, **extra: Any) -> dict[str, Any]:
    """A key request's details for the audit log."""
    return {
        "request_id": r.id,
        "requester": r.requester,
        "tool": r.tool,
        "models": r.models,
        "budget_usd": r.budget_usd,
        "ticket": r.ticket,
        **extra,
    }


# ------------------------------------------------------------------ key
def seal(settings: Settings, key: str) -> str:
    """Encrypt an approved key until the developer collects it."""
    return encrypt(settings.encryption_key, key)


def unseal(settings: Settings, sealed: str) -> str:
    """Decrypt a sealed key when the developer collects it."""
    return decrypt(settings.encryption_key, sealed)


async def expire_uncollected(session: AsyncSession, settings: Settings) -> int:
    """Revoke approved keys nobody collected in time."""
    rows = (
        await session.scalars(
            select(KeyRequest).where(KeyRequest.status == "approved", KeyRequest.collect_by.is_not(None))
        )
    ).all()
    n = 0
    for r in rows:
        if aware(r.collect_by) > now():
            continue
        k = await session.get(ApiKey, r.key_id) if r.key_id else None
        try:
            if k is not None and k.status in ("active", "blocked"):
                await revoke([k])
        except GatewayError as exc:
            log.warning("couldn't revoke uncollected key %s: %s", r.key_id, exc)
            continue
        r.status, r.sealed_key = "expired", ""
        await audit.record("posterra", "keys.request_expire", f"user:{r.requester}", detail(r, key_id=r.key_id))
        n += 1
    await session.commit()
    return n


async def poll_once() -> None:
    """Follow pending catalog requests in ServiceNow, then revoke approved keys nobody
    collected in time.
    """
    settings = get_settings()
    async with sessions()() as s:
        cfg = await itsm_config(s, settings)
        if cfg["kind"] == "catalog":
            pending = (
                await s.scalars(
                    select(KeyRequest).where(
                        KeyRequest.status == "pending", KeyRequest.ticket_kind == "catalog", KeyRequest.ticket != ""
                    )
                )
            ).all()
            for r in pending:
                await refresh_ticket(r, settings, cfg)
            await s.commit()
        await expire_uncollected(s, settings)


async def poll_loop() -> None:
    """Background task: run poll_once every key_request_poll_seconds (at least 30)."""
    while True:
        await asyncio.sleep(max(30, get_settings().key_request_poll_seconds))
        try:
            await poll_once()
        except Exception as exc:  # noqa: BLE001
            log.warning("key request check failed: %s", exc)


def open_request_filter(username: str) -> Any:
    """SQL condition for a person's requests that are still open."""
    return (func.lower(KeyRequest.requester) == username.lower()) & or_(*(KeyRequest.status == s for s in OPEN))


def new_request(**kw: Any) -> KeyRequest:
    """A new key request with a fresh id."""
    return KeyRequest(id=new_id(), **kw)


def collect_window(settings: Settings) -> Any:
    """When an approved key must be collected by (at least a day from now)."""
    return now() + timedelta(days=max(1, settings.dev_key_collect_days))
