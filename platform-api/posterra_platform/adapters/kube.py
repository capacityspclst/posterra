"""Kubernetes adapter: vLLM model deployments and platform health.

Uses the pod's service account directly over HTTPS (no client library). The
chart grants it a Role limited to its own namespace: Deployments, Services and
PVCs it labels as its own, plus read access to pods and node metrics.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
MANAGED_LABEL = "posterra.ai/managed-by"
MANAGED_VALUE = "platform-api"
MODEL_LABEL = "posterra.ai/model-id"
# Pod template annotation set by a rolling restart (same as kubectl's)
RESTARTED_AT = "kubectl.kubernetes.io/restartedAt"


class KubeError(RuntimeError):
    """The Kubernetes API refused a call, or Posterra isn't running in Kubernetes."""


def slug(text: str, max_len: int = 40) -> str:
    """A name that is valid in Kubernetes: lower case letters, digits and hyphens, at
    most max_len characters.
    """
    s = re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")
    return (s[:max_len].rstrip("-")) or "model"


class Kube:
    """A small client for the Kubernetes API with the pod's service account, scoped to
    Posterra's namespace: model server deployments, scaling, pods, events and
    metrics for the Health page.
    """

    def __init__(self, api: str, namespace: str, transport: httpx.AsyncBaseTransport | None = None):
        token_file = SA_DIR / "token"
        ca_file = SA_DIR / "ca.crt"
        self.available = token_file.exists() or transport is not None
        self.namespace = namespace
        headers = {}
        if token_file.exists():
            headers["Authorization"] = f"Bearer {token_file.read_text().strip()}"
        self._client = httpx.AsyncClient(
            base_url=api,
            headers=headers,
            verify=str(ca_file) if ca_file.exists() else True,
            timeout=20,
            transport=transport,
        )

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()

    async def _call(self, method: str, path: str, **kw: Any) -> Any:
        """Call the Kubernetes API and return its JSON. A missing object on GET or
        DELETE is None; other errors raise KubeError.
        """
        if not self.available:
            raise KubeError("Not running in Kubernetes")
        r = await self._client.request(method, path, **kw)
        if r.status_code == 404 and method in {"GET", "DELETE"}:
            return None
        if r.status_code >= 400:
            raise KubeError(f"Kubernetes refused {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content else None

    def _ns(self, kind_path: str) -> str:
        """An API path with this namespace filled in."""
        return kind_path.format(ns=self.namespace)

    # ---- generic
    async def apply(self, obj: dict[str, Any]) -> None:
        """Server-side apply."""
        kind = obj["kind"]
        name = obj["metadata"]["name"]
        path = {
            "Deployment": "/apis/apps/v1/namespaces/{ns}/deployments/",
            "Service": "/api/v1/namespaces/{ns}/services/",
            "PersistentVolumeClaim": "/api/v1/namespaces/{ns}/persistentvolumeclaims/",
            "ConfigMap": "/api/v1/namespaces/{ns}/configmaps/",
            "Secret": "/api/v1/namespaces/{ns}/secrets/",
        }[kind]
        await self._call(
            "PATCH",
            self._ns(path) + name,
            params={"fieldManager": "posterra-platform-api", "force": "true"},
            json=obj,
            headers={"Content-Type": "application/apply-patch+yaml"},
        )

    async def delete(self, kind: str, name: str) -> None:
        """Delete a Deployment, Service or PersistentVolumeClaim by name (in the
        background).
        """
        path = {
            "Deployment": "/apis/apps/v1/namespaces/{ns}/deployments/",
            "Service": "/api/v1/namespaces/{ns}/services/",
            "PersistentVolumeClaim": "/api/v1/namespaces/{ns}/persistentvolumeclaims/",
        }[kind]
        await self._call("DELETE", self._ns(path) + name, params={"propagationPolicy": "Background"})

    async def get_deployment(self, name: str) -> dict[str, Any] | None:
        """A Deployment by name, or None."""
        return await self._call("GET", self._ns("/apis/apps/v1/namespaces/{ns}/deployments/") + name)

    async def restart(self, name: str, reason: str) -> None:
        """Roll a Deployment's pods by changing a pod template annotation."""
        await self._call(
            "PATCH",
            self._ns("/apis/apps/v1/namespaces/{ns}/deployments/") + name,
            json={"spec": {"template": {"metadata": {"annotations": {"posterra.dev/restart-reason": reason}}}}},
            headers={"Content-Type": "application/strategic-merge-patch+json"},
        )

    async def rollout_restart(self, kind: str, name: str, at: str) -> None:
        """Rolling restart of a Deployment or StatefulSet, as `kubectl rollout
        restart` does: a new pod template annotation makes the controller
        replace every pod in its usual order."""
        path = {
            "Deployment": "/apis/apps/v1/namespaces/{ns}/deployments/",
            "StatefulSet": "/apis/apps/v1/namespaces/{ns}/statefulsets/",
        }[kind]
        await self._call(
            "PATCH",
            self._ns(path) + name,
            json={"spec": {"template": {"metadata": {"annotations": {RESTARTED_AT: at}}}}},
            headers={"Content-Type": "application/strategic-merge-patch+json"},
        )

    async def scale(self, name: str, replicas: int) -> None:
        """Set a Deployment's replicas, for example 0 to stop a model server."""
        await self._call(
            "PATCH",
            self._ns("/apis/apps/v1/namespaces/{ns}/deployments/") + name + "/scale",
            json={"spec": {"replicas": replicas}},
            headers={"Content-Type": "application/merge-patch+json"},
        )

    async def pods(self, selector: str | None = None) -> list[dict[str, Any]]:
        """Pods in the namespace, optionally by label selector."""
        params = {"labelSelector": selector} if selector else None
        data = await self._call("GET", self._ns("/api/v1/namespaces/{ns}/pods"), params=params)
        return (data or {}).get("items") or []

    async def events(self, name: str) -> list[dict[str, Any]]:
        """Events about one object, for explaining why a pod isn't ready."""
        data = await self._call(
            "GET",
            self._ns("/api/v1/namespaces/{ns}/events"),
            params={"fieldSelector": f"involvedObject.name={name}"},
        )
        return (data or {}).get("items") or []

    async def namespace_events(self) -> list[dict[str, Any]]:
        """Every event in the namespace."""
        data = await self._call("GET", self._ns("/api/v1/namespaces/{ns}/events"))
        return (data or {}).get("items") or []

    async def deployments(self) -> list[dict[str, Any]]:
        """Deployments in the namespace."""
        data = await self._call("GET", self._ns("/apis/apps/v1/namespaces/{ns}/deployments"))
        return (data or {}).get("items") or []

    async def statefulsets(self) -> list[dict[str, Any]]:
        """StatefulSets in the namespace."""
        data = await self._call("GET", self._ns("/apis/apps/v1/namespaces/{ns}/statefulsets"))
        return (data or {}).get("items") or []

    async def nodes(self) -> list[dict[str, Any]]:
        """The cluster's nodes."""
        data = await self._call("GET", "/api/v1/nodes")
        return (data or {}).get("items") or []

    async def node_metrics(self) -> list[dict[str, Any]]:
        """Node CPU and memory from metrics-server, or an empty list without it."""
        try:
            data = await self._call("GET", "/apis/metrics.k8s.io/v1beta1/nodes")
        except KubeError:
            return []
        return (data or {}).get("items") or []

    async def pod_metrics(self) -> list[dict[str, Any]]:
        """Pod CPU and memory from metrics-server, or an empty list without it."""
        try:
            data = await self._call("GET", self._ns("/apis/metrics.k8s.io/v1beta1/namespaces/{ns}/pods"))
        except KubeError:
            return []
        return (data or {}).get("items") or []


# vLLM's own metrics, scraped by the OpenTelemetry Collector (pod annotations)
VLLM_SCRAPE = {"prometheus.io/scrape": "true", "prometheus.io/port": "8000", "prometheus.io/path": "/metrics"}


def vllm_manifests(
    *,
    release: str,
    model_id: str,
    source: str,
    served_name: str,
    image: str,
    settings: dict[str, Any],
    runtime_class: str = "",
    storage_class: str = "",
    cache_size: str = "100Gi",
    gpu_resource: str = "nvidia.com/gpu",
) -> list[dict[str, Any]]:
    """Deployment, Service and cache PVC for one model on vLLM."""
    name = f"{release}-vllm-{slug(served_name, 30)}-{model_id[:6]}"
    labels = {
        "app.kubernetes.io/name": "posterra",
        "app.kubernetes.io/instance": release,
        "app.kubernetes.io/component": "vllm-model",
        MANAGED_LABEL: MANAGED_VALUE,
        MODEL_LABEL: model_id,
    }
    selector = {"app.kubernetes.io/component": "vllm-model", MODEL_LABEL: model_id}
    args = ["--model", source, "--served-model-name", served_name, "--port", "8000"]
    if settings.get("gpu_memory_utilization"):
        args += ["--gpu-memory-utilization", str(settings["gpu_memory_utilization"])]
    if settings.get("max_model_len"):
        args += ["--max-model-len", str(int(settings["max_model_len"]))]
    if settings.get("quantization"):
        args += ["--quantization", str(settings["quantization"])]
    if settings.get("tool_parser"):
        args += ["--enable-auto-tool-choice", "--tool-call-parser", str(settings["tool_parser"])]
    args += [str(a) for a in settings.get("extra_args") or []]
    gpus = int(settings.get("gpus", 1))
    memory_limit = settings.get("memory_limit") or "64Gi"
    pvc = {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {"name": f"{release}-model-cache", "labels": {**labels, MODEL_LABEL: "shared"}},
        "spec": {
            "accessModes": ["ReadWriteOnce"],
            "resources": {"requests": {"storage": cache_size}},
            **({"storageClassName": storage_class} if storage_class else {}),
        },
    }
    resources: dict[str, Any] = {"requests": {"cpu": "1", "memory": "8Gi"}, "limits": {"memory": memory_limit}}
    if gpus > 0:
        resources["limits"][gpu_resource] = gpus
    pod_spec: dict[str, Any] = {
        "securityContext": {"seccompProfile": {"type": "RuntimeDefault"}},
        "containers": [
            {
                "name": "vllm",
                "image": image,
                "args": args,
                "env": [
                    {"name": "HF_HOME", "value": "/models/hf"},
                    {
                        "name": "HF_TOKEN",
                        "valueFrom": {
                            "secretKeyRef": {"name": f"{release}-secrets", "key": "hf-token", "optional": True}
                        },
                    },
                ],
                "ports": [{"name": "http", "containerPort": 8000}],
                "startupProbe": {
                    "httpGet": {"path": "/health", "port": "http"},
                    "periodSeconds": 10,
                    "failureThreshold": 360,
                },
                "readinessProbe": {"httpGet": {"path": "/health", "port": "http"}, "periodSeconds": 10},
                "resources": resources,
                "securityContext": {"allowPrivilegeEscalation": False},
                "volumeMounts": [{"name": "cache", "mountPath": "/models"}, {"name": "shm", "mountPath": "/dev/shm"}],
            }
        ],
        "volumes": [
            {"name": "cache", "persistentVolumeClaim": {"claimName": f"{release}-model-cache"}},
            {"name": "shm", "emptyDir": {"medium": "Memory", "sizeLimit": "8Gi"}},
        ],
    }
    if runtime_class:
        pod_spec["runtimeClassName"] = runtime_class
    deployment = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "labels": labels},
        "spec": {
            "replicas": 1,
            "strategy": {"type": "Recreate"},
            "selector": {"matchLabels": selector},
            "template": {"metadata": {"labels": labels, "annotations": VLLM_SCRAPE}, "spec": pod_spec},
        },
    }
    service = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": name, "labels": labels},
        "spec": {"selector": selector, "ports": [{"name": "http", "port": 8000, "targetPort": "http"}]},
    }
    return [pvc, deployment, service]


def vllm_name(release: str, model_id: str, served_name: str) -> str:
    """The Deployment name for a vLLM model server Posterra runs: release, served model
    name and the model id's start.
    """
    return f"{release}-vllm-{slug(served_name, 30)}-{model_id[:6]}"
