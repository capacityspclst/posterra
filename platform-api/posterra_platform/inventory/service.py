"""Build the agent inventory from what Posterra records, and score each agent's risk.

Sources (docs/agent-inventory.md):
- studio: published (and retired) Studio agents
- app: service and workspace keys, i.e. outside apps calling the gateway with a Posterra key
- mcp: people whose MCP clients (Claude Desktop, Cursor, ...) used the Connector Hub
- copilot-studio, salesforce, databricks, servicenow, bedrock, vertex, foundry:
  read from the platform on a schedule (inventory/discovery.py), or imported
  from an export like oracle, workday and other

Signals come from the last 30 days of the prompt record (model calls, spend,
failures), the Connector Hub call log (actions, writes, failures), the
connections an agent can reach, and policy decisions. Nothing reads prompt text.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import (
    Agent,
    ApiKey,
    Connection,
    ConnectorCall,
    IdeClient,
    InventoryAgent,
    PolicyDecision,
    PromptRecord,
    Setting,
    now,
)
from ..usage.store import _provider

WINDOW_DAYS = 30
MCP_SEEN_DAYS = 90
SETTINGS_KEY = "inventory"
IMPORTED = (
    "foundry",
    "copilot-studio",
    "salesforce",
    "databricks",
    "servicenow",
    "bedrock",
    "vertex",
    "oracle",
    "workday",
    "other",
)
KINDS = ("studio", "app", "mcp", "ide", *IMPORTED)

# What an agent can read or change through a connector type, for the risk score.
DATA_CLASSES = {
    "workday": "HR records",
    "salesforce": "customer records",
    "microsoft-graph": "directory and groups",
    "servicenow": "IT service records",
    "rest": "business API data",
    "mcp": "MCP server tools",
}
SENSITIVE = {"HR records", "customer records", "personal data", "financial records", "health records"}


def aware(dt: datetime | None) -> datetime | None:
    """A datetime with UTC attached when the database returned it without a time zone."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


# ---------------------------------------------------------------- settings
async def get_config(session: AsyncSession) -> dict[str, Any]:
    """{hr_connections: [ids], owner_domain, attest_days}"""
    row = await session.get(Setting, SETTINGS_KEY)
    try:
        cfg = json.loads(row.value) if row and row.value else {}
    except ValueError:
        cfg = {}
    return {
        "hr_connections": list(cfg.get("hr_connections") or []),
        "owner_domain": str(cfg.get("owner_domain") or ""),
        "attest_days": int(cfg.get("attest_days") or 90),
    }


async def set_config(session: AsyncSession, cfg: dict[str, Any]) -> None:
    """Save the inventory settings."""
    row = await session.get(Setting, SETTINGS_KEY)
    if row is None:
        row = Setting(key=SETTINGS_KEY)
        session.add(row)
    row.value = json.dumps(cfg)
    await session.commit()


def owner_email(owner: str, domain: str) -> str:
    """An owner's email: as given when it is one, else the username at the
    organisation's domain, else empty.
    """
    owner = owner.strip()
    if "@" in owner:
        return owner.lower()
    return f"{owner}@{domain}".lower() if owner and domain else ""


# ---------------------------------------------------------------- sync
async def sync(session: AsyncSession) -> None:
    """Add what Posterra found since the last look; mark what's gone as retired.
    Owners set by an admin and imported agents are left as they are."""
    cfg = await get_config(session)
    existing = {r.id: r for r in (await session.scalars(select(InventoryAgent))).all()}
    seen: dict[str, dict[str, Any]] = {}

    for a in (await session.scalars(select(Agent))).all():
        if a.status not in ("published", "retired"):
            continue  # waiting for review, or rejected: not live yet
        seen[f"studio:{a.flow_id}"] = {
            "kind": "studio",
            "name": a.name,
            "workspace": a.workspace,
            "owner": a.owner,
            "description": "",
            "status": "active" if a.status == "published" else "retired",
        }

    lineages: dict[str, list[ApiKey]] = defaultdict(list)
    for k in (await session.scalars(select(ApiKey).where(ApiKey.owner_type.in_(("service", "workspace"))))).all():
        lineages[k.lineage_id or k.id].append(k)
    for lineage, keys in lineages.items():
        k = max(keys, key=lambda x: aware(x.created_at) or datetime.min.replace(tzinfo=UTC))
        live = any(x.status not in ("revoked",) for x in keys)
        seen[f"key:{lineage}"] = {
            "kind": "app",
            "name": k.name or k.owner,
            "workspace": k.workspace,
            "owner": k.created_by,
            "description": f"{'Service' if k.owner_type == 'service' else 'Workspace'} key for {k.owner}",
            "status": "active" if live else "retired",
        }

    since = now() - timedelta(days=MCP_SEEN_DAYS)
    for user, last in (
        await session.execute(
            select(ConnectorCall.caller, func.max(ConnectorCall.at))
            .where(ConnectorCall.via == "mcp", ConnectorCall.at >= since, ConnectorCall.caller != "")
            .group_by(ConnectorCall.caller)
        )
    ).all():
        seen[f"mcp:{user}"] = {
            "kind": "mcp",
            "name": f"MCP clients of {user}",
            "workspace": "",
            "owner": user,
            "description": "Claude Desktop, Cursor or another MCP client using Posterra's connections",
            "status": "active",
            "last": aware(last),
        }

    # Coding agents that read their setup from Posterra (/api/ide/config):
    # one entry per coding-tools key, so the kill switch blocks that key.
    clients: dict[str, list[IdeClient]] = defaultdict(list)
    for c in (await session.scalars(select(IdeClient).where(IdeClient.last_seen >= since))).all():
        clients[c.key_lineage].append(c)
    for lineage, rows in clients.items():
        keys = (
            await session.scalars(select(ApiKey).where((ApiKey.lineage_id == lineage) | (ApiKey.id == lineage)))
        ).all()
        live = any(k.status != "revoked" for k in keys)
        user = max(rows, key=lambda c: aware(c.last_seen) or since).user
        seen[f"ide:{lineage}"] = {
            "kind": "ide",
            "name": f"Coding agents of {user}",
            "workspace": "",
            "owner": user,
            "description": "Uses " + ", ".join(sorted({c.client for c in rows})) + " with a coding-tools key",
            "status": "active" if live else "retired",
            "last": max(aware(c.last_seen) or since for c in rows),
        }

    t = now()
    for rid, v in seen.items():
        row = existing.get(rid)
        if row is None:
            row = InventoryAgent(
                id=rid,
                kind=v["kind"],
                owner=v["owner"],
                owner_email=owner_email(v["owner"], cfg["owner_domain"]),
                first_seen=t,
            )
            session.add(row)
        row.name, row.workspace, row.description, row.status = v["name"], v["workspace"], v["description"], v["status"]
        if v["status"] == "active":
            row.last_seen = v.get("last") or t
        if not row.owner_email and row.owner:
            row.owner_email = owner_email(row.owner, cfg["owner_domain"])
    for rid, row in existing.items():
        if row.kind not in IMPORTED and rid not in seen and row.status != "retired":
            row.status = "retired"
    await session.commit()


# ---------------------------------------------------------------- signals
@dataclass
class Signals:
    """What an agent did in the last 30 days, from Posterra's own records: model calls
    and failures, spend, models and providers, connector actions and writes, data it
    can reach, policy hits, budget and when it was last used. Risk is scored from
    these.
    """

    calls: int = 0
    failed: int = 0
    spend_usd: float = 0.0
    models: set[str] = field(default_factory=set)
    providers: set[str] = field(default_factory=set)
    actions: int = 0
    action_failures: int = 0
    writes: dict[str, int] = field(default_factory=dict)  # connection.action -> count
    can_write: set[str] = field(default_factory=set)  # connection names
    data: set[str] = field(default_factory=set)
    policy_hits: int = 0
    budget_usd: float | None = None  # None: not applicable
    last_used: datetime | None = None

    def out(self) -> dict[str, Any]:
        """These signals for the console, with the failure rate."""
        total = self.calls + self.actions
        fails = self.failed + self.action_failures
        return {
            "model_calls": self.calls,
            "actions": self.actions,
            "error_rate": round(fails / total, 3) if total else 0.0,
            "spend_usd": round(self.spend_usd, 2),
            "models": sorted(self.models),
            "providers": sorted(self.providers),
            "writes": [{"target": k, "count": v} for k, v in sorted(self.writes.items(), key=lambda x: -x[1])],
            "can_write": sorted(self.can_write),
            "data": sorted(self.data),
            "policy_hits": self.policy_hits,
            "budget_usd": self.budget_usd,
            "last_used": self.last_used.isoformat() if self.last_used else None,
        }


def _seen(s: Signals, at: datetime | None) -> None:
    """Move last_used forward to this time if it is later."""
    at = aware(at)
    if at and (s.last_used is None or at > s.last_used):
        s.last_used = at


async def signals(session: AsyncSession, rows: list[InventoryAgent]) -> dict[str, Signals]:
    """The last 30 days of signals for each inventory entry, matched by agent, key,
    connector caller and coding-tools key.
    """
    since = now() - timedelta(days=WINDOW_DAYS)
    out = {r.id: Signals() for r in rows}
    agents = {a.flow_id: a for a in (await session.scalars(select(Agent))).all()}
    name_to_id = {a.name: f"studio:{fid}" for fid, a in agents.items() if a.status == "published"}
    from ..coding_keys import KEY_NAME

    keys = (
        await session.scalars(
            select(ApiKey).where(
                ApiKey.owner_type.in_(("service", "workspace"))
                | ((ApiKey.owner_type == "user") & (ApiKey.name == KEY_NAME))
            )
        )
    ).all()
    key_lineage = {k.id: k.lineage_id or k.id for k in keys}

    # Model calls through the gateway
    q = (
        select(
            PromptRecord.agent_id,
            PromptRecord.posterra_key_id,
            PromptRecord.provider,
            PromptRecord.model_alias,
            PromptRecord.status,
            func.count(),
            func.coalesce(func.sum(PromptRecord.cost), 0.0),
            func.max(PromptRecord.received_at),
        )
        .where(PromptRecord.received_at >= since)
        .group_by(
            PromptRecord.agent_id,
            PromptRecord.posterra_key_id,
            PromptRecord.provider,
            PromptRecord.model_alias,
            PromptRecord.status,
        )
    )
    for agent_id, key_id, provider, alias, status, n, cost, last in (await session.execute(q)).all():
        lineage = key_lineage.get(key_id, key_id) if key_id else ""
        rid = f"studio:{agent_id}" if agent_id else f"key:{lineage}" if lineage else ""
        s = out.get(rid) or out.get(f"ide:{lineage}" if lineage and not agent_id else "")
        if s is None:
            continue
        s.calls += n
        s.failed += n if status == "failed" else 0
        s.spend_usd += float(cost or 0)
        if alias:
            s.models.add(alias)
        if provider and _provider(provider) != "local":
            s.providers.add(_provider(provider))
        _seen(s, last)

    # Connector Hub actions
    conns = {c.id: c for c in (await session.scalars(select(Connection))).all()}
    q2 = (
        select(
            ConnectorCall.via,
            ConnectorCall.agent,
            ConnectorCall.caller,
            ConnectorCall.connection_id,
            ConnectorCall.action,
            ConnectorCall.write,
            ConnectorCall.outcome,
            func.count(),
            func.max(ConnectorCall.at),
        )
        .where(ConnectorCall.at >= since, ConnectorCall.via.in_(("flow", "mcp")))
        .group_by(
            ConnectorCall.via,
            ConnectorCall.agent,
            ConnectorCall.caller,
            ConnectorCall.connection_id,
            ConnectorCall.action,
            ConnectorCall.write,
            ConnectorCall.outcome,
        )
    )
    for via, agent, caller, conn_id, action, write, outcome, n, last in (await session.execute(q2)).all():
        rid = name_to_id.get(agent, "") if via == "flow" else f"mcp:{caller}"
        s = out.get(rid)
        if s is None:
            continue
        s.actions += n
        s.action_failures += n if outcome == "failed" else 0
        if write and outcome == "ok":
            s.writes[f"{conn_id}.{action}"] = s.writes.get(f"{conn_id}.{action}", 0) + n
        c = conns.get(conn_id)
        if c is not None and c.type in DATA_CLASSES:
            s.data.add(DATA_CLASSES[c.type])
        _seen(s, last)

    # What Studio agents could change: connections shared with their workspace
    # that allow writes and have a write action turned on.
    from ..connectors import hub

    writable = []
    for c in conns.values():
        if not (c.enabled and c.allow_write):
            continue
        try:
            acts = {a.name: a for a in hub.actions_of(c)}
        except Exception:  # noqa: BLE001 - a broken connection shouldn't hide the inventory
            continue
        if any(acts.get(n) and acts[n].write for n in c.enabled_actions or []):
            writable.append(c)
    for r in rows:
        s = out[r.id]
        if r.kind == "studio":
            a = agents.get(r.id.split(":", 1)[1])
            for c in conns.values():
                if c.enabled and (not c.workspaces or r.workspace in (c.workspaces or [])) and c.type in DATA_CLASSES:
                    s.data.add(DATA_CLASSES[c.type])
            s.can_write |= {c.name for c in writable if not c.workspaces or r.workspace in (c.workspaces or [])}
            if a is not None:
                s.budget_usd = a.budget_usd or 0.0
        elif r.kind in ("app", "ide"):
            lineage = r.id.split(":", 1)[1]
            budgets = [k.budget_usd for k in keys if (k.lineage_id or k.id) == lineage and k.status != "revoked"]
            s.budget_usd = max(budgets) if budgets else 0.0
        elif r.kind in IMPORTED:
            imp = r.imported or {}
            s.models |= {str(m) for m in imp.get("models") or []}
            s.providers |= {str(p).lower() for p in imp.get("providers") or []}
            s.data |= {str(d) for d in imp.get("data_classes") or []}
            s.can_write |= {str(w) for w in imp.get("writes_to") or []}
            s.spend_usd += float(imp.get("spend_usd_30d") or 0)
            if imp.get("error_rate") is not None:
                total = 100
                s.calls, s.failed = total, round(float(imp["error_rate"]) * total)

    # Policy blocks and flags
    q3 = (
        select(PolicyDecision.agent, PolicyDecision.user, PolicyDecision.point, func.count())
        .where(PolicyDecision.at >= since)
        .group_by(PolicyDecision.agent, PolicyDecision.user, PolicyDecision.point)
    )
    for agent, user, point, n in (await session.execute(q3)).all():
        rid = name_to_id.get(agent, "") if agent else (f"mcp:{user}" if point == "connector" and user else "")
        if rid in out:
            out[rid].policy_hits += n
    return out


# ---------------------------------------------------------------- risk
def attestation_due(r: InventoryAgent, attest_days: int) -> datetime:
    """When the owner must next confirm the agent: attest_days after the last
    confirmation, or after it was first seen.
    """
    base = aware(r.attested_at) or aware(r.first_seen) or now()
    return base + timedelta(days=attest_days)


def risk(r: InventoryAgent, s: Signals, attest_days: int) -> tuple[int, str, list[dict[str, Any]]]:
    """0-100 from what the agent can do and how it behaves, with the reasons."""
    reasons: list[tuple[int, str]] = []
    if s.writes:
        n = sum(s.writes.values())
        top = ", ".join(list(s.writes)[:3])
        reasons.append((25, f"Changed data {n} time{'s' if n != 1 else ''} in the last {WINDOW_DAYS} days ({top})"))
    elif s.can_write:
        reasons.append((15, f"Can change data in {', '.join(sorted(s.can_write)[:3])}"))
    sensitive = sorted(s.data & SENSITIVE)
    if sensitive:
        reasons.append((15, f"Reaches {', '.join(sensitive)}"))
    elif s.data:
        reasons.append((5, f"Reaches {', '.join(sorted(s.data)[:3])}"))
    if s.providers:
        reasons.append((10, f"Sends data to cloud models ({', '.join(sorted(s.providers))})"))
    if s.spend_usd >= 500:
        reasons.append((15, f"Spent ${s.spend_usd:,.0f} in {WINDOW_DAYS} days"))
    elif s.spend_usd >= 100:
        reasons.append((8, f"Spent ${s.spend_usd:,.0f} in {WINDOW_DAYS} days"))
    if s.budget_usd == 0.0 and r.kind in ("studio", "app", "ide"):
        reasons.append((5, "No spending limit on its key"))
    total = s.calls + s.actions
    rate = (s.failed + s.action_failures) / total if total else 0.0
    if total >= 10 and rate >= 0.2:
        reasons.append((15, f"{rate:.0%} of its calls failed"))
    elif total >= 10 and rate >= 0.05:
        reasons.append((7, f"{rate:.0%} of its calls failed"))
    if s.policy_hits:
        reasons.append((10, f"{s.policy_hits} policy block{'s' if s.policy_hits != 1 else ''} or flags"))
    if (r.imported or {}).get("public"):
        reasons.append((15, "Anyone can talk to it without signing in"))
    if not r.owner:
        reasons.append((20, "No owner"))
    elif r.owner_status == "left":
        reasons.append((25, f"Owner {r.owner} has left"))
    elif r.owner_status == "not_found":
        reasons.append((10, f"Owner {r.owner} not found in HR or Entra ID"))
    if r.status == "active" and attestation_due(r, attest_days) < now():
        reasons.append((10, "Owner attestation overdue"))
    score = min(100, sum(p for p, _ in reasons))
    level = "high" if score >= 60 else "medium" if score >= 30 else "low"
    return score, level, [{"points": p, "reason": t} for p, t in sorted(reasons, key=lambda x: -x[0])]


def view(r: InventoryAgent, s: Signals, attest_days: int) -> dict[str, Any]:
    """An inventory entry for the console, with its signals, risk score, level and
    reasons, owner state and attestation due date.
    """
    score, level, reasons = risk(r, s, attest_days)
    due = attestation_due(r, attest_days)
    return {
        "id": r.id,
        "kind": r.kind,
        "name": r.name,
        "description": r.description,
        "workspace": r.workspace,
        "owner": r.owner,
        "owner_email": r.owner_email,
        "owner_status": r.owner_status,
        "owner_checked_at": r.owner_checked_at.isoformat() if r.owner_checked_at else None,
        "status": r.status,
        "state": "killed" if r.killed else "frozen" if r.frozen else r.status,
        "killed": r.killed,
        "killed_at": r.killed_at.isoformat() if r.killed_at else None,
        "killed_by": r.killed_by,
        "kill_reason": r.kill_reason,
        "frozen": r.frozen,
        "frozen_at": r.frozen_at.isoformat() if r.frozen_at else None,
        "attested_at": r.attested_at.isoformat() if r.attested_at else None,
        "attested_by": r.attested_by,
        "attestation_note": r.attestation_note,
        "attestation_due": due.isoformat(),
        "attestation_overdue": r.status == "active" and due < now(),
        "risk_score": score,
        "risk_level": level,
        "risk_reasons": reasons,
        "signals": s.out(),
        "imported": r.imported or {},
        # How much Posterra knows: full (its own records), logged (the platform
        # keeps call logs), config (the definition only) or import (an export)
        "telemetry": "full" if r.kind not in IMPORTED else (r.imported or {}).get("telemetry") or "import",
        "first_seen": r.first_seen.isoformat() if r.first_seen else None,
        "last_seen": r.last_seen.isoformat() if r.last_seen else None,
    }


async def listing(session: AsyncSession, owner: str | None = None) -> list[dict[str, Any]]:
    """The inventory, highest risk first. Stores each score for sorting and alerts."""
    await sync(session)
    cfg = await get_config(session)
    q = select(InventoryAgent)
    if owner is not None:
        q = q.where(InventoryAgent.owner == owner)
    rows = list((await session.scalars(q)).all())
    sig = await signals(session, rows)
    out = []
    for r in rows:
        v = view(r, sig[r.id], cfg["attest_days"])
        r.risk_score, r.risk_level = v["risk_score"], v["risk_level"]
        out.append(v)
    await session.commit()
    order = {"active": 0, "killed": 0, "frozen": 0, "retired": 1}
    out.sort(key=lambda v: (order.get(v["state"], 0), -v["risk_score"], v["name"].lower()))
    return out


async def one(session: AsyncSession, r: InventoryAgent) -> dict[str, Any]:
    """One inventory entry with its signals and risk."""
    cfg = await get_config(session)
    sig = await signals(session, [r])
    return view(r, sig[r.id], cfg["attest_days"])


# ---------------------------------------------------------------- import
def imported_row(platform: str, item: dict[str, Any], domain: str) -> dict[str, Any]:
    """Normalise one agent from a Foundry or Copilot Studio export (or our JSON shape)."""

    def first(*names: str) -> Any:
        """The first non-empty value among these column names."""
        for n in names:
            v = item.get(n)
            if v not in (None, ""):
                return v
        return None

    def as_list(v: Any) -> list[str]:
        """A list from a list or a comma- or semicolon-separated string."""
        if v is None:
            return []
        if isinstance(v, str):
            return [x.strip() for x in v.replace(";", ",").split(",") if x.strip()]
        return [str(x) for x in v if str(x).strip()]

    ext = str(first("external_id", "id", "botid", "schemaname", "assistant_id") or "").strip()
    name = str(first("name", "displayName", "display_name") or ext).strip()
    if not ext or not name:
        raise ValueError("Each agent needs an id and a name.")
    owner = str(first("owner", "owner_email", "ownerEmail", "createdBy", "created_by") or "").strip()
    model = first("model", "models")
    return {
        "id": f"{platform}:{ext}"[:300],
        "name": name[:300],
        "description": str(first("description", "instructions_summary") or "")[:2000],
        "workspace": str(first("workspace", "environment", "project") or "")[:200],
        "owner": owner[:200],
        "owner_email": owner_email(owner, domain),
        "imported": {
            "external_id": ext,
            "environment": str(first("environment", "project") or ""),
            "models": as_list(model),
            "providers": as_list(first("providers", "provider")),
            "writes_to": as_list(first("writes_to", "write_access", "actions_that_write")),
            "data_classes": as_list(first("data_classes", "knowledge", "data")),
            "spend_usd_30d": float(first("spend_usd_30d", "spend_usd") or 0),
            **({"error_rate": float(first("error_rate"))} if first("error_rate") is not None else {}),
            "url": str(first("url", "link") or ""),
            # Read from the platform itself (discovery): what its definition says
            **{
                k: item[k]
                for k in ("telemetry", "public", "access", "state", "actions", "platform_type", "updated_at", "source")
                if item.get(k) not in (None, "")
            },
        },
    }


async def upsert_imported(
    session: AsyncSession, platform: str, rows: list[dict[str, Any]], retire_missing: bool, source: str = ""
) -> dict[str, int]:
    """Add or update agents from an export or a platform read. With
    retire_missing, the platform's agents that weren't in rows are retired
    (only those from the same discovery source, when source is given)."""
    added = updated = retired = 0
    ids = set()
    for v in rows:
        ids.add(v["id"])
        r = await session.get(InventoryAgent, v["id"])
        if r is None:
            r = InventoryAgent(id=v["id"], kind=platform, owner=v["owner"], owner_email=v["owner_email"])
            session.add(r)
            added += 1
        else:
            updated += 1
            if not r.owner:
                r.owner, r.owner_email = v["owner"], v["owner_email"]
        imported = v["imported"]
        if lineage := (r.imported or {}).get("gateway_key_lineage"):
            imported = {**imported, "gateway_key_lineage": lineage}
        r.name, r.description, r.workspace, r.imported = v["name"], v["description"], v["workspace"], imported
        r.status, r.last_seen = "active", now()
    if retire_missing:
        for r in (await session.scalars(select(InventoryAgent).where(InventoryAgent.kind == platform))).all():
            # An import retires only imported agents; a source only its own.
            if (r.imported or {}).get("source", "") != source:
                continue
            if r.id not in ids and r.status != "retired":
                r.status = "retired"
                retired += 1
    return {"added": added, "updated": updated, "retired": retired}
