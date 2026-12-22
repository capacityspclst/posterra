"""Reconcile the Executive report with deployed data and inspect its printed PDF."""

import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

from console import nav_link
from playwright.sync_api import expect, sync_playwright


def usd(amount):
    if abs(amount) >= 1_000_000:
        return f"${amount / 1_000_000:.1f}".removesuffix(".0") + "M"
    if abs(amount) >= 10_000:
        return f"${amount / 1_000:.1f}".removesuffix(".0") + "K"
    if abs(amount) >= 100:
        return f"${amount:,.0f}"
    return f"${amount:,.2f}".rstrip("0").rstrip(".")


def test_executive_report(tmp_path):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("POSTERRA_TEST_CHROME"))
        page = browser.new_page(base_url=os.environ["POSTERRA_TEST_URL"], locale="en-US", timezone_id="UTC")
        page.goto("/report")
        page.locator("#username").fill(os.environ.get("POSTERRA_TEST_USER", "posterra-admin"))
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()

        def live_data(path):
            response = page.request.get(path)
            assert response.ok, f"{path} returned {response.status}"
            return response.json()

        def kpi(label):
            return page.locator(".report-kpi").filter(has_text=label).locator(".report-kpi-value")

        def reconcile(month):
            heading = datetime.strptime(month, "%Y-%m").strftime("%B %Y")
            expect(page.get_by_role("heading", level=1)).to_have_text(f"AI across the organisation · {heading}")
            ledger = live_data(f"/api/ledger?month={month}")
            expect(kpi("Total AI cost")).to_have_text(usd(ledger["totals"]["total_usd"]))
            decisions = live_data("/api/policies")["decisions"]
            stopped = sum(
                decision["at"].startswith(month)
                and decision["mode"] == "enforce"
                and decision["action"] in {"deny", "redact"}
                for decision in decisions
            )
            expect(kpi("Enforced policy decisions")).to_have_text(f"{stopped:,}")

        now = datetime.now(UTC)
        current = now.strftime("%Y-%m")
        last_full_month = (now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        navigation = page.get_by_role("navigation")
        expect(nav_link(page, "Executive report")).to_have_attribute(
            "aria-current", "page"
        )
        selector = page.get_by_role("combobox", name="Month")
        expect(selector).to_have_value(last_full_month)
        reconcile(last_full_month)

        share = live_data("/api/usage?days=30")["totals"]["share_through_posterra"]
        governed = share["by_cost"] if share["by_cost"] is not None else share["by_tokens"]
        expect(kpi("Governed by Posterra")).to_have_text("–" if governed is None else f"{int(governed * 100 + 0.5)}%")
        savings = live_data("/api/finops/suggestions")["totals"]["monthly_saving_usd"]
        expect(kpi("Savings found")).to_have_text(usd(savings))

        def is_current_ledger(response):
            url = urlparse(response.url)
            return url.path == "/api/ledger" and parse_qs(url.query).get("month") == [current]

        with page.expect_response(is_current_ledger) as selected_ledger:
            selector.select_option(current)
        assert selected_ledger.value.ok
        reconcile(current)

        print_button = page.get_by_role("button", name="Print or save as PDF")
        page.evaluate("window.print = () => { window.reportPrintRequested = true; }")
        print_button.click()
        assert page.evaluate("window.reportPrintRequested") is True

        page.emulate_media(media="print")
        expect(print_button).to_be_hidden()
        expect(selector).to_be_hidden()
        expect(page.get_by_role("navigation")).to_be_hidden()
        expect(page.get_by_role("heading", name="Decisions waiting")).to_be_visible()

        pdf = tmp_path / "executive-report.pdf"
        page.pdf(path=pdf, prefer_css_page_size=True)
        printed = subprocess.check_output(["pdftotext", str(pdf), "-"], text=True)
        info = subprocess.check_output(["pdfinfo", str(pdf)], text=True)
        assert re.search(r"^Page size:.*\(A4\)", info, re.MULTILINE)
        # The headline figures and Decisions waiting are always on the first page;
        # a month with every section filled in continues on the next.
        first = subprocess.check_output(["pdftotext", "-f", "1", "-l", "1", str(pdf), "-"], text=True)
        for text in ("Total AI cost", "Decisions waiting"):
            assert text in first
        for text in ("AI across the organisation", "Total AI cost", "Decisions waiting", "Prepared by Posterra"):
            assert text in printed
        for text in ("Print or save as PDF", "Go to a page or tool"):
            assert text not in printed
        browser.close()
