"""AIOps destinations, telemetry helpers, alert routing and the audit trace link."""

import base64
import json
import os

import httpx
import jwt
import pytest

os.environ.update(
    POSTERRA_AUTH_INSECURE_DEV="true",
    POSTERRA_ENCRYPTION_KEY="test-encryption-key",
    POSTERRA_INTERNAL_TOKEN="test-internal",
    POSTERRA_CONNECTOR_HUB_URL="",
)

from opentelemetry import trace  # noqa: E402
from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: E402

from posterra_platform import audit, config, db, deps, telemetry  # noqa: E402
from posterra_platform import observability as O  # noqa: E402
from posterra_platform.adapters.kube import Kube  # noqa: E402

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {
            "sub": "sub-admin",
            "preferred_username": "admin",
            "realm_access": {"roles": ["posterra-platform-admin"]},
            "exp": 4102444800,
            "iss": "test",
        },
        "x" * 32,
        algorithm="HS256",
    )
}

SPANS = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(telemetry.BaggageAttributes())
_provider.add_span_processor(SimpleSpanProcessor(SPANS))
trace.set_tracer_provider(_provider)


def dest(type_, signals=None, **values):
    return O.Dest(id=f"{type_}-1", type=type_, values=values, signals=signals or list(O.get_type(type_).signals))


ALL = [
    dest("otlp", endpoint="https://otlp.example.com:4318", headers="api-key: k1\nx-team: ops"),
    dest("otlp", endpoint="https://otlp2.example.com:4317", protocol="grpc").__class__(
        "otlp-grpc", "otlp", {"endpoint": "https://otlp2.example.com:4317", "protocol": "grpc"}, ["traces"]
    ),
    dest("grafana-cloud", endpoint="https://otlp-gateway.grafana.net/otlp", instance_id="42", token="glc_x"),
    dest("azure-monitor", connection_string="InstrumentationKey=abc;IngestionEndpoint=https://in.example.com/"),
    dest("splunk-hec", endpoint="https://splunk:8088/services/collector", token="t", index="posterra"),
    dest("splunk-observability", realm="us1", token="sf"),
    dest("datadog", api_key="dd"),
    dest("dynatrace", environment_url="https://abc.live.dynatrace.com", token="dt0c01.x"),
    dest("servicenow", instance_url="https://x.service-now.com", username="u", password="p"),
    dest("pagerduty", routing_key="rk"),
]


# ------------------------------------------------------------------ render
def test_render_every_telemetry_destination():
    overlay, env = O.render(ALL)
    pipes = overlay["service"]["pipelines"]
    # Each destination reads from the chart's forward connectors, never from receivers directly.
    assert all(p["receivers"][0].startswith(("forward/", "datadog/apm-")) for p in pipes.values())
    assert pipes["traces/dest-otlp-1"]["exporters"] == ["otlp_http/otlp-1"]
    assert pipes["traces/dest-otlp-grpc"]["exporters"] == ["otlp/otlp-grpc"]
    assert "metrics/dest-otlp-grpc" not in pipes  # only the chosen signals
    assert "logs/dest-splunk-observability-1" not in pipes  # not supported by that type
    assert pipes["traces/dest-datadog-1"]["exporters"] == ["datadog/datadog-1", "datadog/apm-datadog-1"]
    assert pipes["metrics/datadog-apm-datadog-1"]["receivers"] == ["datadog/apm-datadog-1"]
    # Alert-only destinations add nothing to the collector.
    assert not any("servicenow" in k or "pagerduty" in k for k in pipes)
    # Secrets are env references in the config and values in the Secret.
    text = json.dumps(overlay)
    for secret in ("k1", "glc_x", "abc;", '"t"', '"sf"', '"dd"', "dt0c01.x"):
        assert secret not in text
    assert overlay["exporters"]["otlp_http/otlp-1"]["headers"]["api-key"] == "${env:POSTERRA_DEST_OTLP_1_HEADER_0}"
    assert env["POSTERRA_DEST_OTLP_1_HEADER_0"] == "k1"
    basic = env["POSTERRA_DEST_GRAFANA_CLOUD_1_AUTH"]
    assert base64.b64decode(basic.removeprefix("Basic ")).decode() == "42:glc_x"
    assert env["POSTERRA_DEST_DYNATRACE_1_TOKEN"] == "Api-Token dt0c01.x"
    assert overlay["exporters"]["splunk_hec/splunk-hec-1"]["index"] == "posterra"


def test_render_skips_disabled_and_keeps_env_refs():
    d = dest("datadog", api_key="${env:DD_API_KEY}")
    off = dest("otlp", endpoint="https://x")
    off.enabled = False
    overlay, env = O.render([d, off], persistent_queue=True)
    assert overlay["exporters"]["datadog/datadog-1"]["api"]["key"] == "${env:DD_API_KEY}"
    assert overlay["exporters"]["datadog/datadog-1"]["sending_queue"]["storage"] == "file_storage"
    assert env == {}
    assert not any("otlp" in k for k in overlay["exporters"])
    assert O.render([]) == ({}, {})


def test_check_rejects_bad_values():
    with pytest.raises(O.DestinationError, match="Missing"):
        O.check(dest("splunk-hec", endpoint="https://s"))
    with pytest.raises(O.DestinationError, match="http"):
        O.check(dest("otlp", endpoint="ftp://x"))
    with pytest.raises(O.DestinationError, match="can't take"):
        O.check(dest("pagerduty", ["traces"], routing_key="x"))
    with pytest.raises(O.DestinationError, match="one of"):
        O.check(dest("datadog", api_key="x", site="example.com"))


def test_config_written_for_the_collector_is_valid_json():
    overlay, env = O.render(ALL)
    assert json.loads(json.dumps(overlay)) == overlay
    assert O.config_hash(overlay, env) == O.config_hash(overlay, dict(env))
    assert O.config_hash(overlay, env) != O.config_hash(overlay, {**env, "x": "y"})


# ------------------------------------------------------------------ probes
class Recorder:
    def __init__(self, status=200, body=None):
        self.requests: list[httpx.Request] = []
        self.status, self.body = status, body

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = self.body
        if body is None:
            body = {"valid": True} if "validate" in str(request.url) else {"itemsAccepted": 1, "code": 0}
        return httpx.Response(self.status, json=body)


@pytest.fixture
def mock():
    rec = Recorder()
    O.set_transport(httpx.MockTransport(rec))
    yield rec
    O.set_transport(None)


async def test_probe_each_type(mock):
    for d in ALL:
        if d.type == "otlp" and d.v("protocol") == "grpc":
            continue
        ok, msg = await O.probe(d)
        assert ok, (d.type, msg)
    urls = [str(r.url) for r in mock.requests]
    assert "https://otlp.example.com:4318/v1/traces" in urls
    assert "https://in.example.com/v2.1/track" in urls
    assert "https://api.datadoghq.com/api/v1/validate" in urls
    assert "https://x.service-now.com/api/global/em/jsonv2" in urls
    hec = next(r for r in mock.requests if "services/collector" in str(r.url))
    assert hec.headers["Authorization"] == "Splunk t"
    otlp = next(r for r in mock.requests if "otlp.example.com" in str(r.url))
    assert otlp.headers["api-key"] == "k1"
    # ServiceNow and PagerDuty tests open and close the test event.
    pd = [json.loads(r.content) for r in mock.requests if "pagerduty" in str(r.url)]
    assert [p["event_action"] for p in pd] == ["trigger", "resolve"]


async def test_probe_reports_failure_text():
    O.set_transport(httpx.MockTransport(lambda r: httpx.Response(403, text="Invalid token")))
    try:
        ok, msg = await O.probe(dest("splunk-hec", endpoint="https://s/services/collector", token="bad"))
    finally:
        O.set_transport(None)
    assert not ok and "403" in msg and "Invalid token" in msg


async def test_probe_refuses_env_refs():
    ok, msg = await O.probe(dest("datadog", api_key="${env:DD}"))
    assert not ok and "environment" in msg


# ------------------------------------------------------------------ alerts
AM_ALERT = {
    "status": "firing",
    "labels": {
        "alertname": "PosterraAgentErrors",
        "severity": "critical",
        "posterra_agent": "hr-bot",
        "posterra_workspace": "hr",
    },
    "annotations": {"summary": "hr-bot fails 20% of runs", "description": "Over 10 minutes"},
    "fingerprint": "abc123",
    "startsAt": "2026-11-30T03:00:00Z",
}


async def test_alert_to_servicenow_and_pagerduty(mock):
    a = O.Alert.from_alertmanager(AM_ALERT)
    dests = [ALL[8], ALL[9], dest("otlp", endpoint="https://x")]
    results = await O.deliver_alert(dests, a)
    assert set(results) == {"servicenow-1", "pagerduty-1"}
    sn = json.loads(next(r for r in mock.requests if "service-now" in str(r.url)).content)["records"][0]
    assert sn["severity"] == "1" and sn["message_key"] == "posterra:abc123" and sn["resource"] == "hr-bot"
    a.status = "resolved"
    await O.deliver_alert(dests, a)
    sn = json.loads([r for r in mock.requests if "service-now" in str(r.url)][-1].content)["records"][0]
    assert sn["severity"] == "0"
    pd = json.loads([r for r in mock.requests if "pagerduty" in str(r.url)][-1].content)
    assert pd == {"routing_key": "rk", "dedup_key": "abc123", "event_action": "resolve"}


# ------------------------------------------------------------ collector stats
def test_exporter_stats():
    text = "\n".join(
        [
            "# HELP otelcol_exporter_sent_spans_total x",
            'otelcol_exporter_sent_spans_total{exporter="otlp_http/otlp-1",service_name="c"} 120',
            'otelcol_exporter_send_failed_spans_total{exporter="otlp_http/otlp-1"} 3',
            'otelcol_exporter_sent_metric_points_total{exporter="otlp_http/otlp-1"} 10',
            'otelcol_exporter_queue_size{data_type="traces",exporter="otlp_http/otlp-1"} 2',
            'otelcol_exporter_sent_spans_total{exporter="otlp_http/tempo"} 7',
        ]
    )
    stats = O.exporter_stats(text)
    assert stats["otlp_http/otlp-1"] == {"sent": 130.0, "failed": 3.0, "queue": 2.0}
    assert O.stats_for(ALL[0], stats)["sent"] == 130.0
    assert O.stats_for(ALL[0], {}) == {}
    queue_only = O.exporter_stats('otelcol_exporter_queue_size{exporter="otlp_http/otlp-1"} 0')
    assert O.stats_for(ALL[0], queue_only) == {"queue": 0.0}
    assert O.exporter_stats('otelcol_exporter_sent_bytes_total{exporter="otlp_http/otlp-1"} 16') == {}


def test_spend_points_pseudonymise_people():
    pts = O.spend_points(
        [
            {
                "key_alias": "agent-hr",
                "spend": 1.5,
                "max_budget": 10,
                "metadata": {"posterra_owner_type": "agent", "posterra_owner": "f1", "posterra_workspace": "hr"},
            },
            {
                "key_alias": "me",
                "spend": 0.2,
                "metadata": {"posterra_owner_type": "user", "posterra_owner": "ann@example.com"},
            },
        ]
    )
    assert pts[0] == (
        1.5,
        10.0,
        {
            "posterra.key.kind": "agent",
            "posterra.key.alias": "agent-hr",
            "posterra.workspace.id": "hr",
            "posterra.agent.id": "f1",
        },
    )
    assert "ann" not in json.dumps(pts[1]) and len(pts[1][2]["posterra.user.pseudo_id"]) == 16


# ----------------------------------------------------------------- telemetry
def test_pseudo_id_is_stable_and_salted():
    telemetry._salt = b"one"
    a = telemetry.pseudo_id("Ann@Example.com")
    assert a == telemetry.pseudo_id("ann@example.com ") and len(a) == 16
    telemetry._salt = b"two"
    assert telemetry.pseudo_id("ann@example.com") != a
    assert telemetry.pseudo_id("") == ""


def test_baggage_is_read_but_never_sent_on():
    from opentelemetry import propagate

    telemetry.setup("test")  # installs the propagators; no OTLP endpoint, so no export
    incoming = {
        "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
        "baggage": "posterra.agent.id=f1,posterra.workspace.id=hr,secret=x",
    }
    ctx = propagate.extract(incoming)
    SPANS.clear()
    with trace.get_tracer("t").start_as_current_span("s", context=ctx):
        out: dict[str, str] = {}
        propagate.inject(out)
    assert out["traceparent"].split("-")[1] == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert "baggage" not in out
    span = SPANS.get_finished_spans()[0]
    assert span.attributes["posterra.agent.id"] == "f1" and span.attributes["posterra.workspace.id"] == "hr"
    assert "secret" not in span.attributes


def test_json_log_lines_carry_trace_ids():
    import logging

    rec = logging.LogRecord("posterra", logging.INFO, __file__, 1, "hello %s", ("x",), None)
    setattr(rec, "posterra.audit.action", "a.b")
    with trace.get_tracer("t").start_as_current_span("s"):
        line = json.loads(telemetry.JsonFormatter().format(rec))
    assert line["message"] == "hello x" and len(line["trace_id"]) == 32 and line["posterra.audit.action"] == "a.b"


# ------------------------------------------------------------------ API
class FakeKube:
    def __init__(self):
        self.objects: list[dict] = []
        self.restarts: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "PATCH" and "/deployments/" in request.url.path:
            self.restarts.append(
                (
                    request.url.path.rsplit("/", 1)[-1],
                    json.loads(request.content)["spec"]["template"]["metadata"]["annotations"][
                        "posterra.dev/restart-reason"
                    ],
                )
            )
        elif request.method == "PATCH":
            self.objects.append(json.loads(request.content))
        return httpx.Response(200, json={})


@pytest.fixture
async def api(tmp_path, mock):
    os.environ["POSTERRA_OBSERVABILITY_ENABLED"] = "true"
    os.environ["POSTERRA_OBSERVABILITY_SEED"] = json.dumps(
        [{"id": "oncall", "name": "On-call", "type": "pagerduty", "settings": {"routing_key": "rk"}}]
    )
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/o.db")
    await db.create_schema()
    kube_calls = FakeKube()
    kube = Kube("http://kube", "posterra", transport=httpx.MockTransport(kube_calls))
    deps.set_adapters(deps.Adapters(gateway=None, identity=None, kube=kube, builder=None))
    from posterra_platform.main import create_app

    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://posterra") as client:
        client.kube = kube_calls
        yield client
    os.environ["POSTERRA_OBSERVABILITY_ENABLED"] = "false"
    config.get_settings.cache_clear()


async def test_destination_lifecycle(api):
    from posterra_platform.routers import observability as R

    async with db.sessions()() as s:
        assert await R.seed(s, config.get_settings()) == 1
        assert await R.seed(s, config.get_settings()) == 0  # once only
    r = await api.post(
        "/api/observability/destinations",
        headers=ADMIN,
        json={
            "name": "Splunk SOC",
            "type": "splunk-hec",
            "settings": {"endpoint": "https://s:8088/services/collector", "token": "hec-1"},
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["id"] == "splunk-soc" and body["secrets_set"] == {"token": True}
    assert "hec-1" not in r.text and body["apply"]["applied"] is True
    secret = next(o for o in api.kube.objects if o["kind"] == "Secret")
    cm = next(o for o in api.kube.objects if o["kind"] == "ConfigMap")
    assert base64.b64decode(secret["data"]["POSTERRA_DEST_SPLUNK_SOC_TOKEN"]).decode() == "hec-1"
    overlay = json.loads(cm["data"]["destinations.yaml"])
    assert "splunk_hec/splunk-soc" in overlay["exporters"]
    assert api.kube.restarts[-1][0] == "posterra-otel-collector"

    # Unchanged config: no restart. Turning it off: overlay without it.
    n = len(api.kube.restarts)
    r = await api.patch("/api/observability/destinations/splunk-soc", headers=ADMIN, json={"name": "Splunk"})
    assert r.json()["apply"]["applied"] is False and len(api.kube.restarts) == n
    r = await api.patch("/api/observability/destinations/splunk-soc", headers=ADMIN, json={"enabled": False})
    assert r.json()["apply"]["applied"] is True
    assert json.loads([o for o in api.kube.objects if o["kind"] == "ConfigMap"][-1]["data"]["destinations.yaml"]) == {}

    # Write-only secret: an empty value keeps the stored one.
    r = await api.patch(
        "/api/observability/destinations/splunk-soc", headers=ADMIN, json={"settings": {"token": "", "index": "ops"}}
    )
    assert r.json()["settings"]["index"] == "ops" and r.json()["secrets_set"]["token"] is True

    r = await api.post("/api/observability/destinations/splunk-soc/test", headers=ADMIN)
    assert r.json()["ok"] is True
    r = await api.get("/api/observability", headers=ADMIN)
    body = r.json()
    assert {d["id"] for d in body["destinations"]} == {"oncall", "splunk-soc"}
    assert body["destinations"][1]["last_test"]["ok"] is True
    assert any(t["type"] == "azure-monitor" for t in body["catalog"])

    r = await api.delete("/api/observability/destinations/splunk-soc", headers=ADMIN)
    assert r.status_code == 200
    events = (await api.get("/api/audit?action=observability", headers=ADMIN)).json()
    assert {"observability.destination.create", "observability.destination.delete"} <= {e["action"] for e in events}


async def test_alert_webhook(api):
    from posterra_platform.routers import observability as R

    async with db.sessions()() as s:
        await R.seed(s, config.get_settings())
    r = await api.post("/internal/alerts", json={"alerts": [AM_ALERT]})
    assert r.status_code == 401
    r = await api.post(
        "/internal/alerts", headers={"Authorization": "Bearer test-internal"}, json={"alerts": [AM_ALERT]}
    )
    assert r.json()["alerts"][0]["delivered"]["oncall"].startswith("ok")
    alerts = (await api.get("/api/observability/alerts", headers=ADMIN)).json()
    assert alerts[0]["name"] == "PosterraAgentErrors" and alerts[0]["severity"] == "critical"


async def test_firing_alerts_counts_only_alerts_still_firing(api):
    """The header's count: an alert that fired and resolved isn't firing, and
    one that went quiet for more than 12 hours was lost, not still firing."""
    from datetime import timedelta

    from sqlalchemy import select

    from posterra_platform.routers import observability as R

    async with db.sessions()() as s:
        await R.seed(s, config.get_settings())
    auth = {"Authorization": "Bearer test-internal"}

    def alert(fp: str, status: str, name: str = "PosterraModelSlow") -> dict:
        return {**AM_ALERT, "status": status, "fingerprint": fp, "labels": {**AM_ALERT["labels"], "alertname": name}}

    # fp-a fires then resolves; fp-b fires twice (a re-send) and stays firing.
    for a in [alert("fp-a", "firing"), alert("fp-b", "firing"), alert("fp-a", "resolved"), alert("fp-b", "firing")]:
        await api.post("/internal/alerts", headers=auth, json={"alerts": [a]})
    # fp-c fired long ago and its resolve never arrived.
    lost = alert("fp-c", "firing", "PosterraGatewaySLOFastBurn")
    await api.post("/internal/alerts", headers=auth, json={"alerts": [lost]})
    async with db.sessions()() as s:
        old = (await s.scalars(select(db.AlertEvent).where(db.AlertEvent.fingerprint == "fp-c"))).one()
        old.at = db.now() - timedelta(hours=13)
        await s.commit()

    history = (await api.get("/api/observability/alerts", headers=ADMIN)).json()
    assert sum(a["status"] == "firing" for a in history) == 4
    firing = (await api.get("/api/observability/alerts/firing", headers=ADMIN)).json()
    assert [a["name"] for a in firing] == ["PosterraModelSlow"] and len(firing) == 1
    builder = jwt.encode(
        {"sub": "sub-b", "preferred_username": "bea", "realm_access": {"roles": []}, "exp": 4102444800, "iss": "test"},
        "x" * 32,
        algorithm="HS256",
    )
    r = await api.get("/api/observability/alerts/firing", headers={"Authorization": f"Bearer {builder}"})
    assert r.status_code == 403


async def test_response_header_and_audit_trace_id(api):
    r = await api.get("/api/observability/catalog", headers=ADMIN)
    assert r.status_code == 200
    with trace.get_tracer("t").start_as_current_span("change"):
        tid = telemetry.current_trace_id()
        await audit.record("ann", "test.change", "thing")
    events = (await api.get("/api/audit?action=test.change", headers=ADMIN)).json()
    assert events[0]["trace_id"] == tid
