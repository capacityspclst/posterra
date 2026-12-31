<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/posterra-banner-dark.svg">
    <img alt="Posterra: the control plane for all AI use" src="docs/assets/posterra-banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/capacityspclst/posterra/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/capacityspclst/posterra?style=flat-square&color=2A3A8C&label=release"></a>
  <a href="https://github.com/capacityspclst/posterra/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/capacityspclst/posterra/ci.yml?branch=main&style=flat-square&label=ci"></a>
  <img alt="Kubernetes" src="https://img.shields.io/badge/Kubernetes-one_Helm_chart-326CE5?style=flat-square&logo=kubernetes&logoColor=white">
  <img alt="Runs on" src="https://img.shields.io/badge/runs_on-laptop_·_DGX_Spark_·_AKS-D4931C?style=flat-square">
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-Apache--2.0-555?style=flat-square"></a>
</p>

<p align="center">
  <b>Build AI agents without code, and see, price and govern every AI call your organisation makes.</b><br>
  A themed, locked-down agent builder, one AI gateway, governed coding agents, and a control plane for policy, cost, inventory and compliance, all on open source and all in one Helm chart.
</p>

<p align="center">
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-what-you-get">Features</a> ·
  <a href="#-a-look-inside">Screenshots</a> ·
  <a href="#-architecture">Architecture</a> ·
  <a href="https://demo.thebayesgroup.com">Live demo</a> ·
  <a href="#-documentation">Docs</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## ✨ Why Posterra

Most organisations already use AI in dozens of places: sanctioned chatbots, shadow SaaS apps, scripts calling OpenAI directly, agents built by enthusiastic citizen developers. Nobody can say what it all costs, who owns which agent, or what data it touches.

**Posterra gives people a safe place to build, and gives IT one place to run all of it.**

<table>
<tr>
<td width="50%" valign="top">

### 🧑‍💻 For builders
- Drag-and-drop agents in **Posterra Studio** (Langflow, themed and locked down)
- Approved components, templates and connectors only
- One gateway key per agent; models switch behind the scenes
- Run on local open models, or frontier models when allowed
- Coding agents in VS Code with **Posterra Code**, or Cline, Continue, Cursor and Claude Code, all on one Posterra key
- **[My workspace](docs/my-workspace.md)**: your agents, publishing requests, keys and your own usage in one place

</td>
<td width="50%" valign="top">

### 🛡️ For IT, security and finance
- Every AI app, agent and call in one inventory
- Rego policies that block or redact **before** the model sees a prompt
- One ledger of every AI cost, charged back to cost centres, with budgets and forecasts
- Approvals before any agent, key or skill goes live
- Compliance evidence packs from runtime records, not spreadsheets

</td>
</tr>
</table>

## 🧭 What you get

<table>
<tr>
<td width="33%" valign="top">

#### 🏗️ Build
**[Posterra Studio](docs/architecture.md)**: visual agent builder with single sign-in and an approved catalog.

**[AI gateway](docs/architecture.md)**: LiteLLM with model aliases, fallbacks, budgets and keys, for local models and 12 cloud providers.

**[Connector Hub](docs/connectors/README.md)**: Entra ID, ServiceNow, Workday, Salesforce, any REST API or MCP server, as governed tools.

**[Posterra Code](docs/posterra-code.md)**: Posterra's own coding agent for VS Code. One Posterra key, the organisation's models, rules, skills and budget, and no provider keys on laptops.

**[Coding agents API](docs/ide-api.md)**: setup, model roles and action checks for any coding agent, including Claude Code hooks.

**[Skills](docs/posterra-code.md#for-platform-admins)**: reviewed instructions for coding agents, shared by group, with guidance levels for newcomers.

</td>
<td width="33%" valign="top">

#### 🔭 See
**[AI estate](docs/ai-estate.md)**: find every AI app people use, sanctioned or not.

**[AI usage](docs/ai-usage.md)**: spend across OpenAI, Anthropic, other gateways and CSV exports, next to Posterra's own.

**[AI ledger](docs/ai-ledger.md)**: one monthly bill with chargeback, GPU cost per token, seats, and FOCUS export.

**[Value](docs/value.md)**: what the spend bought, by use case and outcome.

**[Budgets](docs/budgets.md)**: monthly budgets, forecasts to month end and spend alerts.

**[Observability](docs/observability.md)** covers OpenTelemetry traces, Grafana, Langfuse and alerts. See [how to verify telemetry delivery](docs/runbooks/observability.md#verify-telemetry-delivery) when measurements are missing.

</td>
<td width="33%" valign="top">

#### 🛡️ Govern
**[Policies](docs/policies.md)**: Rego on OPA at the gateway and at connector actions. Replay on past calls before publishing.

**[Agent inventory](docs/agent-inventory.md)**: risk scores, owners, quarterly attestation, leaver freeze and a kill switch.

**[Coding tools](docs/coding-tools.md)**: developers request a key in My workspace; an admin approves it, through ServiceNow when set up.

**[Key governance](docs/key-governance.md)**: key hygiene, leaked-key checks and one identity per agent.

**[Approvals](docs/approvals.md)**: one queue for agents to publish, coding-tools keys and skills.

**[Compliance](docs/compliance.md)**: EU AI Act, ISO/IEC 42001 and NIST AI RMF evidence packs, signed.

**[Legal discovery](docs/legal-discovery.md)**: a hash-chained record of every prompt, with holds and export.

</td>
</tr>
<tr>
<td colspan="3" valign="top">

#### ⚡ Optimise and operate
- **[Savings](docs/savings.md)**: shadow-test a cheaper or local model on real calls, judged against the original, then switch in one click (and undo).
- **[Ask Posterra](docs/aiops-copilot.md)**: an AIOps copilot that answers "why did spend spike on Tuesday?" and drafts ServiceNow incidents.
- **[AI operations](docs/ai-operations.md)**: agent runs, health targets and fallbacks, with alerts when an agent stops running well.
- **[My usage & privacy](docs/aiops-copilot.md#my-usage--privacy)**: everyone sees their own use, keys, budgets and the policies that apply to them.
- **[Studio network limits](deploy/README.md)**: Studio flows reach only Posterra's own services unless an admin opens more.

</td>
</tr>
</table>

## 🖼️ A look inside

<table>
  <tr>
    <td colspan="2" valign="top"><img src="docs/images/home.png" alt="Home: AI spend, compliance coverage, agents needing attention and platform health on one screen"><br><sub><b>Home.</b> Are we safe, what does AI cost, and is everything running? One screen, with every number linked to its page.</sub></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/savings.png" alt="Savings: shadow tests of cheaper models on real calls"><br><sub><b>Savings.</b> Shadow-test a cheaper or local model on real calls before switching.</sub></td>
    <td width="50%" valign="top"><img src="docs/images/ask-posterra.png" alt="Ask Posterra: the copilot explains a spend spike and drafts an incident"><br><sub><b>Ask Posterra.</b> Why did spend change? The copilot shows what it looked at and drafts the incident.</sub></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/ai-ledger.png" alt="AI ledger: every AI cost charged to a cost centre"><br><sub><b>AI ledger.</b> Gateway, local GPU, outside use and seats, charged to cost centres.</sub></td>
    <td width="50%" valign="top"><img src="docs/images/agents.png" alt="Agents: one inventory with risk, owners and attestation"><br><sub><b>Agents.</b> Every agent with its risk, its owner and when it was last confirmed.</sub></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/policies.png" alt="Policies: rules checked before every model call and connector action"><br><sub><b>Policies.</b> Block, redact or log, and replay each policy on past calls first.</sub></td>
    <td width="50%" valign="top"><img src="docs/images/compliance.png" alt="Compliance: EU AI Act, ISO 42001 and NIST AI RMF controls"><br><sub><b>Compliance.</b> Controls rated from live records, with signed evidence packs.</sub></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/ai-usage.png" alt="AI usage across Posterra and outside it"><br><sub><b>AI usage.</b> Spend and calls inside and outside Posterra, in one view.</sub></td>
    <td width="50%" valign="top"><img src="docs/images/health.png" alt="Health: every Posterra service at a glance"><br><sub><b>Health.</b> Every Posterra service at a glance, with safe admin actions.</sub></td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/coding-agents.png" alt="Coding agents: models, rules and action checks for every coding agent"><br><sub><b>Coding agents.</b> Which model each kind of work uses, rules for every agent, and checks before risky actions.</sub></td>
    <td width="50%" valign="top"><img src="docs/images/skills.png" alt="Skills: reviewed instructions for coding agents"><br><sub><b>Skills.</b> Reviewed skills for Posterra Code, shared with the groups that need them.</sub></td>
  </tr>
  <tr>
    <td colspan="2" valign="top"><img src="docs/images/my-workspace.png" alt="My workspace: a builder's agents and publishing requests"><br><sub><b>My workspace.</b> What a builder sees: their publishing requests, reviewer feedback and the agents they own. Admins switch to it at the top of the console.</sub></td>
  </tr>
</table>

## 🏛️ Architecture

```mermaid
flowchart LR
    classDef people fill:#F6F7FC,stroke:#2A3A8C,color:#141A3A
    classDef posterra fill:#2A3A8C,stroke:#2A3A8C,color:#ffffff
    classDef gov fill:#D4931C,stroke:#D4931C,color:#141A3A
    classDef ext fill:#ffffff,stroke:#9AA3C7,color:#141A3A,stroke-dasharray: 4 3

    U([Builders, admins<br/>and everyone]):::people --> SSO[Keycloak sign-in]:::posterra
    DEV([Developers in VS Code<br/>Posterra Code · Cline · Claude Code]):::people -- one Posterra key --> GW
    SSO --> ST[Posterra Studio<br/>Langflow]:::posterra
    SSO --> CON[Admin console<br/>Platform API]:::posterra
    ST --> GW[AI gateway<br/>LiteLLM]:::posterra
    ST --> HUB[Connector Hub<br/>tools · MCP]:::posterra
    GW --> LM[Local models<br/>Ollama · vLLM]:::ext
    GW --> FM[Frontier models<br/>12 providers]:::ext
    HUB --> SYS[Business systems<br/>Entra · ServiceNow · Workday · Salesforce]:::ext
    OUT[AI outside Posterra<br/>SaaS apps · other gateways]:::ext -. usage and logs .-> CON

    OPA{{OPA policies}}:::gov -. check every call .-> GW
    OPA -. check every action .-> HUB
    DEV -. setup and action checks .-> CON
    CON --- OPA
    CON --- REC[(Prompt record<br/>ledger · inventory<br/>audit)]:::gov
    GW -. traces .-> OBS[OpenTelemetry<br/>Grafana · Langfuse]:::posterra
```

Studio can only reach Posterra's own services (a NetworkPolicy), and only the gateway can reach the models. Everything above is one Helm chart. The same chart runs on a laptop (k3d), an NVIDIA DGX Spark, or AKS and any other cluster. More in [docs/architecture.md](docs/architecture.md).

## 🚀 Quick start

**Installing the published 0.7.2 release?** Follow its [versioned installation guide](https://github.com/capacityspclst/posterra/blob/v0.7.2/docs/install/README.md). The one-command installer below requires 0.8.0 or later. The demo follows development and can show features ahead of the latest release.

For **Azure Kubernetes Service (AKS)**, **Amazon Elastic Kubernetes Service (EKS)**, or **one Linux VM**, use the [guided installer](docs/install/guided.md). Choose a target and set your admin password during setup.

From 0.8.0, one command downloads the latest [Posterra release](https://github.com/capacityspclst/posterra/releases/latest), checks its checksum and signature, and starts the installer:

```bash
curl -fsSLO https://github.com/capacityspclst/posterra/releases/latest/download/get-posterra.sh && bash get-posterra.sh
```

On a VM, Posterra can be reached three ways: a public name with a free Let’s Encrypt certificate, your own certificate, or internal only, with no public DNS or open ports. For releases before 0.8.0, run `./deploy/install.sh` from the release’s unpacked source archive.

A pilot with Essentials needs 4 vCPU, 8 GB of memory and 50 GB of disk, or 16 GB and 100 GB with add-ons; [sizing](docs/install/sizing.md) has the measured numbers and sizes for a department or a whole organisation. Every release is installed this way on a fresh VM in CI, and signed in to, before it is announced.

**Just looking?** The [public demo](https://demo.thebayesgroup.com) is the real console with sample data and nothing to install. Use **View as** in its banner to see it as an admin, a builder or an employee.

### Local development and evaluation

You need Docker, [k3d](https://k3d.io), `kubectl`, `helm` and [Ollama](https://ollama.com/download). Port 80 must be free.

```bash
git clone https://github.com/capacityspclst/posterra && cd posterra
make up      # creates the k3d cluster, installs Posterra, prints URLs and credential retrieval commands
make test    # sign-in, builder, gateway and a real model call
```

Then open **http://console.posterra.localtest.me** and sign in as `posterra-admin`. Open **Docs → Getting started** in the console or follow the [Getting started guide](docs/install/first-steps.md).

| Profile | For |
|---|---|
| `personal` | One person or a small team on one machine (k3d) |
| `dgx-spark` | NVIDIA DGX Spark: k3s on DGX OS with GPU pods |
| `dgx-spark-shared` | A DGX Spark that already runs vLLM: Posterra shares it |
| `enterprise` | AKS or any cluster: TLS, Entra ID, managed data, GPU nodes |

The profile is detected automatically, or set with `PROFILE=…`. Data lives in `~/.posterra/storage` and survives `make down`.

**New to Posterra?** The [step-by-step installation guide](docs/install/README.md) walks through each path (laptop, DGX Spark, AKS or any cluster) from an empty machine to a published agent, with upgrades, backups and troubleshooting.

## 🧱 Built on

<p>
  <img alt="Langflow" src="https://img.shields.io/badge/Langflow-builder-1E1E1E?style=flat-square">
  <img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-runtime-1C3C3C?style=flat-square&logo=langchain&logoColor=white">
  <img alt="LiteLLM" src="https://img.shields.io/badge/LiteLLM-gateway-2A3A8C?style=flat-square">
  <img alt="Open Policy Agent" src="https://img.shields.io/badge/OPA-policy-7D9199?style=flat-square&logo=openpolicyagent&logoColor=white">
  <img alt="Keycloak" src="https://img.shields.io/badge/Keycloak-sign--in-4D4D4D?style=flat-square&logo=keycloak&logoColor=white">
  <img alt="Langfuse" src="https://img.shields.io/badge/Langfuse-traces-0A0A0A?style=flat-square">
  <img alt="OpenTelemetry" src="https://img.shields.io/badge/OpenTelemetry-observability-425CC7?style=flat-square&logo=opentelemetry&logoColor=white">
  <img alt="Grafana" src="https://img.shields.io/badge/Grafana-dashboards-F46800?style=flat-square&logo=grafana&logoColor=white">
  <img alt="Ollama" src="https://img.shields.io/badge/Ollama-local_models-000000?style=flat-square&logo=ollama&logoColor=white">
  <img alt="vLLM" src="https://img.shields.io/badge/vLLM-GPU_serving-30A2FF?style=flat-square">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?style=flat-square&logo=postgresql&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-Platform_API-009688?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React-console-20232A?style=flat-square&logo=react&logoColor=61DAFB">
  <img alt="Helm" src="https://img.shields.io/badge/Helm-one_chart-0F1689?style=flat-square&logo=helm&logoColor=white">
</p>

Posterra's own code and libraries use permissive licences only (MIT, BSD, Apache-2.0, MPL-2.0). Grafana, Loki and Tempo (AGPL-3.0) run as separate, unmodified images. Every image is multi-arch (amd64 and arm64).

## 🗓️ Releases

| Version | | Highlights |
|---|---|---|
| **[0.7.2](https://github.com/capacityspclst/posterra/releases/tag/v0.7.2)** | Tested on a real install | Every browser test run on a live install, alert count that shows only firing alerts, pages that keep the newest data, a model test that handles slow models, the report's decisions first, platform admins from the console, a My workspace guide |
| [0.7.1](https://github.com/capacityspclst/posterra/releases/tag/v0.7.1) | Safer Studio, installs tested before release | Studio reaches only Posterra's own services, every release installed and signed in to in CI, your own certificate authority, published sizing, installer fixes for Helm 4 and newer Ubuntu kernels, My workspace split into My agents, Access & requests and My usage & privacy |
| [0.7.0](https://github.com/capacityspclst/posterra/releases/tag/v0.7.0) | Coding agents, Posterra Code and skills | Coding agents API, Posterra Code for VS Code, skills with guidance levels, policies on agent actions, Admin console and My workspace views, key requests on Approvals |
| 0.6.0 | What AI costs, what it buys, and how it runs | Public demo, agents from Bedrock, Vertex AI, Foundry, Copilot Studio, Agentforce and more, AI on cards and expenses, budgets and forecasts, key governance, AI operations, value |
| 0.5.0 | Approvals, coding tools and an executive view | Loom becomes Posterra, redesigned console, approval before publishing, coding-tools keys, executive report, signed releases, demo mode |
| [0.4.0](https://github.com/capacityspclst/posterra/releases/tag/v0.4.0) | Control plane for all AI use | AI estate and usage, AI ledger, policies on OPA, agent inventory, savings, compliance packs, Ask Posterra, My AI |
| 0.3.0 | Observability and operations | OpenTelemetry tracing, Grafana and AIOps destinations, Health page |
| 0.2.0 | Cloud models, legal discovery, Connector Hub | 12 cloud providers behind the same aliases, tamper-evident prompt record, governed connections |
| 0.1.0 | Foundations and MVP | One Helm chart from laptop to DGX Spark, themed Studio, Posterra Admin Console |

Full notes in [CHANGELOG.md](CHANGELOG.md), also on the console's **Releases** page. Posterra Code, the VS Code extension, has its own releases (`posterra-code-v*`); the console links the version it expects.

## Contribute

Start with the [contributor guide](CONTRIBUTING.md) for a lightweight setup with synthetic demo data, platform tests and the pull request workflow.

## 📚 Documentation

| | |
|---|---|
| [Getting started](docs/install/first-steps.md) | Verify your install, add users, connect a model, and publish your first agent |
| [My workspace](docs/my-workspace.md) | For everyone who signs in: your agents, a key for your coding tools, your own use and what Posterra keeps |
| [Microsoft Entra ID connection](docs/connectors/microsoft-graph.md) | Register the app, grant Microsoft Graph permissions, and test the connection |
| 🏛️ [Architecture](docs/architecture.md) | Goals, technology choices, components, security model, deployment profiles |
| [Feature validation](docs/feature-validation.md) | Verified workflows, Beta status and remaining checks |
| 🗺️ [Delivery plan](docs/mvp-plan.md) | Phases, scope and exit checks |
| 🔧 [Posterra that runs itself](docs/runs-itself.md) | The plan, release by release: an easy start (Essentials, one-command install, emergency stop), then updates and backups that look after themselves, then automatic blocking |
| 🧾 [Decision records](docs/adr/) | 25 ADRs, from the builder choice to the licence, vendor-agnostic coding agents, a self-caring install and an easy start |
| 🧑‍💻 [Coding agents API](docs/ide-api.md) | Setup, alias capabilities and action checks for coding agents, with one Posterra key |
| 🧩 [Posterra Code](docs/posterra-code.md) | Posterra's VS Code coding agent: one Posterra key, any model, with a spend badge, rules and policies |
| 🗺️ [Coding agents plan](docs/vscode-extension.md) | How Posterra covers coding agents: stock tools, the API, Posterra Code, and a Cline fork as an option |
| 💼 [Posterra Enterprise](docs/enterprise.md) | Candidate paid features, each checked against upstream licences |
| 🔌 [Connectors](docs/connectors/README.md) | Microsoft Graph, ServiceNow, Workday, Salesforce, REST and MCP |
| [Guided install](docs/install/guided.md) | AKS, EKS and a Linux VM with a password you choose at setup |
| 📏 [Sizing](docs/install/sizing.md) | What an install uses, measured, and recommended machine sizes |
| 🎬 [Public demo](docs/public-demo.md) | The console with sample data, how it's built and hosted, and View as roles |
| 🚀 [Installation reference](docs/install/README.md) | Advanced Kubernetes, local and GPU installations, upgrades and troubleshooting |
| 📦 [Deploying](deploy/README.md) | Reference: profiles, what gets installed, settings |
| 🛠️ [Runbooks](docs/runbooks/) | Releasing, Entra ID, cloud keys, observability, service health, demos |

## 📄 License

Posterra is licensed under the [Apache License 2.0](LICENSE). Third-party components keep their own licences ([NOTICE](NOTICE)). How Posterra's licence was chosen, and the rules for paid Enterprise features, are in [docs/licensing.md](docs/licensing.md).

<p align="center"><sub>Posterra is built and supported by The Bayes Group.</sub></p>
