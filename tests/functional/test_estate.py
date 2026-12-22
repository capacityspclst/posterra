"""Exercise AI estate in the console against the bundled Entra simulator."""

import os
import re

from playwright.sync_api import expect, sync_playwright


def test_ai_estate_discovery():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("POSTERRA_TEST_CHROME"))
        page = browser.new_page(base_url=os.environ["POSTERRA_TEST_URL"])
        page.goto("/estate")
        page.locator("#username").fill(os.environ.get("POSTERRA_TEST_USER", "posterra-admin"))
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()
        expect(page.get_by_role("heading", name="AI estate", exact=True)).to_be_visible()

        def json_get(path):
            response = page.request.get(path)
            assert response.ok, f"{path} returned {response.status}"
            return response.json()

        estate = json_get("/api/estate")
        demo = next(connection for connection in estate["entra_connections"] if connection["name"] == "Entra ID (demo)")
        settings = json_get(f"/api/connections/{demo['id']}")["settings"]
        mock_url = os.environ["POSTERRA_TEST_MOCK_ENTRA_URL"].rstrip("/")
        assert settings["graph_url"] == f"{mock_url}/graph"
        assert settings["login_url"] == f"{mock_url}/entra"

        def begin_scan():
            page.get_by_role("button", name="Scan Entra ID").click()
            scan = page.get_by_role("dialog", name="Scan Entra ID for AI apps")
            scan.get_by_role("combobox").nth(0).select_option(demo["id"])
            scan.get_by_role("combobox").nth(1).select_option("7")
            return scan.get_by_role("button", name="Scan", exact=True)

        def scan_entra():
            submit = begin_scan()
            with page.expect_response("**/api/estate/scan") as result:
                submit.click()
            assert result.value.ok, f"Scan returned {result.value.status}"
            scan = result.value.json()
            assert scan["outcome"] == "ok"
            assert {step["step"] for step in scan["steps"] if step["ok"]} == {
                "Enterprise apps", "Consent grants", "Sign-ins",
            }
            return scan

        scan_entra()
        otter = json_get("/api/estate/apps/otter")
        assert "Calendars.Read" in otter["scopes"]
        assert otter["people"] >= 2
        rescan = scan_entra()
        assert rescan["new_apps"] == 0
        repeated = json_get("/api/estate/apps/otter")
        assert repeated["events"] == otter["events"]
        assert repeated["people"] == otter["people"]

        page.get_by_role("textbox", name="Search apps").fill("Otter")
        row = page.get_by_role("row").filter(has_text=re.compile(r"Otter", re.IGNORECASE))
        expect(row).to_have_count(1)
        row.get_by_role("button", name="Review").click()
        review = page.get_by_role("dialog")
        expect(review.get_by_text("Calendars.Read", exact=True)).to_be_visible()
        expect(review.get_by_text("morgan.lee@acme.example", exact=True)).to_be_visible()
        review.get_by_role("button", name="Close", exact=True).click()
        page.get_by_role("textbox", name="Search apps").fill("")

        def import_log():
            page.get_by_role("button", name="Import a log").click()
            dialog = page.get_by_role("dialog", name="Import a proxy or firewall log")
            dialog.get_by_label("Where it's from").fill("Functional test proxy")
            dialog.locator("input[type=file]").set_input_files({
                "name": "functional-proxy.csv",
                "mimeType": "text/csv",
                "buffer": b"user,host,bytes\nfunctional-estate@example.invalid,api.openai.com,123\n"
                          b"functional-estate@example.invalid,unrelated.example.invalid,321\n",
            })
            with page.expect_response("**/api/estate/import") as result:
                dialog.get_by_role("button", name="Import", exact=True).click()
            assert result.value.ok, f"Import returned {result.value.status}"
            scan = result.value.json()
            assert scan["apps_found"] == 1
            assert scan["steps"][0]["count"] == 1
            return scan

        import_log()
        second = import_log()
        assert second["new_apps"] == 0
        app = json_get("/api/estate/apps/openai-api")
        person = next(row for row in app["people_detail"] if row["user"] == "functional-estate@example.invalid")
        assert (person["events"], person["bytes"]) == (1, 123)

        page.route("**/api/estate/scan", lambda route: route.fulfill(
            status=503, json={"detail": "The Entra source is temporarily unavailable."},
        ), times=1)
        begin_scan().click()
        expect(page.get_by_role("alert")).to_contain_text("The Entra source is temporarily unavailable.")
        expect(page.get_by_role("dialog").get_by_role("button", name="Scan", exact=True)).to_be_enabled()
        page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
        expect(page.get_by_role("heading", name="Apps", exact=True)).to_be_visible()
        browser.close()
