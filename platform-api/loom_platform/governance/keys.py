"""Key governance: the hygiene of every gateway key, leaked keys, and one
identity per agent.

Keys are long-lived and changed in place: an admin extends a key's expiry,
or changes its models, budget and limits, on the same key, so people rarely
need a new one. Only a leaked key has to be replaced (rotation keeps its name,
models, budget and limits; only the secret changes).

**Hygiene.** Each active key (people, workspaces, services and Studio agents)
is checked against the key policy (settings key governance.keys):

- frozen: past its expiry date. The gateway refuses it, but nothing is
  deleted: an admin extends it (the same key works again), changes it, or
  revokes it;
- expiring: expires within the warning period;
- no_expiry: no expiry date, when the policy requires one;
- rotation_due: older than the maximum key age, when the policy sets one (off by default);
- unused: no calls for the idle period (a key nobody uses is only a risk);
- shared_by_agents: used by more than one agent (each agent should have its own);
- person_key_in_agent: a person's key used by an agent (the agent acts as that person);
- shared_by_people: one person's key used under several people's names;
- leaked: found in a prompt or an answer, or reported by a secret scanner.

**Leaked keys.** Posterra scans new prompt records for gateway keys
(`sk-...`) and checks each candidate's SHA-256 against the keys it issued,
the same hash LiteLLM stores. A secret scanner can also report a key. A
leaked key is blocked at once when the policy says so, and an AIKeyLeaked
alert goes to the Observability destinations.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import Agent, ApiKey, KeyLeak, PromptRecord, Setting

POLICY_KEY = "governance.keys"
CURSOR_KEY = "governance.leak_scan_cursor"
DEFAULTS: dict[str, Any] = {
    # Replace keys at least this often (days); 0 = never (the default: keys are kept and extended)
    "max_age_days": 0,
    # Warn this many days before a key expires
    "warn_days": 14,
    # A key with no calls for this many days is unused; 0 = don't flag
    "idle_days": 60,
    # New person, workspace and service keys must have an expiry date, at most this many days
    "require_expiry": False,
    "max_expiry_days": 365,
    # Block a leaked key as soon as it is found
    "auto_block_leaked": True,
    # Look for keys in prompts and answers
    "scan_prompts": True,
}
KEY_PATTERN = re.compile(r"\bsk-[A-Za-z0-9_\-]{16,128}\b")
SCAN_BATCH = 5000
FINDINGS = {
    "leaked": "Leaked",
    "frozen": "Frozen: expired",
    "expiring": "Expires soon",
    "rotation_due": "Rotation overdue",
    "no_expiry": "No expiry date",
    "shared_by_agents": "Shared by agents",
    "person_key_in_agent": "A person's key in an agent",
    "shared_by_people": "Shared by people",
    "unused": "Unused",
}
SEVERITY = {
    "leaked": "critical",
    "frozen": "high",
    "shared_by_agents": "high",
    "person_key_in_agent": "high",
    "rotation_due": "medium",
    "expiring": "medium",
    "shared_by_people": "medium",
    "no_expiry": "low",
    "unused": "low",
}


def token_hash(key: str) -> str:
    """LiteLLM's hashed key id: the SHA-256 of the key, in hex."""
    return hashlib.sha256(key.encode()).hexdigest()


def _aware(d: datetime | None) -> datetime | None:
    """The datetime in UTC when it has no time zone, as SQLite returns them."""
    return d.replace(tzinfo=UTC) if d is not None and d.tzinfo is None else d


async def policy(session: AsyncSession) -> dict[str, Any]:
    """The key policy: the saved values over the defaults."""
    row = await session.get(Setting, POLICY_KEY)
    try:
        saved = json.loads(row.value) if row and row.value else {}
    except ValueError:
        saved = {}
    return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}


async def save_policy(session: AsyncSession, values: dict[str, Any]) -> dict[str, Any]:
    """Save the known policy fields over the current ones and return the result. The
    caller commits.
    """
    p = {**await policy(session), **{k: v for k, v in values.items() if k in DEFAULTS}}
    row = await session.get(Setting, POLICY_KEY) or Setting(key=POLICY_KEY)
    row.value = json.dumps(p)
    session.add(row)
    return p


# ------------------------------------------------------------------ the keys
async def _keys(session: AsyncSession) -> list[dict[str, Any]]:
    """Every live key, people's and agents', in one shape."""
    out = []
    for k in (
        await session.scalars(
            select(ApiKey).where(ApiKey.status.in_(("active", "blocked")), ApiKey.owner_type != "agent")
        )
    ).all():
        out.append(
            {
                "id": k.lineage_id or k.id,
                "record_id": k.id,
                "kind": k.owner_type,
                "name": k.name,
                "owner": k.owner,
                "workspace": k.workspace,
                "key_token": k.key_token,
                "key_hint": k.key_hint,
                "blocked": k.status == "blocked",
                "created_at": _aware(k.created_at),
                "rotated_at": _aware(k.created_at) if k.rotated_from else None,
                "expires_at": _aware(k.expires_at),
            }
        )
    for a in (await session.scalars(select(Agent).where(Agent.status == "published", Agent.key_token != ""))).all():
        out.append(
            {
                "id": f"agent:{a.flow_id}",
                "record_id": f"agent:{a.flow_id}",
                "kind": "agent",
                "name": a.name,
                "owner": a.owner,
                "workspace": a.workspace,
                "key_token": a.key_token,
                "key_hint": "",
                "blocked": False,
                "created_at": _aware(a.published_at),
                "rotated_at": _aware(a.last_rotated_at),
                "expires_at": None,
            }
        )
    return out


async def _use(session: AsyncSession, since: datetime) -> dict[str, dict[str, Any]]:
    """Per key hash: last call ever, and the agents and people seen in the window."""
    last = dict(
        (
            await session.execute(
                select(PromptRecord.key_hash, func.max(PromptRecord.received_at))
                .where(PromptRecord.key_hash != "")
                .group_by(PromptRecord.key_hash)
            )
        ).all()
    )
    agents: dict[str, set[str]] = defaultdict(set)
    people: dict[str, set[str]] = defaultdict(set)
    calls: dict[str, int] = defaultdict(int)
    for h, agent, user, n in (
        await session.execute(
            select(PromptRecord.key_hash, PromptRecord.agent_name, PromptRecord.user, func.count())
            .where(PromptRecord.key_hash != "", PromptRecord.received_at >= since)
            .group_by(PromptRecord.key_hash, PromptRecord.agent_name, PromptRecord.user)
        )
    ).all():
        if agent:
            agents[h].add(agent)
        if user:
            people[h].add(user)
        calls[h] += int(n)
    return {
        h: {
            "last_used": _aware(last.get(h)),
            "agents": sorted(agents.get(h, ())),
            "people": sorted(people.get(h, ())),
            "calls": calls.get(h, 0),
        }
        for h in set(last) | set(calls)
    }


def _days(d: timedelta) -> int:
    """Whole days, never below 0."""
    return max(0, d.days)


async def hygiene(session: AsyncSession, now: datetime | None = None) -> dict[str, Any]:
    """Every gateway key with its findings against the key policy (leaked, expired,
    expiring, rotation overdue, no expiry, shared, unused), worst first, with totals
    by finding.
    """
    now = now or datetime.now(UTC)
    p = await policy(session)
    keys = await _keys(session)
    use = await _use(session, now - timedelta(days=30))
    open_leaks: dict[str, list[KeyLeak]] = defaultdict(list)
    for leak in (await session.scalars(select(KeyLeak).where(KeyLeak.resolved_at.is_(None)))).all():
        open_leaks[leak.key_id].append(leak)
    out = []
    for k in keys:
        u = use.get(k["key_token"], {"last_used": None, "agents": [], "people": [], "calls": 0})
        findings: list[dict[str, str]] = []

        def add(code: str, detail: str, findings: list[dict[str, str]] = findings) -> None:
            """Add a finding to this key."""
            findings.append({"code": code, "label": FINDINGS[code], "severity": SEVERITY[code], "detail": detail})

        if open_leaks.get(k["id"]):
            leak = open_leaks[k["id"]][0]
            where = "a prompt or answer" if leak.found_in == "prompt" else (leak.where or "a secret scanner report")
            add(
                "leaked",
                f"Found in {where} on {_aware(leak.found_at).date().isoformat()}. "  # type: ignore[union-attr]
                + (
                    "Blocked. A leaked key can't be made safe again: rotate it. The owner gets a new secret; "
                    "the key's name, models, budget and limits stay the same."
                    if leak.action == "blocked"
                    else "Rotate it now: the owner gets a new secret with the same settings."
                ),
            )
        exp = k["expires_at"]
        if exp and exp < now:
            add(
                "frozen",
                f"Frozen since it expired {_days(now - exp)} days ago: calls are refused. Restart it by extending "
                "the expiry (the owner keeps the same key), change it, or revoke it.",
            )
        elif exp and exp - now <= timedelta(days=p["warn_days"]):
            add(
                "expiring",
                f"Expires in {_days(exp - now)} days, on {exp.date().isoformat()}. Extend it: the owner keeps "
                "using the same key.",
            )
        if k["kind"] != "agent" and not exp and p["require_expiry"]:
            add("no_expiry", "Never expires, but the policy requires an expiry date. Set one on the same key.")
        since = k["rotated_at"] or k["created_at"]
        age = _days(now - since) if since else 0
        if p["max_age_days"] and since and age > p["max_age_days"]:
            add(
                "rotation_due",
                f"{'Last rotated' if k['rotated_at'] else 'Issued'} {age} days ago; the policy replaces keys every "
                f"{p['max_age_days']} days.",
            )
        if len(u["agents"]) > 1:
            add(
                "shared_by_agents",
                f"Used by {len(u['agents'])} agents in 30 days ({', '.join(u['agents'][:4])}). Give each agent its own "
                "key, so each can be traced, limited and stopped on its own.",
            )
        elif k["kind"] == "user" and u["agents"]:
            add(
                "person_key_in_agent",
                f"{k['owner']}'s personal key is used by the agent {u['agents'][0]}. The agent acts as that person, "
                "and stops when they leave. Publish it with its own key.",
            )
        if k["kind"] == "user" and len(u["people"]) > 1:
            add(
                "shared_by_people",
                f"Used under {len(u['people'])} people's names in 30 days: {', '.join(u['people'][:4])}.",
            )
        if p["idle_days"] and not k["blocked"]:
            last = u["last_used"]
            old_enough = k["created_at"] and now - k["created_at"] > timedelta(days=p["idle_days"])
            if old_enough and (last is None or now - last > timedelta(days=p["idle_days"])):
                add(
                    "unused",
                    "Never used."
                    if last is None
                    else f"Last used {_days(now - last)} days ago. Revoke it if nobody needs it.",
                )
        rank = min((list(SEVERITY).index(f["code"]) for f in findings), default=99)
        out.append(
            {
                "id": k["id"],
                "record_id": k["record_id"],
                "kind": k["kind"],
                "name": k["name"],
                "owner": k["owner"],
                "workspace": k["workspace"],
                "key_hint": k["key_hint"],
                "blocked": k["blocked"],
                "created_at": k["created_at"].isoformat() if k["created_at"] else None,
                "rotated_at": k["rotated_at"].isoformat() if k["rotated_at"] else None,
                "expires_at": exp.isoformat() if exp else None,
                "age_days": age,
                "last_used": u["last_used"].isoformat() if u["last_used"] else None,
                "calls_30d": u["calls"],
                "agents_30d": u["agents"],
                "findings": findings,
                "_rank": rank,
            }
        )
    out.sort(key=lambda x: (x["_rank"], x["name"]))
    for x in out:
        x.pop("_rank")
    counts = {c: sum(any(f["code"] == c for f in x["findings"]) for x in out) for c in FINDINGS}
    clean = sum(not x["findings"] for x in out)
    return {
        "policy": p,
        "keys": out,
        "totals": {
            "keys": len(out),
            "clean": clean,
            "needs_attention": len(out) - clean,
            "by_finding": counts,
            "agents_with_own_key": sum(x["kind"] == "agent" for x in out),
        },
        "findings": FINDINGS,
    }


# ------------------------------------------------------------------ leaked keys
async def match_keys(session: AsyncSession, hashes: set[str]) -> dict[str, dict[str, Any]]:
    """Issued keys whose hash is in `hashes`."""
    if not hashes:
        return {}
    return {k["key_token"]: k for k in await _keys(session) if k["key_token"] in hashes}


def candidates(text: str) -> set[str]:
    """The hashes of anything in the text that looks like a gateway key, to compare
    with the stored hashes without keeping the key.
    """
    return {token_hash(m) for m in KEY_PATTERN.findall(text or "")}


async def scan_prompts(session: AsyncSession) -> list[tuple[dict[str, Any], str]]:
    """Keys found in prompt records since the last scan: (key, record id)."""
    row = await session.get(Setting, CURSOR_KEY) or Setting(key=CURSOR_KEY, number=0)
    cursor = int(row.number or 0)
    rows = (
        await session.execute(
            select(PromptRecord.id, PromptRecord.record_id, PromptRecord.search_text, PromptRecord.key_hash)
            .where(PromptRecord.id > cursor, PromptRecord.purged_at.is_(None))
            .order_by(PromptRecord.id)
            .limit(SCAN_BATCH)
        )
    ).all()
    if not rows:
        return []
    found: dict[str, str] = {}
    for _, rid, text, _hash in rows:
        for h in candidates(text):
            found.setdefault(h, rid)
    row.number = float(rows[-1][0])
    session.add(row)
    matched = await match_keys(session, set(found))
    return [(k, found[h]) for h, k in matched.items()]


async def record_leak(
    session: AsyncSession, key: dict[str, Any], found_in: str, where: str, reported_by: str, block: bool
) -> tuple[KeyLeak, bool]:
    """Record a leak once per key while it is open. Returns (leak, new)."""
    existing = await session.scalar(
        select(KeyLeak).where(KeyLeak.key_id == key["id"], KeyLeak.resolved_at.is_(None)).limit(1)
    )
    if existing is not None:
        return existing, False
    action = "alerted"
    if block:
        from ..deps import adapters

        try:
            await adapters().gateway.update_key({"key": key["key_token"], "blocked": True})
            action = "blocked"
            if key["kind"] != "agent":
                k = await session.get(ApiKey, key["record_id"])
                if k is not None:
                    k.status = "blocked"
        except Exception:  # noqa: BLE001 - alert anyway
            action = "alerted"
    leak = KeyLeak(
        key_id=key["id"],
        key_token=key["key_token"],
        key_name=f"{key['name']} ({key['kind']}: {key['owner']})",
        found_in=found_in,
        where=where[:500],
        reported_by=reported_by,
        action=action,
    )
    session.add(leak)
    return leak, True


async def resolve_rotated(session: AsyncSession) -> int:
    """Close leaks of keys that have since been rotated or revoked."""
    live = {k["key_token"] for k in await _keys(session)}
    n = 0
    for leak in (await session.scalars(select(KeyLeak).where(KeyLeak.resolved_at.is_(None)))).all():
        if leak.key_token not in live:
            leak.resolved_at, leak.resolved_by = datetime.now(UTC), "rotated or revoked"
            n += 1
    return n


def leak_out(x: KeyLeak) -> dict[str, Any]:
    """A leak as the console shows it."""
    return {
        "id": x.id,
        "key_id": x.key_id,
        "key_name": x.key_name,
        "found_in": x.found_in,
        "where": x.where,
        "reported_by": x.reported_by,
        "action": x.action,
        "found_at": _aware(x.found_at).isoformat(),  # type: ignore[union-attr]
        "resolved_at": _aware(x.resolved_at).isoformat() if x.resolved_at else None,  # type: ignore[union-attr]
        "resolved_by": x.resolved_by,
    }
