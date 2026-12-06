"""Recover an isolated, deliberately unready deployment from the Health page."""

import json
import os
import subprocess
from contextlib import ExitStack
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_health_reports_failure_and_recovers_with_audited_restart():
    context = os.environ["POSTERRA_TEST_HEALTH_CONTEXT"]
    namespace = os.environ.get("POSTERRA_TEST_HEALTH_NAMESPACE", "loom")
    release = os.environ.get("POSTERRA_TEST_HEALTH_RELEASE", "loom")
    base_url = os.environ["POSTERRA_TEST_URL"]
    name = f"{release}-functional-health-{uuid4().hex[:8]}"

    def kubectl(*args, document=None):
        result = subprocess.run(
            ["kubectl", "--context", context, "-n", namespace, *args],
            input=json.dumps(document) if document is not None else None,
            capture_output=True,
            text=True,
            check=True,
            timeout=45,
        )
        return result.stdout

    def set_startup_state(state):
        kubectl(
            "apply",
            "-f",
            "-",
            document={
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": name},
                "data": {"startup": state},
            },
        )

    platform = json.loads(
        kubectl("get", "deployment", f"{release}-platform-api", "-o", "json")
    )
    image = next(
        c["image"]
        for c in platform["spec"]["template"]["spec"]["containers"]
        if c["name"] == "platform-api"
    )
    labels = {
        "app.kubernetes.io/instance": release,
        "app.kubernetes.io/component": name,
    }
    deployment = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "labels": labels},
        "spec": {
            "replicas": 1,
            "selector": {"matchLabels": labels},
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "automountServiceAccountToken": False,
                    "terminationGracePeriodSeconds": 2,
                    "volumes": [{"name": "startup", "configMap": {"name": name}}],
                    "containers": [
                        {
                            "name": "fixture",
                            "image": image,
                            "imagePullPolicy": "IfNotPresent",
                            "command": [
                                "/bin/sh",
                                "-c",
                                'if [ "$(cat /startup/startup)" = ready ]; then sleep 5; touch /tmp/ready; fi; exec sleep 600',
                            ],
                            "volumeMounts": [
                                {
                                    "name": "startup",
                                    "mountPath": "/startup",
                                    "readOnly": True,
                                }
                            ],
                            "readinessProbe": {
                                "exec": {"command": ["test", "-f", "/tmp/ready"]},
                                "periodSeconds": 2,
                            },
                            "resources": {
                                "requests": {"cpu": "10m", "memory": "8Mi"},
                                "limits": {"memory": "32Mi"},
                            },
                        }
                    ],
                },
            },
        },
    }

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )

        def sign_in(route, user, password):
            page = browser.new_context(base_url=base_url).new_page()
            page.goto(route)
            page.locator("#username").fill(user)
            page.locator("#password").fill(password)
            page.locator("#kc-login").click()
            expect(page.get_by_role("navigation")).to_be_visible()
            return page

        username = os.environ.get("POSTERRA_TEST_USER", "loom-admin")
        admin = sign_in("/health", username, os.environ["POSTERRA_TEST_PASSWORD"])
        health_nav = admin.get_by_role("navigation").get_by_role(
            "button", name="Health", exact=True
        )
        expect(health_nav).to_have_attribute("aria-current", "page")
        api = admin.request
        assert checked(api.get("/api/health"))["service_actions"]["enabled"]
        builder = sign_in(
            "/my-ai",
            os.environ.get("POSTERRA_TEST_BUILDER_USER", "builder"),
            os.environ["POSTERRA_TEST_BUILDER_PASSWORD"],
        )
        checked(builder.request.get("/api/health"), 403)
        path = f"/api/health/services/{name}/restart"
        checked(
            builder.request.post(path, data={"reason": "Builder access check"}), 403
        )

        cleanup.callback(
            kubectl, "delete", "configmap", name, "--ignore-not-found=true"
        )
        set_startup_state("unready")
        cleanup.callback(
            kubectl,
            "delete",
            "deployment",
            name,
            "--ignore-not-found=true",
            "--cascade=foreground",
            "--timeout=40s",
        )
        kubectl("apply", "-f", "-", document=deployment)

        admin.get_by_role("tab", name="Table").click()
        row = admin.get_by_role("row").filter(has_text=name)
        expect(row.get_by_text("Down", exact=True)).to_be_visible(timeout=60_000)
        expect(row.get_by_text("0/1", exact=True)).to_be_visible()
        initial = next(
            s for s in checked(api.get("/api/health"))["services"] if s["id"] == name
        )
        original_pods = {pod["name"] for pod in initial["pods"]}
        assert original_pods
        expect(row.get_by_role("button", name="Restart", exact=True)).to_be_enabled()

        set_startup_state("ready")
        admin.reload()
        admin.get_by_role("tab", name="Table").click()
        expect(row.get_by_text("Down", exact=True)).to_be_visible()
        row.get_by_role("button", name="Restart", exact=True).click()
        dialog = admin.get_by_role("dialog")
        submit = dialog.get_by_role("button", name="Restart", exact=True)
        expect(submit).to_be_disabled()
        reason = f"Recover disposable deployment {name}"
        dialog.get_by_role("textbox", name="Reason").fill(reason)
        with admin.expect_response(f"**{path}") as response:
            submit.click()
        result = checked(response.value)
        assert result["restarting"] and result["name"] == name
        checked(api.post(path, data={"reason": "Duplicate functional restart"}), 409)

        expect(row.get_by_text("Healthy", exact=True)).to_be_visible(timeout=75_000)
        expect(row.get_by_text("1/1", exact=True)).to_be_visible()
        data = checked(api.get("/api/health"))
        recovered = next(s for s in data["services"] if s["id"] == name)
        assert recovered["restarted_at"] == result["at"]
        new_pods = {pod["name"] for pod in recovered["pods"] if pod["ready"]}
        assert len(new_pods) == 1 and original_pods.isdisjoint(new_pods)
        assert any(
            a["actor"] == username and a["reason"] == reason and a["outcome"] == "ok"
            for a in data["recent_actions"]
        )
        expect(admin.get_by_text(reason, exact=False)).to_be_visible(timeout=20_000)
