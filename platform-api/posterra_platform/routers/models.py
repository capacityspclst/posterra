"""Models: servers, deploy/pull/remove, status and memory use."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from .. import audit
from ..adapters.kube import KubeError, vllm_manifests, vllm_name
from ..adapters.ollama import Ollama, openai_models
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..db import Alias, Model, ModelServer, new_id, sessions
from ..deps import adapters
from ..gateway import reconcile

log = logging.getLogger("posterra.models")
router = APIRouter(prefix="/api/models", tags=["models"])
_tasks: set[asyncio.Task[Any]] = set()

SERVER_KINDS = {"ollama", "vllm-managed", "openai"}


class ServerIn(BaseModel):
    """A model server to add: an Ollama or OpenAI-compatible server by address."""

    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(pattern="^(ollama|openai)$")
    url: str = Field(min_length=8, max_length=500)


class ModelIn(BaseModel):
    """A model to add: the server, its Ollama tag or Hugging Face repo, the name it is
    served as and its type. The other fields only apply when Posterra deploys it on
    vLLM.
    """

    server_id: str
    source: str = Field(min_length=1, max_length=300, description="Ollama tag or Hugging Face repo id")
    served_name: str = ""
    type: str = Field(default="chat", pattern="^(chat|embedding)$")
    # vLLM only
    gpu_memory_utilization: float | None = Field(default=None, gt=0, le=0.95)
    max_model_len: int | None = Field(default=None, ge=256)
    quantization: str | None = None
    tool_parser: str | None = None
    gpus: int = Field(default=1, ge=0, le=8)
    memory_limit: str | None = Field(default=None, pattern=r"^\d+(Gi|Mi)$")
    extra_args: list[str] = Field(default_factory=list)


def _spawn(coro: Any) -> None:
    """Run a background task and keep a reference so it isn't garbage-collected."""
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _set_status(model_id: str, status: str, detail: str = "") -> None:
    """Set a model's status and detail; when it becomes ready, sync the gateway so its
    aliases can use it.
    """
    async with sessions()() as s:
        m = await s.get(Model, model_id)
        if m is None:
            return
        m.status, m.status_detail = status, detail[:2000]
        await s.commit()
        if status == "ready":
            try:
                await reconcile(s, adapters().gateway)
            except Exception as exc:  # noqa: BLE001
                log.warning("gateway reconcile after %s ready failed: %s", model_id, exc)


async def _pull(server_url: str, model_id: str, tag: str, actor: str) -> None:
    """Pull a model onto an Ollama server, reporting progress on the model's status.
    Audited.
    """

    async def progress(text: str) -> None:
        """Report pull progress on the model."""
        await _set_status(model_id, "pulling", text)

    try:
        await Ollama(server_url).pull(tag, progress)
    except Exception as exc:  # noqa: BLE001
        await _set_status(model_id, "failed", f"Download failed: {exc}")
        await audit.record(actor, "models.pull", tag, {"error": str(exc)}, "failed")
        return
    await _set_status(model_id, "ready", "Downloaded")
    await audit.record(actor, "models.pull.done", tag)


async def track_deployments() -> None:
    """Background loop: move vLLM models from deploying to ready (or failed)."""
    kube = adapters().kube
    while True:
        await asyncio.sleep(10)
        if not kube.available:
            continue
        try:
            async with sessions()() as s:
                rows = (
                    await s.scalars(
                        select(Model)
                        .options(selectinload(Model.server))
                        .where(Model.status.in_(["deploying", "ready", "stopped"]))
                    )
                ).all()
                managed = [m for m in rows if m.server.kind == "vllm-managed"]
            for m in managed:
                dep = await kube.get_deployment(m.settings.get("deployment", ""))
                if dep is None:
                    if m.status != "stopped":
                        await _set_status(m.id, "failed", "The deployment is missing.")
                    continue
                want = dep["spec"].get("replicas", 1)
                ready = dep.get("status", {}).get("readyReplicas", 0) or 0
                if want == 0:
                    if m.status != "stopped":
                        await _set_status(m.id, "stopped", "Stopped by an admin")
                elif ready >= 1 and m.status != "ready":
                    await _set_status(m.id, "ready", "Serving")
                elif ready == 0 and m.status == "deploying":
                    detail = await _pod_detail(m.id)
                    if detail != m.status_detail:
                        await _set_status(m.id, "deploying", detail)
        except Exception as exc:  # noqa: BLE001
            log.warning("deployment tracking failed: %s", exc)


async def _pod_detail(model_id: str) -> str:
    """What a vLLM model's pod is doing, in words: waiting, the container's reason,
    loading the model, or its phase.
    """
    pods = await adapters().kube.pods(f"posterra.ai/model-id={model_id}")
    if not pods:
        return "Waiting for a pod"
    pod = pods[0]
    for cs in pod.get("status", {}).get("containerStatuses") or []:
        waiting = (cs.get("state") or {}).get("waiting")
        if waiting:
            return f"{waiting.get('reason', '')}: {waiting.get('message', '')}".strip(": ")
        if (cs.get("state") or {}).get("running"):
            return "Loading the model (this can take several minutes)"
    for cond in pod.get("status", {}).get("conditions") or []:
        if cond.get("status") == "False" and cond.get("message"):
            return cond["message"]
    return pod.get("status", {}).get("phase", "Pending")


async def _server_live(server: ModelServer) -> dict[str, Any]:
    """Live view of a server: reachable, models it has, memory in use."""
    out: dict[str, Any] = {"reachable": False, "models": {}, "error": ""}
    try:
        if server.kind == "ollama":
            o = Ollama(server.url)
            out["version"] = await o.version()
            for t in await o.tags():
                out["models"][t["name"]] = {"size_bytes": t.get("size"), "loaded": False}
            for p in await o.loaded():
                entry = out["models"].setdefault(p["name"], {})
                entry.update(loaded=True, memory_bytes=p.get("size"), gpu_memory_bytes=p.get("size_vram"))
        elif server.kind == "openai":
            for m in await openai_models(server.url):
                out["models"][m["id"]] = {"max_model_len": m.get("max_model_len")}
        out["reachable"] = True
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{exc.__class__.__name__}: {exc}"[:300]
    return out


async def _vllm_memory(base_url: str) -> dict[str, Any]:
    """KV-cache use from vLLM's Prometheus metrics."""
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(base_url.rstrip("/").removesuffix("/v1") + "/metrics")
        m = re.search(r"^vllm:(?:gpu_cache_usage_perc|kv_cache_usage_perc)\{[^}]*\}\s+([0-9.eE+-]+)", r.text, re.M)
        running = re.search(r"^vllm:num_requests_running\{[^}]*\}\s+([0-9.eE+-]+)", r.text, re.M)
        return {
            "kv_cache_used_pct": round(float(m.group(1)) * 100, 1) if m else None,
            "requests_running": int(float(running.group(1))) if running else None,
        }
    except Exception:  # noqa: BLE001
        return {}


@router.get("")
async def list_models(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Every model server with its models, their status and the aliases using them, and
    whether Posterra can deploy vLLM models here (admins only).
    """
    async with sessions()() as s:
        servers = (await s.scalars(select(ModelServer).options(selectinload(ModelServer.models)))).all()
        aliases = (await s.scalars(select(Alias))).all()
    used_by: dict[str, list[str]] = {}
    for a in aliases:
        for mid in a.model_ids or []:
            used_by.setdefault(mid, []).append(a.name)
    lives = await asyncio.gather(*(_server_live(sv) for sv in servers))
    out = []
    for sv, live in zip(servers, lives, strict=True):
        models = []
        for m in sorted(sv.models, key=lambda x: x.created_at):
            entry: dict[str, Any] = {
                "id": m.id,
                "source": m.source,
                "served_name": m.served_name,
                "type": m.type,
                "status": m.status,
                "status_detail": m.status_detail,
                "settings": {k: v for k, v in (m.settings or {}).items() if k != "deployment"},
                "used_by": used_by.get(m.id, []),
                "created_at": m.created_at,
            }
            if sv.kind == "cloud":
                entry["present_on_server"] = True
            elif sv.kind != "vllm-managed":
                found = live["models"].get(m.served_name) or live["models"].get(f"{m.served_name}:latest")
                entry["present_on_server"] = found is not None
                entry["live"] = found or {}
                if sv.kind == "openai" and live["reachable"]:
                    entry["live"] = {**entry["live"], **await _vllm_memory(sv.url)}
            elif m.status == "ready":
                entry["live"] = await _vllm_memory(f"http://{m.settings.get('deployment')}:8000")
            models.append(entry)
        out.append(
            {
                "id": sv.id,
                "name": sv.name,
                "kind": sv.kind,
                "url": sv.url,
                "reachable": live["reachable"] if sv.kind != "vllm-managed" else adapters().kube.available,
                "error": live.get("error", ""),
                "version": live.get("version", ""),
                "models": models,
                # Models the server has that Posterra does not track yet (can be added in one click).
                "untracked": sorted(
                    n
                    for n in live["models"]
                    if n not in {m.served_name for m in sv.models}
                    and n.removesuffix(":latest") not in {m.served_name for m in sv.models}
                ),
            }
        )
    return {"servers": out, "can_deploy_vllm": adapters().kube.available}


@router.post("/servers")
async def add_server(body: ServerIn, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Add an Ollama or OpenAI-compatible model server and check it answers. Audited."""
    async with sessions()() as s:
        server = ModelServer(id=new_id(), name=body.name, kind=body.kind, url=body.url.rstrip("/"))
        s.add(server)
        await s.commit()
    live = await _server_live(server)
    await audit.record(who.username, "models.server.add", body.name, body.model_dump())
    return {"id": server.id, "reachable": live["reachable"], "error": live["error"]}


@router.delete("/servers/{server_id}")
async def remove_server(server_id: str, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Remove a model server once its models are removed. The managed vLLM server can't
    be removed. Audited.
    """
    async with sessions()() as s:
        server = await s.get(ModelServer, server_id, options=[selectinload(ModelServer.models)])
        if server is None:
            raise HTTPException(404, "No such server.")
        if server.kind == "vllm-managed":
            raise HTTPException(400, "The managed vLLM server is built in. Remove its models instead.")
        if server.models:
            raise HTTPException(409, "Remove this server's models from Posterra first.")
        await s.delete(server)
        await s.commit()
    await audit.record(who.username, "models.server.remove", server.name)
    return {"deleted": server_id}


@router.post("")
async def add_model(
    body: ModelIn, who: Principal = Depends(require_admin), settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    """Add a model: deploy it on vLLM in Kubernetes, pull it onto an Ollama server, or
    register one an OpenAI-compatible server already serves. Audited.
    """
    async with sessions()() as s:
        server = await s.get(ModelServer, body.server_id)
        if server is None:
            raise HTTPException(404, "No such server.")
        served = (body.served_name or body.source).strip()
        if server.kind == "vllm-managed" and not body.served_name:
            served = body.source.split("/")[-1].lower()
        model = Model(
            id=new_id(),
            server_id=server.id,
            source=body.source.strip(),
            served_name=served,
            type=body.type,
            status="requested",
        )
        if server.kind == "vllm-managed":
            if not adapters().kube.available:
                raise HTTPException(400, "Posterra is not running in Kubernetes, so it cannot deploy vLLM models here.")
            model.settings = {
                k: v
                for k, v in body.model_dump().items()
                if k
                in {
                    "gpu_memory_utilization",
                    "max_model_len",
                    "quantization",
                    "tool_parser",
                    "gpus",
                    "memory_limit",
                    "extra_args",
                }
                and v not in (None, [], "")
            }
            model.settings["deployment"] = vllm_name(settings.release, model.id, served)
            model.status, model.status_detail = "deploying", "Creating the deployment"
        elif server.kind == "ollama":
            model.status, model.status_detail = "pulling", "Starting download"
        else:  # existing OpenAI-compatible server: just register what it serves
            live = await _server_live(server)
            if live["reachable"] and served not in live["models"]:
                serves = ", ".join(live["models"]) or "nothing"
                raise HTTPException(400, f"{server.name} does not serve a model called {served}. It serves: {serves}.")
            model.status = "ready"
            model.status_detail = (
                "Served by an existing server" if live["reachable"] else "Server unreachable, so not checked yet"
            )
        s.add(model)
        await s.commit()
        server_url, server_kind = server.url, server.kind

    if server_kind == "vllm-managed":
        try:
            for obj in vllm_manifests(
                release=settings.release,
                model_id=model.id,
                source=model.source,
                served_name=served,
                image=settings.vllm_image,
                settings=model.settings,
                runtime_class=settings.vllm_runtime_class,
                storage_class=settings.vllm_storage_class,
                cache_size=settings.vllm_cache_size,
                gpu_resource=settings.gpu_resource,
            ):
                if obj["kind"] == "PersistentVolumeClaim":
                    existing = await adapters().kube._call(  # noqa: SLF001
                        "GET",
                        f"/api/v1/namespaces/{settings.namespace}/persistentvolumeclaims/{obj['metadata']['name']}",
                    )
                    if existing:
                        continue
                await adapters().kube.apply(obj)
        except KubeError as exc:
            await _set_status(model.id, "failed", str(exc))
            await audit.record(who.username, "models.deploy", body.source, body.model_dump(), "failed")
            raise HTTPException(502, f"Kubernetes did not accept the deployment: {exc}") from exc
        await audit.record(who.username, "models.deploy", body.source, body.model_dump())
    elif server_kind == "ollama":
        _spawn(_pull(server_url, model.id, model.source, who.username))
        await audit.record(who.username, "models.pull", body.source, {"server": body.server_id})
    else:
        await audit.record(who.username, "models.register", served, {"server": body.server_id})
    return {"id": model.id, "status": model.status}


@router.post("/{model_id}/{action}")
async def model_action(model_id: str, action: str, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Stop or start a vLLM model (scale its deployment to 0 or 1), or retry an Ollama
    pull. Audited.
    """
    if action not in {"stop", "start", "retry"}:
        raise HTTPException(404)
    async with sessions()() as s:
        m = await s.get(Model, model_id, options=[selectinload(Model.server)])
        if m is None:
            raise HTTPException(404, "No such model.")
        kind, url, deployment, source = m.server.kind, m.server.url, m.settings.get("deployment"), m.source
    if kind == "ollama" and action == "retry":
        await _set_status(model_id, "pulling", "Starting download")
        _spawn(_pull(url, model_id, source, who.username))
    elif kind == "vllm-managed" and deployment:
        replicas = 0 if action == "stop" else 1
        await adapters().kube.scale(deployment, replicas)
        await _set_status(
            model_id, "stopped" if replicas == 0 else "deploying", "Stopping" if replicas == 0 else "Starting"
        )
        async with sessions()() as s:
            await reconcile(s, adapters().gateway)
    else:
        raise HTTPException(400, "This model cannot be started or stopped from Posterra.")
    await audit.record(who.username, f"models.{action}", source)
    return {"id": model_id, "action": action}


@router.delete("/{model_id}")
async def remove_model(model_id: str, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Remove a model once no alias uses it, and delete it from its server where
    Posterra deployed or pulled it. Audited.
    """
    async with sessions()() as s:
        m = await s.get(Model, model_id, options=[selectinload(Model.server)])
        if m is None:
            raise HTTPException(404, "No such model.")
        aliases = [a.name for a in (await s.scalars(select(Alias))).all() if model_id in (a.model_ids or [])]
        if aliases:
            raise HTTPException(
                409, f"{m.served_name} is used by {', '.join(aliases)}. Point those aliases at another model first."
            )
        kind, url, name, deployment = m.server.kind, m.server.url, m.served_name, m.settings.get("deployment")
        await s.delete(m)
        await s.commit()
    try:
        if kind == "ollama":
            await Ollama(url).delete(name)
        elif kind == "vllm-managed" and deployment:
            await adapters().kube.delete("Deployment", deployment)
            await adapters().kube.delete("Service", deployment)
    except Exception as exc:  # noqa: BLE001
        await audit.record(who.username, "models.remove", name, {"error": str(exc)}, "failed")
        raise HTTPException(502, f"Removed from Posterra, but the server did not delete it: {exc}") from exc
    await audit.record(who.username, "models.remove", name, {"server_kind": kind})
    return {"deleted": model_id}


@router.get("/catalog/huggingface")
async def search_huggingface(q: str, _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Search Hugging Face for text-generation models (for deploying on vLLM)."""
    params = {"search": q, "filter": "text-generation", "sort": "downloads", "limit": 20, "full": "false"}
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get("https://huggingface.co/api/models", params=params)
            r.raise_for_status()
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Could not reach Hugging Face: {exc}") from exc
    return [
        {"id": m.get("id"), "downloads": m.get("downloads"), "likes": m.get("likes"), "gated": m.get("gated", False)}
        for m in r.json()
    ]
