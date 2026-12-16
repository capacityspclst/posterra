"""Connector Hub endpoints.

- /internal/connectors/*  Posterra Connector components inside Studio (shared
  internal token). The flow id decides the rules: a published agent uses its
  workspace, a draft gets the connection's draft access.
- /internal/hub/*         The Platform API asking the Hub to test a
  connection or try an action for an admin.
- /mcp, /mcp/<id>         MCP clients, signed in with a Posterra (Keycloak) token
  or a person's coding-tools key (My workspace, Access & requests).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import TOKEN_HEADER, Principal, current_principal, require_builder, require_internal
from ..config import Settings, get_settings
from ..connectors import hub, mcp_server
from ..connectors.base import ConnectorError
from ..db import Agent, Connection, get_session

router = APIRouter(tags=["connector-hub"])


class RunIn(BaseModel):
    """A Studio flow running one connector action: the action, its arguments and the
    flow's id.
    """

    action: str = Field(max_length=100)
    args: dict[str, Any] = Field(default_factory=dict)
    flow_id: str = Field(default="", max_length=64)


class CallerIn(BaseModel):
    """Who is calling, as the Platform API tells the Connector Hub: by what route,
    their name and workspaces, the agent and whether it is published, and whether
    they are an admin.
    """

    via: str = "console"
    name: str = ""
    workspaces: list[str] = Field(default_factory=list)
    agent: str = ""
    agent_id: str = ""
    published: bool = True
    admin: bool = False


class InvokeIn(BaseModel):
    """A connector action for the hub to run, with the caller it runs for."""

    action: str = Field(max_length=100)
    args: dict[str, Any] = Field(default_factory=dict)
    caller: CallerIn = Field(default_factory=CallerIn)


def _status(exc: ConnectorError) -> int:
    """The HTTP status for a connector error: the connector's own for 400, 403, 404,
    429 and 503, else 502.
    """
    if exc.status in (400, 403, 404, 429, 503):
        return exc.status
    return 502


async def _connection(session: AsyncSession, conn_id: str) -> Connection:
    """A connection by id, or a 404."""
    conn = await session.get(Connection, conn_id)
    if conn is None:
        raise HTTPException(404, "That connection doesn't exist.")
    return conn


async def flow_caller(session: AsyncSession, flow_id: str, trace: dict[str, str]) -> hub.Caller:
    """The caller for a Studio flow: a published agent runs as its owner in its
    workspaces; a draft or unknown flow gets draft access only.
    """
    agent = await session.get(Agent, flow_id) if flow_id else None
    if agent is not None and agent.status == "published":
        return hub.Caller(
            via="flow",
            name=agent.owner,
            workspaces=frozenset({agent.workspace}),
            agent=agent.name,
            agent_id=flow_id,
            published=True,
            trace=trace,
        )
    return hub.Caller(
        via="flow",
        name=f"draft {flow_id[:8] or 'flow'}",
        published=False,
        trace=trace,
        agent=agent.name if agent else "",
        agent_id=flow_id,
    )


def person_caller(who: Principal, trace: dict[str, str]) -> hub.Caller:
    """The caller for a person using MCP with their own key: their workspaces (default
    when they have none), treated as published.
    """
    spaces = {g.split("/", 1)[1] for g in who.groups if g.startswith("workspaces/")} or {"default"}
    return hub.Caller(via="mcp", name=who.username, workspaces=frozenset(spaces), published=True, trace=trace)


def _listing(conn: Connection, caller: hub.Caller) -> dict[str, Any] | None:
    """A connection's actions this caller may use, as tools for Studio, or None when
    there are none.
    """
    actions = hub.usable(conn, caller)
    if not actions:
        return None
    c = hub.connector_of(conn)
    return {
        "id": conn.id,
        "name": conn.name,
        "type": conn.type,
        "connector": c.name,
        "description": conn.description or c.description,
        "actions": [a.public() for a in actions],
    }


# ------------------------------------------------------------ Studio
@router.get("/internal/connectors/tools", dependencies=[Depends(require_internal)])
async def tools_for_flow(
    request: Request, flow_id: str = "", session: AsyncSession = Depends(get_session)
) -> list[dict[str, Any]]:
    """The connector actions a flow may use, as tools (internal: Studio's Posterra
    components).
    """
    caller = await flow_caller(session, flow_id, hub.trace_headers(request.headers))
    conns = (await session.scalars(select(Connection).order_by(Connection.name))).all()
    return [x for c in conns if (x := _listing(c, caller))]


@router.post("/internal/connectors/{conn_id}/run", dependencies=[Depends(require_internal)])
async def run_for_flow(
    conn_id: str,
    body: RunIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Run one connector action for a Studio flow, with the flow's rights (internal)."""
    conn = await _connection(session, conn_id)
    caller = await flow_caller(session, body.flow_id, hub.trace_headers(request.headers))
    try:
        result = await hub.invoke(
            session, conn, body.action, body.args, caller, settings.encryption_key, settings.connector_secret_dir
        )
    except ConnectorError as exc:
        raise HTTPException(_status(exc), str(exc)) from exc
    return {"result": result}


# ------------------------------------------------------------ Platform API
@router.post("/internal/hub/connections/{conn_id}/test", dependencies=[Depends(require_internal)])
async def hub_test(
    conn_id: str, session: AsyncSession = Depends(get_session), settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    """Test a connection's credentials and list the tools it offers (internal: runs in
    the Connector Hub).
    """
    conn = await _connection(session, conn_id)
    ok, message, tools = await hub.test(conn, settings.encryption_key, settings.connector_secret_dir)
    return {"ok": ok, "message": message, "tools": tools}


@router.post("/internal/hub/connections/{conn_id}/invoke", dependencies=[Depends(require_internal)])
async def hub_invoke(
    conn_id: str,
    body: InvokeIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Run a connector action in the Connector Hub for the caller the Platform API
    names (internal).
    """
    conn = await _connection(session, conn_id)
    c = body.caller
    caller = hub.Caller(
        via=c.via,
        name=c.name,
        workspaces=frozenset(c.workspaces),
        agent=c.agent,
        agent_id=c.agent_id,
        published=c.published,
        admin=c.admin,
        trace=hub.trace_headers(request.headers),
    )
    try:
        result = await hub.invoke(
            session, conn, body.action, body.args, caller, settings.encryption_key, settings.connector_secret_dir
        )
    except ConnectorError as exc:
        raise HTTPException(_status(exc), str(exc)) from exc
    return {"result": result}


class EstateScanIn(BaseModel):
    """An AI estate scan of up to the last 30 days, for an admin."""

    days: int = Field(default=30, ge=1, le=30)
    caller: CallerIn = Field(default_factory=CallerIn)


@router.post("/internal/hub/connections/{conn_id}/ai-estate-scan", dependencies=[Depends(require_internal)])
async def hub_estate_scan(
    conn_id: str,
    body: EstateScanIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Scan a connection's system for AI apps people use (internal: runs in the
    Connector Hub).
    """
    conn = await _connection(session, conn_id)
    caller = hub.Caller(via="console", name=body.caller.name, admin=True, trace=hub.trace_headers(request.headers))
    try:
        return await hub.scan_estate(
            session, conn, body.days, caller, settings.encryption_key, settings.connector_secret_dir
        )
    except ConnectorError as exc:
        raise HTTPException(_status(exc), str(exc)) from exc


class PeopleIn(BaseModel):
    """Email addresses to look up in an identity or HR system (at most 500)."""

    emails: list[str] = Field(default_factory=list, max_length=500)
    caller: CallerIn = Field(default_factory=CallerIn)


@router.post("/internal/hub/connections/{conn_id}/people-status", dependencies=[Depends(require_internal)])
async def hub_people_status(
    conn_id: str,
    body: PeopleIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Whether each person still works here, from an identity or HR connection, for
    leaver checks on agent owners (internal).
    """
    conn = await _connection(session, conn_id)
    caller = hub.Caller(via="console", name=body.caller.name, admin=True, trace=hub.trace_headers(request.headers))
    try:
        return await hub.people_status(
            session, conn, body.emails, caller, settings.encryption_key, settings.connector_secret_dir
        )
    except ConnectorError as exc:
        raise HTTPException(_status(exc), str(exc)) from exc


# ------------------------------------------------------------ MCP
async def mcp_principal(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Principal:
    """A Posterra sign-in token, or the person's coding-tools key (sk-...),
    which coding agents can keep in their MCP settings."""
    auth = request.headers.get("Authorization") or ""
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if bearer.startswith("sk-") and not request.headers.get(TOKEN_HEADER):
        from .dev_tools import principal_for_key

        who = await principal_for_key(session, settings, bearer)
        if who is None:
            raise HTTPException(
                401,
                "That key isn't a live coding-tools key. "
                "Request a new one in Posterra under My workspace, Access & requests.",
            )
        return who
    return await require_builder(await current_principal(request, settings), settings)


async def _mcp(
    request: Request, session: AsyncSession, settings: Settings, who: Principal, conn_id: str | None
) -> Response:
    """Answer one MCP JSON-RPC message (or a batch) for a person signed in with their
    key: list the connector actions they may use as tools, and run them with their
    rights. Notifications get 202.
    """
    try:
        message = await request.json()
    except ValueError:
        return JSONResponse(mcp_server._error(None, -32700, "Parse error"), status_code=400)
    caller = person_caller(who, hub.trace_headers(request.headers))
    # A coding-tools key whose organisation level is Guided gets read-only tools only.
    reads_only = False
    if who.sub.startswith("key:"):
        from .. import ide

        reads_only = ide.level_for((await ide.get_settings_row(session))["levels"], who.groups) == "guided"

    async def tools() -> list[mcp_server.Tool]:
        """The MCP tools for this caller: every usable action of one connection, or of
        all of them.
        """
        if conn_id:
            conns = [await _connection(session, conn_id)]
        else:
            conns = list((await session.scalars(select(Connection).order_by(Connection.id))).all())
        out: list[mcp_server.Tool] = []
        for conn in conns:
            for a in hub.usable(conn, caller):
                if reads_only and a.write:
                    continue
                out.append((mcp_server.tool_name(conn.id, a.name, prefixed=conn_id is None), conn.id, a, conn.name))
        return out

    async def call(tool: mcp_server.Tool, args: dict[str, Any]) -> Any:
        """Run the connector action behind an MCP tool for this caller."""
        conn = await _connection(session, tool[1])
        return await hub.invoke(
            session, conn, tool[2].name, args, caller, settings.encryption_key, settings.connector_secret_dir
        )

    name = f"Posterra · {conn_id}" if conn_id else "Posterra connections"
    if isinstance(message, list):
        replies = [r for m in message if (r := await mcp_server.handle(m, tools, call, name))]
        return JSONResponse(replies) if replies else Response(status_code=202)
    reply = await mcp_server.handle(message, tools, call, name)
    if reply is None:
        return Response(status_code=202)
    return JSONResponse(reply)


@router.post("/mcp")
async def mcp_all(
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(mcp_principal),
) -> Response:
    """The Connector Hub's MCP server: tools from every connection the caller may use
    (sign in with a coding-tools key or a Posterra session).
    """
    return await _mcp(request, session, settings, who, None)


@router.post("/mcp/{conn_id}")
async def mcp_one(
    conn_id: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(mcp_principal),
) -> Response:
    """The MCP server for one connection only."""
    return await _mcp(request, session, settings, who, conn_id)


@router.get("/mcp")
@router.get("/mcp/{conn_id}")
async def mcp_no_stream(conn_id: str = "") -> Response:
    # Stateless server: no server-initiated messages, so no SSE stream.
    """MCP's optional GET stream: refused (405), because this server never sends
    messages of its own.
    """
    return Response(status_code=405, headers={"Allow": "POST"})
