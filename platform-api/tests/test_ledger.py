"""The AI ledger: one month of AI cost from the gateway, local GPUs, usage
outside Posterra and seat subscriptions, charged to cost centres."""

import csv
import io
import os
from datetime import UTC, datetime

import httpx
import jwt
import pytest
from sqlalchemy import update

from posterra_platform import config, db

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}
BUILDER = {
    "Authorization": "Bearer "
    + jwt.encode({"sub": "u2", "preferred_username": "bo", "realm_access": {"roles": ["posterra-builder"]}}, "x")
}
OCT = datetime(2026, 10, 5, 12, tzinfo=UTC)


@pytest.fixture
async def api(tmp_path):
    os.environ.update(POSTERRA_AUTH_INSECURE_DEV="true", POSTERRA_ENCRYPTION_KEY="k")
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/l.db")
    await db.create_schema()
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        yield client
    config.get_settings.cache_clear()


n = 0


def call(user="", workspace="", provider="openai", model="gpt-5", tokens=100, cost=0.0, when=OCT, key=""):
    global n
    n += 1
    return db.PromptRecord(
        record_id=f"r{n}",
        received_at=when,
        user=user,
        workspace=workspace,
        key_alias=key,
        provider=provider,
        model=model,
        prompt_tokens=tokens,
        completion_tokens=0,
        cost=cost,
    )


async def seed():
    async with db.sessions()() as s:
        s.add_all(
            [
                # Through Posterra to cloud providers
                call("dana", "sales-team", cost=1.0),
                call("dana", "sales-team", cost=1.0),
                call("zed", provider="anthropic", model="claude-opus-5-5", tokens=50, cost=1.0),
                # Through Posterra to local models: one Posterra knows the server of, one it doesn't
                call("dev-bob", provider="ollama", model="ollama/qwen3:8b", tokens=1000),
                call("zed", provider="hosted_vllm", model="hosted_vllm/some-other-model", tokens=1000),
                # Next month: not in October's ledger
                call("dana", "sales-team", cost=50.0, when=datetime(2026, 11, 2, tzinfo=UTC)),
                db.ModelServer(id="spark", name="DGX Spark", kind="ollama"),
                db.ModelServer(id="rack", name="vLLM rack", kind="vllm-managed"),
                db.Model(server_id="spark", source="qwen3:8b", served_name="qwen3:8b"),
                db.GpuCost(server_id="spark", monthly_usd=300.0),
                db.GpuCost(server_id="rack", monthly_usd=100.0),
                # Outside Posterra: an Anthropic organisation that also holds Posterra's key
                db.UsageSource(
                    id="anthropic-org", name="Anthropic org", kind="anthropic", config={"includes_posterra": True}
                ),
                db.UsageRow(
                    source_id="anthropic-org",
                    day="2026-10-03",
                    provider="anthropic",
                    model="claude",
                    principal="apikey_a",
                    input_tokens=300,
                ),
                db.UsageRow(
                    source_id="anthropic-org",
                    day="2026-10-04",
                    provider="anthropic",
                    model="claude",
                    principal="apikey_b",
                    input_tokens=100,
                ),
                db.UsageRow(
                    source_id="anthropic-org",
                    day="2026-10-03",
                    provider="anthropic",
                    kind="cost",
                    cost_usd=5.0,
                    cost_known=True,
                ),
                db.UsageRow(
                    source_id="anthropic-org",
                    day="2026-11-01",
                    provider="anthropic",
                    kind="cost",
                    cost_usd=99.0,
                    cost_known=True,
                ),
                # ... and another gateway that reports its own cost
                db.UsageSource(id="kong", name="Kong gateway", kind="otlp"),
                db.UsageRow(
                    source_id="kong",
                    day="2026-10-10",
                    provider="openai",
                    model="gpt-5",
                    principal="dana",
                    input_tokens=10,
                    cost_usd=0.5,
                    cost_known=True,
                ),
            ]
        )
        await s.commit()


async def test_ledger_month_end_to_end(api):
    await seed()
    sales = (
        await api.post(
            "/api/ledger/cost-centres", json={"name": "Sales", "code": "CC-100", "owner": "vp-sales"}, headers=ADMIN
        )
    ).json()["id"]
    eng = (
        await api.post("/api/ledger/cost-centres", json={"name": "Engineering", "code": "CC-200"}, headers=ADMIN)
    ).json()["id"]
    assert sales == "cc-100"
    for match, pattern, centre in [
        ("workspace", "sales*", sales),
        ("user", "dev-*", eng),
        ("outside_source", "kong*", eng),
        ("seat_plan", "ChatGPT*", sales),
    ]:
        r = await api.post(
            "/api/ledger/rules", json={"cost_centre_id": centre, "match": match, "pattern": pattern}, headers=ADMIN
        )
        assert r.status_code == 201, r.text
    r = await api.post(
        "/api/ledger/seat-plans",
        json={
            "name": "ChatGPT Enterprise",
            "vendor": "OpenAI",
            "seats": 10,
            "active_seats": 6,
            "price_per_seat_usd": 60,
            "starts_on": "2026-10-16",
        },
        headers=ADMIN,
    )
    assert r.status_code == 201, r.text
    await api.post(
        "/api/ledger/seat-plans",
        json={
            "name": "Microsoft 365 Copilot",
            "vendor": "Microsoft",
            "seats": 5,
            "price_per_seat_usd": 30,
            "cost_centre_id": eng,
        },
        headers=ADMIN,
    )
    await api.post(
        "/api/ledger/invoices",
        json={"vendor": "Anthropic", "month": "2026-10", "amount_usd": 6.10, "reference": "INV-9"},
        headers=ADMIN,
    )

    d = (await api.get("/api/ledger?month=2026-10", headers=ADMIN)).json()
    t = d["totals"]
    assert t["gateway_usd"] == 3.0
    assert t["gpu_usd"] == 400.0  # the whole of both servers' month, nothing idle
    assert t["outside_usd"] == 4.5  # Anthropic $5 less Posterra's own $1, plus Kong's $0.50
    assert t["seats_usd"] == round(600 * 16 / 31 + 150, 2)
    assert t["idle_seats_usd"] == round(4 * 60 * 16 / 31, 2) and t["idle_gpu_usd"] == 0

    centres = {c["id"]: c for c in d["by_cost_centre"]}
    assert centres[sales]["gateway"] == 2.0 and centres[sales]["seats"] == round(600 * 16 / 31, 2)
    assert centres[eng]["gpu"] == round(
        1000 * 300 / 1750, 2
    )  # Spark served 1,750 tokens incl. its share of the unknown
    assert centres[eng]["outside"] == 0.5 and centres[eng]["seats"] == 150
    assert centres[""]["name"] == "Unallocated"
    assert centres[""]["total_usd"] == round(1.0 + 4.0 + 1000 * (0.75 * 300 / 1750 + 0.25 * 100 / 250), 2)
    assert d["by_cost_centre"][-1]["id"] == ""

    gpu = {g["server_id"]: g for g in d["gpu"]}
    assert gpu["spark"]["tokens"] == 1750 and gpu["rack"]["tokens"] == 250
    assert gpu["rack"]["usd_per_million_tokens"] == 400000.0
    assert d["unit_costs"]["local_per_million_tokens"] == 200000.0

    outside = {x["who"]: x for x in d["lines"] if x["category"] == "outside"}
    assert outside["apikey_a"]["cost_usd"] == 3.0 and outside["apikey_b"]["cost_usd"] == 1.0

    [rec] = d["reconciliation"]
    assert rec["vendor"] == "anthropic" and rec["measured_usd"] == 5.0 and rec["difference_usd"] == 1.1

    suggestions = {(s["match"], s["value"]) for s in d["unallocated_top"]}
    assert ("user", "zed") in suggestions and ("outside_principal", "apikey_a") in suggestions

    # FOCUS export: one row per line, costs add up, GPU is an allocation not a bill
    r = await api.get("/api/ledger/export?month=2026-10&format=focus", headers=ADMIN)
    assert r.status_code == 200 and "posterra-ai-focus-2026-10.csv" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == len(d["lines"])
    assert round(sum(float(x["EffectiveCost"]) for x in rows), 2) == t["total_usd"]
    assert {x["BilledCost"] for x in rows if x["x_LedgerCategory"] == "gpu"} == {"0"}
    seat = next(x for x in rows if x["ResourceName"] == "ChatGPT Enterprise")
    assert (
        seat["ChargeCategory"] == "Purchase"
        and seat["x_CostCentreCode"] == "CC-100"
        and seat["ProviderName"] == "OpenAI"
    )
    assert {x["BillingPeriodEnd"] for x in rows} == {"2026-11-01T00:00:00Z"}
    assert all(x["ServiceCategory"] == "AI and Machine Learning" for x in rows)

    r = await api.get("/api/ledger/export?month=2026-10&format=chargeback", headers=ADMIN)
    cb = {x["cost_centre"]: x for x in csv.DictReader(io.StringIO(r.text))}
    assert cb["Sales"]["total_usd"] == f"{2.0 + 600 * 16 / 31:.2f}" and cb["Sales"]["code"] == "CC-100"

    exports = (await api.get("/api/audit?action=ledger.export", headers=ADMIN)).json()
    assert [e["detail"]["format"] for e in exports] == ["chargeback", "focus"]


async def test_rule_order_idle_gpu_and_deletes(api):
    await seed()
    sales = (await api.post("/api/ledger/cost-centres", json={"name": "Sales"}, headers=ADMIN)).json()["id"]
    eng = (await api.post("/api/ledger/cost-centres", json={"name": "Engineering"}, headers=ADMIN)).json()["id"]
    await api.post(
        "/api/ledger/rules",
        json={"cost_centre_id": sales, "match": "workspace", "pattern": "sales-team"},
        headers=ADMIN,
    )
    dana = (
        await api.post(
            "/api/ledger/rules", json={"cost_centre_id": eng, "match": "user", "pattern": "DANA"}, headers=ADMIN
        )
    ).json()["id"]

    def dana_centre(d):
        return {x["cost_centre"] for x in d["lines"] if x["category"] == "gateway" and x["who"] == "dana"}

    assert dana_centre((await api.get("/api/ledger?month=2026-10", headers=ADMIN)).json()) == {sales}
    assert (await api.post(f"/api/ledger/rules/{dana}/move", json={"position": 0}, headers=ADMIN)).status_code == 200
    assert dana_centre((await api.get("/api/ledger?month=2026-10", headers=ADMIN)).json()) == {eng}

    # September: the GPUs served nothing, so their cost shows as idle capacity
    d = (await api.get("/api/ledger?month=2026-09", headers=ADMIN)).json()
    assert d["totals"]["idle_gpu_usd"] == 400.0 and d["totals"]["unallocated_usd"] == 400.0
    assert d["unit_costs"]["local_per_million_tokens"] is None

    # Removing a cost centre removes its rules and unassigns its seat plans
    plan = (
        await api.post(
            "/api/ledger/seat-plans",
            json={"name": "Copilot", "seats": 1, "price_per_seat_usd": 30, "cost_centre_id": eng},
            headers=ADMIN,
        )
    ).json()
    assert (await api.delete(f"/api/ledger/cost-centres/{eng}", headers=ADMIN)).status_code == 200
    d = (await api.get("/api/ledger?month=2026-10", headers=ADMIN)).json()
    assert [r["match"] for r in d["rules"]] == ["workspace"]
    assert next(p for p in d["seat_plans"] if p["id"] == plan["id"])["cost_centre_id"] == ""


async def test_validation_and_access(api):
    assert (await api.get("/api/ledger", headers=BUILDER)).status_code == 403
    assert (await api.get("/api/ledger?month=2026-13", headers=ADMIN)).status_code == 422
    d = (await api.get("/api/ledger", headers=ADMIN)).json()
    assert d["totals"]["total_usd"] == 0 and d["totals"]["allocated_share"] is None
    r = await api.post(
        "/api/ledger/rules", json={"cost_centre_id": "nope", "match": "user", "pattern": "x"}, headers=ADMIN
    )
    assert r.status_code == 400
    r = await api.post(
        "/api/ledger/seat-plans",
        json={"name": "x", "seats": 2, "active_seats": 3, "price_per_seat_usd": 1},
        headers=ADMIN,
    )
    assert r.status_code == 400
    r = await api.post(
        "/api/ledger/seat-plans",
        json={"name": "x", "seats": 2, "price_per_seat_usd": 1, "starts_on": "2026-10-10", "ends_on": "2026-10-01"},
        headers=ADMIN,
    )
    assert r.status_code == 400
    assert (await api.put("/api/ledger/gpu-costs/nope", json={"monthly_usd": 1}, headers=ADMIN)).status_code == 404


@pytest.mark.parametrize(
    ("first_bill", "first_outside", "second_outside"),
    [(5.0, 4.0, 4.0), (0.25, 0.0, 3.25), (-0.25, -0.25, 3.0)],
)
async def test_ledger_deducts_gateway_cost_once_for_shared_provider(api, first_bill, first_outside, second_outside):
    await seed()
    async with db.sessions()() as session:
        await session.execute(
            update(db.UsageRow)
            .where(db.UsageRow.source_id == "anthropic-org", db.UsageRow.kind == "cost", db.UsageRow.day < "2026-11-01")
            .values(cost_usd=first_bill)
        )
        session.add_all(
            [
                db.UsageSource(
                    id="second-anthropic-org",
                    name="Second Anthropic org",
                    kind="anthropic",
                    config={"includes_posterra": True},
                ),
                db.UsageRow(
                    source_id="second-anthropic-org",
                    day="2026-10-05",
                    provider="anthropic",
                    kind="cost",
                    cost_usd=4.0,
                    cost_known=True,
                ),
            ]
        )
        await session.commit()

    response = await api.get("/api/ledger?month=2026-10", headers=ADMIN)
    assert response.status_code == 200
    ledger = response.json()
    assert ledger["totals"]["gateway_usd"] == 3.0
    outside = [line for line in ledger["lines"] if line["category"] == "outside"]
    assert sum(line["cost_usd"] for line in outside if line["source_id"] == "anthropic-org") == first_outside
    assert sum(line["cost_usd"] for line in outside if line["source_id"] == "second-anthropic-org") == second_outside
    assert ledger["totals"]["outside_usd"] == first_outside + second_outside + 0.5

    exported = await api.get("/api/ledger/export?month=2026-10&format=focus", headers=ADMIN)
    assert exported.status_code == 200
    rows = csv.DictReader(io.StringIO(exported.text))
    assert (
        sum(float(row["EffectiveCost"]) for row in rows if row["x_LedgerCategory"] == "outside")
        == (ledger["totals"]["outside_usd"])
    )
