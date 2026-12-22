"""Run a Savings shadow test using only synthetic calls in a dedicated workspace."""

import os
from contextlib import ExitStack
from statistics import mean
from time import monotonic, sleep
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_savings_shadow_run():
    marker = f"functional-savings-{uuid4().hex[:8]}"
    workspace = "functional-savings"
    source = os.environ["POSTERRA_TEST_LOCAL_ALIAS"]
    candidate = os.environ["POSTERRA_TEST_SAVINGS_CANDIDATE"]
    judge = os.environ.get("POSTERRA_TEST_SAVINGS_JUDGE", source)
    count = int(os.environ.get("POSTERRA_TEST_SAVINGS_SAMPLES", "1"))
    timeout = float(
        os.environ.get("POSTERRA_TEST_SAVINGS_TIMEOUT", max(145, count * 90))
    )

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )
        page = browser.new_page(
            base_url=os.environ["POSTERRA_TEST_URL"], locale="en-US"
        )
        page.goto("/savings")
        page.locator("#username").fill(
            os.environ.get("POSTERRA_TEST_USER", "posterra-admin")
        )
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()
        expect(page.get_by_role("heading", name="Savings", exact=True)).to_be_visible()
        api = page.request
        savings = checked(api.get("/api/savings"))
        aliases = {alias["name"]: alias for alias in savings["aliases"]}
        assert source != candidate
        for alias in {source, candidate, judge}:
            assert aliases[alias]["location"] == "local", (
                f"{alias} must be a local chat route for this test"
            )

        def routes():
            data = checked(api.get("/api/gateway"))["aliases"]
            return {
                route["name"]: route
                for route in data
                if route["name"] in {source, candidate, judge}
            }

        before = routes()
        gateway = checked(api.get("/api/me"))["gateway_url"].rstrip("/")
        key = checked(
            api.post(
                "/api/keys",
                data={
                    "owner_type": "workspace",
                    "owner": workspace,
                    "name": marker,
                    "models": [source],
                    "budget_usd": 1,
                    "expires_in_days": 1,
                },
            )
        )
        cleanup.callback(lambda: checked(api.post(f"/api/keys/{key['id']}/revoke")))
        client = playwright.request.new_context(
            extra_http_headers={"Authorization": f"Bearer {key['key']}"}
        )
        cleanup.callback(client.dispose)

        new_test = checked(
            api.post(
                "/api/savings/tests",
                data={
                    "name": marker,
                    "source_alias": source,
                    "candidate_alias": candidate,
                    "judge_alias": judge,
                    "workspaces": [workspace],
                    "backfill_days": 0,
                    "sample_rate": 1,
                    "max_samples": max(10, count),
                    "quality_bar": 0.9,
                },
            ),
            201,
        )
        test_path = f"/api/savings/tests/{new_test['id']}"
        cleanup.callback(lambda: checked(api.delete(test_path)))
        before_calls = new_test["results"]["monthly_calls"]

        for index in range(count):
            reply = checked(
                client.post(
                    f"{gateway}/v1/chat/completions",
                    data={
                        "model": source,
                        "messages": [
                            {
                                "role": "user",
                                "content": f"Check {index + 1}. Reply with the single word READY.",
                            }
                        ],
                        "max_tokens": 192,
                        "temperature": 0,
                    },
                    timeout=90_000,
                )
            )
            assert reply["choices"][0]["message"]["content"].strip()

        deadline = monotonic() + timeout
        while True:
            detail = checked(api.get(test_path))
            if len(detail["samples"]) >= count:
                break
            assert monotonic() < deadline, (
                "The background worker did not finish the synthetic samples"
            )
            sleep(2)

        assert len(detail["samples"]) == count
        assert {sample["workspace"] for sample in detail["samples"]} == {workspace}
        for sample in detail["samples"]:
            assert not sample["error"], sample["error"]
            assert sample["candidate_answer"].strip()
            assert sample["score"] in (0, 0.5, 1)
            assert sample["reason"].strip()
            assert sample["cost_candidate"] >= 0 and sample["cost_current"] >= 0

        results = detail["results"]
        assert results["scored"] == count and results["errors"] == 0
        assert results["monthly_calls"] == before_calls + count
        assert results["quality"] == round(
            mean(sample["score"] for sample in detail["samples"]), 3
        )
        baseline = mean(sample["cost_current"] for sample in detail["samples"])
        trial = mean(sample["cost_candidate"] for sample in detail["samples"])
        assert results["projected_monthly_saving"] == round(
            max(0, baseline - trial) * results["monthly_calls"], 2
        )

        if count < 20:
            assert results["recommendation"] == "collecting"
        elif results["quality"] < detail["quality_bar"]:
            assert results["recommendation"] == "keep"
        else:
            assert results["recommendation"] == (
                "switch" if baseline > trial else "no_saving"
            )

        page.reload()
        page.get_by_role("row").filter(has_text=marker).get_by_role(
            "button", name="View results", exact=True
        ).click()
        expect(page.get_by_role("heading", name=marker, exact=True)).to_be_visible()
        expect(
            page.get_by_role("heading", name="Judged calls", exact=True)
        ).to_be_visible()
        record = detail["samples"][0]
        page.get_by_role("row").filter(has_text=record["record_id"]).click()
        expect(page.get_by_text("Candidate's answer", exact=False)).to_be_visible()
        if results["recommendation"] != "switch":
            expect(
                page.get_by_role("button", name=f"Switch {source} to {candidate}")
            ).to_be_disabled()
        assert not detail["applied_at"] and routes() == before
