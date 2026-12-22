"""Verify a signed Compliance pack from known deployed evidence and role boundaries."""

import hashlib
import json
import os
import secrets
from contextlib import ExitStack
from time import monotonic, sleep
from uuid import uuid4

from console import nav_link
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_signed_evidence_pack():
    marker = f"functional-compliance-{uuid4().hex[:8]}"
    marker_prompt = f"{marker} synthetic prompt. Reply with READY."
    console = os.environ["POSTERRA_TEST_URL"].rstrip("/")
    alias = os.environ["POSTERRA_TEST_LOCAL_ALIAS"]
    root = "/api/compliance"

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

        admin_name = os.environ.get("POSTERRA_TEST_USER", "posterra-admin")
        administrator = sign_in(
            "/compliance", admin_name, os.environ["POSTERRA_TEST_PASSWORD"]
        )
        expect(
            administrator.get_by_role("heading", name="Compliance", exact=True)
        ).to_be_visible()
        navigation = administrator.get_by_role("navigation")
        expect(
            nav_link(administrator, "Compliance")
        ).to_have_attribute("aria-current", "page")
        admin = administrator.request
        snapshot = checked(admin.get(f"{root}?days=30"))
        assert {item["id"] for item in snapshot["frameworks"]} == {
            "eu-ai-act",
            "iso-42001",
            "nist-ai-rmf",
        }

        officer_name = f"{marker}-officer"
        actor = checked(
            admin.post(
                "/api/users",
                data={
                    "username": officer_name,
                    "email": f"{officer_name}@example.invalid",
                    "first_name": "Functional",
                    "last_name": "Assessor",
                    "roles": ["posterra-compliance-officers"],
                },
            )
        )
        user_path = f"/api/users/{actor['id']}"
        cleanup.callback(lambda: checked(admin.delete(user_path)))
        officer = sign_in("/compliance", officer_name, actor["temporary_password"])
        try:
            officer.locator("#password-new").wait_for(timeout=10_000)
        except PlaywrightTimeoutError:
            officer.context.close()
            reset = checked(admin.post(f"{user_path}/reset-password"))
            officer = sign_in("/compliance", officer_name, reset["temporary_password"])
        password = f"Ft!3{secrets.token_urlsafe(24)}"
        officer.locator("#password-new").fill(password)
        officer.locator("#password-confirm").fill(password)
        officer.locator("#password-confirm").press("Enter")
        expect(
            officer.get_by_role("heading", name="Compliance", exact=True)
        ).to_be_visible()
        assert not checked(officer.request.get("/api/me"))["is_admin"]
        checked(officer.request.get("/api/users"), 403)

        builder = sign_in(
            "/my-ai",
            os.environ.get("POSTERRA_TEST_BUILDER_USER", "builder"),
            os.environ["POSTERRA_TEST_BUILDER_PASSWORD"],
        )
        expect(builder.get_by_role("heading", name="My agents", exact=True)).to_be_visible()
        checked(builder.request.get(root), 403)
        checked(
            builder.request.post(
                f"{root}/packs", data={"framework": "eu-ai-act", "days": 30}
            ),
            403,
        )

        agent_path = f"/api/inventory/other:{marker}"
        removed_agent = False
        checked(
            admin.post(
                "/api/inventory/import",
                data={
                    "platform": "other",
                    "agents": [{"id": marker, "name": marker, "owner": admin_name}],
                },
            )
        )

        def delete_agent():
            if not removed_agent:
                checked(admin.delete(agent_path))

        cleanup.callback(delete_agent)

        key = checked(
            admin.post(
                "/api/keys",
                data={
                    "name": f"{marker}-gateway-key",
                    "owner_type": "service",
                    "owner": marker,
                    "models": [alias],
                    "expires_in_days": 1,
                    "budget_usd": 1,
                },
            )
        )
        cleanup.callback(lambda: checked(admin.post(f"/api/keys/{key['id']}/revoke")))
        client = playwright.request.new_context(
            extra_http_headers={"Authorization": f"Bearer {key['key']}"}
        )
        cleanup.callback(client.dispose)
        gateway = checked(admin.get("/api/me"))["gateway_url"].rstrip("/")
        checked(
            client.post(
                f"{gateway}/v1/chat/completions",
                data={
                    "model": alias,
                    "messages": [{"role": "user", "content": marker_prompt}],
                    "max_tokens": 192,
                },
                timeout=90_000,
            )
        )
        before_records = snapshot["evidence"]["record"]["in_period"]
        deadline = monotonic() + 28
        while (
            checked(admin.get(f"{root}?days=30"))["evidence"]["record"]["in_period"]
            <= before_records
        ):
            assert monotonic() < deadline, "The synthetic model call was not counted"
            sleep(1)

        officer.get_by_role("button", name="Make evidence pack").click()
        make = officer.get_by_role("dialog", name="Make an evidence pack")
        make.get_by_role("combobox").nth(0).select_option("eu-ai-act")
        make.get_by_role("combobox").nth(1).select_option("30")
        with officer.expect_response(
            "**/api/compliance/packs", timeout=60_000
        ) as generated:
            make.get_by_role("button", name="Make pack", exact=True).click()
        pack = checked(generated.value, 201)
        pack_path = f"{root}/packs/{pack['id']}"
        deleted_pack = False

        def delete_pack():
            if not deleted_pack:
                checked(officer.request.delete(pack_path))

        cleanup.callback(delete_pack)
        row = officer.get_by_role("row").filter(
            has=officer.locator(f'[title="{pack["sha256"]}"]')
        )
        expect(row).to_contain_text(officer_name)
        checked(builder.request.get(f"{pack_path}/download?format=json"), 403)

        def download(label, suffix):
            with officer.expect_download() as pending:
                row.get_by_role("link", name=label, exact=True).click()
            file = pending.value
            assert file.suggested_filename.endswith(f"-{pack['id']}.{suffix}")
            return file.path().read_text(encoding="utf-8")

        html = download("Report", "html")
        raw_json = download("JSON", "json")
        payload = json.loads(raw_json)
        content = payload["content"]
        canonical = json.dumps(
            content, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        assert (
            hashlib.sha256(canonical.encode()).hexdigest()
            == payload["sha256"]
            == pack["sha256"]
        )
        assert (
            content["framework"]["id"] == "eu-ai-act"
            and content["generated_by"] == officer_name
        )
        entry = next(
            item
            for item in content["evidence"]["inventory"]["agents"]
            if item["name"] == marker
        )
        assert (
            entry["owner"] == admin_name
            and entry["kind"] == checked(admin.get(agent_path))["kind"]
        )
        assert content["evidence"]["record"]["in_period"] > before_records
        chain = content["evidence"]["record"]["chain"]
        assert chain["checked"] > 0 and chain["ok"], (
            "The recorded prompt chain did not verify"
        )
        assert marker in html and pack["sha256"] in html
        assert marker_prompt not in html and marker_prompt not in raw_json

        officer.get_by_role("button", name="Verify a pack").click()
        verify = officer.get_by_role("dialog", name="Verify an evidence pack")

        def upload(data):
            verify.locator("input[type=file]").set_input_files(
                {
                    "name": "evidence.json",
                    "mimeType": "application/json",
                    "buffer": json.dumps(data).encode(),
                }
            )

        upload(payload)
        expect(verify.get_by_role("status")).to_contain_text("Genuine and unchanged")
        altered = {
            **payload,
            "content": {**content, "generated_by": "Altered after signing"},
        }
        upload(altered)
        expect(verify.get_by_role("alert")).to_contain_text("Changed after it was made")
        verify.get_by_label("Close", exact=True).click()
        result = checked(admin.post(f"{root}/packs/verify", data=payload))
        assert result == {
            "content_ok": True,
            "signature_ok": True,
            "on_record": True,
            "ok": True,
        }
        checked(builder.request.post(f"{root}/packs/verify", data=payload), 403)

        delete_agent()
        removed_agent = True
        assert checked(admin.get(pack_path))["content"] == content
        officer.once("dialog", lambda dialog: dialog.accept())
        with officer.expect_response(f"**{pack_path}") as deleted:
            row.get_by_role("button", name="Delete", exact=True).click()
        checked(deleted.value)
        deleted_pack = True
        result = checked(admin.post(f"{root}/packs/verify", data=payload))
        assert result == {
            "content_ok": True,
            "signature_ok": True,
            "on_record": False,
            "ok": True,
        }
