"""Reconcile live gateway and imported usage through the deployed AI usage page."""

import os
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from time import monotonic, sleep
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_ai_usage_gateway_and_csv():
    marker = f"functional-usage-{uuid4().hex[:8]}"
    alias = os.environ["POSTERRA_TEST_LOCAL_ALIAS"]
    today = datetime.now(UTC).date()
    older = today - timedelta(days=12)

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )
        page = browser.new_page(
            base_url=os.environ["POSTERRA_TEST_URL"], locale="en-US", timezone_id="UTC"
        )
        page.goto("/usage")
        page.locator("#username").fill(
            os.environ.get("POSTERRA_TEST_USER", "loom-admin")
        )
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()
        expect(page.get_by_role("heading", name="AI usage", exact=True)).to_be_visible()
        expect(
            page.get_by_role("navigation").get_by_role(
                "button", name="AI usage Beta", exact=True
            )
        ).to_be_visible()
        api = page.request

        def overview(days):
            return checked(api.get(f"/api/usage?days={days}"))

        def source_usage(report, source_id):
            return next(row for row in report["by_source"] if row["id"] == source_id)

        initial = overview(7)
        gateway = checked(api.get("/api/me"))["gateway_url"]
        key = checked(
            api.post(
                "/api/keys",
                data={
                    "owner_type": "service",
                    "owner": marker,
                    "name": marker,
                    "models": [alias],
                    "budget_usd": 1,
                    "expires_in_days": 1,
                },
            )
        )
        key_id = key["id"]
        cleanup.callback(lambda: checked(api.post(f"/api/keys/{key_id}/revoke")))
        client = playwright.request.new_context(
            extra_http_headers={"Authorization": f"Bearer {key['key']}"}
        )
        cleanup.callback(client.dispose)
        reply = checked(
            client.post(
                f"{gateway.rstrip('/')}/v1/chat/completions",
                data={
                    "model": alias,
                    "messages": [{"role": "user", "content": "Reply with READY."}],
                },
                timeout=90_000,
            )
        )
        tokens = reply["usage"]["total_tokens"]
        assert tokens > 0

        deadline = monotonic() + 30
        while True:
            live = overview(7)
            calls = checked(api.get(f"/api/keys/{key_id}/activity"))["calls"]
            if (
                calls
                and live["totals"]["loom"]["requests"]
                > initial["totals"]["loom"]["requests"]
            ):
                break
            assert monotonic() < deadline, (
                "Gateway usage did not reach the spend and usage reports"
            )
            sleep(1)
        assert len(calls) == 1
        assert calls[0]["alias"] == alias and calls[0]["tokens"] == tokens
        assert (
            live["totals"]["loom"]["tokens"]
            >= initial["totals"]["loom"]["tokens"] + tokens
        )

        page.get_by_role("button", name="Add a source").click()
        dialog = page.get_by_role("dialog", name="Add a usage source")
        dialog.get_by_role("combobox").select_option("csv")
        dialog.get_by_role("textbox", name="Name", exact=True).fill(marker)
        with page.expect_response("**/api/usage/sources") as added:
            dialog.get_by_role("button", name="Add", exact=True).click()
        source_id = checked(added.value, 201)["id"]
        source_url = f"/api/usage/sources/{source_id}"
        cleanup.callback(lambda: checked(api.delete(source_url)))

        file = (
            "date,provider,model,application,input_tokens,output_tokens,requests,cost_usd\n"
            f"{today},{marker},synthetic-model,{marker},250,125,3,123.45\n"
            f"{older},{marker},synthetic-model,{marker},50,25,1,23.45\n"
        )
        edit = page.get_by_role("dialog", name=marker)
        edit.locator("input[type=file]").set_input_files(
            {
                "name": "synthetic-usage.csv",
                "mimeType": "text/csv",
                "buffer": file.encode(),
            }
        )
        with page.expect_response(f"**{source_url}/import") as imported:
            edit.get_by_role("button", name="Save and import").click()
        assert "Imported 2 lines" in checked(imported.value)["last_message"]

        period = page.get_by_role("combobox", name="Period")
        period.select_option("7")
        source_row = (
            page.get_by_role("row")
            .filter(has=page.get_by_role("button", name="Import", exact=True))
            .filter(has_text=marker)
        )
        expect(source_row.get_by_role("cell", name="375", exact=True)).to_be_visible()
        expect(
            source_row.get_by_role("cell", name="$123.45", exact=True)
        ).to_be_visible()
        report = overview(7)
        source = source_usage(report, source_id)
        assert (source["requests"], source["tokens"], source["cost_usd"]) == (
            3,
            375,
            123.45,
        )
        provider = next(
            row for row in report["by_provider"] if row["provider"] == marker
        )
        assert (provider["outside_tokens"], provider["outside_cost_usd"]) == (
            375,
            123.45,
        )
        person = next(
            row for row in report["top_principals"] if row["principal"] == marker
        )
        assert (person["tokens"], person["cost_usd"]) == (375, 123.45)
        assert any(
            row["provider"] == marker and row["model"] == "synthetic-model"
            for row in report["top_models"]
        )

        page.get_by_role("combobox", name="Measure").select_option("tokens")
        expect(page.get_by_role("heading", name="Daily tokens")).to_be_visible()
        provider_row = page.get_by_role("row").filter(
            has=page.get_by_role("cell", name=marker, exact=True)
        )
        expect(
            provider_row.filter(
                has=page.get_by_role("cell", name="0%", exact=True)
            ).get_by_text("375")
        ).to_be_visible()
        period.select_option("30")
        expect(source_row.get_by_role("cell", name="450", exact=True)).to_be_visible()
        expect(
            source_row.get_by_role("cell", name="$146.90", exact=True)
        ).to_be_visible()
        extended = source_usage(overview(30), source_id)
        assert (
            extended["requests"],
            extended["tokens"],
            round(extended["cost_usd"], 2),
        ) == (4, 450, 146.90)

        source_row.get_by_role("button", name="Import", exact=True).click()
        edit.get_by_role("checkbox", name="Count this source's usage").uncheck()
        edit.get_by_role("button", name="Save", exact=True).click()
        expect(source_row.get_by_text("off", exact=True)).to_be_visible()
        assert all(row["id"] != source_id for row in overview(30)["by_source"])
