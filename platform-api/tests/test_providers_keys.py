"""Cloud providers and central key management, against a fake LiteLLM.

No real provider keys: provider model lists and LiteLLM are mocked with
httpx.MockTransport.
"""

import json
import os
from datetime import timedelta

import httpx
import jwt
import pytest
from sqlalchemy import select

from posterra_platform import db, providers
from posterra_platform.adapters.litellm import LiteLLM
from posterra_platform.config import get_settings
from posterra_platform.deps import Adapters, set_adapters


class FakeLiteLLM:
    """Just enough of LiteLLM's open source management API."""

    def __init__(self):
        self.deployments: list[dict] = []
        self.keys: dict[str, dict] = {}
        self.teams: dict[str, dict] = {}
        self.fallbacks = None
        self.tests: list[dict] = []
        self.n = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if path == "/model/info":
            return httpx.Response(200, json={"data": self.deployments})
        if path == "/model/new":
            self.n += 1
            info = {**body["model_info"], "id": f"d{self.n}"}
            self.deployments.append({**body, "model_info": info})
            return httpx.Response(200, json={})
        if path == "/model/delete":
            self.deployments = [d for d in self.deployments if d["model_info"]["id"] != body["id"]]
            return httpx.Response(200, json={})
        if path == "/config/update":
            self.fallbacks = body["router_settings"]["fallbacks"]
            return httpx.Response(200, json={})
        if path == "/health/test_connection":
            self.tests.append(body)
            ok = body["litellm_params"].get("api_key") != "bad"
            return httpx.Response(200, json={"status": "success" if ok else "error", "result": {"error": "401 nope"}})
        if path == "/key/generate":
            self.n += 1
            token = f"hash{self.n}"
            self.keys[token] = {**body, "token": token, "spend": 0.0, "blocked": False}
            return httpx.Response(200, json={"key": f"sk-posterra-secret-{self.n:04d}", "token": token})
        if path == "/key/update":
            self.keys[body["key"]].update({k: v for k, v in body.items() if k != "key"})
            return httpx.Response(200, json={})
        if path == "/key/delete":
            for k in body["keys"]:
                self.keys.pop(k, None)
            return httpx.Response(200, json={})
        if path == "/key/info":
            return httpx.Response(200, json={"info": self.keys.get(request.url.params["key"], {})})
        if path == "/key/list":
            # Like the real gateway: at most 100 per page.
            size, page = int(request.url.params.get("size", 10)), int(request.url.params.get("page", 1))
            if size > 100:
                return httpx.Response(422, json={"detail": "size must be <= 100"})
            rows = list(self.keys.values())
            pages = max(1, -(-len(rows) // size))
            return httpx.Response(
                200, json={"keys": rows[(page - 1) * size : page * size], "total_pages": pages, "current_page": page}
            )
        if path == "/team/info":
            tid = request.url.params["team_id"]
            if tid not in self.teams:
                return httpx.Response(404, json={})
            return httpx.Response(200, json={"team_info": self.teams[tid]})
        if path == "/team/new":
            self.teams[body["team_id"]] = {**body, "spend": 0.0}
            return httpx.Response(200, json={})
        if path == "/team/update":
            self.teams[body["team_id"]].update(body)
            return httpx.Response(200, json={})
        if path == "/spend/logs":
            return httpx.Response(200, json=[{"startTime": "2026-11-30T00:00:00Z", "model": "x", "spend": 0.01}])
        return httpx.Response(404, json={"detail": f"fake has no {path}"})


class FakeIdentity:
    async def users(self, search=""):
        return [{"username": "dana"}]

    async def workspaces(self):
        return [{"name": "finance", "id": "g1"}]

    async def close(self):
        pass


class Dummy:
    available = False

    async def close(self):
        pass


ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}


@pytest.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTERRA_AUTH_INSECURE_DEV", "true")
    monkeypatch.setenv("POSTERRA_ENCRYPTION_KEY", "test-secret")
    monkeypatch.setenv("POSTERRA_CONSOLE_DIR", str(tmp_path / "none"))
    get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    await db.create_schema()
    fake = FakeLiteLLM()
    gw = LiteLLM("http://litellm", "master", transport=httpx.MockTransport(fake.handler))
    set_adapters(Adapters(gateway=gw, identity=FakeIdentity(), kube=Dummy(), builder=Dummy()))  # type: ignore[arg-type]
    from posterra_platform.main import create_app

    app = create_app()
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", headers=ADMIN)
    yield client, fake
    await client.aclose()
    get_settings.cache_clear()
    os.environ.pop("POSTERRA_AUTH_INSECURE_DEV", None)


# ------------------------------------------------------------------ catalog
def test_catalog_params():
    p = providers.get("azure")
    config, secrets = providers.split_fields(
        p, {"api_base": "https://r.openai.azure.com/", "api_key": "k" * 20, "unknown": "x"}
    )
    assert config == {"api_base": "https://r.openai.azure.com"} and secrets == {"api_key": "k" * 20}
    params = providers.litellm_params(p, config, secrets, "my-gpt")
    assert params == {
        "model": "azure/my-gpt",
        "api_base": "https://r.openai.azure.com",
        "api_key": "k" * 20,
        "api_version": "2024-10-21",
    }
    assert providers.missing_fields(providers.get("bedrock"), {}, {"aws_access_key_id": "a"}) == ["Secret access key"]
    vertex = providers.litellm_params(
        providers.get("vertex"), {"vertex_project": "p"}, {"vertex_credentials": "{}"}, "gemini-2.5-pro"
    )
    assert vertex["model"] == "vertex_ai/gemini-2.5-pro" and vertex["vertex_location"] == "global"
    assert providers.alias_slug("us.anthropic.claude-sonnet-5-5") == "claude-sonnet-5-5"
    assert providers.alias_slug("openai/gpt-oss-120b") == "gpt-oss-120b"


async def test_discovery_parsers():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.anthropic.com":
            assert req.headers["x-api-key"] == "good"
            return httpx.Response(
                200, json={"data": [{"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5"}]}
            )
        if req.url.host == "dbc.cloud.databricks.com":
            assert req.url.path == "/api/2.0/serving-endpoints"
            return httpx.Response(
                200,
                json={
                    "endpoints": [
                        {"name": "databricks-claude", "task": "llm/v1/chat"},
                        {"name": "databricks-gte", "task": "llm/v1/embeddings"},
                        {"name": "my-sklearn", "task": ""},
                        {"name": "vision", "task": "image/v1"},
                    ]
                },
            )
        return httpx.Response(401)

    t = httpx.MockTransport(handler)
    got = await providers.discover(providers.get("anthropic"), {}, {"api_key": "good"}, transport=t)
    assert got == [{"id": "claude-sonnet-5-5", "type": "chat", "label": "Claude Sonnet 5.5"}]
    with pytest.raises(providers.ProviderError, match="refused"):
        await providers.discover(providers.get("openai"), {}, {"api_key": "bad"}, transport=t)
    dbx = await providers.discover(
        providers.get("databricks"),
        {"api_base": "https://dbc.cloud.databricks.com/serving-endpoints"},
        {"api_key": "x"},
        transport=t,
    )
    assert [(m["id"], m["type"]) for m in dbx] == [
        ("databricks-claude", "chat"),
        ("databricks-gte", "embedding"),
        ("my-sklearn", "chat"),
    ]


# ------------------------------------------------------------------ providers API
async def test_guided_local_fallback_creates_and_reuses_alias(env):
    client, fake = env
    async with db.sessions()() as session:
        session.add_all(
            [
                db.ModelServer(id="cloud", name="Cloud", kind="cloud"),
                db.ModelServer(id="local", name="Local", kind="ollama", url="http://ollama:11434"),
            ]
        )
        await session.flush()
        session.add_all(
            [
                db.ProviderConfig(server_id="cloud", provider="openai"),
                db.Model(id="chat-cloud", server_id="cloud", source="gpt", served_name="gpt", type="chat"),
                db.Model(id="chat-local", server_id="local", source="qwen", served_name="qwen", type="chat"),
                db.Model(id="embed-local", server_id="local", source="embed", served_name="embed", type="embedding"),
                db.Alias(name="agent-default", type="chat", model_ids=["chat-cloud"], fallbacks=["other-local"]),
                db.Alias(name="other-local", type="chat", model_ids=["chat-local"], fallbacks=["retired"]),
                db.Alias(name="agent-default-local", type="chat", model_ids=["chat-cloud"]),
            ]
        )
        await session.commit()

    url = "/api/gateway/aliases/agent-default/local-fallback"
    for model in ("chat-cloud", "embed-local", "missing"):
        r = await client.post(url, json={"model_id": model})
        assert r.status_code == 400, r.text

    for _ in range(2):
        r = await client.post(url, json={"model_id": "chat-local"})
        assert r.status_code == 200, r.text
        assert r.json() == {"fallback": "agent-default-local-2"}
        assert fake.fallbacks == [{"agent-default": ["agent-default-local-2", "other-local"]}]

    route = next(d for d in fake.deployments if d["model_name"] == "agent-default-local-2")
    assert route["model_info"]["posterra_model_id"] == "chat-local"
    assert route["litellm_params"]["model"] == "ollama_chat/qwen"
    assert (await client.get("/api/gateway")).json()["aliases"][0]["models"][0]["id"] == "chat-cloud"


async def test_provider_lifecycle(env, monkeypatch):
    client, fake = env

    async def fake_discover(provider, config, secrets, transport=None):
        if secrets.get("api_key") != "sk-ant-good-key-123456":
            raise providers.ProviderError("Anthropic refused the credentials (401). Check the key.")
        return [{"id": "claude-sonnet-5-5", "type": "chat", "label": "Claude Sonnet 5.5"}]

    monkeypatch.setattr(providers, "discover", fake_discover)

    r = await client.get("/api/providers")
    assert {p["id"] for p in r.json()["catalog"]} >= {"anthropic", "openai", "azure", "bedrock", "vertex", "databricks"}

    # test before saving: bad key, then good key
    r = await client.post("/api/providers/test", json={"provider": "anthropic", "values": {"api_key": "nope"}})
    assert r.json()["ok"] is False and "refused" in r.json()["message"]
    good = {"api_key": "sk-ant-good-key-123456"}
    r = await client.post("/api/providers/test", json={"provider": "anthropic", "values": good})
    assert r.json()["ok"] is True and r.json()["models_found"] == 1

    r = await client.post("/api/providers", json={"provider": "anthropic", "values": good})
    assert r.status_code == 200, r.text
    acct = r.json()
    assert acct["secrets"]["api_key"] == {"set": True, "hint": "3456"}
    assert "sk-ant-good-key-123456" not in r.text  # write-only

    # stored encrypted
    async with db.sessions()() as s:
        cfg = (await s.scalars(select(db.ProviderConfig))).one()
        assert "sk-ant" not in cfg.credentials_encrypted

    r = await client.get(f"/api/providers/{acct['id']}/discover")
    assert r.json()["source"] == "provider"
    assert r.json()["models"][0] == {
        "id": "claude-sonnet-5-5",
        "type": "chat",
        "label": "Claude Sonnet 5.5",
        "added": False,
        "alias": "claude-sonnet-5-5",
    }

    # add the model behind a new alias -> a gateway deployment with the real key
    r = await client.post(
        f"/api/providers/{acct['id']}/models",
        json={"models": [{"id": "claude-sonnet-5-5", "alias": "agent-frontier"}]},
    )
    assert r.json() == {"added": ["claude-sonnet-5-5"], "aliases": ["agent-frontier → claude-sonnet-5-5"], "error": ""}
    [dep] = fake.deployments
    assert dep["model_name"] == "agent-frontier"
    assert dep["litellm_params"] == {"model": "anthropic/claude-sonnet-5-5", "api_key": "sk-ant-good-key-123456"}
    assert dep["model_info"]["posterra_provider"] == "anthropic"

    # Test a saved account runs a real call through the gateway
    r = await client.post(f"/api/providers/{acct['id']}/test", json={})
    assert r.json()["ok"] is True
    assert fake.tests[-1]["litellm_params"]["model"] == "anthropic/claude-sonnet-5-5"

    # replacing the key replaces the deployment (add before delete)
    r = await client.patch(f"/api/providers/{acct['id']}", json={"values": {"api_key": "sk-ant-rotated-999999"}})
    assert r.status_code == 200, r.text
    [dep] = fake.deployments
    assert dep["litellm_params"]["api_key"] == "sk-ant-rotated-999999"
    assert r.json()["secrets"]["api_key"]["hint"] == "9999"

    # a price override reaches the gateway
    model_id = r.json()["models"][0]["id"]
    r = await client.patch(
        f"/api/providers/{acct['id']}/models/{model_id}", json={"input_cost_per_mtok": 3, "output_cost_per_mtok": 15}
    )
    [dep] = fake.deployments
    assert dep["litellm_params"]["input_cost_per_token"] == 3e-6

    # it shows up as a normal model for the alias editor
    r = await client.get("/api/models")
    cloud = [s for s in r.json()["servers"] if s["kind"] == "cloud"]
    assert cloud[0]["models"][0]["used_by"] == ["agent-frontier"]

    # can't delete while an alias uses it
    r = await client.delete(f"/api/providers/{acct['id']}")
    assert r.status_code == 409
    await client.delete("/api/gateway/aliases/agent-frontier")
    r = await client.delete(f"/api/providers/{acct['id']}")
    assert r.status_code == 200 and fake.deployments == []

    # audit never holds the secret
    async with db.sessions()() as s:
        events = (await s.scalars(select(db.AuditEvent))).all()
    blob = json.dumps([e.detail for e in events])
    assert "sk-ant" not in blob
    assert {"providers.add", "providers.update", "providers.models.add", "providers.remove"} <= {
        e.action for e in events
    }


async def test_bedrock_test_uses_gateway(env):
    client, fake = env
    values = {"aws_region_name": "eu-west-1", "aws_access_key_id": "AKIA", "aws_secret_access_key": "s3cret"}
    r = await client.post("/api/providers/test", json={"provider": "bedrock", "values": values})
    assert r.json()["ok"] is True
    params = fake.tests[-1]["litellm_params"]
    assert params["model"] == "bedrock/anthropic.claude-opus-5-5"
    assert params["aws_region_name"] == "eu-west-1"
    r = await client.post("/api/providers/test", json={"provider": "bedrock", "values": {"aws_region_name": "x"}})
    assert r.json()["ok"] is False and "Access key id" in r.json()["message"]


async def test_local_models_priced_for_dollar_budgets(env):
    client, fake = env
    async with db.sessions()() as s:
        s.add(db.ModelServer(id="ollama", name="Ollama", kind="ollama", url="http://o:11434"))
        s.add(db.Model(id="m1", server_id="ollama", source="qwen3:8b", served_name="qwen3:8b"))
        s.add(db.Alias(name="agent-fast", model_ids=["m1"]))
        await s.commit()
    await client.post("/api/gateway/reconcile")
    assert fake.deployments[0]["litellm_params"]["input_cost_per_token"] == 1e-6
    r = await client.put("/api/keys/pricing", json={"local_price_per_mtok": 0.2})
    assert r.status_code == 200
    [dep] = fake.deployments
    assert dep["litellm_params"]["input_cost_per_token"] == pytest.approx(2e-7)


# ------------------------------------------------------------------ keys API
async def _alias(name="agent-default"):
    async with db.sessions()() as s:
        s.add(db.Alias(name=name, model_ids=[]))
        await s.commit()


async def test_issue_scope_rotate_revoke(env):
    client, fake = env
    await _alias("agent-default")
    await _alias("agent-fast")

    # unknown alias and unknown user are refused
    r = await client.post("/api/keys", json={"owner_type": "user", "owner": "dana", "models": ["gpt-x"]})
    assert r.status_code == 400
    r = await client.post("/api/keys", json={"owner_type": "user", "owner": "nobody", "models": ["agent-default"]})
    assert r.status_code == 404

    r = await client.post(
        "/api/keys",
        json={
            "owner_type": "user",
            "owner": "Dana",
            "name": "notebook",
            "workspace": "finance",
            "models": ["agent-default"],
            "budget_usd": 25,
            "rpm_limit": 60,
            "expires_in_days": 90,
        },
    )
    assert r.status_code == 200, r.text
    issued = r.json()
    assert issued["key"].startswith("sk-posterra-secret") and issued["key_hint"].endswith(issued["key"][-4:])
    lite = fake.keys[next(iter(fake.keys))]
    assert lite["user_id"] == "dana" and lite["team_id"] == "ws-finance" and lite["models"] == ["agent-default"]
    assert lite["max_budget"] == 25 and lite["rpm_limit"] == 60 and lite["duration"].endswith("s")
    assert lite["metadata"]["posterra_key_id"] == issued["id"] and lite["metadata"]["posterra_owner_type"] == "user"
    assert "ws-finance" in fake.teams

    # the key is never stored or listed
    r = await client.get("/api/keys")
    assert issued["key"] not in r.text
    [row] = r.json()["keys"]
    assert row["status"] == "active" and row["budget_usd"] == 25

    # re-scope and block
    r = await client.patch(
        f"/api/keys/{issued['id']}", json={"models": ["agent-default", "agent-fast"], "blocked": True}
    )
    assert r.status_code == 200
    token = row and next(iter(fake.keys))
    assert fake.keys[token]["models"] == ["agent-default", "agent-fast"] and fake.keys[token]["blocked"] is True
    r = await client.patch(f"/api/keys/{issued['id']}", json={"models": []})
    assert r.status_code == 400

    # rotate with a grace period: both keys live, old one marked retiring
    await client.patch(f"/api/keys/{issued['id']}", json={"blocked": False})
    r = await client.post(f"/api/keys/{issued['id']}/rotate", json={"grace_minutes": 30})
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["key"] != issued["key"] and new["rotated_from"] == issued["id"]
    assert len(fake.keys) == 2
    new_lite = fake.keys[f"hash{max(int(t[4:]) for t in fake.keys)}"]
    assert new_lite["metadata"]["posterra_key_id"] == issued["id"]  # same lineage
    assert new_lite["models"] == ["agent-default", "agent-fast"]
    statuses = {k["id"]: k["status"] for k in (await client.get("/api/keys")).json()["keys"]}
    assert statuses == {issued["id"]: "retiring", new["id"]: "active"}

    # grace over -> sweep deletes the old key
    from posterra_platform.deps import adapters
    from posterra_platform.routers import keys as keys_router

    async with db.sessions()() as s:
        old = await s.get(db.ApiKey, issued["id"])
        old.revoke_at = db.now() - timedelta(minutes=1)
        await s.commit()
    assert await keys_router.sweep(adapters().gateway) == 1
    assert len(fake.keys) == 1

    # revoke
    r = await client.post(f"/api/keys/{new['id']}/revoke")
    assert r.status_code == 200 and fake.keys == {}
    assert (await client.get("/api/keys")).json()["keys"] == []
    assert len((await client.get("/api/keys?include_revoked=true")).json()["keys"]) == 2

    # history follows the key across rotations
    r = await client.get(f"/api/keys/{new['id']}/activity")
    actions = [h["action"] for h in r.json()["history"]]
    assert {"keys.issue", "keys.block", "keys.rotate", "keys.revoke"} <= set(actions)


async def test_agent_keys_in_central_list(env):
    client, fake = env
    await _alias()
    created = fake.handler(
        httpx.Request("POST", "http://litellm/key/generate", json={"key_alias": "agent-x-12345678", "models": []})
    ).json()
    async with db.sessions()() as s:
        s.add(
            db.Agent(
                flow_id="f" * 32,
                name="Helper",
                owner="dana",
                workspace="finance",
                key_alias="agent-x-12345678",
                key_token=created["token"],
                key_encrypted="",
                models=["agent-default"],
                token_budget=500_000,
            )
        )
        await s.commit()
        from posterra_platform.routers.keys import migrate_budgets

        assert await migrate_budgets(s) == 1
    [row] = (await client.get("/api/keys")).json()["keys"]
    assert row["kind"] == "agent" and row["budget_usd"] == 0.5 and row["can_revoke"] is False

    r = await client.patch(f"/api/keys/{row['id']}", json={"budget_usd": 2})
    assert fake.keys[created["token"]]["max_budget"] == 2
    r = await client.post(f"/api/keys/{row['id']}/revoke")
    assert r.status_code == 400

    # rotation: the agent gets a new key at once (it fetches it at run time)
    r = await client.post(f"/api/keys/{row['id']}/rotate", json={})
    assert r.status_code == 200, r.text
    assert created["token"] not in fake.keys and len(fake.keys) == 1
    async with db.sessions()() as s:
        agent = await s.get(db.Agent, "f" * 32)
        assert agent.key_token in fake.keys and agent.key_alias.startswith("agent-x-12345678-r")
        assert agent.key_encrypted


async def test_team_budget(env):
    client, fake = env
    await _alias()
    r = await client.put("/api/keys/teams/finance", json={"models": ["agent-default"], "budget_usd": 500})
    assert r.status_code == 200
    assert fake.teams["ws-finance"]["max_budget"] == 500
    teams = (await client.get("/api/keys/teams")).json()
    assert teams[0]["workspace"] == "finance" and teams[0]["budget_usd"] == 500


async def test_non_admin_refused(env):
    client, _ = env
    token = jwt.encode({"sub": "u2", "preferred_username": "bob", "realm_access": {"roles": ["posterra-builder"]}}, "x")
    r = await client.get("/api/keys", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403
    r = await client.get("/api/providers", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 403


async def test_list_keys_pages_through_the_gateway():
    """The gateway serves at most 100 keys per page (it refuses larger pages)."""
    fake = FakeLiteLLM()
    fake.keys = {f"hash{i}": {"token": f"hash{i}", "key_alias": f"k{i}"} for i in range(250)}
    gw = LiteLLM("http://litellm", "master", transport=httpx.MockTransport(fake.handler))
    keys = await gw.list_keys()
    assert len(keys) == 250
    assert {k["key_alias"] for k in keys} == {f"k{i}" for i in range(250)}


async def test_admin_spend_past_default_page_limit(env):
    client, fake = env
    await _alias()
    for i in range(5000):
        fake.keys[f"other{i}"] = {"token": f"other{i}", "spend": 0}
    async with db.sessions()() as session:
        session.add(db.Agent(flow_id="spend-fixture", name="Usage fixture", owner="sam", key_token="last"))
        await session.commit()
    for value in (3.25, 0, None):
        fake.keys["last"] = {"token": "last", "spend": value}
        response = await client.get("/api/keys")
        assert response.status_code == 200
        assert next(k for k in response.json()["keys"] if k["name"] == "Usage fixture")["spend_usd"] == value


async def test_alias_test_reports_a_slow_model_instead_of_failing(env, monkeypatch):
    """A model that doesn't answer in time is a failed test with a reason, not a 500.

    Found on a DGX Spark: a CPU model loading into memory took over three minutes
    and the console's Test button got "Internal Server Error".
    """
    import types

    from posterra_platform.routers import gateway as G

    client, _ = env
    async with db.sessions()() as session:
        session.add(db.Alias(name="slow-local", type="chat", model_ids=[]))
        await session.commit()

    class Slow(httpx.AsyncClient):
        async def post(self, *a, **k):
            raise httpx.ReadTimeout("timed out")

    class Down(httpx.AsyncClient):
        async def post(self, *a, **k):
            raise httpx.ConnectError("refused")

    for transport, expected in ((Slow, "didn't answer within"), (Down, "couldn't reach the gateway")):
        monkeypatch.setattr(
            G,
            "httpx",
            types.SimpleNamespace(
                AsyncClient=transport, HTTPError=httpx.HTTPError, TimeoutException=httpx.TimeoutException
            ),
        )
        r = await client.post("/api/gateway/aliases/slow-local/test")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False and body["status"] == 0 and expected in body["error"]

    async with db.sessions()() as session:
        events = (
            await session.scalars(select(db.AuditEvent).where(db.AuditEvent.action == "gateway.alias.test"))
        ).all()
    assert [e.outcome for e in events] == ["failed", "failed"]
