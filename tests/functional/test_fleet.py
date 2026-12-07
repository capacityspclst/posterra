"""Exercise the Agent fleet view against a portal preview with synthetic API responses."""

import json
import os
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import expect, sync_playwright


def test_agent_fleet_dashboard():
    if not (preview := os.environ.get("POSTERRA_TEST_FLEET_PREVIEW")):
        pytest.skip(
            "Set POSTERRA_TEST_FLEET_PREVIEW to a portal preview with the dashboard"
        )
    agents = [
        {
            "id": "other:linkedin",
            "name": "LinkedIn Bot",
            "kind": "other",
            "state": "active",
            "status": "active",
            "owner": "Alex",
            "telemetry": "import",
            "imported": {"environment": "Spark", "gateway_key_lineage": "linkedin-bot"},
            "signals": {"model_calls": 0, "spend_usd": 0},
        },
        {
            "id": "key:linkedin-bot",
            "name": "LinkedIn service",
            "kind": "app",
            "state": "active",
            "status": "active",
            "owner": "Alex",
            "telemetry": "full",
            "signals": {"model_calls": 5, "spend_usd": 0.15},
        },
        {
            "id": "studio:help",
            "name": "Studio help desk",
            "kind": "studio",
            "state": "active",
            "status": "active",
            "owner": "Jordan",
            "signals": {"model_calls": 0, "spend_usd": 0},
        },
        {
            "id": "other:cloud",
            "name": "Cloud assistant",
            "kind": "bedrock",
            "state": "active",
            "status": "active",
            "owner": "Jordan",
            "risk_level": "high",
            "telemetry": "config",
            "imported": {"environment": "Cloud"},
            "signals": {"model_calls": 0, "spend_usd": 0},
        },
    ]
    bots = ("linkedin-bot",)
    keys = [
        {
            "id": bot,
            "kind": "service",
            "name": f"spark-{bot}",
            "status": "active",
            "models": ["spark-vllm"],
            "key_alias": f"service-spark-{bot}",
            "created_at": "2026-12-06T00:00:00Z",
            "budget_usd": 2 if bot == "linkedin-bot" else 0,
            "spend_usd": 0.15,
        }
        for bot in bots
    ]
    call = {
        "at": "2026-12-06T12:00:00Z",
        "alias": "spark-vllm",
        "model": "gpt-oss-120b",
        "tokens": 200,
        "spend_usd": 0.15,
        "status": "success",
    }
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )
        page = browser.new_page(viewport={"width": 1440, "height": 900})

        def serve(route):
            path = urlparse(route.request.url).path
            if path == "/api/me":
                data = {
                    "username": "tester",
                    "name": "Test Admin",
                    "roles": [],
                    "is_admin": True,
                    "tools": [
                        {"id": "grafana", "url": "http://grafana.example.invalid"}
                    ],
                }
            elif path == "/api/inventory":
                data = {"agents": agents, "summary": {}}
            elif path == "/api/inventory/studio%3Ahelp/workflow":
                data = {
                    "nodes": [
                        {"id": "a", "label": "Input", "kind": "step", "alias": ""},
                        {"id": "b", "label": "Summarize", "kind": "model", "alias": "agent-default"},
                        {"id": "c", "label": "Output", "kind": "step", "alias": ""},
                    ],
                    "edges": [
                        {"source": "a", "target": "b", "label": ""},
                        {"source": "b", "target": "c", "label": ""},
                    ],
                }
            elif path == "/api/keys":
                data = {"keys": keys}
            elif path.startswith("/api/keys/") and path.endswith("/activity"):
                data = {"calls": [call] if "/linkedin-bot/" in path else []}
            else:
                data = []
            route.fulfill(json=data)

        page.route("**/api/**", serve)
        page.goto(f"{preview.rstrip('/')}/inventory")
        expect(page.get_by_role("heading", name="Agent fleet")).to_be_visible()
        roster = page.get_by_role("region", name="Agent roster")
        details = page.get_by_role("complementary", name="Agent details")
        expect(details).to_be_visible()
        assert details.bounding_box()["x"] > roster.bounding_box()["x"]

        expect(page.get_by_role("button", name="View LinkedIn Bot")).to_be_visible()
        expect(page.get_by_role("button", name="View LinkedIn service")).to_have_count(
            0
        )
        expect(page.get_by_role("button", name="View Cloud assistant")).to_be_visible()
        attention = page.get_by_role("button", name="Needs attention · 1", exact=True)
        attention.click()
        expect(page.get_by_role("button", name="View LinkedIn Bot")).to_have_count(0)
        expect(page.get_by_text("High risk", exact=True)).to_be_visible()
        expect(
            page.get_by_role("link", name="Ownership and controls")
        ).to_have_attribute("href", "/inventory?view=list&agent=other%3Acloud")
        attention.click()
        page.get_by_label("Environment", exact=True).select_option("Cloud")
        expect(page.get_by_role("button", name="View LinkedIn Bot")).to_have_count(0)
        expect(
            page.get_by_text("No gateway key is linked to this agent.", exact=True)
        ).to_be_visible()
        page.get_by_label("Environment", exact=True).select_option("")
        page.get_by_role("button", name="View LinkedIn Bot").click()
        expect(page.get_by_role("row").filter(has_text="success")).to_contain_text(
            "200"
        )
        href = page.get_by_role("link", name="Investigate in Grafana").get_attribute(
            "href"
        )
        panes = json.loads(parse_qs(urlparse(href).query)["panes"][0])
        assert set(panes) == {"calls", "latency"}
        assert all(
            "service-spark-linkedin-bot" in pane["queries"][0]["expr"]
            for pane in panes.values()
        )

        page.get_by_text("Open a local trace.json report").locator("..").locator(
            "input"
        ).set_input_files(
            {
                "name": "trace.json",
                "mimeType": "application/json",
                "buffer": json.dumps(
                    {
                        "run_id": "synthetic",
                        "trace_id": "a" * 32,
                        "result": {
                            "status": "ready-for-review",
                            "text": "PRIVATE TEST DRAFT",
                        },
                        "calls": [
                            {
                                "stage": "draft",
                                "model": "spark-vllm",
                                "seconds": 2,
                                "input_tokens": 40,
                                "output_tokens": 10,
                            }
                        ],
                    }
                ).encode(),
            }
        )
        expect(page.get_by_text("Ready for review", exact=True)).to_be_visible()
        expect(page.get_by_text("spark-vllm · 2.0 s · 50 tokens", exact=True)).to_be_visible()
        expect(page.get_by_text("PRIVATE TEST DRAFT")).to_have_count(0)

        page.get_by_role("button", name="View Studio help desk").click()
        graph = page.get_by_role("region", name="Saved workflow diagram")
        graph.get_by_role("button", name="Model call Summarize agent-default").click()
        expect(page.get_by_text("Input → Summarize", exact=True)).to_be_visible()
        expect(page.get_by_text("Summarize → Output", exact=True)).to_be_visible()
        page.get_by_role("button", name="Run", exact=True).click()
        expect(page.get_by_text("Ready for review", exact=True)).to_have_count(0)

        page.set_viewport_size({"width": 390, "height": 844})
        expect(details).to_have_count(0)
        trigger = page.get_by_role("button", name="View Cloud assistant", exact=True)
        trigger.click()
        drawer = page.get_by_role("dialog", name="Agent details", exact=True)
        expect(drawer).to_be_visible()
        assert drawer.bounding_box()["width"] <= 390
        expect(
            drawer.get_by_role("heading", name="Cloud assistant", exact=True)
        ).to_be_visible()
        expect(
            drawer.get_by_text("No gateway key is linked to this agent.", exact=True)
        ).to_be_visible()
        page.keyboard.press("Escape")
        expect(drawer).to_have_count(0)
        expect(trigger).to_be_focused()
        page.get_by_role("button", name="View Studio help desk").click()
        expect(drawer.get_by_role("region", name="Saved workflow diagram")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth") <= 390
