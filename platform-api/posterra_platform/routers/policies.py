"""Policies: Rego policies enforced at Posterra's control points, tried on past calls first.

Admins write a policy (or start from a template), choose where it applies
(model calls at the gateway, Connector Hub actions, or both), try it on a
sample input, replay it against past calls to see exactly which it would
have blocked or redacted, then publish it in monitor mode (log only) or
enforce mode. The gateway and the Connector Hub ask /internal/policy/check
before every model call and every connector action.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..auth import Principal, require_admin, require_internal
from ..db import Policy, PolicyDecision, get_session, now
from ..policy import detect, service
from ..policy.engine import CONNECTOR_EXAMPLE, IDE_EXAMPLE, INPUT_EXAMPLE, TEMPLATES, Opa, PolicyError

router = APIRouter(tags=["policies"])

MODES = ("monitor", "enforce", "off")
MAX_REGO = 100_000


def _slug(text: str) -> str:
    """A policy id from its name: lower case, hyphens, at most 50 characters."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "policy"


def _points(v: list[Any] | None) -> list[str]:
    """Where a policy applies, sorted; the gateway when nothing is set."""
    return sorted(v or ["gateway"])


def _replayed(p: Policy) -> bool:
    """A finished replay of exactly this draft at exactly these points."""
    r = p.last_replay or {}
    return (
        r.get("status") == "done"
        and r.get("sha") == service.draft_sha(p.draft)
        and _points(r.get("points")) == _points(p.draft_points)
    )


def _out(p: Policy, full: bool = False) -> dict[str, Any]:
    """A policy for the console: its mode, version and points, decisions in the last
    week, and whether the last replay still matches the draft. With full, the draft
    and published Rego too.
    """
    replay = dict(p.last_replay or {})
    stale = bool(replay) and (
        replay.get("sha") != service.draft_sha(p.draft) or _points(replay.get("points")) != _points(p.draft_points)
    )
    if not full:
        replay.pop("examples", None)
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "mode": p.mode,
        "points": _points(p.points),
        "draft_points": _points(p.draft_points),
        "version": p.version,
        "published_at": p.published_at.isoformat() if p.published_at else None,
        "published_by": p.published_by,
        "unpublished_changes": p.draft != p.rego or _points(p.draft_points) != _points(p.points),
        "last_replay": replay,
        "replay_stale": stale,
        "updated_by": p.updated_by,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
        **({"draft": p.draft, "rego": p.rego} if full else {}),
    }


async def _get(session: AsyncSession, policy_id: str) -> Policy:
    """A policy by id, or a 404."""
    p = await session.get(Policy, policy_id)
    if p is None:
        raise HTTPException(404, "That policy doesn't exist.")
    return p


async def _compile(policy_id: str, body: str) -> None:
    """Check a draft compiles in OPA: 400 with OPA's error when it doesn't, 502 when
    OPA can't be reached. Drafts are limited to 100 KB.
    """
    if len(body) > MAX_REGO:
        raise HTTPException(400, "Keep a policy under 100 KB.")
    try:
        err = await service.engine().check(policy_id, body)
    except PolicyError as exc:
        raise HTTPException(502, str(exc)) from exc
    if err:
        raise HTTPException(400, f"The policy doesn't compile: {err}")


# ------------------------------------------------------------------ read
@router.get("/api/policies")
async def overview(
    session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Every policy with its decisions in the last 7 days, the latest decisions,
    whether OPA is answering, the templates to start from and example inputs for Try
    (admins only).
    """
    policies = (await session.scalars(select(Policy).order_by(Policy.name))).all()
    since = now() - timedelta(days=7)
    counts = (
        await session.execute(
            select(PolicyDecision.policy_id, PolicyDecision.mode, PolicyDecision.action, func.count())
            .where(PolicyDecision.at >= since)
            .group_by(PolicyDecision.policy_id, PolicyDecision.mode, PolicyDecision.action)
        )
    ).all()
    week: dict[str, dict[str, int]] = {}
    for pid, mode, action, n in counts:
        week.setdefault(pid, {})[f"{action}" if mode == "enforce" else f"would_{action}"] = n
    recent = (await session.scalars(select(PolicyDecision).order_by(PolicyDecision.id.desc()).limit(50))).all()
    return {
        "engine": "opa" if isinstance(service.engine(), Opa) else "rego-cpp",
        "policies": [{**_out(p), "last_7_days": week.get(p.id, {})} for p in policies],
        "decisions": [
            {
                "at": d.at.isoformat() if d.at else None,
                "policy_id": d.policy_id,
                "mode": d.mode,
                "action": d.action,
                "reasons": d.reasons,
                "user": d.user,
                "key": d.key,
                "workspace": d.workspace,
                "agent": d.agent,
                "model": d.model,
                "point": d.point,
                "target": d.target,
            }
            for d in recent
        ],
        "templates": TEMPLATES,
        "input_example": INPUT_EXAMPLE,
        "connector_example": CONNECTOR_EXAMPLE,
        "ide_example": IDE_EXAMPLE,
    }


@router.get("/api/policies/{policy_id}")
async def get_policy(
    policy_id: str, session: AsyncSession = Depends(get_session), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """One policy with its draft and published Rego."""
    return _out(await _get(session, policy_id), full=True)


# ------------------------------------------------------------------ write
class PolicyIn(BaseModel):
    """A new policy: name and description, and Rego written by hand or from a template,
    with the points it applies at.
    """

    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    template: str = ""
    rego: str = ""
    points: list[str] | None = None


Points = list[Annotated[str, Field(pattern="^(gateway|connector|ide)$")]]


class PolicyPatch(BaseModel):
    """Changes to a policy's name, description, draft or where the draft will apply.
    The live version only changes on publish.
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    draft: str | None = None
    # Where the draft applies once published
    draft_points: Points | None = Field(default=None, min_length=1)


@router.post("/api/policies", status_code=201)
async def create_policy(
    body: PolicyIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Create a policy as a draft that does nothing until it is published. The Rego
    must compile. Audited.
    """
    tpl = next((t for t in TEMPLATES if t["id"] == body.template), None)
    if body.template and tpl is None:
        raise HTTPException(400, "Unknown template.")
    rego = body.rego or (tpl["rego"] if tpl else "")
    if body.points and any(x not in service.POINTS for x in body.points):
        raise HTTPException(400, "Points are gateway, connector and ide.")
    if not rego.strip():
        raise HTTPException(400, "Write the policy or pick a template.")
    base = _slug(body.name)
    pid, n = base, 2
    while await session.get(Policy, pid):
        pid, n = f"{base}-{n}", n + 1
    await _compile(pid, rego)
    p = Policy(
        id=pid,
        name=body.name.strip(),
        description=body.description or (tpl["description"] if tpl else ""),
        draft=rego,
        draft_points=_points(body.points or (tpl.get("points") if tpl else None)),
        created_by=who.username,
        updated_by=who.username,
    )
    session.add(p)
    await session.commit()
    await audit.record(who.username, "policy.create", pid, {"template": body.template, "sha": service.draft_sha(rego)})
    return _out(p, full=True)


@router.put("/api/policies/{policy_id}")
async def update_policy(
    policy_id: str,
    body: PolicyPatch,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Change a policy's draft (it must compile), name, description or points. Audited."""
    p = await _get(session, policy_id)
    if body.draft is not None:
        await _compile(policy_id, body.draft)
        p.draft = body.draft
    if body.name is not None:
        p.name = body.name.strip()
    if body.description is not None:
        p.description = body.description
    if body.draft_points is not None:
        p.draft_points = _points(list(set(body.draft_points)))
    p.updated_by = who.username
    await session.commit()
    await audit.record(
        who.username,
        "policy.update",
        policy_id,
        {"sha": service.draft_sha(p.draft), "fields": list(body.model_dump(exclude_none=True))},
    )
    return _out(p, full=True)


@router.delete("/api/policies/{policy_id}")
async def delete_policy(
    policy_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete a policy and take it off the gateway and connectors straight away.
    Audited.
    """
    p = await _get(session, policy_id)
    await session.delete(p)
    await session.commit()
    await service.sync(session, force=True)
    await audit.record(who.username, "policy.delete", policy_id, {"name": p.name, "was": p.mode})
    return {"ok": True}


# ------------------------------------------------------------------ try it
class TryIn(BaseModel):
    """A test input for a policy, against the draft (or the given Rego) without
    recording anything.
    """

    draft: str | None = None
    input: dict[str, Any] = Field(default_factory=dict)


@router.post("/api/policies/{policy_id}/try")
async def try_policy(
    policy_id: str,
    body: TryIn,
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Run the draft (or unsaved text) on one input. Detections come from input.text."""
    p = await _get(session, policy_id)
    rego = p.draft if body.draft is None else body.draft
    await _compile(policy_id, rego)
    point = body.input.get("point")
    base = CONNECTOR_EXAMPLE if point == "connector" else IDE_EXAMPLE if point == "ide" else INPUT_EXAMPLE
    raw = {**base, **body.input}
    inp = service.build_input(
        **{
            k: str(raw.get(k) or "")
            for k in (
                "point",
                "user",
                "workspace",
                "key",
                "agent",
                "model",
                "model_location",
                "call_type",
                *service.CONNECTOR_FIELDS,
                *service.IDE_FIELDS,
            )
        },
        providers=list(raw.get("providers") or []),
        outside_workspace=raw.get("outside_workspace") in (True, "true", "1", 1),
        auto=None if raw.get("auto") is None else raw.get("auto") in (True, "true", "1", 1),
        text=str(raw.get("text") or ""),
    )
    try:
        [res] = await service.engine().try_draft(policy_id, rego, [inp])
    except PolicyError as exc:
        raise HTTPException(400, str(exc)) from exc
    preview = detect.redact(inp["text"], set(res["redact"]))[0] if res["redact"] and not res["deny"] else None
    return {"input": inp, "deny": res["deny"], "redact": res["redact"], "redacted_text": preview}


# ------------------------------------------------------------------ replay and publish
class ReplayIn(BaseModel):
    """How many past days of calls to replay a draft on (at most 30)."""

    days: int = Field(default=30, ge=1, le=30)


@router.post("/api/policies/{policy_id}/replay", status_code=202)
async def replay(
    policy_id: str,
    body: ReplayIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Start replaying the draft on past calls in the background, to see what it would
    have blocked, redacted or flagged before it goes live. Audited.
    """
    p = await _get(session, policy_id)
    await _compile(policy_id, p.draft)
    points = _points(p.draft_points)
    p.last_replay = {
        "status": "running",
        "sha": service.draft_sha(p.draft),
        "points": points,
        "days": body.days,
        "by": who.username,
        "started_at": now().isoformat(),
    }
    await session.commit()
    service.start_replay(policy_id, p.draft, body.days, who.username, points)
    await audit.record(
        who.username,
        "policy.replay",
        policy_id,
        {"days": body.days, "sha": service.draft_sha(p.draft), "points": points},
    )
    return _out(p)


class PublishIn(BaseModel):
    """Publish as monitor (record only) or enforce. Publishing a draft that wasn't
    replayed needs without_replay.
    """

    mode: str = Field(pattern="^(monitor|enforce)$")
    # Publishing without a replay of this exact draft must be deliberate.
    without_replay: bool = False


@router.post("/api/policies/{policy_id}/publish")
async def publish(
    policy_id: str,
    body: PublishIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Publish the draft as the policy's new version, in monitor or enforce mode, and
    push it to OPA. Refused unless this exact draft was replayed at these points, or
    without_replay is set. Audited.
    """
    p = await _get(session, policy_id)
    await _compile(policy_id, p.draft)
    replayed = _replayed(p)
    if not replayed and not body.without_replay:
        raise HTTPException(
            409,
            "Replay this version against past calls before publishing it, or publish it without a replay on purpose.",
        )
    p.rego, p.points, p.mode, p.version = p.draft, _points(p.draft_points), body.mode, p.version + 1
    p.published_at, p.published_by = now(), who.username
    await session.commit()
    try:
        await service.sync(session, force=True)
    except PolicyError as exc:
        raise HTTPException(502, f"Published, but the policy engine didn't take it yet: {exc}") from exc
    await audit.record(
        who.username,
        "policy.publish",
        policy_id,
        {
            "mode": body.mode,
            "version": p.version,
            "sha": service.draft_sha(p.rego),
            "points": p.points,
            "replayed": replayed,
        },
    )
    return _out(p, full=True)


class ModeIn(BaseModel):
    """A policy's mode: monitor, enforce or off."""

    mode: str = Field(pattern="^(monitor|enforce|off)$")


@router.post("/api/policies/{policy_id}/mode")
async def set_mode(
    policy_id: str,
    body: ModeIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Switch a published policy between monitor, enforce and off without changing its
    Rego. Audited.
    """
    p = await _get(session, policy_id)
    if not p.rego:
        raise HTTPException(409, "Publish the policy first.")
    before, p.mode = p.mode, body.mode
    await session.commit()
    await service.sync(session, force=True)
    await audit.record(who.username, "policy.mode", policy_id, {"from": before, "to": body.mode, "version": p.version})
    return _out(p)


# ------------------------------------------------------------------ gateway and Connector Hub
class CheckIn(BaseModel):
    """One call to check against live policies: where it happens (gateway or
    connector), who and what made it, and its text.
    """

    point: str = Field(default="gateway", pattern="^(gateway|connector)$")
    user: str = ""
    key: str = ""
    workspace: str = ""
    agent: str = ""
    model: str = ""
    call_type: str = ""
    # gateway: the chat messages
    messages: list[Any] = Field(default_factory=list)
    # connector: the action and its arguments as text
    connection: str = ""
    connector: str = ""
    action: str = ""
    access: str = ""
    via: str = ""
    agent_stage: str = ""
    text: str = ""


@router.post("/internal/policy/check", dependencies=[Depends(require_internal)])
async def check(body: CheckIn, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Check one model call or connector action against the live policies (internal:
    the gateway and the Connector Hub). 503 when OPA can't answer; the caller
    decides whether to fail open (POSTERRA_POLICY_FAIL_OPEN).
    """
    try:
        return await _check(body, session)
    except PolicyError as exc:
        # The gateway decides what an unavailable check means (POSTERRA_POLICY_FAIL_OPEN).
        raise HTTPException(503, str(exc)) from exc


async def _check(body: CheckIn, session: AsyncSession) -> dict[str, Any]:
    """Evaluate the live policies for this point on the call: allow, block, redact or
    flag, with the policies that decided and the redacted text. Decisions are
    recorded.
    """
    live = await service.sync(session)
    if not service.applies(live, body.point):
        return {"action": "allow"}
    text = detect.message_text(body.messages) if body.messages else body.text
    where, providers = await service.model_location(session, body.model) if body.model else ("", [])
    inp = service.build_input(
        point=body.point,
        text=text,
        user=body.user,
        workspace=body.workspace,
        key=body.key,
        agent=body.agent,
        model=body.model,
        model_location=where,
        providers=providers,
        call_type=body.call_type,
        **{k: getattr(body, k) for k in service.CONNECTOR_FIELDS},
    )
    d = await service.decide(session, inp)
    await service.log_decision(session, inp, d)
    out: dict[str, Any] = {"action": d.action, "reasons": d.reasons}
    if d.action == "redact" and body.messages:
        out["messages"], out["redacted"] = detect.redact_messages(body.messages, d.redact)
    return out
