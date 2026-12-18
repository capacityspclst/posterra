"""Agent discovery: reading agent definitions from Copilot Studio, Salesforce
Agentforce, Databricks, ServiceNow, Bedrock, Vertex AI and Azure AI Foundry
into the agent inventory."""

import json
import os
from urllib.parse import unquote

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from posterra_platform import config, db
from posterra_platform.inventory import discovery

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}
ENV = "https://contoso.crm.dynamics.com"
BOT = "11111111-2222-3333-4444-555555555555"
GCP_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
GCP_PEM = GCP_KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
FOUNDRY = "https://contoso.services.ai.azure.com/api/projects/sales"


class FakePlatforms:
    def __init__(self):
        self.calls: list[httpx.Request] = []
        self.databricks_agents = ["agents_main-sales-quote_bot", "support-agent"]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        host, p = req.url.host, req.url.path
        url = unquote(str(req.url))
        if host == "login.microsoftonline.com" and b"ai.azure.com" in req.content:
            assert p == "/tenant-2/oauth2/v2.0/token"
            return httpx.Response(200, json={"access_token": "foundry-at"})
        if host == "contoso.services.ai.azure.com":
            assert req.headers["authorization"] == "Bearer foundry-at" and req.url.params["api-version"] == "v1"
            assert p == "/api/projects/sales/agents"
            if req.url.params.get("after") != "asst_1":
                one = {
                    "id": "asst_1",
                    "name": "Quote helper",
                    "model": "gpt-4.1",
                    "tools": [{"type": "file_search"}, {"type": "openapi"}],
                    "metadata": {"owner": "kim@contoso.com"},
                    "created_at": 1764000000,
                }
                return httpx.Response(200, json={"data": [one], "has_more": True, "last_id": "asst_1"})
            hosted = {
                "id": "triage",
                "name": "triage",
                "versions": {"latest": {"status": "active", "definition": {"kind": "hosted"}}},
            }
            return httpx.Response(200, json={"data": [hosted], "has_more": False})
        if host == "bedrock-agent.us-east-1.amazonaws.com":
            auth = req.headers["authorization"]
            assert (
                auth.startswith("AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/")
                and "/us-east-1/bedrock/aws4_request" in auth
            )
            assert "x-amz-date" in req.headers
            if p == "/agents/":
                return httpx.Response(
                    200,
                    json={
                        "agentSummaries": [
                            {
                                "agentId": "ABCDE12345",
                                "agentName": "claims-bot",
                                "agentStatus": "PREPARED",
                                "updatedAt": "2026-11-28T10:00:00Z",
                                "guardrailConfiguration": {"guardrailIdentifier": "g1"},
                            }
                        ]
                    },
                )
            if p == "/agents/ABCDE12345/":
                arn = "arn:aws:bedrock:us-east-1:123:agent/ABCDE12345"
                model = "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-sonnet-4"
                return httpx.Response(200, json={"agent": {"agentArn": arn, "foundationModel": model}})
            if p == "/agents/ABCDE12345/agentversions/DRAFT/actiongroups/":
                groups = [
                    {"actionGroupName": "file-claim", "actionGroupState": "ENABLED"},
                    {"actionGroupName": "old", "actionGroupState": "DISABLED"},
                ]
                return httpx.Response(200, json={"actionGroupSummaries": groups})
            if p.startswith("/tags/"):
                assert "arn%3Aaws%3Abedrock" in req.url.raw_path.decode()
                return httpx.Response(200, json={"tags": {"owner": "pat@acme.com"}})
        if host == "bedrock-agentcore-control.us-east-1.amazonaws.com":
            assert "/us-east-1/bedrock-agentcore/aws4_request" in req.headers["authorization"]
            rt = {"agentRuntimeId": "rt-1", "agentRuntimeName": "pricing_agent", "status": "READY"}
            return httpx.Response(200, json={"agentRuntimes": [rt]})
        if host == "oauth2.googleapis.com":
            form = dict(x.split("=", 1) for x in req.content.decode().split("&"))
            claims = jwt.decode(
                form["assertion"],
                GCP_KEY.public_key(),
                algorithms=["RS256"],
                audience="https://oauth2.googleapis.com/token",
            )
            assert claims["iss"] == "finder@acme-ai.iam.gserviceaccount.com"
            return httpx.Response(200, json={"access_token": "g-at"})
        if host == "us-central1-aiplatform.googleapis.com":
            assert req.headers["authorization"] == "Bearer g-at"
            assert p == "/v1/projects/acme-ai/locations/us-central1/reasoningEngines"
            eng = {
                "name": "projects/123/locations/us-central1/reasoningEngines/987",
                "displayName": "Travel planner",
                "labels": {"owner": "dee_at_acme_dot_com"},
                "spec": {"agentFramework": "google-adk"},
                "updateTime": "2026-11-30T00:00:00Z",
            }
            return httpx.Response(200, json={"reasoningEngines": [eng]})
        if host == "login.microsoftonline.com":
            assert (
                p == "/tenant-1/oauth2/v2.0/token"
                and b"scope=https%3A%2F%2Fcontoso.crm.dynamics.com%2F.default" in req.content
            )
            return httpx.Response(200, json={"access_token": "ms-at"})
        if host == "contoso.crm.dynamics.com":
            assert req.headers["authorization"] == "Bearer ms-at"
            if p == "/api/data/v9.2/bots":
                bots = [
                    {
                        "botid": BOT,
                        "name": "HR helper",
                        "publishedon": "2026-11-01T00:00:00Z",
                        "modifiedon": "2026-11-20T00:00:00Z",
                        "authenticationmode": 1,
                        "authenticationmode@OData.Community.Display.V1.FormattedValue": "No authentication",
                        "createdby": {"internalemailaddress": "Maya@contoso.com", "fullname": "Maya"},
                    }
                ]
                return httpx.Response(200, json={"value": bots})
            if p == "/api/data/v9.2/botcomponents":
                assert BOT in url
                comps = [
                    {
                        "name": "Create ticket",
                        "data": "kind: AdaptiveDialog\nactions:\n  - kind: InvokeConnectorAction",
                    },
                    {"name": "Policies", "data": "kind: KnowledgeSourceConfiguration"},
                ]
                return httpx.Response(200, json={"value": comps})
        if host == "acme.my.salesforce.com":
            if p == "/services/oauth2/token":
                return httpx.Response(200, json={"access_token": "sf-at"})
            assert req.headers["authorization"] == "Bearer sf-at"
            q = req.url.params.get("q", "")
            if "FROM BotDefinition" in q:
                recs = [
                    {
                        "Id": "0Xx1",
                        "DeveloperName": "Service_Agent",
                        "MasterLabel": "Service Agent",
                        "Type": "ExternalCopilot",
                        "CreatedById": "005A",
                    },
                ]
                return httpx.Response(200, json={"records": recs, "done": True})
            if "FROM User" in q:
                assert "'005A'" in q
                return httpx.Response(200, json={"records": [{"Id": "005A", "Email": "lee@acme.com"}], "done": True})
        if host == "adb-1.azuredatabricks.net":
            if p == "/oidc/v1/token":
                assert req.headers["authorization"].startswith("Basic ")
                return httpx.Response(200, json={"access_token": "dbx-at"})
            if p == "/api/2.0/serving-endpoints":
                assert req.headers["authorization"] in ("Bearer dbx-at", "Bearer dapi-123456")
                eps = [
                    {
                        "id": "e1",
                        "name": "agents_main-sales-quote_bot",
                        "creator": "ana@acme.com",
                        "task": "agent/v2/chat",
                        "config": {"served_entities": [{"entity_name": "main.sales.quote_bot", "entity_version": "3"}]},
                        "ai_gateway": {"inference_table_config": {"enabled": True}},
                        "last_updated_timestamp": 1764000000000,
                    },
                    {
                        "id": "e2",
                        "name": "support-agent",
                        "creator": "raj@acme.com",
                        "tags": [{"key": "agent", "value": "true"}],
                        "config": {"served_entities": [{"external_model": {"provider": "openai", "name": "gpt-5"}}]},
                    },
                    {"id": "e3", "name": "fraud-model", "creator": "raj@acme.com", "task": "", "config": {}},
                ]
                eps = [e for e in eps if e["name"] in self.databricks_agents or e["name"] == "fraud-model"]
                return httpx.Response(200, json={"endpoints": eps})
        if host == "acme.service-now.com":
            assert req.headers["authorization"].startswith("Basic ")
            if p == "/api/now/table/sn_aia_agent":
                rows = [
                    {
                        "sys_id": "a1",
                        "name": "Password reset agent",
                        "sys_created_by": "sam",
                        "description": "Resets passwords",
                    }
                ]
                return httpx.Response(200, json={"result": rows})
            if p == "/api/now/table/sn_aia_agent_tool_m2m":
                return httpx.Response(200, json={"result": [{"agent": {"value": "a1"}}, {"agent": {"value": "a1"}}]})
        return httpx.Response(404, text=f"no fake for {host}{p}")


@pytest.fixture
async def api(tmp_path):
    os.environ.update(POSTERRA_AUTH_INSECURE_DEV="true", POSTERRA_ENCRYPTION_KEY="k")
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/d.db")
    await db.create_schema()
    fake = FakePlatforms()
    discovery.set_transport(httpx.MockTransport(fake))
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        client.fake = fake
        yield client
    discovery.set_transport(None)
    config.get_settings.cache_clear()


async def add(api, body):
    r = await api.post("/api/inventory/sources", json=body, headers=ADMIN)
    assert r.status_code == 201, r.text
    s = r.json()
    r = await api.post(f"/api/inventory/sources/{s['id']}/sync", headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def agents_of(data, kind):
    return {a["name"]: a for a in data["agents"] if a["kind"] == kind and a["status"] == "active"}


async def test_four_platforms_into_the_inventory(api):
    cs = await add(
        api,
        {
            "platform": "copilot-studio",
            "tenant_id": "tenant-1",
            "client_id": "app-1",
            "client_secret": "s3cret-value",
            "environments": [ENV + "/"],
        },
    )
    assert cs["agents"] == 1 and "Found 1 agent" in cs["last_message"] and "s3cret" not in str(cs)
    await add(
        api,
        {
            "platform": "salesforce",
            "instance_url": "https://acme.my.salesforce.com",
            "client_id": "cid",
            "client_secret": "sf-secret",
        },
    )
    dbx = await add(
        api,
        {
            "platform": "databricks",
            "host": "https://adb-1.azuredatabricks.net",
            "client_id": "sp-1",
            "token": "sp-secret",
        },
    )
    assert dbx["agents"] == 2  # the plain model endpoint isn't an agent
    await add(
        api,
        {
            "platform": "servicenow",
            "instance_url": "https://acme.service-now.com",
            "username": "posterra",
            "password": "pw-123456",
        },
    )

    data = (await api.get("/api/inventory", headers=ADMIN)).json()
    hr = agents_of(data, "copilot-studio")["HR helper"]
    assert hr["owner"] == "Maya@contoso.com" and hr["telemetry"] == "config"
    assert hr["imported"]["public"] is True and hr["imported"]["actions"] == 1
    reasons = [r["reason"] for r in hr["risk_reasons"]]
    assert "Anyone can talk to it without signing in" in reasons
    assert any(r.startswith("Can change data in Power Platform connectors") for r in reasons)

    sf = agents_of(data, "salesforce")["Service Agent"]
    assert sf["owner"] == "lee@acme.com" and sf["imported"]["platform_type"] == "ExternalCopilot"

    dbx_agents = agents_of(data, "databricks")
    assert set(dbx_agents) == {"agents_main-sales-quote_bot", "support-agent"}
    assert dbx_agents["agents_main-sales-quote_bot"]["telemetry"] == "logged"
    assert dbx_agents["agents_main-sales-quote_bot"]["imported"]["models"] == ["main.sales.quote_bot v3"]
    assert dbx_agents["support-agent"]["imported"]["providers"] == ["openai"]

    sn = agents_of(data, "servicenow")["Password reset agent"]
    assert sn["owner"] == "sam" and sn["imported"]["actions"] == 2

    # Studio agents and the like are measured by Posterra itself
    assert data["summary"]["by_kind"] == {"copilot-studio": 1, "salesforce": 1, "databricks": 2, "servicenow": 1}


async def test_gone_agents_retire_and_owner_edits_stay(api):
    dbx = await add(
        api, {"platform": "databricks", "host": "https://adb-1.azuredatabricks.net", "token": "dapi-123456"}
    )
    data = (await api.get("/api/inventory", headers=ADMIN)).json()
    aid = agents_of(data, "databricks")["support-agent"]["id"]
    r = await api.put(f"/api/inventory/{aid}", json={"owner": "new.owner@acme.com"}, headers=ADMIN)
    assert r.status_code == 200, r.text

    api.fake.databricks_agents = ["support-agent"]
    r = await api.post(f"/api/inventory/sources/{dbx['id']}/sync", headers=ADMIN)
    assert "1 gone" in r.json()["last_message"]
    data = (await api.get("/api/inventory", headers=ADMIN)).json()
    assert set(agents_of(data, "databricks")) == {"support-agent"}
    assert agents_of(data, "databricks")["support-agent"]["owner"] == "new.owner@acme.com"

    # An import of the same platform doesn't retire discovered agents, and removing the source retires them
    r = await api.post(
        "/api/inventory/import",
        json={"platform": "databricks", "agents": [{"id": "x", "name": "Hand-made"}], "replace": True},
        headers=ADMIN,
    )
    assert r.status_code == 200
    assert (await api.delete(f"/api/inventory/sources/{dbx['id']}", headers=ADMIN)).status_code == 200
    data = (await api.get("/api/inventory", headers=ADMIN)).json()
    assert set(agents_of(data, "databricks")) == {"Hand-made"}


async def test_bad_input_and_refused_credentials(api):
    r = await api.post(
        "/api/inventory/sources",
        json={"platform": "copilot-studio", "tenant_id": "t", "client_id": "c", "client_secret": "x"},
        headers=ADMIN,
    )
    assert r.status_code == 400 and "environments" in r.json()["detail"]
    r = await api.post(
        "/api/inventory/sources", json={"platform": "databricks", "host": "http://adb", "token": "x"}, headers=ADMIN
    )
    assert r.status_code == 400 and "https" in r.json()["detail"]
    r = await api.post("/api/inventory/sources", json={"platform": "oracle", "host": "https://x"}, headers=ADMIN)
    assert r.status_code == 422
    s = (
        await api.post(
            "/api/inventory/sources",
            json={
                "platform": "servicenow",
                "instance_url": "https://other.service-now.com",
                "username": "u",
                "password": "p",
            },
            headers=ADMIN,
        )
    ).json()
    r = await api.post(f"/api/inventory/sources/{s['id']}/sync", headers=ADMIN)
    assert r.status_code == 502
    listed = (await api.get("/api/inventory/sources", headers=ADMIN)).json()
    assert listed["sources"][0]["last_outcome"] == "failed" and "databricks" in listed["platforms"]


async def test_cloud_agent_platforms(api):
    bed = await add(
        api,
        {
            "platform": "bedrock",
            "access_key_id": "AKIAEXAMPLE",
            "secret_access_key": "wJalrXUtnFEMI/K7MDENG",
            "regions": ["us-east-1"],
        },
    )
    assert bed["agents"] == 2 and "wJalr" not in str(bed)
    sa = {
        "type": "service_account",
        "project_id": "acme-ai",
        "client_email": "finder@acme-ai.iam.gserviceaccount.com",
        "private_key": GCP_PEM,
        "private_key_id": "k1",
    }
    vx = await add(
        api,
        {
            "platform": "vertex",
            "project_id": "acme-ai",
            "locations": ["us-central1"],
            "service_account_json": json.dumps(sa),
        },
    )
    assert vx["agents"] == 1 and vx["secret_hint"] == "key file"
    fd = await add(
        api,
        {
            "platform": "foundry",
            "tenant_id": "tenant-2",
            "client_id": "app-2",
            "client_secret": "foundry-secret",
            "projects": [FOUNDRY],
        },
    )
    assert fd["agents"] == 2

    data = (await api.get("/api/inventory", headers=ADMIN)).json()
    claims = agents_of(data, "bedrock")["claims-bot"]
    assert claims["owner"] == "pat@acme.com" and claims["imported"]["models"] == ["anthropic.claude-sonnet-4"]
    assert claims["imported"]["actions"] == 1 and claims["telemetry"] == "config"
    assert agents_of(data, "bedrock")["pricing_agent"]["imported"]["platform_type"] == "AgentCore runtime"
    travel = agents_of(data, "vertex")["Travel planner"]
    assert travel["owner"] == "dee@acme.com" and "google-adk" in travel["imported"]["platform_type"]
    quote = agents_of(data, "foundry")["Quote helper"]
    assert quote["owner"] == "kim@contoso.com" and quote["imported"]["actions"] == 1
    assert agents_of(data, "foundry")["triage"]["imported"]["platform_type"] == "hosted"

    # Oracle and Workday agents come in by import
    r = await api.post(
        "/api/inventory/import",
        json={"platform": "oracle", "agents": [{"id": "o1", "name": "Invoice agent", "owner": "fin@acme.com"}]},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    r = await api.post(
        "/api/inventory/import",
        json={"platform": "workday", "agents": [{"id": "w1", "name": "Onboarding"}]},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text


async def test_cloud_platform_input_checks(api):
    r = await api.post(
        "/api/inventory/sources",
        json={"platform": "bedrock", "access_key_id": "AKIA", "secret_access_key": "x", "regions": ["virginia"]},
        headers=ADMIN,
    )
    assert r.status_code == 400 and "AWS region" in r.json()["detail"]
    r = await api.post(
        "/api/inventory/sources",
        json={
            "platform": "foundry",
            "tenant_id": "t",
            "client_id": "c",
            "client_secret": "s",
            "projects": ["http://x"],
        },
        headers=ADMIN,
    )
    assert r.status_code == 400 and "https" in r.json()["detail"]
    s = (
        await api.post(
            "/api/inventory/sources",
            json={"platform": "vertex", "project_id": "p", "service_account_json": "not json"},
            headers=ADMIN,
        )
    ).json()
    r = await api.post(f"/api/inventory/sources/{s['id']}/sync", headers=ADMIN)
    assert r.status_code == 502 and "JSON key" in r.json()["detail"]
