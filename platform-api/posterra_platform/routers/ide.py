"""Coding agents and IDE clients (docs/ide-api.md).

Clients sign in with the developer's Posterra coding-tools key and nothing
else, whatever model provider is behind the gateway:

- GET  /api/ide/config         what the client needs: gateway and MCP addresses,
                               the key's aliases and what each can do, role
                               defaults, organisation rules, budget, action checks
- POST /api/ide/actions/check  may the agent run this command, write this file,
                               call this MCP tool? Checked against the guidance
                               level the organisation set for the developer and
                               the policies at the "ide" point, and kept for replay
- GET  /api/ide/skills/{name}  the files of an organisation skill the key's
                               groups may use (routers/skills.py)
- POST /api/ide/sign-in        Open in VS Code: swap the one-time code from the
                               console's link for the approved key, once
                               (routers/dev_tools.py). The code is the only
                               credential; there is no key yet.

These are also served on the gateway's address, so a client needs only the
gateway URL and the key. Platform admins set the rules, role defaults and
alias capabilities, and run agent checks, with the endpoints below them.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit, ide, skills
from ..adapters.litellm import GatewayError
from ..auth import Principal, require_admin
from ..coding_keys import aware
from ..config import Settings, get_settings
from ..db import Alias, ApiKey, IdeAction, IdeClient, KeyRequest, Policy, get_session, now
from ..db import Skill as SkillRow
from ..deps import adapters
from ..policy import detect, service
from ..policy.engine import PolicyError
from .dev_tools import check_collectable, collect, signin_hash
from .keys import _alias as key_alias
from .skills import live_skill, live_skills

router = APIRouter(prefix="/api/ide", tags=["ide"])
SECRET_TYPES = {kind for kind, _ in detect.SECRETS}
_pruned = {"at": 0.0}


class Caller:
    """A coding agent calling the API: its coding-tools key and the client it says it
    is.
    """

    def __init__(self, key: ApiKey, client: ide.Client):
        self.key, self.client = key, client


async def key_caller(
    request: Request,
    session: AsyncSession = Depends(get_session),
    x_posterra_client: str = Header(default=""),
) -> Caller:
    """The caller from a coding-tools key sent as a Bearer token. 401 with a reason the
    developer can act on when it is missing, unknown, expired or revoked.
    """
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
    """Everything a coding agent needs from Posterra: the gateway address, the models
    on the key with what each can do, the alias for each role (plan, act, fast), the
    organisation's rules, how action checks work, the key's budget, the guidance
    level, skills and skill sources, and how often to ask again.
    """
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
    level = ide.level_for(saved["levels"], k.groups or [])
    try:
        # A level is enforced at the check, so a client with one always checks.
        checks = level is not None or service.applies(await service.sync(session), "ide")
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
    library = [
        {
            "name": v.skill,
            "version": v.version,
            "sha256": v.sha256,
            "title": v.title,
            "description": v.description,
            "url": f"{gateway}/api/ide/skills/{v.skill}",
        }
        for v in await live_skills(session, k.groups or [])
    ]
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
        # The most the agent may do without asking (guided, standard, expert),
        # or null when the developer chooses. Enforced at actions/check.
        "level": level,
        # The organisation's skills for this key's groups; files from each url.
        "skills": library,
        # Where else the client may take skills from.
        "skill_sources": saved["skill_sources"],
    }


@router.get("/skills/{name}")
async def skill_files(
    name: str,
    caller: Caller = Depends(key_caller),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """The live version's files, if the key's groups may use the skill."""
    v = await live_skill(session, name, caller.key.groups or [])
    if v is None:
        raise HTTPException(
            404, "No such skill for you. Your organisation may have retired it or limited it to groups."
        )
    return {
        "name": v.skill,
        "version": v.version,
        "sha256": v.sha256,
        "files": [{"path": p, "content_b64": b} for p, b in sorted((v.files or {}).items())],
    }


# ------------------------------------------------------------------ sign-in
SIGNIN_GONE = "This sign-in link has expired or was already used. In Posterra, click Open in VS Code again."


class SignInIn(BaseModel):
    """The one-time code from an Open in VS Code link."""

    code: str = Field(min_length=20, max_length=100)


@router.post("/sign-in")
async def sign_in(
    body: SignInIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    x_posterra_client: str = Header(default=""),
) -> dict[str, Any]:
    """Posterra Code swaps the code from an Open in VS Code link for the developer's
    approved key. This collects the key: it works once, and Posterra forgets the
    key afterwards. The code is 256 random bits, kept only as a hash, and stops
    working after a few minutes, when a newer link is made, or when it's used.
    """
    r = (await session.scalars(select(KeyRequest).where(KeyRequest.signin_hash == signin_hash(body.code)))).first()
    if r is None or r.signin_expires is None or aware(r.signin_expires) <= now():
        raise HTTPException(410, SIGNIN_GONE)
    try:
        check_collectable(r)
    except HTTPException:
        raise HTTPException(410, SIGNIN_GONE) from None
    # Claim the code atomically, so two calls with it can't both collect the key.
    claimed = await session.execute(
        update(KeyRequest)
        .where(KeyRequest.id == r.id, KeyRequest.signin_hash == r.signin_hash)
        .values(signin_hash="")
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        raise HTTPException(410, SIGNIN_GONE)
    client = ide.parse_client(x_posterra_client)
    out = await collect(session, settings, r, r.requester, via="vscode", client=client.name)
    return {"key": out["key"], "gateway_url": out["gateway_url"], "user": r.requester}


# ------------------------------------------------------------------ actions
class ActionIn(BaseModel):
    """An action a coding agent wants to take: run a command, read or write a file,
    call an MCP tool, fetch a URL or use a browser, where, and whether it would go
    ahead without asking.
    """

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
    # Would the agent go ahead without asking the developer first? Leave it
    # out and the organisation's guidance level counts it as not asking.
    auto: bool | None = None


def _text(body: ActionIn) -> str:
    """What a policy checks for an action: the command, the tool and its arguments, the
    URL or the path.
    """
    if body.kind == "command":
        return body.command
    if body.kind == "mcp":
        return f"{body.tool}\n{body.arguments}".strip()
    if body.kind in ("fetch", "browser"):
        return body.url
    return body.path


def _stored(body: ActionIn) -> str:
    """What is kept of an action in the record, with secrets redacted and at most 4,000
    characters. MCP arguments are never kept.
    """
    what = {"command": body.command, "mcp": body.tool, "fetch": body.url, "browser": body.url}.get(body.kind, body.path)
    return detect.redact(what, SECRET_TYPES)[0][:4000]


async def _prune(session: AsyncSession, settings: Settings) -> None:
    """At most once an hour, delete action records older than ide_action_days."""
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
    level = await ide.key_level(session, k)
    held = ide.level_denies(level, body.kind, body.command, body.auto)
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
        level=level or "",
        auto=body.auto,
    )
    try:
        d = await service.decide(session, inp)
    except PolicyError as exc:
        if not held:
            raise HTTPException(503, f"Posterra couldn't check this action: {exc}") from exc
        d = service.Decision()
    reasons = ([held] if held else []) + d.reasons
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
        auto=body.auto,
        level=level or "",
        decision="deny" if held or d.action == "deny" else "allow",
        reasons=reasons[:20],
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
    """The alias for each role, empty for the conventional one."""

    plan: str = Field(default="", max_length=100)
    act: str = Field(default="", max_length=100)
    fast: str = Field(default="", max_length=100)


Level = Literal["guided", "standard", "expert"]


class LevelsIn(BaseModel):
    """The most a developer's agent may do alone: by group, else the default.
    "" as the default leaves it to each developer."""

    default: Literal["", "guided", "standard", "expert"] = ""
    groups: dict[str, Level] = Field(default_factory=dict, max_length=200)


class SkillSourcesIn(BaseModel):
    """Where Posterra Code may take skills from besides the organisation's library."""

    built_in: bool = True
    repository: bool = True
    user: bool = True


class SettingsIn(BaseModel):
    """Coding agents settings: rules for every agent, the alias for each role, what
    happens when Posterra can't answer an action check, guidance levels and skill
    sources.
    """

    rules: str = Field(default="", max_length=20_000)
    defaults: DefaultsIn = Field(default_factory=DefaultsIn)
    fail: Literal["open", "closed"] = "open"
    # Left out, the saved values stay (clients of the console before levels).
    levels: LevelsIn | None = None
    skill_sources: SkillSourcesIn | None = None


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
    """An alias by name, or a 404."""
    a = await session.get(Alias, name)
    if a is None:
        raise HTTPException(404, "No such alias.")
    return a


async def _admin_view(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    """The Coding agents page: chat aliases with their capabilities and agent checks,
    the settings, the coding agents seen recently, and action checks in the record.
    """
    aliases = (await session.scalars(select(Alias).where(Alias.type == "chat").order_by(Alias.name))).all()
    caps = await ide.capabilities(session, [a.name for a in aliases])
    clients = (await session.scalars(select(IdeClient).order_by(IdeClient.last_seen.desc()).limit(200))).all()
    live = (
        await session.scalars(
            select(Policy).where(Policy.mode.in_(service.LIVE), Policy.rego != "").order_by(Policy.name)
        )
    ).all()
    gateway = settings.gateway_public_url.rstrip("/")
    # Groups seen on live coding-tools keys, to choose from when setting levels.
    keys = (await session.scalars(select(ApiKey).where(ApiKey.owner_type == "user", ApiKey.status == "active"))).all()
    seen = sorted({str(g).lstrip("/") for k in keys if k.name == ide.KEY_NAME for g in (k.groups or [])})
    return {
        "settings": await ide.get_settings_row(session),
        "known_groups": seen[:500],
        "skills_live": len(
            (
                await session.scalars(
                    select(SkillRow.name).where(SkillRow.retired.is_(False), SkillRow.live_version > 0)
                )
            ).all()
        ),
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
    """The Coding agents page for a platform admin."""
    return await _admin_view(session, settings)


@router.put("/settings")
async def put_ide_settings(
    body: SettingsIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Save the coding agents settings. Role defaults must be chat aliases. Audited."""
    chat = {a.name for a in (await session.scalars(select(Alias).where(Alias.type == "chat"))).all()}
    defaults = body.defaults.model_dump()
    unknown = [v for v in defaults.values() if v and v not in chat]
    if unknown:
        raise HTTPException(400, f"Not a chat alias: {', '.join(unknown)}")
    before = await ide.get_settings_row(session)
    levels = before["levels"]
    if body.levels is not None:
        groups = {g.strip().lstrip("/"): lv for g, lv in body.levels.groups.items() if g.strip()}
        try:
            skills.clean_groups(list(groups))
        except skills.SkillError as exc:
            raise HTTPException(400, str(exc)) from exc
        levels = {"default": body.levels.default, "groups": dict(sorted(groups.items()))}
    sources = body.skill_sources.model_dump() if body.skill_sources else before["skill_sources"]
    value = {
        "rules": body.rules.strip(),
        "defaults": defaults,
        "fail": body.fail,
        "levels": levels,
        "skill_sources": sources,
    }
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
            "levels": levels,
            "skill_sources": sources,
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
    """Set what an alias can do (tools, vision, context window and the like) where the
    gateway can't tell. Audited.
    """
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
