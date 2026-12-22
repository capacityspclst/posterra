"""Posterra's services as the Health page shows them, and the rules for restarting one.

A service is one Deployment or StatefulSet of this Posterra release (plus any
health target with no workload in the cluster, such as an Ollama on the host).
Its status combines the workload's ready pods, an in-progress rollout and the
service's own health endpoint.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .adapters.kube import MODEL_LABEL, RESTARTED_AT

INSTANCE_LABEL = "app.kubernetes.io/instance"
COMPONENT_LABEL = "app.kubernetes.io/component"
# A restart asked for within this many seconds is refused (double clicks,
# two admins at once).
RESTART_COOLDOWN_S = 60


@dataclass(frozen=True)
class Info:
    """What a service is for and what restarting it does, in plain words for the Health
    page.
    """

    name: str
    role: str
    impact: str


# What each component is for, and what people notice while it restarts.
COMPONENTS: dict[str, Info] = {
    "platform-api": Info(
        "Console and Platform API",
        "This console, agent publishing and the admin API.",
        "This console is unavailable for a few seconds, then reloads.",
    ),
    "litellm": Info(
        "Gateway (LiteLLM)",
        "Routes every model call, with keys, budgets and fallbacks.",
        "Model calls from agents fail for a few seconds while it restarts.",
    ),
    "litellm-setup": Info("Gateway setup", "Prepares the gateway database.", "No effect on running agents."),
    "langflow": Info(
        "Studio (Langflow)",
        "The visual builder and the runtime for published agents.",
        "Studio and running agents are unavailable for up to a minute. Unsaved canvas edits are lost.",
    ),
    "keycloak": Info(
        "Sign-in (Keycloak)",
        "Sign-in, roles and Entra ID federation.",
        "New sign-ins wait until it is back. People already signed in stay signed in.",
    ),
    "postgres": Info(
        "Database (PostgreSQL)",
        "Stores agents, keys, connections, audit and the gateway's data.",
        "Every Posterra service pauses until the database is back, usually under a minute.",
    ),
    "valkey": Info(
        "Cache (Valkey)",
        "Gateway rate limits and Langfuse queues.",
        "Rate-limit counters reset. Trace ingestion pauses briefly.",
    ),
    "connectors": Info(
        "Connector Hub",
        "Governed tools and MCP servers for business systems.",
        "Agent tool calls to business systems fail until it is back.",
    ),
    "mock-saas": Info("Demo systems", "Mock ServiceNow, Workday and Salesforce for demos.", "Demo data resets."),
    "ollama": Info(
        "Ollama",
        "Serves local open models.",
        "Models are unloaded. The first call afterwards is slow while they load again.",
    ),
    "vllm": Info("vLLM", "Serves local open models on the GPU.", "Model calls fail until the model has loaded again."),
    "vllm-model": Info(
        "Model on vLLM",
        "A model deployed from the Models page.",
        "Calls to this model fail until it has loaded again, which can take several minutes.",
    ),
    "langfuse-web": Info(
        "Traces (Langfuse)", "Agent traces and prompt history.", "The traces UI is unavailable briefly."
    ),
    "langfuse-worker": Info(
        "Traces worker (Langfuse)", "Processes incoming traces.", "Traces arrive a little late; none are lost."
    ),
    "clickhouse": Info(
        "Trace store (ClickHouse)", "Stores Langfuse traces.", "Trace ingestion and the traces UI pause briefly."
    ),
    "s3": Info("Object store", "Stores Langfuse events and media.", "Trace ingestion pauses briefly."),
    "otel-collector": Info(
        "Telemetry (OpenTelemetry Collector)",
        "Receives traces, metrics and logs and sends them to every destination.",
        "Telemetry sent during the restart may be dropped unless the persistent queue is on.",
    ),
    "prometheus": Info("Metrics (Prometheus)", "Stores metrics and evaluates alerts.", "A short gap in metrics."),
    "grafana": Info("Dashboards (Grafana)", "Dashboards for metrics, logs and traces.", "Dashboards reload."),
    "loki": Info("Logs (Loki)", "Stores logs.", "A short gap in logs."),
    "tempo": Info("Traces (Tempo)", "Stores OpenTelemetry traces.", "A short gap in traces."),
    "alertmanager": Info(
        "Alerts (Alertmanager)", "Groups and routes alerts.", "Alerts raised during the restart arrive late."
    ),
}

# Health targets from older charts carry no component: match them by kind.
_KIND_COMPONENT = {
    "litellm": "litellm",
    "langflow": "langflow",
    "keycloak": "keycloak",
    "langfuse": "langfuse-web",
    "ollama": "ollama",
    "vllm": "vllm",
}


def info(component: str) -> Info:
    """The description of a service by its component name. Sign-in proxies are named
    after their app; unknown services get a plain default.
    """
    if component in COMPONENTS:
        return COMPONENTS[component]
    if component.startswith("oauth2-proxy"):
        return Info(
            "Sign-in proxy" + (f" ({component.removeprefix('oauth2-proxy-')})" if component != "oauth2-proxy" else ""),
            "Checks sign-in in front of a Posterra web app.",
            "People using that app see a short error and need to reload.",
        )
    return Info(component, "", "Its pods are replaced one by one.")


def _parse_time(value: str | None) -> datetime | None:
    """A datetime from an ISO string, or None."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def rolling_out(w: dict[str, Any]) -> bool:
    """A restart or upgrade is still replacing pods."""
    meta, spec, st = w["metadata"], w.get("spec", {}), w.get("status", {}) or {}
    want = spec.get("replicas", 1)
    if (st.get("observedGeneration") or 0) < (meta.get("generation") or 0):
        return True
    if w.get("kind") == "StatefulSet" and st.get("updateRevision") and st.get("currentRevision"):
        if st["updateRevision"] != st["currentRevision"]:
            return True
    updated = st.get("updatedReplicas") or 0
    return want > 0 and (updated < want or (st.get("replicas") or 0) > updated)


def restarted_at(w: dict[str, Any]) -> str:
    """When the console last restarted this workload, from its pod template annotation."""
    ann = (w.get("spec", {}).get("template", {}).get("metadata") or {}).get("annotations") or {}
    return ann.get(RESTARTED_AT, "")


def pod_belongs(pod: dict[str, Any], w: dict[str, Any]) -> bool:
    """Pods selected by the workload's selector."""
    want = (w.get("spec", {}).get("selector") or {}).get("matchLabels") or {}
    labels = pod["metadata"].get("labels") or {}
    return bool(want) and all(labels.get(k) == v for k, v in want.items())


def status_of(ready: int, desired: int, rolling: bool, probe: dict[str, Any] | None) -> str:
    """stopped, restarting, down, degraded or healthy, from the replica counts and the
    health probe.
    """
    if desired == 0:
        return "stopped"
    if rolling:
        return "restarting"
    if ready == 0:
        return "down"
    if ready < desired or (probe and probe["status"] != "up"):
        return "degraded"
    return "healthy"


def build(
    workloads: list[dict[str, Any]],
    pods: list[dict[str, Any]],
    probes: list[dict[str, Any]],
    *,
    release: str,
    protected: set[str],
    actions_enabled: bool,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """One entry per workload of this release, plus health targets that have none.

    `pods` are the Health page's pod views (with `labels`)."""
    now = now or datetime.now(UTC)
    by_component = {p.get("component") or _KIND_COMPONENT.get(p.get("kind", ""), ""): p for p in probes}
    used: set[str] = set()
    out: list[dict[str, Any]] = []
    for w in workloads:
        meta = w["metadata"]
        labels = meta.get("labels") or {}
        if labels.get(INSTANCE_LABEL) != release:
            continue
        comp = labels.get(COMPONENT_LABEL, meta["name"])
        i = info(comp)
        desired = w.get("spec", {}).get("replicas", 1)
        ready = (w.get("status") or {}).get("readyReplicas") or 0
        probe = by_component.get(comp)
        if probe:
            used.add(comp)
        rolling = rolling_out(w)
        mine = [p for p in pods if pod_belongs({"metadata": {"labels": p.get("labels", {})}}, w)]
        image = ((w["spec"]["template"]["spec"].get("containers") or [{}])[0]).get("image", "")
        last = restarted_at(w)
        name = i.name
        if comp == "vllm-model":
            served = next((a for a in _args(w) if a), "")
            name = f"Model: {served}" if served else name
        status = status_of(ready, desired, rolling, probe)
        restart = _restart_allowed(comp, desired, rolling, last, protected, actions_enabled, now)
        out.append(
            {
                "id": meta["name"],
                "component": comp,
                "name": name,
                "role": i.role,
                "impact": i.impact,
                "kind": w.get("kind", "Deployment"),
                "status": status,
                "ready": ready,
                "desired": desired,
                "image": image,
                "version": image.rsplit(":", 1)[-1] if ":" in image.rsplit("/", 1)[-1] else "",
                "probe": _probe_view(probe),
                "pods": [{k: v for k, v in p.items() if k != "labels"} for p in mine],
                "restarts": sum(p.get("restarts", 0) for p in mine),
                "memory_bytes": sum(p.get("memory_bytes") or 0 for p in mine) or None,
                "reason": next((p["reason"] for p in mine if p.get("reason")), ""),
                "restarted_at": last,
                "model_id": labels.get(MODEL_LABEL, ""),
                "actions": {"restart": restart},
            }
        )
    for p in probes:
        comp = p.get("component") or _KIND_COMPONENT.get(p.get("kind", ""), "")
        if comp in used:
            continue
        i = info(comp) if comp else Info(p["name"], "", "")
        out.append(
            {
                "id": f"external:{comp or p['name']}",
                "component": comp,
                "name": p["name"],
                "role": i.role,
                "impact": "",
                "kind": "External",
                "status": "healthy" if p["status"] == "up" else "down",
                "ready": None,
                "desired": None,
                "image": "",
                "version": p.get("detail", "").removeprefix("Ollama ") if p.get("kind") == "ollama" else "",
                "probe": _probe_view(p),
                "pods": [],
                "restarts": 0,
                "memory_bytes": None,
                "reason": "",
                "restarted_at": "",
                "model_id": "",
                "actions": {
                    "restart": {
                        "allowed": False,
                        "why": "Runs outside this Kubernetes namespace, so Posterra can't restart it.",
                        "code": 403,
                    }
                },
            }
        )
    order = {"down": 0, "degraded": 1, "restarting": 2, "healthy": 3, "stopped": 4}
    return sorted(out, key=lambda s: (order.get(s["status"], 5), s["name"].lower()))


def _args(w: dict[str, Any]) -> list[str]:
    """The model names a model server deployment serves, from its --served-model-name
    arguments.
    """
    args = ((w["spec"]["template"]["spec"].get("containers") or [{}])[0]).get("args") or []
    return [args[i + 1] for i, a in enumerate(args[:-1]) if a == "--served-model-name"]


def _probe_view(p: dict[str, Any] | None) -> dict[str, Any] | None:
    """The health probe result as the Health page shows it."""
    if not p:
        return None
    return {"status": p["status"], "latency_ms": p.get("latency_ms"), "detail": p.get("detail", "")}


def _restart_allowed(
    comp: str,
    desired: int,
    rolling: bool,
    last: str,
    protected: set[str],
    actions_enabled: bool,
    now: datetime,
) -> dict[str, Any]:
    # `code`: the HTTP status for a refusal. 403 = never allowed here,
    # 409 = not right now.
    """Whether the console may restart this service now, and if not why, with the HTTP
    status to answer with.
    """

    def no(why: str, code: int) -> dict[str, Any]:
        """A refusal with its reason and status code."""
        return {"allowed": False, "why": why, "code": code}

    if not actions_enabled:
        return no("Service actions are turned off for this installation.", 403)
    if comp in protected:
        return no("Protected: this installation doesn't allow restarting it from the console.", 403)
    if desired == 0:
        return no("It is stopped (no replicas).", 409)
    if rolling:
        return no("It is already restarting.", 409)
    at = _parse_time(last)
    if at and (now - at).total_seconds() < RESTART_COOLDOWN_S:
        return no("It was restarted less than a minute ago.", 409)
    return {"allowed": True, "why": "", "code": 200}


def can_restart(w: dict[str, Any], *, release: str, protected: set[str], actions_enabled: bool) -> dict[str, Any]:
    """The restart rule for one workload, checked again when the restart is asked for."""
    labels = w["metadata"].get("labels") or {}
    if labels.get(INSTANCE_LABEL) != release:
        return {"allowed": False, "why": "Not part of this Posterra installation.", "code": 403}
    return _restart_allowed(
        labels.get(COMPONENT_LABEL, w["metadata"]["name"]),
        w.get("spec", {}).get("replicas", 1),
        rolling_out(w),
        restarted_at(w),
        protected,
        actions_enabled,
        datetime.now(UTC),
    )
