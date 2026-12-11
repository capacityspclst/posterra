"""Coding agents and IDE clients (docs/ide-api.md).

Clients sign in with the developer's Posterra coding-tools key and nothing
else, whatever model provider is behind the gateway:

- GET  /api/ide/config         what the client needs: gateway and MCP addresses,
                               the key's aliases and what each can do, role
                               defaults, organisation rules, budget, action checks
- POST /api/ide/actions/check  may the agent run this command, write this file,
                               call this MCP tool? Checked against the policies
                               at the "ide" point and kept for replay

Both are also served on the gateway's address, so a client needs only the
gateway URL and the key. Platform admins set the rules, role defaults and
alias capabilities, and run agent checks, with the endpoints below them.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit, ide
from ..adapters.litellm import GatewayError
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..db import Alias, ApiKey, IdeAction, IdeClient, Policy, get_session, now
from ..deps import adapters
from ..policy import detect, service
from ..policy.engine import PolicyError
from .keys import _alias as key_alias

router = APIRouter(prefix="/api/ide", tags=["ide"])
SECRET_TYPES = {kind for kind, _ in detect.SECRETS}
_pruned = {"at": 0.0}


class Caller:
    def __init__(self, key: ApiKey, client: ide.Client):
        self.key, self.client = key, client


async def key_caller(
    request: Request,
    session: AsyncSession = Depends(get_session),
    x_posterra_client: str = Header(default=""),
) -> Caller:
    auth = request.headers.get("Authorization") or ""
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not bearer:
        raise HTTPException(401, "Send your Posterra coding-tools key as a Bearer token.")
    k = await ide.coding_key(session, bearer)
    problem = ide.key_problem(k)
    if problem or k is None:
        raise HTTPException(*(problem or (401, "")))
    return Caller(k, ide.parse_client(x_posterra_client))


# ------------------------------------------------------------------ config
@router.get("/config")
async def config(
    caller: Caller = Depends(key_caller),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    k = caller.key
    names = [str(m) for m in k.models or []]
    aliases = {a.name: a for a in (await session.scalars(select(Alias).where(Alias.name.in_(names)))).all()}
    caps = await ide.capabilities(session, list(aliases))
    models = []
    for name in names:
        a = aliases.get(name)
        if a is None:
            continue
        where, _ = await service.model_location(session, name)
        _, check = ide.alias_extras(a)
        models.append(
            {
                "alias": name,
                "type": a.type,
                "description": a.description,
                # local (on the organisation's own servers), cloud, or "" if unknown
                "location": where,
                **caps.get(name, dict.fromkeys(ide.CAPABILITIES)),
                "agent_check": None if not check else {"ok": check.get("ok"), "at": check.get("at")},
            }
        )
    chat = [m["alias"] for m in models if m["type"] == "chat"]
    saved = await ide.get_settings_row(session)
    try:
        checks = service.applies(await service.sync(session), "ide")
    except PolicyError:
        checks = True  # can't tell: let the client check, and follow the fail mode
    info: dict[str, Any] = {}
    try:
        info = await adapters().gateway.key_info(k.key_token) or {}
    except GatewayError:
        pass
    await ide.check_in(session, k, caller.client)
    await session.commit()
    gateway = settings.gateway_public_url.rstrip("/")
    return {
        "version": 1,
        "user": k.owner,
        "gateway": {
            "url": gateway,
            "openai_base_url": f"{gateway}/v1",
            "mcp_url": f"{settings.connectors_public_url.rstrip('/')}/mcp",
        },
        "models": models,
        "defaults": ide.role_defaults(chat, saved["defaults"]),
        "rules": saved["rules"],
        "actions": {
            "check": checks,
            "url": f"{gateway}/api/ide/actions/check",
            "fail": saved["fail"],
        },
        "budget": {
            "limit_usd": k.budget_usd or None,
            "period": k.budget_duration or "",
            "spent_usd": info.get("spend"),
            "resets_at": info.get("budget_reset_at"),
        },
        "key": {"hint": k.key_hint, "expires_at": k.expires_at},
        "refresh_seconds": max(15, settings.ide_refresh_seconds),
    }


# ------------------------------------------------------------------ actions
class ActionIn(BaseModel):
    kind: Literal["command", "read", "write", "mcp", "fetch", "browser"]
    command: str = Field(default="", max_length=20_000)
    path: str = Field(default="", max_length=4_000)
    outside_workspace: bool = False
    # MCP: server/tool, and the arguments as JSON text (checked, never stored)
    tool: str = Field(default="", max_length=300)
    arguments: str = Field(default="", max_length=50_000)
    url: str = Field(default="", max_length=4_000)
    # The folder or repository the developer has open
    workspace: str = Field(default="", max_length=200)


def _text(body: ActionIn) -> str:
    if body.kind == "command":
        return body.command
    if body.kind == "mcp":
        return f"{body.tool}\n{body.arguments}".strip()
    if body.kind in ("fetch", "browser"):
        return body.url
    return body.path


def _stored(body: ActionIn) -> str:
    what = {"command": body.command, "mcp": body.tool, "fetch": body.url, "browser": body.url}.get(body.kind, body.path)
    return detect.redact(what, SECRET_TYPES)[0][:4000]


async def _prune(session: AsyncSession, settings: Settings) -> None:
    if time.monotonic() - _pruned["at"] < 3600:
        return
    _pruned["at"] = time.monotonic()
    cutoff = now() - timedelta(days=max(1, settings.ide_action_days))
    await session.execute(delete(IdeAction).where(IdeAction.at < cutoff))


@router.post("/actions/check")
async def check_action(
    body: ActionIn,
    caller: Caller = Depends(key_caller),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """allow or deny, with the reasons. Monitor-mode policies only log. If this
    fails the client does what the config's actions.fail says (open or closed)."""
    k = caller.key
    inp = service.build_input(
        point="ide",
        text=_text(body),
        user=k.owner,
        workspace=body.workspace,
        key=key_alias(k),
        outside_workspace=body.outside_workspace,
        kind=body.kind,
        command=body.command,
        path=body.path,
        tool=body.tool,
        url=body.url,
        client=caller.client.name,
    )
    try:
        d = await service.decide(session, inp)
    except PolicyError as exc:
        raise HTTPException(503, f"Posterra couldn't check this action: {exc}") from exc
    action = IdeAction(
        user=k.owner,
        key_lineage=ide.lineage(k),
        client=caller.client.name,
        workspace=body.workspace,
        kind=body.kind,
        target=_stored(body),
        path=detect.redact(body.path, SECRET_TYPES)[0][:4000],
        tool=body.tool,
        outside_workspace=body.outside_workspace,
        decision="deny" if d.action == "deny" else "allow",
        reasons=d.reasons[:20],
        monitored=sorted({h["policy"] for h in d.hits if h["mode"] == "monitor" and h["deny"]}),
    )
    session.add(action)
    await ide.check_in(session, k, caller.client, checks=1, denied=int(action.decision == "deny"))
    await _prune(session, settings)
    await session.commit()
    await service.log_decision(session, inp, d)
    return {"decision": action.decision, "reasons": action.reasons, "id": action.id}


# ------------------------------------------------------------------ admin
class DefaultsIn(BaseModel):
    plan: str = Field(default="", max_length=100)
    act: str = Field(default="", max_length=100)
    fast: str = Field(default="", max_length=100)


class SettingsIn(BaseModel):
    rules: str = Field(default="", max_length=20_000)
    defaults: DefaultsIn = Field(default_factory=DefaultsIn)
    fail: Literal["open", "closed"] = "open"


class CapabilitiesIn(BaseModel):
    """An admin's word on what an alias can do. Leave a field out (or null)
    to go back to what Posterra works out."""

    context_window: int | None = Field(default=None, ge=1, le=100_000_000)
    max_output_tokens: int | None = Field(default=None, ge=1, le=100_000_000)
    tool_calling: bool | None = None
    vision: bool | None = None
    reasoning: bool | None = None
    input_cost_per_mtok: float | None = Field(default=None, ge=0, le=100_000)
    output_cost_per_mtok: float | None = Field(default=None, ge=0, le=100_000)


async def _alias(session: AsyncSession, name: str) -> Alias:
    a = await session.get(Alias, name)
    if a is None:
        raise HTTPException(404, "No such alias.")
    return a


async def _admin_view(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    aliases = (await session.scalars(select(Alias).where(Alias.type == "chat").order_by(Alias.name))).all()
    caps = await ide.capabilities(session, [a.name for a in aliases])
    clients = (await session.scalars(select(IdeClient).order_by(IdeClient.last_seen.desc()).limit(200))).all()
    live = (
        await session.scalars(
            select(Policy).where(Policy.mode.in_(service.LIVE), Policy.rego != "").order_by(Policy.name)
        )
    ).all()
    gateway = settings.gateway_public_url.rstrip("/")
    return {
        "settings": await ide.get_settings_row(session),
        # What each role gets when the admin leaves it on automatic.
        "automatic": ide.role_defaults([a.name for a in aliases], {}),
        "gateway_url": gateway,
        "config_url": f"{gateway}/api/ide/config",
        "policies": [{"id": p.id, "name": p.name, "mode": p.mode} for p in live if "ide" in (p.points or [])],
        "aliases": [
            {
                "alias": a.name,
                "description": a.description,
                "capabilities": caps.get(a.name, {}),
                "set": ide.alias_extras(a)[0],
                "agent_check": ide.alias_extras(a)[1],
            }
            for a in aliases
        ],
        "clients": [
            {
                # The developer's entry in the agent inventory (kill switch).
                "agent": f"ide:{c.key_lineage}",
                "user": c.user,
                "client": c.client,
                "version": c.version,
                "first_seen": c.first_seen,
                "last_seen": c.last_seen,
                "checks": c.checks,
                "denied": c.denied,
            }
            for c in clients
        ],
    }


@router.get("/settings")
async def get_ide_settings(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    return await _admin_view(session, settings)


@router.put("/settings")
async def put_ide_settings(
    body: SettingsIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    chat = {a.name for a in (await session.scalars(select(Alias).where(Alias.type == "chat"))).all()}
    defaults = body.defaults.model_dump()
    unknown = [v for v in defaults.values() if v and v not in chat]
    if unknown:
        raise HTTPException(400, f"Not a chat alias: {', '.join(unknown)}")
    before = await ide.get_settings_row(session)
    value = {"rules": body.rules.strip(), "defaults": defaults, "fail": body.fail}
    await ide.save_settings(session, value)
    await session.commit()
    await audit.record(
        who.username,
        "ide.settings",
        "ide",
        {
            "defaults": defaults,
            "fail": body.fail,
            "rules_changed": before["rules"] != value["rules"],
            "rules_chars": len(value["rules"]),
        },
    )
    return await _admin_view(session, settings)


@router.put("/aliases/{name}/capabilities")
async def put_capabilities(
    name: str,
    body: CapabilitiesIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    a = await _alias(session, name)
    chosen = {k: v for k, v in body.model_dump().items() if v is not None}
    caps = dict(a.capabilities or {})
    before = caps.get("set") or {}
    caps["set"] = chosen
    a.capabilities = caps
    await session.commit()
    await audit.record(who.username, "ide.capabilities", name, {"before": before, "after": chosen})
    return {"alias": name, "set": chosen, "capabilities": (await ide.capabilities(session, [name]))[name]}


@router.post("/aliases/{name}/agent-check")
async def run_agent_check(
    name: str,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Two turns through the gateway with a tool, as a coding agent would make them."""
    a = await _alias(session, name)
    if a.type != "chat":
        raise HTTPException(400, "Only chat aliases can drive a coding agent.")
    result = await ide.agent_check(name)
    caps = dict(a.capabilities or {})
    caps["agent_check"] = result
    a.capabilities = caps
    await session.commit()
    await audit.record(
        who.username,
        "ide.agent_check",
        name,
        {"ok": result["ok"], "ms": result["latency_ms"]},
        "ok" if result["ok"] else "failed",
    )
    return {"alias": name, **result}
