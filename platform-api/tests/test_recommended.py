"""Recommended setup (S1): what's in place, applying it in one click, and never
touching what an admin already chose."""

import os

import httpx
import jwt
import pytest
from sqlalchemy import select

from posterra_platform import config, db
from posterra_platform.policy import engine, service

ADMIN = {
    "Authorization": "Bearer "
    + jwt.encode(
        {"sub": "u1", "preferred_username": "admin", "realm_access": {"roles": ["posterra-platform-admin"]}}, "x"
    )
}
BUILDER = {
    "Authorization": "Bearer "
    + jwt.encode({"sub": "u2", "preferred_username": "bo", "realm_access": {"roles": ["posterra-builder"]}}, "x")
}
INTERNAL = {"X-Posterra-Internal-Token": "internal-secret"}
AWS = "AKIAIOSFODNN7EXAMPLE"
URL = "/api/setup/recommended"


@pytest.fixture
async def api(tmp_path):
    os.environ.update(
        POSTERRA_AUTH_INSECURE_DEV="true", POSTERRA_ENCRYPTION_KEY="k", POSTERRA_INTERNAL_TOKEN="internal-secret"
    )
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/r.db")
    await db.create_schema()
    e = engine.RegoCpp()
    service.set_engine(e)
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        yield client
    await e.close()
    service.set_engine(None)
    os.environ.pop("POSTERRA_INTERNAL_TOKEN", None)
    config.get_settings.cache_clear()


def items(body):
    return {i["id"]: i for i in body["items"]}


async def policies():
    async with db.sessions()() as s:
        return (await s.scalars(select(db.Policy).order_by(db.Policy.id))).all()


async def audit_actions():
    async with db.sessions()() as s:
        rows = (await s.scalars(select(db.AuditEvent).order_by(db.AuditEvent.id))).all()
        return [(r.action, r.detail.get("via")) for r in rows]


async def test_a_fresh_install_has_none_of_it_and_says_what_comes_later(api):
    r = await api.get(URL, headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert (body["done"], body["of"]) == (0, 3)
    assert body["audience"] == "a company of 50 to 500 people"
    got = items(body)
    assert [got[i]["state"] for i in ("secrets", "approval", "budget")] == ["todo", "todo", "todo"]
    assert (got["budget"]["budget_usd"], got["budget"]["budget_duration"]) == (50.0, "30d")
    assert got["break-glass"]["state"] == "later" and got["backups"]["state"] == "later"


async def test_one_click_turns_on_everything_that_applies(api):
    r = await api.post(URL, json={}, headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    assert all(v["ok"] for v in body["results"].values()), body["results"]
    assert set(body["results"]) == {"secrets", "approval", "budget"}
    assert (body["done"], body["of"]) == (3, 3)
    assert items(body)["secrets"]["now"] == "On, in monitor mode (Block secrets)."
    assert items(body)["budget"]["now"] == "$50 every 30 days."

    [p] = await policies()
    assert (p.id, p.mode, p.version, p.points) == ("block-secrets", "monitor", 1, ["connector", "gateway", "ide"])
    # Monitor: the call goes through, and what it would have blocked is logged.
    v = await api.post(
        "/internal/policy/check",
        json={"user": "dana", "model": "agent-default", "messages": [{"role": "user", "content": f"key {AWS}"}]},
        headers=INTERNAL,
    )
    assert v.json()["action"] == "allow"
    assert (await api.get("/api/policies", headers=ADMIN)).json()["policies"][0]["last_7_days"] == {"would_deny": 1}

    assert (await api.get("/api/agents/reviews", headers=ADMIN)).json()["required"] is True
    defaults = (await api.get("/api/key-requests", headers=ADMIN)).json()["defaults"]
    assert (defaults["budget_usd"], defaults["budget_duration"]) == (50.0, "30d")
    actions = await audit_actions()
    for action in ("policy.create", "policy.publish", "agents.approval_setting", "keys.person_budget"):
        assert (action, "setup") in actions


async def test_applying_again_changes_nothing(api):
    await api.post(URL, json={}, headers=ADMIN)
    before = await audit_actions()
    body = (await api.post(URL, json={}, headers=ADMIN)).json()
    assert body["results"]["secrets"]["message"] == "Already on, in monitor mode."
    assert body["results"]["approval"]["message"] == "Already on."
    assert len(await policies()) == 1
    assert body["results"]["budget"]["message"] == "Already $50 every 30 days."
    assert await audit_actions() == before


async def test_one_item_with_its_own_budget(api):
    body = (
        await api.post(URL, json={"items": ["budget"], "budget_usd": 20, "budget_duration": "7d"}, headers=ADMIN)
    ).json()
    assert set(body["results"]) == {"budget"}
    got = items(body)
    assert got["budget"]["now"] == "$20 every 7 days."
    assert got["secrets"]["state"] == "todo" and got["approval"]["state"] == "todo"
    assert await policies() == []


async def test_a_policy_an_admin_switched_off_comes_back_on_and_drafts_are_left_alone(api):
    rego = engine.TEMPLATES[0]["rego"]
    async with db.sessions()() as s:
        # Published, then switched off by an admin
        s.add(db.Policy(id="block-secrets", name="Our secrets rule", rego=rego, draft=rego, mode="off", version=3))
        await s.commit()
    body = (await api.post(URL, json={"items": ["secrets"]}, headers=ADMIN)).json()
    assert body["results"]["secrets"] == {"ok": True, "message": "Turned Our secrets rule back on, in monitor mode."}
    [p] = await policies()
    assert (p.mode, p.version) == ("monitor", 3)


async def test_an_unpublished_draft_isnt_published_for_the_admin(api):
    async with db.sessions()() as s:
        s.add(
            db.Policy(id="block-secrets", name="Work in progress", draft="deny contains x if { false }", mode="draft")
        )
        await s.commit()
    body = (await api.post(URL, json={"items": ["secrets"]}, headers=ADMIN)).json()
    assert body["results"]["secrets"]["ok"]
    draft, new = await policies()
    assert (draft.id, draft.mode, draft.rego) == ("block-secrets", "draft", "")
    assert (new.id, new.mode) == ("block-secrets-2", "monitor")


async def test_a_policy_engine_that_doesnt_answer_fails_only_its_item(api):
    class Down(engine.RegoCpp):
        async def check(self, pid, body):
            raise engine.PolicyError("Couldn't reach the policy engine (OPA).")

    service.set_engine(Down())
    body = (await api.post(URL, json={}, headers=ADMIN)).json()
    assert body["results"]["secrets"] == {"ok": False, "message": "Couldn't reach the policy engine (OPA)."}
    assert body["results"]["approval"]["ok"] and body["results"]["budget"]["ok"]
    assert await policies() == []
    assert (body["done"], body["of"]) == (2, 3)


async def test_only_admins(api):
    assert (await api.get(URL, headers=BUILDER)).status_code == 403
    assert (await api.post(URL, json={}, headers=BUILDER)).status_code == 403


async def test_a_budget_must_be_a_real_limit(api):
    assert (await api.post(URL, json={"budget_usd": 0}, headers=ADMIN)).status_code == 422
    assert (await api.post(URL, json={"budget_duration": "a month"}, headers=ADMIN)).status_code == 422
