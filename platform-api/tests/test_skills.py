"""The organisation's skill library (phase 4 of docs/posterra-code-next.md):
the skill format checked as Posterra Code checks it, versions reviewed on
Approvals, group limits, delivery to coding-tools keys, and guidance levels
per group enforced at the ide point."""

import base64
import hashlib
import io
import json
import zipfile
from pathlib import Path

import httpx
import jwt
import pytest
from sqlalchemy import select

from posterra_platform import coding_keys, config, db, deps, ide, skills
from posterra_platform.policy import engine, service

BUILT_IN = Path(__file__).resolve().parents[2] / "clients" / "vscode" / "skills"


def headers(username, *roles, groups=()):
    claims = {
        "sub": f"sub-{username}",
        "preferred_username": username,
        "realm_access": {"roles": list(roles)},
        "groups": list(groups),
    }
    return {"Authorization": "Bearer " + jwt.encode(claims, "x" * 32, algorithm="HS256")}


ADMIN = headers("admin", "posterra-platform-admin")
RITA = headers("rita", "posterra-reviewer")
BEN = headers("ben", "posterra-builder", groups=["/payments"])
DANA_KEY = "sk-dana-coding-key-0123456789"
OMAR_KEY = "sk-omar-coding-key-0123456789"
DANA = {"Authorization": f"Bearer {DANA_KEY}", "X-Posterra-Client": "posterra-vscode/0.5.0"}
OMAR = {"Authorization": f"Bearer {OMAR_KEY}", "X-Posterra-Client": "posterra-vscode/0.5.0"}

SKILL_MD = """---
name: query-warehouse
description: Answer a question from the sales warehouse with one read-only query. Use for sales numbers.
---

1. Ask which numbers they need.
2. Run one read-only query and explain the answer.
"""
POSTERRA_YAML = """title: Query the sales warehouse
icon: search
level: guided
read_only: true
tools: [warehouse.query]
ask:
  - id: question
    question: What do you want to know?
"""


def token(key):
    return hashlib.sha256(key.encode()).hexdigest()


def files(md=SKILL_MD, yml=POSTERRA_YAML, **extra):
    out = {"SKILL.md": md, "posterra.yaml": yml, **extra}
    return [
        {"path": p, "content_b64": base64.b64encode(c.encode() if isinstance(c, str) else c).decode()}
        for p, c in out.items()
        if c is not None
    ]


class FakeGateway:
    async def list_deployments(self):
        return []

    async def key_info(self, key):
        return {}

    async def close(self):
        pass


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setenv("POSTERRA_AUTH_INSECURE_DEV", "true")
    monkeypatch.setenv("POSTERRA_ENCRYPTION_KEY", "k")
    monkeypatch.setenv("POSTERRA_CONNECTOR_HUB_URL", "")
    monkeypatch.setenv("POSTERRA_GATEWAY_PUBLIC_URL", "https://gateway.example.com")
    config.get_settings.cache_clear()
    db.init_engine(f"sqlite+aiosqlite:///{tmp_path}/skills.db")
    await db.create_schema()
    async with db.sessions()() as s:
        for kid, owner, key, groups in (
            ("k1", "dana", DANA_KEY, ["payments", "workspaces/default"]),
            ("k2", "omar", OMAR_KEY, ["support"]),
        ):
            s.add(
                db.ApiKey(
                    id=kid,
                    name=coding_keys.KEY_NAME,
                    owner_type="user",
                    owner=owner,
                    key_token=token(key),
                    models=[],
                    status="active",
                    lineage_id=kid,
                    groups=groups,
                )
            )
        await s.commit()
    deps.set_adapters(deps.Adapters(gateway=FakeGateway(), identity=None, kube=None, builder=None))  # type: ignore[arg-type]
    ide.reset_cache()
    e = engine.RegoCpp()
    service.set_engine(e)
    from posterra_platform.main import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://posterra") as client:
        yield client
    await e.close()
    service.set_engine(None)
    config.get_settings.cache_clear()


# ------------------------------------------------------------------ the format
def folder(path: Path) -> dict[str, bytes]:
    return {str(p.relative_to(path)): p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()}


@pytest.mark.skipif(not BUILT_IN.is_dir(), reason="the extension's skills aren't in this checkout")
def test_the_extensions_built_in_skills_pass_the_same_checks():
    names = []
    for d in sorted(p for p in BUILT_IN.iterdir() if p.is_dir()):
        c = skills.check_skill(skills.check_files(list(folder(d).items())))
        assert c.name == d.name
        names.append(c.name)
    assert len(names) == 8
    explain = skills.check_skill(skills.check_files(list(folder(BUILT_IN / "explain-code").items())))
    assert explain.settings["read_only"] is True


def test_the_format_is_checked_like_posterra_code_checks_it():
    ok = skills.check_skill({p["path"]: base64.b64decode(p["content_b64"]) for p in files()})
    assert ok.name == "query-warehouse" and ok.settings["title"] == "Query the sales warehouse"
    assert ok.settings["tools"] == ["warehouse.query"] and ok.settings["ask"][0]["id"] == "question"

    def problems(md=SKILL_MD, yml=POSTERRA_YAML):
        try:
            skills.check_skill({"SKILL.md": md.encode(), **({"posterra.yaml": yml.encode()} if yml else {})})
        except skills.SkillError as exc:
            return exc.problems
        return []

    assert any(
        "unexpected front-matter fields: level" in p
        for p in problems(SKILL_MD.replace("---\n\n", "level: guided\n---\n\n"))
    )
    assert any("lowercase" in p for p in problems(SKILL_MD.replace("name: query-warehouse", "name: Query-Warehouse")))
    assert any("unknown keys: levle" in p for p in problems(yml="levle: guided\n"))
    assert any("level must be one of" in p for p in problems(yml="level: admin\n"))
    assert any("cost_hint_usd" in p for p in problems(yml="cost_hint_usd: [2, 1]\n"))
    assert any("no instructions" in p for p in problems(SKILL_MD.split("\n\n1.")[0] + "\n"))
    assert problems(yml="") == []  # posterra.yaml is optional

    for bad in ("../x", "/etc/passwd", "a/../../b", "a\\b", "", "a//b", "./SKILL.md"):
        assert skills.clean_path(bad) is None, bad
    assert skills.clean_path("scripts/run.py") == "scripts/run.py"
    # A folder one level down is the skill's root.
    nested = skills.check_files([("query-warehouse/SKILL.md", b"x"), ("query-warehouse/posterra.yaml", b"y")])
    assert set(nested) == {"SKILL.md", "posterra.yaml"}
    with pytest.raises(skills.SkillError):
        skills.check_files([("big.bin", b"0" * (skills.MAX_FILE + 1))])
    # The hash covers paths and contents, not the order they came in.
    a = skills.digest({"SKILL.md": b"1", "x": b"2"})
    assert a == skills.digest({"x": b"2", "SKILL.md": b"1"}) and a != skills.digest({"SKILL.md": b"1", "y": b"2"})


def zipped(entries, link=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, data in entries:
            z.writestr(path, data)
        if link:
            info = zipfile.ZipInfo(link)
            info.external_attr = 0o120777 << 16
            z.writestr(info, "/etc/passwd")
    return buf.getvalue()


def test_zips_are_read_safely():
    got = skills.from_zip(zipped([("s/SKILL.md", "a"), ("__MACOSX/s/._SKILL.md", "junk")]))
    assert got == [("s/SKILL.md", b"a")]
    with pytest.raises(skills.SkillError, match="link"):
        skills.from_zip(zipped([("SKILL.md", "a")], link="evil"))
    with pytest.raises(skills.SkillError, match="isn't a zip"):
        skills.from_zip(b"not a zip")
    with pytest.raises(skills.SkillError, match="add up"):
        skills.from_zip(zipped([(f"f{i}", "0" * 400_000) for i in range(3)]))


# ------------------------------------------------------------------ the library and reviews
async def config_skills(api, who=DANA):
    r = await api.get("/api/ide/config", headers=who)
    assert r.status_code == 200, r.text
    return r.json()


async def test_a_skill_is_reviewed_then_reaches_the_right_group(api):
    r = await api.post(
        "/api/skills", json={"files": files(), "groups": ["payments"], "change_note": "First"}, headers=BEN
    )
    assert r.status_code == 201, r.text
    assert r.json()["pending"] == 1 and r.json()["live_version"] == 0
    assert (await config_skills(api))["skills"] == []  # not before review

    queue = (await api.get("/api/skills/reviews/queue", headers=RITA)).json()
    [p] = queue["pending"]
    assert p["name"] == "query-warehouse" and p["groups"] == ["payments"] and p["owner"] == "ben"
    assert p["skill_md"] == SKILL_MD and "warehouse.query" in p["posterra_yaml"] and p["tools"] == ["warehouse.query"]
    assert (await api.get("/api/skills/reviews/queue", headers=BEN)).status_code == 403

    # Nobody reviews their own; turning one down needs a note.
    ben_reviewer = headers("ben", "posterra-reviewer")
    r = await api.post("/api/skills/query-warehouse/approve", json={"version": 1}, headers=ben_reviewer)
    assert r.status_code == 403
    r = await api.post("/api/skills/query-warehouse/reject", json={"version": 1}, headers=RITA)
    assert r.status_code == 400
    r = await api.post("/api/skills/query-warehouse/approve", json={"version": 1, "note": "Fine"}, headers=RITA)
    assert r.status_code == 200 and r.json()["live_version"] == 1
    r = await api.post("/api/skills/query-warehouse/approve", json={"version": 1}, headers=RITA)
    assert r.status_code == 409

    # Dana (payments) gets it; Omar (support) doesn't, and can't download it.
    c = await config_skills(api)
    [s] = c["skills"]
    assert s["name"] == "query-warehouse" and s["version"] == 1
    assert s["url"] == "https://gateway.example.com/api/ide/skills/query-warehouse"
    assert (await config_skills(api, OMAR))["skills"] == []
    assert (await api.get("/api/ide/skills/query-warehouse", headers=OMAR)).status_code == 404
    got = (await api.get("/api/ide/skills/query-warehouse", headers=DANA)).json()
    content = {f["path"]: base64.b64decode(f["content_b64"]) for f in got["files"]}
    assert content["SKILL.md"].decode() == SKILL_MD
    assert skills.digest(content) == got["sha256"] == s["sha256"]
    assert (await api.get("/api/ide/skills/query-warehouse", headers=ADMIN)).status_code == 401  # keys only


async def test_versions_rollback_retire_and_admins(api):
    await api.post("/api/skills", json={"files": files(), "groups": []}, headers=BEN)
    await api.post("/api/skills/query-warehouse/approve", json={"version": 1}, headers=RITA)
    v1 = (await config_skills(api, OMAR))["skills"][0]  # no groups: everyone

    # Nothing changed: refused. A changed version waits while version 1 stays live.
    same = await api.post("/api/skills/query-warehouse/versions", json={"files": files(), "groups": []}, headers=BEN)
    assert same.status_code == 409
    v2_files = files(md=SKILL_MD.replace("one read-only query", "one read-only query (at most 1,000 rows)"))
    r = await api.post("/api/skills/query-warehouse/versions", json={"files": v2_files}, headers=BEN)
    assert r.status_code == 201 and r.json()["pending"] == 2
    assert (await config_skills(api, OMAR))["skills"][0]["version"] == 1
    # Someone else's skill: only its author and admins change it. Its name can't change.
    other = headers("cara", "posterra-builder")
    r = await api.post("/api/skills/query-warehouse/versions", json={"files": v2_files}, headers=other)
    assert r.status_code == 403
    renamed = files(md=SKILL_MD.replace("name: query-warehouse", "name: other-name"))
    r = await api.post("/api/skills/query-warehouse/versions", json={"files": renamed}, headers=BEN)
    assert r.status_code == 400 and any("can't change" in p for p in r.json()["detail"]["problems"])

    queue = (await api.get("/api/skills/reviews/queue", headers=RITA)).json()["pending"]
    assert [q["changed"] for q in queue] == [["SKILL.md"]] and queue[0]["live"]["version"] == 1
    await api.post("/api/skills/query-warehouse/approve", json={"version": 2}, headers=RITA)
    assert (await config_skills(api, OMAR))["skills"][0]["version"] == 2

    # An admin goes back to version 1; only approved versions can be live.
    assert (await api.put("/api/skills/query-warehouse/live", json={"version": 1}, headers=BEN)).status_code == 403
    r = await api.put("/api/skills/query-warehouse/live", json={"version": 1}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["live_version"] == 1
    assert (await config_skills(api, OMAR))["skills"][0]["sha256"] == v1["sha256"]

    # An admin's own version goes live without review.
    r = await api.post(
        "/api/skills/query-warehouse/versions", json={"files": v2_files, "groups": ["support"]}, headers=ADMIN
    )
    assert r.status_code == 201 and r.json()["live_version"] == 3
    assert (await config_skills(api, OMAR))["skills"][0]["version"] == 3
    assert (await config_skills(api))["skills"] == []  # Dana isn't in support

    # Retired: nobody gets it; versions stay; an admin restores it.
    assert (await api.post("/api/skills/query-warehouse/retire", headers=BEN)).status_code == 200
    assert (await config_skills(api, OMAR))["skills"] == []
    assert (await api.post("/api/skills/query-warehouse/restore", headers=BEN)).status_code == 403
    assert (await api.post("/api/skills/query-warehouse/restore", headers=ADMIN)).status_code == 200
    assert (await config_skills(api, OMAR))["skills"][0]["version"] == 3

    # A builder sees their own skills and those live for their groups; reviewers see all.
    listing = (await api.get("/api/skills", headers=BEN)).json()
    assert [s["name"] for s in listing["skills"]] == ["query-warehouse"] and listing["skills"][0]["can_change"]
    assert (await api.get("/api/skills", headers=other)).json()["skills"] == []
    assert len((await api.get("/api/skills", headers=RITA)).json()["skills"]) == 1

    async with db.sessions()() as s:
        actions = [a.action for a in (await s.scalars(select(db.AuditEvent).order_by(db.AuditEvent.id))).all()]
    for a in ("skills.add", "skills.approve", "skills.version", "skills.live", "skills.retire", "skills.restore"):
        assert a in actions


async def test_uploads_are_checked(api):
    r = await api.post("/api/skills", json={"files": files(md=SKILL_MD.replace("name:", "nme:"))}, headers=BEN)
    assert r.status_code == 400 and r.json()["detail"]["problems"]
    r = await api.post("/api/skills", json={"files": [{"path": "../SKILL.md", "content_b64": "eA=="}]}, headers=BEN)
    assert r.status_code == 400
    z = zipped([("query-warehouse/SKILL.md", SKILL_MD), ("query-warehouse/posterra.yaml", POSTERRA_YAML)])
    r = await api.post("/api/skills", json={"zip_b64": base64.b64encode(z).decode()}, headers=BEN)
    assert r.status_code == 201, r.text
    assert (await api.post("/api/skills", json={"files": files()}, headers=BEN)).status_code == 409
    viewer = headers("vic", "posterra-viewer")
    assert (await api.post("/api/skills", json={"files": files()}, headers=viewer)).status_code == 403


# ------------------------------------------------------------------ guidance levels
async def set_levels(api, levels, sources=None):
    body = {"rules": "", "defaults": {}, "fail": "open", "levels": levels}
    if sources is not None:
        body["skill_sources"] = sources
    r = await api.put("/api/ide/settings", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


async def check(api, who=DANA, **action):
    r = await api.post("/api/ide/actions/check", json=action, headers=who)
    assert r.status_code == 200, r.text
    return r.json()


async def test_levels_per_group_are_enforced_at_the_check(api):
    c = await config_skills(api)
    assert c["level"] is None and c["actions"]["check"] is False
    assert c["skill_sources"] == {"built_in": True, "repository": True, "user": True}
    view = await set_levels(
        api,
        {"default": "standard", "groups": {"payments": "guided"}},
        {"built_in": True, "repository": False, "user": False},
    )
    assert "payments" in view["known_groups"] and view["settings"]["levels"]["groups"] == {"payments": "guided"}

    c = await config_skills(api)
    assert c["level"] == "guided" and c["actions"]["check"] is True
    assert c["skill_sources"] == {"built_in": True, "repository": False, "user": False}
    assert (await config_skills(api, OMAR))["level"] == "standard"  # the default

    # Guided: no command or change without the developer's approval.
    d = await check(api, kind="command", command="pytest -q", auto=True)
    assert d["decision"] == "deny" and "Guided" in d["reasons"][0]
    assert (await check(api, kind="command", command="pytest -q", auto=False))["decision"] == "allow"
    assert (await check(api, kind="command", command="pytest -q"))["decision"] == "deny"  # didn't say
    assert (await check(api, kind="write", path="a.py", auto=True))["decision"] == "deny"
    assert (await check(api, kind="read", path="a.py", auto=True))["decision"] == "allow"

    # Standard: safe commands may run alone; others, and every change, ask.
    assert (await check(api, OMAR, kind="command", command="pytest -q", auto=True))["decision"] == "allow"
    d = await check(api, OMAR, kind="command", command="pytest -q && rm -rf build", auto=True)
    assert d["decision"] == "deny" and "Standard" in d["reasons"][0]
    assert (await check(api, OMAR, kind="write", path="a.py", auto=True))["decision"] == "deny"

    # Groups grant: the highest level among the developer's groups applies.
    await set_levels(api, {"default": "", "groups": {"payments": "guided", "workspaces/default": "expert"}})
    assert (await config_skills(api))["level"] == "expert"
    assert (await check(api, kind="write", path="a.py", auto=True))["decision"] == "allow"
    c = await config_skills(api, OMAR)
    assert c["level"] is None and c["actions"]["check"] is False
    # Leaving levels out of the settings keeps them (older consoles).
    r = await api.put("/api/ide/settings", json={"rules": "Be careful", "defaults": {}, "fail": "open"}, headers=ADMIN)
    assert r.json()["settings"]["levels"]["groups"]["payments"] == "guided"

    async with db.sessions()() as s:
        rows = (await s.scalars(select(db.IdeAction).order_by(db.IdeAction.id))).all()
    assert rows[0].level == "guided" and rows[0].auto is True and rows[0].decision == "deny"
    assert rows[2].auto is None
    # The level and auto reach policies too, for replay and custom rules.
    inp = service.ide_input(rows[0])
    assert inp["level"] == "guided" and inp["auto"] is True
    assert json.dumps(inp)


def test_safe_commands_match_the_extensions_list():
    for c in ("pytest -q", "npm test", "git status", "go test ./...", "ls -la"):
        assert ide.is_safe_command(c), c
    for c in ("rm -rf x", "pytest; rm x", "git push", "cat .env", "npm install", "echo $(id)", "make deploy"):
        assert not ide.is_safe_command(c), c
    assert ide.level_for({"default": "", "groups": {"a": "standard", "b": "guided"}}, ["/a", "b"]) == "standard"
    assert ide.level_for({"default": "guided", "groups": {}}, []) == "guided"
    assert ide.level_denies("expert", "write", "", True) is None
    assert ide.level_denies(None, "command", "rm -rf /", True) is None
