"""Savings: shadow tests on real calls, the judge, savings estimates and the
one-click route change with undo."""

import json
import os
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from posterra_platform import config, db, deps
from posterra_platform.policy import service as policy
from posterra_platform.routing import shadow

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}


class FakeGateway:
    def __init__(self):
        self.deployments, self.fallbacks, self.calls, self.n = [], None, [], 0

    async def managed_deployments(self):
        return list(self.deployments)

    async def add_deployment(self, alias, params, info):
        self.n += 1
        self.deployments.append(
            {"model_name": alias, "litellm_params": params, "model_info": {**info, "id": f"d{self.n}"}}
        )

    async def delete_deployment(self, dep_id):
        self.deployments = [d for d in self.deployments if d["model_info"]["id"] != dep_id]

    async def set_fallbacks(self, fallbacks):
        self.fallbacks = fallbacks

    async def chat(self, body, timeout=120):
        self.calls.append(body)
        assert body["metadata"]["posterra_shadow"] and "posterra-shadow" in body["metadata"]["tags"]
        if body["model"] == "agent-local":
            text = body["messages"][-1]["content"]
            return {"choices": [{"message": {"content": f"local: {text}"}}], "usage": {"total_tokens": 100}}, {}
        if body["model"] == "judge":
            prompt = body["messages"][-1]["content"]
            if "garbled" in prompt:
                return {"choices": [{"message": {"content": "I think B is fine"}}]}, {}
            score = 0 if "hard question" in prompt else 1
            return {"choices": [{"message": {"content": json.dumps({"score": score, "reason": "compared"})}}]}, {}
        raise AssertionError(body["model"])

    async def close(self):
        pass


@pytest.fixture
async def api(tmp_path):
    os.environ.update(POSTERRA_AUTH_INSECURE_DEV="true", POSTERRA_ENCRYPTION_KEY="k")
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/s.db")
    await db.create_schema()
    policy.set_engine(None)
    gw = FakeGateway()
    deps.set_adapters(deps.Adapters(gateway=gw, identity=None, kube=None, builder=None))
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        client.gw = gw
        yield client


async def seed(n=30, hard=2):
    t = datetime.now(UTC) - timedelta(hours=2)
    async with db.sessions()() as s:
        s.add_all(
            [
                db.ModelServer(id="claude", name="Anthropic", kind="cloud"),
                db.ProviderConfig(server_id="claude", provider="anthropic"),
                db.ModelServer(id="oai", name="OpenAI", kind="cloud"),
                db.ProviderConfig(server_id="oai", provider="openai"),
                db.ModelServer(id="spark", name="DGX Spark", kind="ollama"),
                db.Model(id="m-cloud", server_id="claude", source="claude-x", served_name="claude-x"),
                db.Model(id="m-oai", server_id="oai", source="gpt-x", served_name="gpt-x"),
                db.Model(id="m-local", server_id="spark", source="qwen3:8b", served_name="qwen3:8b"),
                db.Alias(name="agent-cloud", model_ids=["m-cloud"]),
                db.Alias(name="agent-local", model_ids=["m-local"]),
                db.Alias(name="judge", model_ids=["m-cloud"]),
                db.Alias(name="agent-openai", model_ids=["m-oai"]),
                db.Alias(name="embed", type="embedding", model_ids=["m-local"]),
            ]
        )
        for i in range(n):
            q = "hard question" if i < hard else f"question {i}"
            s.add(
                db.PromptRecord(
                    record_id=f"r{i:03d}",
                    received_at=t + timedelta(minutes=i),
                    started_at=t,
                    ended_at=t + timedelta(milliseconds=900),
                    call_type="acompletion",
                    model_alias="agent-cloud",
                    provider="anthropic",
                    workspace="sales",
                    prompt=[{"role": "user", "content": q}],
                    response=f"cloud answer to {q}",
                    completion_tokens=50,
                    cost=0.01,
                )
            )
        s.add(db.PromptRecord(record_id="other", model_alias="agent-local", call_type="acompletion", prompt=[]))
        await s.commit()


async def test_shadow_test_judge_savings_and_route_change(api):
    await seed()
    body = {"source_alias": "agent-cloud", "candidate_alias": "agent-local", "judge_alias": "judge", "sample_rate": 1}

    # Guard rails: data never goes somewhere new, chat aliases only
    for bad, why in (
        ({"candidate_alias": "agent-openai"}, "openai"),
        ({"candidate_alias": "agent-cloud"}, "different alias"),
        ({"judge_alias": "agent-openai"}, "judge can't be used"),
        ({"source_alias": "agent-local", "candidate_alias": "agent-cloud"}, "doesn't"),
        ({"candidate_alias": "embed"}, "isn't a chat alias"),
    ):
        r = await api.post("/api/savings/tests", json={**body, **bad}, headers=ADMIN)
        assert r.status_code == 400 and why in r.text, (bad, r.text)

    r = await api.post("/api/savings/tests", json=body, headers=ADMIN)
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["name"] == "agent-cloud → agent-local" and t["results"]["recommendation"] == "waiting"

    # Twenty calls per run; the second run finishes the backlog
    r = await api.post(f"/api/savings/tests/{t['id']}/run", headers=ADMIN)
    assert r.json()["ran"] == 20 and r.json()["results"]["quality"] == 0.9  # 18 of 20 as good
    r = await api.post(f"/api/savings/tests/{t['id']}/run", headers=ADMIN)
    assert r.json()["ran"] == 10
    res = r.json()["results"]
    assert (res["samples"], res["scored"], res["errors"]) == (30, 30, 0)
    assert res["quality"] == round(28 / 30, 3) and res["verdicts"] == {
        "better_or_same": 28,
        "acceptable": 0,
        "worse": 2,
    }
    assert res["avg_cost_current"] == 0.01 and res["avg_cost_candidate"] == 0.0001  # 100 tokens at $1/M local
    assert res["monthly_calls"] == 30 and res["projected_monthly_saving"] == round(30 * (0.01 - 0.0001), 2)
    assert res["recommendation"] == "switch" and res["p50_ms_current"] == 900
    # Candidate replays carry the original messages and the shadow tag
    replay = next(c for c in api.gw.calls if c["model"] == "agent-local")
    assert replay["messages"] == [{"role": "user", "content": "hard question"}]

    d = (await api.get(f"/api/savings/tests/{t['id']}", headers=ADMIN)).json()
    worst = [x for x in d["samples"] if x["verdict"] == "worse"]
    assert {x["record_id"] for x in worst} == {"r000", "r001"} and worst[0]["candidate_answer"].startswith("local:")
    o = (await api.get("/api/savings", headers=ADMIN)).json()
    assert o["totals"]["projected_monthly_saving"] == res["projected_monthly_saving"]
    assert {a["name"]: a["location"] for a in o["aliases"]}["agent-local"] == "local"

    # One-click switch, with the old models kept as a fallback, and undo
    r = await api.post(f"/api/savings/tests/{t['id']}/apply", json={}, headers=ADMIN)
    assert r.status_code == 200, r.text
    async with db.sessions()() as s:
        src, prev = await s.get(db.Alias, "agent-cloud"), await s.get(db.Alias, "agent-cloud-previous")
        assert src.model_ids == ["m-local"] and src.fallbacks == ["agent-cloud-previous"]
        assert prev.model_ids == ["m-cloud"]
    assert {"agent-cloud": ["agent-cloud-previous"]} in api.gw.fallbacks
    assert (await api.delete(f"/api/savings/tests/{t['id']}", headers=ADMIN)).status_code == 409
    r = await api.post(f"/api/savings/tests/{t['id']}/undo", headers=ADMIN)
    assert r.status_code == 200 and r.json()["applied_at"] is None
    async with db.sessions()() as s:
        assert (await s.get(db.Alias, "agent-cloud")).model_ids == ["m-cloud"]
        assert await s.get(db.Alias, "agent-cloud-previous") is None
    audit = {e["action"] for e in (await api.get("/api/audit?action=savings.", headers=ADMIN)).json()}
    assert audit >= {"savings.test.create", "savings.apply", "savings.undo"}


async def test_not_recommended_needs_anyway_and_judge_errors(api):
    await seed(n=20, hard=10)
    r = await api.post(
        "/api/savings/tests",
        json={
            "source_alias": "agent-cloud",
            "candidate_alias": "agent-local",
            "judge_alias": "judge",
            "sample_rate": 1,
        },
        headers=ADMIN,
    )
    t = r.json()
    await api.post(f"/api/savings/tests/{t['id']}/run", headers=ADMIN)
    res = (await api.get(f"/api/savings/tests/{t['id']}", headers=ADMIN)).json()["results"]
    assert res["quality"] == 0.5 and res["recommendation"] == "keep"
    r = await api.post(f"/api/savings/tests/{t['id']}/apply", json={}, headers=ADMIN)
    assert r.status_code == 409 and "doesn't recommend" in r.text
    r = await api.post(f"/api/savings/tests/{t['id']}/apply", json={"anyway": True}, headers=ADMIN)
    assert r.status_code == 200
    # Pause and resume
    r = await api.post(f"/api/savings/tests/{t['id']}/status", json={"status": "running"}, headers=ADMIN)
    assert r.json()["status"] == "running"
    r = await api.post(f"/api/savings/tests/{t['id']}/status", json={"status": "paused"}, headers=ADMIN)
    assert (await api.post(f"/api/savings/tests/{t['id']}/run", headers=ADMIN)).status_code == 409

    # A judge that doesn't answer in JSON gives an error sample, not a score
    async with db.sessions()() as s:
        rec = db.PromptRecord(
            record_id="g1",
            call_type="acompletion",
            model_alias="agent-cloud",
            prompt=[{"role": "user", "content": "garbled"}],
        )
        test = await s.get(db.ShadowTest, t["id"])
        sample = await shadow.run_one(s, test, rec)
    assert sample.verdict == "error" and "JSON" in sample.error and sample.score is None


def test_parsing_and_sampling():
    assert shadow.parse_verdict('Sure: {"score": 0.5, "reason": "close"}') == (0.5, "close")
    with pytest.raises(ValueError):
        shadow.parse_verdict('{"score": 3}')
    assert shadow.verdict_of(1) == "better_or_same" and shadow.verdict_of(0.5) == "acceptable"
    picked = sum(shadow.sampled(f"r{i}", "t1", 0.1) for i in range(5000))
    assert 380 < picked < 620 and shadow.sampled("r1", "t1", 0.1) == shadow.sampled("r1", "t1", 0.1)
