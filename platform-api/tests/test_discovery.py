import hashlib
import io
import json
import os
import zipfile
from datetime import timedelta
from types import SimpleNamespace

import httpx
import jwt
import pytest
from sqlalchemy import delete, select, update

from posterra_platform import db
from posterra_platform import records as R
from posterra_platform.config import Settings, get_settings
from posterra_platform.deps import set_adapters
from posterra_platform.export import build_export, sign
from posterra_platform.main import create_app
from posterra_platform.routers import discovery


def ev(**kw):
    base = {
        "request_id": "req",
        "call_type": "acompletion",
        "user": "alice",
        "key_alias": "alice-key",
        "key_hash": "hash-alice",
        "posterra_key_id": "k1",
        "workspace": "finance",
        "model_alias": "agent-default",
        "model": "gpt-oss-120b",
        "prompt": [{"role": "user", "content": "What is our Q3 revenue forecast?"}],
        "response": "Revenue is forecast at 12M.",
        "prompt_tokens": 10,
        "completion_tokens": 7,
    }
    base.update(kw)
    return base


# Set POSTERRA_TEST_DATABASE_URL (postgresql+asyncpg://...) to run these against
# PostgreSQL, with pgvector if the database has it. Its tables are dropped.
PG_URL = os.environ.get("POSTERRA_TEST_DATABASE_URL", "")


async def fresh_db(url: str) -> None:
    engine = db.init_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(db.Base.metadata.drop_all)
    await db.create_schema()


@pytest.fixture
async def session(tmp_path):
    await fresh_db(PG_URL or f"sqlite+aiosqlite:///{tmp_path}/t.db")
    await R.prepare_store(3)
    async with db.sessions()() as s:
        yield s


async def test_chain_detects_changes_and_deletions(session):
    recs = await R.append(session, [ev(request_id=f"r{i}") for i in range(5)])
    assert recs[0].prev_chain_sha256 == R.GENESIS
    assert all(recs[i].prev_chain_sha256 == recs[i - 1].chain_sha256 for i in range(1, 5))
    assert (await R.verify_chain(session))["ok"]

    await session.execute(
        update(db.PromptRecord).where(db.PromptRecord.record_id == recs[2].record_id).values(response="edited")
    )
    await session.commit()
    result = await R.verify_chain(session)
    assert not result["ok"]
    assert result["problems"][0]["record_id"] == recs[2].record_id
    assert "content changed" in result["problems"][0]["problem"]

    await session.execute(delete(db.PromptRecord).where(db.PromptRecord.record_id == recs[2].record_id))
    await session.commit()
    result = await R.verify_chain(session)
    assert any(p["record_id"] == recs[3].record_id and "missing" in p["problem"] for p in result["problems"])


async def test_agent_key_fills_agent_and_workspace_but_not_user(session):
    session.add(db.Agent(flow_id="flow1", name="Invoice bot", owner="bob", workspace="ops", key_token="hash-agent"))
    await session.commit()
    (rec,) = await R.append(session, [ev(user="", key_alias="", key_hash="hash-agent", workspace="")])
    assert rec.agent_id == "flow1" and rec.agent_name == "Invoice bot" and rec.workspace == "ops"
    assert rec.user == ""  # the agent's builder didn't necessarily send it
    assert rec.meta["agent_owner"] == "bob"


async def test_search_filters_and_keywords(session):
    await R.append(
        session,
        [
            ev(),
            ev(user="Bob", key_alias="bob-key", posterra_key_id="k2", workspace="legal", prompt="Draft the merger NDA"),
            ev(agent_id="flowX", prompt="merger timeline please", user="carol"),
        ],
    )
    hits, total = await R.search(session, R.Criteria(text="merger"))
    assert total == 2
    hits, total = await R.search(session, R.Criteria(text="merger", users=["bob"]))
    assert total == 1 and hits[0][0].user == "Bob"
    _, total = await R.search(session, R.Criteria(keys=["k2"]))
    assert total == 1
    _, total = await R.search(session, R.Criteria(keys=["alice-key"]))
    assert total == 2
    _, total = await R.search(session, R.Criteria(agents=["flowX"]))
    assert total == 1
    _, total = await R.search(session, R.Criteria(text='"merger NDA"'))
    assert total == 1
    _, total = await R.search(session, R.Criteria(text="NDA OR timeline"))
    assert total == 2
    _, total = await R.search(session, R.Criteria(text="merger -NDA"))
    assert total == 1
    assert "merger" in R.snippet("x " * 200 + "the merger NDA " + "y " * 200, "merger")


async def test_topic_search_slow_path(session):
    a, b = await R.append(session, [ev(prompt="layoffs"), ev(prompt="lunch menu")])
    await R.store_embedding(session, a.record_id, "embed", [1.0, 0.0, 0.0])
    await R.store_embedding(session, b.record_id, "embed", [0.0, 1.0, 0.0])
    await session.commit()
    hits, total = await R.search(session, R.Criteria(), topic_vector=[0.9, 0.1, 0.0], min_score=0.5)
    assert total == 1 and hits[0][0].record_id == a.record_id and hits[0][1] > 0.9


async def test_retention_respects_holds_and_keeps_the_chain(session):
    recs = await R.append(session, [ev(user="alice"), ev(user="bob"), ev(user="carol"), ev(user="dave")])
    old = db.now() - timedelta(days=400)
    # Records were hashed with their original time, so ageing them by hand
    # would break the content check. Re-hash after moving them back in time.
    prev = R.GENESIS
    for r in recs:
        r.received_at = old if r.user != "dave" else r.received_at
        r.content_sha256 = R.content_hash(r)
        r.prev_chain_sha256 = prev
        r.chain_sha256 = R.chain_hash(prev, r.content_sha256)
        prev = r.chain_sha256
    session.add(db.LegalHold(id="h1", name="Hold Bob", matter="M-1", criteria={"users": ["bob"]}, created_by="x"))
    session.add(db.LegalHold(id="h2", name="Pin", matter="M-2", record_ids=[recs[2].record_id], created_by="x"))
    session.add(
        db.LegalHold(
            id="h3", name="Old", matter="M-3", criteria={"users": ["alice"]}, created_by="x", status="released"
        )
    )
    await session.commit()

    preview = await R.retention_preview(session, 365)
    assert preview == {"expired": 3, "held": 2, "to_purge": 1}
    result = await R.purge_expired(session, 365)
    assert result["purged"] == 1 and result["held"] == 2

    rows = {r.user: r for r in (await session.scalars(select(db.PromptRecord))).all()}
    assert rows["alice"].purged_at is not None and rows["alice"].prompt is None and rows["alice"].response == ""
    assert rows["bob"].purged_at is None and rows["carol"].purged_at is None and rows["dave"].purged_at is None
    assert (await R.verify_chain(session))["ok"]
    _, total = await R.search(session, R.Criteria())
    assert total == 3


async def test_export_manifest_hashes_and_signature(session):
    recs = await R.append(session, [ev(prompt="email me at a.b@example.com"), ev()])
    data, manifest = build_export(
        export_id="e1",
        matter="M-1",
        exported_by="officer",
        exported_at=db.now(),
        criteria={"users": ["alice"]},
        records=recs,
        custody=[{"action": "discovery.search"}],
        encryption_key="secret",
    )
    z = zipfile.ZipFile(io.BytesIO(data))
    assert set(z.namelist()) == {"records.jsonl", "custody.json", "manifest.json", "manifest.sig", "VERIFY.txt"}
    m = json.loads(z.read("manifest.json"))
    for name in ("records.jsonl", "custody.json"):
        assert m["files"][name]["sha256"] == hashlib.sha256(z.read(name)).hexdigest()
    assert z.read("manifest.sig").decode().strip() == sign("secret", z.read("manifest.json"))
    assert m["record_count"] == 2 and m["records_failing_verification"] == []
    lines = [json.loads(x) for x in z.read("records.jsonl").decode().splitlines()]
    assert lines[0]["chain_sha256"] == recs[0].chain_sha256

    data, _ = build_export(
        export_id="e2",
        matter="M-1",
        exported_by="officer",
        exported_at=db.now(),
        criteria={},
        records=recs,
        custody=[],
        encryption_key="secret",
        redact_pii=True,
    )
    body = zipfile.ZipFile(io.BytesIO(data)).read("records.jsonl").decode()
    assert "a.b@example.com" not in body and "[email]" in body


# ---------------------------------------------------------------------------
# API: who can use it, and that everything is audited
# ---------------------------------------------------------------------------


def token(username, roles):
    return jwt.encode({"sub": username, "preferred_username": username, "roles": roles}, "x", algorithm="HS256")


@pytest.fixture
async def client(tmp_path):
    settings = Settings(
        database_url=PG_URL or f"sqlite+aiosqlite:///{tmp_path}/api.db",
        auth_insecure_dev=True,
        internal_token="internal",
        encryption_key="secret",
    )
    await fresh_db(settings.database_url)
    await R.prepare_store(2)
    settings.discovery_embedding_dims = 2

    class FakeGateway:
        async def embed(self, model, inputs):
            return [[1.0, 0.0] if "merger" in t.lower() else [0.0, 1.0] for t in inputs]

    set_adapters(SimpleNamespace(gateway=FakeGateway()))
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://console") as c:
        c.settings = settings
        yield c


def as_(username, roles):
    return {"X-Forwarded-Access-Token": token(username, roles)}


OFFICER = as_("olivia", ["posterra-compliance"])
ADMIN = as_("adam", ["posterra-platform-admin"])
BUILDER = as_("bea", ["posterra-builder"])


async def audit_actions():
    async with db.sessions()() as s:
        return [(e.actor, e.action, e.outcome) for e in (await s.scalars(select(db.AuditEvent))).all()]


async def test_only_compliance_role_can_use_discovery(client):
    for who in (ADMIN, BUILDER):
        r = await client.post("/api/discovery/search", json={"matter": "M-1"}, headers=who)
        assert r.status_code == 403
    assert (await client.post("/api/discovery/search", json={"matter": "M-1"})).status_code == 401
    assert ("adam", "discovery.denied", "failed") in await audit_actions()
    # Never through Studio's host prefix, whoever you are
    assert (
        await client.post("/posterra-api/discovery/search", json={"matter": "M-1"}, headers=OFFICER)
    ).status_code == 404
    assert (await client.get("/api/me", headers=OFFICER)).json()["is_compliance"] is True
    assert (await client.get("/api/me", headers=ADMIN)).json()["is_compliance"] is False


async def test_ingest_needs_the_internal_token(client):
    body = {"records": [ev()]}
    assert (await client.post("/internal/prompt-records", json=body)).status_code == 401
    r = await client.post("/internal/prompt-records", json=body, headers={"X-Posterra-Internal-Token": "internal"})
    assert r.status_code == 200 and r.json()["stored"] == 1


async def test_search_view_hold_export_flow_is_audited(client):
    hdr = {"X-Posterra-Internal-Token": "internal"}
    await client.post(
        "/internal/prompt-records",
        json={"records": [ev(prompt="merger talks with Acme"), ev(user="bob", prompt="weather")]},
        headers=hdr,
    )
    await discovery.index_pending_once(client.settings)

    r = await client.post("/api/discovery/search", json={"matter": "M-7", "text": "merger"}, headers=OFFICER)
    assert r.status_code == 200 and r.json()["total"] == 1
    rid = r.json()["hits"][0]["record_id"]

    r = await client.post("/api/discovery/search", json={"matter": "M-7", "topic": "acquisitions"}, headers=OFFICER)
    # FakeGateway puts "acquisitions" near "weather" ([0,1]): only Bob's record matches
    assert [h["user"] for h in r.json()["hits"]] == ["bob"]

    assert (await client.get(f"/api/discovery/records/{rid}", headers=OFFICER)).status_code == 422  # matter required
    r = await client.get(f"/api/discovery/records/{rid}?matter=M-7", headers=OFFICER)
    assert r.status_code == 200 and r.json()["verification"] == {"link_ok": True, "content_ok": True}

    r = await client.post("/api/discovery/holds", json={"name": "Acme", "matter": "M-7"}, headers=OFFICER)
    assert r.status_code == 400  # a hold with no filters would hold everything
    r = await client.post(
        "/api/discovery/holds",
        json={"name": "Acme", "matter": "M-7", "criteria": {"text": "merger"}, "custodians": ["alice"]},
        headers=OFFICER,
    )
    assert r.status_code == 200 and r.json()["records"] == 1
    hold_id = r.json()["id"]
    r = await client.get(f"/api/discovery/records/{rid}?matter=M-7", headers=OFFICER)
    assert r.json()["holds"][0]["id"] == hold_id

    r = await client.post("/api/discovery/export", json={"matter": "M-7", "hold_id": hold_id}, headers=OFFICER)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert r.headers["x-posterra-archive-sha256"] == hashlib.sha256(r.content).hexdigest()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    custody = json.loads(z.read("custody.json"))
    assert [c["action"] for c in custody][-1] == "discovery.export"
    assert {"discovery.search", "discovery.view", "discovery.hold.create"} <= {c["action"] for c in custody}
    # The console's audit trail for the matter shows the same actions as custody.json
    trail = (await client.get("/api/discovery/audit?matter=M-7", headers=OFFICER)).json()
    assert {c["action"] for c in custody} <= {e["action"] for e in trail}

    r = await client.post(
        "/api/discovery/exports/verify",
        json={"manifest": z.read("manifest.json").decode(), "signature": z.read("manifest.sig").decode()},
        headers=OFFICER,
    )
    assert r.json()["signature_ok"] and r.json()["recorded"]

    r = await client.post(f"/api/discovery/holds/{hold_id}/release", json={"reason": "Case closed"}, headers=OFFICER)
    assert r.json()["status"] == "released"

    actions = {a for _, a, _ in await audit_actions()}
    assert {
        "discovery.search",
        "discovery.view",
        "discovery.hold.create",
        "discovery.export",
        "discovery.export.verify",
        "discovery.hold.release",
    } <= actions

    # Admins see that discovery happened, not what was searched
    events = (await client.get("/api/audit", headers=ADMIN)).json()
    searches = [e for e in events if e["action"] == "discovery.search"]
    assert searches and all(e["detail"] == {} and e["target"] == "" for e in searches)
    other = [e for e in events if not e["action"].startswith("discovery.")]
    assert all("detail" in e for e in other)


# ---------------------------------------------------------------------------
# The gateway callback's mapping from LiteLLM's logging payload
# ---------------------------------------------------------------------------


def load_callback():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parents[2] / "deploy/helm/posterra/litellm/posterra_prompt_record.py"
    spec = importlib.util.spec_from_file_location("posterra_prompt_record", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_callback_maps_litellm_payload():
    cb = load_callback()
    kwargs = {
        "standard_logging_object": {
            "id": "chatcmpl-1",
            "call_type": "acompletion",
            "status": "success",
            "startTime": 1764460000.0,
            "endTime": 1764460002.5,
            "model_group": "agent-default",
            "model": "gpt-oss-120b",
            "custom_llm_provider": "hosted_vllm",
            "messages": [{"role": "user", "content": "hi"}],
            "response": {"choices": [{"message": {"content": "hello"}}]},
            "prompt_tokens": 3,
            "completion_tokens": 2,
            "metadata": {
                "user_api_key_hash": "abc",
                "user_api_key_alias": "flow-key",
                "user_api_key_team_id": "ws-finance",
                "user_api_key_user_id": "default_user_id",
                "requester_metadata": {"posterra_flow_id": "flow1", "session_id": "s1"},
            },
        },
        "litellm_params": {
            "metadata": {"user_api_key_metadata": {"posterra_key_id": "k9", "posterra_agent_id": "flow1"}}
        },
    }
    out = cb.normalize(kwargs, None, None, None, failed=False)
    assert out["response"] == "hello" and out["workspace"] == "finance" and out["user"] == ""
    assert out["agent_id"] == "flow1" and out["posterra_key_id"] == "k9" and out["key_owner_type"] == "agent"
    assert out["started_at"].startswith("2025-11-29")
    # A tool-calling turn keeps the calls as JSON
    call = {"id": "c1", "type": "function", "function": {"name": "kb_search", "arguments": '{"query": "vpn"}'}}
    slo = kwargs["standard_logging_object"]
    slo["response"] = {"choices": [{"message": {"content": None, "tool_calls": [call]}}]}
    assert json.loads(cb.normalize(kwargs, None, None, None, failed=False)["response"]) == [call]
    slo["response"] = {"choices": [{"message": {"content": "hello"}}]}
    # Posterra's own shadow-test calls aren't usage
    kwargs["standard_logging_object"]["request_tags"] = ["posterra-shadow", "posterra-shadow-candidate"]
    assert cb.normalize(kwargs, None, None, None, failed=False) is None
    kwargs["standard_logging_object"]["request_tags"] = []
    # Embedding calls are skipped by default
    kwargs["standard_logging_object"]["call_type"] = "aembedding"
    assert cb.normalize(kwargs, None, None, None, failed=False) is None
    # The normalized event is what the Platform API ingests
    assert (
        R.build_record(
            {
                **cb.normalize(
                    {**kwargs, "standard_logging_object": {"call_type": "acompletion"}}, None, None, None, True
                )
            }
        ).status
        == "failed"
    )
