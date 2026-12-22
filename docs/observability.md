# Observability and traceability (OpenTelemetry)

**Status:** First build done (T1 to T3, most of T2) · **Date:** 2026-11-30 · **Decision record:** [ADR-0010](adr/0010-opentelemetry-observability.md)

This document proposes how Posterra gets end-to-end traceability on OpenTelemetry (OTel) standards, so that an AIOps team can run it: follow one request from the person to the model and the tools, see cost and tokens per agent, link what happened to the audit log, and alert on SLOs. It is planned to start once the connectors work (the Posterra Connector Hub, served to agents as MCP tools) has landed, because tool calls are a large part of what must be traced. It also takes into account the parallel work adding cloud LLM providers (Anthropic, OpenAI, Databricks and others) and per-user gateway keys.

Items marked **(verify)** depend on component behaviour that must be confirmed on a running cluster with the versions we pin. What is built, and how to run it, is in [Implementation status](#implementation-status) at the end; the runbook is [runbooks/observability.md](runbooks/observability.md) and the destination setup guides are in [observability/destinations.md](observability/destinations.md).

---

## 1. Recommendation in one paragraph

Make the **OpenTelemetry Collector the single hub** for all telemetry, and keep **backends pluggable** behind it as **AIOps destinations** an admin adds from the console: Grafana + OpenTelemetry as the open source option, and Azure Monitor, Splunk, Datadog, ServiceNow and any OTLP backend for enterprises. Every Posterra service emits OTLP with the **OTel GenAI semantic conventions** plus a small set of `posterra.*` attributes, and passes **W3C Trace Context** on every hop (Studio, gateway, model server, MCP tool, connector). The collector splits the stream in two: a **content pipeline** (prompts and responses allowed) that goes only to Langfuse inside the cluster, and an **ops pipeline** (no content, PII redacted) that goes to the AIOps backends. In the cluster, the ops backends are a small, optional **Prometheus + Loki + Tempo + Grafana** set; in an enterprise the same pipeline is pointed at **Azure Monitor, Splunk, Datadog or any OTLP backend** by changing values, not code. Langfuse stays the place builders and reviewers look at LLM traces, cost and evals; Grafana (or the enterprise tool) is where operators look at SLOs and alerts.

---

## 2. What AIOps teams typically need

| Need | What Posterra must provide |
|---|---|
| End-to-end tracing | One trace id from the client call to every model call, tool call and connector action, including fallbacks and retries. |
| Golden signals | Rate, errors and duration per service, per agent, per model alias and per connector. |
| GenAI signals | Tokens in/out, time to first token, time per output token, queue depth and KV-cache use on the model servers, fallback rate, guardrail blocks, budget and rate-limit hits. |
| Cost attribution | Tokens and cost per agent, workspace, user, key, provider, model and connector: real prices for cloud providers, an internal price for local GPU models. |
| Data egress visibility | Which requests (and which data classifications) went to a cloud provider or a SaaS system, and whether they were redacted first. |
| SLOs and alerting | SLO definitions, burn-rate alerts, routing to Teams, PagerDuty, ServiceNow or the team's tool. |
| Anomaly detection | Spikes in spend, latency, errors, guardrail hits or unusual tool use per agent. |
| Correlation | Logs, metrics and traces share trace ids and resource attributes, and audit records point to traces. |
| Export | Telemetry delivered to the enterprise platform (Splunk, Datadog, Azure Monitor, Dynatrace, Elastic, ServiceNow) without proprietary agents in our code. |
| Privacy | No prompts, responses, secrets or raw identities in operations tooling unless policy allows. |

---

## 3. Standards we follow

- **Transport:** OTLP (gRPC and HTTP) everywhere. No vendor SDKs in Posterra code.
- **Propagation:** W3C `traceparent`/`tracestate` and W3C `baggage`.
- **Resource attributes:** `service.name`, `service.version`, `service.namespace=posterra`, `deployment.environment.name` (`personal`, `enterprise`, ...), `k8s.*` added by the collector.
- **GenAI semantic conventions** (still marked *Development* upstream, so we pin the version and set `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental` where SDKs support it):

  | Span | `gen_ai.operation.name` | Key attributes |
  |---|---|---|
  | Agent run (a flow execution) | `invoke_agent` | `gen_ai.agent.id`, `gen_ai.agent.name`, `gen_ai.conversation.id` |
  | Model call | `chat`, `text_completion`, `embeddings` | `gen_ai.provider.name`, `gen_ai.request.model` (the alias), `gen_ai.response.model` (the real model), `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.response.finish_reasons`, `gen_ai.request.temperature`, `max_tokens` |
  | Tool call | `execute_tool` | `gen_ai.tool.name`, `gen_ai.tool.call.id`, `gen_ai.tool.type` |
  | Retrieval (Posterra Knowledge) | `embeddings` + a retrieval span | collection id, documents returned (no content) |

  Metrics: `gen_ai.client.token.usage`, `gen_ai.client.operation.duration`, and on the model server side `gen_ai.server.request.duration`, `gen_ai.server.time_to_first_token`, `gen_ai.server.time_per_output_token`.
- **MCP:** follow the emerging MCP semantic conventions (`mcp.method.name`, `mcp.session.id`, tool name) for tool spans, and carry trace context in MCP request `_meta` as well as HTTP headers **(verify** support in the MCP SDK version we pin**)**. The Connector Hub is Posterra code, so its MCP server spans are ours to define.
- **Content capture:** prompt and response content (`gen_ai.input.messages`, `gen_ai.output.messages`) is **off by default** in OTel. It is turned on only for the content pipeline to Langfuse (§6).

### Posterra attributes

A short, versioned contract, added as span attributes and propagated as baggage where marked:

| Attribute | Baggage | Source |
|---|---|---|
| `posterra.workspace.id` | yes | Platform API (workspace of the agent) |
| `posterra.agent.id`, `posterra.agent.version` | yes | Platform API publish record |
| `posterra.agent.stage` (`draft`, `published`) | yes | Posterra components |
| `posterra.user.pseudo_id` | yes | HMAC of the Keycloak `sub`, never the email |
| `posterra.gateway.key_alias` | no | LiteLLM key alias (never the key) |
| `posterra.gateway.key_type` (`agent`, `user`, `workspace`) | no | Gateway key metadata, so per-user keys and agent keys are told apart |
| `posterra.gateway.key_owner` | no | Pseudonymous id of the key's owner (agent id, or `posterra.user.pseudo_id` for a per-user key) |
| `posterra.egress` (`local`, `cloud`) | no | Gateway: whether the deployment that answered is outside the cluster |
| `posterra.guardrail.redacted` | no | Gateway: whether PII redaction changed the request before it left |
| `posterra.data.classification` | no | Knowledge collection or connection classification |
| `posterra.connector.id`, `posterra.connection.id`, `posterra.connector.action` | no | Posterra Connector component and Connector Hub |
| `posterra.connector.access` (`read`, `write`) | no | Connector Hub action metadata |
| `posterra.audit.event_id` | no | Set on spans that caused an audit event |

Baggage and `tracestate` are removed at every egress to an outside system (cloud LLM providers, SaaS APIs, external MCP servers), so they never leave the cluster. The gateway and the Connector Hub are the only egress points, which makes this enforceable in two places.

---

## 4. End-to-end trace propagation

```mermaid
sequenceDiagram
    autonumber
    participant U as Person / client app
    participant I as Ingress (nginx, OTel module)
    participant S as Studio (Langflow + Posterra components)
    participant G as Gateway (LiteLLM, otel callback)
    participant M as Model (vLLM / Ollama)
    participant T as Connector Hub (MCP)
    participant X as SaaS system
    participant C as OTel Collector

    U->>I: POST /api/v1/run/{flow}
    I->>S: traceparent (root span: http server)
    S->>S: span invoke_agent (agent, workspace, user baggage)
    S->>G: chat, traceparent + baggage
    G->>M: span chat (alias, real model, fallback attempts)
    M-->>G: tokens (vLLM: own spans and metrics)
    Note over G: cloud provider instead: client span,<br/>no traceparent or baggage sent out
    S->>T: span execute_tool, traceparent in HTTP + MCP _meta
    T->>X: connector action (baggage stripped)
    S-->>U: answer + X-Posterra-Trace-Id header
    I-)C: spans
    S-)C: spans, logs
    G-)C: spans
    M-)C: spans, metrics
    T-)C: spans (verify)
```

| Hop | How the trace continues | Effort |
|---|---|---|
| Client → ingress | ingress-nginx OpenTelemetry module starts or continues the trace and returns `traceresponse` | Values change |
| Ingress → oauth2-proxy → Studio | oauth2-proxy passes headers through (it creates no spans); Studio continues the trace | None |
| Studio (Langflow) | FastAPI server spans plus LangChain spans. Options, in order: Langflow's built-in OTel-based tracer pointed at the collector **(verify)**; or OTel Operator Python auto-instrumentation injected by an init container, which keeps the stock image (ADR-0006) | Spike |
| Posterra components | Our code: create the `invoke_agent`, `execute_tool` and retrieval spans with Posterra attributes, inject `traceparent` and `baggage` on every call to the gateway, Platform API and MCP servers | Our code |
| Studio → gateway | LiteLLM `otel` callback (open source) reads the incoming `traceparent`, so the gateway span is a child of the Studio span **(verify** on the pinned version**)**. Fallback attempts appear as sibling child spans | Values change |
| Gateway → vLLM | vLLM `--otlp-traces-endpoint` continues the trace from the gateway's `traceparent` and adds server-side timings. Ollama has no tracing; the gateway span covers it | Values change |
| Gateway → cloud provider (Anthropic, OpenAI, Azure OpenAI, Databricks, ...) | The gateway span records `gen_ai.provider.name`, the real model, tokens, cost and `posterra.egress=cloud`. No trace headers or baggage are sent to the provider; the provider's own request id is kept as a span attribute so a vendor support case can be matched **(verify** LiteLLM does not forward incoming headers to providers on the pinned version**)** | Values change |
| Studio → Connector Hub → SaaS | The Posterra Connector component calls the Hub's MCP server with `traceparent` in HTTP headers and MCP `_meta`. The Hub (Posterra code, FastAPI like the Platform API) creates an `execute_tool` server span per action, a client span per SaaS call with baggage stripped, and its audit record carries the trace id. Token fetches (OAuth client credentials) are their own spans so slow identity providers show up | Our code, small |
| Connector Hub → external MCP server | Client span with `mcp.*` attributes; trace context is not forwarded outside the organization unless the connection is marked internal | Our code |
| Agent → agent (Posterra Agent Call) | The called agent's run is a child span of the caller | Our code |
| Platform API | FastAPI and SQLAlchemy instrumentation; audit events carry the current trace id | Our code |
| Keycloak | Keycloak's built-in OTel tracing (optional; useful for sign-in latency) | Values change |
| LangGraph runtime (Phase 5) | Same instrumentation. A run that pauses for human approval stores its `traceparent` in the checkpoint and resumes as a new trace with a span link to the original | Later |

Every response from a published agent returns `X-Posterra-Trace-Id`, so a support ticket can quote it and an operator can open the trace.

---

## 5. Collector topology

### Personal profile (DGX Spark, laptop)

One collector **Deployment** (gateway mode) in `posterra-observability`. All services send OTLP to it. It adds Kubernetes attributes, redacts, batches and fans out. No DaemonSet: container logs come in over OTLP from our own services, and the few third-party logs we need are read with a small `filelog` receiver only if Loki is on.

### Enterprise profile (AKS or any cluster)

```mermaid
flowchart LR
    subgraph Node["Each node"]
        APPS[Posterra pods<br/>OTLP]
        AG[Collector agent<br/>DaemonSet<br/>k8sattributes, filelog,<br/>kubeletstats, hostmetrics]
    end
    APPS --> AG
    AG -->|loadbalancing exporter<br/>by trace id| GW
    subgraph GWS["Collector gateway (Deployment, HPA, 2+)"]
        GW[receivers] --> P1[memory_limiter, redaction,<br/>tail_sampling, transform]
        P1 --> CP[content pipeline]
        P1 --> OP[ops pipeline]
    end
    CP --> LF[Langfuse<br/>OTLP endpoint]
    OP --> IN[In-cluster Prometheus /<br/>Tempo / Loki]
    OP --> AZ[Azure Monitor]
    OP --> SP[Splunk HEC]
    OP --> DD[Datadog]
    OP --> OT[Any OTLP backend]
```

- **Agents** (DaemonSet) collect node and pod metrics and container logs, and forward everything to the gateway with the `loadbalancing` exporter keyed on trace id, so tail sampling sees whole traces.
- **Gateway** (Deployment, HPA) does memory limiting, redaction, tail sampling and export. Exporters use persistent sending queues (`file_storage`) so a backend outage doesn't lose data.
- **Distribution:** a small custom collector built with the OpenTelemetry Collector Builder, containing only the receivers, processors and exporters we use, multi-arch (amd64 and arm64). Smaller image and attack surface than `otelcol-contrib`.
- **OTel Operator:** optional. Use it only if the Langflow spike needs injected auto-instrumentation. It is not required for the collector itself.
- **Sampling:** keep 100% of traces with errors, guardrail blocks, fallbacks or high latency, and 100% of GenAI spans' metrics; sample the rest (start at 25% in enterprise, 100% in personal). Metrics are computed **before** sampling (spanmetrics connector), so SLOs stay exact.

---

## 6. Backends

### Options

| | A. Langfuse only | **B. Collector hub, Langfuse + pluggable ops backends (recommended)** | C. Collector straight to an enterprise vendor |
|---|---|---|---|
| What | Keep LiteLLM and Langflow's Langfuse callbacks; add OTLP into Langfuse | Collector fans out: content to Langfuse, ops to Prometheus/Tempo/Loki/Grafana in-cluster and/or a vendor | Collector sends everything to Azure Monitor, Datadog or Splunk; Langfuse kept for LLM content |
| End-to-end traces | LLM and agent spans only; no ingress, infra or connector context | Full | Full |
| Metrics and logs | None (Langfuse is traces only) | Yes | Yes |
| SLOs, alerts | No | Yes, in-cluster or in the vendor | Yes, in the vendor |
| Works offline on the Spark | Yes | Yes | No |
| Extra memory (personal) | ~0 | ~1.2–2.5 GB (tiers below) | ~0.3 GB (collector only) |
| Lock-in | Low | Lowest | Vendor-specific dashboards and alerts |
| Fits AIOps | Poorly | Well | Well, if the org already has the vendor |

**Recommendation: B.** It is the only option that works the same on a disconnected Spark and on AKS, and C is just B with the in-cluster backends switched off. Choosing a vendor becomes a values change.

### Why keep Langfuse

Langfuse is still the best place to read an LLM conversation, compare prompt versions, track cost per agent and run evals, and it already accepts OTLP traces (`/api/public/otel`) and understands the GenAI conventions. It is not an operations tool: it has no metrics, logs or alerting. So it stays the **builder and reviewer view**, fed by the collector instead of by separate callbacks, which gives Langfuse and Tempo the same trace ids.

Change in the chart: replace LiteLLM's `langfuse` callback with `otel` to the collector, and point Langflow's tracer at the collector, once the spike shows Langfuse renders cost, tokens and nesting as well as with the native callbacks **(verify)**. Until then both can run side by side.

### In-cluster ops stack and the Spark's memory

About 11 GB is free on the shared Spark, so the in-cluster stack comes in tiers. Figures are memory limits; typical use is about half.

| Tier | Components | Limits | Use |
|---|---|---|---|
| `minimal` | Collector, Prometheus (7-day retention), Grafana | ~1.3 GB | Default on the shared Spark: metrics, SLOs, alerts; traces in Langfuse |
| `standard` | + Loki (single binary), + Tempo (monolithic, local disk, 3-day retention) | ~2.5 GB | Default on a dedicated Spark or laptop with 32 GB+ |
| `off` | Collector only, exporting to a vendor | ~0.3 GB | Enterprise with an existing AIOps platform |

Langfuse's existing ClickHouse (4 GB limit) is not reused as a trace store for ops data, to keep Langfuse upgrades independent. VictoriaMetrics can replace Prometheus if memory gets tight; it speaks the same query language.

### AIOps destinations (first-class, John's priority)

Exporting to the organization's AIOps platform is a first-class feature, not an afterthought. Each platform is an **AIOps destination**: a typed entry, like a connector in the Connector Hub, that an admin adds from the console with its endpoint and credentials, a **Test destination** button (sends a synthetic trace, metric, log and alert and reports what arrived), and a choice of signals to send. The Platform API turns the enabled destinations into collector exporters and alert receivers. Several destinations can be on at once (for example Grafana in the cluster plus Splunk for the SOC). All of them receive only the ops pipeline (no prompt content, §10).

| Destination | Traces | Metrics | Logs | Alerts and events | How |
|---|---|---|---|---|---|
| **Grafana + OpenTelemetry (open source default)** | Tempo | Prometheus | Loki | Alertmanager / Grafana alerting | In-cluster tiers above; no account or licence. Also works against an existing Grafana, Mimir, Loki or Tempo, or Grafana Cloud over OTLP |
| **Azure Monitor** | Application Insights | Azure Monitor Managed Prometheus (remote write) or App Insights | Log Analytics | Azure Monitor alerts (dynamic thresholds) | `azuremonitor` exporter, or OTLP ingestion where available in the region; Azure Managed Grafana optional. Credentials through Workload Identity or a connection string in Key Vault |
| **Splunk** | Splunk APM (Observability Cloud) or HEC | Splunk Infrastructure Monitoring or HEC | Splunk Enterprise / Cloud via HEC | Splunk ITSI / On-Call | `splunk_hec` exporter for Splunk Enterprise and Cloud; OTLP for Splunk Observability Cloud |
| **Datadog** | APM | Metrics | Logs | Monitors, Watchdog | `datadog` exporter plus `datadog` connector for APM stats; no Datadog agent needed |
| **ServiceNow** | Cloud Observability (OTLP) | Cloud Observability (OTLP) | (optional) | **ITOM Event Management**: alerts become events, then incidents | Telemetry over OTLP to ServiceNow Cloud Observability where licensed; alerts from Alertmanager or the in-use platform posted to the Event Management API with the trace id, agent, workspace and a link back to the trace |
| **Dynatrace, Elastic, New Relic, Honeycomb, any OTLP backend** | yes | yes | yes | in the vendor | Generic **OTLP destination**: endpoint, headers, TLS |
| **PagerDuty, Opsgenie, Microsoft Teams, email** | | | | yes | Alert receivers only |
| **SIEM (Sentinel, Splunk ES, QRadar)** | | | Audit and security logs | | Audit events as OTel logs (§9), never sampled |

First batch to build: Grafana + OTel (open source), Azure Monitor, Splunk, Datadog, ServiceNow Event Management, and the generic OTLP destination, which covers most of the rest. Each one gets a mock or test endpoint in CI, the same way the Connector Hub tests against mock SaaS APIs, because we have no vendor accounts yet.

---|---|
| Azure Monitor | `azuremonitor` exporter (Application Insights traces, logs, metrics), or OTLP to Azure Monitor where available; metrics to Azure Managed Prometheus by remote write; Azure Managed Grafana can read both. Credentials through Workload Identity or a connection string in Key Vault |
| Splunk | `splunk_hec` exporter for logs, traces and metrics (Splunk Observability Cloud also takes OTLP) |
| Datadog | `datadog` exporter plus the `datadog` connector for APM stats |
| Dynatrace, Elastic, New Relic, Honeycomb, Grafana Cloud | Native OTLP |
| ServiceNow / event management | Alerts from Alertmanager or the vendor by webhook |
| SIEM | Audit and security logs as OTel logs to the SIEM's endpoint (often the same Splunk or Sentinel) |

---

## 7. Metrics and logs

**Metrics (Prometheus names in brackets where a component has its own):**

- *Agents:* runs, errors and duration per agent and workspace (spanmetrics from `invoke_agent`), tool calls, errors and latency per connector, connection and action (from Connector Hub spans), OAuth token failures, and write actions per agent.
- *Gateway:* request rate, errors by status (429 rate limits, 400 budget exceeded, 5xx), latency per alias, provider and real model, provider rate limits and outages, fallbacks taken (including cloud-to-local), requests by `posterra.egress`, guardrail blocks, tokens and cost. Derived from gateway spans with the spanmetrics connector, so we don't depend on LiteLLM's own Prometheus endpoint (which has been an enterprise feature in some versions; **verify** for the pinned version).
- *Model servers:* vLLM's native metrics (running and waiting requests, KV-cache use, time to first token, time per output token, prompt and generation tokens). GPU use and memory from DCGM exporter where supported, otherwise `nvidia-smi` based exporter on the Spark **(verify** GB10 support**)**.
- *Platform:* kube-state-metrics, kubelet stats, PostgreSQL and Valkey exporters (enterprise or `standard` tier).

**Logs:** all Posterra services log JSON with `trace_id`, `span_id`, `service.name` and the Posterra attributes, sent over OTLP. Third-party container logs are read by `filelog` and parsed. Loki (or the vendor) stores them; Grafana links a log line to its trace and back.

---

## 8. Cost and token attribution

- **Source of truth for spend stays the gateway's spend log** (PostgreSQL), which already records key, alias, real model, tokens and cost. Budgets keep working from it.
- **Telemetry carries the same numbers** on gateway spans (`gen_ai.usage.*`, plus a cost attribute) with `posterra.workspace.id`, `posterra.agent.id`, `posterra.user.pseudo_id` and the key type and owner, so dashboards can slice by agent, workspace, user, key, provider, model and connector, and Langfuse shows cost per trace.
- **Cloud providers use real prices.** LiteLLM's price map covers Anthropic, OpenAI and Azure OpenAI; providers it prices poorly (for example Databricks, which bills in DBUs, or negotiated enterprise rates) get explicit per-token prices on the deployment, set from the console. Cached-token and reasoning-token counts are recorded separately where the provider reports them, since they price differently.
- **Per-user keys.** When a person calls the gateway with their own key (not through an agent), spend is attributed to the user and their workspace. An agent run started by a person stays attributed to the agent's key, with the person as `posterra.user.pseudo_id`, so "who triggered it" and "who pays" are both answerable.
- **Local models get an internal price.** Set `input_cost_per_token` and `output_cost_per_token` on each local deployment in LiteLLM from a GPU-hour chargeback rate, so local usage shows a cost and can be compared with cloud models. The rate is a console setting.
- **Reconciliation:** a nightly Platform API job compares spend-log totals with telemetry totals per agent and flags drift above 2%, which catches lost telemetry.

---

## 9. Audit linkage

- The **audit log stays in PostgreSQL** as the system of record (it must not be sampled or redacted away). Each audit event gains `trace_id` and `span_id` columns, filled from the current span in the Platform API.
- Spans that cause an audit event (publish, key change, model switch, connector approval) carry `posterra.audit.event_id`.
- Audit events are also emitted as **OTel log records** to the SIEM pipeline, never sampled.
- Runtime actions with side effects (a connector writing to a SaaS system) are both traced and recorded as audit events with the agent, connection and trace id, so a reviewer can go from "who changed this ticket" to the full agent trace.
- The console's audit page links each event to its trace (Langfuse or Grafana, by profile).

---

## 10. PII and content protection

Defence in layers:

1. **Don't capture by default.** OTel content capture is off; prompts and responses reach telemetry only on the content pipeline, and only for workspaces whose policy allows it (a per-workspace setting in the console, defaulting to on in `personal`, off for Confidential and Restricted data in `enterprise`).
2. **Content stays in the cluster.** The content pipeline exports only to Langfuse, which sits behind Keycloak with project-level access. The ops pipeline drops all `gen_ai.*.messages`, tool arguments and results.
3. **Collector redaction** on the ops pipeline: an allow-list of attributes (`redaction` processor), hashing of anything identity-like, removal of `Authorization`, cookies and URL query strings, and pattern masking (emails, card numbers, tokens) on log bodies with `transform`.
4. **Pseudonymous users.** Telemetry carries `posterra.user.pseudo_id` (HMAC of the Keycloak subject with a platform secret). The Platform API can resolve it back for an authorised investigation, and the mapping is audited.
5. **Prompts sent to cloud providers are a separate control from telemetry.** Whether a request may go to a cloud model is decided by the gateway (data classification policy, Presidio redaction) in the cloud-providers work. Telemetry makes it visible: every gateway span records `posterra.egress`, the provider, the classification and `posterra.guardrail.redacted`, never the redacted text. An alert fires if a Confidential or Restricted request is ever answered by a cloud deployment (for example after a misconfigured fallback chain).
6. **Retention** per backend set in values (for example 30 days for traces, 90 for metrics, audit per policy).

---

## 11. SLOs, alerting and anomaly detection

**Starting SLOs (targets to be agreed with the AIOps team):**

| SLO | Indicator | Starting target |
|---|---|---|
| Published agent availability | Non-5xx agent runs / all runs | 99.5% over 28 days |
| Agent latency | Runs under the agent's latency budget (p95) | 95% |
| Gateway availability | Successful model calls after fallbacks / all calls | 99.9% |
| Time to first token (`agent-default`) | Calls with TTFT under 2 s (Spark) | 95% |
| Tool reliability | Successful tool calls / all tool calls, per connector | 99% |
| Telemetry pipeline | Spans dropped by the collector | < 0.1% |

- SLOs are written as code (Sloth or Pyrra) and generate Prometheus recording and multi-window burn-rate alert rules; the same SLO files can be translated for a vendor later.
- **Alerting:** Alertmanager (or Grafana alerting) routes by severity to Teams, email, PagerDuty or a ServiceNow webhook. Alert rules ship with the chart.
- **Anomaly detection:** in the cluster, simple and explainable rules: spend per agent above its recent baseline (z-score over a 7-day window), budget burn rate, sudden rises in errors, latency, fallbacks, guardrail blocks or calls to a tool an agent rarely uses. Machine-learning anomaly detection is left to the enterprise platform (Azure Monitor dynamic thresholds, Datadog Watchdog, Splunk ITSI), which all work on the exported data.
- **Dashboards shipped with the chart:** Platform overview, Agent detail, Gateway and models, Connectors, Cost, SLOs, Telemetry pipeline health.

---

## 12. Admin console

Consistent with ADR-0005, admins never edit collector YAML:

- **Observability page:** pipeline health (collector up, queue size, drops), tier on/off, retention, sampling rate.
- **AIOps destinations page:** add Grafana (in-cluster or existing), Azure Monitor, Splunk, Datadog, ServiceNow or a generic OTLP endpoint; pick signals; **Test destination**; credentials go to the secrets store; the Platform API renders the collector configuration and alert receivers as desired state and rolls the collector. Destination health (last successful send, queue size, rejects) is shown per destination.
- **Content capture policy** per workspace (§10).
- **Trace links** from agents, the audit log and gateway spend views.

---

## 13. Delivery plan

Starts after the connectors work. Rough sizes for one engineer.

| Step | Scope | Size |
|---|---|---|
| T0 Spike | Verify the **(verify)** items on pinned versions: Langflow tracer to OTLP, LiteLLM `otel` callback, incoming `traceparent` and no header forwarding to cloud providers, Langfuse OTLP rendering and cost (including cloud prices), vLLM tracing, MCP `_meta` propagation, GPU metrics on the Spark | 3–4 days |
| T1 Traces | Collector (personal), Posterra attribute contract, Posterra components and Platform API instrumentation, gateway and vLLM tracing, Langfuse via the collector, `X-Posterra-Trace-Id` | 1–1.5 weeks |
| T2 Metrics, logs, SLOs and AIOps destinations | Grafana + OTel tiers (`minimal`, `standard`), spanmetrics, dashboards, SLOs and alerts, JSON logs with trace ids; AIOps destinations first batch (Azure Monitor, Splunk, Datadog, ServiceNow Event Management, generic OTLP) with the console page, Test destination and CI mocks | 2–2.5 weeks |
| T3 Tools and audit | Connector Hub instrumentation and MCP propagation, egress attributes and the classification alert, audit `trace_id`, audit as OTel logs, redaction rules and tests | 1 week |
| T4 Enterprise scale | Agent DaemonSet + gateway topology, tail sampling, persistent queues, more destinations on demand, cost reconciliation | 1 week |
| T5 Later | LangGraph runtime instrumentation with span links, Langfuse evals tied to traces, anomaly rules tuned on real data | With Phase 5 |

**Exit check:** on the Spark, a published agent that calls a model (with a forced fallback) and a connector produces one trace visible in Langfuse (with content) and in Grafana (without content), its cost appears per agent and workspace, an SLO burn alert fires when the model server is stopped, and switching the destination to Azure Monitor is a values change.

---

## 14. Questions for the AIOps owners

1. ~~Which platform does the AIOps team use?~~ Answered: support the key platforms (Azure Monitor, Splunk, Datadog, ServiceNow and others) as destinations, with Grafana + OpenTelemetry as the open source option (§6).
2. May prompts and responses ever leave the cluster for operations tooling, or only metadata? (Separate from whether they may go to a cloud model, which the gateway's policy decides.)
3. Retention and data-residency rules for traces, logs and audit records.
4. SLO targets and where alerts go (Teams, PagerDuty, ServiceNow).
5. Any compliance driver for AI logging (for example the EU AI Act record-keeping duties, SOC 2, internal model risk policy) that sets what must be kept and for how long.

---

## Implementation status

Built in the first pass (chart values under `observability`, default tier `minimal`):

| Area | What exists | Where |
|---|---|---|
| Collector | `otel/opentelemetry-collector-contrib` (pinned), one Deployment. Base config from the chart, destinations overlay owned by the Platform API, merged with two `--config` flags. Ops pipelines end in `forward` connectors that each destination reads from, so one broken destination never blocks another. Content-free ops pipeline: content attributes deleted, emails, card numbers, bearer tokens and API keys masked in attributes and log bodies. Optional content pipeline to Langfuse (`langfuseOtlp`). `span_metrics` connector for RED metrics. Persistent queue (`file_storage`). | `templates/_otel-config.tpl`, `templates/observability-collector.yaml` |
| Built-in backends | Prometheus (OTLP receiver, 7 days), Alertmanager, Grafana (behind the sign-in proxy, signs in with Keycloak over OpenID Connect, platform admins are Grafana admins), and in `standard` Loki and Tempo with trace-to-logs links. | `templates/observability-backends.yaml` |
| Rules and dashboards | Recording rules, multi-window burn-rate SLO alerts, agent, model, connector, vLLM, budget, spend-spike and pipeline alerts, with promtool unit tests. Three dashboards: overview, agents and connectors, models and cost. | `observability/rules/`, `observability/dashboards/` |
| Services | Platform API and Connector Hub: OTel SDK (traces, metrics, logs), JSON logs with trace ids, `X-Posterra-Trace-Id`, extract-only baggage, `posterra.user.pseudo_id`, audit records with `trace_id` and exported as OTel logs, `execute_tool` spans per Connector Hub call. Gateway: LiteLLM `otel` callback without message content. Studio: standard OTel environment, and Posterra components pass `traceparent` to the gateway and the Connector Hub. vLLM: scraped through pod annotations. | `platform-api/posterra_platform/telemetry.py`, `connectors/hub.py`, `studio/posterra_client.py` |
| AIOps destinations | OTLP, Grafana Cloud, Azure Monitor, Splunk HEC, Splunk Observability, Datadog, Dynatrace, and alert destinations ServiceNow Event Management, PagerDuty, Microsoft Teams, webhook. Test before save, apply with collector restart, per-destination send and failure counts, alert history with delivery results. | `observability.py`, `routers/observability.py`, console **Observability** page |
| Cost | Per-key spend and budget gauges (`posterra_gateway_key_spend_usd`, `posterra_gateway_key_budget_usd`) by key alias, agent and workspace. | `observability.spend_loop` |

How it was checked: the collector config for every tier, with every destination type in the overlay, passes `otelcol-contrib validate`; Prometheus, Alertmanager and Loki configs pass their own checks; the rules pass `promtool test rules`; and an end-to-end run against real collector, Prometheus, Loki and Tempo binaries showed span metrics with the expected labels, the recording rules, redacted attributes in Tempo and redacted log bodies with trace ids in Loki. Every dashboard query was run against that Prometheus.

Not done yet, or still to verify on a cluster:

- LiteLLM (`otel` callback, pinned version): checked against a real proxy. It honours the incoming `traceparent` and names the model call span `litellm_request` only **without** the GenAI semconv opt-in (with it, spans are named `chat <model>`), so the gateway runs with `OTEL_SEMCONV_STABILITY_OPT_IN=http`. The alias is `litellm.model_group` (a span metrics dimension); `gen_ai.request.model` is the real model. With `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false` no message content is sent; the collector strips it and the request metadata LiteLLM attaches (headers, IPs, user emails) anyway. The CI smoke test now fails if gateway spans don't reach Prometheus.
- **(verify)** Langflow's OpenTelemetry tracer exports through the standard `OTEL_*` variables and names its run span `flow.execute` with a `flow_id` attribute; the agent dashboards and SLOs depend on it.
- **(verify)** The Platform API image includes the OTel packages (added to `pyproject.toml`).
- Grafana starts in the CI smoke run (sign-in with Keycloak over OpenID Connect: Grafana refuses a JWT key URL without https).
- Not built: agent DaemonSet and tail sampling (T4), egress classification alert, per-workspace content capture policy, MCP `_meta` propagation, Langfuse fed only through the collector.

