"""The organisation's skill library (docs/posterra-code-next.md, ADR-0023).

Builders and platform admins add skills (Agent Skills folders) and new
versions of them. Each version names the groups that get it and is
reviewed on Governance → Approvals before anyone gets it, as agents are:
reviewers and platform admins decide, nobody decides on their own version,
and a platform admin's own versions go live without review. Approved
versions are kept, so an admin can go back to one.

Coding agents get the live version of each skill their key's groups may use
from /api/ide/config and /api/ide/skills/{name} (routers/ide.py).
"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from .. import audit, skills
from ..auth import Principal, current_principal, is_reviewer, require_admin, require_builder, require_reviewer
from ..config import Settings, get_settings
from ..db import Skill, SkillVersion, get_session, now

router = APIRouter(prefix="/api/skills", tags=["skills"])
NAME_RE = r"^[a-z0-9][a-z0-9-]{0,63}$"
RECENT = 20


class FileIn(BaseModel):
    """One file of a skill, base64-encoded."""

    path: str = Field(max_length=skills.MAX_PATH)
    content_b64: str = Field(max_length=(skills.MAX_FILE * 4) // 3 + 8)


class VersionIn(BaseModel):
    """A skill's folder, as files or as a zip, and who gets it."""

    files: list[FileIn] = Field(default_factory=list, max_length=skills.MAX_FILES)
    zip_b64: str = Field(default="", max_length=(skills.MAX_TOTAL * 4) // 3 + 8)
    groups: list[str] = Field(default_factory=list, max_length=skills.MAX_GROUPS)
    change_note: str = Field(default="", max_length=2000)


class DecisionIn(BaseModel):
    """A reviewer's decision on one version, with a note (required when sending it
    back).
    """

    version: int = Field(ge=1)
    note: str = Field(default="", max_length=2000)


class LiveIn(BaseModel):
    """The approved version to make live."""

    version: int = Field(ge=1)


async def _lock(session: AsyncSession, name: str) -> None:
    """Serialize new versions and decisions for one skill."""
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"), {"name": f"skill:{name}"}
        )


async def require_reader(
    who: Principal = Depends(current_principal), settings: Settings = Depends(get_settings)
) -> Principal:
    """Builders, reviewers and platform admins."""
    if not (who.has(settings.builder_role) or is_reviewer(who, settings)):
        raise HTTPException(403, "Only builders, reviewers and platform admins can see the skill library.")
    return who


def _is_admin(who: Principal, settings: Settings) -> bool:
    """True for a platform admin."""
    return who.has(settings.admin_role)


def _checked(body: VersionIn, expected: str | None = None) -> skills.Checked:
    """The uploaded files (or zip) checked as a skill; a 400 with every problem when
    they aren't one. With expected, the skill's name must not change.
    """
    try:
        if body.zip_b64:
            raw = skills.from_zip(skills.from_b64([{"path": "upload.zip", "content_b64": body.zip_b64}])[0][1])
        else:
            raw = skills.from_b64([f.model_dump() for f in body.files])
        if not raw:
            raise skills.SkillError(["Add the skill's files: at least a SKILL.md."])
        c = skills.check_skill(skills.check_files(raw), expected)
        if not re.fullmatch(NAME_RE, c.name):
            raise skills.SkillError(
                [f"'{c.name}': skills in the library use lowercase a-z, digits and hyphens in their names"]
            )
        return c
    except skills.SkillError as exc:
        raise HTTPException(
            400, {"message": "This isn't a skill Posterra Code can use.", "problems": exc.problems}
        ) from exc


def _groups(body: VersionIn) -> list[str]:
    """The groups a version is for, cleaned, or a 400."""
    try:
        return skills.clean_groups(body.groups)
    except skills.SkillError as exc:
        raise HTTPException(400, str(exc)) from exc


def version_view(v: SkillVersion) -> dict[str, Any]:
    """A skill version for the console: its title, description, guidance level, groups,
    files, status and review.
    """
    s = v.settings or {}
    return {
        "version": v.version,
        "title": v.title,
        "description": v.description,
        "level": s.get("level", "guided"),
        "read_only": bool(s.get("read_only")),
        "tools": s.get("tools") or [],
        "settings": s,
        "groups": v.groups or [],
        "files": v.file_list or [],
        "sha256": v.sha256,
        "size": v.size,
        "change_note": v.change_note,
        "status": v.status,
        "submitted_by": v.submitted_by,
        "submitted_at": v.submitted_at,
        "reviewed_by": v.reviewed_by,
        "reviewed_at": v.reviewed_at,
        "review_note": v.review_note,
    }


def skill_view(s: Skill, versions: list[SkillVersion]) -> dict[str, Any]:
    """A skill with its live version and every version, newest first."""
    ordered = sorted(versions, key=lambda v: -v.version)
    live = next((v for v in ordered if v.version == s.live_version), None)
    return {
        "name": s.name,
        "owner": s.owner,
        "retired": s.retired,
        "live_version": s.live_version,
        "live": version_view(live) if live else None,
        "pending": next((v.version for v in ordered if v.status == "pending"), None),
        "versions": [version_view(v) for v in ordered],
        "created_at": s.created_at,
        "updated_at": s.updated_at,
    }


async def _versions(session: AsyncSession, names: list[str]) -> dict[str, list[SkillVersion]]:
    """Every version of these skills, by skill name."""
    out: dict[str, list[SkillVersion]] = {n: [] for n in names}
    if names:
        for v in await session.scalars(select(SkillVersion).where(SkillVersion.skill.in_(names))):
            out.setdefault(v.skill, []).append(v)
    return out


async def _skill(session: AsyncSession, name: str) -> Skill:
    """A skill by name, or a 404."""
    s = await session.get(Skill, name)
    if s is None:
        raise HTTPException(404, "No such skill.")
    return s


async def _version(session: AsyncSession, name: str, version: int, files: bool = False) -> SkillVersion:
    """One version of a skill, optionally with its files, or a 404."""
    q = select(SkillVersion).where(SkillVersion.skill == name, SkillVersion.version == version)
    if files:
        q = q.options(undefer(SkillVersion.files))
    v = (await session.scalars(q)).first()
    if v is None:
        raise HTTPException(404, "No such version of this skill.")
    return v


async def live_skills(session: AsyncSession, groups: list[str] | frozenset[str]) -> list[SkillVersion]:
    """The live version of every skill these groups may use (for coding-tools keys)."""
    rows = (
        await session.execute(
            select(SkillVersion)
            .join(Skill, (Skill.name == SkillVersion.skill) & (Skill.live_version == SkillVersion.version))
            .where(Skill.retired.is_(False), Skill.live_version > 0, SkillVersion.status == "approved")
            .order_by(Skill.name)
        )
    ).scalars()
    return [v for v in rows if skills.for_groups(v.groups, groups)]


async def live_skill(session: AsyncSession, name: str, groups: list[str] | frozenset[str]) -> SkillVersion | None:
    """The live version of a skill if these groups may use it, else None."""
    s = await session.get(Skill, name)
    if s is None or s.retired or not s.live_version:
        return None
    v = (
        await session.scalars(
            select(SkillVersion)
            .where(
                SkillVersion.skill == name, SkillVersion.version == s.live_version, SkillVersion.status == "approved"
            )
            .options(undefer(SkillVersion.files))
        )
    ).first()
    return v if v and skills.for_groups(v.groups, groups) else None


def _can_see(s: Skill, versions: list[SkillVersion], who: Principal, settings: Settings) -> bool:
    """Reviewers and the owner see every skill; others only live skills for their
    groups.
    """
    if is_reviewer(who, settings) or s.owner == who.username:
        return True
    live = next((v for v in versions if v.version == s.live_version), None)
    return bool(live and not s.retired and skills.for_groups(live.groups, who.groups))


def _can_change(s: Skill, who: Principal, settings: Settings) -> bool:
    """Only the owner and platform admins add versions."""
    return _is_admin(who, settings) or s.owner == who.username


# ------------------------------------------------------------------ the library
@router.get("")
async def list_skills(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_reader),
) -> dict[str, Any]:
    """The skills this person can see, and what they may do on the page."""
    rows = list((await session.scalars(select(Skill).order_by(Skill.name))).all())
    versions = await _versions(session, [s.name for s in rows])
    return {
        "me": who.username,
        "is_admin": _is_admin(who, settings),
        "can_review": is_reviewer(who, settings),
        "skills": [
            {**skill_view(s, versions[s.name]), "can_change": _can_change(s, who, settings)}
            for s in rows
            if _can_see(s, versions[s.name], who, settings)
        ],
    }


@router.get("/{name}/versions/{version}")
async def get_version(
    name: str,
    version: int,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_reader),
) -> dict[str, Any]:
    """A version with its files, for the preview: text files as text."""
    s = await _skill(session, name)
    if not _can_see(s, (await _versions(session, [name]))[name], who, settings):
        raise HTTPException(404, "No such skill.")
    # Others who may use the skill see its live version; the author and reviewers see every version.
    if version != s.live_version and not (is_reviewer(who, settings) or s.owner == who.username):
        raise HTTPException(404, "No such version of this skill.")
    v = await _version(session, name, version, files=True)
    out = []
    for path, data in sorted(skills.decode(v.files).items()):
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError:
            content = None
        out.append({"path": path, "size": len(data), "text": content})
    return {"name": name, **version_view(v), "contents": out}


async def _add_version(
    session: AsyncSession, settings: Settings, who: Principal, s: Skill, c: skills.Checked, body: VersionIn, new: bool
) -> dict[str, Any]:
    """Store a new version. A platform admin's goes live at once; anyone else's waits
    for review. Refused when nothing changed. Audited.
    """
    groups = _groups(body)
    versions = (await _versions(session, [s.name]))[s.name]
    live = next((v for v in versions if v.version == s.live_version), None)
    if live and live.sha256 == c.sha256 and sorted(live.groups or []) == groups:
        raise HTTPException(409, "Nothing changed: the files and groups are the same as the live version.")
    admin = _is_admin(who, settings)
    number = max((v.version for v in versions), default=0) + 1
    for old in versions:
        if old.status == "pending":
            old.status, old.reviewed_at = "withdrawn", now()
            old.review_note = f"Replaced by version {number} before review."
    v = SkillVersion(
        skill=s.name,
        version=number,
        title=c.settings["title"],
        description=c.description,
        settings=c.settings,
        groups=groups,
        file_list=skills.file_list(c.files),
        files=skills.encode(c.files),
        sha256=c.sha256,
        size=sum(len(b) for b in c.files.values()),
        change_note=body.change_note.strip(),
        submitted_by=who.username,
        status="approved" if admin else "pending",
    )
    if admin:
        # Platform admins' own versions go live without review, as their agents do.
        v.reviewed_by, v.reviewed_at = who.username, now()
        v.review_note = "Added by a platform admin: no review needed."
        s.live_version = number
    s.updated_at = now()
    session.add(v)
    detail = {
        "version": number,
        "sha256": c.sha256,
        "groups": groups,
        "level": c.settings["level"],
        "tools": c.settings["tools"],
        "files": len(c.files),
        "live": admin,
    }
    await audit.record(
        who.username, "skills.add" if new else "skills.version", f"skill:{s.name}", detail, session=session
    )
    await session.commit()
    versions.append(v)
    return {
        **skill_view(s, versions),
        "can_change": True,
        "message": f"{c.settings['title']} version {number} is live."
        if admin
        else f"{c.settings['title']} version {number} is waiting for a reviewer on Approvals.",
    }


@router.post("", status_code=201)
async def add_skill(
    body: VersionIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """Add a new skill with its first version."""
    c = _checked(body)
    await _lock(session, c.name)
    if await session.get(Skill, c.name) is not None:
        raise HTTPException(409, f"There's already a skill called {c.name}. Add a new version of it instead.")
    s = Skill(name=c.name, owner=who.username)
    session.add(s)
    return await _add_version(session, settings, who, s, c, body, new=True)


@router.post("/{name}/versions", status_code=201)
async def add_version(
    name: str,
    body: VersionIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """Add a new version of a skill (its owner or a platform admin)."""
    await _lock(session, name)
    s = await _skill(session, name)
    if not _can_change(s, who, settings):
        raise HTTPException(403, f"Only {s.owner} and platform admins can change this skill.")
    return await _add_version(session, settings, who, s, _checked(body, name), body, new=False)


@router.post("/{name}/retire")
async def retire(
    name: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """No longer offered to anyone. Its versions are kept."""
    await _lock(session, name)
    s = await _skill(session, name)
    if not _can_change(s, who, settings):
        raise HTTPException(403, f"Only {s.owner} and platform admins can retire this skill.")
    versions = (await _versions(session, [name]))[name]
    s.retired, s.updated_at = True, now()
    for v in versions:
        if v.status == "pending":
            v.status, v.reviewed_at, v.review_note = "withdrawn", now(), "The skill was retired."
    await audit.record(
        who.username, "skills.retire", f"skill:{name}", {"live_version": s.live_version}, session=session
    )
    await session.commit()
    return {**skill_view(s, versions), "can_change": True}


@router.post("/{name}/restore")
async def restore(
    name: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Offer a retired skill again, at its last approved version. Audited."""
    await _lock(session, name)
    s = await _skill(session, name)
    if not s.live_version:
        raise HTTPException(409, "This skill has no approved version to offer.")
    s.retired, s.updated_at = False, now()
    await audit.record(
        who.username, "skills.restore", f"skill:{name}", {"live_version": s.live_version}, session=session
    )
    await session.commit()
    return {**skill_view(s, (await _versions(session, [name]))[name]), "can_change": True}


@router.put("/{name}/live")
async def set_live(
    name: str,
    body: LiveIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Go back (or forward) to another approved version."""
    await _lock(session, name)
    s = await _skill(session, name)
    v = await _version(session, name, body.version)
    if v.status != "approved":
        raise HTTPException(409, "Only an approved version can be the live one.")
    before, s.live_version, s.updated_at = s.live_version, v.version, now()
    await audit.record(
        who.username,
        "skills.live",
        f"skill:{name}",
        {"from": before, "to": v.version, "sha256": v.sha256},
        session=session,
    )
    await session.commit()
    return {**skill_view(s, (await _versions(session, [name]))[name]), "can_change": True}


# ------------------------------------------------------------------ reviews
def _text_of(files: dict[str, bytes], path: str) -> str:
    """A file's text, or an empty string when it is missing or not UTF-8."""
    data = files.get(path)
    if data is None:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return ""


@router.get("/reviews/queue")
async def reviews(
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_reviewer),
) -> dict[str, Any]:
    """Versions waiting for a reviewer, with what a reviewer needs to decide:
    the instructions and settings in full, the files, the groups, and what
    changed since the live version."""
    pending = list(
        (
            await session.scalars(
                select(SkillVersion)
                .where(SkillVersion.status == "pending")
                .options(undefer(SkillVersion.files))
                .order_by(SkillVersion.submitted_at)
            )
        ).all()
    )
    out = []
    for v in pending:
        s = await session.get(Skill, v.skill)
        if s is None:
            continue
        live = await _version(session, s.name, s.live_version, files=True) if s.live_version else None
        files = skills.decode(v.files)
        before = skills.decode(live.files) if live else {}
        changed = sorted(
            [p for p in files if p not in before or before[p] != files[p]] + [p for p in before if p not in files]
        )
        out.append(
            {
                "name": v.skill,
                **version_view(v),
                "owner": s.owner,
                "skill_md": _text_of(files, "SKILL.md"),
                "posterra_yaml": _text_of(files, "posterra.yaml"),
                "live": None
                if live is None
                else {
                    "version": live.version,
                    "groups": live.groups or [],
                    "level": (live.settings or {}).get("level"),
                },
                "changed": changed if live else [],
                "mine": v.submitted_by == who.username,
            }
        )
    decided = (
        await session.scalars(
            select(SkillVersion)
            .where(SkillVersion.status.in_(("approved", "rejected")), SkillVersion.reviewed_at.is_not(None))
            .order_by(SkillVersion.reviewed_at.desc())
            .limit(RECENT)
        )
    ).all()
    return {
        "me": who.username,
        "pending": out,
        "decided": [{"name": v.skill, **version_view(v)} for v in decided],
    }


async def _decide(session: AsyncSession, who: Principal, name: str, body: DecisionIn, approve: bool) -> dict[str, Any]:
    """Approve or send back a pending version. Nobody reviews their own skill, and
    sending back needs a note. Audited.
    """
    await _lock(session, name)
    s = await _skill(session, name)
    v = await _version(session, name, body.version)
    if v.status != "pending":
        raise HTTPException(409, "This version isn't waiting for review any more. Refresh to see the latest.")
    if v.submitted_by == who.username:
        raise HTTPException(403, "Nobody can review their own skill. Ask another reviewer.")
    if not approve and not body.note.strip():
        raise HTTPException(400, "Say what to change, so the author knows.")
    v.status = "approved" if approve else "rejected"
    v.reviewed_by, v.reviewed_at, v.review_note = who.username, now(), body.note.strip()
    went_live = approve and v.version > s.live_version
    if went_live:
        s.live_version = v.version
    s.updated_at = now()
    await audit.record(
        who.username,
        "skills.approve" if approve else "skills.reject",
        f"skill:{name}",
        {"version": v.version, "sha256": v.sha256, "groups": v.groups, "note": v.review_note, "live": went_live},
        session=session,
    )
    await session.commit()
    return {"name": name, **version_view(v), "live_version": s.live_version}


@router.post("/{name}/approve")
async def approve(
    name: str,
    body: DecisionIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_reviewer),
) -> dict[str, Any]:
    """Approve a pending version. It goes live unless a newer version is live already."""
    return await _decide(session, who, name, body, True)


@router.post("/{name}/reject")
async def reject(
    name: str,
    body: DecisionIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_reviewer),
) -> dict[str, Any]:
    """Send a pending version back to its author with a note."""
    return await _decide(session, who, name, body, False)
