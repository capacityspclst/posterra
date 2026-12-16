"""Cloud LLM providers: catalog, accounts, credentials, test, discover, add models.

A provider account is a ModelServer of kind "cloud" plus a ProviderConfig.
Its models are ordinary Model rows, so aliases, fallbacks, keys and the
Models page treat them exactly like local models.

Credentials are write-only: they are encrypted at rest, sent to the gateway
when deployments are created, and never returned by this API.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .. import audit, providers
from ..adapters.litellm import GatewayError
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..crypto import decrypt, encrypt
from ..db import Alias, Model, ModelServer, ProviderConfig, get_session, new_id, now
from ..deps import adapters
from ..gateway import reconcile
from .gateway import ALIAS_RE

router = APIRouter(prefix="/api/providers", tags=["providers"])


class AccountIn(BaseModel):
    """A new cloud provider account: which provider, a name, and its fields (secrets
    included).
    """

    provider: str
    name: str = Field(default="", max_length=120)
    values: dict[str, str] = Field(default_factory=dict)


class AccountPatch(BaseModel):
    """Changes to a provider account. Blank or missing secrets keep the stored value."""

    name: str | None = Field(default=None, max_length=120)
    # Blank or missing secrets keep the stored value.
    values: dict[str, str] = Field(default_factory=dict)


class TestIn(BaseModel):
    """A test call through a provider: settings (or an existing account's unsaved
    edits) and a model to call, chat or embedding.
    """

    provider: str = ""
    values: dict[str, str] = Field(default_factory=dict)
    test_model: str = ""
    test_type: str = Field(default="chat", pattern="^(chat|embedding)$")
    # Test unsaved edits of an existing account (blank secrets = stored ones)
    server_id: str = ""


class ModelPick(BaseModel):
    """A provider model to add: its id and type, the alias to put it behind, a price
    when the gateway doesn't know it, and the model to price it as for Azure and
    custom endpoints.
    """

    id: str = Field(min_length=1, max_length=300)
    type: str = Field(default="chat", pattern="^(chat|embedding)$")
    # Put the model behind this alias (created if missing, added to if present)
    alias: str = ""
    input_cost_per_mtok: float | None = Field(default=None, ge=0)
    output_cost_per_mtok: float | None = Field(default=None, ge=0)
    # Azure and custom endpoints: the model LiteLLM should price it as
    base_model: str = ""


class ModelsIn(BaseModel):
    """Models to add to a provider account (at most 50)."""

    models: list[ModelPick] = Field(min_length=1, max_length=50)


class PricingIn(BaseModel):
    """A model's price per million tokens, or the model the gateway should price it as."""

    input_cost_per_mtok: float | None = Field(default=None, ge=0)
    output_cost_per_mtok: float | None = Field(default=None, ge=0)
    base_model: str | None = None


def _provider(pid: str) -> providers.Provider:
    """A provider from the catalog, or a 400."""
    try:
        return providers.get(pid)
    except providers.ProviderError as exc:
        raise HTTPException(400, str(exc)) from exc


def _secrets(cfg: ProviderConfig, settings: Settings) -> dict[str, str]:
    """A provider account's decrypted credentials."""
    return json.loads(decrypt(settings.encryption_key, cfg.credentials_encrypted)) if cfg.credentials_encrypted else {}


async def _load(session: AsyncSession, server_id: str) -> tuple[ModelServer, ProviderConfig]:
    """A cloud provider account and its settings by model server id, or a 404."""
    server = await session.get(ModelServer, server_id, options=[selectinload(ModelServer.models)])
    cfg = await session.get(ProviderConfig, server_id)
    if server is None or cfg is None or server.kind != "cloud":
        raise HTTPException(404, "No such provider account.")
    return server, cfg


def _account_out(server: ModelServer, cfg: ProviderConfig, used_by: dict[str, list[str]]) -> dict[str, Any]:
    """A provider account for the console: its settings, which secrets are set (never
    their values), its models and the aliases using each.
    """
    p = providers.CATALOG.get(cfg.provider)
    fields = p.fields if p else ()
    return {
        "id": server.id,
        "name": server.name,
        "provider": cfg.provider,
        "provider_name": p.name if p else cfg.provider,
        "config": cfg.config or {},
        "secrets": {
            f.name: {"set": f.name in (cfg.secret_hints or {}), "hint": (cfg.secret_hints or {}).get(f.name, "")}
            for f in fields
            if f.secret
        },
        "last_test": {"ok": cfg.last_test_ok, "at": cfg.last_test_at, "message": cfg.last_test_message},
        "models": [
            {
                "id": m.id,
                "model": m.served_name,
                "type": m.type,
                "used_by": used_by.get(m.id, []),
                "pricing": {
                    k: (m.settings or {}).get(k)
                    for k in ("input_cost_per_mtok", "output_cost_per_mtok", "base_model")
                    if (m.settings or {}).get(k) not in (None, "")
                },
            }
            for m in sorted(server.models, key=lambda x: x.created_at)
        ],
        "updated_at": cfg.updated_at,
        "created_by": cfg.created_by,
    }


async def _used_by(session: AsyncSession) -> dict[str, list[str]]:
    """For each model id, the aliases it is behind."""
    out: dict[str, list[str]] = {}
    for a in (await session.scalars(select(Alias))).all():
        for mid in a.model_ids or []:
            out.setdefault(mid, []).append(a.name)
    return out


async def _run_test(
    provider: providers.Provider,
    config: dict[str, Any],
    secrets: dict[str, Any],
    test_model: str,
    test_type: str,
) -> dict[str, Any]:
    """Sign-in check (the provider's model list) and/or one real call through
    the gateway. Returns {ok, message, models_found, steps}."""
    steps: list[dict[str, Any]] = []
    found: list[dict[str, Any]] = []
    missing = providers.missing_fields(provider, config, secrets)
    if missing:
        return {"ok": False, "message": f"Fill in: {', '.join(missing)}.", "models_found": 0, "steps": steps}
    if provider.discovery != "none":
        try:
            found = await providers.discover(provider, config, secrets)
            steps.append({"step": "sign-in", "ok": True, "message": f"Signed in. {len(found)} models available."})
        except providers.ProviderError as exc:
            steps.append({"step": "sign-in", "ok": False, "message": str(exc)})
            return {"ok": False, "message": str(exc), "models_found": 0, "steps": steps}
    model = test_model.strip()
    if not model and provider.discovery == "none":
        model = next((s.id for s in provider.suggested if s.type == test_type), "")
        if not model:
            msg = f"Enter a model to test with ({provider.model_hint.lower()})."
            return {"ok": False, "message": msg, "models_found": 0, "steps": steps}
    if model:
        params = providers.litellm_params(provider, config, secrets, model)
        try:
            r = await adapters().gateway.test_connection(params, "embedding" if test_type == "embedding" else "chat")
        except GatewayError as exc:
            r = {"ok": False, "message": f"The gateway could not run the test: {exc}"}
        steps.append(
            {
                "step": "call",
                "ok": r["ok"],
                "message": f"{model} answered through the gateway." if r["ok"] else f"{model}: {r['message']}",
            }
        )
    ok = all(s["ok"] for s in steps)
    return {
        "ok": ok,
        "message": steps[-1]["message"] if steps else "Nothing to test.",
        "models_found": len(found),
        "steps": steps,
    }


# ------------------------------------------------------------------ catalog
@router.get("")
async def list_providers(
    session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Every cloud provider account and the provider catalog (admins only)."""
    servers = (
        await session.scalars(
            select(ModelServer).where(ModelServer.kind == "cloud").options(selectinload(ModelServer.models))
        )
    ).all()
    cfgs = {c.server_id: c for c in (await session.scalars(select(ProviderConfig))).all()}
    used_by = await _used_by(session)
    return {
        "catalog": [p.out() for p in providers.CATALOG.values()],
        "accounts": [
            _account_out(s, cfgs[s.id], used_by) for s in sorted(servers, key=lambda x: x.name) if s.id in cfgs
        ],
    }


@router.post("/test")
async def test_unsaved(
    body: TestIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Test credentials before saving them (or edits to a saved account)."""
    stored_cfg: dict[str, Any] = {}
    stored_secrets: dict[str, Any] = {}
    pid = body.provider
    if body.server_id:
        _, cfg = await _load(session, body.server_id)
        pid = cfg.provider
        stored_cfg, stored_secrets = dict(cfg.config or {}), _secrets(cfg, settings)
    provider = _provider(pid)
    config, secrets = providers.split_fields(provider, body.values)
    result = await _run_test(
        provider, {**stored_cfg, **config}, {**stored_secrets, **secrets}, body.test_model, body.test_type
    )
    await audit.record(
        who.username,
        "providers.test",
        provider.name,
        {"saved": bool(body.server_id), "model": body.test_model},
        "ok" if result["ok"] else "failed",
    )
    return result


# ------------------------------------------------------------------ accounts
@router.post("")
async def add_account(
    body: AccountIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Add a provider account with its credentials encrypted. Every required field must
    be filled in. Audited.
    """
    provider = _provider(body.provider)
    config, secrets = providers.split_fields(provider, body.values)
    missing = providers.missing_fields(provider, config, secrets)
    if missing:
        raise HTTPException(400, f"Fill in: {', '.join(missing)}.")
    name = body.name.strip() or provider.name
    taken = await session.scalar(select(ModelServer).where(ModelServer.name == name))
    if taken:
        raise HTTPException(409, f"There is already a model server called {name}. Pick another name.")
    server = ModelServer(id=new_id(), name=name, kind="cloud", url=config.get("api_base", ""))
    cfg = ProviderConfig(
        server_id=server.id,
        provider=provider.id,
        config=config,
        credentials_encrypted=encrypt(settings.encryption_key, json.dumps(secrets)) if secrets else "",
        secret_hints={k: providers.hint(v) for k, v in secrets.items()},
        created_by=who.username,
    )
    session.add(server)
    await session.flush()
    session.add(cfg)
    await session.commit()
    await audit.record(
        who.username,
        "providers.add",
        name,
        {"provider": provider.id, "config": config, "secrets_set": sorted(secrets)},
    )
    await session.refresh(server, ["models"])
    return _account_out(server, cfg, {})


@router.patch("/{server_id}")
async def update_account(
    server_id: str,
    body: AccountPatch,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Change a provider account and push new credentials to the gateway's deployments.
    Audited, failures too.
    """
    server, cfg = await _load(session, server_id)
    provider = _provider(cfg.provider)
    config, secrets = providers.split_fields(provider, body.values)
    changed: list[str] = []
    if body.name and body.name.strip() != server.name:
        server.name = body.name.strip()
        changed.append("name")
    new_config = {**(cfg.config or {}), **config}
    if new_config != (cfg.config or {}):
        cfg.config = new_config
        server.url = new_config.get("api_base", "")
        changed.append("settings")
    if secrets:
        merged = {**_secrets(cfg, settings), **secrets}
        cfg.credentials_encrypted = encrypt(settings.encryption_key, json.dumps(merged))
        cfg.secret_hints = {**(cfg.secret_hints or {}), **{k: providers.hint(v) for k, v in secrets.items()}}
        changed.append("credentials")
    if "settings" in changed or "credentials" in changed:
        cfg.revision += 1
        cfg.last_test_ok, cfg.last_test_message = None, ""
    await session.commit()
    applied: dict[str, Any] = {}
    if cfg.revision and ("settings" in changed or "credentials" in changed):
        try:
            applied = await reconcile(session, adapters().gateway)
        except GatewayError as exc:
            await audit.record(who.username, "providers.update", server.name, {"changed": changed}, "failed")
            raise HTTPException(502, f"Saved, but the gateway did not take the change yet: {exc}") from exc
    await audit.record(
        who.username,
        "providers.update",
        server.name,
        {"changed": changed, "secrets_replaced": sorted(secrets), "applied": applied},
    )
    return _account_out(server, cfg, await _used_by(session))


@router.delete("/{server_id}")
async def remove_account(
    server_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Remove a provider account. Refused while any alias uses one of its models.
    Audited.
    """
    server, cfg = await _load(session, server_id)
    used_by = await _used_by(session)
    in_use = sorted({a for m in server.models for a in used_by.get(m.id, [])})
    if in_use:
        raise HTTPException(
            409, f"{server.name}'s models are used by {', '.join(in_use)}. Point those aliases elsewhere first."
        )
    name = server.name
    await session.delete(cfg)
    await session.delete(server)
    await session.commit()
    await audit.record(who.username, "providers.remove", name, {"provider": cfg.provider})
    return {"deleted": server_id}


@router.post("/{server_id}/test")
async def test_saved(
    server_id: str,
    body: TestIn | None = None,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Make a real test call through a saved account, with its first model unless one
    is named. Audited.
    """
    body = body or TestIn()
    server, cfg = await _load(session, server_id)
    provider = _provider(cfg.provider)
    test_model, test_type = body.test_model, body.test_type
    if not test_model and server.models:
        first = next((m for m in server.models if m.type == "chat"), server.models[0])
        test_model, test_type = first.served_name, first.type
    result = await _run_test(provider, cfg.config or {}, _secrets(cfg, settings), test_model, test_type)
    cfg.last_test_ok, cfg.last_test_at, cfg.last_test_message = result["ok"], now(), result["message"][:2000]
    await session.commit()
    await audit.record(
        who.username, "providers.test", server.name, {"model": test_model}, "ok" if result["ok"] else "failed"
    )
    return result


@router.get("/{server_id}/discover")
async def discover_models(
    server_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """The models a provider account can use: listed by the provider where it supports
    that, else suggested, marked when already added.
    """
    server, cfg = await _load(session, server_id)
    provider = _provider(cfg.provider)
    have = {(m.served_name, m.type) for m in server.models}
    error, source, found = "", "suggested", []
    if provider.discovery != "none":
        try:
            found = await providers.discover(provider, cfg.config or {}, _secrets(cfg, settings))
            source = "provider"
        except providers.ProviderError as exc:
            error = str(exc)
    if not found:
        found = [{"id": s.id, "type": s.type, "label": s.label or s.id} for s in provider.suggested]
    return {
        "source": source,
        "error": error,
        "model_hint": provider.model_hint,
        "models": [{**m, "added": (m["id"], m["type"]) in have, "alias": providers.alias_slug(m["id"])} for m in found],
    }


@router.post("/{server_id}/models")
async def add_models(
    server_id: str,
    body: ModelsIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Add models to a provider account, and put each behind its alias (creating the
    alias if needed). An alias only takes models of its own type. Audited.
    """
    server, _cfg = await _load(session, server_id)
    for pick in body.models:
        if pick.alias and not ALIAS_RE.match(pick.alias):
            raise HTTPException(400, f"{pick.alias} is not a valid alias name (lowercase letters, numbers, dashes).")
    existing = {(m.served_name, m.type): m for m in server.models}
    added, aliased = [], []
    for pick in body.models:
        model = existing.get((pick.id.strip(), pick.type))
        settings_ = {
            k: v
            for k, v in {
                "input_cost_per_mtok": pick.input_cost_per_mtok,
                "output_cost_per_mtok": pick.output_cost_per_mtok,
                "base_model": pick.base_model.strip(),
            }.items()
            if v not in (None, "")
        }
        if model is None:
            model = Model(
                id=new_id(),
                server_id=server.id,
                source=pick.id.strip(),
                served_name=pick.id.strip(),
                type=pick.type,
                status="ready",
                status_detail=f"Served by {server.name}",
                settings=settings_,
            )
            session.add(model)
            existing[(model.served_name, model.type)] = model
            added.append(model.served_name)
        elif settings_:
            model.settings = {**(model.settings or {}), **settings_}
        if pick.alias:
            alias = await session.get(Alias, pick.alias)
            if alias is None:
                alias = Alias(
                    name=pick.alias,
                    type=pick.type,
                    description=f"{pick.id} on {server.name}",
                    model_ids=[],
                    fallbacks=[],
                )
                session.add(alias)
            elif alias.type != pick.type:
                raise HTTPException(400, f"{pick.alias} is a {alias.type} alias, but {pick.id} is a {pick.type} model.")
            if model.id not in (alias.model_ids or []):
                alias.model_ids = [*(alias.model_ids or []), model.id]
            aliased.append(f"{pick.alias} → {pick.id}")
    await session.commit()
    applied: dict[str, Any] = {}
    error = ""
    if aliased:
        try:
            applied = await reconcile(session, adapters().gateway)
        except GatewayError as exc:
            error = f"Saved, but the gateway did not take the change yet: {exc}"
    await audit.record(
        who.username,
        "providers.models.add",
        server.name,
        {"added": added, "aliases": aliased, "applied": applied},
        "failed" if error else "ok",
    )
    return {"added": added, "aliases": aliased, "error": error}


@router.patch("/{server_id}/models/{model_id}")
async def set_pricing(
    server_id: str,
    model_id: str,
    body: PricingIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Set a model's price, or the model to price it as, and push it to the gateway.
    Audited.
    """
    server, _cfg = await _load(session, server_id)
    model = next((m for m in server.models if m.id == model_id), None)
    if model is None:
        raise HTTPException(404, "No such model on this provider.")
    s = dict(model.settings or {})
    for k, v in body.model_dump().items():
        if v is None or v == "":
            s.pop(k, None)
        else:
            s[k] = v
    model.settings = s
    await session.commit()
    try:
        await reconcile(session, adapters().gateway)
    except GatewayError as exc:
        raise HTTPException(502, f"Saved, but the gateway did not take the change yet: {exc}") from exc
    await audit.record(who.username, "providers.models.pricing", model.served_name, body.model_dump())
    return {"id": model_id, "pricing": s}
