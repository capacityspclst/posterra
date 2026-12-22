"""Exercise discovery with one synthetic gateway record and a disposable officer."""

import hashlib
import json
import os
import secrets
import zipfile
from contextlib import ExitStack
from time import monotonic, sleep
from uuid import uuid4

from console import nav_link
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


def test_discovery_search_hold_and_signed_export():
    matter = f"functional-discovery-{uuid4().hex[:8]}"
    email = f"{matter}@example.invalid"
    alias = os.environ["POSTERRA_TEST_LOCAL_ALIAS"]
    base = os.environ["POSTERRA_TEST_URL"]
    root = "/api/discovery"

    with sync_playwright() as playwright, ExitStack() as cleanup:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )

        def sign_in(path, username, password):
            page = browser.new_context(base_url=base).new_page()
            page.goto(path)
            page.locator("#username").fill(username)
            page.locator("#password").fill(password)
            page.locator("#kc-login").click()
            return page

        administrator = sign_in(
            "/home",
            os.environ.get("POSTERRA_TEST_USER", "posterra-admin"),
            os.environ["POSTERRA_TEST_PASSWORD"],
        )
        expect(administrator.get_by_role("navigation")).to_be_visible()
        admin = administrator.request
        checked(admin.get(f"{root}/overview"), 403)
        checked(
            admin.post(f"{root}/search", data={"matter": matter, "text": matter}), 403
        )

        builder = sign_in(
            "/my-ai",
            os.environ.get("POSTERRA_TEST_BUILDER_USER", "builder"),
            os.environ["POSTERRA_TEST_BUILDER_PASSWORD"],
        )
        expect(builder.get_by_role("heading", name="My agents", exact=True)).to_be_visible()
        checked(
            builder.request.post(
                f"{root}/search", data={"matter": matter, "text": matter}
            ),
            403,
        )

        officer_name = f"{matter}-officer"
        actor = checked(
            admin.post(
                "/api/users",
                data={
                    "username": officer_name,
                    "email": f"{officer_name}@example.invalid",
                    "first_name": "Functional",
                    "last_name": "Discovery",
                    "roles": ["posterra-compliance-officers"],
                },
            )
        )
        actor_path = f"/api/users/{actor['id']}"
        cleanup.callback(lambda: checked(admin.delete(actor_path)))
        officer = sign_in("/discovery", officer_name, actor["temporary_password"])
        try:
            officer.locator("#password-new").wait_for(timeout=10_000)
        except PlaywrightTimeoutError:
            officer.context.close()
            reset = checked(admin.post(f"{actor_path}/reset-password"))
            officer = sign_in("/discovery", officer_name, reset["temporary_password"])
        password = f"Ft!3{secrets.token_urlsafe(24)}"
        officer.locator("#password-new").fill(password)
        officer.locator("#password-confirm").fill(password)
        officer.locator("#password-confirm").press("Enter")
        expect(
            officer.get_by_role("heading", name="Legal discovery", exact=True)
        ).to_be_visible()

        navigation = officer.get_by_role("navigation")
        expect(
            nav_link(officer, "Legal discovery")
        ).to_have_attribute("aria-current", "page")

        key = checked(
            admin.post(
                "/api/keys",
                data={
                    "name": matter,
                    "owner": matter,
                    "owner_type": "service",
                    "models": [alias],
                    "expires_in_days": 1,
                    "budget_usd": 1,
                },
            )
        )
        key_id = key["id"]
        cleanup.callback(lambda: checked(admin.post(f"/api/keys/{key_id}/revoke")))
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
                    "messages": [
                        {
                            "role": "user",
                            "content": f"Synthetic case {matter}. Contact {email}. Reply READY.",
                        }
                    ],
                    "max_tokens": 192,
                },
                timeout=90_000,
            )
        )

        search = {"matter": matter, "keys": [key_id]}
        deadline = monotonic() + 28
        while True:
            found = checked(officer.request.post(f"{root}/search", data=search))
            if found["total"]:
                break
            assert monotonic() < deadline, (
                "The synthetic gateway record was not captured"
            )
            sleep(1)
        assert found["total"] == 1
        record_id = found["hits"][0]["record_id"]
        record_url = f"{root}/records/{record_id}?matter={matter}"
        checked(admin.get(record_url), 403)
        checked(builder.request.get(record_url), 403)

        find_card = officer.locator("section.card").filter(
            has=officer.get_by_role("heading", name="Find records")
        )
        submit = find_card.get_by_role("button", name="Search", exact=True)
        expect(submit).to_be_disabled()
        officer.get_by_label("Matter or case reference").fill(matter)
        find_card.get_by_label("Keys").fill(key_id)
        with officer.expect_response(f"**{root}/search") as searched:
            submit.click()
        assert checked(searched.value)["total"] == 1
        results = officer.locator("section.card").filter(
            has=officer.get_by_role("heading", name="1 record", exact=True)
        )
        result_row = results.get_by_role("row").filter(has_text=matter)
        result_row.get_by_role("button", name="Open", exact=True).click()
        record_dialog = officer.get_by_role("dialog", name="Prompt record")
        expect(
            record_dialog.get_by_text("Integrity verified", exact=True)
        ).to_be_visible()
        expect(record_dialog.get_by_text(email, exact=False)).to_be_visible()
        record_dialog.get_by_label("Close", exact=True).click()

        results.get_by_role("button", name="Place a legal hold", exact=True).click()
        hold_modal = officer.get_by_role("dialog", name="Place a legal hold")
        hold_modal.get_by_label("Name", exact=True).fill(matter)
        with officer.expect_response(f"**{root}/holds") as placed:
            hold_modal.get_by_role("button", name="Place hold", exact=True).click()
        hold = checked(placed.value)
        assert hold["status"] == "active" and hold["records"] == 1
        assert hold["criteria"]["keys"] == [key_id]
        release_path = f"{root}/holds/{hold['id']}/release"
        released = False

        def release_if_active():
            if not released:
                checked(
                    officer.request.post(
                        release_path, data={"reason": "Synthetic test cleanup"}
                    )
                )

        cleanup.callback(release_if_active)
        record = checked(officer.request.get(record_url))
        assert record["holds"] == [{"id": hold["id"], "name": matter, "matter": matter}]

        officer.get_by_role("button", name="Legal holds", exact=True).click()
        hold_row = officer.get_by_role("row").filter(has_text=matter)
        officer.get_by_role("checkbox", name="Mask PII in exports").check()
        with (
            officer.expect_download() as downloaded,
            officer.expect_response(f"**{root}/export") as exported,
        ):
            hold_row.get_by_role("button", name="Export", exact=True).click()
        response = exported.value
        assert response.ok
        export_id = response.headers["x-posterra-export-id"]
        archive = downloaded.value.path()
        assert (
            hashlib.sha256(archive.read_bytes()).hexdigest()
            == response.headers["x-posterra-archive-sha256"]
        )
        with zipfile.ZipFile(archive) as bundle:
            assert set(bundle.namelist()) == {
                "records.jsonl",
                "custody.json",
                "manifest.json",
                "manifest.sig",
                "VERIFY.txt",
            }
            manifest = bundle.read("manifest.json").decode()
            signature = bundle.read("manifest.sig").decode().strip()
            metadata = json.loads(manifest)
            assert (
                metadata["record_count"] == 1
                and metadata["records_failing_verification"] == []
            )
            for filename in ("records.jsonl", "custody.json"):
                assert (
                    hashlib.sha256(bundle.read(filename)).hexdigest()
                    == metadata["files"][filename]["sha256"]
                )
            content = bundle.read("records.jsonl").decode()
            assert email not in content and "[email]" in content
            exported_record = json.loads(content)
            assert exported_record["record_id"] == record_id
            assert exported_record["chain_sha256"] == record["chain_sha256"]
            custody = json.loads(bundle.read("custody.json"))
            assert {
                "discovery.search",
                "discovery.view",
                "discovery.hold.create",
                "discovery.export",
            } <= {event["action"] for event in custody}

        unmasked = checked(officer.request.get(record_url))
        assert email in json.dumps(unmasked["prompt"])
        officer.get_by_role("button", name="Exports", exact=True).click()
        verify = officer.locator("section.card").filter(
            has=officer.get_by_role("heading", name="Check an export")
        )
        verify.get_by_role("textbox", name="manifest.json", exact=True).fill(manifest)
        verify.get_by_role("textbox", name="manifest.sig", exact=True).fill(signature)
        verify.get_by_role("button", name="Check", exact=True).click()
        expect(verify.get_by_role("status")).to_contain_text(
            f"Genuine and unchanged: export {export_id}"
        )
        verify.get_by_role("textbox", name="manifest.json", exact=True).fill(
            manifest + "\n"
        )
        verify.get_by_role("button", name="Check", exact=True).click()
        expect(verify.get_by_role("alert")).to_contain_text(
            "The signature doesn't match"
        )

        officer.get_by_role("button", name="Legal holds", exact=True).click()
        hold_row.get_by_role("button", name="Release", exact=True).click()
        release = officer.get_by_role("dialog", name=f'Release "{matter}"')
        release.get_by_label("Reason (recorded)").fill("Synthetic test complete")
        with officer.expect_response(f"**{release_path}") as ended:
            release.get_by_role("button", name="Release hold", exact=True).click()
        assert checked(ended.value)["status"] == "released"
        released = True
        assert checked(officer.request.get(record_url))["holds"] == []
        actions = checked(officer.request.get(f"{root}/audit?matter={matter}"))
        assert {"discovery.hold.release", "discovery.export.verify"} <= {
            item["action"] for item in actions
        }
        audit = checked(admin.get("/api/audit?action=discovery.search"))
        assert audit and all(
            item["detail"] == {} and item["target"] == "" for item in audit
        )
