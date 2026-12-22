"""Evidence packs: rate a framework's controls on a period's evidence, freeze
the result, hash it and sign it, and render it for an assessor."""

from __future__ import annotations

import hashlib
import hmac
import html
import json
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .. import __version__
from ..db import CompliancePack, Setting, now
from . import evidence
from .frameworks import FRAMEWORKS, Framework, rate, summarise

SETTINGS_KEY = "compliance"
SIGNING_LABEL = b"posterra-compliance-pack-v1"


# ---------------------------------------------------------------- notes
async def get_notes(session: AsyncSession) -> dict[str, Any]:
    """The notes people added to controls (for evidence Posterra doesn't hold), by
    framework and control.
    """
    row = await session.get(Setting, SETTINGS_KEY)
    try:
        data = json.loads(row.value) if row and row.value else {}
    except ValueError:
        data = {}
    return dict(data.get("notes") or {})


async def set_note(session: AsyncSession, key: str, text: str, by: str) -> dict[str, Any] | None:
    """Add, change or (with empty text) remove a note on a control, with who wrote it
    and when. Returns the note.
    """
    row = await session.get(Setting, SETTINGS_KEY)
    if row is None:
        row = Setting(key=SETTINGS_KEY)
        session.add(row)
    notes = await get_notes(session)
    if text.strip():
        notes[key] = {"text": text.strip(), "by": by, "at": now().isoformat()}
    else:
        notes.pop(key, None)
    row.value = json.dumps({"notes": notes})
    await session.commit()
    return notes.get(key)


# ---------------------------------------------------------------- rating
async def assess(
    session: AsyncSession, fw: Framework, start: datetime, end: datetime, verify_chain: bool = False
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Rate every control of a framework for the period from live evidence and notes.
    Returns the controls and the evidence.
    """
    ev = await evidence.collect(session, start, end, verify_chain=verify_chain)
    controls = rate(fw, ev, await get_notes(session))
    return controls, ev


# ---------------------------------------------------------------- signing
def canonical(content: dict[str, Any]) -> bytes:
    """A pack's content as canonical JSON bytes, the form that is hashed and signed."""
    return json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str).encode()


def signing_key(encryption_key: str) -> bytes:
    """The key packs are signed with, derived from the install's encryption key so it
    never leaves the install.
    """
    if not encryption_key:
        raise RuntimeError("POSTERRA_ENCRYPTION_KEY is not set")
    return hmac.new(encryption_key.encode(), SIGNING_LABEL, hashlib.sha256).digest()


def sign(encryption_key: str, content: dict[str, Any]) -> tuple[str, str]:
    """A pack's SHA-256 and its HMAC-SHA256 signature."""
    data = canonical(content)
    return hashlib.sha256(data).hexdigest(), hmac.new(signing_key(encryption_key), data, hashlib.sha256).hexdigest()


def verify(encryption_key: str, pack: CompliancePack) -> dict[str, bool]:
    """Whether a stored pack's content and signature still match."""
    sha, sig = sign(encryption_key, pack.content)
    return {
        "content_ok": hmac.compare_digest(sha, pack.sha256),
        "signature_ok": hmac.compare_digest(sig, pack.signature),
    }


async def build(
    session: AsyncSession, fw: Framework, start: datetime, end: datetime, by: str, encryption_key: str
) -> CompliancePack:
    """Build and store a signed evidence pack for a framework and period, with a full
    chain check of the prompt record.
    """
    controls, ev = await assess(session, fw, start, end, verify_chain=True)
    made = now()
    content = {
        "pack_format": 1,
        "framework": {"id": fw.id, "name": fw.name, "scope": fw.scope},
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "generated_at": made.isoformat(),
        "generated_by": by,
        "posterra_version": __version__,
        "summary": summarise(controls),
        "controls": controls,
        "evidence": ev,
    }
    sha, sig = sign(encryption_key, content)
    pack = CompliancePack(
        framework=fw.id,
        period_start=start,
        period_end=end,
        created_by=by,
        created_at=made,
        summary=content["summary"],
        content=content,
        sha256=sha,
        signature=sig,
    )
    session.add(pack)
    await session.commit()
    return pack


def pack_out(p: CompliancePack, full: bool = False) -> dict[str, Any]:
    """A pack for the console; with full, its content too."""
    fw = FRAMEWORKS.get(p.framework)
    out = {
        "id": p.id,
        "framework": p.framework,
        "framework_name": fw.name if fw else p.framework,
        "period_start": p.period_start.isoformat() if p.period_start else None,
        "period_end": p.period_end.isoformat() if p.period_end else None,
        "created_by": p.created_by,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "summary": p.summary,
        "sha256": p.sha256,
    }
    if full:
        out["content"] = p.content
        out["signature"] = p.signature
    return out


# ---------------------------------------------------------------- report
LABEL = {
    "met": "Met",
    "attested": "Attested",
    "partial": "Partial",
    "gap": "Gap",
    "manual": "Needs a note",
}
SECTION_TITLE = {
    "inventory": "Agent inventory",
    "policies": "Policies",
    "record": "Prompt record",
    "audit": "Audit log",
    "incidents": "Incidents",
    "usage": "Model use",
    "keys": "Keys and limits",
    "estate": "AI estate",
    "evaluation": "Evaluations",
    "connectors": "Connections",
}

CSS = """
body{font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;color:#1d1d1f;
max-width:960px;margin:32px auto;padding:0 16px}
h1{font-size:24px;margin:0 0 4px}
h2{font-size:18px;margin:32px 0 8px;border-bottom:1px solid #ddd;padding-bottom:4px}
h3{font-size:15px;margin:20px 0 4px}
.muted{color:#666}
.tag{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600}
.met,.attested{background:#e3f4e8;color:#12632e}
.partial,.manual{background:#fff3d6;color:#7a5200}
.gap{background:#fde4e4;color:#9b1c1c}
table{border-collapse:collapse;width:100%;margin:8px 0;font-size:13px}
th,td{text-align:left;padding:4px 8px;border-bottom:1px solid #eee;vertical-align:top}
th{background:#f6f6f6}
ul{margin:4px 0 0;padding-left:20px}
.ctl{page-break-inside:avoid;margin-bottom:16px}
code{font:12px ui-monospace,monospace;word-break:break-all}
.note{background:#f4f6fb;border-left:3px solid #6b7fd7;padding:4px 8px;margin-top:6px}
@media print{body{margin:0}
h2{page-break-after:avoid}
}
"""


def _e(v: Any) -> str:
    """A value escaped for HTML."""
    return html.escape("" if v is None else str(v))


def _table(rows: list[dict[str, Any]], cols: list[tuple[str, str]]) -> str:
    """An HTML table of rows with these (key, title) columns, or 'None.'."""
    if not rows:
        return "<p class='muted'>None.</p>"
    head = "".join(f"<th>{_e(t)}</th>" for _, t in cols)
    body = "".join(
        "<tr>"
        + "".join(
            f"<td>{_e(', '.join(map(str, r.get(k) or [])) if isinstance(r.get(k), list) else r.get(k))}</td>"
            for k, _ in cols
        )
        + "</tr>"
        for r in rows
    )
    return f"<table><tr>{head}</tr>{body}</table>"


def _facts(d: dict[str, Any]) -> str:
    """An HTML table of a dict's simple values."""
    rows = "".join(
        f"<tr><th>{_e(k.replace('_', ' '))}</th><td>{_e(json.dumps(v) if isinstance(v, dict) else v)}</td></tr>"
        for k, v in d.items()
        if not isinstance(v, list)
    )
    return f"<table>{rows}</table>"


def render_html(p: CompliancePack) -> str:
    """A pack as a printable HTML page: summary, every control with its rating,
    findings and notes, and the evidence behind them, with its hash and signature.
    """
    c = p.content
    s = c["summary"]
    parts = [
        f"<h1>{_e(c['framework']['name'])} evidence pack</h1>",
        f"<p class='muted'>Period {_e(c['period']['start'][:10])} to {_e(c['period']['end'][:10])}. "
        f"Generated {_e(c['generated_at'][:19].replace('T', ' '))} UTC by {_e(c['generated_by'])}, "
        f"Posterra {_e(c['posterra_version'])}.</p>",
        f"<p>{_e(c['framework']['scope'])}</p>",
        "<p>" + " ".join(f"<span class='tag {k}'>{_e(LABEL[k])}: {n}</span>" for k, n in s.items() if n) + "</p>",
        "<p class='muted'>Evidence comes from Posterra's own runtime records: the agent inventory, "
        "policies and their decisions, "
        "the audit log, alerts, the hash-chained prompt record and the connection settings. It holds counts and names, "
        "never prompt or response text. This pack supports an assessment; it is not legal advice.</p>",
        "<h2>Controls</h2>",
    ]
    for ctl in c["controls"]:
        note = ctl.get("note")
        parts.append(
            "<div class='ctl'>"
            f"<h3>{_e(ctl['ref'])}: {_e(ctl['title'])} "
            f"<span class='tag {ctl['status']}'>{_e(LABEL[ctl['status']])}</span></h3>"
            f"<div class='muted'>{_e(ctl['asks'])}</div>"
            + ("<ul>" + "".join(f"<li>{_e(f)}</li>" for f in ctl["findings"]) + "</ul>" if ctl["findings"] else "")
            + (
                f"<div class='note'><b>Note</b> ({_e(note['by'])}, {_e(note['at'][:10])}): {_e(note['text'])}</div>"
                if note
                else ""
            )
            + (
                f"<div class='muted'>Evidence: {_e(', '.join(SECTION_TITLE.get(x, x) for x in ctl['evidence']))}</div>"
                if ctl["evidence"]
                else ""
            )
            + "</div>"
        )
    ev = c["evidence"]
    parts.append("<h2>Evidence</h2>")
    for key, title in SECTION_TITLE.items():
        if key not in ev:
            continue
        parts.append(f"<h3>{_e(title)}</h3>{_facts(ev[key])}")
        if key == "inventory":
            parts.append(
                _table(
                    ev[key]["agents"],
                    [
                        ("name", "Agent"),
                        ("kind", "Kind"),
                        ("owner", "Owner"),
                        ("owner_status", "Owner status"),
                        ("risk_score", "Risk"),
                        ("risk_reasons", "Why"),
                        ("state", "State"),
                        ("attested_at", "Attested"),
                    ],
                )
            )
        elif key == "policies":
            parts.append(
                _table(
                    ev[key]["list"],
                    [
                        ("name", "Policy"),
                        ("mode", "Mode"),
                        ("points", "Applies to"),
                        ("version", "Version"),
                        ("published_at", "Published"),
                        ("published_by", "By"),
                        ("replayed_days", "Replayed (days)"),
                    ],
                )
            )
        elif key == "audit":
            parts.append(
                _table(
                    ev[key]["notable"],
                    [
                        ("at", "When"),
                        ("actor", "Who"),
                        ("action", "Action"),
                        ("target", "Target"),
                        ("outcome", "Outcome"),
                    ],
                )
            )
        elif key == "incidents":
            parts.append(
                _table(
                    ev[key]["list"],
                    [("at", "When"), ("name", "Alert"), ("severity", "Severity"), ("summary", "Summary")],
                )
            )
        elif key == "estate":
            parts.append(
                _table(
                    ev[key]["list"],
                    [("name", "App"), ("category", "Category"), ("status", "Decision"), ("decided_by", "By")],
                )
            )
        elif key == "connectors":
            parts.append(
                _table(
                    ev[key]["list"],
                    [
                        ("name", "Connection"),
                        ("type", "Type"),
                        ("allow_write", "Writes"),
                        ("draft_access", "Draft agents"),
                        ("rate_limit", "Per minute"),
                        ("workspaces", "Workspaces"),
                    ],
                )
            )
    parts.append(
        "<h2>Integrity</h2>"
        f"<p>SHA-256 of the pack's canonical JSON: <code>{_e(p.sha256)}</code><br>"
        f"Signature (HMAC-SHA256 with this installation's pack key): <code>{_e(p.signature)}</code><br>"
        f"Pack id <code>{_e(p.id)}</code>. Download the JSON and check it in Posterra (Compliance, Verify) "
        f"or with the Platform API "
        f"at POST /api/compliance/packs/verify.</p>"
    )
    title = f"{c['framework']['name']} evidence pack {c['period']['end'][:10]}"
    return (
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{_e(title)}</title><style>{CSS}</style></head><body>{''.join(parts)}</body></html>"
    )
