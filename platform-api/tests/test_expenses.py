"""AI spend on cards and expense reports: Concur, Ramp and Brex reads, CSV
imports, the vendor match, and how it shows in AI usage and AI estate."""

import os
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from posterra_platform import config, db
from posterra_platform.expenses import csv_import, pull, vendors

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}
TODAY = datetime.now(UTC).date()
D0, D3 = TODAY.isoformat(), (TODAY - timedelta(days=3)).isoformat()


class FakeExpenseSystems:
    def __init__(self):
        self.calls: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        host, p, q = req.url.host, req.url.path, req.url.params
        if host == "us.api.concursolutions.com":
            if p == "/oauth2/v0/token":
                body = dict(x.split("=", 1) for x in req.content.decode().split("&"))
                if body.get("refresh_token") != "rt-1":
                    return httpx.Response(401, json={"error": "invalid_grant"})
                return httpx.Response(
                    200,
                    json={
                        "access_token": "at",
                        "refresh_token": "rt-2",
                        "geolocation": "https://us2.api.concursolutions.com",
                    },
                )
        if host == "us2.api.concursolutions.com":
            assert req.headers["authorization"] == "Bearer at"
            if p == "/api/v3.0/expense/reports":
                assert q["user"] == "ALL" and q["modifiedDateAfter"]
                items = [
                    {
                        "ID": "R1",
                        "Name": "November travel",
                        "OwnerLoginID": "dana@acme.com",
                        "OwnerName": "Dana Lee",
                        "CurrencyCode": "USD",
                    }
                ]
                return httpx.Response(200, json={"Items": items, "NextPage": None})
            if p == "/api/v3.0/expense/entries":
                assert q["reportID"] == "R1"
                if q.get("offset") != "2":
                    items = [
                        {
                            "ID": "E1",
                            "ReportOwnerID": "dana@acme.com",
                            "TransactionDate": f"{D3}T00:00:00",
                            "PostedAmount": 20.0,
                            "TransactionAmount": 20.0,
                            "TransactionCurrencyCode": "USD",
                            "VendorDescription": "OPENAI *CHATGPT SUBSCR",
                            "ExpenseTypeName": "Software",
                            "CompanyCardTransactionID": "cc1",
                        },
                        {
                            "ID": "E2",
                            "ReportOwnerID": "dana@acme.com",
                            "TransactionDate": f"{D3}T00:00:00",
                            "PostedAmount": 412.6,
                            "TransactionCurrencyCode": "USD",
                            "VendorDescription": "Delta Air Lines",
                            "ExpenseTypeName": "Airfare",
                        },
                    ]
                    nxt = "https://us2.api.concursolutions.com/api/v3.0/expense/entries?reportID=R1&offset=2"
                    return httpx.Response(200, json={"Items": items, "NextPage": nxt})
                items = [
                    {
                        "ID": "E3",
                        "ReportOwnerID": "dana@acme.com",
                        "TransactionDate": D0,
                        "PostedAmount": 186.42,
                        "TransactionCurrencyCode": "USD",
                        "VendorDescription": "Vendor",
                        "ExpenseTypeName": "OpenAI API usage",
                    }
                ]
                return httpx.Response(200, json={"Items": items, "NextPage": None})
        if host == "api.ramp.com":
            if p == "/developer/v1/token":
                assert req.headers["authorization"].startswith("Basic ")
                return httpx.Response(200, json={"access_token": "ramp-at", "expires_in": 864000})
            if p == "/developer/v1/transactions":
                data = [
                    {
                        "id": "t1",
                        "amount": 20,
                        "currency_code": "USD",
                        "merchant_name": "Anthropic",
                        "merchant_descriptor": "ANTHROPIC CLAUDE.AI",
                        "user_transaction_time": f"{D3}T10:00:00+00:00",
                        "card_holder": {"first_name": "Sam", "last_name": "Rivera", "user_id": "u-sam"},
                    },
                    {
                        "id": "t2",
                        "amount": 54.1,
                        "currency_code": "USD",
                        "merchant_name": "Uber",
                        "merchant_descriptor": "UBER *TRIP",
                        "user_transaction_time": f"{D3}T10:00:00+00:00",
                        "card_holder": {"first_name": "Sam", "last_name": "Rivera", "user_id": "u-sam"},
                    },
                    {
                        "id": "t3",
                        "amount": 40,
                        "currency_code": "USD",
                        "merchant_name": "Cursor",
                        "merchant_descriptor": "CURSOR USAGE",
                        "user_transaction_time": f"{D0}T10:00:00+00:00",
                        "card_holder": {"first_name": "Sam", "last_name": "Rivera", "user_id": "u-sam"},
                    },
                ]
                return httpx.Response(200, json={"data": data, "page": {"next": None}})
            if p == "/developer/v1/users/u-sam":
                return httpx.Response(200, json={"id": "u-sam", "email": "Sam.Rivera@acme.com"})
        if host == "platform.brexapis.com":
            if req.headers["authorization"] != "Bearer brex-token":
                return httpx.Response(401)
            if p == "/v2/transactions/card/primary":
                items = [
                    {
                        "id": "b1",
                        "card_id": "c1",
                        "type": "PURCHASE",
                        "description": "MIDJOURNEY INC",
                        "initiated_at_date": D3,
                        "amount": {"amount": 3000, "currency": "USD"},
                        "merchant": {"raw_descriptor": "MIDJOURNEY INC."},
                    },
                    {
                        "id": "b2",
                        "card_id": "c1",
                        "type": "REWARDS_CREDIT",
                        "description": "OPENAI",
                        "initiated_at_date": D3,
                        "amount": {"amount": 500, "currency": "USD"},
                        "merchant": {"raw_descriptor": "OPENAI"},
                    },
                ]
                return httpx.Response(200, json={"items": items, "next_cursor": None})
            if p == "/v2/cards/c1":
                return httpx.Response(200, json={"id": "c1", "owner": {"type": "USER", "user_id": "bu1"}})
            if p == "/v2/users/bu1":
                return httpx.Response(
                    200, json={"id": "bu1", "email": "casey@acme.com", "first_name": "Casey", "last_name": "Okafor"}
                )
        return httpx.Response(404, text=f"no fake for {host}{p}")


@pytest.fixture
async def api(tmp_path):
    os.environ.update(
        POSTERRA_AUTH_INSECURE_DEV="true",
        POSTERRA_ENCRYPTION_KEY="k",
        POSTERRA_CONSOLE_PUBLIC_URL="https://console.acme",
    )
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/e.db")
    await db.create_schema()
    fake = FakeExpenseSystems()
    pull.set_transport(httpx.MockTransport(fake))
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        client.fake = fake
        yield client
    pull.set_transport(None)
    os.environ.pop("POSTERRA_CONSOLE_PUBLIC_URL", None)
    config.get_settings.cache_clear()


# ------------------------------------------------------------------ matching
@pytest.mark.parametrize(
    "text,app",
    [
        ("OPENAI *CHATGPT SUBSCR", "chatgpt"),
        ("OPENAI", "openai-api"),
        ("ANTHROPIC CLAUDE.AI", "claude"),
        ("Anthropic, PBC", "anthropic-api"),
        ("CURSOR, AI POWERED IDE", "cursor"),
        ("GITHUB, INC. COPILOT", "github-copilot"),
        ("MICROSOFT*COPILOT PRO", "m365-copilot"),
        ("ELEVENLABS.IO", "elevenlabs"),
    ],
)
def test_vendor_match(text, app):
    assert vendors.match(text).app_id == app


@pytest.mark.parametrize(
    "text", ["RUNWAY CAFE", "GEMINI TRUST CO", "DELTA AIR LINES", "JASPER'S STEAKHOUSE", "GITHUB, INC."]
)
def test_not_ai_vendors(text):
    assert vendors.match(text) is None


def test_csv_statement():
    text = (
        "Date,Description,Card Member,Amount\n"
        "11/04/2026,OPENAI *CHATGPT SUBSCR,dana@acme.com,-20.00\n"
        "11/04/2026,OPENAI *CHATGPT SUBSCR,dana@acme.com,-20.00\n"
        "11/07/2026,MARRIOTT CHICAGO,dana@acme.com,-289.14\n"
        '11/21/2026,CURSOR USAGE,JOHN SMITH,"-1,020.00"\n'
    )
    charges, lines = csv_import.parse(text)
    assert lines == 4 and len(charges) == 3
    a, b, c = charges
    assert (a["day"], a["amount"], a["employee"], a["app_id"]) == ("2026-11-04", 20.0, "dana@acme.com", "chatgpt")
    assert a["external_id"] != b["external_id"]  # two identical lines stay two charges
    assert (c["amount"], c["employee"], c["employee_name"]) == (1020.0, "john smith", "JOHN SMITH")
    assert csv_import.parse(text)[0][0]["external_id"] == a["external_id"]  # same file, same ids
    with pytest.raises(csv_import.ImportError_):
        csv_import.parse("when,what\n2026-01-01,x\n")


# ------------------------------------------------------------------ API
async def test_concur_ramp_brex_and_overview(api):
    r = await api.post(
        "/api/usage/sources", json={"kind": "concur", "name": "Concur", "client_id": "cid"}, headers=ADMIN
    )
    assert r.status_code == 400 and "client secret" in r.json()["detail"]
    r = await api.post(
        "/api/usage/sources",
        json={
            "kind": "concur",
            "name": "Concur",
            "client_id": "cid",
            "client_secret": "csecret-123456789",
            "refresh_token": "rt-1",
        },
        headers=ADMIN,
    )
    assert r.status_code == 201, r.text
    concur = r.json()
    assert concur["category"] == "expenses" and concur["client_id"] == "cid" and "csecret" not in r.text
    r = await api.post(f"/api/usage/sources/{concur['id']}/sync", json={"days": 30}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert "Read 3 lines" in r.json()["last_message"] and "2 were AI vendors" in r.json()["last_message"]
    # The rotated refresh token was kept: a second read signs in with it
    r = await api.post(f"/api/usage/sources/{concur['id']}/sync", json={"days": 30}, headers=ADMIN)
    assert r.status_code == 502  # the fake only accepts rt-1, so this proves rt-2 was sent

    ramp = (
        await api.post(
            "/api/usage/sources",
            json={"kind": "ramp", "name": "Ramp", "client_id": "rid", "client_secret": "rsecret-123456789"},
            headers=ADMIN,
        )
    ).json()
    assert (
        await api.post(f"/api/usage/sources/{ramp['id']}/sync", json={"days": 30}, headers=ADMIN)
    ).status_code == 200
    brex = (
        await api.post(
            "/api/usage/sources", json={"kind": "brex", "name": "Brex", "admin_key": "brex-token"}, headers=ADMIN
        )
    ).json()
    assert (
        await api.post(f"/api/usage/sources/{brex['id']}/sync", json={"days": 30}, headers=ADMIN)
    ).status_code == 200

    data = (await api.get("/api/usage", headers=ADMIN)).json()
    ex = data["expenses"]
    assert ex["charges"] == 5 and ex["cost_usd"] == round(20 + 186.42 + 20 + 40 + 30, 2)
    assert data["totals"]["expenses"]["cost_usd"] == ex["cost_usd"]
    assert {v["app_id"]: v["cost_usd"] for v in ex["by_vendor"]} == {
        "openai-api": 186.42,
        "cursor": 40.0,
        "midjourney": 30.0,
        "chatgpt": 20.0,
        "claude": 20.0,
    }
    people = {p["employee"]: p for p in ex["by_person"]}
    assert set(people) == {"dana@acme.com", "sam.rivera@acme.com", "casey@acme.com"}
    assert (
        people["dana@acme.com"]["apps"] == ["ChatGPT", "OpenAI API"] and people["dana@acme.com"]["name"] == "Dana Lee"
    )
    paid = {c["merchant"]: c["paid_with"] for c in ex["recent"]}
    assert paid["OPENAI *CHATGPT SUBSCR"] == "card" and paid["Vendor"] == "expense"
    assert data["totals"]["share_through_posterra"]["by_cost"] == 0.0
    assert {b["id"]: b["charges"] for b in ex["by_source"]} == {concur["id"]: 2, ramp["id"]: 2, brex["id"]: 1}

    # Payers show as users of the app in AI estate
    estate = (await api.get("/api/estate", headers=ADMIN)).json()
    apps = {a["id"]: a for a in estate["apps"]}
    assert apps["cursor"]["people"] == 1 and "expense" in apps["cursor"]["sources"]
    assert apps["chatgpt"]["people"] == 1

    # Switching a source off hides its charges; deleting it removes them
    await api.patch(f"/api/usage/sources/{brex['id']}", json={"enabled": False}, headers=ADMIN)
    assert (await api.get("/api/usage", headers=ADMIN)).json()["expenses"]["charges"] == 4
    assert (await api.delete(f"/api/usage/sources/{ramp['id']}", headers=ADMIN)).status_code == 200
    assert (await api.get("/api/usage", headers=ADMIN)).json()["expenses"]["charges"] == 2


async def test_csv_source_import_is_idempotent(api):
    s = (await api.post("/api/usage/sources", json={"kind": "expenses_csv", "name": "Amex"}, headers=ADMIN)).json()
    text = f"Date,Merchant,Email,Amount\n{D3},PERPLEXITY.AI,lee@acme.com,20\n{D3},STARBUCKS,lee@acme.com,6\n"
    for _ in range(2):
        r = await api.post(f"/api/usage/sources/{s['id']}/import", json={"content": text}, headers=ADMIN)
        assert r.status_code == 200 and "1 were AI vendors" in r.json()["last_message"]
    ex = (await api.get("/api/usage", headers=ADMIN)).json()["expenses"]
    assert ex["charges"] == 1 and ex["by_vendor"][0]["name"] == "Perplexity"
    r = await api.post(f"/api/usage/sources/{s['id']}/import", json={"content": "a,b\n1,2\n"}, headers=ADMIN)
    assert r.status_code == 400


async def test_brex_refused_token(api):
    s = (
        await api.post(
            "/api/usage/sources", json={"kind": "brex", "name": "Brex", "admin_key": "wrong-token-123"}, headers=ADMIN
        )
    ).json()
    r = await api.post(f"/api/usage/sources/{s['id']}/sync", json={"days": 30}, headers=ADMIN)
    assert r.status_code == 502 and "refused" in r.json()["detail"]


async def test_expenses_in_the_ledger(api):
    s = (await api.post("/api/usage/sources", json={"kind": "expenses_csv", "name": "Amex"}, headers=ADMIN)).json()
    text = (
        f"Date,Merchant,Email,Amount\n{D3},OPENAI *CHATGPT SUBSCR,lee@acme.com,20\n"
        f"{D3},CURSOR USAGE,raj@acme.com,40\n{D3},CURSOR USAGE,raj@acme.com,40\n"
    )
    assert (
        await api.post(f"/api/usage/sources/{s['id']}/import", json={"content": text}, headers=ADMIN)
    ).status_code == 200
    centre = (
        await api.post("/api/ledger/cost-centres", json={"name": "Engineering", "code": "CC-200"}, headers=ADMIN)
    ).json()
    r = await api.post(
        "/api/ledger/rules",
        json={"cost_centre_id": centre["id"], "match": "expense_vendor", "pattern": "cursor"},
        headers=ADMIN,
    )
    assert r.status_code == 201, r.text
    month = D3[:7]
    led = (await api.get(f"/api/ledger?month={month}", headers=ADMIN)).json()
    assert led["totals"]["expenses_usd"] == 100.0
    lines = [x for x in led["lines"] if x["category"] == "expenses"]
    cursor = next(x for x in lines if x["who"] == "raj@acme.com")
    assert cursor["quantity"] == 2 and cursor["cost_centre"] == centre["id"] and cursor["app"] == "Cursor"
    eng = next(c for c in led["by_cost_centre"] if c["id"] == centre["id"])
    assert eng["expenses"] == 80.0
    csv_text = (await api.get(f"/api/ledger/export?month={month}&format=chargeback", headers=ADMIN)).text
    assert "cards_and_expenses_usd" in csv_text and "80.00" in csv_text
    focus = (await api.get(f"/api/ledger/export?month={month}", headers=ADMIN)).text
    assert "One-Time" in focus and "Cursor" in focus
