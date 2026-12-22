"""Desired gateway state -> LiteLLM.

The Platform API database holds the truth: model servers, models, aliases and
fallback chains. reconcile() makes LiteLLM match it, touching only the
deployments it manages. The chart's starter aliases are loaded once (seed).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from . import providers
from .adapters.litellm import LiteLLM, deployment_params, plan_deployments
from .config import get_settings
from .crypto import decrypt
from .db import Alias, Model, ModelServer, ProviderConfig, Setting

SEEDED = "gateway.seeded"
LOCAL_PRICE = "gateway.local_price_per_mtok"
# Local models cost nothing per call, but budgets are in dollars. Each local
# deployment gets a set price per million tokens (admins can change it), so
# budgets still limit how much of the GPU a key can use.
DEFAULT_LOCAL_PRICE_PER_MTOK = 1.0
_lock = asyncio.Lock()


async def local_price(session: AsyncSession) -> float:
    """The price per million tokens charged for local models: the admin's if set,
    otherwise the default.
    """
    row = await session.get(Setting, LOCAL_PRICE)
    return row.number if row and row.flag else DEFAULT_LOCAL_PRICE_PER_MTOK


def _price(per_mtok: float | None) -> float | None:
    """A per-token price from a price per million tokens."""
    return None if per_mtok is None else round(per_mtok / 1e6, 12)


def cloud_params(model: Model, cfg: ProviderConfig, secret: str) -> dict[str, Any]:
    """The LiteLLM parameters for a cloud model: the provider's settings and decrypted
    credentials, and the admin's prices where set.
    """
    provider = providers.get(cfg.provider)
    creds = json.loads(decrypt(secret, cfg.credentials_encrypted)) if cfg.credentials_encrypted else {}
    params = providers.litellm_params(provider, cfg.config or {}, creds, model.served_name)
    s = model.settings or {}
    # Only override LiteLLM's own price list when the admin set a price
    # (custom deployments such as Azure or Databricks endpoints).
    if s.get("input_cost_per_mtok") is not None:
        params["input_cost_per_token"] = _price(float(s["input_cost_per_mtok"]))
    if s.get("output_cost_per_mtok") is not None:
        params["output_cost_per_token"] = _price(float(s["output_cost_per_mtok"]))
    return params


async def desired_deployments(
    session: AsyncSession,
) -> tuple[list[tuple[str, dict[str, Any], dict[str, Any]]], list[dict[str, list[str]]]]:
    """What the gateway should serve: one deployment for each ready model of each
    alias, with its parameters and Posterra's tracking info, and the fallbacks
    between aliases that have a deployment. Cloud models without provider settings
    are left out.
    """
    aliases = (await session.scalars(select(Alias).order_by(Alias.name))).all()
    models = {m.id: m for m in (await session.scalars(select(Model).options(selectinload(Model.server)))).all()}
    cloud = {c.server_id: c for c in (await session.scalars(select(ProviderConfig))).all()}
    price = await local_price(session)
    secret = get_settings().encryption_key
    desired: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    active: set[str] = set()
    for alias in aliases:
        for mid in alias.model_ids or []:
            m = models.get(mid)
            if m is None or m.status != "ready":
                continue
            info: dict[str, Any] = {
                "mode": "embedding" if alias.type == "embedding" else "chat",
                "posterra_model_id": m.id,
                "posterra_server": m.server.name,
                "posterra_source": m.source,
            }
            if m.server.kind == "cloud":
                cfg = cloud.get(m.server_id)
                if cfg is None:
                    continue
                params = cloud_params(m, cfg, secret)
                info["posterra_provider"] = cfg.provider
                info["posterra_rev"] = f"c{cfg.revision}:{params.get('input_cost_per_token')}"
                if m.settings.get("base_model"):
                    info["base_model"] = m.settings["base_model"]
            else:
                params = deployment_params(m.server.kind, m.server.url, m.served_name, alias.type)
                params["input_cost_per_token"] = params["output_cost_per_token"] = _price(price)
                info["posterra_provider"] = "ollama" if m.server.kind == "ollama" else "vllm"
                info["posterra_rev"] = f"p{price}"
            desired.append((alias.name, params, info))
            active.add(alias.name)
    fallbacks = []
    for alias in aliases:
        to = [f for f in alias.fallbacks or [] if f in active and f != alias.name]
        if alias.name in active and to:
            fallbacks.append({alias.name: to})
    return desired, fallbacks


async def reconcile(session: AsyncSession, gateway: LiteLLM) -> dict[str, Any]:
    """Apply the desired aliases and fallbacks to the gateway. Idempotent."""
    async with _lock:
        desired, fallbacks = await desired_deployments(session)
        actual = await gateway.managed_deployments()
        to_add, to_delete = plan_deployments(desired, actual)
        # Add first, then delete, so an alias being moved never has zero deployments.
        for alias, params, info in to_add:
            await gateway.add_deployment(alias, params, info)
        for dep_id in to_delete:
            await gateway.delete_deployment(dep_id)
        await gateway.set_fallbacks(fallbacks)
        return {"added": len(to_add), "removed": len(to_delete), "fallbacks": fallbacks}


async def seed(session: AsyncSession, raw: str) -> bool:
    """Load the chart's starter servers, models and aliases, once."""
    done = await session.get(Setting, SEEDED)
    if done and done.flag:
        return False
    data = json.loads(raw or "{}")
    servers: dict[str, ModelServer] = {}
    for s in data.get("servers") or []:
        server = await session.get(ModelServer, s["id"]) or ModelServer(id=s["id"])
        server.name, server.kind, server.url = s["name"], s["kind"], s["url"]
        session.add(server)
        servers[s["id"]] = server
    await session.flush()
    model_ids: dict[tuple[str, str, str], str] = {}
    for a in data.get("aliases") or []:
        if a["server"] not in servers:
            continue
        mtype = a.get("type", "chat")
        k = (a["server"], a["model"], mtype)
        if k not in model_ids:
            m = Model(server_id=a["server"], source=a["model"], served_name=a["model"], type=mtype, status="ready")
            session.add(m)
            await session.flush()
            model_ids[k] = m.id
        alias = await session.get(Alias, a["name"]) or Alias(name=a["name"])
        alias.type = mtype
        alias.description = a.get("description", "")
        alias.model_ids = [model_ids[k]]
        session.add(alias)
    await session.flush()
    for f in data.get("fallbacks") or []:
        alias = await session.get(Alias, f["alias"])
        if alias:
            alias.fallbacks = list(f.get("to") or [])
    session.add(Setting(key=SEEDED, flag=True))
    await session.commit()
    return True
