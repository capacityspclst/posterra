"""Verify real Activity entries, UI filters, and restricted audit details."""

import os
from contextlib import ExitStack
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_activity_filters_actor_outcomes_and_redaction():
    marker = f"functional-activity-{uuid4().hex[:10]}"
    admin_name = os.environ.get("POSTERRA_TEST_USER", "loom-admin")
    builder_name = os.environ.get("POSTERRA_TEST_BUILDER_USER", "builder")

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )

        def sign_in(path, username, password):
            page = browser.new_context(
                base_url=os.environ["POSTERRA_TEST_URL"]
            ).new_page()
            page.goto(path)
            page.locator("#username").fill(username)
            page.locator("#password").fill(password)
            page.locator("#kc-login").click()
            expect(page.get_by_role("navigation")).to_be_visible()
            return page

        admin = sign_in("/activity", admin_name, os.environ["POSTERRA_TEST_PASSWORD"])
        nav = admin.get_by_role("navigation").get_by_role(
            "button", name="Activity", exact=True
        )
        expect(nav).to_have_attribute("aria-current", "page")
        builder = sign_in(
            "/my-ai", builder_name, os.environ["POSTERRA_TEST_BUILDER_PASSWORD"]
        )
        assert builder.request.get("/api/audit").status == 403
        api = admin.request

        response = api.post(
            "/api/users",
            data={
                "username": marker,
                "email": f"{marker}@example.invalid",
            },
        )
        user = checked(response)
        cleanup.callback(lambda: checked(api.delete(f"/api/users/{user['id']}")))
        trace_id = response.headers["x-loom-trace-id"]
        denied_target = f"/api/discovery/records/{uuid4()}"
        rejected = builder.request.get(denied_target)
        assert rejected.status == 403
        denied_trace = rejected.headers["x-loom-trace-id"]

        items = checked(api.get("/api/audit?action=users.create"))
        event = next(e for e in items if e["target"] == marker)
        assert event["actor"] == admin_name and event["outcome"] == "ok"
        assert event["trace_id"] == trace_id
        assert user["temporary_password"] not in str(event)
        protected = checked(api.get("/api/audit?action=discovery.denied"))
        denial = next(e for e in protected if e["trace_id"] == denied_trace)
        assert denial["actor"] == builder_name and denial["outcome"] == "failed"
        assert denial["target"] == "" and denial["detail"] == {}

        table = admin.get_by_role("table")
        created_row = table.get_by_role("row").filter(
            has_text=f"{admin_name} added the user {marker}"
        )
        denied_row = (
            table.get_by_role("row")
            .filter(has_text=f"{builder_name} was refused legal discovery access")
            .first
        )
        admin.get_by_role("button", name="Refresh", exact=True).click()
        expect(created_row.get_by_text("Done", exact=True)).to_be_visible()
        expect(denied_row.get_by_text("Failed", exact=True)).to_be_visible()

        def filter_area(label, area):
            with admin.expect_response(
                f"**/api/audit?limit=200&action={area}"
            ) as response:
                admin.locator(".tabs").get_by_role(
                    "button", name=label, exact=True
                ).click()
            assert response.value.ok

        filter_area("Users", "users")
        expect(created_row).to_be_visible()
        expect(denied_row).to_have_count(0)
        created_row.get_by_role("button", name="Details", exact=True).click()
        expect(
            table.get_by_text(f"{marker}@example.invalid", exact=False)
        ).to_be_visible()
        expect(table.get_by_text(trace_id, exact=True)).to_be_visible()
        assert user["temporary_password"] not in table.inner_text()
        created_row.get_by_role("button", name="Hide details", exact=True).click()
        expect(
            table.get_by_text(f"{marker}@example.invalid", exact=False)
        ).to_have_count(0)

        filter_area("Legal discovery", "discovery")
        expect(denied_row.get_by_text("Failed", exact=True)).to_be_visible()
        expect(created_row).to_have_count(0)
        expect(denied_row.get_by_role("button", name="Details")).to_have_count(0)
        assert denied_target not in table.inner_text()
