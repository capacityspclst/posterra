# ADR-0010: OpenTelemetry Collector as the observability hub

**Status:** Accepted · **Date:** 2026-11-30


## Context

Posterra needs end-to-end traceability that an AIOps team can operate: one trace from the client through Studio, the gateway, local or cloud models, and the Connector Hub's MCP tools; metrics and logs; cost per agent, user and provider (including cloud LLM providers and per-user keys); visibility of what leaves the cluster; links to the audit log; SLOs and alerts; and export to the organization's platform (often Azure Monitor, Splunk or Datadog). It must stay cloud-agnostic, run offline on a DGX Spark with about 11 GB of free memory, and use only open source features of LiteLLM.

Today LiteLLM and Langflow send traces to Langfuse through their own callbacks. Langfuse is good for LLM traces, cost and evals, but has no metrics, logs or alerting, and does not see ingress, infrastructure or connector spans.

## Decision

1. All Posterra services emit **OTLP** using the **OTel GenAI semantic conventions** plus a versioned set of `posterra.*` attributes, and propagate **W3C Trace Context and baggage** on every hop.
2. An **OpenTelemetry Collector** is the single hub (the upstream contrib image to start; a custom build with only the components we use later). One Deployment in the personal profile; DaemonSet agents plus a gateway Deployment in enterprise.
3. The collector runs two pipelines: a **content pipeline** to Langfuse (in-cluster only), and a redacted, content-free **ops pipeline** to the AIOps backends.
4. **Langfuse stays** the builder and reviewer view, fed through the collector rather than separate callbacks once parity is verified.
5. In-cluster ops backends (Prometheus, Grafana, optionally Loki and Tempo) are **optional tiers** (`minimal`, `standard`, `off`). Azure Monitor, Splunk, Datadog, ServiceNow and any OTLP backend are **AIOps destinations**: collector exporters and alert receivers that admins add, test and enable from the console. Grafana + OpenTelemetry is the open source option.
6. The PostgreSQL **audit log remains the system of record**; audit events carry trace ids and are also exported as OTel logs.

## Consequences

- Choosing or changing the AIOps vendor is configuration, not code, and the Spark and AKS run the same pipeline.
- One more always-on component (the collector, ~0.3 GB) and an optional ~1–2 GB stack in the personal profile.
- GenAI conventions are still marked experimental upstream, so attribute names are pinned and may need a migration later.
- Some propagation steps (Langflow's tracer, LiteLLM's `traceparent` handling and header forwarding, MCP `_meta`) must be verified on pinned versions before relying on them. See [observability.md](../observability.md) §13.

## Alternatives considered

- **Langfuse only:** no metrics, logs, alerting or infrastructure context. Not enough for AIOps.
- **Send straight to one vendor:** doesn't work offline on the Spark and ties dashboards and alerts to that vendor. It remains available as the `off` tier of this decision.
