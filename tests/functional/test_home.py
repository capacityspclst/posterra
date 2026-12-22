"""Run with pytest and Playwright against a deployed Posterra console."""

import os
import re
from datetime import UTC, datetime

from console import nav_link
from playwright.sync_api import expect, sync_playwright


def test_home_and_setup_checklist():
    base_url = os.environ["POSTERRA_TEST_URL"].rstrip("/")
    username = os.environ.get("POSTERRA_TEST_USER", "posterra-admin")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME"),
        )
        page = browser.new_page(base_url=base_url)
        page.goto("/home")
        page.locator("#username").fill(username)
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        expect(nav_link(page, "Overview")).to_have_attribute("aria-current", "page")

        def live_data(path):
            response = page.request.get(path)
            assert response.ok, f"{path} returned {response.status}"
            return response.json()

        assert live_data("/api/me")["is_admin"]
        period = page.get_by_role("combobox", name="Period")
        with page.expect_response(lambda response: "/api/usage?days=90" in response.url) as usage:
            period.select_option("90")
        assert usage.value.ok
        expect(page.get_by_text("AI spend, last 90 days", exact=True)).to_be_visible()
        expect(page.get_by_text("Calls through Posterra", exact=True)).to_be_visible()

        month = datetime.now(UTC).strftime("%Y-%m")
        steps = {
            "Get your first agent running": any(
                agent["kind"] == "studio" and agent["state"] == "active" for agent in live_data("/api/inventory")["agents"]
            ),
            "Connect an additional model provider": bool(live_data("/api/providers")["accounts"]),
            "Let people sign in with Microsoft": bool(live_data("/api/identity/entra").get("enabled")),
            "Add your team": any(
                user["username"] not in {"posterra-admin", "builder"} for user in live_data("/api/users")["users"]
            ),
            "Turn on a policy": any(
                policy["mode"] in {"enforce", "monitor"} for policy in live_data("/api/policies")["policies"]
            ),
            "Add your cost centres": bool(live_data(f"/api/ledger?month={month}")["cost_centres"]),
            "Send alerts where people look": any(
                destination["enabled"] for destination in live_data("/api/observability")["destinations"]
            ),
        }

        def open_checklist():
            page.get_by_role("button", name="Account menu").click()
            page.get_by_role("menuitem", name="Setup checklist").click()

        open_checklist()
        checklist = page.get_by_role("region", name="Set up Posterra")
        progress = checklist.get_by_role("progressbar")
        completed = sum(steps.values())
        expect(progress).to_have_attribute("aria-valuenow", str(completed))
        def step(label):
            # The first-agent step links to Studio when it can; the others are buttons.
            return checklist.get_by_role("button", name=label, exact=True).or_(
                checklist.get_by_role("link", name=label, exact=True)
            )

        for title, done in steps.items():
            expect(step(f"{title} (done)" if done else title)).to_be_visible()

        for title, done in steps.items():
            if done:
                continue
            checklist.get_by_role("button", name="Skip", exact=True).click()
            expect(checklist.get_by_role("button", name=f"Undo skipping {title}")).to_be_visible()
        if completed < len(steps):
            expect(checklist.get_by_text(re.compile(r"^All set\."))).to_be_visible()
            page.reload()
            open_checklist()
            expect(progress).to_have_attribute("aria-valuenow", str(len(steps)))
            title = next(title for title, done in steps.items() if not done)
            checklist.get_by_role("button", name=f"Undo skipping {title}").click()
            expect(progress).to_have_attribute("aria-valuenow", str(len(steps) - 1))

        checklist.get_by_role("button", name="Turn on a policy", exact=not steps["Turn on a policy"]).click()
        expect(page).to_have_url(re.compile(r"/policies$"))
        open_checklist()
        expect(page).to_have_url(re.compile(r"/home$"))
        checklist.get_by_role("button", name="Hide", exact=True).click()
        page.reload()
        expect(checklist).to_be_hidden()
        open_checklist()
        expect(checklist).to_be_visible()
        # Force an empty series even on deployments which already have usage.
        def empty_daily_usage(route):
            live = route.fetch()
            assert live.ok
            route.fulfill(response=live, json={**live.json(), "daily": []})

        page.route(re.compile(r"/api/usage\?days=7$"), empty_daily_usage)
        period.select_option("7")
        expect(page.get_by_text("No spend recorded in the last 7 days.")).to_be_visible()
        browser.close()
