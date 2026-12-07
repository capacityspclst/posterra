"""Agent inventory: discovery from Posterra's records, risk scores, the kill switch,
leaver detection through Workday and Entra ID, re-attestation and imports."""

import os
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

os.environ.update(
    LOOM_AUTH_INSECURE_DEV="true",
    LOOM_ENCRYPTION_KEY="test-encryption-key",
    LOOM_INTERNAL_TOKEN="test-internal",
    LOOM_CONNECTOR_HUB_URL="",
)

from loom_platform import config, db, deps, mock_saas  # noqa: E402
from loom_platform.connectors import hub  # noqa: E402
from loom_platform.inventory import service  # noqa: E402

M = "http://mock"
INTERNAL = {"X-Loom-Internal-Token": "test-internal"}


def auth(username="admin", roles=("loom-platform-admin",), groups=(), email=""):
    claims = {
        "sub": f"sub-{username}",
        "preferred_username": username,
        "email": email,
        "realm_access": {"roles": list(roles)},
        "groups": list(groups),
        "exp": 4102444800,
        "iss": "test",
    }
    return {"Authorization": f"Bearer {jwt.encode(claims, 'x' * 32, algorithm='HS256')}"}


ADMIN = auth()
GRAPH = {
    "tenant_id": "acme-tenant",
    "client_id": "loom-demo",
    "client_secret": "loom-demo-secret",
    "graph_url": f"{M}/graph",
    "login_url": f"{M}/entra",
}
WORKDAY = {
    "host": f"{M}/workday",
    "tenant": "acme",
    "client_id": "loom-demo",
    "client_secret": "loom-demo-secret",
    "refresh_token": "demo-refresh-token",
}


class FakeGateway:
    def __init__(self):
        self.blocked: dict[str, bool] = {}

    async def update_key(self, body):
        self.blocked[body["key"]] = body["blocked"]
        return {}

    async def close(self):
        pass


@pytest.fixture
async def api(tmp_path):
    os.environ["LOOM_CONNECTOR_SECRET_DIR"] = str(tmp_path)
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/i.db")
    await db.create_schema()
    gw = FakeGateway()
    deps.set_adapters(deps.Adapters(gateway=gw, identity=None, kube=None, builder=None))
    hub.set_transport(httpx.ASGITransport(app=mock_saas.app))
    hub._windows.clear()
    await mock_saas.reset()
    from loom_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://loom") as client:
        client.gw = gw
        yield client
    hub.set_transport(None)


async def seed(api):
    for body in (
        {
            "type": "microsoft-graph",
            "name": "Entra ID",
            "allow_write": True,
            "workspaces": ["it"],
            "enabled_actions": ["find_users", "add_group_member"],
            "settings": GRAPH,
        },
        {"type": "workday", "name": "Workday", "enabled_actions": ["find_workers"], "settings": WORKDAY},
    ):
        r = await api.post("/api/connections", json=body, headers=ADMIN)
        assert r.status_code == 201, r.text
    t = datetime.now(UTC)
    async with db.sessions()() as s:
        s.add_all(
            [
                db.Agent(flow_id="f-it", name="IT helper", owner="sam.rivera", workspace="it", key_token="tok-it"),
                db.Agent(
                    flow_id="f-sales",
                    name="Pipeline bot",
                    owner="drew.kim",
                    workspace="sales",
                    key_token="tok-sales",
                    budget_usd=200,
                ),
                db.ApiKey(
                    id="k1",
                    name="Website chatbot",
                    owner_type="service",
                    owner="website",
                    workspace="sales",
                    key_token="tok-web",
                    created_by="morgan.lee",
                    budget_usd=50,
                ),
                db.ApiKey(id="k2", name="Dana's key", owner_type="user", owner="dana", key_token="tok-dana"),
            ]
        )
        for i in range(20):
            s.add(
                db.PromptRecord(
                    record_id=f"r{i}",
                    received_at=t - timedelta(days=1),
                    agent_id="f-it" if i < 12 else "",
                    loom_key_id="k1" if i >= 12 else "",
                    provider="anthropic" if i < 12 else "ollama_chat",
                    model_alias="agent-default",
                    status="failed" if i in (0, 1, 2, 3) else "ok",
                    cost=60.0 if i < 12 else 0.01,
                )
            )
        await s.commit()


async def run_flow(api, flow_id, action="add_group_member", args=None):
    return await api.post(
        "/internal/connectors/entra-id/run",
        headers=INTERNAL,
        json={"action": action, "flow_id": flow_id, "args": args or {"group_id": "g-2003", "user": "u-1003"}},
    )


async def mcp_call(api, username, groups=("/workspaces/it",)):
    return await api.post(
        "/mcp/entra-id",
        headers=auth(username, ("loom-builder",), groups),
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "find_users", "arguments": {"query": "sam"}},
        },
    )


async def inventory(api):
    r = await api.get("/api/inventory", headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    return body, {a["id"]: a for a in body["agents"]}


async def test_inventory_risk_kill_switch_and_leavers(api):
    await seed(api)
    assert (await run_flow(api, "f-it")).status_code == 200
    r = await mcp_call(api, "sam")
    assert r.status_code == 200 and "result" in r.json(), r.text

    body, agents = await inventory(api)
    assert set(agents) == {"studio:f-it", "studio:f-sales", "key:k1", "mcp:sam"}  # not a person's own key
    assert body["summary"]["by_kind"] == {"studio": 2, "app": 1, "mcp": 1}
    it = agents["studio:f-it"]
    reasons = " | ".join(x["reason"] for x in it["risk_reasons"])
    assert "Changed data 1 time" in reasons and "entra-id.add_group_member" in reasons
    assert "Sends data to cloud models (anthropic)" in reasons
    assert "Spent $720" in reasons and "No spending limit" in reasons and "failed" in reasons
    assert it["risk_level"] == "high" and it["risk_score"] >= 60
    assert it["signals"]["model_calls"] == 12 and it["signals"]["actions"] == 1
    web = agents["key:k1"]
    assert web["owner"] == "morgan.lee" and web["risk_level"] == "low", web
    assert agents["mcp:sam"]["owner"] == "sam" and agents["mcp:sam"]["signals"]["actions"] == 1

    # Leavers: Workday and Entra ID agree that Drew has left
    hr = [s["id"] for s in body["hr_sources"]]
    assert sorted(hr) == ["entra-id", "workday"]
    r = await api.put(
        "/api/inventory/settings",
        json={"hr_connections": hr, "owner_domain": "acme.example", "attest_days": 90},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    r = await api.post("/api/inventory/check-leavers", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert (r.json()["left"], r.json()["frozen"]) == (1, 1), r.json()
    _, agents = await inventory(api)
    bot = agents["studio:f-sales"]
    assert bot["owner_status"] == "left" and bot["state"] == "frozen"
    assert any("has left" in x["reason"] for x in bot["risk_reasons"])
    assert agents["studio:f-it"]["owner_status"] == "active"
    assert agents["mcp:sam"]["owner_status"] == "not_found"  # sam@acme.example isn't in HR
    assert api.gw.blocked == {"tok-sales": True}
    r = await run_flow(api, "f-sales", "find_users", {"query": "sam"})
    assert r.status_code == 403 and "frozen because its owner has left" in r.json()["detail"]

    # A new owner unfreezes it
    r = await api.put("/api/inventory/studio:f-sales", json={"owner": "morgan.lee"}, headers=ADMIN)
    assert r.json()["state"] == "active" and r.json()["owner_status"] == "unknown"
    assert api.gw.blocked["tok-sales"] is False

    # Kill switch: gateway key blocked and Connector Hub actions refused, until restored
    r = await api.post("/api/inventory/studio:f-it/kill", json={"reason": "Investigating"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["keys_blocked"] == 1
    assert api.gw.blocked["tok-it"] is True
    r = await run_flow(api, "f-it")
    assert r.status_code == 403 and "switched off" in r.json()["detail"]
    r = await api.post("/api/inventory/studio:f-it/restore", headers=ADMIN)
    assert r.json()["agent"]["state"] == "active" and api.gw.blocked["tok-it"] is False
    assert (await run_flow(api, "f-it", "find_users", {"query": "sam"})).status_code == 200

    r = await api.post("/api/inventory/mcp:sam/kill", json={"reason": "Lost laptop"}, headers=ADMIN)
    assert r.json()["keys_blocked"] == 0
    assert "switched off" in (await mcp_call(api, "sam")).text
    r = await api.post("/api/inventory/key:k1/kill", json={"reason": "x"}, headers=ADMIN)
    assert api.gw.blocked["tok-web"] is True
    async with db.sessions()() as s:
        assert (await s.get(db.ApiKey, "k1")).status == "blocked"
    await api.post("/api/inventory/key:k1/restore", headers=ADMIN)
    async with db.sessions()() as s:
        assert (await s.get(db.ApiKey, "k1")).status == "active"

    audit = {e["action"] for e in (await api.get("/api/audit?action=inventory.", headers=ADMIN)).json()}
    assert audit >= {
        "inventory.settings",
        "inventory.leaver_check",
        "inventory.freeze",
        "inventory.unfreeze",
        "inventory.update",
        "inventory.kill",
        "inventory.restore",
    }


async def test_attestation_and_import(api):
    await seed(api)
    morgan = auth("morgan.lee", ("loom-builder",))
    mine = (await api.get("/api/inventory/mine", headers=morgan)).json()
    assert [a["id"] for a in mine] == ["key:k1"]
    assert not mine[0]["attestation_overdue"]

    # Overdue after a quarter
    async with db.sessions()() as s:
        row = await s.get(db.InventoryAgent, "key:k1")
        row.first_seen = datetime.now(UTC) - timedelta(days=100)
        await s.commit()
    a = (await api.get("/api/inventory/key:k1", headers=morgan)).json()
    assert a["attestation_overdue"] and any("attestation overdue" in x["reason"] for x in a["risk_reasons"])
    assert (await api.get("/api/inventory/key:k1", headers=auth("bo", ("loom-builder",)))).status_code == 403
    r = await api.post("/api/inventory/key:k1/attest", json={"still_needed": True, "note": "Live site"}, headers=morgan)
    assert r.status_code == 200 and not r.json()["attestation_overdue"] and r.json()["attested_by"] == "morgan.lee"
    r = await api.post(
        "/api/inventory/key:k1/attest", json={"still_needed": True}, headers=auth("bo", ("loom-builder",))
    )
    assert r.status_code == 403
    # "No longer needed" switches it off
    r = await api.post("/api/inventory/key:k1/attest", json={"still_needed": False}, headers=morgan)
    assert r.json()["killed"] and api.gw.blocked["tok-web"] is True

    # Import Copilot Studio agents from a CSV export
    csv_text = (
        "botid,name,owner,environment,model,writes_to,data_classes\n"
        "b-1,HR policy bot,casey.okafor@acme.example,Prod,gpt-4o,,HR records\n"
        'b-2,Invoice helper,,Finance,gpt-4o-mini,"SAP, SharePoint",financial records\n'
    )
    r = await api.post("/api/inventory/import", json={"platform": "copilot-studio", "csv": csv_text}, headers=ADMIN)
    assert r.json() == {"platform": "copilot-studio", "added": 2, "updated": 0, "retired": 0}, r.text
    _, agents = await inventory(api)
    hr_bot, invoices = agents["copilot-studio:b-1"], agents["copilot-studio:b-2"]
    assert hr_bot["owner"] == "casey.okafor@acme.example" and hr_bot["workspace"] == "Prod"
    assert any("HR records" in x["reason"] for x in hr_bot["risk_reasons"])
    assert any(x["reason"] == "No owner" for x in invoices["risk_reasons"])
    assert any("Can change data in SAP, SharePoint" in x["reason"] for x in invoices["risk_reasons"])
    r = await api.post(
        "/api/inventory/import",
        json={"platform": "copilot-studio", "agents": [{"id": "b-1", "name": "HR policy bot v2"}], "replace": True},
        headers=ADMIN,
    )
    assert r.json() == {"platform": "copilot-studio", "added": 0, "updated": 1, "retired": 1}
    r = await api.post("/api/inventory/copilot-studio:b-1/kill", json={"reason": "Shadow"}, headers=ADMIN)
    assert r.json()["outside_loom"] and r.json()["keys_blocked"] == 0
    assert (await api.delete("/api/inventory/copilot-studio:b-2", headers=ADMIN)).status_code == 200
    assert (await api.delete("/api/inventory/studio:f-it", headers=ADMIN)).status_code == 409
    r = await api.post("/api/inventory/import", json={"platform": "foundry", "agents": [{"name": "x"}]}, headers=ADMIN)
    assert r.status_code == 400 and "needs an id" in r.text
    assert (await api.get("/api/inventory", headers=morgan)).status_code == 403


def test_risk_levels():
    r = db.InventoryAgent(id="x", kind="other", name="x", owner="", status="active", first_seen=datetime.now(UTC))
    score, level, reasons = service.risk(r, service.Signals(), 90)
    assert (score, level) == (20, "low") and reasons[0]["reason"] == "No owner"
    s = service.Signals(writes={"crm.update": 3}, data={"customer records"}, providers={"openai"}, spend_usd=600)
    score, level, _ = service.risk(r, s, 90)
    assert (score, level) == (85, "high")  # 25 writes + 15 data + 10 cloud + 15 spend + 20 no owner
    assert service.owner_email("Sam", "acme.example") == "sam@acme.example"
    assert service.owner_email("a@b.c", "") == "a@b.c" and service.owner_email("sam", "") == ""


async def test_imported_agent_key_link_survives_import_and_rejects_user_keys(api):
    async with db.sessions()() as session:
        session.add_all(
            [
                db.ApiKey(
                    id="current-key", lineage_id="service-lineage", name="Worker", owner_type="service", owner="worker"
                ),
                db.ApiKey(id="user-key", name="Personal", owner_type="user", owner="dana"),
            ]
        )
        await session.commit()
    payload = {"platform": "other", "agents": [{"id": "worker", "name": "Worker", "environment": "Cloud"}]}
    assert (await api.post("/api/inventory/import", json=payload, headers=ADMIN)).status_code == 200
    path = "/api/inventory/other:worker"
    invalid = await api.put(path, json={"gateway_key_lineage": "user-key"}, headers=ADMIN)
    assert invalid.status_code == 400
    builder = auth("builder", ("loom-builder",))
    assert (await api.put(path, json={"gateway_key_lineage": "service-lineage"}, headers=builder)).status_code == 403

    linked = await api.put(path, json={"gateway_key_lineage": "service-lineage"}, headers=ADMIN)
    assert linked.status_code == 200
    assert linked.json()["imported"]["gateway_key_lineage"] == "service-lineage"
    assert (await api.post("/api/inventory/import", json=payload, headers=ADMIN)).status_code == 200
    record = (await api.get(path, headers=ADMIN)).json()
    assert record["imported"]["gateway_key_lineage"] == "service-lineage"
    unlinked = await api.put(path, json={"gateway_key_lineage": ""}, headers=ADMIN)
    assert unlinked.status_code == 200
    assert "gateway_key_lineage" not in unlinked.json()["imported"]


async def test_saved_workflow_uses_caller_access_and_excludes_settings(api, monkeypatch):
    flow_id = "10000000-0000-0000-0000-000000000000"
    agent_id = f"studio:{flow_id}"
    async with db.sessions()() as session:
        session.add(db.InventoryAgent(id=agent_id, name="Help desk", kind="studio"))
        session.add(db.Alias(name="agent-default"))
        await session.commit()

    class Builder:
        allowed = True
        calls = []

        async def flow(self, token, requested_id):
            self.calls.append((token, requested_id))
            if not self.allowed:
                return None
            return {"data": {
                "nodes": [
                    {"id": "model", "data": {
                        "type": "ext:loom:LoomModelComponent@extra",
                        "node": {"display_name": "Posterra Model", "template": {
                            "model_name": {"value": "agent-default"}, "api_key": {"value": "private-key"},
                        }},
                    }},
                    {"id": "agent", "data": {"type": "Agent", "node": {"display_name": "Triage"}}},
                    {"id": "note", "type": "noteNode", "data": {"type": "note", "text": "private note"}},
                ],
                "edges": [
                    {"source": "model", "target": "agent", "data": {
                        "sourceHandle": {"name": "model_output"}, "targetHandle": {"fieldName": "model"},
                    }},
                    {"source": "note", "target": "agent"},
                ],
            }}

    builder = Builder()
    monkeypatch.setattr(deps.adapters(), "builder", builder)
    path = f"/api/inventory/{agent_id}/workflow"
    assert (await api.get(path, headers=auth("builder", roles=()))).status_code == 403
    assert builder.calls == []
    response = await api.get(path, headers=ADMIN)
    assert response.status_code == 200, response.text
    assert builder.calls == [(ADMIN["Authorization"].split()[1], flow_id)]
    assert response.json() == {
        "nodes": [
            {"id": "0", "label": "Posterra Model", "kind": "model_binding", "alias": "agent-default"},
            {"id": "1", "label": "Triage", "kind": "model", "alias": "agent-default"},
        ],
        "edges": [{"source": "0", "target": "1", "label": "Model input"}],
    }
    builder.allowed = False
    assert (await api.get(path, headers=ADMIN)).status_code == 404
