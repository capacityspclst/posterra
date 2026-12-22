"""Publish and invoke a disposable Studio agent and exercise its kill switch."""

import json
import os
import re
import secrets
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from console import nav_link
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def chat_answer(response):
    for run in checked(response)["outputs"]:
        for output in run["outputs"]:
            for item in output.get("results", {}).values():
                if isinstance(item, dict) and item.get("text"):
                    return item["text"]
            for message in output.get("messages", []):
                if message.get("message"):
                    return message["message"]
    raise AssertionError("Studio returned no chat answer")


def test_studio_agent_ownership_and_kill_switch():
    marker = f"functional-agent-{uuid4().hex[:8]}"
    alias = os.environ["POSTERRA_TEST_LOCAL_ALIAS"]
    console = os.environ["POSTERRA_TEST_URL"].rstrip("/")
    builder_name = os.environ.get("POSTERRA_TEST_BUILDER_USER", "builder")
    template = (
        Path(__file__).resolve().parents[2] / "deploy/helm/posterra/flows/email-triage.json"
    )
    graph = json.loads(template.read_text(encoding="utf-8"))
    graph.update(
        name=marker,
        endpoint_name=marker,
        description="Disposable synthetic functional test",
    )
    for node in graph["data"]["nodes"]:
        data = node["data"]
        fields = data.get("node", {}).get("template", {})
        if data["type"] == "Prompt Template":
            fields["template"]["value"] = (
                "Reply with the single word READY. Message: {email}"
            )
        if "PosterraModelComponent" in data["type"]:
            fields["model_name"]["value"] = alias
            fields["max_tokens"]["value"] = 192
            fields["temperature"]["value"] = 0

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )

        def sign_in(path, username, password):
            page = browser.new_context(base_url=console).new_page()
            page.goto(path)
            page.locator("#username").fill(username)
            page.locator("#password").fill(password)
            page.locator("#kc-login").click()
            return page

        admin_page = sign_in(
            "/inventory?view=list",
            os.environ.get("POSTERRA_TEST_USER", "posterra-admin"),
            os.environ["POSTERRA_TEST_PASSWORD"],
        )
        expect(
            admin_page.get_by_role("heading", name="Agents", exact=True)
        ).to_be_visible()
        navigation = admin_page.get_by_role("navigation")
        expect(
            nav_link(admin_page, "Agents")
        ).to_have_attribute("aria-current", "page")
        admin = admin_page.request
        studio = checked(admin.get("/api/me"))["studio_url"].rstrip("/")
        catalog_url = "/api/studio/catalog"
        catalog = checked(admin.get(catalog_url))
        assert catalog["in_sync"]
        assert any(c["posterra"] and c["visible"] for c in catalog["components"])
        assert any(
            not c["approved"] and not c["visible"] for c in catalog["components"]
        )
        catalog_page = admin_page.context.new_page()
        catalog_page.goto("/studio")
        expect(
            catalog_page.get_by_role("heading", name="Studio", exact=False).first
        ).to_be_visible()
        studio_nav = nav_link(catalog_page, "Studio catalog")
        expect(studio_nav).to_have_attribute("aria-current", "page")
        catalog_page.get_by_role("button", name="Show all components").click()
        expect(
            catalog_page.get_by_role("button", name="Show approved only")
        ).to_be_visible()

        builder = sign_in(
            "/my-ai", builder_name, os.environ["POSTERRA_TEST_BUILDER_PASSWORD"]
        )
        expect(builder.get_by_role("heading", name="My agents", exact=True)).to_be_visible()
        checked(builder.request.get(catalog_url), 403)
        studio_page = builder.context.new_page()
        studio_page.goto(studio)
        assert studio_page.url.startswith(studio)
        studio_api = studio_page.request
        flow = checked(studio_api.post(f"{studio}/api/v1/flows/", data=graph), 201)
        flow_id = flow["id"]
        cleanup.callback(
            lambda: checked(studio_api.delete(f"{studio}/api/v1/flows/{flow_id}"))
        )

        agent_path = f"/api/agents/{flow_id}"
        studio_page.goto(f"{studio}/flow/{flow_id}")
        publish_button = studio_page.locator(".posterra-publish")
        expect(publish_button).to_have_text("Publish agent", timeout=20_000)

        def publish_from_editor():
            publish_button.click()
            dialog = studio_page.get_by_role("dialog")
            with studio_page.expect_response(
                lambda response: response.url.endswith(f"/posterra-api/agents/{flow_id}/publish"),
                timeout=30_000,
            ) as response:
                # "Publish agent", or "Submit for review" when the agent needs a reviewer.
                dialog.get_by_role(
                    "button", name=re.compile(r"^(Publish agent|Submit for review|Resubmit for review)$")
                ).click()
            return checked(response.value)

        published = publish_from_editor()
        cleanup.callback(lambda: checked(builder.request.post(f"{agent_path}/retire")))
        if published["status"] == "pending":
            pending = studio_page.get_by_role("dialog")
            expect(pending.get_by_text("Sent for review", exact=True)).to_be_visible()
            pending.get_by_role("button", name="Done").click()
            queue = checked(admin.get("/api/agents/reviews"))["pending"]
            revision = next(
                item["revision"] for item in queue if item["flow_id"] == flow_id
            )
            checked(
                admin.post(
                    f"{agent_path}/approve",
                    data={"note": "Synthetic functional test", "revision": revision},
                )
            )
            studio_page.reload()
            expect(publish_button).to_have_text("Publish agent", timeout=20_000)
            published = publish_from_editor()
        live = studio_page.get_by_role("dialog")
        expect(live.get_by_text(f"{marker} is live", exact=True)).to_be_visible()
        live.get_by_role("button", name="Done").click()
        assert published["status"] == "published" and published["owner"] == builder_name
        endpoint_key = published["api_key"]
        assert endpoint_key
        studio_keys = checked(studio_api.get(f"{studio}/api/v1/api_key/"))["api_keys"]
        key_name = f"{published['key_alias']} endpoint"
        endpoint_id = next(key["id"] for key in studio_keys if key["name"] == key_name)
        cleanup.callback(
            lambda: checked(studio_api.delete(f"{studio}/api/v1/api_key/{endpoint_id}"))
        )

        observer_name = f"{marker}-observer"
        observer = checked(
            admin.post(
                "/api/users",
                data={
                    "username": observer_name,
                    "email": f"{observer_name}@example.invalid",
                    "first_name": "Functional",
                    "last_name": "Observer",
                },
            )
        )
        cleanup.callback(lambda: checked(admin.delete(f"/api/users/{observer['id']}")))
        observer_page = sign_in("/my-ai", observer_name, observer["temporary_password"])
        try:
            observer_page.locator("#password-new").wait_for(timeout=10_000)
        except PlaywrightTimeoutError:
            observer_page.context.close()
            reset = checked(admin.post(f"/api/users/{observer['id']}/reset-password"))
            observer_page = sign_in(
                "/my-ai", observer_name, reset["temporary_password"]
            )
        password = f"Ft!3{secrets.token_urlsafe(24)}"
        observer_page.locator("#password-new").fill(password)
        observer_page.locator("#password-confirm").fill(password)
        observer_page.locator("#password-confirm").press("Enter")
        expect(
            observer_page.get_by_role("heading", name="My agents", exact=True)
        ).to_be_visible()
        assert checked(observer_page.request.get(agent_path))["status"] == "draft"
        checked(observer_page.request.post(f"{agent_path}/retire"), 403)
        other_studio = observer_page.context.new_page()
        other_studio.goto(studio)
        private_flow = other_studio.request.get(
            f"{studio}/api/v1/flows/{flow_id}", max_redirects=0
        )
        assert private_flow.status in {401, 403, 404}

        inv_path = f"/api/inventory/studio:{flow_id}"
        inventory = checked(admin.get("/api/inventory"))["agents"]
        entry = next(agent for agent in inventory if agent["id"] == f"studio:{flow_id}")
        assert (
            entry["name"] == marker
            and entry["owner"] == builder_name
            and entry["state"] == "active"
        )
        owned = checked(builder.request.get("/api/inventory/mine"))
        assert any(agent["id"] == entry["id"] for agent in owned)
        checked(observer_page.request.get(inv_path), 403)

        client = playwright.request.new_context()
        cleanup.callback(client.dispose)
        endpoint = published["endpoint"]
        assert endpoint == f"{studio}/api/v1/run/{flow_id}"

        def invoke(key=None):
            headers = {"x-api-key": key} if key else {}
            return client.post(
                endpoint,
                headers=headers,
                data={
                    "input_value": "Synthetic invocation check",
                    "input_type": "chat",
                    "output_type": "chat",
                    "session_id": str(uuid4()),
                },
                timeout=90_000,
            )

        assert invoke().status in (401, 403)
        assert "READY" in chat_answer(invoke(endpoint_key)).upper()

        admin_page.reload()
        row = admin_page.get_by_role("row").filter(has_text=marker)
        row.get_by_role("button", name="Open", exact=True).click()
        dialog = admin_page.get_by_role("dialog")
        dialog.get_by_role("textbox", name="Reason").fill("Synthetic kill-switch check")
        with admin_page.expect_response(
            lambda response: response.url.endswith("/kill")
        ) as killed:
            dialog.get_by_role("button", name="Switch off", exact=True).click()
        result = checked(killed.value)
        assert result["keys_blocked"] == 1 and not result["errors"]
        expect(
            dialog.get_by_text("Synthetic kill-switch check", exact=False)
        ).to_be_visible()
        blocked = invoke(endpoint_key)
        assert not blocked.ok, (
            "The published endpoint still answered after the kill switch"
        )

        with admin_page.expect_response(
            lambda response: response.url.endswith("/restore")
        ) as restored:
            dialog.get_by_role("button", name="Switch back on", exact=True).click()
        assert not checked(restored.value)["errors"]
        assert "READY" in chat_answer(invoke(endpoint_key)).upper()
