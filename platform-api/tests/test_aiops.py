"""AIOps copilot (tool-calling loop over Posterra's records, incidents an admin
opens) and the My AI page every signed-in person sees."""

import json
import os
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from sqlalchemy import select

os.environ.update(
    POSTERRA_AUTH_INSECURE_DEV="true",
    POSTERRA_ENCRYPTION_KEY="test-encryption-key",
    POSTERRA_INTERNAL_TOKEN="test-internal",
    POSTERRA_CONNECTOR_HUB_URL="",
)

from posterra_platform import config, db, deps, mock_saas  # noqa: E402
from posterra_platform.aiops import tools  # noqa: E402
from posterra_platform.connectors import hub  # noqa: E402
from posterra_platform.policy import service as policy  # noqa: E402

M = "http://mock"
SECRET = "my salary review notes"


def auth(username="admin", roles=("posterra-platform-admin",), email=""):
    claims = {
        "sub": f"sub-{username}",
        "preferred_username": username,
        "email": email,
        "realm_access": {"roles": list(roles)},
    }
    return {"Authorization": f"Bearer {jwt.encode(claims, 'x' * 32, algorithm='HS256')}"}


ADMIN = auth()
SAM = auth("sam", ("posterra-builder",), "sam@acme.example")
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"


def tool_call(i, name, args):
    return {"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class FakeGateway:
    """Plays a model that calls tools, proposes an incident, then answers."""

    def __init__(self):
        self.bodies, self.script, self.fail = [], [], False

    async def chat(self, body, timeout=120):
        if self.fail:
            from posterra_platform.adapters.litellm import GatewayError

            raise GatewayError("The gateway did not answer (ConnectError).")
        self.bodies.append(json.loads(json.dumps(body)))
        assert body["metadata"]["posterra_copilot"] and body["tools"]
        msg = self.script.pop(0) if self.script else {"content": "Done."}
        return {"choices": [{"message": {"role": "assistant", **msg}}]}, {}

    async def close(self):
        pass


@pytest.fixture
async def api(tmp_path):
    os.environ["POSTERRA_CONNECTOR_SECRET_DIR"] = str(tmp_path)
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/a.db")
    await db.create_schema()
    policy.set_engine(None)
    gw = FakeGateway()
    deps.set_adapters(deps.Adapters(gateway=gw, identity=None, kube=None, builder=None))
    hub.set_transport(httpx.ASGITransport(app=mock_saas.app))
    await mock_saas.reset()
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        client.gw = gw
        yield client
    hub.set_transport(None)


def day(n):
    d = (datetime.now(UTC) - timedelta(days=n)).date()
    return datetime(d.year, d.month, d.day, 12, tzinfo=UTC)


async def seed():
    async with db.sessions()() as s:
        s.add_all([db.Alias(name="agent-default"), db.Alias(name="embed", type="embedding")])
        rid = 0
        # A steady week, then a jump in the sales workspace yesterday
        for n in range(2, 9):
            for ws in ("sales", "it"):
                rid += 1
                s.add(
                    db.PromptRecord(
                        record_id=f"r{rid}",
                        received_at=day(n),
                        workspace=ws,
                        user="sam",
                        model_alias="agent-default",
                        provider="anthropic",
                        cost=1.0,
                    )
                )
        for i in range(12):
            rid += 1
            s.add(
                db.PromptRecord(
                    record_id=f"r{rid}",
                    received_at=day(1),
                    workspace="sales",
                    user="pat",
                    key_alias="pipeline-bot",
                    model_alias="agent-default",
                    provider="anthropic",
                    cost=2.0,
                    status="failed" if i < 3 else "ok",
                    error="RateLimitError: anthropic 429" if i < 3 else "",
                    prompt=[{"role": "user", "content": SECRET}],
                )
            )
        s.add(db.AuditEvent(actor="admin", action="gateway.alias.update", target="agent-default", at=day(1)))
        await s.commit()


async def test_explain_spend_change_finds_the_contributor(api):
    await seed()
    async with db.sessions()() as s:
        out = await tools.explain_spend_change(s, {"day": day(1).date().isoformat(), "baseline_days": 7})
    assert out["spend_usd"] == 24.0 and out["baseline_spend_usd"] == 2.0
    top = out["contributors"]["workspace"][0]
    assert top["name"] == "sales" and top["change_usd"] == 23.0
    assert out["contributors"]["user"][0]["name"] == "pat"
    assert out["changes_around_then"][0]["action"] == "gateway.alias.update"
    assert SECRET not in json.dumps(out)


async def test_copilot_answers_with_tools_and_proposes_an_incident(api):
    await seed()
    assert (await api.post("/api/copilot/ask", json={"question": "hi"}, headers=SAM)).status_code == 403
    api.gw.script = [
        {
            "content": "",
            "tool_calls": [
                tool_call(1, "explain_spend_change", {"day": day(1).date().isoformat()}),
                tool_call(2, "failures", {"days": 3}),
            ],
        },
        {
            "content": "",
            "tool_calls": [
                tool_call(3, "no_such_tool", {}),
                tool_call(
                    4,
                    "propose_incident",
                    {
                        "short_description": "Anthropic rate limits in sales",
                        "description": "3 calls failed with 429.",
                        "urgency": "2",
                    },
                ),
            ],
        },
        {"content": "Spend rose to $24 because the sales workspace (pat, pipeline-bot) jumped."},
    ]
    r = await api.post(
        "/api/copilot/ask",
        json={"question": "Why did spend spike yesterday?", "history": [{"role": "user", "content": "earlier"}]},
        headers=ADMIN,
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["answer"].startswith("Spend rose to $24")
    assert [s["tool"] for s in out["steps"]] == ["explain_spend_change", "failures", "no_such_tool", "propose_incident"]
    assert out["steps"][2]["summary"].startswith("There is no tool")
    assert out["incident"] == {
        "short_description": "Anthropic rate limits in sales",
        "description": "3 calls failed with 429.",
        "urgency": "2",
    }
    first, second = api.gw.bodies[0], api.gw.bodies[1]
    assert first["model"] == "agent-default" and first["messages"][1] == {"role": "user", "content": "earlier"}
    tool_msgs = [m for m in second["messages"] if m["role"] == "tool"]
    assert '"change_usd":23.0' in tool_msgs[0]["content"] and "RateLimitError" in tool_msgs[1]["content"]
    assert all(SECRET not in m.get("content", "") for m in second["messages"])

    # Settings: alias must be a chat alias
    assert (await api.put("/api/copilot/settings", json={"alias": "embed"}, headers=ADMIN)).status_code == 400
    assert (
        await api.post("/api/copilot/ask", json={"question": "x", "alias": "embed"}, headers=ADMIN)
    ).status_code == 400
    api.gw.fail = True
    r = await api.post("/api/copilot/ask", json={"question": "x"}, headers=ADMIN)
    assert r.status_code == 502 and "did not answer" in r.text
    api.gw.fail = False
    api.gw.script = [{"content": "", "tool_calls": [tool_call(9, "budgets", {})]}] * 7
    r = await api.post("/api/copilot/ask", json={"question": "loop"}, headers=ADMIN)
    assert r.status_code == 502 and "didn't finish" in r.text

    async with db.sessions()() as s:
        asks = (await s.scalars(select(db.AuditEvent).where(db.AuditEvent.action == "copilot.ask"))).all()
    assert [a.outcome for a in asks] == ["ok", "failed", "failed"] and asks[0].detail["incident_proposed"]


async def test_admin_opens_the_proposed_incident(api):
    r = await api.post(
        "/api/connections",
        headers=ADMIN,
        json={
            "type": "servicenow",
            "name": "ServiceNow",
            "allow_write": True,
            "enabled_actions": ["create_incident"],
            "settings": {
                "instance_url": f"{M}/servicenow",
                "auth": "basic",
                "username": "posterra.integration",
                "password": "demo-password",
            },
        },
    )
    assert r.status_code == 201, r.text
    async with db.sessions()() as s:
        s.add(db.Alias(name="agent-default"))
        await s.commit()
    ov = (await api.get("/api/copilot", headers=ADMIN)).json()
    assert (
        ov["servicenow"] == [{"id": "servicenow", "name": "ServiceNow", "ready": True}]
        and ov["settings"]["alias"] == "agent-default"
    )

    body = {
        "connection_id": "servicenow",
        "short_description": "Anthropic rate limits in sales",
        "description": "3 calls failed.",
        "urgency": "2",
        "trace_ids": [TRACE, "not-a-trace"],
    }
    r = await api.post("/api/copilot/incident", json=body, headers=ADMIN)
    assert r.status_code == 201, r.text
    assert r.json()["number"].startswith("INC") and r.json()["trace_ids"] == [TRACE]
    created = mock_saas.DB["incident"][-1]
    assert TRACE in created["description"] and "AIOps copilot by admin" in created["description"]
    assert (await api.post("/api/copilot/incident", json=body, headers=SAM)).status_code == 403


async def test_my_ai_shows_your_own_use_only(api):
    await seed()
    async with db.sessions()() as s:
        s.add_all(
            [
                db.ApiKey(
                    id="k-sam",
                    name="Sam's laptop",
                    owner_type="user",
                    owner="sam",
                    key_hint="sk-...a1",
                    budget_usd=20,
                    status="active",
                ),
                db.ApiKey(id="k-pat", name="Pat's key", owner_type="user", owner="pat", status="active"),
                db.PromptRecord(
                    record_id="rk",
                    received_at=day(0),
                    user="sam",
                    posterra_key_id="k-sam",
                    cost=0.5,
                    model_alias="agent-default",
                ),
                db.Policy(
                    id="p1",
                    name="No secrets",
                    description="Blocks API keys in prompts",
                    rego="package x",
                    mode="enforce",
                    version=1,
                    points=["gateway"],
                ),
                db.Policy(id="p2", name="Draft only", rego="", mode="draft", version=0),
                db.PolicyDecision(
                    policy_id="p1",
                    mode="enforce",
                    action="deny",
                    user="sam",
                    reasons=["An API key was found"],
                    model="agent-default",
                ),
                db.PolicyDecision(policy_id="p1", mode="enforce", action="deny", user="pat", reasons=["other"]),
                db.EstateApp(id="chatgpt", name="ChatGPT", status="sanctioned"),
                db.EstateApp(id="otter", name="Otter", status="blocked"),
                db.EstateUse(app_id="chatgpt", user="sam@acme.example", source="entra-signin"),
                db.EstateUse(app_id="otter", user="pat@acme.example", source="entra-signin"),
            ]
        )
        await s.commit()
    r = await api.get("/api/my-ai", headers=SAM)
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["usage"]["calls"] == 15 and me["usage"]["spend_usd"] == 14.5
    assert [k["name"] for k in me["keys"]] == ["Sam's laptop"] and me["keys"][0]["spent_30d_usd"] == 0.5
    assert [p["name"] for p in me["policies"]] == ["No secrets"]
    assert len(me["decisions"]) == 1 and me["decisions"][0]["reasons"] == ["An API key was found"]
    assert me["apps"] == [
        {
            "name": "ChatGPT",
            "status": "sanctioned",
            "label": "Approved",
            "last_seen": me["apps"][0]["last_seen"],
            "note": "",
        }
    ]
    assert me["record"] == {"enabled": True, "retention_days": 365}
    assert SECRET not in r.text and "pat" not in json.dumps(me["usage"])
