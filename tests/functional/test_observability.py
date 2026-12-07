"""Follow a real request through OTLP and a synthetic alert through Alertmanager."""

import json
import os
import subprocess
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from time import monotonic, sleep
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


RECEIVER = """
import gzip
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        if self.path == "/v1/traces":
            request = ExportTraceServiceRequest.FromString(body)
            for resource in request.resource_spans:
                for scope in resource.scope_spans:
                    for span in scope.spans:
                        if span.trace_id.hex() == os.environ["TEST_TRACE"]:
                            print("trace", span.trace_id.hex(), span.name, flush=True)
        elif self.path == "/alerts":
            event = json.loads(body)
            for alert in event["alerts"]:
                if alert["labels"]["alertname"] == os.environ["TEST_ALERT"]:
                    print("alert", alert["status"], flush=True)
        self.send_response(200)
        self.end_headers()

HTTPServer(("0.0.0.0", 8080), Receiver).serve_forever()
"""


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def eventually(predicate, message, timeout=75):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if result := predicate():
            return result
        sleep(2)
    raise AssertionError(message)


def test_observability_trace_and_alert_delivery():
    context = os.environ["POSTERRA_TEST_OBSERVABILITY_CONTEXT"]
    namespace = os.environ.get("POSTERRA_TEST_OBSERVABILITY_NAMESPACE", "loom")
    release = os.environ.get("POSTERRA_TEST_OBSERVABILITY_RELEASE", "loom")
    name = f"functional-observability-{uuid4().hex[:8]}"
    trace_id = uuid4().hex

    def kube(*args, data=None):
        return subprocess.run(
            ["kubectl", "--context", context, "-n", namespace, *args],
            input=json.dumps(data) if data is not None else None,
            capture_output=True,
            text=True,
            check=True,
            timeout=110,
        ).stdout

    def read(kind, object_name):
        return json.loads(kube("get", kind, object_name, "-o", "json"))

    am_name = f"{release}-alertmanager"
    am = read("deployment", am_name)["spec"]["template"]["spec"]
    config = read("configmap", am_name)["data"]["alertmanager.yaml"]
    config = config.replace("group_wait: 30s", "group_wait: 1s").replace(
        "group_interval: 5m", "group_interval: 2s"
    )
    assert "group_wait: 1s" in config and "group_interval: 2s" in config
    platform = read("deployment", f"{release}-platform-api")
    image = next(
        c["image"]
        for c in platform["spec"]["template"]["spec"]["containers"]
        if c["name"] == "platform-api"
    )
    labels = {"app": name}
    pod = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "labels": labels},
        "spec": {
            "automountServiceAccountToken": False,
            "terminationGracePeriodSeconds": 2,
            "securityContext": am["securityContext"],
            "volumes": [
                {"name": "config", "configMap": {"name": name}},
                *(v for v in am["volumes"] if v["name"] in {"data", "token"}),
            ],
            "containers": [
                am["containers"][0],
                {
                    "name": "receiver",
                    "image": image,
                    "imagePullPolicy": "IfNotPresent",
                    "command": ["python", "-u", "-c", RECEIVER],
                    "env": [
                        {"name": "TEST_TRACE", "value": trace_id},
                        {"name": "TEST_ALERT", "value": name},
                    ],
                    "readinessProbe": {"tcpSocket": {"port": 8080}, "periodSeconds": 2},
                },
            ],
        },
    }
    resources = {
        "apiVersion": "v1",
        "kind": "List",
        "items": [
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": name},
                "data": {"alertmanager.yaml": config},
            },
            {
                "apiVersion": "v1",
                "kind": "Service",
                "metadata": {"name": name},
                "spec": {"selector": labels, "ports": [{"port": 8080}]},
            },
            pod,
        ],
    }

    def publish_alert(ends):
        payload = [
            {
                "labels": {"alertname": name, "severity": "info"},
                "annotations": {"summary": "Disposable Observability test"},
                "startsAt": starts.isoformat(),
                "endsAt": ends.isoformat(),
            }
        ]
        kube(
            "exec",
            name,
            "-c",
            "receiver",
            "--",
            "python",
            "-c",
            "import sys, urllib.request; "
            "r=urllib.request.Request('http://127.0.0.1:9093/api/v2/alerts', "
            "data=sys.argv[1].encode(), headers={'Content-Type':'application/json'}); "
            "assert urllib.request.urlopen(r, timeout=10).status == 200",
            json.dumps(payload),
        )

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )
        page = browser.new_context(base_url=os.environ["POSTERRA_TEST_URL"]).new_page()
        page.goto("/observability")
        page.locator("#username").fill(
            os.environ.get("POSTERRA_TEST_USER", "loom-admin")
        )
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()
        expect(
            page.get_by_role("heading", name="Observability", exact=True)
        ).to_be_visible()
        nav = page.get_by_role("navigation").get_by_role(
            "button", name="Observability", exact=True
        )
        expect(nav).to_have_attribute("aria-current", "page")
        api = page.request
        root = "/api/observability"
        status = checked(api.get(root))
        assert status["enabled"]
        assert not any(
            d["enabled"] and "alerts" in d["signals"] for d in status["destinations"]
        ), "The test requires a deployment without active alert destinations"

        cleanup.callback(
            kube, "delete", "pod,service,configmap", name, "--ignore-not-found"
        )
        kube("apply", "-f", "-", data=resources)
        kube("wait", "--for=condition=Ready", f"pod/{name}", "--timeout=90s")

        def destination(suffix, kind, settings, signal):
            dest_id = f"{name}-{suffix}"
            checked(
                api.post(
                    f"{root}/destinations",
                    data={
                        "id": dest_id,
                        "name": dest_id,
                        "type": kind,
                        "settings": settings,
                        "signals": [signal],
                    },
                ),
                201,
            )
            cleanup.callback(
                lambda: checked(api.delete(f"{root}/destinations/{dest_id}"))
            )
            return dest_id

        receiver = f"http://{name}.{namespace}.svc:8080"
        trace_dest = destination(
            "trace", "otlp", {"endpoint": receiver, "protocol": "http"}, "traces"
        )
        kube(
            "rollout", "status", f"deployment/{release}-otel-collector", "--timeout=90s"
        )
        request = api.patch(
            f"{root}/destinations/{trace_dest}",
            data={"name": f"{trace_dest}-renamed"},
            headers={"traceparent": f"00-{trace_id}-{uuid4().hex[:16]}-01"},
        )
        checked(request)
        assert request.headers["x-loom-trace-id"] == trace_id
        events = checked(api.get("/api/audit?action=observability.destination.update"))
        assert any(
            e["target"] == trace_dest and e["trace_id"] == trace_id for e in events
        )
        eventually(
            lambda: f"trace {trace_id} PATCH" in kube("logs", name, "-c", "receiver"),
            "Collector did not export the request span",
        )

        alert_dest = destination(
            "alert", "webhook", {"url": f"{receiver}/alerts"}, "alerts"
        )
        active = checked(api.get(root))["destinations"]
        assert {
            d["id"] for d in active if d["enabled"] and "alerts" in d["signals"]
        } == {alert_dest}
        starts = datetime.now(UTC) - timedelta(seconds=5)
        for state in ("firing", "resolved"):
            ends = datetime.now(UTC)
            if state == "firing":
                ends += timedelta(minutes=3)
            publish_alert(ends)
            event = eventually(
                lambda: next(
                    (
                        a
                        for a in checked(api.get(f"{root}/alerts?limit=200"))
                        if a["name"] == name and a["status"] == state
                    ),
                    None,
                ),
                f"The {state} alert did not reach the console",
            )
            assert event["delivered"][alert_dest].startswith("ok")
            assert f"alert {state}" in kube("logs", name, "-c", "receiver")

        page.get_by_role("button", name="Alerts", exact=True).click()
        rows = page.get_by_role("row").filter(has_text=name)
        for state in ("firing", "resolved"):
            row = rows.filter(has=page.get_by_text(state, exact=True))
            expect(row.get_by_text(alert_dest, exact=True)).to_be_visible()
