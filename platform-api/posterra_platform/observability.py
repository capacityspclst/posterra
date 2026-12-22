"""AIOps destinations: where Posterra's telemetry and alerts go.

An admin adds a destination on the console's Observability page (Grafana
Cloud, Azure Monitor, Splunk, Datadog, Dynatrace, ServiceNow, PagerDuty,
Teams, any OTLP backend), presses Test destination, and turns it on. This
module:

- describes each destination type (form fields, signals it can take),
- renders the enabled destinations into an OpenTelemetry Collector config
  overlay plus a Secret with their credentials (`render`),
- probes a destination directly with a harmless test call (`probe`),
- forwards Alertmanager alerts to alert destinations (`deliver_alert`),
- keeps a snapshot of gateway spend per key as OTel metrics (`spend_loop`).

Telemetry destinations only ever receive the collector's ops pipeline: no
prompts, responses or tool data, and identities only as pseudonyms
(docs/observability.md §10).

How the overlay plugs in: the chart's collector config ends each ops pipeline
in a `forward/<signal>` connector. The overlay adds one pipeline per
destination and signal that reads from that connector, so the chart's own
pipelines never have to be rewritten.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from .telemetry import pseudo_id

log = logging.getLogger("posterra.observability")

TELEMETRY = ("traces", "metrics", "logs")
SIGNALS = (*TELEMETRY, "alerts")
FORWARD = {s: f"forward/{s}" for s in TELEMETRY}
ENV_PREFIX = "POSTERRA_DEST_"


@dataclass(frozen=True)
class Field:
    """One setting of a destination type, as the console's form shows it: label, help,
    whether it is secret or required, its default and the kind of input.
    """

    name: str
    label: str
    help: str = ""
    secret: bool = False
    required: bool = True
    default: str = ""
    placeholder: str = ""
    # text | url | select | textarea
    kind: str = "text"
    options: tuple[str, ...] = ()

    def public(self) -> dict[str, Any]:
        """This field for the console's form."""
        return {
            "name": self.name,
            "label": self.label,
            "help": self.help,
            "secret": self.secret,
            "required": self.required,
            "default": self.default,
            "placeholder": self.placeholder,
            "kind": self.kind,
            "options": list(self.options),
        }


@dataclass(frozen=True)
class DestinationType:
    """A kind of place Posterra sends telemetry or alerts to (OTLP, Grafana Cloud,
    Azure Monitor, Datadog, Dynatrace, Splunk, ServiceNow, PagerDuty, Teams or a
    webhook): which signals it takes and the fields it needs.
    """

    type: str
    name: str
    vendor: str
    description: str
    signals: tuple[str, ...]
    fields: tuple[Field, ...]
    docs: str = ""

    def public(self) -> dict[str, Any]:
        """This type for the console's Add destination form."""
        return {
            "type": self.type,
            "name": self.name,
            "vendor": self.vendor,
            "description": self.description,
            "signals": list(self.signals),
            "fields": [f.public() for f in self.fields],
            "docs": self.docs,
        }


_TLS = Field(
    "insecure_tls",
    "Skip TLS certificate check",
    "Only for test systems with self-signed certificates.",
    required=False,
    default="no",
    kind="select",
    options=("no", "yes"),
)
DD_SITES = (
    "datadoghq.com",
    "us3.datadoghq.com",
    "us5.datadoghq.com",
    "datadoghq.eu",
    "ap1.datadoghq.com",
    "ddog-gov.com",
)

TYPES: dict[str, DestinationType] = {
    t.type: t
    for t in (
        DestinationType(
            "otlp",
            "OpenTelemetry (OTLP)",
            "Any vendor",
            "Any backend that accepts OTLP: Grafana Mimir, Loki and Tempo, Elastic, New Relic, Honeycomb, "
            "ServiceNow Cloud Observability, Splunk Observability Cloud, or another OpenTelemetry Collector.",
            TELEMETRY,
            (
                Field(
                    "endpoint",
                    "Endpoint",
                    "Base URL; Posterra adds /v1/traces, /v1/metrics, /v1/logs for HTTP.",
                    kind="url",
                    placeholder="https://otlp.example.com:4318",
                ),
                Field("protocol", "Protocol", default="http", kind="select", options=("http", "grpc")),
                Field(
                    "headers",
                    "Headers",
                    "One per line, Name: value. Use it for API keys.",
                    secret=True,
                    required=False,
                    kind="textarea",
                    placeholder="api-key: ...",
                ),
                _TLS,
            ),
            "docs/observability/destinations.md#any-otlp-backend",
        ),
        DestinationType(
            "grafana-cloud",
            "Grafana Cloud",
            "Grafana Labs",
            "Traces, metrics and logs to a Grafana Cloud stack through its OTLP gateway. For a self-hosted "
            "Grafana stack, use the built-in tier or an OTLP destination.",
            TELEMETRY,
            (
                Field(
                    "endpoint",
                    "OTLP endpoint",
                    "From the stack's OpenTelemetry tile.",
                    kind="url",
                    placeholder="https://otlp-gateway-prod-eu-west-2.grafana.net/otlp",
                ),
                Field("instance_id", "Instance ID", placeholder="123456"),
                Field("token", "Access policy token", secret=True),
            ),
            "docs/observability/destinations.md#grafana-cloud",
        ),
        DestinationType(
            "azure-monitor",
            "Azure Monitor",
            "Microsoft",
            "Traces, metrics and logs to Application Insights (and its Log Analytics workspace). Alerts, "
            "dynamic thresholds and workbooks are then set up in Azure.",
            TELEMETRY,
            (
                Field(
                    "connection_string",
                    "Connection string",
                    "Application Insights resource, Overview page.",
                    secret=True,
                    placeholder="InstrumentationKey=...;IngestionEndpoint=https://...",
                ),
            ),
            "docs/observability/destinations.md#azure-monitor",
        ),
        DestinationType(
            "splunk-hec",
            "Splunk (HEC)",
            "Splunk",
            "Splunk Enterprise or Splunk Cloud Platform through the HTTP Event Collector.",
            TELEMETRY,
            (
                Field(
                    "endpoint", "HEC URL", kind="url", placeholder="https://splunk.example.com:8088/services/collector"
                ),
                Field("token", "HEC token", secret=True),
                Field("index", "Index", required=False, placeholder="posterra"),
                Field("sourcetype", "Source type", required=False, default="otel"),
                _TLS,
            ),
            "docs/observability/destinations.md#splunk",
        ),
        DestinationType(
            "splunk-observability",
            "Splunk Observability Cloud",
            "Splunk",
            "APM traces and infrastructure metrics to Splunk Observability Cloud.",
            ("traces", "metrics"),
            (
                Field("realm", "Realm", placeholder="us1"),
                Field("token", "Access token (ingest)", secret=True),
            ),
            "docs/observability/destinations.md#splunk",
        ),
        DestinationType(
            "datadog",
            "Datadog",
            "Datadog",
            "Traces (with APM stats), metrics and logs to Datadog. No Datadog Agent is needed.",
            TELEMETRY,
            (
                Field("site", "Site", default="datadoghq.com", kind="select", options=DD_SITES),
                Field("api_key", "API key", secret=True),
            ),
            "docs/observability/destinations.md#datadog",
        ),
        DestinationType(
            "dynatrace",
            "Dynatrace",
            "Dynatrace",
            "Traces and logs to a Dynatrace environment over OTLP.",
            ("traces", "logs"),
            (
                Field(
                    "environment_url", "Environment URL", kind="url", placeholder="https://abc12345.live.dynatrace.com"
                ),
                Field("token", "API token", "Scopes: openTelemetryTrace.ingest, logs.ingest.", secret=True),
            ),
            "docs/observability/destinations.md#dynatrace",
        ),
        DestinationType(
            "servicenow",
            "ServiceNow Event Management",
            "ServiceNow",
            "Posterra alerts become ServiceNow events (and incidents, by your alert rules), with the agent, "
            "workspace and a link back to the trace. Resolved alerts close the event.",
            ("alerts",),
            (
                Field("instance_url", "Instance URL", kind="url", placeholder="https://example.service-now.com"),
                Field("username", "User", "Needs the evt_mgmt_integration role."),
                Field("password", "Password", secret=True),
            ),
            "docs/observability/destinations.md#servicenow",
        ),
        DestinationType(
            "pagerduty",
            "PagerDuty",
            "PagerDuty",
            "Posterra alerts open and resolve PagerDuty incidents (Events API v2).",
            ("alerts",),
            (Field("routing_key", "Integration (routing) key", secret=True),),
            "docs/observability/destinations.md#pagerduty",
        ),
        DestinationType(
            "teams",
            "Microsoft Teams",
            "Microsoft",
            "Posterra alerts posted to a Teams channel through a Workflows webhook.",
            ("alerts",),
            (Field("webhook_url", "Workflow webhook URL", secret=True, kind="url"),),
            "docs/observability/destinations.md#microsoft-teams",
        ),
        DestinationType(
            "webhook",
            "Webhook",
            "Any vendor",
            "Posterra alerts as JSON (Alertmanager format) to any URL, for example Opsgenie, BigPanda or an "
            "in-house event router.",
            ("alerts",),
            (
                Field("url", "URL", kind="url"),
                Field("token", "Bearer token", secret=True, required=False),
            ),
            "docs/observability/destinations.md#webhook",
        ),
    )
}


class DestinationError(ValueError):
    """A destination's settings are wrong. The message is shown to the admin."""


def catalog() -> list[dict[str, Any]]:
    """Every destination type for the console."""
    return [t.public() for t in TYPES.values()]


def get_type(type_: str) -> DestinationType:
    """A destination type by name, or DestinationError."""
    t = TYPES.get(type_)
    if t is None:
        raise DestinationError(f"Posterra has no {type_} destination.")
    return t


@dataclass
class Dest:
    """A destination as the renderer and probes see it: settings and secrets merged."""

    id: str
    type: str
    values: dict[str, str]
    signals: list[str] = field(default_factory=list)
    enabled: bool = True

    def v(self, name: str) -> str:
        """A setting's value, falling back to the field's default, trimmed."""
        t = get_type(self.type)
        default = next((f.default for f in t.fields if f.name == name), "")
        return str(self.values.get(name) or default or "").strip()


def split_values(type_: str, values: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """Form values into (settings, secrets). Unknown fields are dropped."""
    t = get_type(type_)
    config, secrets = {}, {}
    for f in t.fields:
        if f.name not in values or values[f.name] is None:
            continue
        val = str(values[f.name]).strip()
        (secrets if f.secret else config)[f.name] = val
    return config, secrets


def check(d: Dest) -> None:
    """Required fields present, URLs valid, signals supported."""
    t = get_type(d.type)
    missing = [f.label for f in t.fields if f.required and not d.v(f.name)]
    if missing:
        raise DestinationError(f"Missing: {', '.join(missing)}.")
    for f in t.fields:
        val = d.v(f.name)
        if f.kind == "url" and val and not val.startswith("${env:"):
            parts = urlsplit(val)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                raise DestinationError(f"{f.label} must be an http(s) URL.")
        if f.kind == "select" and val and f.options and val not in f.options:
            raise DestinationError(f"{f.label} must be one of {', '.join(f.options)}.")
    bad = [s for s in d.signals if s not in t.signals]
    if bad:
        raise DestinationError(f"{t.name} can't take {', '.join(bad)}.")


# ------------------------------------------------------------------ render
def _ident(d: Dest) -> str:
    """A destination id that is safe in collector component names."""
    return re.sub(r"[^a-z0-9-]", "-", d.id.lower())


def _env_name(d: Dest, key: str) -> str:
    """The environment variable that carries one secret of a destination into the
    collector.
    """
    return ENV_PREFIX + re.sub(r"[^A-Z0-9]", "_", f"{d.id}_{key}".upper())


class _Secrets:
    """Collects secret values for the collector's Secret and hands back
    ${env:...} references for the config."""

    def __init__(self) -> None:
        self.env: dict[str, str] = {}

    def ref(self, d: Dest, key: str, value: str) -> str:
        """Keep a secret out of the collector config: store it under an environment
        variable and return the ${env:...} reference. Values that are already
        references are kept.
        """
        if value.startswith("${env:"):
            # Already an env reference (from chart values / External Secrets)
            return value
        name = _env_name(d, key)
        self.env[name] = value
        return "${env:" + name + "}"


def _headers(text: str) -> dict[str, str]:
    """Header lines ('Name: value', one per line) as a dict."""
    out = {}
    for line in (text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


def _queue(persistent: bool) -> dict[str, Any]:
    """An exporter's sending queue, kept on disk when persistent so telemetry survives
    a collector restart.
    """
    q: dict[str, Any] = {"enabled": True}
    if persistent:
        q["storage"] = "file_storage"
    return q


def _tls(d: Dest) -> dict[str, Any]:
    """TLS settings for a destination: skip certificate checks only when the admin
    chose that.
    """
    return {"insecure_skip_verify": True} if d.v("insecure_tls") == "yes" else {}


def _exporters(d: Dest, sec: _Secrets, persistent: bool) -> tuple[dict[str, Any], dict[str, Any], dict[str, list[str]]]:
    """Exporters and connectors for one destination, and which exporter each
    signal's pipeline uses. Returns (exporters, connectors, by_signal)."""
    i = _ident(d)
    common = {"sending_queue": _queue(persistent), "retry_on_failure": {"enabled": True}}
    exporters: dict[str, Any] = {}
    connectors: dict[str, Any] = {}
    by_signal: dict[str, list[str]] = {}

    def otlphttp(name: str, cfg: dict[str, Any]) -> None:
        """Add an OTLP/HTTP exporter and send every telemetry signal to it."""
        exporters[f"otlp_http/{name}"] = {**cfg, **common}
        for s in TELEMETRY:
            by_signal[s] = [f"otlp_http/{name}"]

    if d.type == "otlp":
        headers = {k: sec.ref(d, f"header_{n}", v) for n, (k, v) in enumerate(_headers(d.v("headers")).items())}
        cfg: dict[str, Any] = {"endpoint": d.v("endpoint")}
        if headers:
            cfg["headers"] = headers
        if tls := _tls(d):
            cfg["tls"] = tls
        if d.v("protocol") == "grpc":
            exporters[f"otlp/{i}"] = {**cfg, **common}
            by_signal = {s: [f"otlp/{i}"] for s in TELEMETRY}
        else:
            otlphttp(i, cfg)
    elif d.type == "grafana-cloud":
        basic = base64.b64encode(f"{d.v('instance_id')}:{d.v('token')}".encode()).decode()
        otlphttp(i, {"endpoint": d.v("endpoint"), "headers": {"Authorization": sec.ref(d, "auth", f"Basic {basic}")}})
    elif d.type == "splunk-observability":
        realm = d.v("realm")
        token = sec.ref(d, "token", d.v("token"))
        exporters[f"otlp_http/{i}"] = {
            "traces_endpoint": f"https://ingest.{realm}.signalfx.com/v2/trace/otlp",
            "metrics_endpoint": f"https://ingest.{realm}.signalfx.com/v2/datapoint/otlp",
            "headers": {"X-SF-Token": token},
            **common,
        }
        by_signal = {"traces": [f"otlp_http/{i}"], "metrics": [f"otlp_http/{i}"]}
    elif d.type == "dynatrace":
        base = d.v("environment_url").rstrip("/")
        otlphttp(
            i,
            {
                "endpoint": f"{base}/api/v2/otlp",
                "headers": {"Authorization": sec.ref(d, "token", f"Api-Token {d.v('token')}")},
            },
        )
    elif d.type == "azure-monitor":
        exporters[f"azuremonitor/{i}"] = {
            "connection_string": sec.ref(d, "connection_string", d.v("connection_string")),
            "sending_queue": _queue(persistent),
        }
        by_signal = {s: [f"azuremonitor/{i}"] for s in TELEMETRY}
    elif d.type == "splunk-hec":
        cfg = {
            "token": sec.ref(d, "token", d.v("token")),
            "endpoint": d.v("endpoint"),
            "source": "posterra",
            "sourcetype": d.v("sourcetype") or "otel",
            **common,
        }
        if d.v("index"):
            cfg["index"] = d.v("index")
        if tls := _tls(d):
            cfg["tls"] = tls
        exporters[f"splunk_hec/{i}"] = cfg
        by_signal = {s: [f"splunk_hec/{i}"] for s in TELEMETRY}
    elif d.type == "datadog":
        exporters[f"datadog/{i}"] = {
            "api": {"site": d.v("site"), "key": sec.ref(d, "api_key", d.v("api_key"))},
            # Fixed host name: skips cloud metadata lookups, which a cluster may block.
            "hostname": "posterra",
            **common,
        }
        # APM stats (hits, errors, latency per service) are computed by the
        # Datadog connector from the traces and sent as metrics.
        connectors[f"datadog/apm-{i}"] = {}
        by_signal = {
            "traces": [f"datadog/{i}", f"datadog/apm-{i}"],
            "metrics": [f"datadog/{i}"],
            "logs": [f"datadog/{i}"],
        }
    return exporters, connectors, by_signal


def render(dests: list[Dest], persistent_queue: bool = False) -> tuple[dict[str, Any], dict[str, str]]:
    """Collector config overlay and the env values for its Secret."""
    sec = _Secrets()
    exporters: dict[str, Any] = {}
    connectors: dict[str, Any] = {}
    pipelines: dict[str, Any] = {}
    for d in sorted(dests, key=lambda x: x.id):
        if not d.enabled:
            continue
        t = get_type(d.type)
        wanted = [s for s in d.signals if s in TELEMETRY and s in t.signals]
        if not wanted:
            continue
        ex, co, by_signal = _exporters(d, sec, persistent_queue)
        exporters.update(ex)
        connectors.update(co)
        i = _ident(d)
        for s in wanted:
            if not by_signal.get(s):
                continue
            pipelines[f"{s}/dest-{i}"] = {
                "receivers": [FORWARD[s]],
                "processors": ["batch"],
                "exporters": by_signal[s],
            }
        for name in co:  # connector output: APM stats into the destination
            if "traces" in wanted:
                pipelines[f"metrics/{name.replace('/', '-')}"] = {
                    "receivers": [name],
                    "processors": ["batch"],
                    "exporters": [f"datadog/{i}"],
                }
    overlay: dict[str, Any] = {"service": {"pipelines": pipelines}} if pipelines else {}
    if exporters:
        overlay["exporters"] = exporters
    if connectors:
        overlay["connectors"] = connectors
    return overlay, sec.env


def config_hash(overlay: dict[str, Any], env: dict[str, str]) -> str:
    """A short hash of the collector overlay and its environment, so the collector
    restarts only when either changes.
    """
    blob = json.dumps({"o": overlay, "e": env}, sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


# ------------------------------------------------------------------ probes
_transport: httpx.AsyncBaseTransport | None = None


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Tests route probe and alert calls to a mock."""
    global _transport
    _transport = transport


def _client(insecure: bool = False) -> httpx.AsyncClient:
    """An HTTP client for destination tests and alert delivery (15 s timeout, no
    redirects).
    """
    return httpx.AsyncClient(transport=_transport, timeout=15.0, verify=not insecure, follow_redirects=False)


def _test_span() -> dict[str, Any]:
    """One test span in OTLP JSON, sent when an admin tests a destination."""
    now_ns = time.time_ns()
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "posterra-destination-test"}},
                        {"key": "service.namespace", "value": {"stringValue": "posterra"}},
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {"name": "posterra"},
                        "spans": [
                            {
                                "traceId": hashlib.md5(str(now_ns).encode()).hexdigest(),  # noqa: S324
                                "spanId": hashlib.md5(str(now_ns).encode()).hexdigest()[:16],  # noqa: S324
                                "name": "Posterra destination test",
                                "kind": 1,
                                "startTimeUnixNano": str(now_ns - 1_000_000),
                                "endTimeUnixNano": str(now_ns),
                            }
                        ],
                    }
                ],
            }
        ]
    }


def _ok(r: httpx.Response) -> bool:
    """True for a 2xx response."""
    return 200 <= r.status_code < 300


def _why(r: httpx.Response) -> str:
    """A response's status and the start of its body, for a failed test."""
    text = r.text.strip().replace("\n", " ")[:200]
    return f"HTTP {r.status_code}{': ' + text if text else ''}"


def parse_connection_string(cs: str) -> dict[str, str]:
    """An Azure Monitor (Application Insights) connection string as lower-case
    key/value pairs.
    """
    out = {}
    for part in cs.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


async def probe(d: Dest) -> tuple[bool, str]:
    """One harmless call that proves the endpoint and credentials work."""
    try:
        check(d)
    except DestinationError as exc:
        return False, str(exc)
    if any(v.startswith("${env:") for v in d.values.values()):
        return False, "Some values come from the collector's environment; check the collector's logs instead."
    try:
        async with _client(d.v("insecure_tls") == "yes") as c:
            return await _probe(c, d)
    except httpx.HTTPError as exc:
        return False, f"Couldn't reach it: {exc.__class__.__name__}: {exc}"[:300]


async def _probe(c: httpx.AsyncClient, d: Dest) -> tuple[bool, str]:  # noqa: C901
    """Test a destination for real: send a test trace, event or log where the
    destination takes one, else check it accepts connections. Returns whether it
    worked and what happened.
    """
    t = d.type
    if t in ("otlp", "grafana-cloud"):
        if t == "otlp" and d.v("protocol") == "grpc":
            parts = urlsplit(d.v("endpoint"))
            host, port = parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 4317)
            with contextlib.suppress(Exception):
                _, w = await asyncio.wait_for(asyncio.open_connection(host, port), 10)
                w.close()
                return True, f"{host}:{port} accepts connections (gRPC isn't exercised by the test)."
            return False, f"Couldn't connect to {host}:{port}."
        headers = (
            _headers(d.v("headers"))
            if t == "otlp"
            else {
                "Authorization": "Basic " + base64.b64encode(f"{d.v('instance_id')}:{d.v('token')}".encode()).decode()
            }
        )
        r = await c.post(d.v("endpoint").rstrip("/") + "/v1/traces", json=_test_span(), headers=headers)
        return (True, "Accepted a test trace.") if _ok(r) else (False, _why(r))
    if t == "azure-monitor":
        cs = parse_connection_string(d.v("connection_string"))
        ikey, ingest = cs.get("instrumentationkey"), cs.get("ingestionendpoint", "https://dc.services.visualstudio.com")
        if not ikey:
            return False, "The connection string has no InstrumentationKey."
        body = [
            {
                "name": "Microsoft.ApplicationInsights.Event",
                "time": datetime.now(UTC).isoformat(),
                "iKey": ikey,
                "tags": {"ai.cloud.role": "posterra-destination-test"},
                "data": {"baseType": "EventData", "baseData": {"ver": 2, "name": "Posterra destination test"}},
            }
        ]
        r = await c.post(ingest.rstrip("/") + "/v2.1/track", json=body)
        if _ok(r) and (r.json() or {}).get("itemsAccepted", 0) >= 1:
            return True, "Application Insights accepted a test event."
        return False, _why(r)
    if t == "splunk-hec":
        body: dict[str, Any] = {
            "event": "Posterra destination test",
            "source": "posterra",
            "sourcetype": d.v("sourcetype") or "otel",
        }
        if d.v("index"):
            body["index"] = d.v("index")
        r = await c.post(d.v("endpoint"), json=body, headers={"Authorization": f"Splunk {d.v('token')}"})
        return (True, "HEC accepted a test event.") if _ok(r) else (False, _why(r))
    if t == "splunk-observability":
        r = await c.post(
            f"https://ingest.{d.v('realm')}.signalfx.com/v2/event",
            json=[
                {
                    "eventType": "posterra.destination.test",
                    "category": "USER_DEFINED",
                    "dimensions": {"source": "posterra"},
                }
            ],
            headers={"X-SF-Token": d.v("token")},
        )
        return (True, "Splunk Observability accepted a test event.") if _ok(r) else (False, _why(r))
    if t == "datadog":
        r = await c.get(f"https://api.{d.v('site')}/api/v1/validate", headers={"DD-API-KEY": d.v("api_key")})
        if _ok(r) and (r.json() or {}).get("valid"):
            return True, "Datadog accepted the API key."
        return False, _why(r)
    if t == "dynatrace":
        r = await c.post(
            d.v("environment_url").rstrip("/") + "/api/v2/logs/ingest",
            json=[{"content": "Posterra destination test", "log.source": "posterra"}],
            headers={"Authorization": f"Api-Token {d.v('token')}"},
        )
        return (True, "Dynatrace accepted a test log line.") if _ok(r) else (False, _why(r))
    if t in ("servicenow", "pagerduty", "teams", "webhook"):
        test = Alert(
            name="PosterraDestinationTest",
            status="firing",
            severity="info",
            summary="Posterra destination test. Safe to ignore; it resolves itself.",
            description="Sent from the Posterra Admin Console to check this destination.",
            fingerprint=f"posterra-test-{d.id}",
            labels={"alertname": "PosterraDestinationTest", "severity": "info"},
        )
        ok, msg = await _deliver(c, d, test)
        if ok and t in ("servicenow", "pagerduty"):
            test.status = "resolved"
            await _deliver(c, d, test)
            msg += " It was resolved again right away."
        return ok, msg
    return False, f"No test for {t}."


# ------------------------------------------------------------------ alerts
@dataclass
class Alert:
    """One alert in the shape Posterra sends on: name, firing or resolved, severity,
    summary, labels and a link back.
    """

    name: str
    status: str  # firing | resolved
    severity: str
    summary: str
    description: str = ""
    fingerprint: str = ""
    labels: dict[str, str] = field(default_factory=dict)
    starts_at: str = ""
    url: str = ""

    @classmethod
    def from_alertmanager(cls, a: dict[str, Any], external_url: str = "") -> Alert:
        """An alert from an Alertmanager webhook payload."""
        labels = {str(k): str(v) for k, v in (a.get("labels") or {}).items()}
        ann = a.get("annotations") or {}
        name = labels.get("alertname", "PosterraAlert")
        return cls(
            name=name,
            status=str(a.get("status") or "firing"),
            severity=labels.get("severity", "warning"),
            summary=str(ann.get("summary") or name),
            description=str(ann.get("description") or ""),
            fingerprint=str(
                a.get("fingerprint") or hashlib.sha1(json.dumps(labels, sort_keys=True).encode()).hexdigest()
            ),  # noqa: S324
            labels=labels,
            starts_at=str(a.get("startsAt") or ""),
            url=str(ann.get("runbook_url") or a.get("generatorURL") or external_url or ""),
        )


SN_SEVERITY = {"critical": "1", "major": "2", "error": "2", "minor": "3", "warning": "4", "info": "5"}
PD_SEVERITY = {
    "critical": "critical",
    "major": "error",
    "error": "error",
    "minor": "warning",
    "warning": "warning",
    "info": "info",
}


async def _deliver(c: httpx.AsyncClient, d: Dest, a: Alert) -> tuple[bool, str]:
    """Send one alert to one alert destination (a ServiceNow event, PagerDuty, Teams or
    a webhook). Returns whether it was accepted and the reason when not.
    """
    t = d.type
    if t == "servicenow":
        resource = a.labels.get("posterra_agent") or a.labels.get("service_name") or a.labels.get("job") or ""
        info = {k: v for k, v in a.labels.items() if k not in ("alertname", "severity")}
        if a.url:
            info["posterra_link"] = a.url
        record = {
            "source": "Posterra",
            "event_class": "Posterra",
            "node": a.labels.get("posterra_workspace") or "posterra",
            "type": a.name,
            "resource": resource,
            "metric_name": a.name,
            "message_key": f"posterra:{a.fingerprint}",
            "severity": "0" if a.status == "resolved" else SN_SEVERITY.get(a.severity, "4"),
            "description": f"{a.summary}\n{a.description}".strip(),
            "additional_info": json.dumps(info),
        }
        r = await c.post(
            d.v("instance_url").rstrip("/") + "/api/global/em/jsonv2",
            json={"records": [record]},
            auth=(d.v("username"), d.v("password")),
            headers={"Accept": "application/json"},
        )
        return (True, "ServiceNow accepted the event.") if _ok(r) else (False, _why(r))
    if t == "pagerduty":
        body: dict[str, Any] = {
            "routing_key": d.v("routing_key"),
            "dedup_key": a.fingerprint,
            "event_action": "resolve" if a.status == "resolved" else "trigger",
        }
        if a.status != "resolved":
            body["payload"] = {
                "summary": a.summary[:1000],
                "source": a.labels.get("posterra_agent") or "posterra",
                "severity": PD_SEVERITY.get(a.severity, "warning"),
                "component": a.labels.get("service_name", ""),
                "group": a.labels.get("posterra_workspace", ""),
                "class": a.name,
                "custom_details": {**a.labels, "description": a.description},
            }
            if a.url:
                body["links"] = [{"href": a.url, "text": "Open in Posterra"}]
        r = await c.post("https://events.pagerduty.com/v2/enqueue", json=body)
        return (True, "PagerDuty accepted the event.") if _ok(r) else (False, _why(r))
    if t == "teams":
        icon = "✅" if a.status == "resolved" else ("🔴" if a.severity == "critical" else "🟠")
        facts = [{"title": k, "value": v} for k, v in sorted(a.labels.items()) if k not in ("alertname",)]
        card = {
            "type": "AdaptiveCard",
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "version": "1.4",
            "body": [
                {
                    "type": "TextBlock",
                    "weight": "Bolder",
                    "size": "Medium",
                    "wrap": True,
                    "text": f"{icon} {a.summary} ({a.status})",
                },
                {"type": "TextBlock", "wrap": True, "text": a.description or a.name},
                {"type": "FactSet", "facts": facts[:12]},
            ],
            "actions": [{"type": "Action.OpenUrl", "title": "Open", "url": a.url}] if a.url else [],
        }
        body = {
            "type": "message",
            "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}],
        }
        r = await c.post(d.v("webhook_url"), json=body)
        return (True, "Teams accepted the message.") if _ok(r) else (False, _why(r))
    if t == "webhook":
        headers = {"Authorization": f"Bearer {d.v('token')}"} if d.v("token") else {}
        body = {
            "version": "4",
            "receiver": "posterra",
            "status": a.status,
            "alerts": [
                {
                    "status": a.status,
                    "labels": a.labels,
                    "annotations": {"summary": a.summary, "description": a.description},
                    "startsAt": a.starts_at,
                    "fingerprint": a.fingerprint,
                    "generatorURL": a.url,
                }
            ],
        }
        r = await c.post(d.v("url"), json=body, headers=headers)
        return (True, "The webhook accepted the alert.") if _ok(r) else (False, _why(r))
    return False, f"{t} doesn't take alerts."


async def deliver_alert(dests: list[Dest], a: Alert) -> dict[str, str]:
    """Send one alert to every enabled alert destination. Never raises."""
    results: dict[str, str] = {}
    targets = [d for d in dests if d.enabled and "alerts" in d.signals and "alerts" in get_type(d.type).signals]
    for d in targets:
        try:
            async with _client() as c:
                ok, msg = await _deliver(c, d, a)
        except httpx.HTTPError as exc:
            ok, msg = False, f"{exc.__class__.__name__}: {exc}"[:300]
        results[d.id] = ("ok: " if ok else "failed: ") + msg
        if not ok:
            log.warning("alert %s not delivered to %s: %s", a.name, d.id, msg)
    return results


# ------------------------------------------------------------- collector stats
_EXPORT_METRICS = {
    f"otelcol_exporter_{prefix}_{unit}": key
    for prefix, key in (("sent", "sent"), ("send_failed", "failed"))
    for unit in ("spans", "metric_points", "log_records")
}
_EXPORT_METRICS["otelcol_exporter_queue_size"] = "queue"
_EXPORTER_LINE = re.compile(r'^(otelcol_exporter_[a-z_]+?)(?:_total)?\{[^}]*exporter="([^"]+)"[^}]*\}\s+([0-9.eE+-]+)')


def exporter_stats(metrics_text: str) -> dict[str, dict[str, float]]:
    """Per-exporter counters from the collector's own Prometheus metrics:
    {"otlp_http/x": {"sent": n, "failed": n, "queue": n}}."""
    out: dict[str, dict[str, float]] = {}
    for line in metrics_text.splitlines():
        m = _EXPORTER_LINE.match(line)
        if not m:
            continue
        metric, exporter, value = m.group(1), m.group(2), float(m.group(3))
        key = _EXPORT_METRICS.get(metric)
        if key is None:
            continue
        counters = out.setdefault(exporter, {})
        counters[key] = counters.get(key, 0.0) + value
    return out


def stats_for(d: Dest, stats: dict[str, dict[str, float]]) -> dict[str, float]:
    """A destination's sending figures from the collector's exporter stats, summed over
    its exporters.
    """
    suffix = "/" + _ident(d)
    total: dict[str, float] = {}
    for name, s in stats.items():
        if name.endswith(suffix):
            for k, value in s.items():
                total[k] = total.get(k, 0.0) + value
    return total


# ------------------------------------------------------------ spend metrics
_spend: list[tuple[float, float, dict[str, str]]] = []


def spend_points(keys: list[dict[str, Any]]) -> list[tuple[float, float, dict[str, str]]]:
    """(spend, budget, attributes) per gateway key. People are pseudonymised."""
    out = []
    for k in keys:
        meta = k.get("metadata") or {}
        kind = str(meta.get("posterra_owner_type") or ("agent" if meta.get("posterra_agent_id") else "other"))
        owner = str(meta.get("posterra_owner") or meta.get("posterra_agent_id") or "")
        attrs = {
            "posterra.key.kind": kind,
            "posterra.key.alias": str(k.get("key_alias") or ""),
            "posterra.workspace.id": str(
                meta.get("posterra_workspace") or meta.get("workspace") or k.get("team_id") or ""
            ),
        }
        if kind == "agent":
            attrs["posterra.agent.id"] = owner
        elif kind == "user":
            attrs["posterra.user.pseudo_id"] = pseudo_id(owner)
        out.append((float(k.get("spend") or 0.0), float(k.get("max_budget") or 0.0), attrs))
    return out


def install_spend_gauges() -> None:
    """Publish gateway key spend and budgets as OpenTelemetry gauges
    (posterra.gateway.key.spend_usd and budget_usd), read from the latest snapshot.
    """
    from opentelemetry import metrics
    from opentelemetry.metrics import CallbackOptions, Observation

    meter = metrics.get_meter("posterra")

    def spend(_: CallbackOptions) -> list[Observation]:
        """Spend per key, from the latest snapshot."""
        return [Observation(s, a) for s, _, a in _spend]

    def budget(_: CallbackOptions) -> list[Observation]:
        """Budget per key, for keys that have one."""
        return [Observation(b, a) for _, b, a in _spend if b > 0]

    meter.create_observable_gauge(
        "posterra.gateway.key.spend_usd", [spend], description="Spend so far per gateway key (USD)"
    )
    meter.create_observable_gauge(
        "posterra.gateway.key.budget_usd", [budget], description="Budget per gateway key (USD)"
    )


async def spend_loop(list_keys: Any, interval: int) -> None:
    """Background task: snapshot every key's spend from the gateway for the gauges,
    every interval seconds (at least 15).
    """
    global _spend
    install_spend_gauges()
    while True:
        try:
            _spend = spend_points(await list_keys())
        except Exception as exc:  # noqa: BLE001
            log.warning("gateway spend snapshot failed: %s", exc)
        await asyncio.sleep(max(15, interval))
