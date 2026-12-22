"""AI usage: everything people and apps spend on AI, through Posterra or not.

Admins add *sources* of usage outside the Posterra gateway:

- **openai / anthropic**: Posterra pulls the organisation's usage and cost reports
  with an admin key (hourly, and on demand), which shows API keys bought
  outside Posterra;
- **otlp**: another gateway or app sends OpenTelemetry GenAI spans to
  /ingest/usage/<source>/v1/traces with the source's ingest token;
- **csv**: usage exports from any other gateway or billing console;
- **concur / ramp / brex / expenses_csv**: card transactions and expense lines
  charged to AI vendors (ChatGPT, Claude, Cursor and the rest), read from the
  expense or card system or imported from any statement (posterra_platform/expenses).

The overview compares them with Posterra's own record of gateway calls and shows
the share of AI use and spend that goes through Posterra.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets as pysecrets
import zlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..aiops import reliability
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..crypto import decrypt, encrypt
from ..db import ExpenseCharge, UsageRow, UsageSource, get_session, now, sessions
from ..expenses import csv_import as expense_csv
from ..expenses import pull as expense_pull
from ..expenses import store as expense_store
from ..usage import csv_import, otlp, pull, store

log = logging.getLogger("posterra.usage")
router = APIRouter(tags=["usage"])

KINDS = {
    "openai": "OpenAI organisation",
    "anthropic": "Anthropic organisation",
    "otlp": "OpenTelemetry (another gateway or app)",
    "csv": "Usage export (CSV)",
    "concur": "SAP Concur",
    "ramp": "Ramp",
    "brex": "Brex",
    "expenses_csv": "Card or expense export (CSV)",
}
PULL_KINDS = ("openai", "anthropic")
EXPENSE_PULL_KINDS = ("concur", "ramp", "brex")
EXPENSE_KINDS = (*EXPENSE_PULL_KINDS, "expenses_csv")
# What each expense system needs to sign in
EXPENSE_SECRETS = {
    "concur": ("client_id", "client_secret", "refresh_token"),
    "ramp": ("client_id", "client_secret"),
    "brex": ("token",),
}
EXPENSE_SYNC_SECONDS = 6 * 3600
MAX_INGEST_BYTES = 10 * 1024 * 1024
SYNC_EVERY_SECONDS = 3600


class SourceIn(BaseModel):
    """A new usage source: a provider organisation read with its admin key (OpenAI,
    Anthropic), OpenTelemetry spans another gateway sends, a CSV import, or an
    expense system (Concur, Ramp, Brex or an expenses CSV).
    """

    kind: str = Field(pattern="^(openai|anthropic|otlp|csv|concur|ramp|brex|expenses_csv)$")
    name: str = Field(min_length=1, max_length=200)
    admin_key: str = Field(default="", max_length=500)
    base_url: str = Field(default="", max_length=500)
    # The provider these spans or rows are for, when they don't say (otlp, csv)
    provider: str = Field(default="", max_length=100)
    # This organisation also holds the key Posterra's gateway uses (pull sources)
    includes_posterra: bool = False
    # Expense systems: what they sign in with (brex takes admin_key as its token)
    client_id: str = Field(default="", max_length=500)
    client_secret: str = Field(default="", max_length=500)
    refresh_token: str = Field(default="", max_length=4000)


class SourcePatch(BaseModel):
    """Changes to a usage source. Fields left out stay as they are."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    enabled: bool | None = None
    admin_key: str | None = Field(default=None, max_length=500)
    base_url: str | None = Field(default=None, max_length=500)
    provider: str | None = Field(default=None, max_length=100)
    includes_posterra: bool | None = None
    client_id: str | None = Field(default=None, max_length=500)
    client_secret: str | None = Field(default=None, max_length=500)
    refresh_token: str | None = Field(default=None, max_length=4000)


class SyncIn(BaseModel):
    """How many days back to read (at most 90)."""

    days: int = Field(default=30, ge=1, le=90)


class ImportIn(BaseModel):
    """A CSV export to import."""

    content: str = Field(min_length=1)


def _slug(text: str) -> str:
    """A source id from its name: lower case, hyphens, at most 50 characters."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "source"


def _hint(secret: str) -> str:
    """The first and last four characters of a secret, or 'set' when it is too short to
    show any of it.
    """
    return f"{secret[:4]}…{secret[-4:]}" if len(secret) > 12 else "set"


def _ingest_url(settings: Settings, source_id: str) -> str:
    """The address an OpenTelemetry source sends usage spans to."""
    return f"{settings.console_public_url.rstrip('/')}/ingest/usage/{source_id}"


def _out(s: UsageSource, settings: Settings) -> dict[str, Any]:
    """A usage source for the console: settings, secret hints (never the secrets), its
    ingest address and its last sync.
    """
    cfg = s.config or {}
    return {
        "id": s.id,
        "name": s.name,
        "kind": s.kind,
        "kind_name": KINDS.get(s.kind, s.kind),
        "category": "expenses" if s.kind in EXPENSE_KINDS else "usage",
        "client_id": cfg.get("client_id", ""),
        "enabled": s.enabled,
        "provider": cfg.get("provider", ""),
        "base_url": cfg.get("base_url", ""),
        "includes_posterra": bool(cfg.get("includes_posterra")),
        "secret_set": bool(s.secret_encrypted or s.token_sha256),
        "secret_hint": s.secret_hint,
        "ingest_url": _ingest_url(settings, s.id) if s.kind == "otlp" else "",
        "last_sync_at": s.last_sync_at.isoformat() if s.last_sync_at else None,
        "last_outcome": s.last_outcome,
        "last_message": s.last_message,
        "created_by": s.created_by,
    }


async def _source(session: AsyncSession, source_id: str) -> UsageSource:
    """A usage source by id, or a 404."""
    s = await session.get(UsageSource, source_id)
    if s is None:
        raise HTTPException(404, "That usage source doesn't exist.")
    return s


def _expense_secret(kind: str, given: dict[str, str], old: dict[str, str] | None = None) -> dict[str, str]:
    """The credentials an expense system signs in with: what's given, over what was saved."""
    secret = {**(old or {}), **{k: v.strip() for k, v in given.items() if v and v.strip()}}
    missing = [k.replace("_", " ") for k in EXPENSE_SECRETS[kind] if not secret.get(k)]
    if missing:
        raise HTTPException(400, f"Add the {', '.join(missing)} for {KINDS[kind]}.")
    return secret


def _read_secret(settings: Settings, s: UsageSource) -> dict[str, str]:
    """A source's decrypted secrets as a dict, or an empty dict."""
    if not s.secret_encrypted:
        return {}
    raw = decrypt(settings.encryption_key, s.secret_encrypted)
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _new_token() -> str:
    """A new ingest token for an OpenTelemetry source."""
    return "posterra_ingest_" + pysecrets.token_urlsafe(32)


def _sha(token: str) -> str:
    """SHA-256 of a token; only the hash is stored."""
    return hashlib.sha256(token.encode()).hexdigest()


# ------------------------------------------------------------------ read
@router.get("/api/usage")
async def overview(
    days: int = Query(default=30, ge=1, le=90),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """AI usage inside and outside Posterra for the last days: by provider, app and
    person, AI charged on cards and expense reports, and every source (admins only).
    """
    data = await store.overview(session, days)
    expenses = await expense_store.overview(session, data["period"]["from"])
    totals = data["totals"]
    totals["expenses"] = {"charges": expenses["charges"], "cost_usd": expenses["cost_usd"]}
    # AI paid for on cards and expense reports is spend outside Posterra too.
    posterra_cost = totals["posterra"]["cost_usd"]
    outside = totals["outside"]["cost_usd"] + expenses["cost_usd"]
    totals["share_through_posterra"]["by_cost"] = (
        round(posterra_cost / (posterra_cost + outside), 4) if posterra_cost + outside else None
    )
    sources = (await session.scalars(select(UsageSource).order_by(UsageSource.name))).all()
    return {**data, "expenses": expenses, "sources": [_out(s, settings) for s in sources], "kinds": KINDS}


# ------------------------------------------------------------------ sources
@router.post("/api/usage/sources", status_code=201)
async def create_source(
    body: SourceIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Add a usage source. Pull sources need their admin key; an OpenTelemetry source
    returns its ingest token once. Audited.
    """
    base = _slug(body.name)
    sid, n = base, 1
    while await session.get(UsageSource, sid) is not None:
        n += 1
        sid = f"{base}-{n}"
    s = UsageSource(
        id=sid,
        name=body.name.strip(),
        kind=body.kind,
        config={
            "provider": body.provider.strip(),
            "base_url": body.base_url.strip(),
            "includes_posterra": body.includes_posterra,
        },
        created_by=who.username,
    )
    token = ""
    if body.kind in PULL_KINDS:
        if not body.admin_key.strip():
            raise HTTPException(400, "Add the organisation's admin key, so Posterra can read its usage.")
        s.secret_encrypted = encrypt(settings.encryption_key, body.admin_key.strip())
        s.secret_hint = _hint(body.admin_key.strip())
    if body.kind == "otlp":
        token = _new_token()
        s.token_sha256, s.secret_hint = _sha(token), _hint(token)
    if body.kind in EXPENSE_PULL_KINDS:
        secret = _expense_secret(
            body.kind,
            {
                "client_id": body.client_id,
                "client_secret": body.client_secret,
                "refresh_token": body.refresh_token,
                "token": body.admin_key,
            },
        )
        s.config = {**s.config, "client_id": secret.get("client_id", "")}
        s.secret_encrypted = encrypt(settings.encryption_key, json.dumps(secret))
        s.secret_hint = _hint(secret.get("client_secret") or secret.get("token", ""))
    session.add(s)
    await session.commit()
    await audit.record(who.username, "usage.source.create", sid, {"kind": body.kind, "name": s.name})
    out = _out(s, settings)
    if token:
        out["ingest_token"] = token
    return out


@router.patch("/api/usage/sources/{source_id}")
async def update_source(
    source_id: str,
    body: SourcePatch,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Change a usage source; secrets left out are kept. Audited."""
    s = await _source(session, source_id)
    cfg = dict(s.config or {})
    if body.name is not None:
        s.name = body.name.strip()
    if body.enabled is not None:
        s.enabled = body.enabled
    for f in ("base_url", "provider"):
        v = getattr(body, f)
        if v is not None:
            cfg[f] = v.strip()
    if body.includes_posterra is not None:
        cfg["includes_posterra"] = body.includes_posterra
    s.config = cfg
    if body.admin_key and s.kind in PULL_KINDS:
        s.secret_encrypted = encrypt(settings.encryption_key, body.admin_key.strip())
        s.secret_hint = _hint(body.admin_key.strip())
    given = {
        "client_id": body.client_id or "",
        "client_secret": body.client_secret or "",
        "refresh_token": body.refresh_token or "",
        "token": body.admin_key or "",
    }
    if s.kind in EXPENSE_PULL_KINDS and any(given.values()):
        secret = _expense_secret(s.kind, given, _read_secret(settings, s))
        cfg["client_id"] = secret.get("client_id", "")
        s.secret_encrypted = encrypt(settings.encryption_key, json.dumps(secret))
        s.secret_hint = _hint(secret.get("client_secret") or secret.get("token", ""))
    s.config = cfg
    await session.commit()
    secrets_ = ("admin_key", "client_secret", "refresh_token")
    changed = [f for f, v in body.model_dump().items() if v is not None and f not in secrets_]
    await audit.record(
        who.username, "usage.source.update", source_id, {"changed": changed + [f for f in secrets_ if getattr(body, f)]}
    )
    return _out(s, settings)


@router.delete("/api/usage/sources/{source_id}")
async def delete_source(
    source_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete a usage source with the usage and expense rows it brought in. Audited."""
    s = await _source(session, source_id)
    await session.execute(delete(UsageRow).where(UsageRow.source_id == source_id))
    await session.execute(delete(ExpenseCharge).where(ExpenseCharge.source_id == source_id))
    await session.delete(s)
    await session.commit()
    await audit.record(who.username, "usage.source.delete", source_id, {"kind": s.kind})
    return {"ok": True}


@router.post("/api/usage/sources/{source_id}/token")
async def rotate_token(
    source_id: str,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Give an OpenTelemetry source a new ingest token, returned once; the old one
    stops working. Audited.
    """
    s = await _source(session, source_id)
    if s.kind != "otlp":
        raise HTTPException(400, "Only OpenTelemetry sources have an ingest token.")
    token = _new_token()
    s.token_sha256, s.secret_hint = _sha(token), _hint(token)
    await session.commit()
    await audit.record(who.username, "usage.source.token", source_id)
    return {**_out(s, settings), "ingest_token": token}


async def sync_expenses(session: AsyncSession, s: UsageSource, settings: Settings, days: int) -> tuple[bool, str]:
    """Read AI charges from an expense system and keep the source's result. A refreshed
    sign-in token is stored when the system issues one.
    """
    try:
        res = await expense_pull.pull(s.kind, _read_secret(settings, s), days, (s.config or {}).get("base_url", ""))
        if res.new_secret:
            s.secret_encrypted = encrypt(settings.encryption_key, json.dumps(res.new_secret))
        # Concur is read by report changes, not by date: keep what a shorter read didn't return.
        window = "" if s.kind == "concur" else store.first_day(days)
        kept = await expense_store.save(session, s, res.charges, window)
        ok, msg = True, f"Read {res.scanned} lines from the last {days} days; {kept} were AI vendors."
    except expense_pull.PullError as exc:
        ok, msg = False, str(exc)
    except Exception as exc:  # noqa: BLE001
        ok, msg = False, f"Unexpected error: {exc.__class__.__name__}"
        log.warning("expense sync of %s failed: %s", s.id, exc)
    s.last_sync_at, s.last_outcome, s.last_message = now(), "ok" if ok else "failed", msg
    await session.commit()
    return ok, msg


async def sync_source(session: AsyncSession, s: UsageSource, settings: Settings, days: int) -> tuple[bool, str]:
    """Read usage from a provider organisation (or an expense system) for the last days
    and keep the source's result. Errors are kept on the source, not raised.
    """
    if s.kind in EXPENSE_PULL_KINDS:
        return await sync_expenses(session, s, settings, days)
    try:
        key = decrypt(settings.encryption_key, s.secret_encrypted) if s.secret_encrypted else ""
        rows = await pull.pull(s.kind, key, days, (s.config or {}).get("base_url", ""))
        await store.replace_window(session, s.id, rows, store.first_day(days))
        ok, msg = True, f"Read {len(rows)} daily rows for the last {days} days."
    except pull.PullError as exc:
        ok, msg = False, str(exc)
    except Exception as exc:  # noqa: BLE001
        ok, msg = False, f"Unexpected error: {exc.__class__.__name__}"
        log.warning("usage sync of %s failed: %s", s.id, exc)
    s.last_sync_at, s.last_outcome, s.last_message = now(), "ok" if ok else "failed", msg
    await session.commit()
    return ok, msg


@router.post("/api/usage/sources/{source_id}/sync")
async def sync(
    source_id: str,
    body: SyncIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Read a provider organisation or expense system now. Audited; 502 with the reason
    when it fails.
    """
    s = await _source(session, source_id)
    if s.kind not in PULL_KINDS + EXPENSE_PULL_KINDS:
        raise HTTPException(
            400, "Only provider organisations and expense systems are read on demand. Other sources send or import."
        )
    ok, msg = await sync_source(session, s, settings, body.days)
    await audit.record(
        who.username, "usage.source.sync", source_id, {"days": body.days, "message": msg}, "ok" if ok else "failed"
    )
    if not ok:
        raise HTTPException(502, msg)
    return _out(s, settings)


@router.post("/api/usage/sources/{source_id}/import")
async def import_rows(
    source_id: str,
    body: ImportIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Import a CSV export into a CSV or expenses CSV source; only AI charges are kept
    from expenses. Audited.
    """
    s = await _source(session, source_id)
    if s.kind == "expenses_csv":
        try:
            charges, lines = expense_csv.parse(body.content)
        except expense_csv.ImportError_ as exc:
            raise HTTPException(400, str(exc)) from exc
        kept = await expense_store.save(session, s, charges)
        s.last_sync_at, s.last_outcome = now(), "ok"
        s.last_message = f"Imported {lines} lines; {kept} were AI vendors."
        await session.commit()
        await audit.record(who.username, "usage.source.import", source_id, {"lines": lines, "ai_charges": kept})
        return _out(s, settings)
    if s.kind != "csv":
        raise HTTPException(400, "Import usage exports into a CSV source.")
    try:
        rows, lines = csv_import.parse(body.content, (s.config or {}).get("provider", ""))
    except csv_import.ImportError_ as exc:
        raise HTTPException(400, str(exc)) from exc
    await store.add(session, s.id, rows)
    s.last_sync_at, s.last_outcome = now(), "ok"
    s.last_message = f"Imported {lines} lines as {len(rows)} daily rows."
    await session.commit()
    await audit.record(who.username, "usage.source.import", source_id, {"lines": lines, "rows": len(rows)})
    return _out(s, settings)


# ------------------------------------------------------------------ push
@router.post("/ingest/usage/{source_id}/v1/traces", include_in_schema=False)
async def ingest(source_id: str, request: Request, session: AsyncSession = Depends(get_session)) -> JSONResponse:
    """OTLP/HTTP trace export (protobuf or JSON, optionally gzipped). Only the
    GenAI usage attributes and the run's timings and errors are read (each
    trace is an agent run, aiops/reliability.py); span content is never stored."""
    s = await session.get(UsageSource, source_id)
    auth = request.headers.get("authorization", "")
    token = (
        auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-posterra-ingest-token", "")
    )
    if s is None or s.kind != "otlp" or not s.token_sha256 or not hmac.compare_digest(_sha(token), s.token_sha256):
        return JSONResponse({"detail": "Unknown source or wrong ingest token."}, status_code=401)
    if not s.enabled:
        return JSONResponse({"detail": "This usage source is switched off."}, status_code=403)
    body = await request.body()
    if len(body) > MAX_INGEST_BYTES:
        return JSONResponse({"detail": "Export batches up to 10 MB."}, status_code=413)
    if request.headers.get("content-encoding", "").lower() == "gzip":
        # Bounded, so a small compressed body can't expand without limit.
        inflate = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            body = inflate.decompress(body, 4 * MAX_INGEST_BYTES)
        except zlib.error:
            return JSONResponse({"detail": "The body isn't valid gzip."}, status_code=400)
        if inflate.unconsumed_tail:
            return JSONResponse({"detail": "Export batches up to 40 MB uncompressed."}, status_code=413)
    try:
        data = otlp.decode(body, request.headers.get("content-type", ""))
    except otlp.OtlpError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    rows, spans = otlp.rows(data, (s.config or {}).get("provider", ""))
    # Calls that went through Posterra's gateway are already on its record: keep only the runs.
    if not (s.config or {}).get("includes_posterra"):
        await store.add(session, s.id, rows)
    n_runs = await reliability.store_runs(session, s.id, otlp.runs(data))
    s.last_sync_at, s.last_outcome = now(), "ok"
    s.last_message = f"Last batch: {spans} GenAI spans, {n_runs} agent run{'' if n_runs == 1 else 's'}."
    await session.commit()
    # OTLP/HTTP success: an empty ExportTraceServiceResponse
    return JSONResponse({}, status_code=200)


# ------------------------------------------------------------------ schedule
async def sync_loop() -> None:
    """Read every provider organisation hourly: the last 3 days, which covers
    late billing, or 30 days the first time."""
    while True:
        await asyncio.sleep(60)
        try:
            settings = get_settings()
            async with sessions()() as session:
                due = (
                    await session.scalars(
                        select(UsageSource).where(
                            UsageSource.enabled.is_(True), UsageSource.kind.in_(PULL_KINDS + EXPENSE_PULL_KINDS)
                        )
                    )
                ).all()
                for s in due:
                    last = s.last_sync_at
                    if last is not None and last.tzinfo is None:
                        last = last.replace(tzinfo=now().tzinfo)
                    expense = s.kind in EXPENSE_PULL_KINDS
                    every = EXPENSE_SYNC_SECONDS if expense else SYNC_EVERY_SECONDS
                    if last is not None and (now() - last).total_seconds() < every:
                        continue
                    # Expenses arrive late (reports are filed weeks after the charge): read 30 days, 90 the first time.
                    days = (30 if s.last_outcome == "ok" else 90) if expense else (3 if s.last_outcome == "ok" else 30)
                    ok, msg = await sync_source(session, s, settings, days)
                    if not ok:
                        log.warning("usage source %s: %s", s.id, msg)
        except Exception as exc:  # noqa: BLE001
            log.warning("usage sync loop: %s", exc)
