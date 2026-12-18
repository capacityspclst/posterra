"""Connector Hub end to end: console API -> Hub -> connectors -> mock SaaS."""

import os

import httpx
import jwt
import pytest

os.environ.update(
    POSTERRA_AUTH_INSECURE_DEV="true",
    POSTERRA_ENCRYPTION_KEY="test-encryption-key",
    POSTERRA_INTERNAL_TOKEN="test-internal",
    POSTERRA_CONNECTOR_HUB_URL="",
)

from posterra_platform import config, db, deps, mock_saas  # noqa: E402
from posterra_platform.adapters.keycloak import Keycloak  # noqa: E402
from posterra_platform.connectors import hub  # noqa: E402

M = "http://mock"
TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


def token(username="admin", roles=("posterra-platform-admin",), groups=()):
    claims = {
        "sub": f"sub-{username}",
        "preferred_username": username,
        "realm_access": {"roles": list(roles)},
        "groups": list(groups),
        "exp": 4102444800,
        "iss": "test",
    }
    return jwt.encode(claims, "x" * 32, algorithm="HS256")


ADMIN = {"Authorization": f"Bearer {token()}"}
INTERNAL = {"X-Posterra-Internal-Token": "test-internal"}


class FakeKeycloak:
    """Just enough of Keycloak's admin API for the Entra ID wizard."""

    def __init__(self):
        self.idps, self.mappers, self.n = {}, {}, 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, m = request.url.path, request.method
        if path.endswith("/protocol/openid-connect/token"):
            return httpx.Response(200, json={"access_token": "kc", "expires_in": 300})
        base = "/admin/realms/posterra/identity-provider/instances"
        rest = path[len(base) :].strip("/").split("/") if path.startswith(base) else None
        if rest is None:
            return httpx.Response(404)
        body = request.content and __import__("json").loads(request.content)
        if rest == [""] and m == "POST":
            self.idps[body["alias"]] = {**body, "internalId": "i1"}
            self.mappers[body["alias"]] = []
            return httpx.Response(201)
        alias = rest[0]
        if len(rest) == 1:
            if alias not in self.idps:
                return httpx.Response(404, json={"error": "not found"})
            if m == "GET":
                idp = dict(self.idps[alias])
                idp["config"] = {**idp["config"], "clientSecret": "**********"}
                return httpx.Response(200, json=idp)
            if m == "PUT":
                if body["config"]["clientSecret"] == "**********":
                    body["config"]["clientSecret"] = self.idps[alias]["config"]["clientSecret"]
                self.idps[alias] = body
                return httpx.Response(204)
        if rest[1] == "mappers":
            if m == "GET":
                return httpx.Response(200, json=self.mappers[alias])
            if m == "POST":
                self.n += 1
                self.mappers[alias].append({**body, "id": f"m{self.n}"})
                return httpx.Response(201)
            if m == "DELETE":
                self.mappers[alias] = [x for x in self.mappers[alias] if x["id"] != rest[2]]
                return httpx.Response(204)
        return httpx.Response(400)


@pytest.fixture
async def api(tmp_path):
    os.environ["POSTERRA_CONNECTOR_SECRET_DIR"] = str(tmp_path / "secrets")
    (tmp_path / "secrets").mkdir()
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/c.db")
    await db.create_schema()
    fake_kc = FakeKeycloak()
    kc = Keycloak("http://kc", "posterra", "posterra-platform-api", "s", transport=httpx.MockTransport(fake_kc))
    deps.set_adapters(deps.Adapters(gateway=None, identity=kc, kube=None, builder=None))
    hub.set_transport(httpx.ASGITransport(app=mock_saas.app))
    hub._windows.clear()
    await mock_saas.reset()
    from posterra_platform.main import create_app

    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://posterra") as client:
        client.fake_kc = fake_kc
        client.secret_dir = tmp_path / "secrets"
        yield client
    hub.set_transport(None)


async def make(api, **body):
    r = await api.post("/api/connections", json=body, headers=ADMIN)
    assert r.status_code == 201, r.text
    return r.json()


async def try_(api, conn_id, action, **args):
    return await api.post(
        f"/api/connections/{conn_id}/try",
        json={"action": action, "args": args},
        headers={**ADMIN, "traceparent": TRACEPARENT},
    )


GRAPH = {
    "tenant_id": "acme-tenant",
    "client_id": "posterra-demo",
    "client_secret": "posterra-demo-secret",
    "graph_url": f"{M}/graph",
    "login_url": f"{M}/entra",
}


async def test_catalog(api):
    r = await api.get("/api/connectors", headers=ADMIN)
    types = {c["type"] for c in r.json()}
    assert types == {"microsoft-graph", "servicenow", "workday", "salesforce", "rest", "mcp"}
    r = await api.get("/api/connectors", headers={"Authorization": f"Bearer {token('bob', ('posterra-builder',))}"})
    assert r.status_code == 403


async def test_entra_graph_reads_writes_and_audit(api):
    conn = await make(api, type="microsoft-graph", name="Entra ID", settings=GRAPH)
    assert conn["id"] == "entra-id"
    assert conn["secrets"] == {"client_secret": "set"}
    assert "posterra-demo-secret" not in str(conn)
    # Reads on, writes off by default
    assert "find_users" in conn["enabled_actions"] and "add_group_member" not in conn["enabled_actions"]

    r = await api.post("/api/connections/entra-id/test", headers=ADMIN)
    assert r.json()["ok"], r.json()
    assert r.json()["connection"]["status"] == "ok"

    r = await try_(api, "entra-id", "find_users", query="sam")
    assert r.status_code == 200, r.text
    assert r.json()["result"]["value"][0]["displayName"] == "Sam Rivera"
    r = await try_(api, "entra-id", "get_manager", user="sam.rivera@acme.example")
    assert r.json()["result"]["displayName"] == "Jordan Patel"

    r = await try_(api, "entra-id", "add_group_member", group_id="g-2003", user="sam.rivera@acme.example")
    assert r.status_code == 403 and "approved" in r.json()["detail"]
    await api.patch(
        "/api/connections/entra-id",
        headers=ADMIN,
        json={"enabled_actions": conn["enabled_actions"] + ["add_group_member"]},
    )
    r = await try_(api, "entra-id", "add_group_member", group_id="g-2003", user="sam.rivera@acme.example")
    assert r.status_code == 403 and "read-only" in r.json()["detail"]
    await api.patch("/api/connections/entra-id", headers=ADMIN, json={"allow_write": True})
    r = await try_(api, "entra-id", "add_group_member", group_id="g-2003", user="sam.rivera@acme.example")
    assert r.status_code == 200, r.text
    r = await try_(api, "entra-id", "list_group_members", group_id="g-2003")
    assert {u["displayName"] for u in r.json()["result"]["value"]} == {"Jordan Patel", "Sam Rivera"}

    calls = (await api.get("/api/connector-calls?connection=entra-id", headers=ADMIN)).json()
    assert [c["outcome"] for c in calls][:3] == ["ok", "ok", "denied"]
    assert calls[0]["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert calls[1]["write"] and calls[1]["via"] == "console"
    audit = (await api.get("/api/audit?action=connection", headers=ADMIN)).json()
    assert {a["action"] for a in audit} >= {"connection.create", "connection.test", "connection.update"}
    assert "posterra-demo-secret" not in str(audit)


async def test_bad_secret_fails_test(api):
    await make(api, type="microsoft-graph", name="Entra bad", settings={**GRAPH, "client_secret": "wrong"})
    r = await api.post("/api/connections/entra-bad/test", headers=ADMIN)
    assert not r.json()["ok"] and "refused" in r.json()["message"]


async def test_missing_settings(api):
    await make(api, type="servicenow", name="SN test", settings={"instance_url": f"{M}/servicenow", "auth": "basic"})
    r = await api.post("/api/connections/sn-test/test", headers=ADMIN)
    assert not r.json()["ok"] and "Username" in r.json()["message"]


async def test_servicenow(api):
    await make(
        api,
        type="servicenow",
        name="ServiceNow",
        allow_write=True,
        enabled_actions=[
            "search_incidents",
            "get_incident",
            "create_incident",
            "update_incident",
            "search_knowledge",
            "query_table",
        ],
        settings={
            "instance_url": f"{M}/servicenow",
            "auth": "basic",
            "username": "posterra.integration",
            "password": "demo-password",
        },
    )
    assert (await api.post("/api/connections/servicenow/test", headers=ADMIN)).json()["ok"]
    r = await try_(api, "servicenow", "search_incidents", query="vpn", caller="riley.novak@acme.example")
    assert [i["number"] for i in r.json()["result"]["result"]] == ["INC0010001"]
    r = await try_(api, "servicenow", "create_incident", short_description="Printer jam on floor 3", urgency="2")
    assert r.status_code == 200, r.text
    number = r.json()["result"]["result"]["number"]
    r = await try_(api, "servicenow", "update_incident", number=number, state="resolved", work_notes="Cleared")
    assert r.json()["result"]["result"]["state"] == "6"
    r = await try_(api, "servicenow", "search_knowledge", query="vpn")
    assert r.json()["result"]["result"][0]["number"] == "KB0010001"
    r = await try_(api, "servicenow", "query_table", table="sys_user_has_role")
    assert r.status_code == 403
    r = await try_(api, "servicenow", "query_table", table="sc_req_item", query="state=Open")
    assert r.json()["result"]["result"][0]["number"] == "RITM0010001"
    r = await try_(api, "servicenow", "create_incident", urgency="9", short_description="x")
    assert r.status_code == 400


async def test_servicenow_oauth(api):
    await make(
        api,
        type="servicenow",
        name="SN OAuth",
        settings={
            "instance_url": f"{M}/servicenow",
            "auth": "oauth2_client_credentials",
            "client_id": "posterra-demo",
            "client_secret": "posterra-demo-secret",
        },
    )
    assert (await api.post("/api/connections/sn-oauth/test", headers=ADMIN)).json()["ok"]


async def test_workday_with_refresh_token_and_secret_reference(api):
    (api.secret_dir / "workday-refresh").write_text("demo-refresh-token\n")
    conn = await make(
        api,
        type="workday",
        name="Workday",
        enabled_actions=["find_workers", "time_off_balances", "run_report"],
        settings={
            "host": f"{M}/workday",
            "tenant": "acme",
            "client_id": "posterra-demo",
            "client_secret": "posterra-demo-secret",
            "refresh_token": "${secret:workday-refresh}",
            "allowed_reports": "lmcneil/Headcount_by_Org",
        },
    )
    assert conn["secrets"]["refresh_token"] == "reference"
    r = await api.post("/api/connections/workday/test", headers=ADMIN)
    assert r.json()["ok"], r.json()
    r = await try_(api, "workday", "find_workers", query="casey")
    worker = r.json()["result"]["data"][0]
    assert worker["businessTitle"] == "HR Business Partner"
    r = await try_(api, "workday", "time_off_balances", worker_id=worker["id"])
    assert r.json()["result"]["data"][0]["absencePlan"]["descriptor"] == "Vacation"
    r = await try_(api, "workday", "run_report", report="lmcneil/Headcount_by_Org", parameters={"Organization": "IT"})
    assert r.json()["result"]["Report_Entry"] == [{"Organization": "IT", "Headcount": 2}]
    r = await try_(api, "workday", "run_report", report="someone/Salaries")
    assert r.status_code == 403


async def test_salesforce(api):
    await make(
        api,
        type="salesforce",
        name="Salesforce",
        allow_write=True,
        enabled_actions=["soql_query", "search_records", "create_record", "get_record"],
        settings={
            "login_url": f"{M}/salesforce",
            "client_id": "posterra-demo",
            "client_secret": "posterra-demo-secret",
        },
    )
    assert (await api.post("/api/connections/salesforce/test", headers=ADMIN)).json()["ok"]
    r = await try_(
        api,
        "salesforce",
        "soql_query",
        soql="SELECT Id, Name, StageName FROM Opportunity WHERE StageName = 'Negotiation'",
    )
    recs = r.json()["result"]["records"]
    assert recs == [{"Id": "006A000001AcmeOA", "Name": "Globex fleet renewal", "StageName": "Negotiation"}]
    r = await try_(api, "salesforce", "search_records", text="globex")
    assert len(r.json()["result"]["searchRecords"]) >= 2
    r = await try_(api, "salesforce", "create_record", object="Case", fields={"Subject": "Agent test"})
    rid = r.json()["result"]["id"]
    r = await try_(api, "salesforce", "get_record", object="Case", id=rid)
    assert r.json()["result"]["Subject"] == "Agent test"
    r = await try_(api, "salesforce", "soql_query", soql="SELECT Id FROM User")
    assert r.status_code == 403


async def test_external_mcp_server(api):
    await make(
        api, type="mcp", name="Status page", settings={"url": f"{M}/mcp", "auth": "bearer", "token": "demo-mcp-token"}
    )
    r = await api.post("/api/connections/status-page/test", headers=ADMIN)
    body = r.json()
    assert body["ok"] and "2 tools" in body["message"]
    conn = body["connection"]
    assert conn["enabled_actions"] == ["get_service_status"]
    assert {a["name"]: a["write"] for a in conn["actions"]} == {"get_service_status": False, "post_status_update": True}
    r = await try_(api, "status-page", "get_service_status", service="vpn")
    assert r.json()["result"] == {"vpn": "degraded"}
    r = await try_(api, "status-page", "post_status_update", service="vpn", status="operational")
    assert r.status_code == 403


async def test_hub_as_mcp_server(api):
    await make(api, type="microsoft-graph", name="Entra ID", settings=GRAPH)
    await make(
        api,
        type="salesforce",
        name="Sales",
        workspaces=["sales"],
        settings={
            "login_url": f"{M}/salesforce",
            "client_id": "posterra-demo",
            "client_secret": "posterra-demo-secret",
        },
    )
    builder = {"Authorization": f"Bearer {token('sam', ('posterra-builder',), ['/workspaces/it'])}"}

    async def rpc(path, method, params=None, headers=builder):
        r = await api.post(
            path, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
        )
        assert r.status_code == 200, r.text
        return r.json()

    init = await rpc(
        "/mcp/entra-id",
        "initialize",
        {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
    )
    assert init["result"]["capabilities"] == {"tools": {"listChanged": False}}
    r = await api.post("/mcp/entra-id", headers=builder, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert r.status_code == 202
    tools = (await rpc("/mcp/entra-id", "tools/list"))["result"]["tools"]
    assert "find_users" in {t["name"] for t in tools}
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    out = await rpc(
        "/mcp/entra-id", "tools/call", {"name": "get_user", "arguments": {"user": "avery.chen@acme.example"}}
    )
    assert out["result"]["structuredContent"]["jobTitle"] == "Chief Operating Officer"
    # The IT builder doesn't see the sales workspace's Salesforce connection.
    names = {t["name"] for t in (await rpc("/mcp", "tools/list"))["result"]["tools"]}
    assert "entra-id__find_users" in names and not any(n.startswith("sales__") for n in names)
    seller = {"Authorization": f"Bearer {token('riley', ('posterra-builder',), ['/workspaces/sales'])}"}
    names = {t["name"] for t in (await rpc("/mcp", "tools/list", headers=seller))["result"]["tools"]}
    assert "sales__soql_query" in names
    viewer = {"Authorization": f"Bearer {token('v', ('posterra-viewer',))}"}
    r = await api.post("/mcp", headers=viewer, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 403


async def test_guided_coding_keys_get_only_read_tools(api):
    """A coding-tools key whose organisation level is Guided sees and calls
    only tools that read (phase 4 of docs/posterra-code-next.md)."""
    import hashlib
    import json as _json

    from posterra_platform import coding_keys

    await make(
        api,
        type="microsoft-graph",
        name="Entra ID",
        allow_write=True,
        workspaces=["it"],
        enabled_actions=["find_users", "add_group_member"],
        settings=GRAPH,
    )
    key = "sk-sam-coding-key-0123456789"
    async with db.sessions()() as s:
        s.add(
            db.ApiKey(
                id="k-sam",
                name=coding_keys.KEY_NAME,
                owner_type="user",
                owner="sam",
                key_token=hashlib.sha256(key.encode()).hexdigest(),
                models=[],
                status="active",
                lineage_id="k-sam",
                groups=["workspaces/it"],
            )
        )
        await s.commit()
    by_key = {"Authorization": f"Bearer {key}"}

    async def names():
        r = await api.post("/mcp", headers=by_key, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r.status_code == 200, r.text
        return {t["name"] for t in r.json()["result"]["tools"]}

    assert {"entra-id__find_users", "entra-id__add_group_member"} <= await names()
    for level in ("guided", "standard"):
        async with db.sessions()() as s:
            row = await s.get(db.Setting, "ide.settings") or db.Setting(key="ide.settings")
            row.value = _json.dumps({"levels": {"default": "", "groups": {"workspaces/it": level}}})
            s.add(row)
            await s.commit()
        got = await names()
        assert "entra-id__find_users" in got
        assert ("entra-id__add_group_member" in got) == (level != "guided")
    # Calling a hidden tool doesn't work either.
    async with db.sessions()() as s:
        row = await s.get(db.Setting, "ide.settings")
        row.value = _json.dumps({"levels": {"default": "guided", "groups": {}}})
        await s.commit()
    call = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "entra-id__add_group_member", "arguments": {"group": "g", "user": "u"}},
    }
    r = await api.post("/mcp", headers=by_key, json=call)
    assert r.json()["error"]["message"].startswith("Unknown tool")


async def test_studio_flows_draft_vs_published(api):
    await make(
        api,
        type="microsoft-graph",
        name="Entra ID",
        allow_write=True,
        workspaces=["it"],
        enabled_actions=["find_users", "add_group_member"],
        settings=GRAPH,
    )
    # Draft flow: reads only, whatever the workspace
    tools = (await api.get("/internal/connectors/tools?flow_id=draft-1", headers=INTERNAL)).json()
    assert [a["name"] for a in tools[0]["actions"]] == ["find_users"]
    r = await api.post(
        "/internal/connectors/entra-id/run",
        headers=INTERNAL,
        json={"action": "add_group_member", "flow_id": "draft-1", "args": {"group_id": "g-2003", "user": "u-1003"}},
    )
    assert r.status_code == 403 and "Draft" in r.json()["detail"]
    # Published agents: their workspace decides
    async with db.sessions()() as s:
        s.add(db.Agent(flow_id="f-it", name="IT helper", owner="sam", workspace="it"))
        s.add(db.Agent(flow_id="f-sales", name="Sales helper", owner="riley", workspace="sales"))
        await s.commit()
    r = await api.post(
        "/internal/connectors/entra-id/run",
        headers=INTERNAL,
        json={"action": "add_group_member", "flow_id": "f-it", "args": {"group_id": "g-2003", "user": "u-1003"}},
    )
    assert r.status_code == 200, r.text
    assert (await api.get("/internal/connectors/tools?flow_id=f-sales", headers=INTERNAL)).json() == []
    r = await api.post(
        "/internal/connectors/entra-id/run",
        headers=INTERNAL,
        json={"action": "find_users", "flow_id": "f-sales", "args": {"query": "sam"}},
    )
    assert r.status_code == 403
    calls = (await api.get("/api/connector-calls", headers=ADMIN)).json()
    assert calls[1]["agent"] == "IT helper" and calls[1]["workspace"] == "it"
    assert (await api.get("/internal/connectors/tools")).status_code == 401


async def test_rate_limit(api):
    await make(api, type="microsoft-graph", name="Entra ID", rate_limit=2, settings=GRAPH)
    for _ in range(2):
        assert (await try_(api, "entra-id", "find_users", query="sam")).status_code == 200
    r = await try_(api, "entra-id", "find_users", query="sam")
    assert r.status_code == 429


async def test_rest_paths(api):
    await make(
        api,
        type="rest",
        name="Mock graph rest",
        enabled_actions=["get"],
        settings={
            "base_url": f"{M}/servicenow/api/now",
            "auth": "basic",
            "username": "posterra.integration",
            "password": "demo-password",
            "allowed_paths": "/table/incident",
            "test_path": "/table/incident",
        },
    )
    assert (await api.post("/api/connections/mock-graph-rest/test", headers=ADMIN)).json()["ok"]
    r = await try_(api, "mock-graph-rest", "get", path="/table/incident", query={"sysparm_limit": "1"})
    assert len(r.json()["result"]["result"]) == 1
    for bad in (
        "/table/sys_user",
        "/table/incident/../sys_user",
        "http://evil/x",
        "/table/incident/%2e%2e/sys_user",
        "/table/incident/..%2fsys_user",
        "/table/incident?x=/../sys_user",
    ):
        r = await try_(api, "mock-graph-rest", "get", path=bad)
        assert r.status_code in (400, 403), bad


async def test_entra_sign_in_wizard_reuses_graph_app(api):
    await make(api, type="microsoft-graph", name="Entra ID", settings=GRAPH)
    r = await api.get("/api/identity/entra", headers=ADMIN)
    assert r.json()["configured"] is False
    assert r.json()["redirect_uri"].endswith("/realms/posterra/broker/entra/endpoint")
    r = await api.put(
        "/api/identity/entra",
        headers=ADMIN,
        json={
            "from_connection": "entra-id",
            "group_mappings": [{"entra_group_id": "g-2004", "posterra_group": "posterra-builders"}],
        },
    )
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["configured"] and st["tenant_id"] == "acme-tenant" and st["client_id"] == "posterra-demo"
    assert st["group_mappings"] == [{"entra_group_id": "g-2004", "posterra_group": "posterra-builders"}]
    stored = api.fake_kc.idps["entra"]["config"]
    assert stored["clientSecret"] == "posterra-demo-secret"
    # Update without a secret keeps the stored one and replaces mappers
    r = await api.put(
        "/api/identity/entra",
        headers=ADMIN,
        json={
            "tenant_id": "acme-tenant",
            "client_id": "posterra-demo",
            "group_mappings": [{"entra_group_id": "g-2001", "posterra_group": "posterra-platform-admins"}],
        },
    )
    assert r.json()["group_mappings"] == [{"entra_group_id": "g-2001", "posterra_group": "posterra-platform-admins"}]
    assert api.fake_kc.idps["entra"]["config"]["clientSecret"] == "posterra-demo-secret"
    r = await api.put(
        "/api/identity/entra",
        headers=ADMIN,
        json={
            "tenant_id": "t",
            "client_id": "c",
            "group_mappings": [{"entra_group_id": "x", "posterra_group": "root"}],
        },
    )
    assert r.status_code == 400


async def test_seed_from_chart_once(api):
    import json

    from posterra_platform.routers.connections import seed

    items = [{"type": "microsoft-graph", "name": "Entra ID (demo)", "settings": GRAPH}]
    async with db.sessions()() as s:
        assert await seed(s, config.get_settings(), json.dumps(items)) == 1
        assert await seed(s, config.get_settings(), json.dumps(items)) == 0
    conns = (await api.get("/api/connections", headers=ADMIN)).json()
    assert [c["id"] for c in conns] == ["entra-id-demo"] and conns[0]["secrets"]["client_secret"] == "set"


async def test_policies_at_connector_actions(api):
    """Posterra's Rego policies run before every Hub action: from the console,
    Studio agents and MCP clients. Gateway-only policies don't apply here."""
    from posterra_platform.policy import engine, service

    e = engine.RegoCpp()
    service.set_engine(e)
    try:
        await make(
            api,
            type="microsoft-graph",
            name="Entra ID",
            allow_write=True,
            workspaces=["it"],
            enabled_actions=["find_users", "add_group_member"],
            settings=GRAPH,
        )
        async with db.sessions()() as s:
            s.add(db.Agent(flow_id="f-it", name="IT helper", owner="sam", workspace="it"))
            await s.commit()

        async def publish(body, mode="enforce"):
            r = await api.post("/api/policies", json=body, headers=ADMIN)
            assert r.status_code == 201, r.text
            pid = r.json()["id"]
            r = await api.post(f"/api/policies/{pid}/replay", json={"days": 7}, headers=ADMIN)
            await service.wait_for_replay(pid)
            r = await api.post(f"/api/policies/{pid}/publish", json={"mode": mode}, headers=ADMIN)
            assert r.status_code == 200, r.text
            return r.json()

        # A gateway-only policy that denies everything leaves connector actions alone
        everything = await publish({"name": "Nothing", "rego": 'deny contains "no" if { true }'})
        assert everything["points"] == ["gateway"]
        assert (await try_(api, "entra-id", "find_users", query="sam")).status_code == 200

        # Block secrets applies at every point; the arguments are checked
        p = await publish({"name": "Block secrets", "template": "block-secrets"}, mode="monitor")
        assert p["points"] == ["connector", "gateway", "ide"]
        assert (await try_(api, "entra-id", "find_users", query="AKIAIOSFODNN7EXAMPLE")).status_code == 200
        await api.post(f"/api/policies/{p['id']}/mode", json={"mode": "enforce"}, headers=ADMIN)
        r = await try_(api, "entra-id", "find_users", query="AKIAIOSFODNN7EXAMPLE")
        assert r.status_code == 403 and "Blocked by Posterra policy: contains a secret" in r.json()["detail"], r.text
        assert (await try_(api, "entra-id", "find_users", query="sam")).status_code == 200
        o = (await api.get("/api/policies", headers=ADMIN)).json()
        d = o["decisions"][0]
        assert (d["point"], d["target"], d["mode"]) == ("connector", "entra-id.find_users", "enforce")
        assert o["decisions"][1]["mode"] == "monitor"
        calls = (await api.get("/api/connector-calls", headers=ADMIN)).json()
        assert calls[1]["outcome"] == "denied" and "AKIA" not in str(calls)

        # MCP clients can only read; a published Studio agent can still write
        ro = await publish({"name": "MCP read only", "template": "mcp-read-only"})
        assert ro["last_replay"]["points"] == ["connector"]
        args = {"group_id": "g-2003", "user": "u-1003"}
        r = await api.post(
            "/internal/connectors/entra-id/run",
            headers=INTERNAL,
            json={"action": "add_group_member", "flow_id": "f-it", "args": args},
        )
        assert r.status_code == 200, r.text
        builder = {"Authorization": f"Bearer {token('sam', ('posterra-builder',), ['/workspaces/it'])}"}
        r = await api.post(
            "/mcp/entra-id",
            headers=builder,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "add_group_member", "arguments": args},
            },
        )
        assert "MCP clients can't run add_group_member on entra-id" in r.text, r.text

        # Replay at the connector point reads the Hub's call log (no arguments kept)
        r = await api.put(
            f"/api/policies/{ro['id']}",
            json={"draft": 'deny contains "writes" if { input.access == "write" }'},
            headers=ADMIN,
        )
        assert r.json()["replay_stale"]
        await api.post(f"/api/policies/{ro['id']}/replay", json={"days": 7}, headers=ADMIN)
        await service.wait_for_replay(ro["id"])
        rep = (await api.get(f"/api/policies/{ro['id']}", headers=ADMIN)).json()["last_replay"]
        assert rep["status"] == "done" and rep["by_source"] == {"connector": 2}, rep
        assert {x["target"] for x in rep["examples"]} == {"entra-id.add_group_member"}
        assert {x["via"] for x in rep["examples"]} == {"flow", "mcp"}
        # Changing where a policy applies also needs a new replay
        r = await api.put(f"/api/policies/{ro['id']}", json={"draft_points": ["gateway", "connector"]}, headers=ADMIN)
        assert r.json()["replay_stale"] and r.json()["unpublished_changes"]
        r = await api.put(f"/api/policies/{ro['id']}", json={"draft_points": ["agents"]}, headers=ADMIN)
        assert r.status_code == 422

        # The Hub in its own pod asks the Platform API; if that can't answer,
        # POSTERRA_POLICY_FAIL_OPEN decides.
        os.environ["POSTERRA_POLICY_CHECK_URL"] = "http://127.0.0.1:9"
        os.environ["POSTERRA_POLICY_FAIL_OPEN"] = "false"
        config.get_settings.cache_clear()
        r = await try_(api, "entra-id", "find_users", query="sam")
        assert r.status_code == 503 and "policy check is unavailable" in r.json()["detail"], r.text
        os.environ["POSTERRA_POLICY_FAIL_OPEN"] = "true"
        config.get_settings.cache_clear()
        assert (await try_(api, "entra-id", "find_users", query="AKIAIOSFODNN7EXAMPLE")).status_code == 200
    finally:
        os.environ.pop("POSTERRA_POLICY_CHECK_URL", None)
        os.environ.pop("POSTERRA_POLICY_FAIL_OPEN", None)
        config.get_settings.cache_clear()
        service.set_engine(None)
        await e.close()


def test_policy_request_shape():
    conn = db.Connection(id="sales", type="salesforce", name="Sales")
    action = hub.Action("update_record", "Update a record", "", {}, write=True)
    flow = hub.Caller(
        via="flow", name="flow:f1", workspaces=frozenset({"sales"}), agent="Quote helper", published=False
    )
    body = hub.policy_request(conn, action, flow, {"id": "006", "fields": {"Email": "jane@example.com"}})
    assert body["agent"] == "Quote helper" and body["user"] == "" and body["agent_stage"] == "draft"
    assert (body["access"], body["via"], body["connector"]) == ("write", "flow", "salesforce")
    assert "jane@example.com" in body["text"]
    mcp = hub.Caller(via="mcp", name="sam", workspaces=frozenset({"it", "sales"}))
    body = hub.policy_request(conn, action, mcp, {})
    assert (body["user"], body["workspace"], body["agent_stage"], body["text"]) == ("sam", "it,sales", "", "")
