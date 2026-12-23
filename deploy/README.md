# Deploying Posterra

Posterra installs with one Helm chart (`deploy/helm/posterra`) on any Kubernetes cluster. This page is the reference. For a step-by-step walkthrough, see the [installation guide](../docs/install/README.md).

Profiles are values files, not forks:

| Profile | File(s) | For |
|---|---|---|
| personal | `values-personal.yaml` | One person or a small team on one machine (k3d) |
| dgx-spark | `values-personal.yaml` + `values-dgx-spark.yaml` | NVIDIA DGX Spark: bigger local models on the host GPU |
| dgx-spark-shared | `values-personal.yaml` + `values-dgx-spark-shared.yaml` | DGX Spark whose GPU already runs a vLLM server: Posterra shares it (k3d, no sudo) |
| enterprise | `values-enterprise.yaml` | AKS or any other cluster: TLS, Entra ID, managed data, vLLM on GPU nodes (Phase 3) |

## What it installs

A new install runs **Essentials**: Keycloak, the oauth2-proxies for the console and gateway, the Platform API with the console and the Connector Hub, LiteLLM, PostgreSQL and Valkey. Studio (`langflow.enabled`), traces (`langfuse.enabled`, with ClickHouse and SeaweedFS) and dashboards (`observability.enabled`: the OpenTelemetry Collector, Prometheus, Alertmanager, Grafana, and Loki and Tempo at the standard tier) are add-ons. Each setting is `auto` (off on a new install, kept on when upgrading an install that runs it), `true` or `false`. The DGX Spark and enterprise profiles turn on all three. See [Essentials and add-ons](../docs/install/add-ons.md).

| Component | Image | Purpose | URL (personal) |
|---|---|---|---|
| Keycloak | `keycloak/keycloak` | Sign-in for everything. Local accounts now, Entra ID later | `http://auth.posterra.localtest.me` |
| oauth2-proxy (x3) | `oauth2-proxy/oauth2-proxy` | Puts Keycloak sign-in in front of Studio, the console and the gateway admin UI | |
| Posterra Studio | `langflowai/langflow` (pinned, Posterra theme, components and templates added, ADR-0006) | Visual agent builder, single sign-in | `http://studio.posterra.localtest.me` |
| Platform API + Posterra Admin Console | `ghcr.io/capacityspclst/posterra/platform-api` (published for each release; `bootstrap.sh` builds it from your checkout) | Models, gateway, Studio catalog, users, health, audit log; agent publishing | `http://console.posterra.localtest.me` |
| LiteLLM | `litellm/litellm` (pinned, OSS features only) | AI gateway: model aliases, fallbacks, keys, spend logs | `http://gateway.posterra.localtest.me/ui` |
| Langfuse | `langfuse/langfuse`, `langfuse-worker` | Traces for every model call | `http://traces.posterra.localtest.me` |
| PostgreSQL + pgvector | `pgvector/pgvector` | Databases for Keycloak, Langflow, LiteLLM, Langfuse | |
| Valkey | `valkey/valkey` | Redis-compatible queue and cache (BSD) | |
| ClickHouse | `clickhouse/clickhouse-server` | Langfuse analytics store | |
| SeaweedFS | `chrislusf/seaweedfs` | S3-compatible storage for Langfuse (Apache-2.0) | |
| Ollama / vLLM | `ollama/ollama`, `vllm/vllm-openai`, or Ollama on the host | Local models | |

Every image is multi-arch (amd64 and arm64), so the same chart runs on an x86 laptop, Apple Silicon and a DGX Spark.

`*.localtest.me` is a public DNS name that always resolves to `127.0.0.1`, so no hosts-file edits are needed. Inside the cluster, `bootstrap.sh` adds a CoreDNS rule that sends the same names to the ingress, so pods and browsers use identical URLs (for example the Keycloak issuer).

## Quick start (laptop or workstation)

Prerequisites: Docker, [k3d](https://k3d.io), `kubectl`, `helm`, and [Ollama](https://ollama.com/download) on the host. Port 80 must be free. On a DGX Spark, see the next section instead.

```bash
./deploy/local/bootstrap.sh      # or: make up
make test                        # helm test: sign-in, builder, gateway, a real model call
```

The script detects the profile, pulls the models the profile needs into Ollama, creates the `posterra` k3d cluster, installs the chart and prints the URLs and generated passwords. Data lives in `~/.posterra/storage` and survives `make down`. `make purge` deletes it.

| Sign-in | User | Password (in the `posterra-secrets` Secret) |
|---|---|---|
| Posterra (Keycloak), platform admin | `posterra-admin` | `posterra-admin-password` |
| Posterra (Keycloak), builder | `builder` | `posterra-builder-password` |
| Studio break-glass superuser (people sign in with Posterra) | `admin` | `langflow-superuser-password` |
| Gateway admin UI break-glass (admins open it from the console's **Tools** with their Posterra sign-in) | `admin` | `litellm-master-key` |
| Keycloak admin console break-glass (`/admin`, master realm; admins use `/admin/posterra/console/` with their Posterra sign-in) | `kcadmin` | `keycloak-admin-password` |

Everything a platform admin opens from the console's **Tools** menu (Studio, the gateway admin UI, Grafana, Langfuse and Keycloak's admin console) uses their Posterra sign-in. The other passwords above are break-glass only, for when Keycloak is down. Which groups open Keycloak's admin console, and with which roles, is `keycloak.adminConsole` in the chart values. Platform admins get Keycloak's user and group roles there, not `realm-admin`: Keycloak only lets Posterra add people to a group whose roles Posterra's own service account holds. For clients and realm settings, sign in as `kcadmin`.

## DGX Spark

The Spark (Grace Blackwell GB10, arm64, 128 GB unified memory, DGX OS) is detected automatically and gets the `dgx-spark` profile. Following architecture §7.2, it runs **k3s directly on DGX OS** with GPU scheduling instead of k3d, and models run as **GPU pods**, the same way they will on an AKS GPU node pool.

```bash
git clone https://github.com/capacityspclst/posterra && cd posterra
./deploy/local/bootstrap.sh      # asks for sudo once, to install k3s
export KUBECONFIG=~/.kube/posterra-k3s.yaml
make test
```

What `bootstrap.sh` does on the Spark (via `deploy/local/k3s-gpu.sh`):

1. Installs k3s (pinned) with the NVIDIA Container Toolkit (preinstalled on DGX OS) as the default container runtime.
2. Installs the NVIDIA device plugin with time-slicing (4 slices), so the vLLM and Ollama pods can share the one GPU.
3. Installs the chart with `values-dgx-spark.yaml`. The first install downloads the models (about 80 GB), so it can take a while; follow it with `kubectl -n posterra logs -f deploy/posterra-vllm`.

Starting aliases (to be confirmed by the Phase 0 tool-calling and speed test):

| Alias | Model | Served by | Memory |
|---|---|---|---|
| `agent-default` | gpt-oss-20b | vLLM pod | ~30 GB incl. KV cache (`--gpu-memory-utilization 0.25`) |
| `agent-reasoning` | gpt-oss:120b | Ollama pod | ~65 GB when loaded |
| `agent-fast` | qwen3:8b | Ollama pod | ~6 GB |
| `embed-default` | bge-m3 | Ollama pod | ~1.2 GB |

Fallbacks: `agent-default` (vLLM) → `agent-fast` (Ollama), and `agent-reasoning` → `agent-default` → `agent-fast`. To see failover, scale vLLM down (`kubectl -n posterra scale deploy/posterra-vllm --replicas=0`) and keep calling `agent-default`.

CPU and GPU share the 128 GB, so vLLM's `--gpu-memory-utilization` and pod memory limits are set together in `values-dgx-spark.yaml`. Ollama unloads idle models after 30 minutes.

Alternatives on the Spark: `CLUSTER_TYPE=k3d` runs the laptop-style setup, with Ollama installed natively on the host (`models.ollama.mode: host`; Ollama must listen on the Docker bridge, `OLLAMA_HOST=0.0.0.0:11434`, with port 11434 firewalled from the LAN). NVIDIA's NGC vLLM build (`nvcr.io/nvidia/vllm`) can replace the upstream image via `models.vllm.cluster.image`.

### Spark that already runs a model server

If the Spark's GPU is already taken by a vLLM server in Docker (for example a gpt-oss-120b stack used by other tools), there is no room for Posterra's own GPU models. The `dgx-spark-shared` profile runs Posterra on k3d, which needs no sudo, and points the gateway at the existing server:

```bash
PROFILE=dgx-spark-shared \
K3D_NETWORK=<vllm-docker-network> \
K3D_HTTP_BIND=100.64.0.10 K3D_HTTPS=0 \
POSTERRA_BASE_DOMAIN=100-64-0-10.sslip.io \
  ./deploy/local/bootstrap.sh
```

- `K3D_NETWORK` puts the k3d node on the vLLM container's Docker network, so the gateway calls it by container name (`models.vllm.hostUrl`). Adjust the URL and the served model name in `values-dgx-spark-shared.yaml` to match your server (`curl <server>/v1/models`).
- `agent-default` and `agent-reasoning` use the existing server; `agent-fast` (qwen3:8b) and `embed-default` (bge-m3) come from an Ollama pod on the CPU, so GPU memory stays with the existing server.
- `POSTERRA_BASE_DOMAIN=<ip-with-dashes>.sslip.io` makes the URLs work from other machines (for example over Tailscale), and `K3D_HTTP_BIND` publishes port 80 on that address only, not on the LAN.
- Budget about 8 GB for the platform and 7 GB for Ollama while a model is loaded. Stop other GPU containers if `free -g` shows less available.

This profile does not exercise GPU pods; use `dgx-spark` for that once the GPU is free.

## Model aliases

Agents only ever ask for an alias. Aliases and fallbacks are values:

```yaml
models:
  aliases:
    - { name: agent-default, provider: ollama, type: chat, model: qwen2.5:7b }
  fallbacks:
    - { alias: agent-default, to: [agent-fast] }
```

Change a model with `helm upgrade` (or re-run `bootstrap.sh`); no agent changes are needed. In Langflow the gateway is pre-configured as the **OpenAI Compatible** model provider, so every Agent and Language Model component lists the aliases (`agent-default`, `agent-reasoning`, `agent-fast`) in its model picker with no setup. `POSTERRA_GATEWAY_URL` and `POSTERRA_GATEWAY_KEY` are also global variables for components that take a base URL and key. Calls appear in Langfuse and in the gateway's spend logs.

### Starter flow

Langflow opens with a ready-made flow, **Posterra starter agent**: Chat Input, an Agent with calculator and date tools, and Chat Output. Its Language Model is `agent-default` from the gateway provider, so it works on first sign-in with no setup. Open it and use the Playground. The flow lives in `deploy/helm/posterra/flows/` and is upserted into the Langflow superuser's workspace on every start; turn it off with `langflow.starterFlows=false`. It was exported from the pinned Langflow version, so re-export it when Langflow is upgraded.

Langflow refuses to send a server-provided key to a private address unless allowed, so the chart sets `LANGFLOW_PROVIDER_CREDENTIAL_ALLOWED_HOSTS` and `LANGFLOW_SSRF_ALLOWED_HOSTS` to the gateway Service.

## Other local clusters

The chart only uses standard Kubernetes APIs. Without k3d:

- **Docker Desktop / Rancher Desktop / kind:** set `models.ollama.hostUrl: http://host.docker.internal:11434`, set `ingress.className` to your controller, and make `*.posterra.localtest.me` resolve to the ingress inside the cluster (CoreDNS rewrite like `deploy/local/coredns-custom.yaml`).
- **k3s on any Linux machine with an NVIDIA GPU:** `CLUSTER_TYPE=k3s` uses `k3s-gpu.sh` as on the Spark; combine with your own model values.

## Enterprise (AKS or any cluster)

Each release publishes the chart to `oci://ghcr.io/capacityspclst/posterra/charts/posterra` and the Posterra image to `ghcr.io/capacityspclst/posterra/platform-api`, both signed; see the [Kubernetes install guide](../docs/install/kubernetes.md). `values-enterprise.yaml` is the Phase 3 starting point: TLS from cert-manager, credentials from External Secrets Operator, Entra ID in Keycloak (see [docs/runbooks/entra-id.md](../docs/runbooks/entra-id.md)), managed PostgreSQL and Redis, vLLM on a GPU node pool. Set every `CHANGE ME`. The Secret named in `secrets.existingSecret` must contain the same keys as `templates/secrets.yaml`.

Ingress: k3s ships Traefik; on AKS use the application routing add-on or any controller (ingress-nginx is retired upstream, so it is not the default).

## Known gaps

- **Gateway models belong to the console.** With the Platform API on (the default), the gateway's models and fallbacks live in its database and are managed on the console's Models and Gateway pages. `models.aliases` and `models.fallbacks` in the values only seed them on the first start; change them in the console afterwards.
- **External PostgreSQL.** Create the `posterra_platform` database and user before installing (as for the other databases); the in-cluster PostgreSQL gets them automatically.
- **Studio catalog is global.** Approved components apply to everyone in Studio, admins included (ADR-0006).
- **Realm changes after first start.** Keycloak imports the realm only when it does not exist. Later changes (for example enabling Entra ID) are made in the admin console or by re-importing; see the runbook.
- **Model servers take calls only from the gateway.** A NetworkPolicy (`networkPolicy.enabled`, on by default) lets only the gateway, the Platform API and the metrics pipeline reach in-cluster Ollama and vLLM. It needs a CNI that enforces NetworkPolicy, and it can't cover model servers on the host: firewall those to the cluster. Egress control for the Connector Hub is still to come.
- **Studio reaches only Posterra's own services.** A second NetworkPolicy (`networkPolicy.studio.enabled`, on by default) lets Studio (Langflow) pods connect only to the gateway, the Platform API, the Connector Hub, Keycloak, PostgreSQL, Langfuse, the OpenTelemetry Collector and DNS. Flows read text written by others, so nothing in a flow can reach other services in the cluster, the cloud metadata address or the internet. To allow more:
  - `networkPolicy.studio.internet: true` opens public web sites on ports 80 and 443 (IPv4); private, shared, loopback and link-local addresses stay closed. Needed only if you approve a component that fetches web pages, such as **URL**.
  - `networkPolicy.studio.extraEgress` takes more NetworkPolicy egress rules, for example an internal API's address range.
  - With an external PostgreSQL, Studio may reach any address on the database port; `networkPolicy.studio.databaseCidr` narrows that to the server.
  Connect SaaS systems through the Connector Hub instead (ADR-0008).
- **Single namespace.** Phase 0 installs everything into one namespace; the namespace split in architecture §7.4 comes with the enterprise profile.
- **Plain HTTP locally.** Fine for loopback-only `localtest.me`; turn on `global.tls` for anything shared.
