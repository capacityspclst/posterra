"""Compliance: controls rated from runtime evidence, notes for what Posterra can't
see, and signed evidence packs that never carry prompt content."""

import os
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from sqlalchemy import select

os.environ.update(
    POSTERRA_AUTH_INSECURE_DEV="true", POSTERRA_ENCRYPTION_KEY="test-encryption-key", POSTERRA_CONNECTOR_HUB_URL=""
)

from posterra_platform import config, db, deps, records  # noqa: E402
from posterra_platform.policy import service as policy  # noqa: E402


def auth(username="admin", roles=("posterra-platform-admin",)):
    claims = {"sub": f"sub-{username}", "preferred_username": username, "realm_access": {"roles": list(roles)}}
    return {"Authorization": f"Bearer {jwt.encode(claims, 'x' * 32, algorithm='HS256')}"}


ADMIN = auth()
OFFICER = auth("cora", ("posterra-compliance",))
BUILDER = auth("bo", ("posterra-builder",))
SECRET = "the quarterly numbers are confidential"


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.delenv("POSTERRA_DISCOVERY_RETENTION_DAYS", raising=False)
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/c.db")
    await db.create_schema()
    policy.set_engine(None)
    deps.set_adapters(deps.Adapters(gateway=None, identity=None, kube=None, builder=None))
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        yield client
    config.get_settings.cache_clear()


async def seed():
    t = datetime.now(UTC) - timedelta(days=2)
    events = [
        {
            "id": f"req-{i}",
            "call_type": "acompletion",
            "model_group": "agent-default",
            "model": "claude-x",
            "custom_llm_provider": "anthropic",
            "metadata": {"user_api_key_team_alias": "sales", "user_api_key_alias": "k"},
            "messages": [{"role": "user", "content": SECRET}],
            "response": {"choices": [{"message": {"content": "ok"}}]},
            "startTime": t.isoformat(),
            "endTime": t.isoformat(),
            "response_cost": 0.02,
        }
        for i in range(5)
    ]
    async with db.sessions()() as s:
        await records.append(s, events)
        s.add_all(
            [
                db.Agent(
                    flow_id="f-1", name="Help desk", owner="sam", workspace="it", key_token="tok-1", budget_usd=50
                ),
                db.Agent(flow_id="f-2", name="Orphan bot", owner="", workspace="it", key_token="tok-2"),
                db.Policy(
                    id="no-pii",
                    name="No PII to cloud",
                    rego="package posterra",
                    mode="enforce",
                    version=2,
                    points=["gateway", "connector"],
                    last_replay={"status": "done", "days": 30},
                    published_by="admin",
                    published_at=t,
                ),
                db.PolicyDecision(policy_id="no-pii", mode="enforce", action="deny", point="gateway", at=t),
                db.AlertEvent(
                    name="PosterraSpendSpike", status="firing", severity="critical", summary="Spend up", at=t
                ),
                db.Connection(id="c1", name="ServiceNow", type="servicenow", allow_write=True, rate_limit=0),
                db.AuditEvent(actor="admin", action="policy.publish", target="no-pii", at=t),
            ]
        )
        await s.commit()


def control(body, fw, cid):
    f = next(f for f in body["frameworks"] if f["id"] == fw)
    return next(c for c in f["controls"] if c["id"] == cid)


async def test_controls_rated_from_runtime_evidence(api):
    await seed()
    assert (await api.get("/api/compliance", headers=BUILDER)).status_code == 403
    assert (await api.get("/api/compliance", headers=OFFICER)).status_code == 200
    r = await api.get("/api/compliance?days=30", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [f["id"] for f in body["frameworks"]] == ["eu-ai-act", "iso-42001", "nist-ai-rmf"]
    ev = body["evidence"]
    assert ev["record"]["in_period"] == 5 and ev["inventory"]["total"] == 2 and ev["inventory"]["no_owner"] == 1
    assert ev["policies"]["blocked"] == 1 and ev["incidents"]["critical"] == 1

    logging = control(body, "eu-ai-act", "art-12")
    assert logging["status"] == "met" and "5 model calls" in logging["findings"][0]
    assert control(body, "eu-ai-act", "art-26")["status"] == "met"  # 365 days by default
    assert control(body, "eu-ai-act", "art-4")["status"] == "manual"
    oversight = control(body, "eu-ai-act", "art-14")
    assert oversight["status"] == "partial" and any("no current owner" in f for f in oversight["findings"])
    assert control(body, "iso-42001", "a2")["status"] == "met"  # enforced and replayed
    data = control(body, "iso-42001", "a7")
    assert data["status"] == "partial" and any("no rate limit" in f for f in data["findings"])
    assert control(body, "nist-ai-rmf", "measure-2")["status"] == "gap"  # no shadow tests
    incidents = control(body, "nist-ai-rmf", "manage-4")
    assert incidents["status"] == "partial" and "1 alert fired" in incidents["findings"][0]
    assert sum(body["frameworks"][0]["summary"].values()) == 10
    # Two Studio agents, each with its own key, and nothing wrong with either
    access = control(body, "eu-ai-act", "art-15-access")
    assert access["status"] == "met" and "2 Studio agents with their own key" in access["findings"][0]

    assert (await api.get("/api/compliance?days=0", headers=ADMIN)).status_code == 400


async def test_short_retention_is_a_gap(api, monkeypatch):
    monkeypatch.setenv("POSTERRA_DISCOVERY_RETENTION_DAYS", "30")
    config.get_settings.cache_clear()
    r = await api.get("/api/compliance", headers=ADMIN)
    c = control(r.json(), "eu-ai-act", "art-26")
    assert c["status"] == "gap" and any("six months" in f for f in c["findings"])


async def test_notes_attest_what_posterra_cant_see(api):
    url = "/api/compliance/frameworks/eu-ai-act/controls/art-4/note"
    r = await api.put(url, json={"text": "LMS course AI-101, 94% completion"}, headers=OFFICER)
    assert r.status_code == 200 and r.json()["note"]["by"] == "cora"
    body = (await api.get("/api/compliance", headers=ADMIN)).json()
    c = control(body, "eu-ai-act", "art-4")
    assert c["status"] == "attested" and c["note"]["text"].startswith("LMS course")
    # A note on a computed control doesn't change its rating, except to lift the needs-note cap
    await api.put("/api/compliance/frameworks/eu-ai-act/controls/art-4/note", json={"text": ""}, headers=ADMIN)
    body = (await api.get("/api/compliance", headers=ADMIN)).json()
    assert control(body, "eu-ai-act", "art-4")["status"] == "manual"
    assert (
        await api.put("/api/compliance/frameworks/eu-ai-act/controls/nope/note", json={}, headers=ADMIN)
    ).status_code == 404
    assert (await api.put("/api/compliance/frameworks/sox/controls/x/note", json={}, headers=ADMIN)).status_code == 404


async def test_signed_pack_download_and_verify(api):
    await seed()
    r = await api.post("/api/compliance/packs", json={"framework": "iso-42001", "days": 30}, headers=ADMIN)
    assert r.status_code == 201, r.text
    pack = r.json()
    assert len(pack["sha256"]) == 64 and len(pack["signature"]) == 64
    content = pack["content"]
    assert content["framework"]["id"] == "iso-42001" and len(content["controls"]) == 10
    assert content["evidence"]["record"]["chain"]["ok"] and content["evidence"]["record"]["chain"]["checked"] == 5

    r = await api.get(f"/api/compliance/packs/{pack['id']}/download?format=html", headers=ADMIN)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "ISO/IEC 42001" in r.text and "A.7: Data for AI systems" in r.text and pack["sha256"] in r.text
    assert SECRET not in r.text

    r = await api.get(f"/api/compliance/packs/{pack['id']}/download?format=json", headers=ADMIN)
    file = r.json()
    assert SECRET not in r.text
    r = await api.post("/api/compliance/packs/verify", json=file, headers=OFFICER)
    assert r.json() == {"content_ok": True, "signature_ok": True, "on_record": True, "ok": True}

    file["content"]["controls"][1]["findings"] = ["Every agent has an owner."]
    r = await api.post("/api/compliance/packs/verify", json=file, headers=ADMIN)
    assert r.json()["ok"] is False and r.json()["content_ok"] is False

    listed = (await api.get("/api/compliance/packs", headers=ADMIN)).json()
    assert [p["id"] for p in listed] == [pack["id"]]
    assert (await api.get("/api/compliance", headers=ADMIN)).json()["packs"][0]["id"] == pack["id"]
    assert (await api.post("/api/compliance/packs", json={"framework": "sox"}, headers=ADMIN)).status_code == 404

    r = await api.delete(f"/api/compliance/packs/{pack['id']}", headers=ADMIN)
    assert r.status_code == 200
    async with db.sessions()() as s:
        actions = {e.action for e in (await s.scalars(select(db.AuditEvent))).all()}
    assert {"compliance.pack", "compliance.download", "compliance.verify", "compliance.pack.delete"} <= actions
