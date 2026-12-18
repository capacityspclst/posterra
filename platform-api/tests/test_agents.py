"""Publishing agents, with and without a reviewer's approval first."""

import httpx
import jwt
import pytest

from posterra_platform import config, db, deps

FLOW = "0f8e2b9c-1d2a-4c3b-9e8f-7a6b5c4d3e2f"


def headers(username, *roles, sub=None):
    claims = {"sub": sub or f"sub-{username}", "preferred_username": username, "realm_access": {"roles": list(roles)}}
    return {"Authorization": "Bearer " + jwt.encode(claims, "x" * 32, algorithm="HS256")}


ADMIN = headers("admin", "posterra-platform-admin")
BUILDER = headers("bo", "posterra-builder")
OTHER_BUILDER = headers("cy", "posterra-builder")
REVIEWER = headers("rae", "posterra-reviewer")
INTERNAL = {"X-Posterra-Internal-Token": "internal-secret"}


class FakeGateway:
    def __init__(self):
        self.keys = []

    async def ensure_team(self, team, name):
        return {}

    async def generate_key(self, body):
        self.keys.append(body)
        return {"key": f"sk-{len(self.keys)}", "token_id": f"tok-{len(self.keys)}"}

    async def key_info(self, key):
        return {"spend": 0.0}

    async def delete_keys(self, tokens):
        return {}

    async def close(self):
        pass


class FakeStudio:
    async def flow(self, token, flow_id):
        return {
            "id": flow_id,
            "name": "Expense helper",
            "description": "Answers questions about the expense policy.",
            "data": {
                "nodes": [
                    {
                        "id": "input",
                        "type": "genericNode",
                        "data": {"type": "ChatInput", "node": {"display_name": "Chat Input"}},
                    },
                    {
                        "type": "genericNode",
                        "data": {"type": "PosterraModel", "node": {"display_name": "Posterra Model"}},
                    },
                    {"type": "noteNode", "data": {"node": {"description": "a sticky note"}}},
                ]
            },
        }

    async def create_api_key(self, token, name):
        return "studio-key"

    async def close(self):
        pass


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTERRA_AUTH_INSECURE_DEV", "true")
    monkeypatch.setenv("POSTERRA_ENCRYPTION_KEY", "k")
    monkeypatch.setenv("POSTERRA_INTERNAL_TOKEN", "internal-secret")
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/a.db")
    await db.create_schema()
    async with db.sessions()() as s:
        s.add(db.Alias(name="agent-default", type="chat", model_ids=["m1"]))
        await s.commit()
    gw = FakeGateway()
    deps.set_adapters(deps.Adapters(gateway=gw, identity=None, kube=None, builder=FakeStudio()))  # type: ignore[arg-type]
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        client.gw = gw
        yield client
    monkeypatch.undo()
    config.get_settings.cache_clear()


async def publish(api, who=BUILDER):
    return await api.post(f"/api/agents/{FLOW}/publish", json={"create_api_key": True}, headers=who)


async def review_revision(api):
    response = await api.get("/api/agents/reviews", headers=REVIEWER)
    assert response.status_code == 200
    return next(item["revision"] for item in response.json()["pending"] if item["flow_id"] == FLOW)


async def test_publish_without_approvals(api):
    r = await publish(api)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["status"] == "published" and a["api_key"] == "studio-key" and a["models"] == ["agent-default"]
    assert len(api.gw.keys) == 1
    async with db.sessions()() as session:
        agent = await session.get(db.Agent, FLOW)
        assert agent.workflow == {
            "nodes": [{"id": "0", "label": "Chat Input", "kind": "step", "alias": ""}],
            "edges": [],
        }
    g = (await api.get(f"/internal/agents/{FLOW}/gateway", headers=INTERNAL)).json()
    assert g["published"] and g["key"] == "sk-1"


async def test_review_before_first_publish(api):
    # Only admins can turn approvals on; reviewers can see the queue
    assert (await api.put("/api/agents/approval", json={"required": True}, headers=REVIEWER)).status_code == 403
    assert (await api.put("/api/agents/approval", json={"required": True}, headers=ADMIN)).status_code == 200
    assert (await api.get("/api/agents/reviews", headers=BUILDER)).status_code == 403

    status_path = f"/api/agents/{FLOW}"
    assert (await api.get(status_path, headers=BUILDER)).json()["review_required"]
    assert not (await api.get(status_path, headers=ADMIN)).json()["review_required"]

    # A builder's publish becomes a request: no key, no endpoint key, not callable
    r = await publish(api)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending" and r.json()["api_key"] == "" and "sent for review" in r.json()["message"]
    assert api.gw.keys == []
    [own] = (await api.get("/api/agents?mine=true", headers=BUILDER)).json()
    assert own["flow_id"] == FLOW and own["status"] == "pending"
    assert (await api.get("/api/agents?mine=true", headers=ADMIN)).json() == []
    assert (await api.get("/api/agents?mine=true", headers=OTHER_BUILDER)).json() == []
    g = (await api.get(f"/internal/agents/{FLOW}/gateway", headers=INTERNAL)).json()
    assert not g["published"]
    assert (await api.post(f"/internal/agents/{FLOW}/run", json={"input": "hi"}, headers=INTERNAL)).status_code == 404

    # Asking again doesn't start a second review
    assert "still waiting" in (await publish(api)).json()["message"]

    q = (await api.get("/api/agents/reviews", headers=REVIEWER)).json()
    assert q["required"] and not q["can_change"]
    [p] = q["pending"]
    assert p["name"] == "Expense helper" and p["owner"] == "bo"
    assert p["components"] == ["Chat Input", "Posterra Model"] and p["component_count"] == 2
    assert p["description"].startswith("Answers questions") and p["would_get"]["models"] == ["agent-default"]

    # Not your own; a rejection needs a reason
    own = headers("bo", "posterra-builder", "posterra-reviewer")
    assert (await api.post(f"/api/agents/{FLOW}/approve", json={}, headers=own)).status_code == 403
    assert (await api.post(f"/api/agents/{FLOW}/reject", json={"note": " "}, headers=REVIEWER)).status_code == 400

    r = await api.post(
        f"/api/agents/{FLOW}/reject",
        json={"note": "Say which policy pages it reads.", "revision": p["revision"]},
        headers=REVIEWER,
    )
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    mine = (await api.get(f"/api/agents/{FLOW}", headers=BUILDER)).json()
    assert mine["status"] == "rejected" and mine["review_note"] == "Say which policy pages it reads."
    assert (await api.post(f"/api/agents/{FLOW}/approve", json={}, headers=REVIEWER)).status_code == 404

    # Fixed and sent again: back in the queue, then approved
    assert (await publish(api)).json()["status"] == "pending"
    assert (await api.get(f"/api/agents/{FLOW}", headers=BUILDER)).json()["review_note"] == ""
    r = await api.post(
        f"/api/agents/{FLOW}/approve", json={"note": "Fine", "revision": await review_revision(api)}, headers=REVIEWER
    )
    assert r.json()["status"] == "approved" and r.json()["reviewed_by"] == "rae"
    assert api.gw.keys == []

    # The owner publishes: now it gets its key
    r = await publish(api)
    assert r.json()["status"] == "published" and r.json()["api_key"] == "studio-key"
    assert len(api.gw.keys) == 1

    # Republishing a live agent needs no new review
    assert (await publish(api)).json()["status"] == "published"

    decided = (await api.get("/api/agents/reviews", headers=ADMIN)).json()
    assert decided["can_change"] and decided["pending"] == []
    assert [d["reviewed_by"] for d in decided["decided"]] == ["rae"]

    actions = [e["action"] for e in (await api.get("/api/audit?action=agents.", headers=ADMIN)).json()]
    for a in (
        "agents.review_requested",
        "agents.reject",
        "agents.approve",
        "agents.publish",
        "agents.approval_setting",
    ):
        assert a in actions


async def test_admins_skip_review_and_requests_can_be_withdrawn(api):
    await api.put("/api/agents/approval", json={"required": True}, headers=ADMIN)
    assert (await publish(api, ADMIN)).json()["status"] == "published"
    await api.post(f"/api/agents/{FLOW}/retire", headers=ADMIN)

    # Retired and published again by a builder: reviewed again
    assert (await publish(api, OTHER_BUILDER)).json()["status"] == "pending"
    assert (await api.post(f"/api/agents/{FLOW}/retire", headers=BUILDER)).status_code == 403
    assert (await api.post(f"/api/agents/{FLOW}/retire", headers=OTHER_BUILDER)).json() == {"withdrawn": FLOW}
    assert (await api.get("/api/agents/reviews", headers=ADMIN)).json()["pending"] == []

    # Turned off again: builders publish straight away
    await api.put("/api/agents/approval", json={"required": False}, headers=ADMIN)
    assert (await publish(api)).json()["status"] == "published"


async def test_reviewers_see_reviewer_flag(api):
    me = (await api.get("/api/me", headers=REVIEWER)).json()
    assert me["is_reviewer"] and not me["is_admin"]
    assert not (await api.get("/api/me", headers=BUILDER)).json()["is_reviewer"]


async def test_first_publish_requires_review_of_the_current_flow(api, monkeypatch):
    assert (await api.put("/api/agents/approval", json={"required": True}, headers=ADMIN)).status_code == 200
    pending = await publish(api)
    assert pending.status_code == 200 and pending.json()["status"] == "pending"
    revision = await review_revision(api)
    assert revision
    path = f"/api/agents/{FLOW}/approve"
    assert (await api.post(path, json={}, headers=REVIEWER)).status_code == 409
    approved = await api.post(path, json={"note": "Approved draft", "revision": revision}, headers=REVIEWER)
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    assert not (await api.get(f"/api/agents/{FLOW}", headers=BUILDER)).json()["review_required"]

    original_flow = FakeStudio.flow

    async def edited_flow(self, token, flow_id):
        flow = await original_flow(self, token, flow_id)
        flow["data"]["nodes"][1]["data"]["node"]["template"] = {"system_message": {"value": "Edit after review"}}
        return flow

    monkeypatch.setattr(FakeStudio, "flow", edited_flow)
    assert (await api.get(f"/api/agents/{FLOW}", headers=BUILDER)).json()["review_required"]
    result = await publish(api)
    assert result.status_code == 200 and result.json()["status"] == "pending"
    assert not result.json()["api_key"] and not api.gw.keys
    updated = await review_revision(api)
    assert updated != revision
    assert (await api.post(path, json={"revision": revision}, headers=REVIEWER)).status_code == 409
    rejected = await api.post(
        f"/api/agents/{FLOW}/reject",
        json={"revision": revision, "note": "Stale view"},
        headers=REVIEWER,
    )
    assert rejected.status_code == 409
    assert (await api.post(path, json={"revision": updated}, headers=REVIEWER)).status_code == 200
    assert (await publish(api)).json()["status"] == "published"
    assert len(api.gw.keys) == 1


async def test_older_review_without_revision_must_be_submitted_again(api):
    assert (await api.put("/api/agents/approval", json={"required": True}, headers=ADMIN)).status_code == 200
    pending = await publish(api)
    assert pending.status_code == 200 and pending.json()["status"] == "pending"
    async with db.sessions()() as session:
        entry = await session.get(db.Agent, FLOW)
        entry.status = "approved"
        entry.review = {"description": "Legacy review", "components": []}
        await session.commit()

    result = await publish(api)
    assert result.status_code == 200 and result.json()["status"] == "pending"
    assert await review_revision(api)
    assert not result.json()["api_key"] and not api.gw.keys
