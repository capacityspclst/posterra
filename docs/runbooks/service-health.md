# Service health and restarts

The console's **Health** page shows every Posterra service with its status, and lets platform admins restart one. It replaces running `kubectl get pods` and `kubectl rollout restart` by hand.

## What the page shows

One row per Deployment or StatefulSet of this Posterra release (plus health targets that run outside the cluster, such as Ollama on the host):

| Column | Where it comes from |
|---|---|
| Status | **Down** (no ready pods), **Degraded** (fewer ready pods than wanted, or pods ready but the service's health endpoint isn't answering), **Restarting** (a restart or upgrade is replacing pods), **Stopped** (scaled to zero), **Healthy** |
| Ready | Ready pods / wanted pods |
| Response | Latency of the service's own health endpoint (`POSTERRA_HEALTH_TARGETS`) |
| Version, Memory, Restarts | Image tag, pod memory from metrics-server, container restart count |
| Last restart | When it was last restarted from the console (or `kubectl rollout restart`) |

**Details** lists the pods and the last Kubernetes events for the service (image pulls, back-offs, OOM kills, scheduling), so you can see why something is down before restarting it. **Open dashboards** goes to the Posterra overview dashboard in Grafana when the observability stack is installed.

The page refreshes every 15 seconds, and every 3 seconds while a service is restarting.

## Restarting a service

**Restart** does a rolling restart, the same as `kubectl rollout restart`: the pod template gets a new `kubectl.kubernetes.io/restartedAt` annotation and Kubernetes replaces the pods in its usual order. Services with several replicas stay up; single-replica services (most of a personal or DGX Spark install) are unavailable until the new pod is ready. The dialog says what people will notice for each service.

Safeguards:

- **Admins only.** The API requires the `posterra-platform-admin` role.
- **A reason is required** and is written to the audit log with the admin's name, the service and the outcome. Refused and failed restarts are audited too (`service.restart`, outcome `denied` or `failed`). The **Recent admin actions** card shows the latest ones, with the trace id of each request.
- **Only this release's workloads**, in Posterra's own namespace. Nothing else in the namespace or cluster can be restarted.
- **No double restarts.** A service that is already restarting, or was restarted less than a minute ago, is refused.
- **Stopped services** (zero replicas) can't be restarted.
- **Protected services.** List components to keep out of reach of the console:

  ```yaml
  platform:
    serviceActions:
      enabled: true          # false hides restart everywhere and drops the StatefulSet patch permission
      protected: [postgres]  # app.kubernetes.io/component values
  ```

Each restart is also an OpenTelemetry span (`posterra.service.restart`) and an audit log record, so with observability on it reaches Loki, Tempo and any SIEM destination.

## API

| Call | What it does |
|---|---|
| `GET /api/health` | Services (`services`), machine, pods, `recent_actions`, `service_actions` settings |
| `GET /api/health/services/{name}/events` | Recent Kubernetes events for the workload and its pods |
| `POST /api/health/services/{name}/restart` `{"reason": "..."}` | Rolling restart. 403 if protected or not part of Posterra, 409 if stopped, already restarting or just restarted |

`{name}` is the Deployment or StatefulSet name (the service's `id`).

## Permissions

The Platform API's Role already patches Deployments (for models on vLLM). With service actions on, it can also patch StatefulSets (PostgreSQL, Ollama, ClickHouse, Prometheus, Loki and the others that keep data). It reads namespace events for the Details view.
