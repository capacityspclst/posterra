# Architecture

**Status:** Draft for review · **Last updated:** 2026-11-29 (rev 2)

This document describes the target architecture of **Posterra**, a themed low-code/no-code platform for building AI agents and multi-agent systems. It is aimed at citizen developers, with the guardrails IT and security teams need.

The phased delivery plan lives in [mvp-plan.md](mvp-plan.md). Key decisions are recorded in [adr/](adr/).

---

## 1. Goals and non-goals

### Goals

1. **Citizen development.** Business users build, test and publish agents on a visual canvas without writing code.
2. **Multi-agent ecosystems.** Agents can call tools, other agents and business workflows, and can be composed into supervised teams.
3. **One AI gateway.** Every LLM call goes through a central gateway. Each agent gets one key. Models can be switched, load-balanced or failed over behind the scenes without touching the agent.
4. **Secure by default.** SSO, role-based access, approved component and tool catalogs, secrets kept out of flows, sandboxed code, full audit trail.
5. **Open source foundation.** Built on permissively licensed projects (MIT / Apache-2.0) so the platform can be themed, extended and redistributed.
6. **Local models first.** The POC runs entirely on open models served locally by Ollama or vLLM (weights from Hugging Face). Frontier models are added later through the same gateway.
7. **Portable, from laptop to enterprise.** One Kubernetes-based deployment that runs on a single machine for an individual, and on Azure Kubernetes Service (AKS) or any other cloud or on-prem cluster for an enterprise. See [ADR-0004](adr/0004-portable-kubernetes-deployment.md).
8. **One place to run it.** Admins manage models, the gateway, users, connectors and platform health from a single admin console in the Posterra UI, never component by component. See [ADR-0005](adr/0005-unified-admin-console.md).

### Non-goals (for now)

- Building our own visual canvas from scratch. We start from Langflow and only replace parts when there is a clear reason.
- Training or fine-tuning models. We consume models; fine-tuning can be added later through Hugging Face.
- A public multi-tenant SaaS. Targets are an individual on their own machine, or a single organization (one tenant, many teams/workspaces).
- Cloud-specific services as hard dependencies. Managed cloud services (for example Azure Database for PostgreSQL) are optional swaps, never requirements.

---

## 2. Technology choices

| Concern | Choice | License | Why |
|---|---|---|---|
| Visual agent builder | **Langflow** (pinned 1.x, thin fork) | MIT | Mature drag-and-drop canvas for LangChain-based agents, Python custom components, flows exposed as APIs and MCP servers. |
| Agent runtime (simple flows) | Langflow engine + **LangChain** components | MIT | What Langflow already runs. Good enough for single agents and agents-as-tools. |
| Agent runtime (durable multi-agent) | **LangGraph** library in our own runtime service | MIT | Stateful graphs, checkpointing, human-in-the-loop, supervisor/swarm patterns. We use the OSS library, not the commercial LangGraph Platform. |
| AI gateway | **LiteLLM Proxy** (open source features only to start) | MIT (core) | OpenAI-compatible API over 100+ providers, virtual keys, model aliases, fallbacks, budgets, rate limits, logging callbacks. Enterprise features are a later To Do. |
| Local model serving | **Ollama** (laptops, CPU or Apple GPU) and **vLLM** (NVIDIA GPU) | MIT (Ollama), Apache-2.0 (vLLM) | Open-weight chat and embedding models from **Hugging Face**, served locally and routed through the gateway like any other model. Frontier providers can be added later. |
| Business integrations | **Posterra Connector Hub** (our own, in the Platform API image) | Ours | Governed connections to Entra ID, ServiceNow, Workday, Salesforce, REST APIs and MCP servers, configured in the admin console and exposed to agents as tools and MCP servers. See [ADR-0008](adr/0008-connector-hub.md). |
| Identity / SSO | **Keycloak** | Apache-2.0 | Local user accounts for the POC. Federates to **Microsoft Entra ID** (or Okta, Google) over OIDC/SAML with no app changes. Groups map to platform roles. |
| Policy | **Open Policy Agent (OPA)** | Apache-2.0 | One place for "who can use which model, tool, connector, data". |
| Secrets | Kubernetes Secrets (personal profile); **OpenBao** or **Azure Key Vault** via External Secrets Operator (enterprise profile) | Apache-2.0 / MPL-2.0 | Provider keys and connector credentials never stored in flows. |
| Tracing and evals | **Langfuse** | MIT (core) | LLM traces, prompt versions, cost, evaluation datasets. LiteLLM and Langflow both integrate with it. |
| PII / content guardrails | **Microsoft Presidio** + LiteLLM guardrail hooks | MIT | Redact or block PII before it leaves for a frontier model. |
| Data stores | **PostgreSQL** (+ **pgvector**), **Redis**, S3-compatible object storage | PostgreSQL / BSD | Keep the footprint small. Qdrant can be added if vector scale demands it. |
| Portal UI (Phase 4) | **React + TypeScript** (Vite), React Flow where needed | MIT | Custom shell for catalogs, governance and dashboards that embeds the Langflow canvas. |
| Deployment | **Kubernetes + Helm everywhere**: k3d/kind or Docker Desktop locally, AKS (or EKS, GKE, on-prem) for enterprise | Apache-2.0 | One umbrella chart with `personal` and `enterprise` profiles. Langflow, LiteLLM, Keycloak and Langfuse all ship container images and Helm charts; the Platform API and Connector Hub are our own images. |

**Not chosen as core:** n8n. Its Sustainable Use License is not an open source license and restricts offering it as part of a product. It can still be used internally behind the integration layer if the organization already runs it, but the platform must not depend on it.

---

## 3. Component diagram

```mermaid
flowchart LR
    subgraph Users
        CD[Citizen developer]
        ADM[Platform admin / reviewer]
        APP[Business apps / chat channels]
    end

    subgraph Edge["Edge"]
        ING[Ingress + WAF<br/>TLS, rate limits]
        OAP[oauth2-proxy<br/>OIDC session]
    end

    subgraph Experience["Experience layer"]
        PORTAL[Posterra Portal<br/>React shell · Phase 4]
        ADMINC[Posterra Admin Console<br/>one place to run the stack · Phase 1+]
        LF_UI[Langflow canvas<br/>themed fork]
    end

    subgraph Control["Control plane"]
        KC[Keycloak<br/>SSO, groups]
        PLAT[Platform API<br/>workspaces, catalogs,<br/>publishing, approvals]
        OPA[OPA<br/>policy decisions]
        AUD[(Audit log)]
    end

    subgraph Runtime["Agent runtime"]
        LF_API[Langflow backend<br/>flow execution, flow APIs, MCP]
        LG[LangGraph runtime<br/>durable multi-agent · Phase 5]
        SBX[Code sandbox<br/>gVisor pods]
    end

    subgraph Gateway["AI gateway"]
        LLM[LiteLLM Proxy<br/>virtual keys, aliases,<br/>fallbacks, budgets]
        GR[Guardrails<br/>Presidio, moderation]
    end

    subgraph Models["Model providers"]
        OL[Ollama<br/>local, CPU / Apple GPU]
        SH[vLLM<br/>NVIDIA GPU]
        HF[Hugging Face Hub<br/>model weights]
        FM[Frontier APIs<br/>optional, later]
    end

    subgraph Integrations["Integration layer"]
        AP[Connector Hub<br/>connections as tools and MCP servers]
        SaaS[(SaaS and internal systems)]
    end

    subgraph Data["Data and observability"]
        PG[(PostgreSQL + pgvector)]
        RD[(Redis)]
        S3[(Object storage)]
        VAULT[OpenBao<br/>secrets]
        LFU[Langfuse<br/>traces, cost, evals]
        OTEL[OTel + Prometheus/Grafana]
    end

    CD --> ING
    ADM --> ING
    APP --> ING
    ING --> OAP
    OAP --> PORTAL
    OAP --> LF_UI
    ING -->|published agent APIs<br/>API key / OAuth| LF_API

    OAP -. OIDC .-> KC
    PORTAL --> PLAT
    OAP --> ADMINC
    ADMINC --> PLAT
    PLAT -. admin adapters .-> SH
    PLAT -. admin adapters .-> OL
    LF_UI --> LF_API
    PLAT --> KC
    PLAT --> OPA
    PLAT --> LF_API
    PLAT --> LLM
    PLAT --> AUD

    LF_API --> LLM
    LF_API --> AP
    LF_API --> SBX
    LF_API --> LG
    LG --> LLM
    LG --> AP

    LLM --> GR
    LLM --> OL
    LLM --> SH
    LLM -.-> FM
    HF -. weights .-> OL
    HF -. weights .-> SH

    AP --> SaaS

    LF_API --> PG
    LLM --> PG
    LLM --> RD
    LF_API --> S3
    LLM -. provider keys .-> VAULT
    AP -. connector creds .-> VAULT
    LLM -. callbacks .-> LFU
    LF_API -. traces .-> LFU
    Runtime -. metrics .-> OTEL
```

### Request path for a published agent

```mermaid
sequenceDiagram
    autonumber
    participant C as Client app
    participant LF as Langflow flow API
    participant GW as LiteLLM gateway
    participant G as Guardrails
    participant M as Model (alias "agent-default")
    participant T as Connector Hub (tool / MCP)
    participant O as Langfuse

    C->>LF: POST /api/v1/run/{flow} (agent API key)
    LF->>GW: chat completion, model="agent-default", virtual key sk-agent-123
    GW->>GW: check key, budget, rate limit, allowed models
    GW->>G: pre-call guardrails (PII redaction)
    GW->>M: route to primary deployment (e.g. vLLM)
    M-->>GW: tool call requested
    GW-->>LF: response
    LF->>T: invoke approved tool (scoped connection)
    T-->>LF: result
    LF->>GW: follow-up completion
    GW->>M: primary fails → fallback deployment (e.g. Ollama)
    M-->>GW: final answer
    GW-->>O: log tokens, cost, latency per key
    LF-->>C: answer
```

---

## 4. Components in detail

### 4.1 Builder: Posterra Studio (Langflow, themed)

- **MVP approach (ADR-0006):** the stock Langflow image, pinned to a tested 1.x release, with Posterra added through Langflow's own extension points instead of a source fork: single sign-in through a trusted-identity resolver, the Posterra theme as a frontend overlay, Posterra components from a mounted folder, and the approved catalog written into Langflow's catalog policy by the Platform API. Upgrades take upstream security fixes without merging code.
- **Custom component bundle (`posterra-components`)** installed into Langflow:
  - `Posterra Model`: the only LLM / embedding component exposed to citizen users. It always points at the LiteLLM gateway, shows only the model aliases the user is allowed to use, and injects the agent's virtual key at runtime. Direct provider components (OpenAI, Anthropic, etc.) are hidden.
  - `Posterra Connector`: gives an agent the approved actions of a connection (Entra ID, ServiceNow, Workday, Salesforce, REST, MCP) as tools, through the Connector Hub.
  - `Posterra Knowledge`: retrieval over the agent's documents. Phase 1 indexes the connected files per agent with the gateway's `embed-default` alias (keyword search if no embedding model is available); governed shared collections in pgvector follow in Phase 2.
  - `Posterra Agent Call`: calls another published agent, so agents can be composed into teams.
- **Publishing:** a Publish button in Studio calls the Platform API, which creates the agent's own gateway key (budget, rate limits, allowed aliases) and a Studio API key for its endpoint, and returns the endpoint, a curl example and the embed code.
- **Configuration hardening:** `LANGFLOW_AUTO_LOGIN=false`, PostgreSQL instead of SQLite, a fixed component path, custom-code editing disabled for non-admin roles, unapproved components blocked by the catalog policy (hidden and refused at run time), and the version pinned to a release with all known security advisories fixed (for example the 2025 code-validation RCE, CVE-2025-3248, fixed in 1.3.0).
- **Long term:** see §6, Frontend strategy.

### 4.2 AI gateway: LiteLLM Proxy

The gateway is a separate service with its own database. It is the only component that holds provider credentials.

- **One virtual key per agent.** When an agent is published, the Platform API creates a LiteLLM virtual key tagged with the agent id, workspace and owner. The key is scoped to a list of model aliases and has a budget and RPM/TPM limits.
- **Central key management.** Admins also issue keys to people, workspaces and services from the console's Gateway page. Each key is scoped to aliases and has a dollar budget, rate limits and an optional expiry. Admins can block, rotate (with a grace period) and revoke keys, and every action is audited. Agent keys appear in the same list. See [ADR-0007](adr/0007-cloud-providers-and-key-management.md).
- **Model aliases, not model names.** Agents ask for `agent-default`, `agent-fast`, `agent-reasoning`, `embed-default`. The gateway maps each alias to one or more deployments, so admins can move an alias from one provider to another (or to an open model on Hugging Face) without any agent change.
- **Routing:** fallbacks on error or timeout, load balancing across deployments, context-window fallbacks, and cost- or latency-based routing where useful.
- **Budgets and limits** per key and per team (workspace), in US dollars. Cloud models count at their real price. Local models count at a set price per million tokens that admins can change, so budgets also cap GPU use.
- **Guardrails:** pre-call PII redaction (Presidio), optional moderation, and a deny-list of models per data classification.
- **Logging:** every call is logged with key, alias, real model, tokens, cost and latency to PostgreSQL, and traces go to Langfuse.
- **Open source features only (for now).** We use only the MIT-licensed LiteLLM proxy features: virtual keys, model aliases, routing and fallbacks, budgets and rate limits, logging and callbacks, and custom guardrail hooks. No LiteLLM enterprise license key is configured. Gaps are covered by our own components:

  | Need | Enterprise feature we skip | How we cover it with OSS |
  |---|---|---|
  | Admin access control | LiteLLM admin UI SSO | Admin UI kept internal-only behind oauth2-proxy + Keycloak, limited to platform admins; builders use our portal instead |
  | Audit trail | LiteLLM audit logs | Platform API audit log records key, alias and budget changes; LiteLLM spend logs + Langfuse cover call-level history |
  | Key rotation | `/key/regenerate` | Platform API issues a replacement key with the same settings and deletes the old one after a grace period |
  | Provider credentials | Secret manager integrations | Platform API stores them encrypted (write-only) and passes them to LiteLLM deployments; Key Vault / OpenBao via External Secrets later |
  | Guardrails | Enterprise guardrail integrations | Presidio and moderation via LiteLLM custom callback hooks |
  | Team / org admin | Advanced org and team management | Workspaces and roles live in our Platform API; it creates LiteLLM keys and teams through the OSS API |

  The exact OSS/enterprise split must be re-checked against the LiteLLM version we pin.
- **To Do (later):** evaluate LiteLLM enterprise features once the platform is in production use. See the backlog item in [mvp-plan.md](mvp-plan.md#backlog-to-do-later).

### 4.3 Agent runtime

| Pattern | Where it runs | Phase |
|---|---|---|
| Single agent with tools, RAG, memory | Langflow engine | MVP |
| Agent calls other agents as tools | Langflow (`Posterra Agent Call`) | MVP |
| Supervisor / swarm teams, long-running work, human approval steps, resumable state | LangGraph runtime service with a PostgreSQL checkpointer | Phase 5 |

The LangGraph runtime is a small Python service we own (FastAPI + LangGraph library). A citizen user designs the team on the canvas using a restricted set of "team" nodes. The platform compiles that design into a LangGraph graph and runs it in the runtime service. This keeps the canvas simple while giving production multi-agent workloads checkpointing, retries and human-in-the-loop.

### 4.4 Integration layer: Posterra Connector Hub

See [ADR-0008](adr/0008-connector-hub.md), which replaces the Activepieces proposal in ADR-0003. Setup guides are in [docs/connectors](connectors/README.md).

- **The Hub.** A small service built from the Platform API image (`posterra-platform connectors`). It is the only Posterra service that should reach business systems.
- **Connectors in the first batch:**
  - Microsoft Entra ID (Microsoft Graph)
  - ServiceNow
  - Workday
  - Salesforce
  - Any REST API, limited to allowed paths
  - Any external MCP server, such as the vendors' own MCP servers
- **Connections are set up once by admins**, on the console's Connections page:
  - settings and encrypted, write-only secrets, or `${secret:name}` references to a mounted Secret,
  - approved actions, each marked read or write, and whether changes are allowed,
  - the workspaces that may use it, what draft agents may do, and a rate limit.
- **Every call goes through the Hub.** The Hub checks those rules, signs the request (OAuth 2.0 where the system offers it), and records the call with its trace id. Data is never recorded.
- **Agents use connections as tools:**
  - in Studio, through the **Posterra Connector** component (Tool Mode), with the **IT help desk** template as a starting point,
  - from any MCP client: each connection is an MCP server at `connectors.<domain>/mcp/<id>`, signed in with a Posterra token.
- **Entra ID sign-in** is still a Keycloak identity provider. The Connections page can now set it up, reusing the Graph connection's app registration.
- Activepieces can be added later for citizen-built workflows, behind the MCP connector.

### 4.5 Local models: Ollama and vLLM

The POC uses only local open models. Both servers sit behind LiteLLM, so agents only ever see aliases and never know which server answered.

| | Ollama | vLLM |
|---|---|---|
| Best for | Laptops and workstations, CPU or Apple Silicon, quick setup | NVIDIA GPU nodes, higher throughput, many concurrent users |
| Model format | GGUF (quantized), pulled from the Ollama library or Hugging Face | Hugging Face weights (safetensors), optionally quantized (AWQ/GPTQ) |
| Where it runs | **On the host** (recommended on macOS/Windows so it can use the GPU) or as a pod in the cluster | As a pod on a GPU node (AKS GPU node pool, on-prem GPU server) |
| LiteLLM provider | `ollama_chat/<model>` | OpenAI-compatible `hosted_vllm/<model>` |

- **Starter aliases (POC on DGX Spark, see §7.2):** with 128 GB of unified memory the POC can run much larger models than a laptop. Candidates, to be confirmed in Phase 0 with a short tool-calling and speed test:

  | Alias | Candidate | Served by | Approx. memory |
  |---|---|---|---|
  | `agent-reasoning` | gpt-oss-120b (Apache-2.0, native MXFP4) | vLLM | ~65 GB |
  | `agent-default` | Qwen3-30B-A3B or gpt-oss-20b | vLLM | ~15–20 GB (quantized) |
  | `agent-fast` | a 4–8B instruct model, e.g. Qwen3-8B | Ollama | ~5–8 GB |
  | `embed-default` | Qwen3-Embedding-0.6B or bge-m3 | vLLM or Ollama | ~1–2 GB |

  On a laptop profile, the same aliases point at smaller models (7–8B for `agent-default`, 1–3B for `agent-fast`).
- **Switching and fallback with local models:** an alias can list several deployments, for example vLLM first with Ollama as fallback, or two Ollama models. This lets the POC demonstrate switching and failover with no cloud accounts.
- **Tool calling caveat:** small local models are weaker at tool calling and multi-step reasoning than frontier models. Templates and starter agents are tuned for them, and frontier aliases can be added later without changing agents.
- **Hugging Face** is the source of model weights for both servers. An admin-approved model catalog records each model's license, size and allowed data classification before it becomes an alias.
- **Frontier and cloud models:** admins connect Anthropic, OpenAI, Azure OpenAI, AWS Bedrock, Google Vertex AI, Gemini, Databricks, Groq, Mistral, xAI, OpenRouter or any OpenAI-compatible endpoint from the console's Models page. They pick the provider, fill in a short form, test the connection, pick models, and put them behind aliases, next to or as fallbacks for local models. See [ADR-0007](adr/0007-cloud-providers-and-key-management.md). Data-classification policy (Restricted data stays local) is still to come in Phases 2 and 5.

### 4.6 Control plane: Platform API

A small service (Python/FastAPI, to share code with the runtime) that owns the things Langflow does not:

- Workspaces (teams), membership and role mapping from Keycloak groups.
- Catalogs: approved models (aliases), components, tools/connectors, knowledge collections.
- Agent lifecycle: draft → submitted → approved → published → retired, with versioning.
- Publishing: creates the agent's gateway key, registers its API endpoint, applies policy.
- Audit log of every admin and lifecycle action.
- Admin adapters that configure LiteLLM, vLLM/Ollama, Keycloak, Langflow and Langfuse, plus the Connector Hub's connections, on the admin's behalf (§4.7).
- Policy checks delegated to OPA.

It starts in Phase 1 as the backend of the admin console (§4.7) and becomes the backend of the full React portal in Phase 4.

### 4.7 Unified admin console

Admins run the whole stack from **one place in the Posterra UI**. Nobody has to sign in to LiteLLM, vLLM, Ollama, Keycloak, Langflow or Langfuse separately, or into any connected business system's admin UI for Posterra's connections, to do routine work. See [ADR-0005](adr/0005-unified-admin-console.md).

**How it works**

- The **Posterra Admin Console** is a section of the Posterra web UI, visible only to the Platform admin role (and parts of it to Reviewers and Workspace owners).
- It talks only to the **Platform API**. The Platform API holds one **admin adapter** per component, which calls that component's own admin API or the Kubernetes API.
- Every change is stored as **desired state** in the Platform API database (and optionally exported to Git), then applied by the adapter. Drift between desired and actual state is shown in the console.
- Every admin action is checked by OPA and written to the audit log.
- The native admin UIs stay installed but are internal-only and reserved for break-glass troubleshooting.

```mermaid
flowchart LR
    ADM[Platform admin] --> CON[Posterra Admin Console<br/>in the Posterra UI]
    CON --> PAPI[Platform API<br/>desired state, audit, OPA checks]
    subgraph Adapters["Admin adapters"]
        A1[Gateway adapter]
        A2[Model server adapter]
        A3[Identity adapter]
        A4[Builder adapter]
        A5[Integrations adapter]
        A6[Observability adapter]
        A7[Platform health adapter]
    end
    PAPI --> Adapters
    A1 -->|LiteLLM admin API| LLM[LiteLLM]
    A2 -->|Kubernetes API| VLLM[vLLM deployments]
    A2 -->|Ollama REST API| OLL[Ollama]
    A2 -->|Hub API| HFH[Hugging Face Hub]
    A3 -->|Keycloak Admin REST API| KCA[Keycloak]
    A4 -->|Langflow API| LFA[Langflow]
    A5 -->|connections| APA[Connector Hub]
    A6 -->|Langfuse API + Prometheus| OBS[Langfuse / Prometheus]
    A7 -->|Kubernetes API| K8S[Pods, nodes, GPU]
```

**What admins can do from the console**

| Area | Tasks | Under the hood |
|---|---|---|
| Models | Browse and approve Hugging Face models; deploy a model on vLLM or pull it on Ollama; set GPU memory share, context length and quantization; start, stop, scale; see load status | Model server adapter creates or updates a vLLM Deployment per model through the Kubernetes API (from a template in the chart), or calls Ollama's pull/delete/list APIs; then registers the model in LiteLLM |
| Gateway | Create and edit model aliases, fallback chains and routing; manage agent keys, budgets and rate limits; see spend and errors per key, workspace and model | Gateway adapter uses LiteLLM's open source management API (models, keys, teams, spend) |
| Users and sign-in | Manage local users and groups; map groups to Posterra roles; set up Entra ID with a guided wizard (tenant, client ID, secret, group mapping) and test it | Identity adapter uses the Keycloak Admin REST API |
| Builder | Manage the approved component catalog, templates and workspaces; see and retire agents | Builder adapter uses the Langflow API and the component package registry |
| Integrations | Set up connections, approve actions, allow changes, pick workspaces, see every call, set up Entra ID sign-in | The Connector Hub (our own); Entra ID sign-in through the Keycloak admin API |
| Policies | Edit data classifications and model/tool access rules from forms, not policy code | Platform API generates OPA policy bundles |
| Observability | Usage, cost, latency and error dashboards; trace search | Embedded Langfuse and Grafana views, or charts built from their APIs |
| Platform health | Status of every component, GPU and memory use, versions and available upgrades | Kubernetes API, Prometheus, Helm release metadata |

**Design rules**

1. **The console is the front door, not a fork.** Adapters call each component's public API, so components can be upgraded without changing the console, and adapters are versioned with the component versions we pin.
2. **Desired state, then apply.** The console never just "clicks buttons" in a component. It records intent, applies it and checks the result, so the setup can be rebuilt from the Platform API (or Git) after a reinstall.
3. **Least privilege for adapters.** Each adapter has its own scoped credential (a LiteLLM admin key, a Keycloak service account limited to the Posterra realm, a Kubernetes service account limited to the `posterra-models` namespace for model deployments).
4. **Same console on a DGX Spark and on AKS.** Cluster-level tasks that differ (node pools, managed databases) are read-only in the console and handled by infrastructure as code.
5. **Open source APIs only.** Where a component keeps an admin feature in a paid edition (some LiteLLM admin features), the console relies on the open source API and our own Platform API instead.

---

## 5. Security model

### 5.1 Identity and access

- **One sign-in everywhere.** Keycloak is the single identity broker. Langflow, the portal, Langfuse and the LiteLLM admin UI sit behind oauth2-proxy (the Connector Hub's MCP endpoint checks Posterra tokens itself), so nothing is reachable without a Keycloak session.
- **Local sign-in to start, Entra ID ready.** The POC uses Keycloak's own user accounts (with MFA available). For an enterprise, Microsoft Entra ID is added as an OIDC identity provider in Keycloak, and Entra security groups are mapped to platform roles. Because every app trusts Keycloak, switching to Entra ID is a configuration change with no app changes. Local accounts can stay enabled for break-glass admin access.
- **Roles** (mapped from IdP groups):

| Role | Can do |
|---|---|
| Viewer | Use published agents they are granted. |
| Builder (citizen developer) | Build and test agents in their workspace using approved components, models and tools. Cannot write custom code or add connectors. |
| Workspace owner | Manage members, submit agents for approval, see workspace cost. |
| Reviewer | Approve or reject agents, tools and model access requests. |
| Platform admin | Manage catalogs, gateway models, policies, custom components. |
| Compliance officer | Legal discovery: search, review, hold and export prompt records ([legal-discovery.md](legal-discovery.md)). Not included in Platform admin. |

- **Least privilege for agents.** Each published agent has its own gateway key, its own scoped tool connections, and only the knowledge collections it was approved for.

### 5.2 Guardrails on what citizens can build

- **Approved component catalog.** Only components in the catalog appear on the canvas for builders, and Studio refuses to run flows that use anything else. Admins manage the list on the console's Studio page.
- **No arbitrary code for builders.** Custom Python components and code-editing are admin-only. Admin-authored components are code-reviewed and shipped as a versioned package.
- **Sandboxed execution.** Any code-execution tool (for example a "run Python" tool for data analysis) runs in an isolated pod (gVisor runtime class) with no network, CPU/memory/time limits and an ephemeral filesystem.
- **Approval before publishing.** Drafts can run only in the builder's own test context. Publishing to other users or to an external API requires reviewer approval, with an automatic check of which models, tools and data the agent touches.

### 5.3 Data protection

- **Secrets** live in Kubernetes Secrets for the personal profile, and in OpenBao or Azure Key Vault (synced by External Secrets Operator) for the enterprise profile. Provider keys are injected into LiteLLM, connector credentials into the Connector Hub (encrypted in its database, or mounted from a Secret). Flows reference credentials by name and never contain them.
- **Data classification** on knowledge collections and connectors (for example Public / Internal / Confidential / Restricted). Policy decides which model aliases may receive which class. Restricted data can be limited to local models that never leave the cluster.
- **PII redaction** at the gateway before calls to external providers (relevant once frontier models are added; the local-only POC keeps all data on the machine or cluster).
- **Encryption** in transit (TLS everywhere, mTLS inside the mesh as a later hardening step) and at rest (database and object storage).

### 5.4 Network

- Only the ingress is public. Internal services talk over cluster networking with Kubernetes NetworkPolicies.
- **Egress control:** agent runtime pods can reach only the gateway, the integration layer and internal stores. Only LiteLLM may call model providers and only the Connector Hub may call SaaS systems. This makes the gateway a real choke point, not a convention.

### 5.5 Audit and monitoring

- Every LLM call (who, which agent, which model, tokens, cost) in LiteLLM logs and Langfuse.
- Every prompt and response in the Platform API's own hash-chained record store, with retention and legal holds, for legal discovery ([ADR-0009](adr/0009-legal-discovery-record-store.md)).
- Every lifecycle and admin action in the platform audit log.
- Every tool invocation traced in Langfuse.
- End-to-end OpenTelemetry tracing, metrics, SLOs and export to AIOps platforms: proposed in [observability.md](observability.md) and [ADR-0010](adr/0010-opentelemetry-observability.md).
- AI use outside the gateway (SaaS AI apps, direct model API keys) found through Entra ID and proxy logs on the **AI estate** page, then sanctioned, moved behind a Posterra key or blocked ([ai-estate.md](ai-estate.md), [ADR-0011](adr/0011-ai-estate-discovery.md)).
- AI usage and spend outside the gateway (OpenAI and Anthropic organisation reports, other gateways' OpenTelemetry GenAI spans, CSV exports) next to Posterra's own, with the share that goes through Posterra, on the **AI usage** page ([ai-usage.md](ai-usage.md), [ADR-0012](adr/0012-ai-usage-from-other-gateways.md)).
- One monthly AI bill (gateway spend, local GPU cost per token, usage outside Posterra, seat subscriptions) charged to cost centres by rules, reconciled with invoices and exported as FOCUS or a chargeback CSV, on the **AI ledger** page ([ai-ledger.md](ai-ledger.md), [ADR-0013](adr/0013-ai-ledger.md)).
- Rego policies on an OPA sidecar, checked by the gateway before every chat call: block, redact personal data or secrets, or monitor. Each is replayed on the prompt record before it goes live, on the **Policies** page ([policies.md](policies.md), [ADR-0014](adr/0014-policies-on-opa-with-replay.md)).
- Logs shipped to the organization's SIEM.
- Dependency and image scanning in CI (for example Trivy and Dependabot), with a fast path for upstream Langflow and LiteLLM security releases.

### 5.6 Main risks and mitigations

| Risk | Mitigation |
|---|---|
| Langflow has had serious RCE advisories | Pin and patch quickly, disable code editing for builders, never expose the Langflow API without auth, isolate Langflow pods from provider and SaaS egress. |
| Prompt injection through tools or documents | Tool allow-lists per agent, human approval for side-effecting tools, output guardrails, tracing to investigate incidents. |
| Runaway cost | Per-key and per-workspace budgets and rate limits in the gateway, alerts, cheap default aliases. |
| Shadow keys (users bringing their own provider keys) | Provider components hidden, egress blocked except via the gateway. |
| Upstream drift in the fork | Thin fork, theming via config and CSS where possible, automated upstream rebase in CI. |

---

## 6. Frontend strategy

**Decision:** customize Langflow now, build a React shell around it later, and only replace the canvas if we must. See [ADR-0002](adr/0002-frontend-strategy.md).

1. **MVP: themed fork.** Change branding and hide what builders should not see. Fastest path to something usable.
2. **Phase 4: React portal shell.** A separate React + TypeScript app that owns the experience: home page, agent catalog and marketplace, approvals, cost and usage dashboards, workspace admin. The Langflow canvas is embedded for building (same domain, same SSO session), and the portal talks to Langflow's REST API and our Platform API.
3. **Later, only if needed: own canvas.** If the embedded canvas limits us (UX, theming, governance hooks), build our own React Flow canvas that reads and writes Langflow's flow JSON and keeps Langflow's backend as the engine. The portal shell from step 2 is reused, so no work is thrown away.

---

## 7. Deployment

Kubernetes is the only deployment target, from a laptop to AKS. The same Helm umbrella chart (`deploy/helm/posterra`) is installed everywhere. What changes between an individual and an enterprise is a **profile** (a values file), not the architecture. See [ADR-0004](adr/0004-portable-kubernetes-deployment.md).

### 7.1 Profiles

| | `personal` (local POC) | `enterprise` (AKS or any cluster) |
|---|---|---|
| Who | One person or a small team on one machine | An organization, many teams |
| Cluster | Single-node local Kubernetes: **k3s** on Linux/GPU machines such as the DGX Spark (recommended for the POC); k3d, kind, Docker Desktop or Rancher Desktop on laptops | **AKS** reference; also EKS, GKE, OpenShift, on-prem (RKE2, k3s) |
| Sign-in | Keycloak local accounts | Keycloak federated to **Entra ID**, groups → roles |
| Models | vLLM in-cluster on the GPU (DGX Spark), Ollama in-cluster or on the host; laptops use Ollama on the host | vLLM on a GPU node pool, Ollama optional; frontier providers later |
| PostgreSQL, Redis | In-cluster (CloudNativePG operator, Redis chart), single replica | In-cluster HA, or managed swap-ins: Azure Database for PostgreSQL Flexible Server, Azure Cache for Redis |
| Object storage | MinIO, single node | Azure Blob Storage (or S3/GCS) |
| Secrets | Kubernetes Secrets, generated at install | Azure Key Vault or OpenBao via External Secrets Operator |
| Ingress / TLS | ingress-nginx, `*.localtest.me` hostnames, self-signed cert | ingress-nginx or Application Gateway for Containers, cert-manager with a real CA |
| Optional components | Langfuse, OPA and the mock SaaS systems can be switched off to save memory | All on (mock systems off) |
| Code sandbox | Restricted pods with no network and tight limits (gVisor usually unavailable on desktops) | gVisor runtime class on a dedicated node pool (AKS supports sandboxed node pools) |
| HA and scaling | Single replica of everything | 2+ replicas, HPA, pod disruption budgets, zone-spread node pools |
| GitOps | `helm install` / a one-command bootstrap script | Argo CD or Flux |

**Local machine sizing (rough, to be confirmed in Phase 0):** 16 GB RAM is the minimum with optional components off and a small model; 32 GB is recommended to run the full stack plus a 7–8B model. Running Ollama natively on the host (instead of in a container) lets it use the Apple Silicon or NVIDIA GPU and keeps the cluster lighter. The cluster reaches it at `host.docker.internal` (or the k3d host gateway).

### 7.2 Reference POC machine: NVIDIA DGX Spark

The POC runs on an **NVIDIA DGX Spark**: GB10 Grace Blackwell superchip, 20-core Arm CPU, **128 GB unified CPU/GPU memory**, up to 1 PFLOP of FP4 compute, 4 TB NVMe, running DGX OS (Ubuntu-based). That shapes the POC in a few ways:

- **Kubernetes:** single-node **k3s** directly on DGX OS (rather than k3d in Docker), with the NVIDIA Container Toolkit as the containerd runtime and the NVIDIA device plugin (or GPU Operator with the preinstalled driver) so pods can request `nvidia.com/gpu`. This is the same GPU scheduling model as an AKS GPU node pool, so the POC exercises the enterprise path.
- **Arm64 everywhere:** every image in the chart must have a `linux/arm64` build. Langflow, LiteLLM, Keycloak, PostgreSQL, Redis, MinIO and Langfuse publish arm64 images; each one is verified in Phase 0, and our own images are built multi-arch. vLLM uses NVIDIA's arm64/Blackwell build (NGC container) rather than the generic x86 image.
- **Models: vLLM first, Ollama second.** vLLM serves the main aliases on the GPU; Ollama (which supports the Spark) gives quick model pulls and a fallback path. Both run as pods in the cluster.
- **Unified memory budget:** CPU and GPU share the same 128 GB, so vLLM's `--gpu-memory-utilization` and every pod's memory limits must be set together. A working budget: ~16–20 GB for the platform services, ~90–100 GB for models, ~10 GB headroom. Running gpt-oss-120b plus a mid-size model plus embeddings fits; two 70B+ models at once do not.
- **Throughput expectations:** the Spark has lots of memory but moderate memory bandwidth (~273 GB/s), so large models load fine but generate tokens more slowly than on a data-center GPU. That is acceptable for a POC with a handful of users; the enterprise profile moves serving to AKS GPU pools.
- **Scale-up path:** two Sparks can be linked over their ConnectX-7 ports to serve larger models, and the same chart can later add the second Spark as a k3s agent node.

### 7.3 Portability rules

To keep "runs on my laptop" and "runs on AKS" the same product:

1. **Only standard Kubernetes APIs** in the core chart: Deployments, StatefulSets, Services, Ingress, NetworkPolicy, PVCs with the default StorageClass.
2. **Cloud services are swap-ins, not dependencies.** Every managed service (PostgreSQL, Redis, Blob, Key Vault) has an in-cluster default, selected by values.
3. **All config through values and environment variables.** No cloud SDK calls in our own code paths.
4. **Same images everywhere**, multi-arch (amd64 and arm64) so Apple Silicon laptops and Azure arm64 nodes both work.
5. **Identity through Keycloak only.** Apps never talk to Entra ID directly, so the identity provider is a Keycloak setting.
6. **CI deploys the chart into a k3d cluster** on every PR (amd64 and arm64), so the personal profile can never silently break.

### 7.4 AKS reference deployment (enterprise)

- AKS with a system node pool, a general workload pool, an optional GPU pool (for vLLM) and an optional sandboxed pool (for code execution).
- Entra ID as the identity provider in Keycloak. AKS itself can also use Entra ID for cluster admin access (separate from app sign-in).
- Azure Workload Identity for pods that need Azure resources (Key Vault, Blob), so no static cloud credentials.
- Azure Container Registry for images, Azure Monitor / Managed Prometheus and Grafana optional alongside the in-cluster stack.
- Private cluster and private endpoints for data services as a hardening option.
- Infrastructure as code (Terraform or Bicep) in `deploy/infra/azure/`. The same layout can be repeated for other clouds later.

### 7.5 Kubernetes layout

| Namespace | Workloads |
|---|---|
| `posterra-edge` | Ingress controller, oauth2-proxy, cert-manager |
| `posterra-identity` | Keycloak |
| `posterra-app` | Portal, Platform API, Langflow frontend and backend (backend scales horizontally, with separate pods for building vs. serving published agents) |
| `posterra-runtime` | LangGraph runtime, code sandbox pods |
| `posterra-gateway` | LiteLLM Proxy (2+ replicas in enterprise), guardrail services |
| `posterra-integrations` | Connector Hub (and the mock SaaS systems in personal) |
| `posterra-models` | vLLM on GPU nodes, in-cluster Ollama (optional) |
| `posterra-data` | PostgreSQL, Redis, MinIO (or managed swap-ins), OpenBao (enterprise, optional) |
| `posterra-observability` | Langfuse, OTel collector, Prometheus, Grafana (optional in personal) |

- Backups: PostgreSQL backups (CloudNativePG to object storage, or managed point-in-time recovery), flow definitions also exported to Git on publish.

### 7.6 Proposed repository layout

```
.
├── README.md
├── docs/                    # architecture, plan, ADRs, runbooks
├── deploy/
│   ├── helm/posterra/           # umbrella chart
│   │   ├── values-personal.yaml
│   │   └── values-enterprise.yaml
│   ├── local/               # k3s (DGX Spark) and k3d (laptop) setup + one-command bootstrap script
│   └── infra/azure/         # Terraform/Bicep for the AKS reference deployment
├── gateway/                 # LiteLLM config, model aliases, guardrail hooks
├── langflow/                # fork as a git submodule or patch set + theme
├── components/              # posterra-components Python package for Langflow
├── platform-api/            # control plane service
├── runtime/                 # LangGraph runtime service (Phase 5)
├── portal/                  # React shell (Phase 4)
├── policies/                # OPA policies
└── .github/workflows/       # CI: lint, test, scan, build images, k3d smoke test
```

---

## 8. Decisions made and open questions

### Answered

- **Where it runs first:** locally, as a POC, on single-node k3s on an NVIDIA DGX Spark (§7.2).
- **Cloud:** cloud-agnostic Kubernetes; AKS is the reference enterprise target.
- **Sign-in:** Keycloak local accounts first, Entra ID compatible from day one.
- **Models:** local open models on Ollama or vLLM first; frontier providers later.
- **Audience:** both individuals and enterprises, through `personal` and `enterprise` profiles.
- **Product name:** Posterra.

### Still open

1. **Theme.** What colors, typography and tone should the Posterra UI use?
2. **Integration layer.** Decided: Posterra Connector Hub ([ADR-0008](adr/0008-connector-hub.md)).
3. **Scale.** Expected number of builders, published agents and requests per day in year one.
