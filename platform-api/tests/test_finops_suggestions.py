"""Ways to save: cheaper models, idle seats, paying twice, idle GPUs, repeated
and failed calls, and dismissing a suggestion."""

import os
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from posterra_platform import config, db
from posterra_platform.policy import service as policy

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}


@pytest.fixture
async def api(tmp_path):
    os.environ.update(POSTERRA_AUTH_INSECURE_DEV="true", POSTERRA_ENCRYPTION_KEY="k")
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/w.db")
    await db.create_schema()
    policy.set_engine(None)
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        yield client
    config.get_settings.cache_clear()


async def seed():
    at = datetime.now(UTC) - timedelta(days=2)
    day = at.date().isoformat()
    async with db.sessions()() as s:
        s.add_all(
            [
                db.ModelServer(id="oai", name="OpenAI", kind="cloud"),
                db.ProviderConfig(server_id="oai", provider="openai"),
                db.ModelServer(id="spark", name="DGX Spark", kind="ollama"),
                db.ModelServer(id="rack", name="vLLM rack", kind="vllm-managed"),
                db.Model(id="m-oai", server_id="oai", source="gpt-x", served_name="gpt-x"),
                db.Model(id="m-local", server_id="spark", source="qwen3:8b", served_name="qwen3:8b"),
                db.Model(id="m-rack", server_id="rack", source="llama", served_name="llama"),
                db.Alias(name="support", model_ids=["m-oai"]),
                db.Alias(name="tiny", model_ids=["m-oai"]),
                db.GpuCost(server_id="spark", monthly_usd=900),
                db.GpuCost(server_id="rack", monthly_usd=2400),
                db.SeatPlan(
                    id="cgpt",
                    name="ChatGPT Enterprise",
                    estate_app_id="chatgpt",
                    seats=50,
                    active_seats=38,
                    price_per_seat_usd=60,
                ),
                db.UsageSource(id="ramp", name="Ramp", kind="ramp"),
            ]
        )
        n = 0
        for i in range(120):
            # support: $1.50 a call, every third call a repeat of the same question
            n += 1
            s.add(
                db.PromptRecord(
                    record_id=f"r{n}",
                    request_id=f"r{n}",
                    received_at=at,
                    model_alias="support",
                    provider="openai",
                    model="gpt-x",
                    key_alias="helpdesk",
                    cost=1.5,
                    prompt=[{"role": "user", "content": "reset my password" if i % 3 == 0 else f"question {i}"}],
                )
            )
        for _ in range(10):
            n += 1
            s.add(
                db.PromptRecord(
                    record_id=f"r{n}",
                    request_id=f"r{n}",
                    received_at=at,
                    model_alias="support",
                    provider="openai",
                    model="gpt-x",
                    key_alias="batch-job",
                    cost=2.0,
                    status="failed",
                    error="timeout",
                )
            )
        n += 1
        s.add(
            db.PromptRecord(
                record_id=f"r{n}",
                request_id=f"r{n}",
                received_at=at,
                model_alias="local",
                provider="ollama",
                model="ollama/qwen3:8b",
                cost=0,
            )
        )
        n += 1
        s.add(
            db.PromptRecord(
                record_id=f"r{n}",
                request_id=f"r{n}",
                received_at=at,
                model_alias="tiny",
                provider="openai",
                model="gpt-x",
                cost=3,
            )
        )
        for who, app, amount in [
            ("ana@x.com", "chatgpt", 20),
            ("bo@x.com", "chatgpt", 20),
            ("cy@x.com", "claude", 20),
            ("di@x.com", "claude", 20),
            ("ed@x.com", "claude", 25),
            ("fa@x.com", "perplexity", 20),
        ]:
            s.add(
                db.ExpenseCharge(
                    source_id="ramp",
                    external_id=f"{who}{app}",
                    day=day,
                    merchant=app,
                    amount=amount,
                    employee=who,
                    app_id=app,
                )
            )
        await s.commit()


async def test_ways_to_save(api):
    await seed()
    r = await api.get("/api/finops/suggestions", headers=ADMIN)
    assert r.status_code == 200, r.text
    d = r.json()
    by = {x["id"]: x for x in d["suggestions"]}

    # No shadow test on a busy cloud alias: suggest one, saving unknown, spend at stake
    t = by["test:support"]
    assert (
        t["kind"] == "test_model" and t["monthly_saving_usd"] is None and t["spend_usd"] == 200
    )  # failed calls included
    assert "test:tiny" not in by  # too little spend to bother

    # 12 idle seats at $60
    seats = by["seats:cgpt:50:38"]
    assert seats["monthly_saving_usd"] == 720 and seats["confidence"] == "measured"

    # Two people expense ChatGPT while the company pays for seats
    twice = by["twice:chatgpt"]
    assert twice["monthly_saving_usd"] == 40 and "12 idle" in twice["detail"]
    # Three people expense Claude with no company plan; one person on Perplexity is not a pattern
    assert by["team:claude"]["spend_usd"] == 65 and by["team:claude"]["monthly_saving_usd"] is None
    assert "team:perplexity" not in by

    # The rack has a cost and no calls; the Spark served one
    assert by["gpu:rack"]["monthly_saving_usd"] == 2400
    assert "gpu:spark" not in by

    # 39 of the 40 password questions were repeats, at $1.50
    assert by["repeat:support"]["monthly_saving_usd"] == pytest.approx(58.5)
    # Failed but billed
    assert by["failed:batch-job"]["monthly_saving_usd"] == 20

    # Biggest saving first
    assert d["suggestions"][0]["id"] == "gpu:rack"
    assert d["totals"]["monthly_saving_usd"] == pytest.approx(2400 + 720 + 40 + 58.5 + 20)
    assert d["totals"]["measured_usd"] == pytest.approx(2400 + 720 + 40 + 20)

    # Dismiss one: it drops out of the list and the total, and can come back
    r = await api.post("/api/finops/suggestions/gpu:rack/dismiss", headers=ADMIN)
    assert r.status_code == 200
    d = (await api.get("/api/finops/suggestions", headers=ADMIN)).json()
    assert "gpu:rack" not in {x["id"] for x in d["suggestions"]}
    assert d["totals"]["dismissed"] == 1 and d["totals"]["monthly_saving_usd"] == pytest.approx(838.5)
    d = (await api.get("/api/finops/suggestions?include_dismissed=true", headers=ADMIN)).json()
    assert {x["id"]: x for x in d["suggestions"]}["gpu:rack"]["dismissed"] is True
    await api.post("/api/finops/suggestions/gpu:rack/dismiss", json={"dismissed": False}, headers=ADMIN)
    d = (await api.get("/api/finops/suggestions", headers=ADMIN)).json()
    assert d["totals"]["dismissed"] == 0


async def test_a_passed_shadow_test_is_a_measured_saving(api):
    await seed()
    since = datetime.now(UTC) - timedelta(hours=1)
    async with db.sessions()() as s:
        s.add(
            db.ShadowTest(
                id="t1",
                name="support local",
                source_alias="support",
                candidate_alias="local",
                judge_alias="support",
                quality_bar=0.8,
            )
        )
        for i in range(25):
            s.add(
                db.ShadowSample(
                    test_id="t1",
                    record_id=f"r{i + 1}",
                    at=since,
                    baseline_cost=1.5,
                    candidate_cost=0.1,
                    score=1.0,
                    verdict="better_or_same",
                )
            )
        await s.commit()
    d = (await api.get("/api/finops/suggestions", headers=ADMIN)).json()
    by = {x["id"]: x for x in d["suggestions"]}
    sw = by["switch:t1"]
    assert sw["kind"] == "switch_model" and sw["confidence"] == "measured"
    # 130 calls to support in 30 days at $1.40 less each
    assert sw["monthly_saving_usd"] == pytest.approx(182)
    # Once tested, no "try a cheaper model" for the same alias
    assert "test:support" not in by
