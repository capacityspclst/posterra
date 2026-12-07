"""Check the shipped changelog and current version as an admin and a builder."""

import os
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def checked(response):
    assert response.status == 200, f"Expected HTTP 200, got {response.status}"
    return response.json()


def test_releases_matches_deployed_build_and_is_visible_to_both_roles():
    version = os.environ["POSTERRA_TEST_RELEASE_VERSION"]
    changelog = Path(__file__).resolve().parents[2] / "CHANGELOG.md"
    shipped = re.findall(r"^## \[?(\d+\.\d+\.\d+)\]?\s+-", changelog.read_text(), re.M)
    assert shipped[0] == version and len(shipped) > 1

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )
        origin = os.environ["POSTERRA_TEST_URL"]
        guest = browser.new_context(base_url=origin)
        guest_response = guest.request.get("/api/releases", max_redirects=0)
        assert guest_response.status in {302, 401, 403}

        def sign_in(username, password):
            page = browser.new_context(base_url=origin).new_page()
            page.goto("/releases")
            page.locator("#username").fill(username)
            page.locator("#password").fill(password)
            page.locator("#kc-login").click()
            expect(
                page.get_by_role("heading", name="Releases", exact=True)
            ).to_be_visible()
            return page

        admin = sign_in(
            os.environ.get("POSTERRA_TEST_USER", "loom-admin"),
            os.environ["POSTERRA_TEST_PASSWORD"],
        )
        builder = sign_in(
            os.environ.get("POSTERRA_TEST_BUILDER_USER", "builder"),
            os.environ["POSTERRA_TEST_BUILDER_PASSWORD"],
        )
        assert checked(admin.request.get("/api/me"))["is_admin"]
        builder_info = checked(builder.request.get("/api/me"))
        assert builder_info["is_builder"] and not builder_info["is_admin"]
        history = checked(admin.request.get("/api/releases"))
        assert checked(builder.request.get("/api/releases")) == history
        assert [
            r["version"] for r in history["releases"] if r["version"] != "Unreleased"
        ] == shipped

        for page in (admin, builder):
            assert (
                checked(page.request.get("/api/me"))["version"]
                == history["current"]
                == version
            )
            expect(
                page.get_by_text(f"You're running Posterra {version}.", exact=False)
            ).to_be_visible()
            cards = page.locator("ol.timeline > li")
            expect(cards).to_have_count(len(history["releases"]))
            running = cards.filter(has=page.get_by_text("Running", exact=True))
            expect(running).to_have_count(1)
            expect(
                running.get_by_text(f"Posterra {version}", exact=True)
            ).to_be_visible()
            expect(
                page.get_by_role("link", name="Changelog on GitHub")
            ).to_have_attribute(
                "href", f"{history['repository']}/blob/main/CHANGELOG.md"
            )

        admin_nav = admin.get_by_role("navigation").get_by_role(
            "button", name="Releases", exact=True
        )
        expect(admin_nav).to_have_attribute("aria-current", "page")
        builder_nav = builder.get_by_role("navigation", name="Posterra pages")
        expect(
            builder_nav.get_by_role("link", name="Releases", exact=True)
        ).to_have_attribute("aria-current", "page")
        builder_nav.get_by_role("link", name="My AI", exact=True).click()
        expect(builder.get_by_role("heading", name="My AI", exact=True)).to_be_visible()
        builder_nav.get_by_role("link", name="Releases", exact=True).click()
        expect(
            builder.get_by_text(f"You're running Posterra {version}.", exact=False)
        ).to_be_visible()

        older = admin.locator("ol.timeline > li").filter(
            has=admin.get_by_text(f"Posterra {shipped[1]}", exact=True)
        )
        expand = older.get_by_role("button", name=re.compile(r"^Show all \d+ notes$"))
        expect(expand).to_have_attribute("aria-expanded", "false")
        expand.click()
        hide = older.get_by_role("button", name="Hide the notes")
        expect(hide).to_have_attribute("aria-expanded", "true")
        old_release = next(r for r in history["releases"] if r["version"] == shipped[1])
        expect(
            older.get_by_role(
                "heading", name=old_release["sections"][0]["name"], exact=True
            )
        ).to_be_visible()
        expect(older.locator(".release-section li")).to_have_count(
            sum(len(section["items"]) for section in old_release["sections"])
        )
        hide.click()
        expect(older.locator(".release-section")).to_have_count(0)

        builder.route(
            "**/api/releases",
            lambda route: route.fulfill(json={**history, "current": "0.0.0-test"}),
        )
        builder.reload()
        expect(
            builder.get_by_text(
                "The console and the Platform API image may be from different builds.",
                exact=False,
            )
        ).to_be_visible()
        expect(builder.get_by_text("Running", exact=True)).to_have_count(0)
