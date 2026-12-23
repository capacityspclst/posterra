"""Agents: publish a Studio flow, give it its own gateway key, retire it.

Builders call these from Studio (same sign-in, through /posterra-api on the Studio
host). The Posterra Model component fetches the agent's key at run time through
the internal endpoint, so the key never sits in the flow.

With approvals on, a builder's first publish asks for a review instead: the
agent waits as `pending` until a reviewer (or a platform admin) approves it,
then the builder clicks Publish again to get the key. Platform admins publish
without review, and nobody can review their own agent.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..adapters.kube import slug
from ..adapters.langflow import BuilderError
from ..adapters.litellm import GatewayError, tokens_to_budget
from ..addons import require_studio
from ..auth import Principal, current_principal, require_admin, require_builder, require_internal, require_reviewer
from ..config import Settings, get_settings
from ..crypto import decrypt, encrypt
from ..db import Agent, Alias, Setting, get_session, now
from ..deps import adapters
from ..inventory.workflow import saved_workflow

router = APIRouter(tags=["agents"])
UUID_RE = re.compile(r"^[0-9a-fA-F-]{32,36}$")
APPROVAL_KEY = "agents.approval"
IN_REVIEW = ("pending", "approved", "rejected")


async def approval_required(session: AsyncSession, settings: Settings) -> bool:
    """On or off as an admin last set it on the Approvals page, else as installed."""
    row = await session.get(Setting, APPROVAL_KEY)
    return row.flag if row else settings.agent_approval_required


async def _lock_review(session: AsyncSession, flow_id: str) -> None:
    """Serialize publication, reviewer decisions and withdrawal for one flow."""
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"),
            {"name": f"agent-review:{flow_id}"},
        )


def _flow_revision(flow: dict[str, Any], owner_sub: str, workspace: str) -> str:
    # Hash the saved graph, including node parameters and edges, without
    # retaining another copy of the graph or disclosing it to the reviewer.
    """A hash of the flow as saved (owner, workspace, name, description and graph), so
    a review approves exactly what was submitted.
    """
    saved = [owner_sub, workspace, flow.get("name"), flow.get("description"), flow.get("data")]
    return hashlib.sha256(json.dumps(saved, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _flow_summary(flow: dict[str, Any]) -> dict[str, Any]:
    """What a reviewer needs to see, captured when the review is asked for (a
    reviewer may not be able to open the builder's Studio project)."""
    nodes = (flow.get("data") or {}).get("nodes") or []
    parts: list[str] = []
    for n in nodes:
        if not isinstance(n, dict) or n.get("type") == "noteNode":
            continue
        d = n.get("data") or {}
        label = str((d.get("node") or {}).get("display_name") or d.get("type") or "").strip()
        if label:
            parts.append(label[:120])
    return {
        "description": str(flow.get("description") or "")[:2000],
        "components": sorted(set(parts))[:80],
        "component_count": len(parts),
    }


async def _default_models(session: AsyncSession, settings: Settings) -> list[str]:
    """The aliases a new agent's key may use: the chart's defaults that exist, else
    every alias.
    """
    aliases = {a.name for a in (await session.scalars(select(Alias))).all()}
    return [m for m in settings.agent_default_models if m in aliases] or sorted(aliases)


class PublishIn(BaseModel):
    """Publish options: the workspace (one of the builder's), and whether to create the
    agent's gateway key.
    """

    workspace: str | None = Field(default=None, max_length=60)
    create_api_key: bool = True


def _workspace(who: Principal, wanted: str | None) -> str:
    """The workspace to publish in: the one asked for if the builder is a member, else
    their first, else default.
    """
    spaces = sorted(g.split("/", 1)[1] for g in who.groups if g.startswith("workspaces/"))
    if wanted:
        if wanted not in spaces and wanted != "default":
            raise HTTPException(403, f"You are not a member of the {wanted} workspace.")
        return wanted
    return spaces[0] if spaces else "default"


def _agent_out(a: Agent, settings: Settings, info: dict[str, Any] | None = None) -> dict[str, Any]:
    """A published or in-review agent for the console and Studio: owner, workspace,
    status, endpoint and review state.
    """
    return {
        "flow_id": a.flow_id,
        "name": a.name,
        "owner": a.owner,
        "workspace": a.workspace,
        "status": a.status,
        "endpoint": a.endpoint,
        "key_alias": a.key_alias,
        "models": a.models,
        "budget_usd": a.budget_usd,
        "budget_duration": a.budget_duration,
        "spend_usd": round(float((info or {}).get("spend") or 0.0), 4),
        "published_at": a.published_at,
        "requested_at": a.requested_at,
        "reviewed_by": a.reviewed_by,
        "reviewed_at": a.reviewed_at,
        "review_note": a.review_note,
    }


def _embed_snippet(settings: Settings, flow_id: str, api_key: str) -> str:
    """HTML that embeds the agent as a chat window on a web page (Langflow's embedded
    chat).
    """
    return (
        '<script src="https://cdn.jsdelivr.net/gh/langflow-ai/langflow-embedded-chat@v1.0.7/dist/build/static/js/bundle.min.js"></script>\n'
        f'<langflow-chat host_url="{settings.studio_public_url}" flow_id="{flow_id}" '
        f'api_key="{api_key or "<your API key>"}" window_title="Ask our agent"></langflow-chat>'
    )


@router.post("/api/agents/{flow_id}/publish", dependencies=[Depends(require_studio)])
async def publish(
    flow_id: str,
    body: PublishIn | None = None,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_builder),
) -> dict[str, Any]:
    """Publish a Studio flow as an agent: an endpoint and a gateway key of its own.
    When approval is required, a builder's publish becomes a review request instead.
    Audited, failures too.
    """
    body = body or PublishIn()
    if not UUID_RE.match(flow_id):
        raise HTTPException(400, "That does not look like an agent id.")
    await _lock_review(session, flow_id)
    try:
        flow = await adapters().builder.flow(who.token, flow_id)
    except BuilderError as exc:
        raise HTTPException(502, str(exc)) from exc
    if flow is None:
        raise HTTPException(404, "We couldn't find that agent in your Studio projects.")
    name = (flow.get("name") or "Agent").strip()[:200]
    workspace = _workspace(who, body.workspace)
    gw = adapters().gateway
    agent = await session.get(Agent, flow_id)
    first_time = agent is None or agent.status != "published" or not agent.key_token
    if first_time and not who.has(settings.admin_role) and await approval_required(session, settings):
        revision = _flow_revision(flow, who.sub, workspace)
        approved = agent and agent.status == "approved" and (agent.review or {}).get("revision") == revision
        if not approved:
            return await _request_review(session, settings, who, agent, flow, flow_id, name, workspace, revision)
    if agent is None:
        agent = Agent(flow_id=flow_id, name=name, owner=who.username, owner_sub=who.sub)
        session.add(agent)
    agent.name, agent.workspace, agent.status = name, workspace, "published"
    agent.endpoint = f"{settings.studio_public_url}/api/v1/run/{flow_id}"
    if first_time:
        models = await _default_models(session, settings)
        agent.models = models
        agent.budget_usd = settings.agent_default_budget_usd or (
            tokens_to_budget(settings.agent_default_token_budget) or 0.0
        )
        agent.budget_duration = settings.agent_default_budget_duration
        agent.tpm_limit, agent.rpm_limit = settings.agent_default_tpm, settings.agent_default_rpm
        agent.key_alias = f"agent-{slug(name, 40)}-{flow_id[:8]}"
        try:
            team = f"ws-{slug(workspace, 50)}"
            await gw.ensure_team(team, workspace)
            created = await gw.generate_key(
                {
                    "key_alias": agent.key_alias,
                    "models": models,
                    "team_id": team,
                    "max_budget": agent.budget_usd or None,
                    "budget_duration": agent.budget_duration if agent.budget_usd else None,
                    "tpm_limit": agent.tpm_limit or None,
                    "rpm_limit": agent.rpm_limit or None,
                    "metadata": {
                        "posterra_agent_id": flow_id,
                        "agent": name,
                        "owner": who.username,
                        "workspace": workspace,
                        "posterra_owner_type": "agent",
                        "posterra_owner": flow_id,
                        "posterra_workspace": workspace,
                        "posterra_key_id": f"agent-{flow_id}",
                    },
                }
            )
        except GatewayError as exc:
            await audit.record(who.username, "agents.publish", name, {"flow_id": flow_id, "error": str(exc)}, "failed")
            raise HTTPException(502, f"We couldn't create the agent's gateway key. Your agent is saved. {exc}") from exc
        agent.key_token = created.get("token_id") or created.get("token") or ""
        agent.key_encrypted = encrypt(settings.encryption_key, created["key"])
        if not agent.key_token:
            info = await gw.key_info(created["key"])
            agent.key_token = info.get("token", "")
    agent.workflow = saved_workflow(flow, set(await session.scalars(select(Alias.name))))
    await session.commit()

    api_key = ""
    if body.create_api_key or not agent.endpoint_key_encrypted:
        try:
            api_key = await adapters().builder.create_api_key(who.token, f"{agent.key_alias} endpoint")
        except BuilderError:
            api_key = ""
        if api_key:
            agent.endpoint_key_encrypted = encrypt(settings.encryption_key, api_key)
            await session.commit()
        if not body.create_api_key:
            api_key = ""
    await audit.record(
        who.username,
        "agents.publish" if first_time else "agents.republish",
        name,
        {"flow_id": flow_id, "workspace": workspace, "key_alias": agent.key_alias, "models": agent.models},
    )
    return {
        **_agent_out(agent, settings),
        "message": f"{name} is live. Share the link with your team.",
        "api_key": api_key,
        "curl": (
            f"curl -X POST '{agent.endpoint}' -H 'Content-Type: application/json' "
            f"-H 'x-api-key: {api_key or '<your API key>'}' "
            '-d \'{"input_value": "Hello", "input_type": "chat", "output_type": "chat"}\''
        ),
        "embed": _embed_snippet(settings, flow_id, api_key),
    }


async def _request_review(
    session: AsyncSession,
    settings: Settings,
    who: Principal,
    agent: Agent | None,
    flow: dict[str, Any],
    flow_id: str,
    name: str,
    workspace: str,
    revision: str,
) -> dict[str, Any]:
    """Send a draft for review, or update a pending request with a newer draft.
    Reviewers are told when a request is new.
    """
    if agent is None:
        agent = Agent(flow_id=flow_id, name=name, owner=who.username, owner_sub=who.sub)
        session.add(agent)
    again = agent.status == "pending"
    updated = not again or (agent.review or {}).get("revision") != revision
    # Whoever asks is accountable for it, and so can't approve it themselves
    agent.owner, agent.owner_sub = who.username, who.sub
    agent.name, agent.workspace, agent.status = name, workspace, "pending"
    agent.review = {**_flow_summary(flow), "revision": revision}
    if updated:
        agent.requested_at = now()
    agent.reviewed_by, agent.reviewed_at, agent.review_note = "", None, ""
    await session.commit()
    if updated:
        await audit.record(
            who.username,
            "agents.review_requested",
            name,
            {"flow_id": flow_id, "workspace": workspace, "revision": revision},
        )
    return {
        **_agent_out(agent, settings),
        "message": (
            f"{name} is still waiting for a reviewer. We've updated what they will see."
            if again
            else f"{name} has been sent for review. Once a reviewer approves it, "
            "choose Publish agent to get its endpoint and key."
        ),
        "api_key": "",
    }


# ---------------------------------------------------------------- review
class DecisionIn(BaseModel):
    """A reviewer's note and the revision they reviewed, so a decision can't apply to a
    newer draft.
    """

    note: str = Field(default="", max_length=2000)
    revision: str = Field(default="", max_length=64)


class ApprovalSettingIn(BaseModel):
    """Whether agents need a reviewer's approval before they go live."""

    required: bool


def _review_out(a: Agent, settings: Settings, models: list[str]) -> dict[str, Any]:
    """An agent in review: the draft's details and the aliases its key would get."""
    review = a.review or {}
    return {
        **_agent_out(a, settings),
        "revision": review.get("revision", ""),
        "description": review.get("description", ""),
        "components": review.get("components", []),
        "component_count": review.get("component_count", 0),
        # What publishing will give it: the default models, budget and limits
        "would_get": {
            "models": models,
            "budget_usd": settings.agent_default_budget_usd
            or (tokens_to_budget(settings.agent_default_token_budget) or 0.0),
            "budget_duration": settings.agent_default_budget_duration,
        },
    }


@router.get("/api/agents/reviews")
async def reviews(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_reviewer),
) -> dict[str, Any]:
    """Agents waiting for review and recent decisions (reviewers and admins)."""
    rows = (
        await session.scalars(select(Agent).where(Agent.status.in_(IN_REVIEW)).order_by(Agent.requested_at.desc()))
    ).all()
    decided = (
        await session.scalars(
            select(Agent)
            .where(Agent.reviewed_at.is_not(None), Agent.status.in_(("approved", "rejected", "published")))
            .order_by(Agent.reviewed_at.desc())
            .limit(25)
        )
    ).all()
    models = await _default_models(session, settings)
    return {
        "required": await approval_required(session, settings),
        "can_change": who.has(settings.admin_role),
        "me": who.username,
        "pending": [_review_out(a, settings, models) for a in rows if a.status == "pending"],
        "decided": [_review_out(a, settings, models) for a in decided],
    }


async def _decide(
    flow_id: str, approve: bool, body: DecisionIn, session: AsyncSession, settings: Settings, who: Principal
) -> dict[str, Any]:
    """Approve or send back a pending agent. Reviewers can't decide on their own
    agents, sending back needs a reason, and the revision must still be the one
    submitted. Audited.
    """
    await _lock_review(session, flow_id)
    agent = await session.get(Agent, flow_id)
    if agent is None:
        raise HTTPException(404, "Agent not found.")
    if agent.status != "pending":
        raise HTTPException(404, f"This agent is {agent.status}. Refresh the review queue.")
    if agent.owner_sub == who.sub:
        raise HTTPException(403, "You can't review your own agent. Ask another reviewer.")
    note = body.note.strip()
    if not approve and not note:
        raise HTTPException(400, "Say why, so the builder knows what to change.")
    revision = (agent.review or {}).get("revision")
    if not revision:
        raise HTTPException(409, "Ask the builder to send the current draft again before reviewing it.")
    if body.revision != revision:
        raise HTTPException(409, "The review request changed. Reload it before making a decision.")
    agent.status = "approved" if approve else "rejected"
    agent.reviewed_by, agent.reviewed_at, agent.review_note = who.username, now(), note
    await audit.record(
        who.username,
        "agents.approve" if approve else "agents.reject",
        agent.name,
        {"flow_id": flow_id, "owner": agent.owner, "note": agent.review_note, "revision": revision},
        session=session,
    )
    await session.commit()
    return _review_out(agent, settings, await _default_models(session, settings))


@router.post("/api/agents/{flow_id}/approve")
async def approve(
    flow_id: str,
    body: DecisionIn | None = None,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_reviewer),
) -> dict[str, Any]:
    """Approve a pending agent; the builder can then publish it."""
    return await _decide(flow_id, True, body or DecisionIn(), session, settings, who)


@router.post("/api/agents/{flow_id}/reject")
async def reject(
    flow_id: str,
    body: DecisionIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_reviewer),
) -> dict[str, Any]:
    """Send a pending agent back to its builder with a reason."""
    return await _decide(flow_id, False, body, session, settings, who)


@router.put("/api/agents/approval")
async def set_approval(
    body: ApprovalSettingIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Turn approval before publishing on or off. Audited."""
    row = await session.get(Setting, APPROVAL_KEY)
    if row is None:
        row = Setting(key=APPROVAL_KEY)
        session.add(row)
    row.flag = body.required
    await session.commit()
    await audit.record(who.username, "agents.approval_setting", "agents", {"required": body.required})
    return {"required": body.required}


@router.post("/api/agents/{flow_id}/retire")
async def retire(
    flow_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(current_principal),
) -> dict[str, Any]:
    """Retire an agent (its key is deleted) or withdraw its review request. Only its
    owner or a platform admin. Audited.
    """
    await _lock_review(session, flow_id)
    agent = await session.get(Agent, flow_id)
    if agent is None or agent.status not in ("published", *IN_REVIEW):
        raise HTTPException(404, "This agent is not published.")
    if agent.owner_sub != who.sub and not who.has(settings.admin_role):
        raise HTTPException(403, "Only the agent's owner or a platform admin can retire it.")
    if agent.status in IN_REVIEW:
        # Not live yet: withdraw the request
        await session.delete(agent)
        await session.commit()
        await audit.record(who.username, "agents.review_withdrawn", agent.name, {"flow_id": flow_id})
        return {"withdrawn": flow_id}
    try:
        if agent.key_token:
            await adapters().gateway.delete_keys([agent.key_token])
    except GatewayError as exc:
        raise HTTPException(502, str(exc)) from exc
    agent.status, agent.key_token, agent.key_encrypted = "retired", "", ""
    agent.endpoint_key_encrypted = ""
    await session.commit()
    await audit.record(who.username, "agents.retire", agent.name, {"flow_id": flow_id})
    return {"retired": flow_id}


@router.get("/api/agents")
async def list_agents(
    mine: bool = False,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(current_principal),
) -> list[dict[str, Any]]:
    """Published agents: the caller's own, or every agent for a platform admin."""
    q = select(Agent).order_by(Agent.published_at.desc())
    if mine or not who.has(settings.admin_role):
        q = q.where(Agent.owner_sub == who.sub)
    return [_agent_out(a, settings) for a in (await session.scalars(q)).all()]


@router.get("/api/agents/{flow_id}")
async def get_agent(
    flow_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(current_principal),
) -> dict[str, Any]:
    """An agent's publishing state for Studio's Publish button. Someone else's agent
    looks like an unpublished draft.
    """
    agent = await session.get(Agent, flow_id)
    is_admin = who.has(settings.admin_role)
    needs_review = not is_admin and await approval_required(session, settings)
    if agent is None or (agent.owner_sub != who.sub and not is_admin):
        return {"flow_id": flow_id, "status": "draft", "review_required": needs_review}
    info: dict[str, Any] = {}
    if agent.key_token and agent.status == "published":
        try:
            info = await adapters().gateway.key_info(agent.key_token)
        except GatewayError:
            info = {}
    if needs_review and agent.status == "approved":
        try:
            flow = await adapters().builder.flow(who.token, flow_id)
        except BuilderError:
            flow = None
        if flow is not None:
            revision = _flow_revision(flow, who.sub, _workspace(who, None))
            needs_review = (agent.review or {}).get("revision") != revision
    return {
        **_agent_out(agent, settings, info),
        "review_required": needs_review and (agent.status != "published" or not agent.key_token),
    }


# ---------------------------------------------------------------- internal
@router.get("/internal/agents/{flow_id}/gateway", dependencies=[Depends(require_internal)])
async def agent_gateway(
    flow_id: str, session: AsyncSession = Depends(get_session), settings: Settings = Depends(get_settings)
) -> dict[str, Any]:
    """The gateway key a flow should use: its own once published, the shared
    builder key while it is a draft."""
    agent = await session.get(Agent, flow_id) if UUID_RE.match(flow_id or "") else None
    if agent and agent.status == "published" and agent.key_encrypted:
        return {
            "published": True,
            "key": decrypt(settings.encryption_key, agent.key_encrypted),
            "key_alias": agent.key_alias,
            "models": agent.models,
        }
    return {"published": False, "key": settings.builder_gateway_key, "key_alias": "langflow-builder", "models": []}


@router.get("/internal/aliases", dependencies=[Depends(require_internal)])
async def internal_aliases(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    """Aliases with at least one model, for Studio's model picker (internal)."""
    return [
        {"name": a.name, "type": a.type, "description": a.description}
        for a in (await session.scalars(select(Alias).order_by(Alias.name))).all()
        if a.model_ids
    ]


@router.get("/internal/agents", dependencies=[Depends(require_internal)])
async def internal_agents(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    """Published agents another agent may call (Posterra Agent Call)."""
    rows = (await session.scalars(select(Agent).where(Agent.status == "published").order_by(Agent.name))).all()
    return [{"flow_id": a.flow_id, "name": a.name, "workspace": a.workspace} for a in rows if a.endpoint_key_encrypted]


class RunIn(BaseModel):
    """One run of a published agent by another agent: the input, the calling flow and a
    session id.
    """

    input: str = Field(min_length=1, max_length=50_000)
    caller_flow_id: str = ""
    session_id: str = Field(default="", max_length=200)


@router.post("/internal/agents/{flow_id}/run", dependencies=[Depends(require_internal)])
async def internal_run(
    flow_id: str,
    body: RunIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Run a published agent for another agent (Agent team template), with its own key.
    An agent can't call itself (internal).
    """
    agent = await session.get(Agent, flow_id) if UUID_RE.match(flow_id) else None
    if agent is None or agent.status != "published" or not agent.endpoint_key_encrypted:
        raise HTTPException(404, "That agent is not published.")
    if body.caller_flow_id and body.caller_flow_id == flow_id:
        raise HTTPException(400, "An agent can't call itself.")
    try:
        text = await adapters().builder.run(
            decrypt(settings.encryption_key, agent.endpoint_key_encrypted),
            flow_id,
            body.input,
            f"posterra-call-{body.session_id}"[:200] if body.session_id else "",
        )
    except BuilderError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"text": text, "agent": agent.name}
