"""Connections: admins connect Posterra to business systems once, here.

Secrets are write-only: the API says whether each one is set, never what it
is. Tests and "try it" calls run in the Connector Hub (the only service that
reaches business systems), or in this process when no Hub URL is configured.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..adapters.keycloak import IdentityError
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..connectors import catalog, hub
from ..connectors.base import SECRET_REF_PREFIX, ConnectorError
from ..db import Connection, ConnectorCall, get_session
from ..deps import adapters

router = APIRouter(tags=["connections"])
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,58}[a-z0-9]$")
DRAFT_ACCESS = ("none", "read", "full")


class ConnectionIn(BaseModel):
    """A connection's settings: what it is called, its connector settings and secrets,
    which actions are on, whether writes are allowed, the workspaces that may use
    it, what draft agents may do, and a rate limit per minute.
    """

    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    settings: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    enabled_actions: list[str] | None = None
    allow_write: bool = False
    workspaces: list[str] = Field(default_factory=list)
    draft_access: str = "read"
    rate_limit: int = Field(default=60, ge=0, le=100_000)


class ConnectionCreate(ConnectionIn):
    """A new connection: the settings plus its connector type and optional id."""

    id: str = Field(default="", max_length=60)
    type: str


class ConnectionPatch(BaseModel):
    """Changes to a connection. Fields left out stay as they are. In settings, a secret
    left out is kept and an empty secret is removed.
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    settings: dict[str, Any] | None = None
    enabled: bool | None = None
    enabled_actions: list[str] | None = None
    allow_write: bool | None = None
    workspaces: list[str] | None = None
    draft_access: str | None = None
    rate_limit: int | None = Field(default=None, ge=0, le=100_000)


class TryIn(BaseModel):
    """One action to try from the console, with its arguments."""

    action: str = Field(max_length=100)
    args: dict[str, Any] = Field(default_factory=dict)


def _slug(text: str) -> str:
    """A connection id from its name: lower case and hyphens, 3 to 58 characters."""
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:58]
    return s if len(s) >= 3 else f"{s or 'conn'}-1"


def connection_out(conn: Connection, settings: Settings) -> dict[str, Any]:
    """A connection for the console: settings, which secrets are set (never their
    values), actions, access and its last test. A secret that can't be decrypted, as
    after a reinstall with a new key, shows as needing to be entered again.
    """
    c = catalog.get(conn.type)
    secret_state: dict[str, str] = {}
    try:
        stored = hub.secrets_of(conn, settings.encryption_key)
    except Exception:  # noqa: BLE001 - wrong key after a reinstall
        stored = {}
    for s in c.settings if c else []:
        if s.secret:
            v = stored.get(s.name, "")
            secret_state[s.name] = "reference" if v.startswith(SECRET_REF_PREFIX) else ("set" if v else "")
    actions = [a.public() for a in hub.actions_of(conn)] if c else []
    return {
        "id": conn.id,
        "name": conn.name,
        "type": conn.type,
        "connector": c.name if c else conn.type,
        "icon": c.icon if c else "plug",
        "description": conn.description,
        "settings": conn.config,
        "secrets": secret_state,
        # A reference (${secret:name}) is not a secret itself, so it can be shown.
        "secret_refs": {k: v for k, v in stored.items() if v.startswith(SECRET_REF_PREFIX)},
        "enabled": conn.enabled,
        "enabled_actions": conn.enabled_actions,
        "allow_write": conn.allow_write,
        "workspaces": conn.workspaces,
        "draft_access": conn.draft_access,
        "rate_limit": conn.rate_limit,
        "actions": actions,
        "status": conn.status,
        "status_detail": conn.status_detail,
        "tested_at": conn.tested_at,
        "created_by": conn.created_by,
        "updated_at": conn.updated_at,
        "mcp_url": f"{settings.connectors_public_url}/mcp/{conn.id}",
    }


def _apply(conn: Connection, body: ConnectionIn | ConnectionPatch, settings: Settings) -> list[str]:
    """Copy fields onto the connection. Returns the names of changed settings."""
    changed: list[str] = []
    if body.settings is not None:
        config, secrets = hub.split_settings(conn.type, body.settings)
        conn.config = {**(conn.config or {}), **config}
        hub.store_secrets(conn, settings.encryption_key, {k: v for k, v in secrets.items()})
        changed = sorted(body.settings)
    for f in ("name", "description", "enabled", "allow_write", "workspaces", "rate_limit"):
        v = getattr(body, f)
        if v is not None:
            setattr(conn, f, v)
    if body.draft_access is not None:
        if body.draft_access not in DRAFT_ACCESS:
            raise HTTPException(400, f"Draft access must be one of {', '.join(DRAFT_ACCESS)}.")
        conn.draft_access = body.draft_access
    if body.enabled_actions is not None:
        known = {a.name for a in hub.actions_of(conn)}
        unknown = [a for a in body.enabled_actions if a not in known]
        if unknown and not catalog.CONNECTORS[conn.type].dynamic:
            raise HTTPException(400, f"Unknown actions: {', '.join(unknown)}.")
        conn.enabled_actions = list(dict.fromkeys(body.enabled_actions))
    return changed


def _missing(conn: Connection, settings: Settings) -> list[str]:
    """The required settings and secrets a connection still lacks for its sign-in
    method.
    """
    c = catalog.CONNECTORS[conn.type]
    stored = hub.secrets_of(conn, settings.encryption_key)
    auth = (conn.config or {}).get("auth") or next((s.default for s in c.settings if s.name == "auth"), "")
    out = []
    for s in c.settings:
        if not s.required or (s.when and auth not in s.when[1]):
            continue
        have = stored.get(s.name) if s.secret else ((conn.config or {}).get(s.name) or s.default)
        if not have:
            out.append(s.label)
    return out


async def _hub_post(
    settings: Settings, path: str, body: dict[str, Any] | None, request: Request | None
) -> dict[str, Any]:
    """Call the Connector Hub's internal API with the internal token and the request's
    trace headers, passing on its errors.
    """
    trace = hub.trace_headers(request.headers) if request is not None else {}
    headers = {"X-Posterra-Internal-Token": settings.internal_token, **trace}
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            r = await client.post(f"{settings.connector_hub_url.rstrip('/')}{path}", json=body or {}, headers=headers)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"The Connector Hub didn't answer ({exc.__class__.__name__}).") from exc
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail") or r.text
        except ValueError:
            detail = r.text
        raise HTTPException(r.status_code, str(detail)[:500])
    return r.json()


async def seed(session: AsyncSession, settings: Settings, raw: str) -> int:
    """Create the chart's starter connections, once (only into an empty table)."""
    items = json.loads(raw or "[]")
    if not items or await session.scalar(select(func.count()).select_from(Connection)):
        return 0
    for item in items:
        body = ConnectionCreate(**item)
        c = catalog.get(body.type)
        if c is None:
            continue
        conn = Connection(
            id=body.id or _slug(body.name),
            type=body.type,
            name=body.name,
            created_by="chart",
            config={},
            enabled_actions=[],
            workspaces=[],
            discovered=[],
        )
        if body.enabled_actions is None:
            body.enabled_actions = [a.name for a in c.actions if not a.write]
        _apply(conn, body, settings)
        session.add(conn)
    await audit.record("chart", "connection.seed", "", {"count": len(items)}, session=session)
    await session.commit()
    return len(items)


# ------------------------------------------------------------------ catalog
@router.get("/api/connectors")
async def connectors(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Every connector type Posterra has, with its settings and actions, for the Add
    connection form.
    """
    return [c.public() for c in catalog.CONNECTORS.values()]


# ------------------------------------------------------------- connections
@router.get("/api/connections")
async def list_connections(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> list[dict[str, Any]]:
    """Every connection with its calls in the last 24 hours (admins only)."""
    conns = (await session.scalars(select(Connection).order_by(Connection.name))).all()
    since = datetime.now(UTC).timestamp() - 86400
    counts = dict(
        (
            await session.execute(
                select(ConnectorCall.connection_id, func.count())
                .where(ConnectorCall.at >= datetime.fromtimestamp(since, UTC))
                .group_by(ConnectorCall.connection_id)
            )
        ).all()
    )
    return [{**connection_out(c, settings), "calls_24h": counts.get(c.id, 0)} for c in conns]


@router.get("/api/connections/{conn_id}")
async def get_connection(
    conn_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """One connection."""
    conn = await session.get(Connection, conn_id)
    if conn is None:
        raise HTTPException(404, "That connection doesn't exist.")
    return connection_out(conn, settings)


@router.post("/api/connections", status_code=201)
async def create_connection(
    body: ConnectionCreate,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Create a connection; secrets are encrypted before they are stored. Audited."""
    c = catalog.get(body.type)
    if c is None:
        raise HTTPException(400, f"Posterra has no {body.type} connector.")
    conn_id = body.id or _slug(body.name)
    if not ID_RE.match(conn_id):
        raise HTTPException(400, "Use 3 to 60 lowercase letters, digits and dashes for the id.")
    if await session.get(Connection, conn_id):
        raise HTTPException(409, f"A connection called {conn_id} already exists.")
    conn = Connection(
        id=conn_id,
        type=body.type,
        name=body.name,
        created_by=who.username,
        config={},
        enabled_actions=[],
        workspaces=[],
        discovered=[],
    )
    if body.enabled_actions is None:
        # Reads on, writes off: a safe start an admin can widen.
        body.enabled_actions = [a.name for a in c.actions if not a.write]
    try:
        _apply(conn, body, settings)
    except ConnectorError as exc:
        raise HTTPException(400, str(exc)) from exc
    session.add(conn)
    await audit.record(
        who.username,
        "connection.create",
        conn_id,
        {"type": body.type, "settings": sorted(body.settings)},
        session=session,
    )
    await session.commit()
    return connection_out(conn, settings)


@router.patch("/api/connections/{conn_id}")
async def update_connection(
    conn_id: str,
    body: ConnectionPatch,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Change a connection. Audited with what changed (secret values are never logged)."""
    conn = await session.get(Connection, conn_id)
    if conn is None:
        raise HTTPException(404, "That connection doesn't exist.")
    before = {
        "enabled_actions": list(conn.enabled_actions),
        "allow_write": conn.allow_write,
        "workspaces": list(conn.workspaces),
        "enabled": conn.enabled,
        "draft_access": conn.draft_access,
    }
    changed = _apply(conn, body, settings)
    if changed:
        conn.status, conn.status_detail = "untested", "Settings changed since the last test."
    after = {
        "enabled_actions": conn.enabled_actions,
        "allow_write": conn.allow_write,
        "workspaces": conn.workspaces,
        "enabled": conn.enabled,
        "draft_access": conn.draft_access,
    }
    diff = {k: {"from": before[k], "to": after[k]} for k in before if before[k] != after[k]}
    await audit.record(who.username, "connection.update", conn_id, {"settings": changed, **diff}, session=session)
    await session.commit()
    return connection_out(conn, settings)


@router.delete("/api/connections/{conn_id}")
async def delete_connection(
    conn_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, str]:
    """Delete a connection. Audited."""
    conn = await session.get(Connection, conn_id)
    if conn is None:
        raise HTTPException(404, "That connection doesn't exist.")
    await session.delete(conn)
    await audit.record(who.username, "connection.delete", conn_id, {"type": conn.type}, session=session)
    await session.commit()
    return {"status": "deleted"}


@router.post("/api/connections/{conn_id}/test")
async def test_connection(
    conn_id: str,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Test a connection in the Connector Hub and keep the result on the connection.
    Missing settings are reported without calling the system. Audited.
    """
    conn = await session.get(Connection, conn_id)
    if conn is None:
        raise HTTPException(404, "That connection doesn't exist.")
    missing = _missing(conn, settings)
    if missing:
        ok, message, tools = False, f"Fill in: {', '.join(missing)}.", None
    elif settings.connector_hub_url:
        out = await _hub_post(settings, f"/internal/hub/connections/{conn_id}/test", None, request)
        ok, message, tools = out["ok"], out["message"], out.get("tools")
    else:
        ok, message, tools = await hub.test(conn, settings.encryption_key, settings.connector_secret_dir)
    conn.status, conn.status_detail, conn.tested_at = ("ok" if ok else "failed"), message, datetime.now(UTC)
    if tools is not None:
        old = {t["name"]: t for t in conn.discovered or []}
        # Keep the admin's read/write call on tools seen before.
        conn.discovered = [{**t, "write": old[t["name"]]["write"]} if t["name"] in old else t for t in tools]
        if not old:
            conn.enabled_actions = [t["name"] for t in tools if not t["write"]]
    await audit.record(
        who.username,
        "connection.test",
        conn_id,
        {"result": message[:300]},
        outcome="ok" if ok else "failed",
        session=session,
    )
    await session.commit()
    return {"ok": ok, "message": message, "connection": connection_out(conn, settings)}


class ToolKindIn(BaseModel):
    """Whether an MCP server's tool writes (and so needs allow_write) or only reads."""

    write: bool


@router.put("/api/connections/{conn_id}/tools/{tool}")
async def set_tool_kind(
    conn_id: str,
    tool: str,
    body: ToolKindIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """For MCP servers: mark a discovered tool as a read or a write."""
    conn = await session.get(Connection, conn_id)
    if conn is None or not catalog.CONNECTORS[conn.type].dynamic:
        raise HTTPException(404, "That MCP connection doesn't exist.")
    tools = [dict(t) for t in conn.discovered or []]
    hit = next((t for t in tools if t["name"] == tool), None)
    if hit is None:
        raise HTTPException(404, "That tool wasn't found. Test the connection to refresh its tools.")
    hit["write"] = body.write
    conn.discovered = tools
    await audit.record(who.username, "connection.tool", conn_id, {"tool": tool, "write": body.write}, session=session)
    await session.commit()
    return connection_out(conn, settings)


@router.post("/api/connections/{conn_id}/try")
async def try_action(
    conn_id: str,
    body: TryIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Run an approved action as an admin, to check it before builders use it."""
    conn = await session.get(Connection, conn_id)
    if conn is None:
        raise HTTPException(404, "That connection doesn't exist.")
    if settings.connector_hub_url:
        caller = {"via": "console", "name": who.username, "admin": True}
        return await _hub_post(
            settings,
            f"/internal/hub/connections/{conn_id}/invoke",
            {"action": body.action, "args": body.args, "caller": caller},
            request,
        )
    caller_obj = hub.Caller(via="console", name=who.username, admin=True, trace=hub.trace_headers(request.headers))
    try:
        result = await hub.invoke(
            session, conn, body.action, body.args, caller_obj, settings.encryption_key, settings.connector_secret_dir
        )
    except ConnectorError as exc:
        raise HTTPException(exc.status if exc.status in (400, 403, 404, 429, 503) else 502, str(exc)) from exc
    return {"result": result}


@router.get("/api/connector-calls")
async def calls(
    connection: str | None = None,
    outcome: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> list[dict[str, Any]]:
    """Recent connector calls, newest first, optionally for one connection or one
    outcome.
    """
    q = select(ConnectorCall).order_by(ConnectorCall.id.desc()).limit(limit)
    if connection:
        q = q.where(ConnectorCall.connection_id == connection)
    if outcome:
        q = q.where(ConnectorCall.outcome == outcome)
    return [
        {
            "id": c.id,
            "at": c.at,
            "connection": c.connection_id,
            "action": c.action,
            "write": c.write,
            "via": c.via,
            "caller": c.caller,
            "agent": c.agent,
            "workspace": c.workspace,
            "outcome": c.outcome,
            "status_code": c.status_code,
            "duration_ms": c.duration_ms,
            "error": c.error,
            "trace_id": c.trace_id,
        }
        for c in (await session.scalars(q)).all()
    ]


# ------------------------------------------------------- Entra ID sign-in
class EntraGroupMap(BaseModel):
    """An Entra ID group whose members join a Posterra group when they sign in."""

    entra_group_id: str = Field(min_length=1, max_length=100)
    posterra_group: str = Field(min_length=1, max_length=100)


class EntraIn(BaseModel):
    """Sign-in with Microsoft Entra ID: the app registration (or a Microsoft Entra ID
    connection to copy it from), the button's name and group mappings.
    """

    enabled: bool = True
    tenant_id: str = Field(default="", max_length=100)
    client_id: str = Field(default="", max_length=100)
    client_secret: str = Field(default="", max_length=500)
    # Reuse the app registration of a Microsoft Entra ID connection
    from_connection: str = Field(default="", max_length=60)
    display_name: str = Field(default="Microsoft Entra ID", max_length=100)
    group_mappings: list[EntraGroupMap] = Field(default_factory=list)


@router.get("/api/identity/entra")
async def get_entra(
    settings: Settings = Depends(get_settings), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """How sign-in with Entra ID is set up in Keycloak, with the redirect URI to
    register in Entra.
    """
    try:
        status = await adapters().identity.entra_status(settings.connectors_entra_alias)
    except IdentityError as exc:
        raise HTTPException(502, str(exc)) from exc
    return _with_redirect(status, settings)


def _with_redirect(status: dict[str, Any], settings: Settings) -> dict[str, Any]:
    """The status with the redirect URI the app registration needs."""
    realm = adapters().identity.realm
    path = f"/realms/{realm}/broker/{settings.connectors_entra_alias}/endpoint"
    return {**status, "redirect_uri": settings.auth_public_url.rstrip("/") + path}


@router.put("/api/identity/entra")
async def put_entra(
    body: EntraIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Set up or change sign-in with Entra ID in Keycloak, with its group mappings.
    Audited, failures too.
    """
    tenant, client_id, secret = body.tenant_id.strip(), body.client_id.strip(), body.client_secret.strip()
    if body.from_connection:
        conn = await session.get(Connection, body.from_connection)
        if conn is None or conn.type != "microsoft-graph":
            raise HTTPException(400, "Pick a Microsoft Entra ID connection to copy from.")
        stored = hub.secrets_of(conn, settings.encryption_key)
        tenant = tenant or str(conn.config.get("tenant_id") or "")
        client_id = client_id or str(conn.config.get("client_id") or "")
        secret = secret or hub.resolve_secret(stored.get("client_secret", ""), settings.connector_secret_dir)
    if body.enabled and not (tenant and client_id):
        raise HTTPException(400, "Give the tenant ID and application (client) ID.")
    allowed_groups = {
        "posterra-viewers",
        "posterra-builders",
        "posterra-workspace-owners",
        "posterra-reviewers",
        "posterra-platform-admins",
    }
    for m in body.group_mappings:
        if m.posterra_group not in allowed_groups and not m.posterra_group.startswith("workspaces/"):
            raise HTTPException(400, f"{m.posterra_group} is not a Posterra group.")
    try:
        result = await adapters().identity.configure_entra(
            alias=settings.connectors_entra_alias,
            enabled=body.enabled,
            tenant_id=tenant,
            client_id=client_id,
            client_secret=secret,
            display_name=body.display_name,
            group_mappings=[(m.entra_group_id.strip(), m.posterra_group) for m in body.group_mappings],
        )
    except IdentityError as exc:
        await audit.record(who.username, "identity.entra", tenant, {"error": str(exc)[:300]}, outcome="failed")
        raise HTTPException(502, str(exc)) from exc
    await audit.record(
        who.username,
        "identity.entra",
        tenant,
        {
            "enabled": body.enabled,
            "client_id": client_id,
            "groups": len(body.group_mappings),
            "from_connection": body.from_connection,
        },
        session=session,
    )
    await session.commit()
    return _with_redirect(result, settings)
