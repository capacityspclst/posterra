"""Policy decisions for Posterra's control points, and replay against past calls."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import (
    Alias,
    Connection,
    ConnectorCall,
    IdeAction,
    Model,
    ModelServer,
    Policy,
    PolicyDecision,
    PromptRecord,
    now,
    sessions,
)
from ..usage.store import _provider
from . import detect
from .engine import NotLoaded, Opa, PolicyError, RegoCpp, package_name

log = logging.getLogger("posterra.policy")

LIVE = ("enforce", "monitor")
# gateway: model calls through the LiteLLM gateway. connector: Connector Hub
# actions, from Studio agents (via flow), MCP clients (via mcp) and the console.
# ide: what a coding agent is about to do (POST /api/ide/actions/check).
POINTS = ("gateway", "connector", "ide")
CONNECTOR_FIELDS = ("connection", "connector", "action", "access", "via", "agent_stage")
# ide point: kind (command|read|write|mcp|fetch|browser), the command, path,
# MCP tool or URL, the client that asked (posterra-vscode, claude-code-hook, ...)
# and the guidance level the organisation set for the developer ("" if none).
# auto (true, false or null) says whether the agent would go ahead without asking.
IDE_FIELDS = ("kind", "command", "path", "tool", "url", "client", "level")
SYNC_SECONDS = 5.0
LOCATION_SECONDS = 30.0
MAX_EXAMPLES = 200

_engine: Opa | RegoCpp | None = None
_loaded: str | None = None
_live: dict[str, tuple[str, int, tuple[str, ...]]] = {}  # id -> (mode, version, points)
_checked = 0.0
_lock = asyncio.Lock()
_locations: dict[str, tuple[float, str, list[str]]] = {}
_replays: dict[str, asyncio.Task[None]] = {}


def engine() -> Opa | RegoCpp:
    """The policy engine for this process: OPA when an OPA URL is set, otherwise
    rego-cpp in process.
    """
    global _engine
    if _engine is None:
        url = get_settings().opa_url
        _engine = Opa(url) if url else RegoCpp()
    return _engine


def set_engine(e: Opa | RegoCpp | None) -> None:
    """Tests choose the evaluator."""
    global _engine, _loaded, _checked
    _engine, _loaded, _checked = e, None, 0.0
    _live.clear()
    _locations.clear()


async def sync(session: AsyncSession, force: bool = False) -> dict[str, tuple[str, int, tuple[str, ...]]]:
    """Load live policies into the evaluator when they changed (checked every few seconds)."""
    global _loaded, _checked
    if not force and time.monotonic() - _checked < SYNC_SECONDS and _loaded is not None:
        return _live
    async with _lock:
        rows = (
            await session.execute(
                select(Policy.id, Policy.mode, Policy.version, Policy.points, Policy.rego).where(
                    Policy.mode.in_(LIVE), Policy.rego != ""
                )
            )
        ).all()
        live = {r.id: (r.mode, r.version, tuple(r.points or ["gateway"])) for r in rows}
        sig = hashlib.sha256(repr(sorted(live.items())).encode()).hexdigest()
        if force or sig != _loaded:
            await engine().load({r.id: r.rego for r in rows})
            _live.clear()
            _live.update(live)
            _loaded = sig
        _checked = time.monotonic()
    return _live


async def model_location(session: AsyncSession, alias: str) -> tuple[str, list[str]]:
    """Where a model alias can send a call: "local", "cloud" or "" (unknown),
    and the cloud providers. Fallback aliases count, since the gateway may use them."""
    hit = _locations.get(alias)
    if hit and time.monotonic() - hit[0] < LOCATION_SECONDS:
        return hit[1], hit[2]
    aliases = {a.name: a for a in (await session.scalars(select(Alias))).all()}
    seen, todo, model_ids = set(), [alias], []
    while todo:
        name = todo.pop()
        a = aliases.get(name)
        if a is None or name in seen:
            continue
        seen.add(name)
        model_ids += list(a.model_ids or [])
        for f in a.fallbacks or []:
            todo += [f] if isinstance(f, str) else list(f.values()) if isinstance(f, dict) else []
    kinds: list[str] = []
    providers: set[str] = set()
    if model_ids:
        rows = (
            await session.execute(
                select(ModelServer.kind, ModelServer.id)
                .join(Model, Model.server_id == ModelServer.id)
                .where(Model.id.in_(model_ids))
            )
        ).all()
        from ..db import ProviderConfig

        cloud_ids = [sid for kind, sid in rows if kind == "cloud"]
        kinds = [kind for kind, _ in rows]
        if cloud_ids:
            providers = {
                _provider(p)
                for p in (
                    await session.scalars(
                        select(ProviderConfig.provider).where(ProviderConfig.server_id.in_(cloud_ids))
                    )
                )
            }
    where = "cloud" if "cloud" in kinds else "local" if kinds else ""
    _locations[alias] = (time.monotonic(), where, sorted(providers))
    return where, sorted(providers)


def build_input(
    *,
    point: str,
    text: str,
    user: str = "",
    workspace: str = "",
    key: str = "",
    agent: str = "",
    model: str = "",
    model_location: str = "",
    providers: list[str] | None = None,
    call_type: str = "",
    findings: detect.Findings | None = None,
    outside_workspace: bool = False,
    auto: bool | None = None,
    **fields: str,
) -> dict[str, Any]:
    """The policy input. At the connector point, `fields` adds connection,
    connector, action, access (read|write), via (flow|mcp|console) and
    agent_stage (published|draft, for Studio agents). At the ide point it adds
    kind, command, path, tool, url, client and level, and outside_workspace
    and auto are set."""
    f = findings or detect.scan(text)
    return {
        "point": point,
        "user": user,
        "workspace": workspace,
        "key": key,
        "agent": agent,
        "model": model,
        "model_location": model_location,
        "providers": providers or [],
        "call_type": call_type,
        **{k: str(fields.get(k, "")) for k in CONNECTOR_FIELDS},
        **{k: str(fields.get(k, "")) for k in IDE_FIELDS},
        "outside_workspace": bool(outside_workspace),
        "auto": auto,
        "text": text[: detect.MAX_TEXT],
        "detections": f.as_input(),
    }


@dataclass
class Decision:
    """What the policies decided for one call: allow, deny or redact, the reasons, the
    types to redact, and every policy that matched, including those only monitoring.
    """

    action: str = "allow"  # allow | deny | redact
    reasons: list[str] = field(default_factory=list)
    redact: set[str] = field(default_factory=set)
    hits: list[dict[str, Any]] = field(default_factory=list)  # per policy, incl. monitor


async def decide(session: AsyncSession, inp: dict[str, Any]) -> Decision:
    """Evaluate the live policies for one input. Only enforcing policies change the
    action; monitoring ones are just recorded in hits. Redaction applies at the
    gateway only. Reloads the policies once if the engine had lost them.
    """
    live = await sync(session)
    d = Decision()
    point = inp.get("point", "gateway")
    if not applies(live, point):
        return d
    try:
        results = await engine().evaluate(inp)
    except NotLoaded:
        live = await sync(session, force=True)
        results = await engine().evaluate(inp)
    by_package = {package_name(pid): pid for pid in live}
    for pkg, r in sorted(results.items()):
        pid = by_package.get(pkg, pkg)
        mode, version, points = live.get(pid, ("", 0, ()))
        if not mode or point not in points or not (r["deny"] or r["redact"]):
            continue
        d.hits.append({"policy": pid, "version": version, "mode": mode, "deny": r["deny"], "redact": r["redact"]})
        if mode != "enforce":
            continue
        d.reasons += r["deny"]
        if point == "gateway":
            d.redact |= set(r["redact"])
    if d.reasons:
        d.action = "deny"
    elif d.redact:
        d.action = "redact"
    return d


def decision_target(inp: dict[str, Any]) -> str:
    """What a decision was about, for the decision log: a connector action, or for
    coding tools the kind and the command, tool, URL or path.
    """
    if inp.get("point") == "ide":
        what = inp.get("command") or inp.get("tool") or inp.get("url") or inp.get("path") or ""
        return f"{inp.get('kind', '')}: {what}"
    return f"{inp['connection']}.{inp['action']}" if inp.get("connection") else ""


def applies(live: dict[str, tuple[str, int, tuple[str, ...]]], point: str) -> bool:
    """Whether any live policy covers this enforcement point."""
    return any(point in pts for _, _, pts in live.values())


async def log_decision(session: AsyncSession, inp: dict[str, Any], d: Decision) -> None:
    """Record each policy that would deny or redact, enforcing or monitoring, in the
    decision log.
    """
    for h in d.hits:
        for action, reasons in (("deny", h["deny"]), ("redact", h["redact"])):
            if reasons:
                session.add(
                    PolicyDecision(
                        point=inp.get("point", "gateway"),
                        policy_id=h["policy"],
                        policy_version=h["version"],
                        mode=h["mode"],
                        action=action,
                        reasons=list(reasons)[:20],
                        user=inp.get("user", "")[:200],
                        key=inp.get("key", "")[:200],
                        workspace=inp.get("workspace", "")[:200],
                        agent=inp.get("agent", "")[:300],
                        model=inp.get("model", "")[:300],
                        target=decision_target(inp)[:300],
                    )
                )
    if d.hits:
        await session.commit()


# --------------------------------------------------------------- replay
def draft_sha(body: str) -> str:
    """A short hash of a policy's text, so a replay result can be matched to the draft
    it tested.
    """
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def record_input(r: PromptRecord) -> dict[str, Any] | None:
    """A past gateway call as policy input, for replays. None when its prompt has been
    purged.
    """
    if r.purged_at is not None:
        return None
    text = detect.message_text(r.prompt)
    prov = _provider(r.provider)
    return build_input(
        point="gateway",
        text=text,
        user=r.user,
        workspace=r.workspace,
        key=r.key_alias,
        agent=r.agent_name,
        model=r.model_alias or r.model,
        model_location="local" if prov == "local" else "cloud" if r.provider else "",
        providers=[] if prov == "local" or not r.provider else [prov],
        call_type=r.call_type,
    )


def call_input(c: ConnectorCall, connector: str) -> dict[str, Any]:
    """A past Connector Hub action as policy input. The call log keeps no
    arguments, so text is empty and nothing is detected."""
    return build_input(
        point="connector",
        text="",
        user=c.caller if c.via != "flow" else "",
        workspace=c.workspace,
        agent=c.agent,
        connection=c.connection_id,
        connector=connector,
        action=c.action,
        access="write" if c.write else "read",
        via=c.via,
        agent_stage=c.agent_stage or "",
    )


def ide_input(a: IdeAction) -> dict[str, Any]:
    """A past coding-agent action as policy input. Secrets were replaced
    before it was stored, so checks on secrets don't fire on replay."""
    command = a.target if a.kind == "command" else ""
    url = a.target if a.kind in ("fetch", "browser") else ""
    return build_input(
        point="ide",
        text=a.target,
        user=a.user,
        workspace=a.workspace,
        outside_workspace=a.outside_workspace,
        kind=a.kind,
        command=command,
        path=a.path,
        tool=a.tool,
        url=url,
        client=a.client,
        level=a.level or "",
        auto=a.auto,
    )


async def _replay_items(days: int, points: list[str]) -> tuple[list[dict[str, Any]], int, bool, datetime]:
    """Past calls at the policy's points, newest first: (items, purged, capped, oldest)."""
    cap = get_settings().policy_replay_max_records
    since = datetime.now(UTC) - timedelta(days=days)
    items: list[dict[str, Any]] = []
    purged = 0
    capped = False
    async with sessions()() as session:
        if "gateway" in points:
            q = (
                select(PromptRecord)
                .where(PromptRecord.received_at >= since)
                .order_by(PromptRecord.received_at.desc())
                .limit(cap + 1)
            )
            records = list((await session.scalars(q)).all())
            capped |= len(records) > cap
            for r in records[:cap]:
                inp = record_input(r)
                if inp is None:
                    purged += 1
                    continue
                items.append(
                    {
                        "source": "gateway",
                        "record_id": r.record_id,
                        "at": r.received_at,
                        "user": r.user,
                        "key": r.key_alias,
                        "workspace": r.workspace,
                        "agent": r.agent_name,
                        "model": r.model_alias or r.model,
                        "target": "",
                        "input": inp,
                    }
                )
        if "connector" in points:
            types = dict((await session.execute(select(Connection.id, Connection.type))).all())
            q2 = select(ConnectorCall).where(ConnectorCall.at >= since).order_by(ConnectorCall.at.desc()).limit(cap + 1)
            calls = list((await session.scalars(q2)).all())
            capped |= len(calls) > cap
            for c in calls[:cap]:
                inp = call_input(c, types.get(c.connection_id, ""))
                items.append(
                    {
                        "source": "connector",
                        "record_id": c.id,
                        "at": c.at,
                        "user": inp["user"],
                        "key": "",
                        "workspace": c.workspace,
                        "agent": c.agent,
                        "model": "",
                        "target": decision_target(inp),
                        "via": c.via,
                        "input": inp,
                    }
                )
        if "ide" in points:
            q3 = select(IdeAction).where(IdeAction.at >= since).order_by(IdeAction.at.desc()).limit(cap + 1)
            actions = list((await session.scalars(q3)).all())
            capped |= len(actions) > cap
            for a in actions[:cap]:
                inp = ide_input(a)
                items.append(
                    {
                        "source": "ide",
                        "record_id": a.id,
                        "at": a.at,
                        "user": a.user,
                        "key": "",
                        "workspace": a.workspace,
                        "agent": a.client,
                        "model": "",
                        "target": decision_target(inp),
                        "input": inp,
                    }
                )
    oldest = min((i["at"] for i in items if i["at"]), default=since)
    return items, purged, capped, oldest


async def run_replay(policy_id: str, body: str, days: int, by: str, points: list[str] | None = None) -> dict[str, Any]:
    """Evaluate a draft against the last `days` days of calls at its points:
    the prompt record (gateway) and the Connector Hub call log (connector)."""
    points = list(points or ["gateway"])
    items, purged, capped, oldest = await _replay_items(days, points)
    results = await engine().try_draft(policy_id, body, [i["input"] for i in items]) if items else []

    denied = redacted = 0
    reasons: Counter[str] = Counter()
    entities: Counter[str] = Counter()
    by_user: Counter[str] = Counter()
    by_workspace: Counter[str] = Counter()
    by_source: Counter[str] = Counter()
    examples = []
    for item, res in zip(items, results, strict=True):
        if not (res["deny"] or res["redact"]):
            continue
        if res["deny"]:
            denied += 1
            reasons.update(res["deny"])
        else:
            redacted += 1
        entities.update(res["redact"])
        by_user[item["user"] or item["key"] or item["agent"] or "(unknown)"] += 1
        by_workspace[item["workspace"] or "(none)"] += 1
        by_source[item["source"]] += 1
        if len(examples) < MAX_EXAMPLES:
            examples.append(
                {
                    **{k: v for k, v in item.items() if k not in ("input", "at")},
                    "at": item["at"].isoformat() if item["at"] else None,
                    "deny": res["deny"],
                    "redact": res["redact"],
                }
            )
    return {
        "status": "done",
        "sha": draft_sha(body),
        "points": points,
        "days": days,
        "by": by,
        "finished_at": now().isoformat(),
        "from": oldest.isoformat(),
        "records": len(items) + purged,
        "evaluated": len(items),
        "purged": purged,
        "capped": capped,
        "denied": denied,
        "redacted": redacted,
        "by_source": dict(by_source),
        "reasons": [{"reason": k, "count": v} for k, v in reasons.most_common(20)],
        "entities": [{"entity": k, "count": v} for k, v in entities.most_common(20)],
        "by_user": [{"name": k, "count": v} for k, v in by_user.most_common(10)],
        "by_workspace": [{"name": k, "count": v} for k, v in by_workspace.most_common(10)],
        "examples": examples,
    }


def start_replay(policy_id: str, body: str, days: int, by: str, points: list[str] | None = None) -> None:
    """Run a replay in the background; the result lands on the policy."""

    async def job() -> None:
        """Run the replay and save its result on the policy, as failed if anything went
        wrong.
        """
        try:
            result = await run_replay(policy_id, body, days, by, points)
        except PolicyError as exc:
            result = {"status": "failed", "sha": draft_sha(body), "days": days, "by": by, "message": str(exc)}
        except Exception as exc:  # keep the policy usable whatever happened
            log.exception("replay of %s failed", policy_id)
            result = {"status": "failed", "sha": draft_sha(body), "days": days, "by": by, "message": str(exc)[:500]}
        async with sessions()() as session:
            p = await session.get(Policy, policy_id)
            if p is not None:
                p.last_replay = result
                await session.commit()

    old = _replays.get(policy_id)
    if old and not old.done():
        old.cancel()
    _replays[policy_id] = asyncio.create_task(job())


async def wait_for_replay(policy_id: str) -> None:
    """Tests wait for the background replay."""
    t = _replays.get(policy_id)
    if t:
        await t
