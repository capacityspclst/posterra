"""Verify scoped Rego policies through the deployed gateway and console."""

import json
import os
from contextlib import ExitStack
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_gateway_policy_lifecycle():
    marker = f"functional-policy-{uuid4().hex[:8]}"
    workspace = "functional-policies"
    blocked_word = f"{marker}-deny"
    reason = "Synthetic workspace rule blocked the test marker"
    email = f"{marker}@example.invalid"
    alias = os.environ["POSTERRA_TEST_LOCAL_ALIAS"]

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )
        page = browser.new_page(base_url=os.environ["POSTERRA_TEST_URL"])
        page.goto("/policies")
        page.locator("#username").fill(
            os.environ.get("POSTERRA_TEST_USER", "loom-admin")
        )
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()
        expect(page.get_by_role("heading", name="Policies", exact=True)).to_be_visible()
        navigation = page.get_by_role("navigation")
        expect(navigation.get_by_role("button", name="Policies", exact=True)).to_have_attribute("aria-current", "page")
        api = page.request
        assert checked(api.get("/api/policies"))["engine"] == "opa"
        gateway = checked(api.get("/api/me"))["gateway_url"].rstrip("/")

        def key_client(owner_type, owner):
            key = checked(
                api.post(
                    "/api/keys",
                    data={
                        "owner_type": owner_type,
                        "owner": owner,
                        "name": f"{marker}-{owner_type}",
                        "models": [alias],
                        "budget_usd": 1,
                        "expires_in_days": 1,
                    },
                )
            )
            cleanup.callback(lambda: checked(api.post(f"/api/keys/{key['id']}/revoke")))
            client = playwright.request.new_context(
                extra_http_headers={"Authorization": f"Bearer {key['key']}"}
            )
            cleanup.callback(client.dispose)
            return client

        affected = key_client("workspace", workspace)
        outside = key_client("service", marker)

        def chat(client, prompt):
            return client.post(
                f"{gateway}/v1/chat/completions",
                data={
                    "model": alias,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 192,
                    "temperature": 0,
                },
                timeout=90_000,
            )

        rego = f"""
deny contains {json.dumps(reason)} if {{
    input.workspace == {json.dumps(workspace)}
    contains(input.text, {json.dumps(blocked_word)})
}}
redact contains "EMAIL_ADDRESS" if {{
    input.workspace == {json.dumps(workspace)}
    input.detections.pii.EMAIL_ADDRESS > 0
}}
"""
        policy = checked(
            api.post(
                "/api/policies",
                data={"name": marker, "rego": rego, "points": ["gateway"]},
            ),
            201,
        )
        policy_id = policy["id"]
        path = f"/api/policies/{policy_id}"
        cleanup.callback(lambda: checked(api.delete(path)))

        publish = {"mode": "monitor"}
        checked(api.post(f"{path}/publish", data=publish), 409)
        active = checked(
            api.post(f"{path}/publish", data={**publish, "without_replay": True})
        )
        assert active["mode"] == "monitor"

        blocked_prompt = f"{blocked_word}. Reply with READY."
        checked(chat(affected, blocked_prompt))
        mode = checked(api.post(f"{path}/mode", data={"mode": "enforce"}))
        assert mode["mode"] == "enforce"
        denied = checked(chat(affected, blocked_prompt), 400)
        assert reason in json.dumps(denied)
        checked(chat(outside, blocked_prompt))
        checked(chat(affected, "Reply with READY."))

        echo_prompt = (
            f"Repeat the exact text after DATA and nothing else. DATA: {email}"
        )
        echoed = checked(chat(affected, echo_prompt))["choices"][0]["message"][
            "content"
        ]
        assert "<EMAIL_ADDRESS>" in echoed
        assert email not in echoed

        decisions = [
            decision
            for decision in checked(api.get("/api/policies"))["decisions"]
            if decision["policy_id"] == policy_id
        ]
        assert [(item["mode"], item["action"]) for item in decisions] == [
            ("enforce", "redact"),
            ("enforce", "deny"),
            ("monitor", "deny"),
        ]
        assert all(
            item["workspace"] == workspace and item["model"] == alias
            for item in decisions
        )
        assert email not in json.dumps(decisions) and blocked_word not in json.dumps(
            decisions
        )

        page.reload()
        recent = page.locator("section.card").filter(
            has=page.get_by_role("heading", name="Recent decisions", exact=True)
        )
        rows = recent.get_by_role("row").filter(has_text=marker)
        expect(rows).to_have_count(3)
        for verdict in ("would block", "blocked", "redacted"):
            expect(rows.get_by_text(verdict, exact=True)).to_be_visible()

        checked(api.post(f"{path}/mode", data={"mode": "off"}))
        checked(chat(affected, blocked_prompt))
        audit = checked(api.get("/api/audit?action=policy."))
        assert {event["action"] for event in audit if event["target"] == policy_id} >= {
            "policy.create",
            "policy.publish",
            "policy.mode",
        }
