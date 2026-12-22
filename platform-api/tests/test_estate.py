"""AI estate: Entra ID scan, log import, decisions, onboarding and blocking.

Entra ID is the mock SaaS (enterprise apps, consent grants, sign-ins);
LiteLLM is the fake from the key management tests.
"""

import os

import httpx
import pytest

os.environ.update(
    POSTERRA_AUTH_INSECURE_DEV="true",
    POSTERRA_ENCRYPTION_KEY="test-encryption-key",
    POSTERRA_INTERNAL_TOKEN="test-internal",
    POSTERRA_CONNECTOR_HUB_URL="",
)

from test_connectors import ADMIN, GRAPH, token  # noqa: E402
from test_providers_keys import FakeIdentity, FakeLiteLLM  # noqa: E402

from posterra_platform import config, db, deps, mock_saas  # noqa: E402
from posterra_platform.adapters.litellm import LiteLLM  # noqa: E402
from posterra_platform.connectors import hub, msgraph  # noqa: E402
from posterra_platform.estate import catalog, logs  # noqa: E402

BUILDER = {"Authorization": f"Bearer {token('bo', roles=('posterra-builder',))}"}


@pytest.fixture
async def api(tmp_path):
    os.environ["POSTERRA_CONNECTOR_SECRET_DIR"] = str(tmp_path)
    os.environ["POSTERRA_GATEWAY_PUBLIC_URL"] = "https://gateway.acme.example"
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/e.db")
    await db.create_schema()
    fake = FakeLiteLLM()
    gw = LiteLLM("http://litellm", "master", transport=httpx.MockTransport(fake.handler))
    deps.set_adapters(deps.Adapters(gateway=gw, identity=FakeIdentity(), kube=None, builder=None))  # type: ignore[arg-type]
    hub.set_transport(httpx.ASGITransport(app=mock_saas.app))
    await mock_saas.reset()
    async with db.sessions()() as s:
        s.add(db.Alias(name="agent-default", model_ids=[]))
        await s.commit()
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        client.fake = fake
        yield client
    hub.set_transport(None)
    os.environ.pop("POSTERRA_GATEWAY_PUBLIC_URL", None)
    config.get_settings.cache_clear()


async def entra(api, **extra):
    body = {"type": "microsoft-graph", "name": "Entra ID", "settings": GRAPH, **extra}
    r = await api.post("/api/connections", json=body, headers=ADMIN)
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ catalog
def test_catalog_matching():
    assert catalog.match_host("https://chatgpt.com/c/123").id == "chatgpt"
    assert catalog.match_host("chat.deepseek.com:443").id == "deepseek-chat"
    assert catalog.match_host("api.deepseek.com").id == "deepseek-api"
    assert catalog.match_host("eu.api.openai.com").id == "openai-api"
    assert catalog.match_host("notchatgpt.com") is None
    assert catalog.match_host("[::1]:443") is None
    assert catalog.match_name("Otter.ai").id == "otter"
    assert catalog.match_name("Slack") is None
    assert catalog.looks_like_ai("Acme Notetaker AI")
    assert not catalog.looks_like_ai("Azure AI Services")
    assert len({a.id for a in catalog.APPS}) == len(catalog.APPS)


def test_log_formats():
    csv_text = (
        "timestamp,src_user,dest_host,bytes_out\n"
        "2026-11-28T10:00:00Z,Dana@acme.example,chatgpt.com,1200\n"
        "2026-11-29T09:00:00+02:00,dana@acme.example,chatgpt.com,300\n"
        "2026-11-29T11:00:00Z,lee@acme.example,www.example.com,10\n"
        "2026-11-29T12:00:00Z,lee@acme.example,api.anthropic.com,50\n"
    )
    obs, stats = logs.parse(csv_text, "proxy")
    assert stats == {"format": "csv", "lines": 4, "matched": 3, "apps": 2}
    chat = next(o for o in obs if o["app_id"] == "chatgpt")
    assert chat["user"] == "dana@acme.example" and chat["events"] == 2 and chat["bytes"] == 1500
    assert chat["first_seen"].startswith("2026-11-28") and chat["last_seen"].startswith("2026-11-29T07")

    jsonl = '{"user": "a", "url": "https://claude.ai/new"}\n{"user": "b", "host": "example.org"}\n'
    obs, stats = logs.parse(jsonl, "fw")
    assert stats["format"] == "jsonl" and [o["app_id"] for o in obs] == ["claude"]

    squid = "1764400000.123 52 10.0.0.5 TCP_TUNNEL/200 4400 CONNECT otter.ai:443 riley DIRECT/1.2.3.4 -\n"
    obs, stats = logs.parse(squid, "squid")
    assert stats["format"] == "squid" and obs[0]["app_id"] == "otter" and obs[0]["user"] == "riley"

    with pytest.raises(logs.LogError, match="host or URL column"):
        logs.parse("a,b\n1,2\n", "x")


# ------------------------------------------------------------------ scan
async def test_entra_scan_finds_ai_apps_people_and_scopes(api):
    await entra(api)
    r = await api.post("/api/estate/scan", json={"connection_id": "entra-id", "days": 7}, headers=ADMIN)
    assert r.status_code == 200, r.text
    scan = r.json()
    assert scan["outcome"] == "ok" and [s["step"] for s in scan["steps"]] == [
        "Enterprise apps",
        "Consent grants",
        "Sign-ins",
    ]
    assert scan["new_apps"] == 5  # ChatGPT, Otter, Cursor, Grammarly, and the unknown "Acme Notetaker AI"

    r = await api.get("/api/estate", headers=ADMIN)
    data = r.json()
    apps = {a["id"]: a for a in data["apps"]}
    assert set(apps) == {"chatgpt", "otter", "cursor", "grammarly", "entra-a-notetaker"}
    assert apps["chatgpt"]["people"] == 3 and apps["chatgpt"]["events"] >= 11
    assert apps["otter"]["people"] == 2 and "Calendars.Read" in apps["otter"]["scopes"]
    assert apps["entra-a-notetaker"]["category"] == "unknown" and apps["entra-a-notetaker"]["org_consent"]
    assert apps["entra-a-notetaker"]["risk"]["level"] == "high"  # whole-org consent to mail and files
    assert apps["cursor"]["onboard"] == "gateway" and apps["chatgpt"]["onboard"] == "sanction"
    assert data["summary"]["people"] == 4 and data["summary"]["onboardable"] == 1
    assert data["entra_connections"] == [{"id": "entra-id", "name": "Entra ID", "enabled": True, "can_block": False}]

    # a rescan of the same window doesn't double count
    await api.post("/api/estate/scan", json={"connection_id": "entra-id", "days": 7}, headers=ADMIN)
    again = {a["id"]: a for a in (await api.get("/api/estate", headers=ADMIN)).json()["apps"]}
    assert again["chatgpt"]["events"] == apps["chatgpt"]["events"]

    # people behind an app, and the call is in the Connector Hub's record
    r = await api.get("/api/estate/apps/otter", headers=ADMIN)
    users = [p["user"] for p in r.json()["people_detail"]]
    assert users == ["morgan.lee@acme.example", "riley.novak@acme.example"]
    calls = (await api.get("/api/connector-calls?connection=entra-id", headers=ADMIN)).json()
    rows = calls["calls"] if isinstance(calls, dict) else calls
    assert any(c["action"] == "ai_estate_scan" and c["outcome"] == "ok" for c in rows)


async def test_scan_reports_missing_permissions(api):
    await entra(api)
    # No Entra ID P1 (or no AuditLog.Read.All): the scan is partial, not failed.
    mock_saas.DB["deny_sign_ins"] = True
    r = await api.post("/api/estate/scan", json={"connection_id": "entra-id"}, headers=ADMIN)
    scan = r.json()
    assert scan["outcome"] == "partial"
    signins = next(s for s in scan["steps"] if s["step"] == "Sign-ins")
    assert not signins["ok"] and "AuditLog.Read.All" in signins["message"] and "P1" in signins["message"]
    assert scan["apps_found"] == 5  # apps and consents still found


async def test_wrong_connection_and_non_admin(api):
    r = await api.post("/api/estate/scan", json={"connection_id": "nope"}, headers=ADMIN)
    assert r.status_code == 404
    assert (await api.get("/api/estate", headers=BUILDER)).status_code == 403
    r = await api.post("/api/estate/import", json={"content": "host\nchatgpt.com\n"}, headers=BUILDER)
    assert r.status_code == 403


# ------------------------------------------------------------------ decide
async def test_import_then_onboard_with_a_posterra_key(api):
    content = "user,host,bytes\nsam@acme.example,api.openai.com,4000\nsam@acme.example,api.openai.com,1000\n"
    r = await api.post("/api/estate/import", json={"source": "Zscaler export", "content": content}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["new_apps"] == 1 and r.json()["kind"] == "log"
    app = (await api.get("/api/estate/apps/openai-api", headers=ADMIN)).json()
    assert app["people"] == 1 and app["bytes"] == 5000 and app["sources"] == ["log"]

    r = await api.get("/api/estate/apps/openai-api/steps", headers=ADMIN)
    assert r.json()["onboard"] is True and "OPENAI_BASE_URL=https://gateway.acme.example/v1" in r.text

    r = await api.post(
        "/api/estate/apps/openai-api/onboard",
        json={"owner_type": "workspace", "owner": "data-science", "models": ["agent-default"], "budget_usd": 200},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["key"].startswith("sk-posterra-secret") and out["app"]["status"] == "onboarded"
    assert out["key"] in out["steps"][0]["code"] and "https://gateway.acme.example/v1" in out["steps"][0]["code"]
    lite = next(iter(api.fake.keys.values()))
    assert lite["team_id"] == "ws-data-science" and lite["max_budget"] == 200
    assert lite["metadata"]["posterra_key_name"] == "OpenAI API (onboarded)"

    # the key shows in central key management, and the key itself is never kept
    keys = (await api.get("/api/keys", headers=ADMIN)).json()["keys"]
    assert [k["id"] for k in keys] == [out["key_id"]]
    assert out["key"] not in (await api.get("/api/estate/apps/openai-api", headers=ADMIN)).text

    history = (await api.get("/api/estate/apps/openai-api", headers=ADMIN)).json()["history"]
    assert history[0]["action"] == "estate.onboard" and history[0]["detail"]["key_id"] == out["key_id"]


async def test_saas_apps_are_sanctioned_not_onboarded(api):
    await api.post("/api/estate/import", json={"content": "user,host\nlee,chatgpt.com\n"}, headers=ADMIN)
    r = await api.post(
        "/api/estate/apps/chatgpt/onboard",
        json={"owner": "sales", "models": ["agent-default"]},
        headers=ADMIN,
    )
    assert r.status_code == 400 and "own service" in r.json()["detail"]
    steps = (await api.get("/api/estate/apps/chatgpt/steps", headers=ADMIN)).json()
    assert steps["onboard"] is False and "company plan" in steps["steps"][0]["text"]

    r = await api.patch("/api/estate/apps/chatgpt", json={"status": "sanctioned", "owner": "Morgan Lee"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "sanctioned" and r.json()["decided_by"] == "admin"
    r = await api.patch("/api/estate/apps/chatgpt", json={"status": "onboarded"}, headers=ADMIN)
    assert r.status_code == 400


async def test_block_turns_off_sign_in_in_entra(api):
    conn = await entra(api)
    await api.post("/api/estate/scan", json={"connection_id": "entra-id"}, headers=ADMIN)

    # action not approved on the connection: Posterra records the decision, Entra ID is left alone
    r = await api.post(
        "/api/estate/apps/otter/block", json={"reason": "Records calls", "connection_id": "entra-id"}, headers=ADMIN
    )
    assert r.status_code == 200 and r.json()["status"] == "blocked"
    assert not r.json()["entra_results"][0]["ok"] and "isn't approved" in r.json()["entra_results"][0]["message"]
    assert mock_saas.DB["service_principals"]["sp-3002"]["accountEnabled"] is True

    # allow writes and approve the action: sign-in is turned off
    r = await api.patch(
        f"/api/connections/{conn['id']}",
        json={"allow_write": True, "enabled_actions": [*conn["enabled_actions"], "disable_enterprise_app"]},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    r = await api.post("/api/estate/apps/otter/block", json={"connection_id": "entra-id"}, headers=ADMIN)
    assert r.json()["entra_results"] == [
        {"entra_app": "Otter.ai", "ok": True, "message": "Sign-in turned off in Entra ID."}
    ]
    assert mock_saas.DB["service_principals"]["sp-3002"]["accountEnabled"] is False
    detail = (await api.get("/api/estate/apps/otter", headers=ADMIN)).json()
    assert detail["entra_apps"][0]["enabled"] is False and "Blocked: Records calls" in detail["notes"]
    assert detail["risk"]["score"] < 50
    actions = [h["action"] for h in detail["history"]]
    assert actions.count("estate.block") == 2


async def test_entra_rescan_detects_removed_consent(api):
    await entra(api)
    path = "/api/estate/apps/entra-a-notetaker"
    data = {"connection_id": "entra-id", "days": 7}
    initial = await api.post("/api/estate/scan", json=data, headers=ADMIN)
    assert initial.status_code == 200 and initial.json()["outcome"] == "ok"
    before = await api.get(path, headers=ADMIN)
    assert before.status_code == 200 and before.json()["org_consent"] and before.json()["scopes"]

    mock_saas.DB["grants"].clear()
    rescanned = await api.post("/api/estate/scan", json=data, headers=ADMIN)
    assert rescanned.status_code == 200 and rescanned.json()["outcome"] == "ok"
    after = await api.get(path, headers=ADMIN)
    assert after.status_code == 200
    assert not after.json()["org_consent"]
    assert after.json()["scopes"] == []


async def test_entra_rescan_keeps_consent_when_read_is_incomplete(api, monkeypatch):
    await entra(api)
    data = {"connection_id": "entra-id", "days": 7}
    scan = await api.post("/api/estate/scan", json=data, headers=ADMIN)
    assert scan.status_code == 200 and scan.json()["outcome"] == "ok"
    path = "/api/estate/apps/entra-a-notetaker"
    before = (await api.get(path, headers=ADMIN)).json()

    mock_saas.DB["grants"].clear()
    with monkeypatch.context() as patch:
        patch.setattr(msgraph, "MAX_PAGES", 1)
        scan = await api.post("/api/estate/scan", json=data, headers=ADMIN)
    assert scan.status_code == 200 and scan.json()["outcome"] == "failed"
    assert "incomplete" in scan.json()["steps"][0]["message"]
    after = (await api.get(path, headers=ADMIN)).json()
    assert after["scopes"] == before["scopes"] and after["org_consent"]

    # Sign-in availability is independent of the completeness of consent data.
    mock_saas.DB["deny_sign_ins"] = True
    scan = await api.post("/api/estate/scan", json=data, headers=ADMIN)
    assert scan.status_code == 200 and scan.json()["outcome"] == "partial"
    after = (await api.get(path, headers=ADMIN)).json()
    assert after["scopes"] == [] and not after["org_consent"]


async def test_entra_consent_is_reconciled_per_tenant(api):
    await entra(api)
    second = await api.post(
        "/api/connections",
        json={"type": "microsoft-graph", "name": "Second tenant", "settings": {**GRAPH, "tenant_id": "second"}},
        headers=ADMIN,
    )
    assert second.status_code == 201
    first_id, second_id = "entra-id", second.json()["id"]
    path = "/api/estate/apps/entra-a-notetaker"

    async with db.sessions()() as session:
        session.add(
            db.EstateApp(id="entra-a-notetaker", name="Acme Notetaker AI", scopes=["Files.Read"], org_consent=True)
        )
        await session.commit()

    # A fresh scan of one tenant must not erase legacy evidence that might belong to the other.
    grants = list(mock_saas.DB["grants"])
    mock_saas.DB["grants"].clear()
    scan = await api.post("/api/estate/scan", json={"connection_id": first_id}, headers=ADMIN)
    assert scan.status_code == 200 and scan.json()["outcome"] == "ok"
    after = (await api.get(path, headers=ADMIN)).json()
    assert after["scopes"] == ["Files.Read"] and after["org_consent"]

    mock_saas.DB["grants"] = grants
    scan = await api.post("/api/estate/scan", json={"connection_id": second_id}, headers=ADMIN)
    assert scan.status_code == 200 and scan.json()["outcome"] == "ok"
    current = (await api.get(path, headers=ADMIN)).json()
    assert current["org_consent"] and "Mail.Read" in current["scopes"]

    mock_saas.DB["grants"].clear()
    scan = await api.post("/api/estate/scan", json={"connection_id": first_id}, headers=ADMIN)
    assert scan.status_code == 200 and scan.json()["outcome"] == "ok"
    after = (await api.get(path, headers=ADMIN)).json()
    assert after["scopes"] == current["scopes"] and after["org_consent"]

    scan = await api.post("/api/estate/scan", json={"connection_id": second_id}, headers=ADMIN)
    assert scan.status_code == 200 and scan.json()["outcome"] == "ok"
    after = (await api.get(path, headers=ADMIN)).json()
    assert after["scopes"] == [] and not after["org_consent"]


async def test_database_readiness_is_independent_of_liveness(api, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    from posterra_platform import main

    assert (await api.get("/readyz")).status_code == 200

    def unavailable():
        raise SQLAlchemyError("synthetic outage")

    monkeypatch.setattr(main, "sessions", unavailable)
    assert (await api.get("/readyz")).status_code == 503
    assert (await api.get("/healthz")).status_code == 200
