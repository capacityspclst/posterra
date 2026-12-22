"""FinOps: budgets, the month-end forecast, unusual spend and their alerts."""

import os
from datetime import UTC, datetime

import httpx
import jwt
import pytest

from posterra_platform import config, db
from posterra_platform.ledger import compute as ledger

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}
NOW = datetime(2026, 6, 15, 12, tzinfo=UTC)


@pytest.fixture
async def api(tmp_path):
    os.environ.update(POSTERRA_AUTH_INSECURE_DEV="true", POSTERRA_ENCRYPTION_KEY="k")
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/d.db")
    await db.create_schema()
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        yield client
    config.get_settings.cache_clear()


async def spend(day: datetime, workspace: str, cost: float, n: int = 1):
    async with db.sessions()() as s:
        for i in range(n):
            rid = f"{workspace}-{day:%Y%m%d}-{i}"
            s.add(
                db.PromptRecord(
                    record_id=rid,
                    request_id=rid,
                    received_at=day,
                    workspace=workspace,
                    user="ana",
                    key_alias=f"k-{workspace}",
                    provider="openai",
                    model="gpt",
                    prompt_tokens=10,
                    completion_tokens=10,
                    cost=cost / n,
                )
            )
        await s.commit()


async def test_budget_for_a_past_month(api):
    may = datetime(2026, 5, 10, 12, tzinfo=UTC)
    await spend(may, "sales-emea", 100, n=10)
    await spend(may, "eng", 30)
    r = await api.post(
        "/api/finops/budgets", json={"scope": "workspace", "target": "sales-*", "monthly_usd": 80}, headers=ADMIN
    )
    assert r.status_code == 201, r.text
    await api.post("/api/finops/budgets", json={"scope": "total", "monthly_usd": 1000}, headers=ADMIN)
    d = (await api.get("/api/finops?month=2026-05", headers=ADMIN)).json()
    b = {x["id"]: x for x in d["budgets"]}
    assert b["sales"]["spent_usd"] == 100 and b["sales"]["forecast_usd"] == 100 and b["sales"]["status"] == "over"
    assert b["all-ai-spend"]["spent_usd"] == 130 and b["all-ai-spend"]["status"] == "ok"
    assert d["forecast"]["forecast_usd"] == 130 and d["totals"]["at_risk"] == 1 and d["anomalies"] == []


async def test_alerts_for_thresholds_forecast_and_unusual_days(api):
    for k in range(1, 14):
        await spend(datetime(2026, 6, k, 12, tzinfo=UTC), "eng", 10)
    await spend(datetime(2026, 6, 14, 12, tzinfo=UTC), "eng", 200)
    r = await api.post(
        "/api/finops/budgets",
        json={"name": "Engineering AI", "scope": "workspace", "target": "eng", "monthly_usd": 400},
        headers=ADMIN,
    )
    assert r.status_code == 201
    from posterra_platform.finops import compute
    from posterra_platform.routers import finops

    async with db.sessions()() as s:
        month = ledger.parse_month("2026-06")
        data = await ledger.build(s, month, NOW)
        b = (await compute.budgets(s, month, data, NOW))[0]
        assert b["spent_usd"] == 330 and b["status"] == "will_exceed" and b["forecast_usd"] > 600
        sent = await finops.check(s, config.get_settings(), NOW)
    summaries = [x["summary"] for x in sent]
    assert any("82% of its $400 AI budget" in t for t in summaries)
    assert any("on course to spend" in t for t in summaries)
    unusual = [t for t in summaries if t.startswith("Unusual AI spend on 2026-06-14")]
    assert len(unusual) == 2 and any("Workspace eng spent $200" in t for t in unusual)  # the workspace and its key

    async with db.sessions()() as s:
        assert await finops.check(s, config.get_settings(), NOW) == []  # each alert once
    alerts = (await api.get("/api/observability/alerts", headers=ADMIN)).json()
    assert {a["name"] for a in alerts} >= {"AIBudget", "AIUnusualSpend"}

    # Over the threshold again next month alerts again
    await spend(datetime(2026, 7, 1, 1, tzinfo=UTC), "eng", 390)
    async with db.sessions()() as s:
        sent = await finops.check(s, config.get_settings(), datetime(2026, 7, 2, tzinfo=UTC))
    assert any("2026-07" in x["summary"] for x in sent)


async def test_bad_budgets(api):
    r = await api.post("/api/finops/budgets", json={"scope": "planet", "target": "x", "monthly_usd": 5}, headers=ADMIN)
    assert r.status_code == 422
    r = await api.post("/api/finops/budgets", json={"scope": "workspace", "monthly_usd": 5}, headers=ADMIN)
    assert r.status_code == 400
    r = await api.post(
        "/api/finops/budgets", json={"scope": "total", "monthly_usd": 5, "thresholds": [80]}, headers=ADMIN
    )
    assert r.status_code == 422
    assert (await api.put("/api/finops/settings", json={"min_anomaly_usd": 100}, headers=ADMIN)).status_code == 200
