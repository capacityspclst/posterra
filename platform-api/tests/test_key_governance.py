"""Key governance: hygiene findings, the key policy on issue, leaked keys found
in prompts or reported, and their alerts."""

import hashlib
import os
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select
from test_providers_keys import ADMIN, Dummy, FakeIdentity, FakeLiteLLM

from posterra_platform import db
from posterra_platform.adapters.litellm import LiteLLM
from posterra_platform.config import get_settings
from posterra_platform.deps import Adapters, set_adapters
from posterra_platform.routers import key_governance


class HashingLiteLLM(FakeLiteLLM):
    """Like LiteLLM: the token is the SHA-256 of the key."""

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/key/generate":
            import json

            body = json.loads(request.content)
            self.n += 1
            key = f"sk-{self.n:04d}abcdefghijklmnopqrstuv"
            token = hashlib.sha256(key.encode()).hexdigest()
            self.keys[token] = {**body, "token": token, "spend": 0.0, "blocked": False}
            return httpx.Response(200, json={"key": key, "token": token})
        return super().handler(request)


@pytest.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTERRA_AUTH_INSECURE_DEV", "true")
    monkeypatch.setenv("POSTERRA_ENCRYPTION_KEY", "test-secret")
    monkeypatch.setenv("POSTERRA_CONSOLE_DIR", str(tmp_path / "none"))
    get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/g.db")
    await db.create_schema()
    fake = HashingLiteLLM()
    gw = LiteLLM("http://litellm", "master", transport=httpx.MockTransport(fake.handler))
    set_adapters(Adapters(gateway=gw, identity=FakeIdentity(), kube=Dummy(), builder=Dummy()))  # type: ignore[arg-type]
    from posterra_platform.main import create_app

    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://t", headers=ADMIN)
    async with db.sessions()() as s:
        s.add(db.Alias(name="agent-default", model_ids=[]))
        await s.commit()
    yield client, fake
    await client.aclose()
    get_settings.cache_clear()
    os.environ.pop("POSTERRA_AUTH_INSECURE_DEV", None)


async def issue(client, owner_type="user", owner="dana", days=None, name=""):
    body = {"owner_type": owner_type, "owner": owner, "models": ["agent-default"], "name": name}
    if days:
        body["expires_in_days"] = days
    r = await client.post("/api/keys", json=body)
    assert r.status_code in (200, 201), r.text
    return r.json()


async def calls(token, n=1, agent="", user="", days_ago=1, text="hello"):
    at = datetime.now(UTC) - timedelta(days=days_ago)
    async with db.sessions()() as s:
        for i in range(n):
            rid = f"{token[:6]}{agent}{user}{days_ago}{i}{text[:4]}"
            s.add(
                db.PromptRecord(
                    record_id=rid[:32],
                    request_id=rid,
                    received_at=at,
                    key_hash=token,
                    agent_name=agent,
                    user=user,
                    search_text=text,
                )
            )
        await s.commit()


def findings(d, key_id):
    k = next(x for x in d["keys"] if x["id"] == key_id)
    return {f["code"] for f in k["findings"]}


async def test_hygiene_findings(env):
    client, fake = env
    tokens = list(fake.keys)
    dana = await issue(client, days=10)  # expires within the warning period
    svc = await issue(client, "service", "billing-sync")  # no expiry
    shared = await issue(client, "service", "batch", days=60)
    old = await issue(client, "workspace", "finance", days=300)
    tokens = list(fake.keys)
    # dana's personal key is used by an agent, and by two people
    await calls(tokens[0], agent="Invoice bot", user="dana")
    await calls(tokens[0], user="sam")
    await calls(tokens[2], agent="Bot A")
    await calls(tokens[2], agent="Bot B")
    # The finance key was issued 120 days ago and last used 70 days ago
    async with db.sessions()() as s:
        k = await s.get(db.ApiKey, old["id"])
        k.created_at = datetime.now(UTC) - timedelta(days=120)
        await s.commit()
    await calls(tokens[3], days_ago=70)

    # By default keys are long-lived: no expiry needed, never due for rotation
    d = (await client.get("/api/key-governance")).json()
    assert d["policy"]["max_age_days"] == 0 and d["policy"]["require_expiry"] is False
    assert findings(d, svc["id"]) == set() and findings(d, old["id"]) == {"unused"}

    # A stricter policy flags them
    await client.put("/api/key-governance/policy", json={**d["policy"], "max_age_days": 90, "require_expiry": True})
    d = (await client.get("/api/key-governance")).json()
    assert findings(d, dana["id"]) == {"expiring", "person_key_in_agent", "shared_by_people"}
    assert findings(d, svc["id"]) == {"no_expiry"}
    assert findings(d, shared["id"]) == {"shared_by_agents"}
    assert findings(d, old["id"]) == {"rotation_due", "unused"}
    assert d["totals"]["needs_attention"] == 4 and d["totals"]["by_finding"]["no_expiry"] == 1
    # Worst first: the shared agents key (high) before the no-expiry one (low)
    order = [x["id"] for x in d["keys"]]
    assert order.index(shared["id"]) < order.index(svc["id"])


async def test_policy_requires_expiry(env):
    client, _ = env
    p = (await client.get("/api/key-governance")).json()["policy"]
    r = await client.put("/api/key-governance/policy", json={**p, "require_expiry": True, "max_expiry_days": 90})
    assert r.status_code == 200 and r.json()["require_expiry"] is True
    r = await client.post("/api/keys", json={"owner_type": "user", "owner": "dana", "models": ["agent-default"]})
    assert r.status_code == 400 and "expire" in r.json()["detail"]
    r = await client.post(
        "/api/keys", json={"owner_type": "user", "owner": "dana", "models": ["agent-default"], "expires_in_days": 365}
    )
    assert r.status_code == 400 and "90 days" in r.json()["detail"]
    await issue(client, days=30)


async def test_leaked_key_in_a_prompt_is_blocked_and_alerted(env):
    client, fake = env
    k = await issue(client, days=30)
    token = next(iter(fake.keys))
    raw = k["key"]
    await calls("", user="sam", text=f"why does {raw} not work with curl?")
    await calls("", user="sam", text="sk-thisisnotakeyposterraissued123")

    r = await client.post("/api/key-governance/check")
    sent = r.json()["alerts"]
    assert [a["alert"] for a in sent] == ["AIKeyLeaked"]
    assert "blocked it" in sent[0]["summary"]
    assert fake.keys[token]["blocked"] is True
    d = (await client.get("/api/key-governance")).json()
    assert d["totals"]["open_leaks"] == 1 and d["leaks"][0]["found_in"] == "prompt"
    assert "leaked" in findings(d, k["id"])
    keys = (await client.get("/api/keys")).json()["keys"]
    assert next(x for x in keys if x["id"] == k["id"])["status"] == "blocked"

    # Scanned once: no second alert
    assert (await client.post("/api/key-governance/check")).json()["alerts"] == []

    # Rotating the key closes the leak
    r = await client.post(f"/api/keys/{k['id']}/rotate", json={"grace_minutes": 0})
    assert r.status_code in (200, 201), r.text
    await client.post(f"/api/keys/{k['id']}/revoke")
    await client.post("/api/key-governance/check")
    d = (await client.get("/api/key-governance")).json()
    assert d["totals"]["open_leaks"] == 0 and d["leaks"][0]["resolved_by"] == "rotated or revoked"


async def test_reported_leak(env):
    client, fake = env
    k = await issue(client, "service", "ci-runner", days=30)
    token = next(iter(fake.keys))
    p = (await client.get("/api/key-governance")).json()["policy"]
    await client.put("/api/key-governance/policy", json={**p, "auto_block_leaked": False})

    r = await client.post("/api/key-governance/leaks/report", json={"key": "sk-unknown-0000000000000000"})
    assert r.status_code == 404
    r = await client.post(
        "/api/key-governance/leaks/report", json={"key_sha256": token, "where": "github.com/acme/app .env"}
    )
    assert r.status_code == 201, r.text
    assert r.json()["action"] == "alerted" and fake.keys[token]["blocked"] is False
    # Reported again while open: same leak, no new alert
    again = await client.post("/api/key-governance/leaks/report", json={"key_sha256": token})
    assert again.json()["id"] == r.json()["id"]
    async with db.sessions()() as s:
        events = (await s.scalars(select(db.AlertEvent))).all()
        assert [e.name for e in events] == ["AIKeyLeaked"] and "github.com/acme/app" in events[0].summary
    r = await client.post(f"/api/key-governance/leaks/{r.json()['id']}/resolve")
    assert r.json()["resolved_by"] == "admin"
    assert k["id"]


async def test_expiry_alerts_once(env):
    client, _ = env
    await issue(client, days=5)
    async with db.sessions()() as s:
        sent = await key_governance.check(s, get_settings())
    assert [a["alert"] for a in sent] == ["AIKeyExpiring"] and "Expires in" in sent[0]["summary"]
    async with db.sessions()() as s:
        assert await key_governance.check(s, get_settings()) == []
    # Once it has expired, one more
    async with db.sessions()() as s:
        sent = await key_governance.check(s, get_settings(), now=datetime.now(UTC) + timedelta(days=6))
    assert len(sent) == 1 and "Frozen since it expired" in sent[0]["summary"]


async def test_expired_key_is_frozen_and_restarted_in_place(env):
    client, fake = env
    k = await issue(client, "workspace", "legal", days=30)
    token = next(iter(fake.keys))
    async with db.sessions()() as s:
        row = await s.get(db.ApiKey, k["id"])
        row.expires_at = datetime.now(UTC) - timedelta(days=2)
        await s.commit()
    keys = (await client.get("/api/keys")).json()["keys"]
    assert next(x for x in keys if x["id"] == k["id"])["status"] == "frozen"
    d = (await client.get("/api/key-governance")).json()
    assert findings(d, k["id"]) == {"frozen"} and d["totals"]["by_finding"]["frozen"] == 1

    # An admin restarts it: same key, same token, a new expiry
    r = await client.patch(f"/api/keys/{k['id']}", json={"expires_in_days": 90})
    assert r.status_code == 200, r.text
    assert fake.keys[token]["duration"] == "90d" and list(fake.keys) == [token]
    keys = (await client.get("/api/keys")).json()["keys"]
    assert next(x for x in keys if x["id"] == k["id"])["status"] == "active"
    d = (await client.get("/api/key-governance")).json()
    assert findings(d, k["id"]) == set()
