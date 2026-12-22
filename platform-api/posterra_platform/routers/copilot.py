"""AIOps copilot: ask Posterra about its own operation, and open a ServiceNow
incident with the evidence and trace ids attached (docs/aiops-copilot.md)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..adapters.litellm import GatewayError
from ..aiops import copilot
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..connectors import hub
from ..connectors.base import ConnectorError
from ..db import Alias, Connection, Setting, get_session
from ..deps import adapters
from ..telemetry import current_trace_id
from .connections import _hub_post

router = APIRouter(prefix="/api/copilot", tags=["copilot"])
SETTINGS_KEY = "copilot"
SUGGESTIONS = [
    "Why did spend change yesterday?",
    "Which workspaces spent the most this month?",
    "Are any models or connectors failing right now?",
    "What did policies block this week?",
    "Which agents are the riskiest, and who owns them?",
    "Which keys are close to their budget?",
    "What changed in the gateway in the last 7 days?",
]


async def _config(session: AsyncSession, settings: Settings) -> dict[str, str]:
    """The copilot's chat alias and ServiceNow connection, with the installation's
    default alias when none is saved.
    """
    row = await session.get(Setting, SETTINGS_KEY)
    try:
        cfg = json.loads(row.value) if row and row.value else {}
    except ValueError:
        cfg = {}
    return {
        "alias": str(cfg.get("alias") or settings.copilot_alias),
        "connection_id": str(cfg.get("connection_id") or ""),
    }


@router.get("")
async def overview(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """The copilot settings, the chat aliases to pick from, the ServiceNow connections
    and whether each can create incidents, the suggested questions and the traces
    link (admins only).
    """
    aliases = (await session.scalars(select(Alias).where(Alias.type == "chat").order_by(Alias.name))).all()
    conns = (await session.scalars(select(Connection).where(Connection.type == "servicenow"))).all()
    return {
        "settings": await _config(session, settings),
        "aliases": [a.name for a in aliases],
        "servicenow": [
            {
                "id": c.id,
                "name": c.name,
                "ready": c.enabled and c.allow_write and "create_incident" in (c.enabled_actions or []),
            }
            for c in conns
        ],
        "suggestions": SUGGESTIONS,
        "traces_url": settings.traces_public_url,
    }


class SettingsIn(BaseModel):
    """The chat alias the copilot uses, and the ServiceNow connection for incidents."""

    alias: str = Field(min_length=1, max_length=100)
    connection_id: str = Field(default="", max_length=60)


@router.put("/settings")
async def set_settings(
    body: SettingsIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Save the copilot settings. The alias must be a chat alias and the connection
    must exist. Audited.
    """
    a = await session.get(Alias, body.alias)
    if a is None or a.type != "chat":
        raise HTTPException(400, f"{body.alias} isn't a chat alias.")
    if body.connection_id and await session.get(Connection, body.connection_id) is None:
        raise HTTPException(400, "That connection doesn't exist.")
    row = await session.get(Setting, SETTINGS_KEY)
    if row is None:
        row = Setting(key=SETTINGS_KEY)
        session.add(row)
    row.value = json.dumps(body.model_dump())
    await session.commit()
    await audit.record(who.username, "copilot.settings", "", body.model_dump())
    return await _config(session, settings)


class Turn(BaseModel):
    """One earlier turn of the conversation."""

    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=8000)


class AskIn(BaseModel):
    """A question, up to 20 earlier turns, and an alias to use instead of the saved
    one.
    """

    question: str = Field(min_length=1, max_length=2000)
    history: list[Turn] = Field(default_factory=list, max_length=20)
    alias: str = Field(default="", max_length=100)


@router.post("/ask")
async def ask(
    body: AskIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Answer an operations question with the copilot, which reads Posterra's data
    through its tools and may propose an incident. Returns the answer, the steps
    taken and the trace id. Audited.
    """
    cfg = await _config(session, settings)
    alias = body.alias or cfg["alias"]
    a = await session.get(Alias, alias)
    if a is None or a.type != "chat":
        raise HTTPException(400, f"{alias} isn't a chat alias. Pick another in the copilot settings.")
    try:
        out = await copilot.ask(
            session,
            adapters().gateway,
            body.question.strip(),
            [t.model_dump() for t in body.history],
            alias,
            who.username,
        )
    except GatewayError as exc:
        await audit.record(
            who.username, "copilot.ask", alias, {"question": body.question[:300], "error": str(exc)[:300]}, "failed"
        )
        raise HTTPException(502, str(exc)) from exc
    trace_id = current_trace_id()
    await audit.record(
        who.username,
        "copilot.ask",
        alias,
        {
            "question": body.question[:300],
            "tools": [s["tool"] for s in out["steps"]],
            "incident_proposed": bool(out["incident"]),
        },
    )
    return {**out, "trace_id": trace_id}


class IncidentIn(BaseModel):
    """An incident to open in ServiceNow from a copilot answer, with the trace ids to
    attach.
    """

    connection_id: str = Field(min_length=1, max_length=60)
    short_description: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=8000)
    urgency: str = Field(default="3", pattern="^[123]$")
    # Trace ids of the copilot answer and anything it found, attached to the incident
    trace_ids: list[str] = Field(default_factory=list, max_length=20)


@router.post("/incident", status_code=201)
async def open_incident(
    body: IncidentIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Open the incident the copilot proposed, after an admin has read and edited it."""
    conn = await session.get(Connection, body.connection_id)
    if conn is None or conn.type != "servicenow":
        raise HTTPException(400, "Pick a ServiceNow connection.")
    traces = [
        t
        for t in dict.fromkeys(x.strip() for x in body.trace_ids)
        if len(t) == 32 and all(c in "0123456789abcdef" for c in t)
    ]
    footer = [f"Raised from Posterra's AIOps copilot by {who.username}."]
    if traces:
        footer.append("Trace ids: " + ", ".join(traces))
        if settings.traces_public_url:
            footer.append(f"Traces: {settings.traces_public_url}")
    args = {
        "short_description": body.short_description,
        "description": (body.description.strip() + "\n\n" + "\n".join(footer)).strip(),
        "urgency": body.urgency,
        "impact": "3",
    }
    if settings.connector_hub_url:
        caller = {"via": "console", "name": who.username, "admin": True}
        out = await _hub_post(
            settings,
            f"/internal/hub/connections/{conn.id}/invoke",
            {"action": "create_incident", "args": args, "caller": caller},
            request,
        )
        result = out.get("result") or {}
    else:
        caller_obj = hub.Caller(via="console", name=who.username, admin=True, trace=hub.trace_headers(request.headers))
        try:
            result = await hub.invoke(
                session,
                conn,
                "create_incident",
                args,
                caller_obj,
                settings.encryption_key,
                settings.connector_secret_dir,
            )
        except ConnectorError as exc:
            await audit.record(who.username, "copilot.incident", conn.id, {"error": str(exc)[:300]}, "failed")
            raise HTTPException(exc.status if exc.status in (400, 403, 404, 429, 503) else 502, str(exc)) from exc
    row = (result or {}).get("result") or {}
    await audit.record(who.username, "copilot.incident", conn.id, {"number": row.get("number", ""), "traces": traces})
    return {"number": row.get("number", ""), "link": (result or {}).get("link", ""), "trace_ids": traces}
