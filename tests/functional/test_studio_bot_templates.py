"""Publish disposable bot templates and verify every model stage is metered."""

import json
import os
from contextlib import ExitStack
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import pytest
from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}: {response.text()[:500]}"
    return response.json()


@pytest.mark.parametrize(("template", "stages"), [("observable-chat-bot", 1), ("draft-and-review-bot", 2)])
def test_published_bot_template_records_each_model_stage(template, stages):
    source = Path(__file__).resolve().parents[2] / "deploy/helm/posterra/flows" / f"{template}.json"
    graph = json.loads(source.read_text())
    name = f"functional-{template}-{uuid4().hex[:8]}"
    graph.update(name=name, endpoint_name=name)
    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(executable_path=os.environ.get("POSTERRA_TEST_CHROME"))

        def sign_in(user, password):
            page = browser.new_context(base_url=os.environ["POSTERRA_TEST_URL"]).new_page()
            page.goto("/my-ai")
            page.locator("#username").fill(user)
            page.locator("#password").fill(password)
            page.locator("#kc-login").click()
            expect(page.get_by_role("heading", name="My agents", exact=True)).to_be_visible()
            return page

        administrator = sign_in(
            os.environ.get("POSTERRA_TEST_USER", "posterra-admin"),
            os.environ["POSTERRA_TEST_PASSWORD"],
        )
        builder = sign_in(
            os.environ.get("POSTERRA_TEST_BUILDER_USER", "builder"),
            os.environ["POSTERRA_TEST_BUILDER_PASSWORD"],
        )
        admin = administrator.request
        studio = checked(admin.get("/api/me"))["studio_url"].rstrip("/")
        editor = builder.context.new_page()
        editor.goto(studio)
        studio_api = editor.request
        flow_id = checked(studio_api.post(f"{studio}/api/v1/flows/", data=graph), 201)["id"]
        cleanup.callback(lambda: checked(studio_api.delete(f"{studio}/api/v1/flows/{flow_id}")))
        path = f"/api/agents/{flow_id}"
        published = checked(builder.request.post(f"{path}/publish", data={"create_api_key": True}))
        cleanup.callback(lambda: checked(builder.request.post(f"{path}/retire")))
        if published["status"] == "pending":
            pending = checked(admin.get("/api/agents/reviews"))["pending"]
            revision = next(row["revision"] for row in pending if row["flow_id"] == flow_id)
            checked(
                admin.post(
                    f"{path}/approve",
                    data={"revision": revision, "note": "Synthetic template check"},
                )
            )
            published = checked(builder.request.post(f"{path}/publish", data={"create_api_key": True}))
        assert published["status"] == "published"
        assert "agent-default" in published["models"]

        endpoint_name = f"{published['key_alias']} endpoint"
        keys = checked(studio_api.get(f"{studio}/api/v1/api_key/"))["api_keys"]
        endpoint_id = next(key["id"] for key in keys if key["name"] == endpoint_name)
        cleanup.callback(lambda: checked(studio_api.delete(f"{studio}/api/v1/api_key/{endpoint_id}")))
        client = playwright.request.new_context()
        cleanup.callback(client.dispose)
        result = checked(
            client.post(
                published["endpoint"],
                headers={"x-api-key": published["api_key"]},
                data={
                    "input_value": "Write a one-line reminder to bring a notebook to a fictional workshop.",
                    "input_type": "chat",
                    "output_type": "chat",
                    "session_id": name,
                },
                timeout=120_000,
            )
        )
        assert result["outputs"] and result["outputs"][0]["outputs"]

        issued = checked(admin.get("/api/keys"))["keys"]
        key = next(row for row in issued if row.get("flow_id") == flow_id)
        deadline = monotonic() + 40
        while monotonic() < deadline:
            calls = checked(admin.get(f"/api/keys/{key['id']}/activity"))["calls"]
            complete = [call for call in calls if call["alias"] == "agent-default" and (call["tokens"] or 0) > 0]
            if len(complete) >= stages:
                break
            sleep(2)
        assert len(complete) == stages, f"Expected {stages} metered calls, got {len(complete)}"
