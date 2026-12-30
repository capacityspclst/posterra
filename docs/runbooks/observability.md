# Runbook: observability

How to look at Posterra's telemetry and what to do when an alert fires. Design: [observability.md](../observability.md); destinations: [observability/destinations.md](../observability/destinations.md).

## Where things are

| What | Where |
|---|---|
| Dashboards, SLOs, alerts | Grafana at `http://grafana.<baseDomain>` (sign in with Posterra; platform admins are Grafana admins, others viewers). Folder **Posterra**: *Posterra overview*, *Posterra agents and connectors*, *Posterra models and cost*. |
| LLM traces with prompts and responses | Langfuse at `http://traces.<baseDomain>` (unchanged). |
| Traces and logs without content | Grafana → Explore → Tempo / Loki (tier `standard`), or your AIOps tool. |
| AIOps destinations, alert history | Console → **Observability**. |
| Trace of one audit record | Console → Activity: each record has a `trace_id`. Search for it in Tempo or your AIOps tool. API responses carry it in `X-Posterra-Trace-Id`. |

## Tiers (`observability.tier`)

- `minimal` (default): collector, Prometheus, Alertmanager and Grafana. Metrics, SLOs and alerts. About 1.3 GB of memory limits.
- `standard`: adds Loki (logs, 7 days) and Tempo (traces, 3 days). About 2.6 GB.
- `off`: only the collector, sending to AIOps destinations. About 0.4 GB.

`observability.enabled: false` removes everything, including the gateway's OTel callback.

## Verify telemetry delivery

1. Check the collector target in Prometheus and its last successful scrape. If the target is missing, confirm discovery before interpreting counters.
2. Compare receiver refusals and exporter failures by destination. A newly observed positive counter can give a zero rate. An absent series leaves the failure count unknown.
3. Check collector logs for rejected batches and dropped points. A permanent rejection can discard a batch even after the sender received success. A queue cannot recover permanently rejected points.
4. Check stored samples by final series labels and timestamp. Concurrent writers need different service instance IDs. Record affected intervals and reconcile before replaying ambiguous writes.

See the [alert proposal and test cases](../observability/integrity/README.md) for behavior under review.

## Alerts

| Alert | First checks |
|---|---|
| `PosterraGatewaySLOFastBurn` / `SlowBurn` | *Posterra models and cost*: which alias fails. Cloud provider outage or rate limit (429), a local model server down, or budgets exhausted (400). Gateway logs: `kubectl -n posterra logs deploy/posterra-litellm`. |
| `PosterraAgentSLOFastBurn` / `SlowBurn`, `PosterraAgentErrors` | *Posterra agents and connectors*: which agent. Open a failing trace (Langfuse or Tempo) and find the failing step: model, tool or knowledge. |
| `PosterraModelSlow`, `PosterraVllmQueueBacklog` | vLLM queue and KV cache panels. Lower concurrency, add a fallback alias, or move the alias to a bigger deployment (Console → Models). |
| `PosterraConnectorFailing` | Console → Connections → the connection → Test connection. Expired credentials are the usual cause. |
| `PosterraBudgetNearlySpent`, `PosterraSpendSpike` | Console → Keys. A spike on one agent key often means an agent looping on a tool; check its recent traces. |
| `PosterraCollectorDown` | `kubectl -n posterra get pods -l app.kubernetes.io/component=otel-collector`, then its logs. A bad destination overlay is the usual cause: fix or disable the destination on the console (the API rewrites the overlay). To start from scratch: `kubectl -n posterra patch configmap posterra-otel-collector-destinations --type merge -p '{"data":{"destinations.yaml":"{}"}}'` and restart the collector. |
| `PosterraTelemetryExportFailing` | Console → Observability: the destination shows *Failing*. Use **Test**. Check network egress from the cluster to the vendor. Check queue capacity and retry limits for temporary outages. Check permanent rejections separately. |

Thresholds are Helm values under `observability.alerts`.

## Common tasks

- **Silence an alert:** Grafana → Alerting → Silences (Alertmanager data source).
- **Add a destination from values** (first start only): `observability.destinations` with the same shape as the API; secrets as `${env:NAME}` with `observability.collector.extraEnvFrom`.
- **Check what the collector runs:** `kubectl -n posterra get configmap posterra-otel-collector -o jsonpath='{.data.base\.yaml}'` and `posterra-otel-collector-destinations`.
- **Re-apply destinations** after restoring a database: Console → Observability → **Apply again**.
