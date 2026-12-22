"""Check live model inventory and switch a disposable gateway alias."""

import os
from contextlib import contextmanager
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


@contextmanager
def disposable_alias(api):
    name = f"functional-models-{uuid4().hex[:10]}"
    path = f"/api/gateway/aliases/{name}"
    try:
        yield name, path
    finally:
        response = api.delete(path)
        if response.status != 404:
            checked(response)
        aliases = checked(api.get("/api/gateway"))["aliases"]
        assert all(alias["name"] != name for alias in aliases)


def test_models_readiness_and_alias_switch():
    source_names = [
        os.environ["POSTERRA_TEST_LOCAL_ALIAS"],
        os.environ["POSTERRA_TEST_MODELS_CANDIDATE"],
    ]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )
        page = browser.new_context(base_url=os.environ["POSTERRA_TEST_URL"]).new_page()
        page.goto("/models")
        page.locator("#username").fill(
            os.environ.get("POSTERRA_TEST_USER", "posterra-admin")
        )
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()
        expect(page.get_by_role("navigation")).to_be_visible()
        api = page.request

        servers = checked(api.get("/api/models"))["servers"]
        inventory = {
            model["id"]: (server, model)
            for server in servers
            for model in server["models"]
        }
        aliases = {
            alias["name"]: alias
            for alias in checked(api.get("/api/gateway"))["aliases"]
        }
        targets = []
        for name in source_names:
            route = aliases[name]
            assert route["type"] == "chat"
            assert len(route["models"]) == 1
            server, model = inventory[route["models"][0]["id"]]
            assert server["kind"] in {"ollama", "openai", "vllm-managed"}
            assert server["reachable"], server["name"]
            assert model["status"] == "ready", model["served_name"]
            assert model.get("present_on_server", True), model["served_name"]
            row = page.get_by_role("row").filter(
                has=page.get_by_text(model["served_name"], exact=True)
            )
            expect(row.get_by_text("ready", exact=True)).to_be_visible()
            targets.append(model)

        assert targets[0]["id"] != targets[1]["id"]
        with disposable_alias(api) as (name, path):
            upstreams = set()
            for target in targets:
                checked(
                    api.put(path, data={"type": "chat", "model_ids": [target["id"]]})
                )
                live = {
                    alias["name"]: alias
                    for alias in checked(api.get("/api/gateway"))["aliases"]
                }
                assert live[name]["live_deployments"] == 1
                assert [model["id"] for model in live[name]["models"]] == [target["id"]]
                result = checked(api.post(f"{path}/test", timeout=190_000))
                assert result["ok"], (
                    f"Model {target['served_name']} returned HTTP {result['status']}"
                )
                assert result["model"] == name
                assert result["served_by"] != name, (
                    "Gateway did not identify the upstream"
                )
                upstreams.add(result["served_by"])
            assert len(upstreams) == 2, "Both calls reached the same upstream"
