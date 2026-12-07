"""Reconcile a disposable month-end ledger fixture and download both finance exports."""

import csv
import os
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_ai_ledger_month_end():
    code = f"ft-ledger-{uuid4().hex[:8]}"
    vendor = f"{code}-vendor"
    plan_name = f"{code} seats"
    invoice_number = f"{code}-invoice"
    next_month = datetime.now(UTC).date().replace(day=1)
    last_day = next_month - timedelta(days=1)
    first_day = last_day.replace(day=1)
    month = first_day.strftime("%Y-%m")

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )
        page = browser.new_page(
            base_url=os.environ["POSTERRA_TEST_URL"], locale="en-US", timezone_id="UTC"
        )
        page.goto("/ledger")
        page.locator("#username").fill(
            os.environ.get("POSTERRA_TEST_USER", "loom-admin")
        )
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()
        expect(
            page.get_by_role("heading", name="AI ledger", exact=True)
        ).to_be_visible()
        expect(
            page.get_by_role("navigation").get_by_role(
                "button", name="AI ledger Beta", exact=True
            )
        ).to_be_visible()
        api = page.request
        ledger = "/api/ledger"

        def create(path, payload):
            item = checked(api.post(path, data=payload), 201)
            cleanup.callback(lambda: checked(api.delete(f"{path}/{item['id']}")))
            return item["id"]

        centre = create(f"{ledger}/cost-centres", {"name": code, "code": code})
        sources = "/api/usage/sources"
        source = create(sources, {"kind": "csv", "name": code, "provider": vendor})
        checked(
            api.post(
                f"{sources}/{source}/import",
                data={
                    "content": f"date,model,application,input_tokens,cost_usd\n{first_day},synthetic-model,{code},1500,60\n"
                },
            )
        )
        create(
            f"{ledger}/rules",
            {"match": "outside_source", "pattern": code, "cost_centre_id": centre},
        )

        def snapshot(selected=month):
            return checked(api.get(f"{ledger}?month={selected}"))

        def allocation(report):
            return next(row for row in report["by_cost_centre"] if row["id"] == centre)

        period = page.get_by_role("combobox", name="Month")
        period.select_option(month)
        seat_section = page.locator("section.card").filter(
            has=page.get_by_role("heading", name="Seat subscriptions")
        )
        seat_section.get_by_role("button", name="Add subscription", exact=True).click()
        plan = page.get_by_role("dialog", name="Add a seat subscription")
        plan.get_by_label("Name", exact=True).fill(plan_name)
        plan.get_by_label("Vendor", exact=True).fill(vendor)
        plan.get_by_label("Seats", exact=True).fill("4")
        plan.get_by_label("People using it").fill("3")
        plan.get_by_label("Price a seat, a month (USD)").fill("25")
        plan.get_by_label("Charge to").select_option(centre)
        plan.get_by_label("Starts").fill(first_day.isoformat())
        plan.get_by_label("Ends").fill(last_day.isoformat())
        with page.expect_response("**/api/ledger/seat-plans") as created:
            plan.get_by_role("button", name="Save", exact=True).click()
        plan_id = checked(created.value, 201)["id"]
        cleanup.callback(lambda: checked(api.delete(f"{ledger}/seat-plans/{plan_id}")))

        row = seat_section.get_by_role("row").filter(has_text=plan_name)
        expect(row.get_by_role("cell", name="$100.00", exact=True)).to_be_visible()
        assert (allocation(snapshot())["outside"], allocation(snapshot())["seats"]) == (
            60,
            100,
        )

        page.get_by_role("button", name="Add invoice").click()
        invoice = page.get_by_role("dialog", name="Add an invoice")
        invoice.get_by_label("Vendor").fill(vendor)
        invoice.get_by_label("Month").fill(month)
        invoice.get_by_label("Amount (USD)").fill("165")
        invoice.get_by_label("Invoice number").fill(invoice_number)
        with page.expect_response("**/api/ledger/invoices") as saved:
            invoice.get_by_role("button", name="Add", exact=True).click()
        invoice_id = checked(saved.value, 201)["id"]
        cleanup.callback(lambda: checked(api.delete(f"{ledger}/invoices/{invoice_id}")))

        invoice_row = page.get_by_role("row").filter(has_text=invoice_number)
        expect(invoice_row).to_contain_text("+$5.00")
        details = snapshot()
        entry = next(
            item for item in details["reconciliation"] if item["vendor"] == vendor
        )
        assert (
            entry["invoiced_usd"],
            entry["measured_usd"],
            entry["difference_usd"],
        ) == (165, 160, 5)
        seat = next(item for item in details["seats"] if item["id"] == plan_id)
        assert (seat["idle_seats"], seat["idle_cost_usd"]) == (1, 25)

        row.get_by_role("button", name="Edit", exact=True).click()
        edit = page.get_by_role("dialog", name=plan_name)
        edit.get_by_label("Price a seat, a month (USD)").fill("26.25")
        with page.expect_response(f"**/api/ledger/seat-plans/{plan_id}") as corrected:
            edit.get_by_role("button", name="Save", exact=True).click()
        checked(corrected.value)
        expect(invoice_row).to_contain_text("+$0.00")
        assert allocation(snapshot())["total_usd"] == 165
        assert allocation(snapshot(next_month.strftime("%Y-%m")))["total_usd"] == 0

        def download(label, format_name):
            with page.expect_download() as pending:
                page.get_by_role("link", name=label).click()
            file = pending.value
            assert file.suggested_filename == f"loom-ai-{format_name}-{month}.csv"
            with file.path().open(encoding="utf-8", newline="") as handle:
                return list(csv.DictReader(handle))

        focus = [
            line
            for line in download("Export FOCUS CSV", "focus")
            if line["x_CostCentreCode"] == code
        ]
        assert len(focus) == 2
        assert {line["BillingPeriodStart"] for line in focus} == {
            f"{first_day}T00:00:00Z"
        }
        assert {line["BillingPeriodEnd"] for line in focus} == {
            f"{next_month}T00:00:00Z"
        }
        assert {
            line["x_LedgerCategory"]: float(line["EffectiveCost"]) for line in focus
        } == {
            "outside": 60,
            "seats": 105,
        }
        chargeback = next(
            line
            for line in download("Export chargeback CSV", "chargeback")
            if line["code"] == code
        )
        assert (
            chargeback["outside_loom_usd"],
            chargeback["seats_usd"],
            chargeback["total_usd"],
        ) == (
            "60.00",
            "105.00",
            "165.00",
        )
