# Phased MVP plan

**Status:** Draft for review · **Last updated:** 2026-11-29 (rev 2)

This plan delivers the architecture in [architecture.md](architecture.md) in six phases. It starts as a **local proof of concept on Kubernetes** with local sign-in and local models, and grows into an enterprise deployment on AKS (or any cluster) without changing the architecture.

Each phase ends with something usable and a clear exit check. Durations are rough estimates for a small team (2–3 engineers plus part-time design and security review) and will be refined after Phase 0.

| Phase | Theme | Rough duration | Outcome |
|---|---|---|---|
| 0 | Local Kubernetes foundations | 1–2 weeks | Whole stack installs on a laptop with one command, local sign-in, local model. |
| 1 | **MVP / POC**: builder + gateway + admin console, all local | 6–8 weeks | A person builds and publishes governed agents on their own machine; every model call goes through the gateway; the whole stack is run from one admin console. |
| 2 | Governance, integrations, Entra ID | 4–6 weeks | Approvals, connectors, secrets, sandboxing, audit; Entra ID sign-in works. |
| 3 | Enterprise deployment on AKS | 2–4 weeks | Same chart runs on AKS with the `enterprise` profile, GPU vLLM, managed data options. |
| 4 | React portal shell | 6–8 weeks | Branded portal with catalogs, marketplace, dashboards; Langflow canvas embedded. |
| 5 | Multi-agent ecosystems + frontier models | 6–8 weeks | Durable agent teams on LangGraph, frontier providers behind the same aliases, evals. |

---

## Phase 0: Local Kubernetes foundations

**Goal:** a reproducible, portable stack that runs on one machine.

- [ ] Repo structure as in architecture §7.6; CI (lint, tests, Trivy image scan), branch protection.
- [ ] `deploy/local/`: one-command bootstrap script (`./bootstrap.sh`) that installs **k3s on the DGX Spark** with the NVIDIA Container Toolkit and device plugin, then installs the chart. A k3d variant for laptops is documented as an alternative.
- [ ] Verify every chart image has a working `linux/arm64` build on the Spark; build our own images multi-arch.
- [ ] Helm umbrella chart `deploy/helm/posterra` with `values-personal.yaml`: ingress-nginx, Keycloak, oauth2-proxy, PostgreSQL (CloudNativePG), Redis, MinIO, Langflow (pinned), LiteLLM, Langfuse.
- [ ] Keycloak realm with local user accounts and the five platform roles; Entra ID left as a documented, disabled identity provider.
- [ ] Models: **vLLM** (NVIDIA's arm64/Blackwell build) and **Ollama** as GPU pods on the Spark, both behind LiteLLM. Set a unified-memory budget (vLLM `--gpu-memory-utilization` plus pod limits) so models and platform services fit in 128 GB.
- [ ] Pick starter models after a short tool-calling and speed test (candidates in architecture §4.5): `agent-reasoning` (e.g. gpt-oss-120b), `agent-default` (e.g. Qwen3-30B-A3B or gpt-oss-20b), `agent-fast` (4–8B), `embed-default`.
- [ ] LiteLLM open source features only, no enterprise license key; secrets generated at install as Kubernetes Secrets.
- [ ] Multi-arch images (amd64 + arm64) so Apple Silicon works.
- [ ] CI job that spins up k3d and runs a smoke test on every PR.
- [ ] ADRs accepted for builder, frontend, integration layer and portable deployment.

**Exit check:** on the DGX Spark, `./bootstrap.sh` brings up the stack with models on the GPU; the user signs in with a local Keycloak account, builds a Langflow flow that calls `agent-default` through LiteLLM, and sees the call in Langfuse. No cloud account is needed.

---

## Phase 1: MVP / POC (builder + gateway + admin console, all local)

**Goal:** the smallest product a citizen developer can actually use safely, entirely on their own machine.

**Builder**
- [x] Themed Langflow (overlay on the stock image, ADR-0006): logo, colors, fonts, product name, single sign-in, starter templates.
- [x] `posterra-components` v0.1: `Posterra Model`, `Posterra Knowledge`, `Posterra Agent Call`.
- [x] Hide raw provider components and custom-code editing (Langflow catalog policy, managed from the console).
- [x] 5–10 starter templates tuned for small local models (FAQ bot over documents, email triage, research assistant, data Q&A, agent-as-tool team).

**Gateway**
- [x] Per-agent virtual keys created automatically when an agent is published (script or minimal Platform API endpoint).
- [x] Model aliases with a local fallback chain (for example `agent-default` on vLLM → a smaller model on Ollama).
- [x] Budgets (tokens) and rate limits per agent key and per workspace.
- [ ] Usage per agent visible in Langfuse.

**Admin console v1 (first piece of the Posterra UI)**
- [x] Platform API with admin adapters for LiteLLM, vLLM, Ollama and Keycloak, storing desired state and writing an audit log.
- [x] Posterra Admin Console (React + TypeScript, Platform admin role only) with:
  - **Models:** pick a Hugging Face or Ollama model, deploy or remove it on vLLM or Ollama, see its status and memory use.
  - **Gateway:** model aliases, fallback chains, agent keys, budgets, spend per agent.
  - **Users:** local users, groups and role mapping in Keycloak.
  - **Health:** status of every component and GPU/memory use on the Spark.
- [ ] Native admin UIs (LiteLLM, Keycloak, Langflow admin) made internal-only, kept for break-glass.

**Publishing**
- [x] Publish an agent as a REST endpoint (Langflow flow API) secured with an API key.
- [x] Embeddable chat widget for a published agent (embed code shown on publish).
- [x] Basic workspaces (one per team) mapped from Keycloak groups.

**Exit check (demo script, all on one machine; step by step in [demo-phase1.md](runbooks/demo-phase1.md)):**
1. A builder signs in with a local account and sees only approved components.
2. They build a document Q&A agent from a template in under 30 minutes, without code.
3. They publish it; it receives its own gateway key automatically.
4. From the Posterra Admin Console only, an admin deploys a new model on vLLM and switches `agent-default` to it. The agent keeps working with no change, and the admin never opens the LiteLLM, vLLM or Keycloak tools directly.
5. The primary model server is stopped; the fallback serves the request.
6. Usage and traces for that agent are visible per key.

---

## Phase 2: Governance, integrations, Entra ID

**Goal:** safe enough for a pilot group of real business users.

- [ ] **Entra ID sign-in:** Entra ID added as an OIDC identity provider in Keycloak, Entra groups mapped to platform roles, local accounts kept for break-glass admin. Tested against a test Entra tenant.
- [x] Connector Hub ([ADR-0008](adr/0008-connector-hub.md)): first connectors are Entra ID (Graph), ServiceNow, Workday, Salesforce, any REST API and any MCP server. Admins set them up on the console's Connections page. A mock of the four systems is included for demos and CI.
- [x] Connections exposed as MCP servers and through the `Posterra Connector` component in Studio (IT help desk template).
- [ ] More connectors as pilots ask for them (for example Teams/Outlook mail through Graph, Jira, SQL), and acting as the signed-in user (on-behalf-of) where systems support it.
- [ ] Secrets: External Secrets Operator with OpenBao (self-hosted) or Azure Key Vault; rotation runbook.
- [ ] Platform API v1: workspaces, catalogs (models, components, tools, knowledge), agent lifecycle (draft → submitted → approved → published → retired), versioning.
- [ ] Reviewer approval flow with an automatic "what does this agent touch" summary.
- [ ] OPA policies: role × model alias × data classification × tool.
- [ ] Code sandbox for any code-execution tool (restricted pods locally, gVisor where available).
- [x] NetworkPolicy so only the gateway reaches in-cluster model servers (`templates/networkpolicy.yaml`).
- [ ] Egress NetworkPolicy so only the Connector Hub reaches SaaS.
- [ ] Audit log with SIEM export.
- [ ] Admin console v2: Entra ID setup wizard (done, on the Connections page), connections (done), component catalog and templates (Langflow), policy forms that generate OPA rules, secrets rotation, drift view (desired vs. actual state).

**Exit check:** a pilot user signs in with their Entra ID account and publishes an agent that reads tickets from a connected system and drafts replies, after reviewer approval, with every model call, tool call and admin action in the audit trail, and no path from an agent to a model server or SaaS API that bypasses the platform.

---

## Phase 3: Enterprise deployment on AKS

**Goal:** prove the same product runs on enterprise Kubernetes with no architecture change.

- [ ] `values-enterprise.yaml`: HA replicas, HPA, pod disruption budgets, resource requests.
- [ ] Terraform or Bicep in `deploy/infra/azure/`: AKS (system, workload, GPU and sandboxed node pools), ACR, Key Vault, optional Azure Database for PostgreSQL and Azure Cache for Redis, Blob Storage.
- [ ] Azure Workload Identity for Key Vault and Blob access; no static cloud credentials.
- [ ] vLLM on the GPU node pool serving the approved open models; Ollama optional.
- [ ] Admin console works unchanged on AKS (model deployments land on the GPU node pool); cluster-level settings shown read-only.
- [ ] cert-manager with a real CA, private cluster and private endpoints as hardening options.
- [ ] GitOps with Argo CD or Flux.
- [ ] Security review and penetration test of the AKS environment.
- [ ] Portability check: install the enterprise profile on a second, non-Azure cluster (for example k3s or EKS) to confirm nothing Azure-specific leaked in.

**Exit check:** the pilot from Phase 2 is moved from a local cluster to AKS by changing values and infrastructure only, with no code changes, and survives a node failure.

---

## Phase 4: React portal shell

**Goal:** a cohesive, branded product rather than a themed tool.

- [ ] React + TypeScript portal (Vite), design system matching the chosen theme.
- [ ] Home, agent catalog and marketplace, "my agents", request access to a model or tool.
- [x] Approvals inbox for reviewers ([Approvals](approvals.md)).
- [ ] Usage and cost dashboards per user, workspace and agent (from LiteLLM and Langfuse data).
- [ ] Langflow canvas embedded on the same domain with the same sign-in session.
- [ ] Admin console folded into the portal's design system and navigation; usage, cost and trace dashboards (Langfuse, Grafana) embedded in it; upgrade view showing component versions.
- [ ] Decision point: keep the embedded canvas or start our own React Flow canvas on Langflow's flow JSON (see ADR-0002).

**Exit check:** neither a builder nor an admin needs to open a raw Langflow, LiteLLM, vLLM, Ollama, Keycloak or Langfuse screen to do their job.

---

## Phase 5: Multi-agent ecosystems + frontier models

**Goal:** production-grade agent teams, with frontier models available where policy allows.

- [ ] LangGraph runtime service (FastAPI + LangGraph, PostgreSQL checkpointer).
- [ ] "Team" nodes on the canvas (supervisor, worker, router, human approval) compiled into LangGraph graphs.
- [ ] Long-running and resumable runs, human-in-the-loop approvals in the portal.
- [ ] Agent-to-agent interoperability: agents published as MCP servers; evaluate A2A protocol support.
- [x] Frontier and cloud providers connected from the console (provider catalog, encrypted credentials, test connection, model discovery, aliases with fallbacks). Delivered early, see [ADR-0007](adr/0007-cloud-providers-and-key-management.md).
- [ ] PII redaction and data-classification policy for cloud providers: Restricted data stays on local models.
- [ ] Model catalog with license and data-classification metadata for Hugging Face models.
- [ ] Evaluation: test datasets per agent in Langfuse, regression evals required before re-publishing.

**Exit check:** a supervisor agent coordinates three worker agents on a multi-step business process with one human approval step, survives a pod restart mid-run, and moves between a local model and a frontier model by changing an alias.

---

## Cross-cutting work (every phase)

- Keep the `personal` profile working: the k3d smoke test runs on every PR.
- Upstream tracking: monthly Langflow and LiteLLM upgrade, immediate upgrade for security advisories.
- Documentation for builders (how-to guides, template gallery) and for admins (runbooks, install guides for local and AKS).
- Cost tracking of the platform itself (GPU, and provider spend once frontier models are added).

## Backlog (To Do later)

- [ ] **LiteLLM enterprise features.** All phases use only LiteLLM's open source (MIT) features. Once the platform is in production use, evaluate an enterprise license for:
  - SSO on the LiteLLM admin UI (replacing the internal-only oauth2-proxy setup)
  - Built-in audit logs for key, team and model changes
  - Enterprise guardrail integrations and secret-detection hooks
  - Advanced team/org management, per-team logging destinations and spend reporting
  - Key rotation (`/key/regenerate`) and secret manager integrations. Today the Platform API does rotation itself, and provider credentials are encrypted in its database ([ADR-0007](adr/0007-cloud-providers-and-key-management.md)).
  - Enterprise support and SLA

  Decide based on what our own Platform API and portal already cover, cost, and how many admins need direct gateway access.

- [ ] **Provider credentials from Key Vault / OpenBao.** For the enterprise profile, read cloud provider credentials through External Secrets instead of storing them (encrypted) in the Platform API database.
- [ ] **Self-service keys.** Let builders see and rotate their own keys in the portal, within limits an admin sets.

## Immediate next steps

1. Start Phase 0 on the DGX Spark: k3s with GPU support, Helm umbrella chart and Keycloak realm.
2. Run the starter-model test on the Spark and lock the aliases.
3. Pick the Langflow release to pin and set up the fork.
