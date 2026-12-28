"""Coding tools: developers request a key on My AI, a platform admin approves
it (with ServiceNow as the ITSM record when set), the developer collects it
once, and admins change its models and budget in place."""

import hashlib
from datetime import timedelta

import httpx
import jwt
import pytest

from posterra_platform import coding_keys, config, db, deps, mock_saas
from posterra_platform.connectors import hub


def headers(username, *roles, groups=(), email=""):
    claims = {
        "sub": f"sub-{username}",
        "preferred_username": username,
        "email": email,
        "name": username.replace(".", " ").title(),
        "realm_access": {"roles": list(roles)},
        "groups": list(groups),
    }
    return {"Authorization": "Bearer " + jwt.encode(claims, "x" * 32, algorithm="HS256")}


ADMIN = headers("admin", "posterra-platform-admin")
DEV = headers("Dana", "posterra-builder", groups=["/workspaces/payments"])
SAM = headers("sam.rivera", "posterra-builder", email="sam.rivera@acme.example")
VIEWER = headers("vic", "posterra-viewer")
LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
ASK = {"tool": "Cline", "purpose": "Refactoring the payments service", "models": ["agent-default"], "budget_usd": 40}


class FakeGateway:
    def __init__(self):
        self.made, self.deleted, self.updates = [], [], []

    async def ensure_team(self, team, name):
        return {}

    async def generate_key(self, body):
        key = f"sk-dev{len(self.made)}abcdefgh"
        self.made.append(body)
        return {"key": key, "token_id": hashlib.sha256(key.encode()).hexdigest()}

    async def delete_keys(self, tokens):
        self.deleted += tokens
        return {}

    async def update_key(self, body):
        self.updates.append(body)
        return {}

    async def key_info(self, key):
        return {}

    async def list_keys(self, *a, **k):
        return []

    async def close(self):
        pass


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTERRA_AUTH_INSECURE_DEV", "true")
    monkeypatch.setenv("POSTERRA_ENCRYPTION_KEY", "k")
    monkeypatch.setenv("POSTERRA_CONNECTOR_HUB_URL", "")
    monkeypatch.setenv("POSTERRA_CONNECTOR_SECRET_DIR", str(tmp_path / "secrets"))
    monkeypatch.setenv("POSTERRA_GATEWAY_PUBLIC_URL", "https://gateway.example.com")
    monkeypatch.setenv("POSTERRA_CONNECTORS_PUBLIC_URL", "https://connectors.example.com")
    monkeypatch.setenv("POSTERRA_DEV_KEY_BUDGET_USD", "25")
    (tmp_path / "secrets").mkdir()
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/c.db")
    await db.create_schema()
    async with db.sessions()() as s:
        s.add_all(
            [
                db.Alias(name="agent-default", type="chat", model_ids=["m1"]),
                db.Alias(name="agent-reasoning", type="chat", model_ids=["m2"]),
                db.Alias(name="embed-default", type="embedding", model_ids=["m3"]),
                db.Alias(name="hr-only", type="chat", model_ids=["m4"]),
            ]
        )
        await s.commit()
    gw = FakeGateway()
    deps.set_adapters(deps.Adapters(gateway=gw, identity=None, kube=None, builder=None))  # type: ignore[arg-type]
    hub.set_transport(httpx.ASGITransport(app=mock_saas.app))
    hub._windows.clear()
    await mock_saas.reset()
    monkeypatch.setattr(mock_saas, "SN_APPROVE_AFTER", 0)
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        client.gw = gw
        yield client
    hub.set_transport(None)
    monkeypatch.undo()
    config.get_settings.cache_clear()


async def servicenow(api, catalog_item=""):
    r = await api.post(
        "/api/connections",
        json={
            "type": "servicenow",
            "name": "ServiceNow",
            "settings": {
                "instance_url": "http://mock/servicenow",
                "auth": "basic",
                "username": "posterra.integration",
                "password": "demo-password",
            },
        },
        headers=ADMIN,
    )
    assert r.status_code == 201, r.text
    # Reads only: key requests don't need write actions turned on for agents.
    assert r.json()["allow_write"] is False
    r = await api.put(
        "/api/key-requests/itsm", json={"connection": "servicenow", "catalog_item": catalog_item}, headers=ADMIN
    )
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == ("catalog" if catalog_item else "incident")


def ritm(number):
    return next(r for r in mock_saas.DB["sc_req_item"] if r["number"] == number)


async def audit_actions(api):
    return [e["action"] for e in (await api.get("/api/audit?action=keys.", headers=ADMIN)).json()]


async def test_developers_request_and_admins_approve(api):
    assert (await api.get("/api/my-ai/coding-tools", headers=VIEWER)).status_code == 403
    info = (await api.get("/api/my-ai/coding-tools", headers=DEV)).json()
    assert info["key"] is None and info["request"] is None and info["itsm"]["kind"] == ""
    assert info["offered_models"] == ["agent-default", "agent-reasoning", "embed-default"]
    assert info["openai_base_url"] == "https://gateway.example.com/v1"
    assert info["mcp_url"] == "https://connectors.example.com/mcp"

    # No self-service: the old endpoint is gone
    assert (await api.post("/api/my-ai/coding-tools/key", headers=DEV)).status_code in (404, 405)

    bad = await api.post("/api/my-ai/coding-tools/requests", json={**ASK, "models": ["hr-only"]}, headers=DEV)
    assert bad.status_code == 400
    r = await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["status"] == "pending" and req["ticket"] == ""
    assert (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).status_code == 409
    assert api.gw.made == []  # nothing issued yet

    # Only admins see and decide requests
    assert (await api.get("/api/key-requests", headers=DEV)).status_code == 403
    assert (await api.post(f"/api/key-requests/{req['id']}/approve", json={}, headers=DEV)).status_code == 403
    queue = (await api.get("/api/key-requests", headers=ADMIN)).json()
    [p] = queue["pending"]
    assert p["requester"] == "dana" and p["can_approve"] and p["purpose"] == ASK["purpose"]

    # The admin widens the models and sets the budget while approving
    r = await api.post(
        f"/api/key-requests/{req['id']}/approve",
        json={"models": ["agent-default", "agent-reasoning"], "budget_usd": 50, "note": "Enjoy"},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    body = api.gw.made[0]
    assert body["user_id"] == "dana" and body["max_budget"] == 50
    assert body["models"] == ["agent-default", "agent-reasoning"] and "duration" in body

    # Dana collects it once
    mine = (await api.get("/api/my-ai/coding-tools", headers=DEV)).json()
    assert mine["request"]["status"] == "approved" and mine["key"]["status"] == "active"
    r = await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=DEV)
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    assert key == "sk-dev0abcdefgh" and r.json()["chat_models"] == ["agent-default", "agent-reasoning"]
    assert (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=DEV)).status_code == 410
    async with db.sessions()() as s:
        assert (await s.get(db.KeyRequest, req["id"])).sealed_key == ""
    other = await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=SAM)
    assert other.status_code == 404

    # The key signs Dana in to the Connector Hub's MCP server
    r = await api.post("/mcp", json=LIST_TOOLS, headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 200 and r.json()["result"]["tools"] == []

    # An admin changes the models and budget in place: same key, no new one
    [k] = [k for k in (await api.get("/api/keys", headers=ADMIN)).json()["keys"] if k.get("owner") == "dana"]
    r = await api.patch(f"/api/keys/{k['id']}", json={"models": ["agent-reasoning"], "budget_usd": 80}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert api.gw.updates[-1] == {
        "key": hashlib.sha256(key.encode()).hexdigest(),
        "models": ["agent-reasoning"],
        "max_budget": 80,
    }
    assert len(api.gw.made) == 1
    mine = (await api.get("/api/my-ai/coding-tools", headers=DEV)).json()
    assert mine["key"]["models"] == ["agent-reasoning"] and mine["key"]["budget_usd"] == 80
    assert mine["chat_models"] == ["agent-reasoning"] and mine["request"] is None
    assert (await api.post("/mcp", json=LIST_TOOLS, headers={"Authorization": f"Bearer {key}"})).status_code == 200

    # Revoked by its owner
    assert (await api.delete("/api/my-ai/coding-tools/key", headers=DEV)).json() == {"revoked": 1}
    assert (await api.post("/mcp", json=LIST_TOOLS, headers={"Authorization": f"Bearer {key}"})).status_code == 401

    actions = await audit_actions(api)
    for a in ("keys.request", "keys.request_approve", "keys.issue", "keys.collect", "keys.update", "keys.revoke"):
        assert a in actions, a


async def test_reject_withdraw_and_uncollected_keys(api):
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).json()
    assert (
        await api.post(f"/api/key-requests/{req['id']}/reject", json={"note": ""}, headers=ADMIN)
    ).status_code == 422
    r = await api.post(f"/api/key-requests/{req['id']}/reject", json={"note": "Use the team key"}, headers=ADMIN)
    assert r.status_code == 200
    mine = (await api.get("/api/my-ai/coding-tools", headers=DEV)).json()
    assert mine["request"]["status"] == "rejected" and mine["request"]["note"] == "Use the team key"
    assert (await api.post(f"/api/key-requests/{req['id']}/approve", json={}, headers=ADMIN)).status_code == 409

    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).json()
    assert (await api.delete(f"/api/my-ai/coding-tools/requests/{req['id']}", headers=SAM)).status_code == 404
    r = await api.delete(f"/api/my-ai/coding-tools/requests/{req['id']}", headers=DEV)
    assert r.json()["status"] == "cancelled"

    # Approved but never collected: the key is revoked when the window passes
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).json()
    assert (await api.post(f"/api/key-requests/{req['id']}/approve", json={}, headers=ADMIN)).status_code == 200
    assert api.gw.made[0]["max_budget"] == 25  # the installed default
    async with db.sessions()() as s:
        row = await s.get(db.KeyRequest, req["id"])
        row.collect_by = db.now() - timedelta(minutes=1)
        await s.commit()
    await coding_keys.poll_once()
    mine = (await api.get("/api/my-ai/coding-tools", headers=DEV)).json()
    assert mine["key"] is None and mine["request"]["status"] == "expired"
    assert len(api.gw.deleted) == 1
    assert (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=DEV)).status_code == 409
    actions = await audit_actions(api)
    assert {"keys.request_reject", "keys.request_cancel", "keys.request_expire"} <= set(actions)


async def test_servicenow_catalog_request_waits_for_its_approval(api):
    await servicenow(api, "posterra-ai-key")
    r = await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=SAM)
    assert r.status_code == 201, r.text
    req = r.json()
    assert (
        req["ticket"].startswith("RITM") and req["ticket_kind"] == "catalog" and "sc_req_item.do" in req["ticket_link"]
    )
    item = ritm(req["ticket"])
    assert item["requested_for"] == "sam.rivera" and item["approval"] == "requested"
    assert item["variables"]["posterra_request"] == req["id"] and "payments" in item["description"]

    [p] = (await api.get("/api/key-requests", headers=ADMIN)).json()["pending"]
    assert p["waiting_on_itsm"] and not p["can_approve"] and p["can_override"]
    r = await api.post(f"/api/key-requests/{req['id']}/approve", json={}, headers=ADMIN)
    assert r.status_code == 409 and "waiting for its approval" in r.json()["detail"]
    # A reason that's too short doesn't override
    r = await api.post(f"/api/key-requests/{req['id']}/approve", json={"override_reason": "ok"}, headers=ADMIN)
    assert r.status_code == 409 and "give a reason" in r.json()["detail"]

    item["approval"] = "approved"  # the approver in ServiceNow
    r = await api.post(f"/api/key-requests/{req['id']}/approve", json={}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert item["state"] == "3"  # closed complete
    notes = " ".join(n["text"] for n in item["work_notes"])
    assert "Approved in Posterra by admin" in notes and "sk-dev0abcdefgh" not in notes
    key = (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=SAM)).json()["key"]
    assert key == "sk-dev0abcdefgh"

    # Posterra called ServiceNow as itself, not through an agent's permissions
    calls = (await api.get("/api/connector-calls", headers=ADMIN)).json()
    assert {c["action"] for c in calls} >= {"order_item", "get_requested_item", "update_requested_item"}
    assert all(c["outcome"] == "ok" for c in calls)


async def test_admin_can_approve_ahead_of_servicenow_with_a_reason(api):
    await servicenow(api, "posterra-ai-key")
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=SAM)).json()
    item = ritm(req["ticket"])
    assert item["approval"] == "requested"
    # Only platform admins approve keys, override or not
    r = await api.post(
        f"/api/key-requests/{req['id']}/approve", json={"override_reason": "Urgent for the release"}, headers=DEV
    )
    assert r.status_code == 403
    r = await api.post(
        f"/api/key-requests/{req['id']}/approve",
        json={"override_reason": "ServiceNow approver is away; agreed with the team lead"},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    assert item["state"] == "3"  # Posterra closes the item as done
    notes = " ".join(n["text"] for n in item["work_notes"])
    assert "before " + req["ticket"] + " was approved in ServiceNow" in notes
    assert "approver is away" in notes and "sk-dev0abcdefgh" not in notes
    events = (await api.get("/api/audit?action=keys.request_override_itsm", headers=ADMIN)).json()
    assert len(events) == 1 and events[0]["detail"]["reason"].startswith("ServiceNow approver is away")
    key = (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=SAM)).json()["key"]
    assert key == "sk-dev0abcdefgh"


async def test_servicenow_rejection_closes_the_request(api):
    await servicenow(api, "posterra-ai-key")
    # Dana has no ServiceNow account: the item is ordered without requested_for
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).json()
    item = ritm(req["ticket"])
    assert item["requested_for"] == "" and "Dana" in item["description"]
    item["approval"] = "rejected"
    queue = (await api.get("/api/key-requests", headers=ADMIN)).json()
    assert queue["pending"] == [] and queue["recent"][0]["status"] == "rejected"
    assert queue["recent"][0]["decided_by"] == "ServiceNow"
    assert (await api.get("/api/my-ai/coding-tools", headers=DEV)).json()["request"]["status"] == "rejected"


async def test_incident_when_no_catalog_item(api):
    await servicenow(api)
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=SAM)).json()
    assert req["ticket"].startswith("INC") and req["ticket_kind"] == "incident"
    [p] = (await api.get("/api/key-requests", headers=ADMIN)).json()["pending"]
    assert p["can_approve"]
    r = await api.post(f"/api/key-requests/{req['id']}/reject", json={"note": "Not this quarter"}, headers=ADMIN)
    assert r.status_code == 200
    inc = next(i for i in mock_saas.DB["incident"] if i["number"] == req["ticket"])
    assert inc["state"] == "8" and any("Not this quarter" in n["text"] for n in inc["work_notes"])


async def test_broken_itsm_refuses_requests(api):
    await servicenow(api, "posterra-ai-key")
    async with db.sessions()() as s:
        (await s.get(db.Connection, "servicenow")).enabled = False
        await s.commit()
    r = await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)
    assert r.status_code == 503
    assert (await api.get("/api/key-requests", headers=ADMIN)).json()["itsm"]["problem"]


async def test_blocked_key_cant_request_and_unknown_keys_are_refused(api):
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).json()
    await api.post(f"/api/key-requests/{req['id']}/approve", json={}, headers=ADMIN)
    key = (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=DEV)).json()["key"]
    [k] = [k for k in (await api.get("/api/keys", headers=ADMIN)).json()["keys"] if k.get("owner") == "dana"]
    assert (await api.patch(f"/api/keys/{k['id']}", json={"blocked": True}, headers=ADMIN)).status_code == 200
    assert (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).status_code == 403
    blocked = {"Authorization": f"Bearer {key}"}
    assert (await api.post("/mcp", json=LIST_TOOLS, headers=blocked)).status_code == 401
    bad = {"Authorization": "Bearer sk-not-a-posterra-key"}
    assert (await api.post("/mcp", json=LIST_TOOLS, headers=bad)).status_code == 401


# ------------------------------------------------------------ Open in VS Code
VSCODE = {"X-Posterra-Client": "posterra-vscode/0.6.0"}


async def approved_request(api, who=DEV):
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=who)).json()
    assert (await api.post(f"/api/key-requests/{req['id']}/approve", json={}, headers=ADMIN)).status_code == 200
    return req


async def vscode_code(api, req, who=DEV):
    from urllib.parse import parse_qs, urlsplit

    r = await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/vscode", headers=who)
    assert r.status_code == 200, r.text
    link = urlsplit(r.json()["link"])
    assert (link.scheme, link.netloc, link.path) == ("vscode", "posterra.posterra-code", "/sign-in")
    q = parse_qs(link.query)
    assert q["gateway"] == ["https://gateway.example.com"] and r.json()["gateway_url"] == "https://gateway.example.com"
    assert q["user"] == ["dana"]  # Posterra Code shows it, and refuses a key that's someone else's
    return q["code"][0], r.json()


async def test_open_in_vscode_signs_posterra_code_in_without_the_key_in_the_link(api):
    req = await approved_request(api)
    # Only the requester can make the link
    assert (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/vscode", headers=SAM)).status_code == 404

    first, _ = await vscode_code(api, req)
    code, out = await vscode_code(api, req)
    assert len(code) >= 40 and code != first and "sk-" not in out["link"]
    async with db.sessions()() as s:
        row = await s.get(db.KeyRequest, req["id"])
        # Only a hash of the code is kept, and the key still waits to be collected
        assert row.signin_hash == hashlib.sha256(code.encode()).hexdigest() and code not in row.signin_hash
        assert row.status == "approved" and row.sealed_key
        assert timedelta(minutes=9) < coding_keys.aware(row.signin_expires) - db.now() <= timedelta(minutes=10)

    # A newer link replaces the older one
    assert (await api.post("/api/ide/sign-in", json={"code": first}, headers=VSCODE)).status_code == 410

    # Posterra Code swaps the code for the key at the gateway, with no other credential
    r = await api.post("/api/ide/sign-in", json={"code": code}, headers=VSCODE)
    assert r.status_code == 200, r.text
    assert r.json() == {"key": "sk-dev0abcdefgh", "gateway_url": "https://gateway.example.com", "user": "dana"}

    # That collected the key: once, and Posterra forgets it
    gone = await api.post("/api/ide/sign-in", json={"code": code}, headers=VSCODE)
    assert gone.status_code == 410 and "Open in VS Code again" in gone.json()["detail"]
    assert (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=DEV)).status_code == 410
    assert (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/vscode", headers=DEV)).status_code == 410
    async with db.sessions()() as s:
        row = await s.get(db.KeyRequest, req["id"])
        assert (row.status, row.sealed_key, row.signin_hash, row.signin_expires) == ("collected", "", "", None)
    mine = (await api.get("/api/my-ai/coding-tools", headers=DEV)).json()
    assert mine["request"] is None and mine["key"]["status"] == "active"
    r = await api.post("/mcp", json=LIST_TOOLS, headers={"Authorization": "Bearer sk-dev0abcdefgh"})
    assert r.status_code == 200

    entries = (await api.get("/api/audit?action=keys.", headers=ADMIN)).json()
    assert [e["action"] for e in entries].count("keys.vscode_link") == 2
    [collected] = [e for e in entries if e["action"] == "keys.collect"]
    assert collected["actor"] == "dana" and collected["detail"]["via"] == "vscode"
    assert collected["detail"]["client"] == "posterra-vscode"
    assert all(code not in str(e) and "sk-dev0" not in str(e) for e in entries)


async def test_open_in_vscode_codes_expire_and_follow_the_request(api):
    # Nothing to collect yet
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).json()
    assert (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/vscode", headers=DEV)).status_code == 409
    assert (await api.delete(f"/api/my-ai/coding-tools/requests/{req['id']}", headers=DEV)).status_code == 200

    req = await approved_request(api)
    code, _ = await vscode_code(api, req)
    # Not a code at all, or a wrong one
    assert (await api.post("/api/ide/sign-in", json={"code": "short"})).status_code == 422
    assert (await api.post("/api/ide/sign-in", json={"code": "x" * 43})).status_code == 410

    # A code stops working after its few minutes
    async with db.sessions()() as s:
        row = await s.get(db.KeyRequest, req["id"])
        row.signin_expires = db.now() - timedelta(seconds=1)
        await s.commit()
    assert (await api.post("/api/ide/sign-in", json={"code": code})).status_code == 410

    # ...and never outlives the time to collect the key
    async with db.sessions()() as s:
        row = await s.get(db.KeyRequest, req["id"])
        row.collect_by = db.now() + timedelta(minutes=3)
        await s.commit()
    code, out = await vscode_code(api, req)
    async with db.sessions()() as s:
        row = await s.get(db.KeyRequest, req["id"])
        assert coding_keys.aware(row.signin_expires) == coding_keys.aware(row.collect_by)

    # Showing the key in the console instead collects it, and the code with it
    assert (await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=DEV)).status_code == 200
    assert (await api.post("/api/ide/sign-in", json={"code": code})).status_code == 410

    # An approved key that expired uncollected can't be signed in with
    await api.delete("/api/my-ai/coding-tools/key", headers=DEV)
    req = await approved_request(api)
    code, _ = await vscode_code(api, req)
    async with db.sessions()() as s:
        row = await s.get(db.KeyRequest, req["id"])
        row.collect_by = db.now() - timedelta(minutes=1)
        await s.commit()
    await coding_keys.poll_once()
    assert (await api.post("/api/ide/sign-in", json={"code": code})).status_code == 410


# ------------------------------------------------------------ automatic approval
async def test_automatic_approval_for_chosen_groups_with_the_budget_per_person(api):
    queue = (await api.get("/api/key-requests", headers=ADMIN)).json()
    assert queue["auto"] == {"groups": [], "groups_seen": []}
    assert (await api.put("/api/key-requests/auto", json={"groups": ["payments"]}, headers=DEV)).status_code == 403
    bad = await api.put("/api/key-requests/auto", json={"groups": ["bad\x01name"]}, headers=ADMIN)
    assert bad.status_code == 400 and "isn't a group name" in bad.json()["detail"]

    # Off by default: Dana's request waits for an admin
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).json()
    assert req["status"] == "pending" and api.gw.made == []
    assert (await api.delete(f"/api/my-ai/coding-tools/requests/{req['id']}", headers=DEV)).status_code == 200
    assert (await api.get("/api/key-requests", headers=ADMIN)).json()["auto"]["groups_seen"] == ["workspaces/payments"]

    r = await api.put(
        "/api/key-requests/auto",
        json={"groups": ["/workspaces/payments", " workspaces/payments "], "budget_usd": 30, "budget_duration": "7d"},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    assert r.json()["groups"] == ["workspaces/payments"] and (r.json()["budget_usd"], r.json()["budget_duration"]) == (
        30,
        "7d",
    )
    mine = (await api.get("/api/my-ai/coding-tools", headers=DEV)).json()
    assert mine["auto"] == {"group": "workspaces/payments", "budget_usd": 30, "budget_duration": "7d"}
    assert (await api.get("/api/my-ai/coding-tools", headers=SAM)).json()["auto"]["group"] == ""

    # Asking for more than the budget per person still goes to an admin
    req = (await api.post("/api/my-ai/coding-tools/requests", json=ASK, headers=DEV)).json()
    assert req["status"] == "pending" and req["auto_group"] == "" and api.gw.made == []
    assert (await api.delete(f"/api/my-ai/coding-tools/requests/{req['id']}", headers=DEV)).status_code == 200

    # Within it, the key is issued at once, with the budget per person
    req = (await api.post("/api/my-ai/coding-tools/requests", json={**ASK, "budget_usd": 0}, headers=DEV)).json()
    assert (
        req["status"] == "approved" and req["auto_group"] == "workspaces/payments" and req["decided_by"] == "posterra"
    )
    [body] = api.gw.made
    assert body["user_id"] == "dana" and body["max_budget"] == 30 and body["budget_duration"] == "7d"
    assert body["models"] == ["agent-default"]
    r = await api.post(f"/api/my-ai/coding-tools/requests/{req['id']}/collect", headers=DEV)
    assert r.status_code == 200 and r.json()["key"] == "sk-dev0abcdefgh"
    entries = (await api.get("/api/audit?action=keys.", headers=ADMIN)).json()
    [issued] = [e for e in entries if e["action"] == "keys.issue"]
    assert issued["actor"] == "posterra" and issued["detail"]["automatic"] == "workspaces/payments"
    assert {"keys.auto_approve", "keys.person_budget", "keys.request_approve"} <= {e["action"] for e in entries}

    # A change to the key waits for an admin, and so does someone outside the groups
    [k] = [k for k in (await api.get("/api/keys", headers=ADMIN)).json()["keys"] if k.get("owner") == "dana"]
    change = {**ASK, "change_key_id": k["id"], "models": ["agent-reasoning"], "budget_usd": 0}
    req = (await api.post("/api/my-ai/coding-tools/requests", json=change, headers=DEV)).json()
    assert req["status"] == "pending" and req["change_request"]
    assert (await api.delete(f"/api/my-ai/coding-tools/requests/{req['id']}", headers=DEV)).status_code == 200
    req = (await api.post("/api/my-ai/coding-tools/requests", json={**ASK, "budget_usd": 0}, headers=SAM)).json()
    assert req["status"] == "pending"
    assert (await api.delete(f"/api/my-ai/coding-tools/requests/{req['id']}", headers=SAM)).status_code == 200

    # If the gateway can't create the key, the request waits for an admin instead
    async def down(body):
        from posterra_platform.adapters.litellm import GatewayError

        raise GatewayError("down")

    api.gw.generate_key = down
    req = await api.post("/api/my-ai/coding-tools/requests", json={**ASK, "budget_usd": 0}, headers=DEV)
    assert req.status_code == 201 and req.json()["status"] == "pending" and req.json()["auto_group"] == ""
    assert (await api.delete(f"/api/my-ai/coding-tools/requests/{req.json()['id']}", headers=DEV)).status_code == 200

    # Turned off again
    assert (await api.put("/api/key-requests/auto", json={"groups": []}, headers=ADMIN)).json()["groups"] == []
    assert (await api.get("/api/key-requests", headers=ADMIN)).json()["defaults"]["budget_usd"] == 30


async def test_automatic_approval_closes_the_servicenow_ticket(api):
    await servicenow(api, "posterra-ai-key")
    r = await api.put("/api/key-requests/auto", json={"groups": ["workspaces/payments"]}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["budget_usd"] == 25
    payments = headers("dana", "posterra-builder", groups=["/workspaces/payments"], email="dana@acme.example")
    req = (await api.post("/api/my-ai/coding-tools/requests", json={**ASK, "budget_usd": 10}, headers=payments)).json()
    assert req["status"] == "approved" and req["ticket"].startswith("RITM")
    item = ritm(req["ticket"])
    assert item["state"] == "3"  # Posterra closes it as done, without waiting for its approval
    notes = " ".join(n["text"] for n in item["work_notes"])
    assert "automatically for members of workspaces/payments" in notes and "sk-dev" not in notes
    # The installed budget per person, since nobody changed it
    assert api.gw.made[0]["max_budget"] == 25


async def test_automatic_approval_needs_a_budget_per_person(api, monkeypatch):
    # Installed with no budget limit (the chart's default)
    monkeypatch.setenv("POSTERRA_DEV_KEY_BUDGET_USD", "0")
    config.get_settings.cache_clear()
    r = await api.put("/api/key-requests/auto", json={"groups": ["workspaces/payments"]}, headers=ADMIN)
    assert r.status_code == 400 and "needs a budget per person" in r.json()["detail"]
    assert (await api.get("/api/key-requests", headers=ADMIN)).json()["auto"]["groups"] == []
    assert (await api.get("/api/my-ai/coding-tools", headers=DEV)).json()["auto"]["group"] == ""
    # Choosing the groups with a budget works, and keys start with it
    r = await api.put(
        "/api/key-requests/auto", json={"groups": ["workspaces/payments"], "budget_usd": 15}, headers=ADMIN
    )
    assert r.status_code == 200 and r.json()["budget_usd"] == 15
    req = (await api.post("/api/my-ai/coding-tools/requests", json={**ASK, "budget_usd": 0}, headers=DEV)).json()
    assert req["status"] == "approved" and api.gw.made[0]["max_budget"] == 15
