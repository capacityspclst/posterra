"""Exercise the live OpenAI-compatible gateway using disposable scoped keys."""

import math
import os
from contextlib import contextmanager
from time import monotonic, sleep
from uuid import uuid4

import pytest
from playwright.sync_api import expect, sync_playwright


def checked(response, status=200):
    assert response.status == status, f"Expected HTTP {status}, got {response.status}"
    return response.json()


@pytest.fixture(scope="module")
def console():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("POSTERRA_TEST_CHROME")
        )
        page = browser.new_context(base_url=os.environ["POSTERRA_TEST_URL"]).new_page()
        page.goto("/gateway")
        page.locator("#username").fill(
            os.environ.get("POSTERRA_TEST_USER", "loom-admin")
        )
        page.locator("#password").fill(os.environ["POSTERRA_TEST_PASSWORD"])
        page.locator("#kc-login").click()
        expect(
            page.get_by_role("heading", name="Gateway", exact=False).first
        ).to_be_visible()
        gateway_nav = page.get_by_role("navigation").get_by_role(
            "button", name="Gateway", exact=True
        )
        expect(gateway_nav).to_have_attribute("aria-current", "page")
        yield playwright, page.request


@contextmanager
def scoped_key(console, alias):
    playwright, admin = console
    gateway = checked(admin.get("/api/me"))["gateway_url"].rstrip("/")
    name = f"functional-gateway-{uuid4().hex[:10]}"
    key = checked(
        admin.post(
            "/api/keys",
            data={
                "name": name,
                "owner": name,
                "owner_type": "service",
                "models": [alias],
                "expires_in_days": 1,
                "budget_usd": 0.000000001,
            },
        )
    )
    revoke_path = f"/api/keys/{key['id']}/revoke"
    client = playwright.request.new_context(
        base_url=gateway, extra_http_headers={"Authorization": f"Bearer {key['key']}"}
    )

    revoked = False

    def revoke():
        nonlocal revoked
        checked(admin.post(revoke_path))
        revoked = True

    try:
        yield client, revoke
    finally:
        client.dispose()
        if not revoked:
            revoke()


def chat(client, alias):
    return client.post(
        "/v1/chat/completions",
        data={
            "model": alias,
            "messages": [
                {"role": "user", "content": "Reply with only the word ready."}
            ],
            "max_tokens": 64,
        },
    )


def test_gateway_chat_scope_budget_and_revocation(console):
    allowed = os.environ["POSTERRA_TEST_LOCAL_ALIAS"]
    other = os.environ.get("POSTERRA_TEST_GATEWAY_OTHER_ALIAS", "agent-fast")
    assert allowed != other
    aliases = checked(console[1].get("/api/gateway"))["aliases"]
    assert any(
        alias["name"] == other and alias["live_deployments"] for alias in aliases
    )
    with scoped_key(console, allowed) as (client, revoke):
        models = checked(client.get("/v1/models"))["data"]
        assert {model["id"] for model in models} == {allowed}
        denied = chat(client, other)
        assert denied.status in {400, 403}
        assert (
            "not available for this api key"
            in denied.json()["error"]["message"].lower()
        )
        response = checked(chat(client, allowed))
        assert response["choices"][0]["message"]["role"] == "assistant"
        assert response["usage"]["total_tokens"] > 0

        deadline = monotonic() + 25
        while True:
            response = chat(client, allowed)
            if response.status != 200:
                assert response.status in {400, 403, 422, 429}
                assert "budget" in response.json()["error"]["message"].lower()
                break
            assert monotonic() < deadline, (
                "The gateway kept accepting calls over the key budget"
            )
            sleep(2)

        revoke()
        assert chat(client, allowed).status == 401


def test_gateway_embeddings(console):
    alias = os.environ.get("POSTERRA_TEST_GATEWAY_EMBED_ALIAS", "embed-default")
    with scoped_key(console, alias) as (client, _):
        result = checked(
            client.post(
                "/v1/embeddings",
                data={
                    "model": alias,
                    "input": ["synthetic apple", "synthetic ocean"],
                },
            )
        )
        embeddings = result["data"]
        assert [item["index"] for item in embeddings] == [0, 1]
        first, second = (item["embedding"] for item in embeddings)
        assert len(first) == len(second) > 0
        assert first != second
        assert all(
            math.isfinite(value) for vector in (first, second) for value in vector
        )
