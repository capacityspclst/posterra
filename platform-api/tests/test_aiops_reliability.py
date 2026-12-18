"""AI operations: agent runs from OpenTelemetry traces, gateway call health,
health targets and their alerts."""

import os
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from posterra_platform import config, db
from posterra_platform.policy import service as policy
from posterra_platform.routers import aiops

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
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/o.db")
    await db.create_schema()
    policy.set_engine(None)
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        yield client
    config.get_settings.cache_clear()


def attr(k, v):
    if isinstance(v, int):
        return {"key": k, "value": {"intValue": str(v)}}
    if isinstance(v, float):
        return {"key": k, "value": {"doubleValue": v}}
    return {"key": k, "value": {"stringValue": v}}


def span(trace, sid, parent, start_s, end_s, attrs, error=""):
    base = int(datetime.now(UTC).timestamp()) - 600
    s = {
        "traceId": trace,
        "spanId": sid,
        "name": sid,
        "startTimeUnixNano": str((base + start_s) * 10**9),
        "endTimeUnixNano": str((base + end_s) * 10**9),
        "attributes": [attr(k, v) for k, v in attrs.items()],
    }
    if parent:
        s["parentSpanId"] = parent
    if error:
        s["status"] = {"code": 2, "message": error}
    return s


def export(spans, service="claims-bot-svc"):
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [attr("service.name", service)]},
                "scopeSpans": [{"spans": spans}],
            }
        ]
    }


async def otlp_source(api, includes_posterra=False):
    r = await api.post(
        "/api/usage/sources",
        json={"kind": "otlp", "name": "Agents", "provider": "openai", "includes_posterra": includes_posterra},
        headers=ADMIN,
    )
    assert r.status_code == 201, r.text
    s = r.json()
    return s["id"], {"Authorization": f"Bearer {s['ingest_token']}"}


T1 = "0af7651916cd43dd8448eb211c80319c"
T2 = "1bf7651916cd43dd8448eb211c80319c"


async def test_agent_runs_from_traces(api):
    sid, auth = await otlp_source(api)
    agent = {"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "Claims bot", "gen_ai.agent.id": "a-1"}
    chat = {
        "gen_ai.operation.name": "chat",
        "gen_ai.request.model": "gpt-4o",
        "gen_ai.usage.input_tokens": 1000,
        "gen_ai.usage.output_tokens": 200,
        "gen_ai.usage.cost": 0.02,
    }
    tool = {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "lookup_policy"}
    # Run 1 arrives in two batches: model calls first (no agent name), then the root span
    b1 = export([span(T1, "c1", "r1", 1, 3, chat), span(T1, "t1", "r1", 3, 4, tool, error="timeout")])
    r = await api.post(f"/ingest/usage/{sid}/v1/traces", json=b1, headers=auth)
    assert r.status_code == 200, r.text
    b2 = export([span(T1, "r1", "", 0, 6, agent), span(T1, "c2", "r1", 4, 5, chat)])
    await api.post(f"/ingest/usage/{sid}/v1/traces", json=b2, headers=auth)
    # Run 2 fails
    b3 = export(
        [span(T2, "r2", "", 10, 12, agent, error="Policy service unreachable"), span(T2, "c3", "r2", 10, 11, chat)]
    )
    await api.post(f"/ingest/usage/{sid}/v1/traces", json=b3, headers=auth)

    runs = (await api.get("/api/aiops/runs", headers=ADMIN)).json()["runs"]
    assert len(runs) == 2
    one = next(x for x in runs if x["trace_id"] == T1)
    assert one["agent"] == "Claims bot" and one["agent_id"] == "a-1"
    assert one["status"] == "ok"  # a failed tool call the agent recovered from
    assert one["duration_ms"] == 6000 and one["model_calls"] == 2 and one["tool_calls"] == 1
    assert one["failed_calls"] == 1 and one["input_tokens"] == 2000 and one["cost_usd"] == pytest.approx(0.04)
    assert one["models"] == ["gpt-4o"]
    two = next(x for x in runs if x["trace_id"] == T2)
    assert two["status"] == "error" and two["error"] == "Policy service unreachable"

    d = (await api.get("/api/aiops", headers=ADMIN)).json()
    claims = next(a for a in d["agents"] if a["agent"] == "Claims bot")
    assert claims["traced"] and claims["runs"]["count"] == 2 and claims["runs"]["error_rate"] == 0.5
    assert claims["runs"]["p95_ms"] == 6000 and claims["runs"]["cost_per_run_usd"] == pytest.approx(0.03)
    assert d["failed_runs"][0]["trace_id"] == T2
    assert sum(h["runs"] for h in d["by_hour"]) == 2
    # The model calls also count as AI usage outside Posterra
    async with db.sessions()() as s:
        from sqlalchemy import func, select

        assert await s.scalar(select(func.sum(db.UsageRow.requests))) == 3


async def test_runs_only_when_calls_went_through_posterra(api):
    sid, auth = await otlp_source(api, includes_posterra=True)
    chat = {"gen_ai.request.model": "gpt-4o", "gen_ai.usage.input_tokens": 10, "gen_ai.agent.name": "Helper"}
    await api.post(f"/ingest/usage/{sid}/v1/traces", json=export([span(T1, "c1", "", 0, 1, chat)]), headers=auth)
    async with db.sessions()() as s:
        from sqlalchemy import func, select

        assert await s.scalar(select(func.count()).select_from(db.UsageRow)) == 0
        assert await s.scalar(select(func.count()).select_from(db.AgentRun)) == 1


async def calls(alias, n, failed=0, ms=500, agent="", minutes_ago=10):
    at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    async with db.sessions()() as s:
        for i in range(n):
            rid = f"{alias}-{minutes_ago}-{i}"
            s.add(
                db.PromptRecord(
                    record_id=rid,
                    request_id=rid,
                    received_at=at,
                    started_at=at,
                    ended_at=at + timedelta(milliseconds=ms + i),
                    model_alias=alias,
                    agent_name=agent,
                    status="failed" if i < failed else "ok",
                    cost=0.01,
                )
            )
        await s.commit()


async def test_health_targets_alert_on_breach_and_recovery(api):
    async with db.sessions()() as s:
        s.add_all(
            [db.Alias(name="agent-default", fallbacks=[]), db.Alias(name="agent-safe", fallbacks=["agent-local"])]
        )
        await s.commit()
    await calls("agent-default", 40, failed=8, agent="Help desk")
    await calls("agent-safe", 30, ms=4000)

    r = await api.post(
        "/api/aiops/targets",
        json={"scope": "alias", "target": "agent-*", "metric": "error_rate", "threshold": 0.05},
        headers=ADMIN,
    )
    assert r.status_code == 201, r.text
    errors_id = r.json()["id"]
    assert r.json()["name"] == "agent-*: error rate"
    r = await api.post(
        "/api/aiops/targets",
        json={"name": "Safe is fast", "scope": "alias", "target": "agent-safe", "metric": "p95_ms", "threshold": 5000},
        headers=ADMIN,
    )
    assert r.status_code == 201
    r = await api.post(
        "/api/aiops/targets",
        json={"name": "Quiet", "scope": "workspace", "target": "nobody", "metric": "error_rate", "threshold": 0.1},
        headers=ADMIN,
    )
    # Bad input
    bad = await api.post(
        "/api/aiops/targets", json={"scope": "alias", "metric": "error_rate", "threshold": 0.1}, headers=ADMIN
    )
    assert bad.status_code == 400
    bad = await api.post("/api/aiops/targets", json={"metric": "error_rate", "threshold": 5}, headers=ADMIN)
    assert bad.status_code == 400

    sent = (await api.post("/api/aiops/check", headers=ADMIN)).json()["alerts"]
    assert len(sent) == 1 and sent[0]["status"] == "firing"
    assert "11.4%" in sent[0]["summary"] and "5.0%" in sent[0]["summary"]  # 8 of 70 calls
    d = (await api.get("/api/aiops", headers=ADMIN)).json()
    states = {t["id"]: t["state"] for t in d["targets"]}
    assert states == {errors_id: "breached", "safe-is-fast": "ok", "quiet": "no_data"}
    assert d["totals"]["targets_breached"] == 1
    # The alias without a fallback that is carrying traffic
    assert d["totals"]["aliases_without_fallback"] == 1
    assert {a["alias"]: a["fallbacks"] for a in d["aliases"]} == {"agent-default": [], "agent-safe": ["agent-local"]}
    help_desk = next(a for a in d["agents"] if a["agent"] == "Help desk")
    assert not help_desk["traced"] and help_desk["calls"]["error_rate"] == 0.2

    # No second alert while it stays breached
    assert (await api.post("/api/aiops/check", headers=ADMIN)).json()["alerts"] == []

    # Recovery: the window moves past the failures
    later = datetime.now(UTC) + timedelta(minutes=55)
    await calls("agent-default", 100, minutes_ago=-50)
    async with db.sessions()() as s:
        sent = await aiops.check(s, config.get_settings(), now=later)
    assert [a["status"] for a in sent] == ["resolved"]
    async with db.sessions()() as s:
        from sqlalchemy import select

        events = (await s.scalars(select(db.AlertEvent))).all()
        assert [(e.name, e.status) for e in events] == [("AIHealthTarget", "firing"), ("AIHealthTarget", "resolved")]


async def test_agent_target_prefers_traced_runs(api):
    sid, auth = await otlp_source(api)
    agent = {"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "Claims bot"}
    spans = [span(f"{i:032x}", f"r{i}", "", 0, 2, agent, error="boom" if i < 3 else "") for i in range(10)]
    await api.post(f"/ingest/usage/{sid}/v1/traces", json=export(spans), headers=auth)
    # Its gateway calls are all fine, but the runs fail 30% of the time
    await calls("agent-default", 30, agent="Claims bot")
    await api.post(
        "/api/aiops/targets",
        json={"scope": "agent", "target": "claims*", "metric": "error_rate", "threshold": 0.1, "min_volume": 5},
        headers=ADMIN,
    )
    sent = (await api.post("/api/aiops/check", headers=ADMIN)).json()["alerts"]
    assert len(sent) == 1 and "30.0%" in sent[0]["summary"]
