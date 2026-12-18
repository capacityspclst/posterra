"""Value: use cases, outcomes, cost per outcome and return on investment."""

import os
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from posterra_platform import config, db

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}
DAY = (
    (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
    if datetime.now(UTC).day > 1
    else datetime.now(UTC).strftime("%Y-%m-%d")
)
MONTH = DAY[:7]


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


async def seed(n_support: int, n_docs: int):
    at = datetime.fromisoformat(DAY + "T12:00:00+00:00")
    async with db.sessions()() as s:
        for i in range(n_support):
            s.add(
                db.PromptRecord(
                    record_id=f"s{i}",
                    request_id=f"s{i}",
                    received_at=at,
                    workspace="support",
                    user="ana",
                    key_alias="k-support",
                    agent_name="Support agent",
                    provider="anthropic",
                    model="claude",
                    prompt_tokens=100,
                    completion_tokens=50,
                    cost=2.0,
                )
            )
        for i in range(n_docs):
            s.add(
                db.PromptRecord(
                    record_id=f"d{i}",
                    request_id=f"d{i}",
                    received_at=at,
                    workspace="legal",
                    user="lee",
                    key_alias="k-legal",
                    agent_name="",
                    provider="openai",
                    model="gpt",
                    prompt_tokens=100,
                    completion_tokens=50,
                    cost=0.5,
                )
            )
        s.add(
            db.PromptRecord(
                record_id="x",
                request_id="x",
                received_at=at,
                workspace="misc",
                user="zed",
                key_alias="k-misc",
                agent_name="",
                provider="openai",
                model="gpt",
                prompt_tokens=10,
                completion_tokens=5,
                cost=7.0,
            )
        )
        await s.commit()


async def test_use_cases_outcomes_and_roi(api):
    await seed(10, 20)
    r = await api.post(
        "/api/value/use-cases",
        json={
            "name": "Support deflection",
            "outcome_name": "resolved ticket",
            "value_per_outcome_usd": 5,
            "minutes_saved_per_outcome": 12,
            "hourly_cost_usd": 50,
            "rules": [{"match": "agent", "pattern": "support agent"}],
        },
        headers=ADMIN,
    )
    assert r.status_code == 201, r.text
    support = r.json()["id"]
    r = await api.post(
        "/api/value/use-cases",
        json={
            "name": "Contract summaries",
            "measure": "requests",
            "outcome_name": "summary",
            "minutes_saved_per_outcome": 6,
            "hourly_cost_usd": 100,
            "rules": [{"match": "workspace", "pattern": "legal*"}],
        },
        headers=ADMIN,
    )
    docs = r.json()["id"]

    # A ServiceNow flow posts the day's count; a person adds another
    r = await api.post(
        "/api/value/outcomes",
        json={"outcomes": [{"use_case_id": support, "day": DAY, "count": 30, "note": "from ServiceNow"}]},
        headers=ADMIN,
    )
    assert r.status_code == 201 and r.json()["count"] == 30
    assert (
        await api.post("/api/value/outcomes", json={"use_case_id": support, "day": DAY, "count": 10}, headers=ADMIN)
    ).status_code == 201
    assert (
        await api.post("/api/value/outcomes", json={"use_case_id": "nope", "count": 1}, headers=ADMIN)
    ).status_code == 404

    v = (await api.get(f"/api/value?month={MONTH}", headers=ADMIN)).json()
    cases = {c["id"]: c for c in v["use_cases"]}
    s = cases[support]
    # 10 calls at $2; 40 tickets worth $5 + 12 min at $50/h = $15 each
    assert s["cost_usd"] == 20 and s["outcomes"] == 40 and s["cost_per_outcome_usd"] == 0.5
    assert s["value_usd"] == 600 and s["hours_saved"] == 8 and s["roi"] == 29
    d = cases[docs]
    # 20 calls at $0.50, each a summary saving 6 min at $100/h = $10
    assert d["cost_usd"] == 10 and d["outcomes"] == 20 and d["value_usd"] == 200
    t = v["totals"]
    assert t["ai_cost_usd"] == 37 and t["unassigned_usd"] == 7 and t["value_usd"] == 800
    assert t["roi"] == round((800 - 30) / 30, 4)
    assert v["unassigned_top"][0] == {"match": "workspace", "value": "misc", "cost_usd": 7.0}

    # Order decides who gets a line both match; ledger lines keep their internals out of the API
    await api.put(
        f"/api/value/use-cases/{docs}",
        json={
            **{k: d[k] for k in ("name", "measure", "outcome_name", "minutes_saved_per_outcome", "hourly_cost_usd")},
            "rules": [{"match": "user", "pattern": "*"}],
        },
        headers=ADMIN,
    )
    await api.post(f"/api/value/use-cases/{docs}/move", headers=ADMIN)
    v = (await api.get(f"/api/value?month={MONTH}", headers=ADMIN)).json()
    assert {c["id"]: c["cost_usd"] for c in v["use_cases"]} == {docs: 37, support: 0}
    led = (await api.get(f"/api/ledger?month={MONTH}", headers=ADMIN)).json()
    assert all("_match" not in x for x in led["lines"])

    listed = (await api.get(f"/api/value/outcomes?month={MONTH}", headers=ADMIN)).json()["outcomes"]
    assert len(listed) == 2
    assert (await api.delete(f"/api/value/outcomes/{listed[0]['id']}", headers=ADMIN)).status_code == 200
    assert (await api.delete(f"/api/value/use-cases/{support}", headers=ADMIN)).status_code == 200
    assert len((await api.get(f"/api/value/outcomes?month={MONTH}", headers=ADMIN)).json()["outcomes"]) == 0


async def test_bad_rules(api):
    r = await api.post(
        "/api/value/use-cases", json={"name": "x", "rules": [{"match": "colour", "pattern": "x"}]}, headers=ADMIN
    )
    assert r.status_code == 422
