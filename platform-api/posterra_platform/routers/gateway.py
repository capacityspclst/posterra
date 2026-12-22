"""Gateway: model aliases, fallback chains and recent calls."""

from __future__ import annotations

import re
import time
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..adapters.litellm import GatewayError
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..db import Agent, Alias, Model, get_session
from ..deps import adapters
from ..gateway import reconcile

router = APIRouter(prefix="/api/gateway", tags=["gateway"])

ALIAS_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class AliasIn(BaseModel):
    """An alias: chat or embedding, the models it spreads calls across, and the aliases
    it falls back to in order.
    """

    type: str = Field(default="chat", pattern="^(chat|embedding)$")
    description: str = ""
    model_ids: list[str] = Field(default_factory=list)
    fallbacks: list[str] = Field(default_factory=list)


class LocalFallbackIn(BaseModel):
    """The local model a cloud alias should fall back to."""

    model_id: str


def _alias_out(a: Alias, models: dict[str, Model], live: dict[str, int]) -> dict[str, Any]:
    """An alias as the console shows it: its models with their servers, its fallbacks,
    and how many deployments the gateway has live for it.
    """
    targets = []
    for mid in a.model_ids or []:
        m = models.get(mid)
        targets.append(
            {
                "id": mid,
                "name": m.served_name if m else "(removed model)",
                "server": m.server.name if m else "",
                "status": m.status if m else "missing",
            }
        )
    return {
        "name": a.name,
        "type": a.type,
        "description": a.description,
        "models": targets,
        "fallbacks": a.fallbacks or [],
        "live_deployments": live.get(a.name, 0),
        "updated_at": a.updated_at,
    }


async def _models(session: AsyncSession) -> dict[str, Model]:
    """Every model by id, with its server loaded."""
    from sqlalchemy.orm import selectinload

    return {m.id: m for m in (await session.scalars(select(Model).options(selectinload(Model.server)))).all()}


@router.get("")
async def overview(
    session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Every alias with its models and fallbacks, and whether the gateway could be
    reached (admins only).
    """
    aliases = (await session.scalars(select(Alias).order_by(Alias.name))).all()
    models = await _models(session)
    live: dict[str, int] = {}
    gateway_ok, gateway_error = True, ""
    try:
        for d in await adapters().gateway.managed_deployments():
            live[d["model_name"]] = live.get(d["model_name"], 0) + 1
    except GatewayError as exc:
        gateway_ok, gateway_error = False, str(exc)
    return {
        "gateway": {"reachable": gateway_ok, "error": gateway_error},
        "aliases": [_alias_out(a, models, live) for a in aliases],
    }


@router.put("/aliases/{name}")
async def upsert_alias(
    name: str,
    body: AliasIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Create or change an alias and push it to the gateway. The models must exist and
    be of the alias's type, and an alias can't fall back to itself. A 502 means the
    change was saved but the gateway hasn't taken it yet. Audited.
    """
    if not ALIAS_RE.match(name):
        raise HTTPException(400, "Alias names use lowercase letters, numbers and dashes, like agent-default.")
    models = await _models(session)
    unknown = [m for m in body.model_ids if m not in models]
    if unknown:
        raise HTTPException(400, f"Unknown model: {', '.join(unknown)}")
    wrong_type = [models[m].served_name for m in body.model_ids if models[m].type != body.type]
    if wrong_type:
        raise HTTPException(400, f"These models are not {body.type} models: {', '.join(wrong_type)}")
    if name in body.fallbacks:
        raise HTTPException(400, "An alias cannot fall back to itself.")
    alias = await session.get(Alias, name)
    before = None if alias is None else {"model_ids": alias.model_ids, "fallbacks": alias.fallbacks}
    if alias is None:
        alias = Alias(name=name)
        session.add(alias)
    alias.type, alias.description = body.type, body.description
    alias.model_ids, alias.fallbacks = list(body.model_ids), list(body.fallbacks)
    await session.commit()
    try:
        result = await reconcile(session, adapters().gateway)
    except GatewayError as exc:
        await audit.record(
            who.username,
            "gateway.alias.update",
            name,
            {"before": before, "after": body.model_dump(), "error": str(exc)},
            "failed",
        )
        raise HTTPException(502, f"Saved, but the gateway did not take the change yet: {exc}") from exc
    await audit.record(
        who.username, "gateway.alias.update", name, {"before": before, "after": body.model_dump(), "applied": result}
    )
    live = {name: sum(1 for _ in alias.model_ids)}
    return _alias_out(alias, models, live)


@router.post("/aliases/{name}/local-fallback")
async def add_local_fallback(
    name: str,
    body: LocalFallbackIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Make a cloud chat alias fall back to a ready local chat model first. Reuses an
    alias that already serves just that model, or creates one named after this alias
    with -local. Audited.
    """
    primary = await session.scalar(select(Alias).where(Alias.name == name).with_for_update())
    if primary is None:
        raise HTTPException(404, "No such cloud alias.")
    models = await _models(session)
    if (
        primary.type != "chat"
        or not primary.model_ids
        or any(mid not in models or models[mid].server.kind != "cloud" for mid in primary.model_ids)
    ):
        raise HTTPException(400, "Choose a chat alias backed by cloud models.")
    local = models.get(body.model_id)
    if local is None or local.server.kind == "cloud" or local.type != "chat" or local.status != "ready":
        raise HTTPException(400, "Choose a ready local chat model.")

    aliases = {a.name: a for a in (await session.scalars(select(Alias).order_by(Alias.name))).all()}
    before = list(primary.fallbacks or [])
    fallback = next(
        (
            alias_name
            for alias_name in dict.fromkeys([*before, *aliases])
            if (alias := aliases.get(alias_name)) is not None
            and alias.type == "chat"
            and alias.model_ids == [local.id]
            and not alias.fallbacks
        ),
        "",
    )
    if not fallback:
        base = f"{name[:54].rstrip('-')}-local"
        fallback, suffix = base, 2
        while fallback in aliases:
            fallback = f"{base}-{suffix}"
            suffix += 1
        session.add(Alias(name=fallback, type="chat", model_ids=[local.id], fallbacks=[]))
    primary.fallbacks = [fallback, *(alias for alias in before if alias != fallback)]
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(409, "The fallback configuration changed. Try again.") from exc

    detail = {"before": before, "after": primary.fallbacks, "model_id": local.id}
    try:
        result = await reconcile(session, adapters().gateway)
    except GatewayError as exc:
        await audit.record(who.username, "gateway.local_fallback.update", name, {**detail, "error": str(exc)}, "failed")
        raise HTTPException(502, f"Saved, but the gateway did not take the change yet: {exc}") from exc
    await audit.record(who.username, "gateway.local_fallback.update", name, {**detail, "applied": result})
    return {"fallback": fallback}


@router.delete("/aliases/{name}")
async def delete_alias(
    name: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete an alias, unless another alias falls back to it. Audited."""
    alias = await session.get(Alias, name)
    if alias is None:
        raise HTTPException(404, "No such alias.")
    users = [
        a.name for a in (await session.scalars(select(Alias))).all() if name in (a.fallbacks or []) and a.name != name
    ]
    if users:
        raise HTTPException(409, f"Other aliases fall back to {name}: {', '.join(users)}. Change them first.")
    await session.delete(alias)
    await session.commit()
    result = await reconcile(session, adapters().gateway)
    await audit.record(who.username, "gateway.alias.delete", name, {"applied": result})
    return {"deleted": name}


@router.post("/reconcile")
async def apply_now(
    session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Push every alias to the gateway now, rather than waiting for the next sync.
    Audited.
    """
    try:
        result = await reconcile(session, adapters().gateway)
    except GatewayError as exc:
        raise HTTPException(502, str(exc)) from exc
    await audit.record(who.username, "gateway.reconcile", "", {"applied": result})
    return result


# How long the console's model test waits for an answer. Local models loading
# into memory can take minutes; the test says so rather than failing the page.
TEST_TIMEOUT_S = 180


@router.post("/aliases/{name}/test")
async def test_alias(
    name: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Send one short request through the gateway, as an agent would.

    Returns whether it answered, how long it took, the answer and the model that
    served it. A model that doesn't answer in time, or a gateway that can't be
    reached, is a failed test with a plain reason, not a server error. Audited.
    """
    alias = await session.get(Alias, name)
    if alias is None:
        raise HTTPException(404, "No such alias.")
    headers = {"Authorization": f"Bearer {settings.litellm_master_key}"}
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(base_url=settings.litellm_url, timeout=TEST_TIMEOUT_S) as c:
            if alias.type == "embedding":
                r = await c.post("/v1/embeddings", headers=headers, json={"model": name, "input": "Posterra test"})
            else:
                r = await c.post(
                    "/v1/chat/completions",
                    headers=headers,
                    json={
                        "model": name,
                        "messages": [{"role": "user", "content": "Reply with one short friendly sentence."}],
                        "max_tokens": 60,
                        "metadata": {"posterra_test": True, "tags": ["posterra-console-test"]},
                    },
                )
    except httpx.HTTPError as exc:
        elapsed = round((time.monotonic() - started) * 1000)
        if isinstance(exc, httpx.TimeoutException):
            error = (
                f"The model didn't answer within {TEST_TIMEOUT_S} seconds. A local model may still be loading; "
                "try again in a minute, or check it on Models."
            )
        else:
            error = f"Posterra couldn't reach the gateway: {type(exc).__name__}."
        await audit.record(
            who.username, "gateway.alias.test", name, {"status": 0, "ms": elapsed, "error": error}, "failed"
        )
        return {
            "ok": False,
            "status": 0,
            "latency_ms": elapsed,
            "answer": "",
            "model": "",
            "served_by": "",
            "error": error,
        }
    elapsed = round((time.monotonic() - started) * 1000)
    ok = r.status_code == 200
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    answer = ""
    if ok and alias.type != "embedding":
        answer = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    served_by = r.headers.get("x-litellm-model-api-base", "") or body.get("model", "")
    await audit.record(
        who.username, "gateway.alias.test", name, {"status": r.status_code, "ms": elapsed}, "ok" if ok else "failed"
    )
    return {
        "ok": ok,
        "status": r.status_code,
        "latency_ms": elapsed,
        "answer": answer.strip()[:500],
        "model": body.get("model", ""),
        "served_by": served_by,
        "error": "" if ok else (body.get("error") or {}).get("message", r.text[:300]),
    }


# Agent keys, user keys, budgets and limits: see routers/keys.py (/api/keys).


@router.get("/spend")
async def spend(
    flow_id: str | None = None,
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> list[dict[str, Any]]:
    """The gateway's 100 latest calls, for all keys or for one agent's key."""
    key = None
    if flow_id:
        agent = await session.get(Agent, flow_id)
        if agent is None:
            raise HTTPException(404, "No such agent.")
        key = agent.key_token
    try:
        rows = await adapters().gateway.spend_logs(key, limit=100)
    except GatewayError as exc:
        raise HTTPException(502, str(exc)) from exc
    return [
        {
            "at": r.get("startTime"),
            "alias": r.get("model_group") or r.get("model"),
            "model": r.get("model"),
            "key_alias": (r.get("metadata") or {}).get("user_api_key_alias"),
            "tokens": r.get("total_tokens"),
            "spend_usd": r.get("spend"),
            "prompt_tokens": r.get("prompt_tokens"),
            "completion_tokens": r.get("completion_tokens"),
            "status": (r.get("metadata") or {}).get("status") or r.get("status"),
            "api_base": r.get("api_base"),
        }
        for r in rows
    ]
