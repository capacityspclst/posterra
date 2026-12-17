"""Shared helpers for the browser tests: finding pages in the console's sidebar.

The admin console groups its pages (AI usage & costs, Governance, Platform
settings, Help) in sections that open one at a time. Overview and Approvals
are always shown. Each page is a link whose accessible name is the page's label,
followed by " (Beta)" for Beta pages and ", N need attention" when it has a count.
"""

import re

from playwright.sync_api import Locator, Page, expect

SIDEBAR = "Admin sections"


def nav_link(page: Page, label: str) -> Locator:
    """The sidebar link for a console page, with its section opened so it can be clicked."""
    nav = page.get_by_role("navigation", name=SIDEBAR)
    expect(nav).to_be_visible()
    link = nav.get_by_role("link", name=re.compile(rf"^{re.escape(label)}( \(Beta\))?(, \d+ need attention)?$"))
    if not link.is_visible():
        for toggle in nav.locator("button[aria-expanded='false']").all():
            toggle.click()
            if link.is_visible():
                break
    expect(link).to_be_visible()
    return link


def open_page(page: Page, label: str) -> Locator:
    """Open a console page from the sidebar and wait until it is the current page."""
    link = nav_link(page, label)
    link.click()
    expect(link).to_have_attribute("aria-current", "page")
    return link
