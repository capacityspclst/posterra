"""Verify Users role and workspace changes through fresh Keycloak sessions."""

import json
import os
import secrets
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_users_changes_role_and_workspace_access():
    username = f"functional-user-{uuid4().hex[:8]}"
    workspace = f"{username}-team"
    workspace_path = f"/api/workspaces/{workspace}"
    admin_name = os.environ.get("POSTERRA_TEST_USER", "loom-admin")
    password = f"Ft!3{secrets.token_urlsafe(24)}"
    template = (
        Path(__file__).resolve().parents[2] / "deploy/helm/loom/flows/email-triage.json"
    )
    graph = json.loads(template.read_text(encoding="utf-8"))
    graph.update(
        name=username,
        endpoint_name=username,
        description="Disposable workspace access check",
    )

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )

        def sign_in(path, user, secret):
            page = browser.new_context(
                base_url=os.environ["POSTERRA_TEST_URL"]
            ).new_page()
            page.goto(path)
            page.locator("#username").fill(user)
            page.locator("#password").fill(secret)
            page.locator("#kc-login").click()
            return page

        admin = sign_in("/users", admin_name, os.environ["POSTERRA_TEST_PASSWORD"])
        expect(admin.get_by_role("heading", name="Users", exact=True)).to_be_visible()
        nav = admin.get_by_role("navigation").get_by_role(
            "button", name="Users", exact=True
        )
        expect(nav).to_have_attribute("aria-current", "page")
        api = admin.request
        own = next(
            u
            for u in checked(api.get("/api/users"))["users"]
            if u["username"] == admin_name
        )
        expect(
            admin.get_by_role("row")
            .filter(has_text=admin_name)
            .get_by_role("button", name="Turn off")
        ).to_have_count(0)
        checked(api.patch(f"/api/users/{own['id']}", data={"enabled": False}), 400)

        admin.get_by_role("textbox", name="New workspace name").fill(workspace)
        with admin.expect_response("**/api/workspaces") as group_response:
            admin.get_by_role("button", name="Add", exact=True).click()
        assert checked(group_response.value)["name"] == workspace
        cleanup.callback(lambda: checked(api.delete(workspace_path)))
        expect(admin.get_by_text(workspace, exact=True)).to_be_visible()

        admin.get_by_role("button", name="Add a user", exact=True).click()
        dialog = admin.get_by_role("dialog")
        dialog.get_by_role("textbox", name="Username", exact=True).fill(username)
        dialog.get_by_role("textbox", name="Email", exact=True).fill(
            f"{username}@example.invalid"
        )
        dialog.get_by_role("textbox", name="First name", exact=True).fill("Functional")
        dialog.get_by_role("textbox", name="Last name", exact=True).fill("User")
        with admin.expect_response(
            lambda r: r.url.endswith("/api/users") and r.request.method == "POST"
        ) as created:
            dialog.get_by_role("button", name="Add user", exact=True).click()
        user = checked(created.value)
        path = f"/api/users/{user['id']}"
        cleanup.callback(lambda: checked(api.delete(path)))
        expect(
            dialog.get_by_text(f"Temporary password for {username}", exact=True)
        ).to_be_visible()
        dialog.get_by_role("button", name="Done", exact=True).click()
        expect(admin.locator("div.secret")).to_have_count(0)

        first = sign_in("/my-ai", username, user["temporary_password"])
        first.locator("#password-new").fill(password)
        first.locator("#password-confirm").fill(password)
        first.locator("#password-confirm").press("Enter")
        expect(first.get_by_role("heading", name="My AI", exact=True)).to_be_visible()
        checked(first.request.get("/api/users"), 403)
        checked(first.request.get("/api/agents/reviews"), 403)

        studio = checked(first.request.get("/api/me"))["studio_url"].rstrip("/")
        editor = first.context.new_page()
        editor.goto(studio)
        flow = checked(editor.request.post(f"{studio}/api/v1/flows/", data=graph), 201)
        flow_path = f"{studio}/api/v1/flows/{flow['id']}"
        cleanup.callback(lambda: checked(editor.request.delete(flow_path)))
        agent_path = f"/api/agents/{flow['id']}"
        publish_path = f"{agent_path}/publish"
        publish_data = {"workspace": workspace, "create_api_key": False}
        denied = checked(first.request.post(publish_path, data=publish_data), 403)
        assert workspace in denied["detail"]

        row = admin.get_by_role("row").filter(
            has=admin.get_by_text(username, exact=True)
        )

        def edit_membership(grant):
            row.get_by_role("button", name="Edit", exact=True).click()
            for label in ("Reviewer", workspace):
                dialog.get_by_role("checkbox", name=label, exact=True).set_checked(
                    grant
                )
            with admin.expect_response(
                lambda r: r.url.endswith(path) and r.request.method == "PATCH"
            ) as saved:
                dialog.get_by_role("button", name="Save", exact=True).click()
            checked(saved.value)
            expect(dialog).to_have_count(0)
            for label in ("Reviewer", workspace):
                expect(row.get_by_text(label, exact=True)).to_have_count(int(grant))

        edit_membership(True)
        checked(api.delete(workspace_path), 409)
        reviewer = sign_in("/approvals", username, password)
        expect(
            reviewer.get_by_role("heading", name="Approvals", exact=True)
        ).to_be_visible()
        checked(reviewer.request.get("/api/agents/reviews"))
        checked(reviewer.request.get("/api/users"), 403)
        published = checked(reviewer.request.post(publish_path, data=publish_data))
        cleanup.callback(lambda: checked(reviewer.request.post(f"{agent_path}/retire")))
        assert published["workspace"] == workspace and published["status"] in {
            "pending",
            "published",
        }

        edit_membership(False)
        after = sign_in("/my-ai", username, password)
        expect(after.get_by_role("heading", name="My AI", exact=True)).to_be_visible()
        checked(after.request.get("/api/agents/reviews"), 403)
        checked(after.request.post(publish_path, data=publish_data), 403)
