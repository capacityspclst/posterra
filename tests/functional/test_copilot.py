"""Exercise Ask Posterra with the deployed model and separate admin and builder sessions."""

import os
import re
from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect, sync_playwright


def sign_in(browser, username, password):
    page = browser.new_page(base_url=os.environ["POSTERRA_TEST_URL"])
    page.goto("/copilot")
    page.locator("#username").fill(username)
    page.locator("#password").fill(password)
    page.locator("#kc-login").click()
    return page


def test_ask_posterra():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("POSTERRA_TEST_CHROME"))
        page = sign_in(browser, os.environ.get("POSTERRA_TEST_USER", "loom-admin"), os.environ["POSTERRA_TEST_PASSWORD"])
        expect(page.get_by_role("heading", name="Ask Posterra", exact=True)).to_be_visible()
        navigation = page.get_by_role("navigation")
        expect(navigation.get_by_role("button", name="Ask Posterra", exact=True)).to_have_attribute(
            "aria-current", "page"
        )
        expect(page.get_by_role("combobox", name="Model")).to_have_value(os.environ["POSTERRA_TEST_LOCAL_ALIAS"])

        question = page.get_by_role("textbox", name="Question")
        submit = page.get_by_role("button", name="Ask", exact=True)
        expect(submit).to_be_disabled()
        question.fill("Use the recent_alerts tool with days=7. How many alert records has Posterra recorded in the last 7 days?")
        endpoint = "**/api/copilot/ask"
        with page.expect_response(endpoint, timeout=180_000) as result:
            submit.click()
        assert result.value.ok, f"Ask returned {result.value.status}"
        answer = result.value.json()
        assert answer["answer"].strip()
        step = next((step for step in answer["steps"] if step["tool"] == "recent_alerts"), None)
        assert step is not None, "The model did not look up live alerts"
        assert step["args"].get("days", 7) == 7

        alerts = page.request.get("/api/observability/alerts?limit=500")
        assert alerts.ok
        cutoff = datetime.now(UTC) - timedelta(days=7)
        timestamps = (datetime.fromisoformat(alert["at"]) for alert in alerts.json())
        count = min(30, sum((at if at.tzinfo else at.replace(tzinfo=UTC)) >= cutoff for at in timestamps))
        summary = f"{count} row{'s' if count != 1 else ''}"
        assert step["summary"] == summary
        expect(page.locator(".bubble-answer").first).to_contain_text(answer["answer"])
        evidence = page.get_by_role("button", name=re.compile(r"Show what I looked at"))
        evidence.click()
        expect(page.get_by_role("listitem").filter(has_text=re.compile(r"^Alerts")).filter(has_text=summary)).to_be_visible()
        page.get_by_role("button", name=re.compile(r"Hide what I looked at")).click()
        expect(evidence).to_have_attribute("aria-expanded", "false")

        page.route(endpoint, lambda route: route.fulfill(status=502, json={"detail": "The gateway did not answer."}), times=1)
        question.fill("Check whether the model is available.")
        submit.click()
        expect(page.get_by_role("alert")).to_contain_text("The gateway did not answer.")
        expect(question).to_be_enabled()
        expect(page.locator(".bubble-answer")).to_have_count(1)

        question.fill(
            "Draft a ServiceNow incident for a synthetic test alert. Use the propose_incident tool "
            "with short_description 'Functional test alert', description 'Synthetic alert for validation', and urgency 3."
        )
        with page.expect_response(endpoint, timeout=180_000) as draft_result:
            submit.click()
        assert draft_result.value.ok, f"Incident draft returned {draft_result.value.status}"
        reply = draft_result.value.json()
        assert reply["incident"]["short_description"] == "Functional test alert"
        expect(page.get_by_text("Draft incident", exact=True)).to_be_visible()
        expect(page.get_by_role("alert")).to_have_count(0)

        builder = sign_in(
            browser, os.environ.get("POSTERRA_TEST_BUILDER_USER", "builder"), os.environ["POSTERRA_TEST_BUILDER_PASSWORD"]
        )
        expect(builder.get_by_role("heading", name=re.compile(r"^My AI(?: Beta)?$"))).to_be_visible()
        expect(builder.get_by_role("textbox", name="Question")).to_have_count(0)
        assert builder.request.get("/api/copilot").status == 403
        assert builder.request.post("/api/copilot/ask", data={"question": "Show alerts"}).status == 403
        browser.close()
