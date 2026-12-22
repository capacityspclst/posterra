"""Prompt records: the system of record that legal discovery searches.

The gateway (a LiteLLM callback) posts every model call here. Records are
append-only and hash-chained, so any later change or deletion shows up when
the chain is verified. Retention blanks the content of expired records that
no active legal hold covers, and keeps their hashes.

Search runs in PostgreSQL: full text (simple dictionary) for keywords and
pgvector (cosine) for topics, with the same filters. Without PostgreSQL or
pgvector (tests, small installs) keyword search falls back to LIKE and topic
search to cosine similarity in Python over the filtered records.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, delete, false, func, not_, or_, select, text, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from .db import Agent, LegalHold, PromptEmbedding, PromptRecord, now, sessions

log = logging.getLogger("posterra.records")

GENESIS = "0" * 64
_CHAIN_LOCK_ID = 7420011  # pg_advisory_xact_lock key for appending to the chain
_append_lock = asyncio.Lock()

# Fields covered by content_sha256, in this order. Changing this list breaks
# verification of existing records: add a new hash version instead.
HASHED_FIELDS = (
    "record_id",
    "received_at",
    "started_at",
    "ended_at",
    "request_id",
    "call_type",
    "status",
    "user",
    "key_alias",
    "key_hash",
    "posterra_key_id",
    "key_owner_type",
    "agent_id",
    "workspace",
    "session_id",
    "model_alias",
    "model",
    "provider",
    "prompt",
    "response",
    "prompt_tokens",
    "completion_tokens",
    "error",
)
HASH_VERSION = "posterra-prompt-record/v1"


# ---------------------------------------------------------------------------
# Hashing
# ---------------------------------------------------------------------------


def _ts(value: datetime | None) -> str:
    """A timestamp as ISO 8601 in UTC, or an empty string."""
    if value is None:
        return ""
    if value.tzinfo is None:  # SQLite returns naive datetimes; they were stored as UTC
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def canonical(rec: PromptRecord) -> dict[str, Any]:
    """The hashed fields of a record as plain values, timestamps in UTC, in the form
    the hash covers.
    """
    out: dict[str, Any] = {}
    for name in HASHED_FIELDS:
        v = getattr(rec, name)
        out[name] = _ts(v) if name.endswith("_at") else v
    return out


def content_hash(rec: PromptRecord) -> str:
    """SHA-256 of a record's canonical JSON with the hash version. Changing any hashed
    field changes it.
    """
    body = json.dumps(
        {"v": HASH_VERSION, **canonical(rec)}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return hashlib.sha256(body.encode()).hexdigest()


def chain_hash(prev: str, content: str) -> str:
    """The chain link: SHA-256 of the previous link followed by this record's content
    hash.
    """
    return hashlib.sha256(f"{prev}{content}".encode()).hexdigest()


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------


def _text_of(content: Any) -> str:
    """Flatten OpenAI-style message content (str or list of parts) to text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict):
                parts.append(str(p.get("text") or p.get("input_text") or p.get("content") or ""))
            else:
                parts.append(str(p))
        return "\n".join(x for x in parts if x)
    if isinstance(content, dict):
        return str(content.get("text") or content.get("content") or json.dumps(content, ensure_ascii=False))
    return str(content)


def flatten_prompt(messages: Any) -> str:
    """Chat messages as plain text, one 'role: text' line each, with tool calls as
    JSON, for the record and for search.
    """
    if isinstance(messages, str):
        return messages
    if not isinstance(messages, list):
        return _text_of(messages)
    lines = []
    for m in messages:
        if isinstance(m, dict):
            body = _text_of(m.get("content"))
            calls = m.get("tool_calls")
            if calls:
                body = (body + "\n" + json.dumps(calls, ensure_ascii=False)).strip()
            lines.append(f"{m.get('role', '')}: {body}".strip())
        else:
            lines.append(_text_of(m))
    return "\n".join(lines)


def _parse_time(value: Any) -> datetime | None:
    """A datetime from an ISO string or a Unix timestamp, or None when it can't be
    read.
    """
    if value in (None, ""):
        return None
    try:
        if isinstance(value, int | float):
            return datetime.fromtimestamp(float(value), UTC)
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=UTC)
    except (ValueError, OSError):
        return None


def _s(v: Any, n: int) -> str:
    """A value as text, cut to n characters."""
    return ("" if v is None else str(v))[:n]


def _int(v: Any) -> int:
    """A value as an int, 0 when it isn't one."""
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _float(v: Any) -> float:
    """A value as a finite float, 0.0 when it isn't one."""
    try:
        f = float(v or 0)
        return f if math.isfinite(f) else 0.0
    except (TypeError, ValueError):
        return 0.0


def build_record(event: dict[str, Any], agents_by_key: dict[str, Agent] | None = None) -> PromptRecord:
    """Turn one normalized gateway event (see the LiteLLM callback) into a record."""
    prompt = event.get("prompt")
    if prompt is not None and not isinstance(prompt, list):
        prompt = [{"role": "user", "content": _text_of(prompt)}]
    response = event.get("response")
    response_text = response if isinstance(response, str) else _text_of(response)
    if not isinstance(response, str) and response is not None and not response_text:
        response_text = json.dumps(response, ensure_ascii=False, default=str)
    key_hash = _s(event.get("key_hash"), 200)
    agent = (agents_by_key or {}).get(key_hash)
    agent_id = _s(event.get("agent_id") or (agent.flow_id if agent else ""), 64)
    rec = PromptRecord(
        record_id=uuid.uuid4().hex,
        received_at=now(),
        started_at=_parse_time(event.get("started_at")),
        ended_at=_parse_time(event.get("ended_at")),
        request_id=_s(event.get("request_id"), 200),
        call_type=_s(event.get("call_type"), 60),
        status="failed" if event.get("status") == "failed" else "ok",
        # Only who actually made the call. An agent key's owner built the agent,
        # they didn't necessarily send this prompt, so it goes in meta instead.
        user=_s(event.get("user"), 200),
        key_alias=_s(event.get("key_alias") or (agent.key_alias if agent else ""), 200),
        key_hash=key_hash,
        posterra_key_id=_s(event.get("posterra_key_id"), 100),
        key_owner_type=_s(event.get("key_owner_type") or ("agent" if agent else ""), 20),
        agent_id=agent_id,
        agent_name=_s(event.get("agent_name") or (agent.name if agent else ""), 300),
        workspace=_s(event.get("workspace") or (agent.workspace if agent else ""), 200),
        session_id=_s(event.get("session_id"), 200),
        model_alias=_s(event.get("model_alias"), 200),
        model=_s(event.get("model"), 300),
        provider=_s(event.get("provider"), 100),
        prompt=prompt,
        response=response_text or "",
        prompt_tokens=_int(event.get("prompt_tokens")),
        completion_tokens=_int(event.get("completion_tokens")),
        cost=_float(event.get("cost")),
        error=_s(event.get("error"), 4000),
        meta={
            **({"agent_owner": agent.owner} if agent else {}),
            **{k: v for k, v in (event.get("meta") or {}).items() if k.lower() not in ("api_key", "authorization")},
        },
    )
    rec.search_text = (flatten_prompt(prompt) + "\n\nassistant: " + (rec.response or "")).strip()
    return rec


async def append(session: AsyncSession, events: Sequence[dict[str, Any]]) -> list[PromptRecord]:
    """Append records to the chain in one transaction."""
    if not events:
        return []
    hashes = {str(e.get("key_hash") or "") for e in events} - {""}
    agents: dict[str, Agent] = {}
    if hashes:
        for a in (await session.scalars(select(Agent).where(Agent.key_token.in_(hashes)))).all():
            agents[a.key_token] = a
    records = [build_record(e, agents) for e in events]
    async with _append_lock:
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CHAIN_LOCK_ID})
        prev = await session.scalar(select(PromptRecord.chain_sha256).order_by(PromptRecord.id.desc()).limit(1))
        prev = prev or GENESIS
        for rec in records:
            rec.content_sha256 = content_hash(rec)
            rec.prev_chain_sha256 = prev
            rec.chain_sha256 = chain_hash(prev, rec.content_sha256)
            prev = rec.chain_sha256
            session.add(rec)
            await session.flush()  # assign ids in chain order
        await session.commit()
    return records


# ---------------------------------------------------------------------------
# Filters (shared by search, holds and retention)
# ---------------------------------------------------------------------------


@dataclass
class Criteria:
    """Filters on the prompt record, shared by search, holds and exports. Empty
    criteria match everything, so holds refuse them.
    """

    users: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)  # alias, LiteLLM hash or Posterra key id
    agents: list[str] = field(default_factory=list)  # flow id or agent name
    workspaces: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    date_from: datetime | None = None
    date_to: datetime | None = None
    text: str = ""
    status: str = ""

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Criteria:
        """Criteria from request or stored JSON; a single string counts as a one-item
        list.
        """

        def lst(v: Any) -> list[str]:
            """A cleaned list of non-empty strings from a string, a list or nothing."""
            if not v:
                return []
            if isinstance(v, str):
                v = [v]
            return [str(x).strip() for x in v if str(x).strip()]

        return cls(
            users=lst(d.get("users")),
            keys=lst(d.get("keys")),
            agents=lst(d.get("agents")),
            workspaces=lst(d.get("workspaces")),
            models=lst(d.get("models")),
            date_from=_parse_time(d.get("date_from")),
            date_to=_parse_time(d.get("date_to")),
            text=str(d.get("text") or "").strip(),
            status=str(d.get("status") or ""),
        )

    def to_dict(self) -> dict[str, Any]:
        """Only the filters that are set, as stored with a hold or an export."""
        out: dict[str, Any] = {}
        for k in ("users", "keys", "agents", "workspaces", "models"):
            if getattr(self, k):
                out[k] = getattr(self, k)
        if self.date_from:
            out["date_from"] = _ts(self.date_from)
        if self.date_to:
            out["date_to"] = _ts(self.date_to)
        if self.text:
            out["text"] = self.text
        if self.status:
            out["status"] = self.status
        return out

    def is_empty(self) -> bool:
        """True when no filter is set."""
        return not self.to_dict()


def terms(q: str) -> list[str]:
    """Words and "quoted phrases" of a keyword query, without operators."""
    out = []
    for phrase, word in re.findall(r'"([^"]+)"|(\S+)', q):
        t = (phrase or word).strip()
        if t and t.upper() not in ("OR", "AND") and not t.startswith("-"):
            out.append(t)
    return out


def _keyword(q: str, dialect: str) -> ColumnElement[bool]:
    """A full-text condition: PostgreSQL text search, or the same query meaning by
    substring on SQLite (OR groups, all words of a group, -word excluded).
    """
    if dialect == "postgresql":
        return func.to_tsvector("simple", PromptRecord.search_text).op("@@")(func.websearch_to_tsquery("simple", q))
    # Same meaning as websearch_to_tsquery, by substring: groups separated by
    # OR, all words of a group required, -word excluded.
    body = func.lower(PromptRecord.search_text)
    groups = []
    for part in re.split(r"\s+OR\s+", q):
        must = [body.contains(w.lower(), autoescape=True) for w in terms(part)]
        must += [not_(body.contains(w.lower(), autoescape=True)) for w in re.findall(r'(?:^|\s)-(\w[^\s"]*)', part)]
        if must:
            groups.append(and_(*must))
    return or_(*groups) if groups else true()


def conditions(c: Criteria, dialect: str) -> list[ColumnElement[bool]]:
    """The SQL conditions for criteria; users, models and workspaces compare
    case-insensitively.
    """
    R = PromptRecord
    out: list[ColumnElement[bool]] = []
    if c.users:
        out.append(func.lower(R.user).in_([u.lower() for u in c.users]))
    if c.keys:
        out.append(or_(R.key_alias.in_(c.keys), R.key_hash.in_(c.keys), R.posterra_key_id.in_(c.keys)))
    if c.agents:
        out.append(or_(R.agent_id.in_(c.agents), R.agent_name.in_(c.agents)))
    if c.workspaces:
        out.append(R.workspace.in_(c.workspaces))
    if c.models:
        out.append(or_(R.model_alias.in_(c.models), R.model.in_(c.models)))
    if c.date_from:
        out.append(R.received_at >= c.date_from)
    if c.date_to:
        out.append(R.received_at <= c.date_to)
    if c.status in ("ok", "failed"):
        out.append(R.status == c.status)
    if c.text:
        out.append(_keyword(c.text, dialect))
    return out


def hold_condition(hold: LegalHold, dialect: str) -> ColumnElement[bool]:
    """Records a hold covers: its criteria (if any) or its listed records."""
    parts: list[ColumnElement[bool]] = []
    crit = Criteria.from_dict(hold.criteria or {})
    if not crit.is_empty():
        parts.append(and_(*conditions(crit, dialect)))
    if hold.record_ids:
        parts.append(PromptRecord.record_id.in_([str(x) for x in hold.record_ids]))
    return or_(*parts) if parts else false()


async def active_holds(session: AsyncSession) -> list[LegalHold]:
    """Every legal hold that hasn't been released."""
    return list((await session.scalars(select(LegalHold).where(LegalHold.status == "active"))).all())


def dialect_of(session: AsyncSession) -> str:
    """The session's database dialect name (postgresql or sqlite)."""
    return session.bind.dialect.name if session.bind is not None else "sqlite"


# ---------------------------------------------------------------------------
# PostgreSQL extras: full-text index, pgvector column and index
# ---------------------------------------------------------------------------

_pgvector: bool | None = None
# pgvector 0.8+ keeps scanning the HNSW index until enough rows pass the
# filters; older versions can return fewer matches than exist.
_iterative_scan = False


async def prepare_store(dims: int) -> None:
    """Add what only PostgreSQL has. Safe to run on every start."""
    global _pgvector, _iterative_scan
    async with sessions()() as s:
        if dialect_of(s) != "postgresql":
            _pgvector = False
            return
        await s.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_prompt_records_fts ON prompt_records "
                "USING gin (to_tsvector('simple', search_text))"
            )
        )
        await s.commit()
        try:
            await s.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await s.commit()
        except Exception:  # noqa: BLE001 - not allowed for this user; bootstrap creates it
            await s.rollback()
        version = await s.scalar(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'"))
        if not version:
            log.warning("pgvector is not installed in the Platform API database; topic search uses the slow path")
            _pgvector = False
            return
        await s.execute(text(f"ALTER TABLE prompt_embeddings ADD COLUMN IF NOT EXISTS vec vector({int(dims)})"))
        await s.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_prompt_embeddings_vec ON prompt_embeddings "
                "USING hnsw (vec vector_cosine_ops)"
            )
        )
        await s.commit()
        _pgvector = True
        try:
            _iterative_scan = tuple(int(x) for x in str(version).split(".")[:2]) >= (0, 8)
        except ValueError:
            _iterative_scan = False


def pgvector_ready() -> bool:
    """True when the pgvector extension is available for topic search in the database."""
    return bool(_pgvector)


def _vec_literal(v: Sequence[float]) -> str:
    """A vector in pgvector's text form."""
    return "[" + ",".join(f"{float(x):.7g}" for x in v) + "]"


async def store_embedding(session: AsyncSession, record_id: str, model: str, vector: Sequence[float]) -> None:
    """Store a record's embedding for topic search: in the pgvector table when it is
    available, otherwise as JSON.
    """
    if pgvector_ready():
        await session.execute(
            text(
                "INSERT INTO prompt_embeddings (record_id, model, dims, created_at, vec) "
                "VALUES (:r, :m, :d, now(), CAST(CAST(:v AS text) AS vector)) "
                "ON CONFLICT (record_id) DO UPDATE SET vec = EXCLUDED.vec, model = EXCLUDED.model"
            ),
            {"r": record_id, "m": model, "d": len(vector), "v": _vec_literal(vector)},
        )
    else:
        await session.merge(PromptEmbedding(record_id=record_id, model=model, dims=len(vector), vector=list(vector)))


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity of two vectors, 0.0 when either is all zeros."""
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

SLOW_TOPIC_LIMIT = 5000


def snippet(body: str, query: str, width: int = 160) -> str:
    """About width characters either side of the first search term in the text, with
    ellipses, or the start of the text when no term is found.
    """
    if not body:
        return ""
    low = body.lower()
    pos = -1
    for t in terms(query):
        pos = low.find(t.lower())
        if pos >= 0:
            break
    if pos < 0:
        return body[: width * 2].strip() + ("…" if len(body) > width * 2 else "")
    start = max(0, pos - width)
    end = min(len(body), pos + width)
    return ("…" if start else "") + body[start:end].strip() + ("…" if end < len(body) else "")


async def search(
    session: AsyncSession,
    crit: Criteria,
    topic_vector: Sequence[float] | None = None,
    min_score: float = 0.0,
    limit: int = 50,
    offset: int = 0,
    include_purged: bool = False,
) -> tuple[list[tuple[PromptRecord, float | None]], int]:
    """Matching records (newest first, or most similar first for a topic) and
    the total that match the filters."""
    dialect = dialect_of(session)
    conds = conditions(crit, dialect)
    if not include_purged:
        conds.append(PromptRecord.purged_at.is_(None))
    where = and_(*conds) if conds else true()

    if topic_vector is None:
        total = await session.scalar(select(func.count()).select_from(PromptRecord).where(where)) or 0
        rows = (
            await session.scalars(
                select(PromptRecord).where(where).order_by(PromptRecord.id.desc()).limit(limit).offset(offset)
            )
        ).all()
        return [(r, None) for r in rows], int(total)

    if pgvector_ready():
        if _iterative_scan:
            await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
        q = (
            select(PromptRecord, text("1 - (prompt_embeddings.vec <=> CAST(CAST(:qv AS text) AS vector)) AS score"))
            .join(PromptEmbedding, PromptEmbedding.record_id == PromptRecord.record_id)
            .where(where)
            .where(text("prompt_embeddings.vec IS NOT NULL"))
            .where(text("1 - (prompt_embeddings.vec <=> CAST(CAST(:qv AS text) AS vector)) >= :ms"))
            .order_by(text("prompt_embeddings.vec <=> CAST(CAST(:qv AS text) AS vector)"))
        )
        params = {"qv": _vec_literal(topic_vector), "ms": float(min_score)}
        total_q = select(func.count()).select_from(q.limit(1000).subquery())
        total = await session.scalar(total_q, params) or 0
        rows = (await session.execute(q.limit(limit).offset(offset), params)).all()
        return [(r[0], float(r[1])) for r in rows], int(total)

    # Slow path: compare in Python over the newest filtered records.
    pairs = (
        await session.execute(
            select(PromptRecord, PromptEmbedding.vector)
            .join(PromptEmbedding, PromptEmbedding.record_id == PromptRecord.record_id)
            .where(where)
            .order_by(PromptRecord.id.desc())
            .limit(SLOW_TOPIC_LIMIT)
        )
    ).all()
    scored = [(r, cosine(topic_vector, v)) for r, v in pairs if v]
    scored = [x for x in scored if x[1] >= min_score]
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[offset : offset + limit], len(scored)


# ---------------------------------------------------------------------------
# Integrity
# ---------------------------------------------------------------------------


def verify_record(rec: PromptRecord) -> dict[str, bool]:
    """Check one record on its own: its link, and its content unless purged."""
    link = chain_hash(rec.prev_chain_sha256, rec.content_sha256) == rec.chain_sha256
    content = True if rec.purged_at else content_hash(rec) == rec.content_sha256
    return {"link_ok": link, "content_ok": content}


async def verify_chain(session: AsyncSession, batch: int = 2000) -> dict[str, Any]:
    """Walk the whole chain in id order."""
    prev = GENESIS
    checked = purged = 0
    last_id = 0
    problems: list[dict[str, Any]] = []
    while True:
        rows = (
            await session.scalars(
                select(PromptRecord).where(PromptRecord.id > last_id).order_by(PromptRecord.id).limit(batch)
            )
        ).all()
        if not rows:
            break
        for r in rows:
            checked += 1
            purged += 1 if r.purged_at else 0
            v = verify_record(r)
            if r.prev_chain_sha256 != prev:
                problems.append({"id": r.id, "record_id": r.record_id, "problem": "missing or reordered record before"})
            if not v["link_ok"]:
                problems.append({"id": r.id, "record_id": r.record_id, "problem": "chain hash does not match"})
            if not v["content_ok"]:
                problems.append(
                    {"id": r.id, "record_id": r.record_id, "problem": "content changed after it was recorded"}
                )
            prev = r.chain_sha256
            last_id = r.id
            if len(problems) >= 100:
                break
        if len(problems) >= 100:
            break
    return {
        "ok": not problems,
        "checked": checked,
        "purged": purged,
        "head": prev,
        "problems": problems,
        "verified_at": _ts(now()),
    }


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------


async def retention_preview(session: AsyncSession, days: int) -> dict[str, int]:
    """What a purge would do now: records past retention, how many of them are held,
    and how many would be purged.
    """
    if days <= 0:
        return {"expired": 0, "held": 0, "to_purge": 0}
    dialect = dialect_of(session)
    cutoff = now() - timedelta(days=days)
    base = and_(PromptRecord.received_at < cutoff, PromptRecord.purged_at.is_(None))
    holds = await active_holds(session)
    held_cond = or_(*(hold_condition(h, dialect) for h in holds)) if holds else false()
    expired = await session.scalar(select(func.count()).select_from(PromptRecord).where(base)) or 0
    held = await session.scalar(select(func.count()).select_from(PromptRecord).where(base, held_cond)) or 0
    return {"expired": int(expired), "held": int(held), "to_purge": int(expired) - int(held)}


async def purge_expired(session: AsyncSession, days: int, batch: int = 500) -> dict[str, Any]:
    """Blank the content of expired records no active hold covers."""
    if days <= 0:
        return {"purged": 0, "held": 0, "cutoff": None}
    dialect = dialect_of(session)
    cutoff = now() - timedelta(days=days)
    holds = await active_holds(session)
    held_cond = or_(*(hold_condition(h, dialect) for h in holds)) if holds else false()
    base = and_(PromptRecord.received_at < cutoff, PromptRecord.purged_at.is_(None))
    held = await session.scalar(select(func.count()).select_from(PromptRecord).where(base, held_cond)) or 0
    purged = 0
    first = last = None
    while True:
        ids = (await session.scalars(select(PromptRecord.record_id).where(base, not_(held_cond)).limit(batch))).all()
        if not ids:
            break
        span = (
            await session.execute(
                select(func.min(PromptRecord.id), func.max(PromptRecord.id)).where(PromptRecord.record_id.in_(ids))
            )
        ).one()
        first = span[0] if first is None else min(first, span[0])
        last = span[1] if last is None else max(last, span[1])
        await session.execute(
            update(PromptRecord)
            .where(PromptRecord.record_id.in_(ids))
            .values(prompt=None, response="", search_text="", error="", meta={}, purged_at=now())
        )
        await session.execute(delete(PromptEmbedding).where(PromptEmbedding.record_id.in_(ids)))
        await session.commit()
        purged += len(ids)
    return {"purged": purged, "held": int(held), "cutoff": _ts(cutoff), "first_id": first, "last_id": last}


# ---------------------------------------------------------------------------
# PII masking for exports (optional; the records themselves are never changed)
# ---------------------------------------------------------------------------

_PII = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[card-or-account]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[ssn]"),
    (re.compile(r"(?<!\w)\+?\d[\d ().-]{7,}\d\b"), "[phone]"),
]


def mask_pii(value: Any) -> Any:
    """A copy with email addresses, card or account numbers, US social security numbers
    and phone numbers replaced by placeholders, through nested lists and dicts.
    """
    if isinstance(value, str):
        for pat, repl in _PII:
            value = pat.sub(repl, value)
        return value
    if isinstance(value, list):
        return [mask_pii(v) for v in value]
    if isinstance(value, dict):
        return {k: mask_pii(v) for k, v in value.items()}
    return value


def record_dict(r: PromptRecord, full: bool = True) -> dict[str, Any]:
    """A record for the API with its hashes; with full, the prompt, response, error and
    metadata too.
    """
    out: dict[str, Any] = {
        "record_id": r.record_id,
        "seq": r.id,
        "received_at": _ts(r.received_at),
        "started_at": _ts(r.started_at),
        "ended_at": _ts(r.ended_at),
        "request_id": r.request_id,
        "call_type": r.call_type,
        "status": r.status,
        "user": r.user,
        "key_alias": r.key_alias,
        "key_hash": r.key_hash,
        "posterra_key_id": r.posterra_key_id,
        "key_owner_type": r.key_owner_type,
        "agent_id": r.agent_id,
        "agent_name": r.agent_name,
        "workspace": r.workspace,
        "session_id": r.session_id,
        "model_alias": r.model_alias,
        "model": r.model,
        "provider": r.provider,
        "prompt_tokens": r.prompt_tokens,
        "completion_tokens": r.completion_tokens,
        "cost": r.cost,
        "purged_at": _ts(r.purged_at) or None,
        "content_sha256": r.content_sha256,
        "prev_chain_sha256": r.prev_chain_sha256,
        "chain_sha256": r.chain_sha256,
    }
    if full:
        out.update(prompt=r.prompt, response=r.response, error=r.error, meta=r.meta)
    return out
