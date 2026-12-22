"""Validate My workspace (was My AI) with a disposable builder, agents, and client key."""

import os
import re
import secrets
import time
from contextlib import ExitStack

from playwright.sync_api import expect, sync_playwright


def check(response, status):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response


def check_connection(page, admin, builder, client, marker, mock_url, cleanup):
    name = f"{marker}-status"
    created = check(admin.post("/api/connections", data={
        "name": name,
        "type": "mcp",
        "settings": {"url": f"{mock_url.rstrip('/')}/mcp", "auth": "bearer", "token": "demo-mcp-token"},
    }), 201).json()
    path = f"/api/connections/{created['id']}"
    cleanup.callback(lambda: check(admin.delete(path), 200))
    assert created["secrets"]["token"] == "set"
    assert "demo-mcp-token" not in str(created)
    check(builder.request.get(path), 403)

    def open_connection():
        page.goto("/connections")
        page.get_by_role("button", name=re.compile(re.escape(name))).click()

    open_connection()
    with page.expect_response(f"**{path}/test") as tested:
        page.get_by_role("button", name="Test connection", exact=True).click()
    test = check(tested.value, 200).json()
    assert test["ok"]
    assert test["connection"]["enabled_actions"] == ["get_service_status"]

    def rpc(method, params=None):
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        return check(client.post(created["mcp_url"], data=message), 200).json()

    def read_status():
        return rpc("tools/call", {"name": "get_service_status", "arguments": {"service": "vpn"}})

    tools = rpc("tools/list")["result"]["tools"]
    assert [tool["name"] for tool in tools] == ["get_service_status"]
    assert tools[0]["annotations"]["readOnlyHint"]
    assert read_status()["result"]["structuredContent"] == {"vpn": "degraded"}
    denied = rpc("tools/call", {
        "name": "post_status_update", "arguments": {"service": "vpn", "status": "operational"},
    })
    assert denied["error"]["code"] == -32602

    calls_path = f"/api/connector-calls?connection={created['id']}"
    calls = check(admin.get(calls_path), 200).json()
    assert len(calls) == 1
    call = calls[0]
    assert (call["action"], call["caller"], call["via"], call["outcome"], call["write"]) == (
        "get_service_status", marker, "mcp", "ok", False,
    )
    open_connection()
    row = page.get_by_role("row").filter(has_text=marker)
    expect(row.get_by_text("get_service_status", exact=True)).to_be_visible()

    check(admin.patch(path, data={"workspaces": [f"{marker}-isolated"]}), 200)
    assert rpc("tools/list")["result"]["tools"] == []
    assert read_status()["error"]["code"] == -32602
    check(admin.patch(path, data={"workspaces": []}), 200)

    open_connection()
    page.get_by_role("checkbox", name="Connection is on").uncheck()
    with page.expect_response(
        lambda response: response.url.endswith(path) and response.request.method == "PATCH"
    ) as saved:
        page.get_by_role("button", name="Save", exact=True).click()
    assert check(saved.value, 200).json()["enabled"] is False
    assert rpc("tools/list")["result"]["tools"] == []
    assert read_status()["error"]["code"] == -32602
    assert check(admin.get(calls_path), 200).json() == calls


def test_my_ai_and_coding_tools():
    username = f"functional-my-ai-{secrets.token_hex(5)}"
    admin_name = os.environ.get("POSTERRA_TEST_USER", "posterra-admin")
    alias = os.environ["POSTERRA_TEST_LOCAL_ALIAS"]
    base_url = os.environ["POSTERRA_TEST_URL"]
    coding = "/api/my-ai/coding-tools"
    requests = f"{coding}/requests"

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("POSTERRA_TEST_CHROME"))

        def sign_in(username, password):
            page = browser.new_page(base_url=base_url)
            page.goto("/my-ai")
            page.locator("#username").fill(username)
            page.locator("#password").fill(password)
            page.locator("#kc-login").click()
            return page

        admin_page = sign_in(admin_name, os.environ["POSTERRA_TEST_PASSWORD"])
        expect(admin_page.get_by_role("button", name="Account menu")).to_be_visible()
        admin = admin_page.request
        queue = check(admin.get("/api/key-requests"), 200).json()
        itsm = queue["itsm"]
        if itsm["kind"]:
            connection = check(admin.get(f"/api/connections/{itsm['connection_id']}"), 200).json()
            mock_url = os.environ.get("POSTERRA_TEST_MOCK_SERVICENOW_URL")
            config = connection["settings"]
            assert mock_url and config["instance_url"] == mock_url, "Use only the bundled ServiceNow simulator"
            assert not config.get("token_url") or config["token_url"] == f"{mock_url}/oauth_token.do"

        with ExitStack() as cleanup:
            user = check(
                admin.post("/api/users", data={"username": username, "email": f"{username}@example.invalid",
                                              "first_name": "Functional", "last_name": "Test"}),
                200,
            ).json()
            cleanup.callback(lambda: check(admin.delete(f"/api/users/{user['id']}"), 200))

            own_agent, other_agent = f"{username}-own", f"{username}-other"
            check(admin.post("/api/inventory/import", data={
                "platform": "other",
                "agents": [{"id": own_agent, "name": own_agent, "owner": username},
                           {"id": other_agent, "name": other_agent, "owner": admin_name}],
            }), 200)
            for name in (own_agent, other_agent):
                cleanup.callback(lambda name=name: check(admin.delete(f"/api/inventory/other:{name}"), 200))

            builder = sign_in(username, user["temporary_password"])
            password = f"Ft!3{secrets.token_urlsafe(24)}"
            builder.locator("#password-new").fill(password)
            builder.locator("#password-confirm").fill(password)
            builder.locator("#password-confirm").press("Enter")
            expect(builder.get_by_role("heading", name="My agents", exact=True)).to_be_visible()
            expect(builder.get_by_text(own_agent, exact=True)).to_be_visible()
            expect(builder.get_by_text(other_agent, exact=True)).to_have_count(0)
            check(builder.request.get(f"/api/inventory/other:{other_agent}"), 403)
            def tab(name):
                # My workspace's pages: My agents, Access & requests, My usage & privacy.
                builder.get_by_role("navigation", name="Your pages").get_by_role("link", name=name, exact=True).click()
                expect(builder.get_by_role("heading", name=name, exact=True)).to_be_visible()

            tab("My usage & privacy")
            expect(builder.get_by_text(re.compile(r"^No model calls through Posterra from you"))).to_be_visible()
            info = check(builder.request.get(coding), 200).json()
            assert info["key"] is None and alias in info["offered_models"]
            check(builder.request.get("/api/key-requests"), 403)

            tab("Access & requests")
            builder.get_by_role("button", name="Connect a coding tool", exact=True).click()
            builder.get_by_role("combobox", name=re.compile(r"^Tool")).select_option("Posterra Code")
            builder.get_by_placeholder(re.compile(r"^For example:")).fill("Validate the disposable coding client key.")
            with builder.expect_response(f"**{requests}") as sent:
                builder.get_by_role("button", name="Send request").click()
            request_id = check(sent.value, 201).json()["id"]
            approved = False

            def cancel_if_pending():
                if not approved:
                    check(builder.request.delete(f"{requests}/{request_id}"), 200)

            cleanup.callback(cancel_if_pending)
            approval_path = f"/api/key-requests/{request_id}/approve"
            approval_data = {"models": [alias], "budget_usd": 1, "expires_in_days": 1}
            check(builder.request.post(approval_path, data=approval_data), 403)
            deadline = time.monotonic() + 70
            while True:
                approval = admin.post(approval_path, data=approval_data)
                if approval.status != 409 or time.monotonic() >= deadline:
                    break
                assert "still waiting for its approval" in approval.json()["detail"]
                time.sleep(3)
            issued = check(approval, 200).json()
            approved = True
            key_id = issued["key_id"]
            revoked = False

            def revoke_if_needed():
                if not revoked:
                    check(admin.post(f"/api/keys/{key_id}/revoke"), 200)

            cleanup.callback(revoke_if_needed)
            builder.reload()
            with builder.expect_response(f"**{requests}/{request_id}/collect") as collected:
                builder.get_by_role("button", name="Show my key").click()
            key = check(collected.value, 200).json()["key"]
            expect(builder.locator("code.secret")).to_be_visible()
            check(builder.request.post(f"{requests}/{request_id}/collect", data={}), 410)

            client = playwright.request.new_context(extra_http_headers={"Authorization": f"Bearer {key}"})
            cleanup.callback(client.dispose)
            models_url = f"{info['openai_base_url']}/models"
            models = check(client.get(models_url), 200).json()["data"]
            assert {model["id"] for model in models} == {alias}
            rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            mcp = check(client.post(info["mcp_url"], data=rpc, headers={"Accept": "application/json, text/event-stream"}), 200)
            assert isinstance(mcp.json()["result"]["tools"], list)
            if mock_mcp := os.environ.get("POSTERRA_TEST_MOCK_SAAS_URL"):
                check_connection(admin_page, admin, builder, client, username, mock_mcp, cleanup)
            reply = check(client.post(f"{info['openai_base_url']}/chat/completions", data={
                "model": alias, "messages": [{"role": "user", "content": "Reply with READY."}],
            }, timeout=90_000), 200).json()
            assert reply["choices"]
            for _ in range(30):
                own_data = check(builder.request.get("/api/my-ai"), 200).json()
                if own_data["usage"]["calls"] > 0:
                    break
                time.sleep(1)
            assert own_data["usage"]["calls"] == 1
            assert [row["alias"] for row in own_data["usage"]["by_model"]] == [alias]
            assert len(own_data["keys"]) == 1

            builder.reload()
            expect(builder.locator("code.secret")).to_have_count(0)
            tab("My usage & privacy")
            expect(builder.get_by_role("heading", name="Your keys and limits")).to_be_visible()
            expect(builder.get_by_role("row").filter(has_text=alias).first).to_be_visible()
            tab("Access & requests")
            builder.once("dialog", lambda dialog: dialog.accept())
            with builder.expect_response(f"**{coding}/key") as response:
                builder.get_by_role("button", name="Revoke my key").click()
            check(response.value, 200)
            revoked = True
            check(client.get(models_url), 401)
            check(client.post(info["mcp_url"], data=rpc), 401)
            assert check(builder.request.get(coding), 200).json()["key"] is None
        browser.close()
