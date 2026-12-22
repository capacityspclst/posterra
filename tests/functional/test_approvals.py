"""Verify first-publish and coding-key approvals with distinct identities."""

import json
import os
import secrets
from contextlib import ExitStack
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from console import nav_link
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_approval_workflows():
    marker = f"functional-approvals-{uuid4().hex[:8]}"
    console = os.environ["POSTERRA_TEST_URL"].rstrip("/")
    alias = os.environ["POSTERRA_TEST_LOCAL_ALIAS"]
    key_requests = "/api/key-requests"
    coding = "/api/my-ai/coding-tools"
    flow_template = (
        Path(__file__).resolve().parents[2] / "deploy/helm/posterra/flows/email-triage.json"
    )

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )

        def sign_in(path, username, password):
            page = browser.new_context(base_url=console).new_page()
            page.goto(path)
            page.locator("#username").fill(username)
            page.locator("#password").fill(password)
            page.locator("#kc-login").click()
            return page

        administrator = sign_in(
            "/approvals",
            os.environ.get("POSTERRA_TEST_USER", "posterra-admin"),
            os.environ["POSTERRA_TEST_PASSWORD"],
        )
        expect(
            administrator.get_by_role("heading", name="Approvals", exact=True)
        ).to_be_visible()
        navigation = administrator.get_by_role("navigation")
        expect(nav_link(administrator, "Approvals")).to_have_attribute("aria-current", "page")
        admin = administrator.request
        state = checked(admin.get("/api/agents/reviews"))
        assert state["can_change"]
        itsm = checked(admin.get(key_requests))["itsm"]
        if itsm["kind"]:
            connection = checked(
                admin.get(f"/api/connections/{itsm['connection_id']}")
            )["settings"]
            mock_url = os.environ.get("POSTERRA_TEST_MOCK_SERVICENOW_URL")
            assert mock_url and connection["instance_url"] == mock_url
            assert (
                not connection.get("token_url")
                or connection["token_url"] == f"{mock_url}/oauth_token.do"
            )

        def create_actor(suffix, roles):
            username = f"{marker}-{suffix}"
            data = checked(
                admin.post(
                    "/api/users",
                    data={
                        "username": username,
                        "email": f"{username}@example.invalid",
                        "first_name": "Functional",
                        "last_name": suffix,
                        "roles": roles,
                    },
                )
            )
            user_path = f"/api/users/{data['id']}"
            cleanup.callback(lambda: checked(admin.delete(user_path)))
            page = sign_in("/approvals", username, data["temporary_password"])
            try:
                page.locator("#password-new").wait_for(timeout=10_000)
            except PlaywrightTimeoutError:
                page.context.close()
                reset = checked(admin.post(f"{user_path}/reset-password"))
                page = sign_in("/approvals", username, reset["temporary_password"])
            password = f"Ft!3{secrets.token_urlsafe(24)}"
            page.locator("#password-new").fill(password)
            page.locator("#password-confirm").fill(password)
            page.locator("#password-confirm").press("Enter")
            expect(
                page.get_by_role("heading", name="Approvals", exact=True)
            ).to_be_visible()
            return username, page

        owner_name, owner = create_actor("builder", ["posterra-builders", "posterra-reviewers"])
        reviewer_name, reviewer = create_actor("reviewer", ["posterra-reviewers"])
        change_gate = "/api/agents/approval"
        checked(reviewer.request.put(change_gate, data={"required": True}), 403)
        expect(
            reviewer.get_by_text("Only platform admins can change this.", exact=True)
        ).to_be_visible()

        studio = checked(admin.get("/api/me"))["studio_url"].rstrip("/")
        studio_tab = owner.context.new_page()
        studio_tab.goto(studio)
        studio_api = studio_tab.request
        graph = json.loads(flow_template.read_text(encoding="utf-8"))
        graph.update(
            name=marker, endpoint_name=marker, description="Synthetic reviewer summary"
        )
        flow = checked(studio_api.post(f"{studio}/api/v1/flows/", data=graph), 201)
        flow_id = flow["id"]
        cleanup.callback(
            lambda: checked(studio_api.delete(f"{studio}/api/v1/flows/{flow_id}"))
        )
        agent = f"/api/agents/{flow_id}"

        def publish():
            return checked(
                owner.request.post(f"{agent}/publish", data={"create_api_key": True})
            )

        with ExitStack() as gate:
            if not state["required"]:
                checked(admin.put(change_gate, data={"required": True}))
                gate.callback(
                    lambda: checked(admin.put(change_gate, data={"required": False}))
                )

            pending = publish()
            cleanup.callback(lambda: checked(owner.request.post(f"{agent}/retire")))
            assert (
                pending["status"] == "pending"
                and not pending["api_key"]
                and not pending["key_alias"]
            )
            checked(owner.request.post(f"{agent}/approve", data={}), 403)
            owner.reload()
            own_review = owner.get_by_role("region", name=f"Review {marker}")
            expect(
                own_review.get_by_text(
                    "This is your own agent, so another reviewer has to decide."
                )
            ).to_be_visible()
            expect(
                own_review.get_by_role("button", name="Approve", exact=True)
            ).to_have_count(0)

            reviewer.reload()
            review = reviewer.get_by_role("region", name=f"Review {marker}")
            expect(
                review.get_by_text("Synthetic reviewer summary", exact=True)
            ).to_be_visible()
            expect(review.get_by_text(owner_name, exact=False)).to_be_visible()
            expect(
                review.get_by_text("Publishing gives it", exact=True)
            ).to_be_visible()
            no = review.get_by_role("button", name="Don't approve")
            no.click()
            expect(review.get_by_role("alert")).to_contain_text("Say what to change")
            checked(reviewer.request.post(f"{agent}/reject", data={"note": ""}), 400)
            note = review.get_by_role(
                "textbox", name=f"Note for the builder of {marker}"
            )
            note.fill("Add a clearer description.")
            with reviewer.expect_response(f"**{agent}/reject") as rejected:
                no.click()
            assert checked(rejected.value)["reviewed_by"] == reviewer_name
            after = checked(owner.request.get(agent))
            assert (
                after["status"] == "rejected"
                and after["review_note"] == "Add a clearer description."
            )

            checked(
                studio_api.patch(
                    f"{studio}/api/v1/flows/{flow_id}",
                    data={"description": "Updated synthetic review"},
                )
            )
            assert publish()["status"] == "pending"
            reviewer.reload()
            expect(
                review.get_by_text("Updated synthetic review", exact=True)
            ).to_be_visible()
            note.fill("Approved for the synthetic test.")
            with reviewer.expect_response(f"**{agent}/approve") as approved:
                review.get_by_role("button", name="Approve", exact=True).click()
            decision = checked(approved.value)
            assert (
                decision["status"] == "approved"
                and decision["reviewed_by"] == reviewer_name
            )
            assert not decision["key_alias"]
            checked(
                studio_api.patch(
                    f"{studio}/api/v1/flows/{flow_id}",
                    data={"description": "Edited after the review"},
                )
            )
            updated = publish()
            assert updated["status"] == "pending" and not updated["api_key"]
            checked(
                reviewer.request.post(
                    f"{agent}/approve", data={"revision": decision["revision"]}
                ),
                409,
            )
            reviewer.reload()
            expect(
                review.get_by_text("Edited after the review", exact=True)
            ).to_be_visible()
            with reviewer.expect_response(f"**{agent}/approve") as reviewed_again:
                review.get_by_role("button", name="Approve", exact=True).click()
            assert checked(reviewed_again.value)["status"] == "approved"
            live = publish()
            assert live["status"] == "published" and live["api_key"]
            studio_keys = checked(studio_api.get(f"{studio}/api/v1/api_key/"))[
                "api_keys"
            ]
            endpoint_name = f"{live['key_alias']} endpoint"
            endpoint_id = next(
                key["id"] for key in studio_keys if key["name"] == endpoint_name
            )
            cleanup.callback(
                lambda: checked(
                    studio_api.delete(f"{studio}/api/v1/api_key/{endpoint_id}")
                )
            )

        assert (
            checked(admin.get("/api/agents/reviews"))["required"] == state["required"]
        )

        def request_key(purpose):
            path = f"{coding}/requests"
            item = checked(
                owner.request.post(
                    path,
                    data={
                        "tool": "Cline",
                        "models": [alias],
                        "purpose": purpose,
                        "budget_usd": 1,
                    },
                ),
                201,
            )
            request_id = item["id"]

            def withdraw_if_pending():
                own = checked(owner.request.get(coding))["request"]
                if own and own["id"] == request_id and own["status"] == "pending":
                    checked(owner.request.delete(f"{path}/{request_id}"))

            cleanup.callback(withdraw_if_pending)
            return request_id

        rejected_id = request_key("Synthetic key request to exercise rejection.")
        rejected_path = f"{key_requests}/{rejected_id}"
        approval = {"models": [alias], "budget_usd": 1, "expires_in_days": 1}
        checked(owner.request.post(f"{rejected_path}/approve", data=approval), 403)
        checked(reviewer.request.post(f"{rejected_path}/approve", data=approval), 403)
        checked(
            admin.post(f"{rejected_path}/reject", data={"note": "Synthetic rejection"})
        )
        rejected_key = checked(owner.request.get(coding))["request"]
        assert (
            rejected_key["status"] == "rejected"
            and rejected_key["note"] == "Synthetic rejection"
        )
        checked(
            owner.request.post(f"{coding}/requests/{rejected_id}/collect", data={}), 409
        )

        accepted_id = request_key("Synthetic key request to exercise approval.")
        accepted_path = f"{key_requests}/{accepted_id}/approve"
        deadline = monotonic() + 75
        while True:
            response = admin.post(accepted_path, data=approval)
            if response.status != 409 or monotonic() >= deadline:
                break
            assert "still waiting for its approval" in response.json()["detail"]
            sleep(3)
        issued = checked(response)
        cleanup.callback(
            lambda: checked(admin.post(f"/api/keys/{issued['key_id']}/revoke"))
        )
        assert issued["status"] == "approved" and issued["decided_by"] != owner_name
        collected = checked(
            owner.request.post(f"{coding}/requests/{accepted_id}/collect", data={})
        )
        assert collected["key"]
        checked(
            owner.request.post(f"{coding}/requests/{accepted_id}/collect", data={}), 410
        )
