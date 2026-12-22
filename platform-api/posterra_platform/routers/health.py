"""Platform health: every service, pods, and node CPU/memory (unified memory on a DGX Spark).

Admins can also restart a service here (a rolling restart of its Deployment or
StatefulSet). Every restart, and every refused one, is audited and traced.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from .. import services as S
from ..adapters.kube import KubeError
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..db import AuditEvent, get_session
from ..deps import adapters
from ..telemetry import set_error, span

router = APIRouter(prefix="/api/health", tags=["health"])

_UNITS = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "Ti": 1024**4, "K": 1000, "M": 1000**2, "G": 1000**3}


def parse_bytes(q: str | None) -> int:
    """Bytes from a Kubernetes quantity such as 512Mi or 2G; 0 when it can't be read."""
    if not q:
        return 0
    m = re.match(r"^([0-9.]+)([A-Za-z]*)$", q)
    if not m:
        return 0
    return int(float(m.group(1)) * _UNITS.get(m.group(2), 1))


def parse_cpu(q: str | None) -> float:
    """CPU quantity in cores."""
    if not q:
        return 0.0
    if q.endswith("n"):
        return int(q[:-1]) / 1e9
    if q.endswith("u"):
        return int(q[:-1]) / 1e6
    if q.endswith("m"):
        return int(q[:-1]) / 1000
    return float(q)


async def _probe(target: dict[str, Any]) -> dict[str, Any]:
    """Call one health target with a 5-second timeout: up or down, how long it took,
    and a short detail.
    """
    started = time.monotonic()
    out = {
        "name": target["name"],
        "kind": target.get("kind", ""),
        "component": target.get("component", ""),
        "status": "down",
        "detail": "",
        "latency_ms": None,
    }
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(target["url"])
        out["latency_ms"] = round((time.monotonic() - started) * 1000)
        if r.status_code < 400:
            out["status"] = "up"
            if target.get("kind") == "ollama":
                out["detail"] = f"Ollama {r.json().get('version', '')}"
        else:
            out["detail"] = f"HTTP {r.status_code}"
    except Exception as exc:  # noqa: BLE001
        out["detail"] = exc.__class__.__name__
    return out


@router.get("")
async def health(
    request: Request,
    settings: Settings = Depends(get_settings),
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Every service, health probe, workload, node and pod, and the latest service
    actions (admins only). The snapshot is shared for 3 seconds so several open
    Health pages don't each ask Kubernetes, and each probe keeps when it was last
    up.
    """
    state = request.app.state
    if not hasattr(state, "health_lock"):
        state.health_lock = asyncio.Lock()
    async with state.health_lock:
        if time.monotonic() >= getattr(state, "health_expires", 0):
            snapshot = await _collect_health(settings)
            previous = getattr(state, "health_snapshot", {})
            last_success = {p["name"]: p.get("last_success_at") for p in previous.get("components", [])}
            timestamp = datetime.now(UTC).isoformat()
            for probe in snapshot["components"]:
                probe["last_success_at"] = timestamp if probe["status"] == "up" else last_success.get(probe["name"])
            snapshot["collected_at"] = timestamp
            state.health_snapshot = snapshot
            state.health_expires = time.monotonic() + 3
        snapshot = state.health_snapshot
    return {**snapshot, "recent_actions": await _recent_actions(session)}


async def _collect_health(settings: Settings) -> dict[str, Any]:
    """Probe every health target and read nodes, pods, workloads and their metrics from
    Kubernetes, then group them into services as the Health page shows them.
    """
    targets = json.loads(settings.health_targets or "[]")
    probes = await asyncio.gather(*(_probe(t) for t in targets))
    kube = adapters().kube
    nodes_out: list[dict[str, Any]] = []
    raw_workloads: list[dict[str, Any]] = []
    pods_out: list[dict[str, Any]] = []
    workloads: dict[str, dict[str, Any]] = {}
    error = ""
    if kube.available:
        try:
            nodes, node_metrics, pods, pod_metrics, deps, sts = await asyncio.gather(
                kube.nodes(),
                kube.node_metrics(),
                kube.pods(),
                kube.pod_metrics(),
                kube.deployments(),
                kube.statefulsets(),
            )
            usage = {m["metadata"]["name"]: m.get("usage", {}) for m in node_metrics}
            for n in nodes:
                name = n["metadata"]["name"]
                cap = n["status"].get("capacity", {})
                alloc = n["status"].get("allocatable", {})
                info = n["status"].get("nodeInfo", {})
                u = usage.get(name, {})
                gpu_cap = int(cap.get(settings.gpu_resource, 0) or 0)
                nodes_out.append(
                    {
                        "name": name,
                        "ready": any(
                            c["type"] == "Ready" and c["status"] == "True" for c in n["status"].get("conditions", [])
                        ),
                        "arch": info.get("architecture"),
                        "kubelet": info.get("kubeletVersion"),
                        "os": info.get("osImage"),
                        "cpu_cores": parse_cpu(cap.get("cpu")),
                        "cpu_used_cores": round(parse_cpu(u.get("cpu")), 2) if u else None,
                        "memory_bytes": parse_bytes(cap.get("memory")),
                        "memory_allocatable_bytes": parse_bytes(alloc.get("memory")),
                        "memory_used_bytes": parse_bytes(u.get("memory")) if u else None,
                        "gpus": gpu_cap,
                    }
                )
            pmem = {
                m["metadata"]["name"]: sum(
                    parse_bytes(c.get("usage", {}).get("memory")) for c in m.get("containers", [])
                )
                for m in pod_metrics
            }
            for p in pods:
                meta, st = p["metadata"], p.get("status", {})
                cs = st.get("containerStatuses") or []
                waiting = next(
                    (
                        (c.get("state") or {}).get("waiting", {}).get("reason")
                        for c in cs
                        if (c.get("state") or {}).get("waiting")
                    ),
                    None,
                )
                pods_out.append(
                    {
                        "name": meta["name"],
                        "labels": meta.get("labels") or {},
                        "component": meta.get("labels", {}).get("app.kubernetes.io/component", ""),
                        "phase": st.get("phase"),
                        "ready": bool(cs) and all(c.get("ready") for c in cs),
                        "restarts": sum(c.get("restartCount", 0) for c in cs),
                        "reason": waiting or "",
                        "memory_bytes": pmem.get(meta["name"]),
                        "images": sorted({c.get("image", "") for c in p.get("spec", {}).get("containers", [])}),
                        "started": st.get("startTime"),
                    }
                )
            for w in deps:
                w["kind"] = "Deployment"  # list items carry no kind
            for w in sts:
                w["kind"] = "StatefulSet"
            raw_workloads = [*deps, *sts]
            for w in raw_workloads:
                comp = w["metadata"].get("labels", {}).get("app.kubernetes.io/component", w["metadata"]["name"])
                want = w["spec"].get("replicas", 1)
                ready = w.get("status", {}).get("readyReplicas", 0) or 0
                image = (w["spec"]["template"]["spec"]["containers"] or [{}])[0].get("image", "")
                workloads[comp] = {
                    "component": comp,
                    "name": w["metadata"]["name"],
                    "ready": ready,
                    "desired": want,
                    "image": image,
                    "version": image.rsplit(":", 1)[-1] if ":" in image else "",
                }
        except KubeError as exc:
            error = str(exc)
    services = S.build(
        raw_workloads,
        pods_out,
        probes,
        release=settings.release,
        protected=set(settings.service_restart_protected),
        actions_enabled=settings.service_actions_enabled,
    )
    return {
        "services": services,
        "components": probes,
        "workloads": sorted(workloads.values(), key=lambda w: w["component"]),
        "nodes": nodes_out,
        "pods": sorted(({k: v for k, v in p.items() if k != "labels"} for p in pods_out), key=lambda p: p["name"]),
        "kubernetes": {"available": kube.available, "error": error, "namespace": settings.namespace},
        "service_actions": {
            "enabled": settings.service_actions_enabled,
            "protected": list(settings.service_restart_protected),
        },
        "links": {"grafana": settings.grafana_public_url, "traces": settings.traces_public_url},
    }


async def _recent_actions(session: AsyncSession, limit: int = 15) -> list[dict[str, Any]]:
    """The latest service actions (restarts and the like) from the audit log."""
    q = select(AuditEvent).where(AuditEvent.action.startswith("service.")).order_by(AuditEvent.id.desc()).limit(limit)
    return [
        {
            "id": e.id,
            "at": e.at,
            "actor": e.actor,
            "action": e.action,
            "target": e.target,
            "outcome": e.outcome,
            "reason": (e.detail or {}).get("reason", ""),
            "service": (e.detail or {}).get("service", e.target),
            "error": (e.detail or {}).get("error", ""),
            "trace_id": e.trace_id or "",
        }
        for e in (await session.scalars(q)).all()
    ]


async def _workload(name: str) -> dict[str, Any]:
    """The Deployment or StatefulSet with this name. 409 outside Kubernetes, 404 when
    there's none.
    """
    kube = adapters().kube
    if not kube.available:
        raise HTTPException(409, "Posterra isn't running in Kubernetes, so services can't be managed here.")
    deps, sts = await asyncio.gather(kube.deployments(), kube.statefulsets())
    for kind, items in (("Deployment", deps), ("StatefulSet", sts)):
        for w in items:
            if w["metadata"]["name"] == name:
                w["kind"] = kind
                return w
    raise HTTPException(404, "No such service.")


@router.get("/services/{name}/events")
async def service_events(
    name: str, settings: Settings = Depends(get_settings), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Recent Kubernetes events for a service and its pods: why a pod is
    failing to start, pulling, being killed or rescheduled."""
    w = await _workload(name)
    if (w["metadata"].get("labels") or {}).get(S.INSTANCE_LABEL) != settings.release:
        raise HTTPException(404, "No such service.")
    kube = adapters().kube
    pods = await kube.pods()
    pod_names = {p["metadata"]["name"] for p in pods if S.pod_belongs(p, w)}
    events = await kube.namespace_events()
    mine = [
        e
        for e in events
        if (o := (e.get("involvedObject") or {}).get("name", "")) in pod_names
        or o == name
        or (o.startswith(name + "-") and (e.get("involvedObject") or {}).get("kind") == "ReplicaSet")
    ]

    def at(e: dict[str, Any]) -> str:
        """When an event happened, from whichever time field it has."""
        return e.get("lastTimestamp") or e.get("eventTime") or (e.get("metadata") or {}).get("creationTimestamp") or ""

    mine.sort(key=at, reverse=True)
    return {
        "events": [
            {
                "at": at(e),
                "type": e.get("type", "Normal"),
                "reason": e.get("reason", ""),
                "message": (e.get("message") or "")[:500],
                "object": (e.get("involvedObject") or {}).get("name", ""),
                "count": e.get("count") or 1,
            }
            for e in mine[:30]
        ]
    }


class RestartIn(BaseModel):
    """Why a service is being restarted, for the audit log."""

    reason: str = Field(min_length=3, max_length=300)


@router.post("/services/{name}/restart")
async def restart_service(
    name: str,
    body: RestartIn,
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Rolling restart: pods are replaced in the workload's usual order, so a
    service with several replicas stays up. Refusals are audited too."""
    w = await _workload(name)
    comp = (w["metadata"].get("labels") or {}).get(S.COMPONENT_LABEL, name)
    detail = {"service": S.info(comp).name, "component": comp, "kind": w["kind"], "reason": body.reason}
    rule = S.can_restart(
        w,
        release=settings.release,
        protected=set(settings.service_restart_protected),
        actions_enabled=settings.service_actions_enabled,
    )
    with span("posterra.service.restart", {"posterra.service.name": name, "posterra.service.component": comp}) as sp:
        if not rule["allowed"]:
            set_error(sp, rule["why"])
            await audit.record(who.username, "service.restart", name, {**detail, "error": rule["why"]}, "denied")
            raise HTTPException(rule["code"], rule["why"])
        at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            await adapters().kube.rollout_restart(w["kind"], name, at)
        except KubeError as exc:
            set_error(sp, str(exc))
            await audit.record(who.username, "service.restart", name, {**detail, "error": str(exc)[:300]}, "failed")
            raise HTTPException(502, f"Kubernetes refused the restart: {exc}") from exc
        await audit.record(who.username, "service.restart", name, detail)
    return {"restarting": True, "name": name, "at": at, "message": f"{detail['service']} is restarting."}
