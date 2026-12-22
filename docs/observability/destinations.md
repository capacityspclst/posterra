# AIOps destinations

Posterra sends its telemetry to the tools your operations team already uses. Admins add destinations on the console's **Observability** page; each one becomes its own pipeline in the OpenTelemetry Collector, with its own retry queue, so a slow or broken destination never holds up the others or Grafana. Design: [observability.md](../observability.md) §6, decision: [ADR-0010](../adr/0010-opentelemetry-observability.md).

On **Observability**, use **Exporter delivery** to compare enabled telemetry destinations. Sent and failed counts add together spans, metric points and log records since the collector started. A failed send can later succeed on retry. Queue size shows the current backlog. **No measurement** means the collector supplied no value for that metric. The badge on a destination records the result of its most recent connection test.

What every destination receives:

- **Traces, metrics and logs** in OpenTelemetry format, after the ops pipeline has removed prompts, responses, tool arguments and results, and masked email addresses, card numbers, bearer tokens and API keys. People appear only as `posterra.user.pseudo_id` (a keyed hash), never by name.
- **Alerts** (alert destinations only): Posterra's built-in rules (SLO burn rates, agent and connector errors, model latency, spend spikes and budgets, the collector itself) go through Alertmanager to the Platform API, which stores them and forwards them. Resolved alerts are sent too.

Common steps for every destination:

1. **Observability → Add a destination**, pick the type and fill in the fields below.
2. **Test** sends one test span, metric, log or event with the values in the form, before anything is saved. Fix what it reports.
3. **Save and apply** stores the settings (secrets encrypted in the Platform API database), writes the collector's destinations ConfigMap and Secret, and restarts the collector. Telemetry buffered in the collector's queue is kept across the restart.

Secrets can also be written as `${env:NAME}`: the collector then reads them from its environment, for example from a Secret synced from Azure Key Vault with the External Secrets Operator and mounted with `observability.collector.extraEnvFrom`. The same works in `observability.destinations` in the Helm values, which creates destinations on first start.

## Any OTLP backend

Type **OpenTelemetry (OTLP)**. Works with Grafana Mimir, Loki and Tempo, Elastic, New Relic, Honeycomb, ServiceNow Cloud Observability, another OpenTelemetry Collector (for example your company's gateway collector), and anything else that accepts OTLP.

- **Endpoint:** the base URL, without `/v1/traces` (HTTP), or `host:port` (gRPC).
- **Headers:** one `name=value` per line, for example `api-key=...`. Values are stored as secrets.

## Grafana Cloud

Type **Grafana Cloud**. In the Grafana Cloud portal, open your stack, then **OpenTelemetry → Configure**. Copy the OTLP endpoint (`https://otlp-gateway-<region>.grafana.net/otlp`) and the instance ID, and create an access policy token with the `metrics:write`, `logs:write` and `traces:write` scopes.

## Azure Monitor

Type **Azure Monitor (Application Insights)**. Create or pick an Application Insights resource (workspace-based), and copy its **connection string** from the Overview page. Traces appear under Transaction search and the Application map, logs under `traces` in Log Analytics, and metrics under `customMetrics`. For alerts in Azure, create Azure Monitor alert rules on that data, or add a Teams or webhook destination for Posterra's own alerts.

## Splunk

Two types:

- **Splunk (HEC)** for Splunk Enterprise and Splunk Cloud Platform. Create an HTTP Event Collector token (**Settings → Data inputs → HTTP Event Collector**), and allow the index you name here. The endpoint ends in `/services/collector`. Traces, metrics and logs arrive as HEC events; use `sourcetype=otel` to find them.
- **Splunk Observability Cloud** for APM and Infrastructure Monitoring. Use your realm (for example `us1`) and an access token with the ingest scope.

## Datadog

Type **Datadog**. Pick your site (`datadoghq.com`, `datadoghq.eu`, `us3.datadoghq.com`, ...) and create an API key under **Organization settings → API keys**. Traces appear in APM under the Posterra service names (`posterra-gateway`, `posterra-studio`, `posterra-connector-hub`, `posterra-platform-api`), with trace metrics computed by the collector.

## Dynatrace

Type **Dynatrace** (traces and logs). Enter the environment URL, `https://<environment-id>.live.dynatrace.com` (or your ActiveGate); Posterra adds `/api/v2/otlp`. Create an API token with the `openTelemetryTrace.ingest` and `logs.ingest` scopes. Metrics are not sent: Dynatrace only accepts delta metrics, so use Dynatrace's Prometheus integration on Posterra's Prometheus instead, or add an OTLP destination with a `cumulativetodelta` gateway collector in between.

## ServiceNow

Type **ServiceNow Event Management** (alerts). Posterra sends each alert to `/api/global/em/jsonv2` as an event; Event Management turns it into an alert, deduplicated by the alert's fingerprint, and closes it when Posterra sends the resolved event. The user needs the `evt_mgmt_integration` role. Map `source = Posterra` and the `node`/`resource` fields in your event rules to create incidents for critical alerts.

For traces and metrics in ServiceNow Cloud Observability (formerly Lightstep), add an **OTLP** destination with its ingest endpoint and access token header (`lightstep-access-token=...`).

## PagerDuty

Type **PagerDuty** (alerts). In PagerDuty, add an **Events API v2** integration to the service, and copy its integration (routing) key. Firing alerts trigger incidents, resolved alerts resolve them (same dedup key).

## Microsoft Teams

Type **Microsoft Teams** (alerts). In the channel, add a **Workflow** from the "Post to a channel when a webhook request is received" template, and copy its URL. Posterra posts an Adaptive Card per alert, with a link to Grafana. (The older Office 365 connectors are retired by Microsoft.)

## Webhook

Type **Webhook** (alerts). Posterra POSTs JSON (`name`, `status`, `severity`, `summary`, `description`, `labels`, `starts_at`, `ends_at`, `fingerprint`, `url`) to the URL, with an optional bearer token. Use it for Opsgenie, Slack workflows, xMatters or your own automation.
