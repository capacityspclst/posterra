"""Audit log: every admin and lifecycle action, with who, what and the result."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from .db import AuditEvent, sessions
from .telemetry import current_trace_id, pseudo_id

# Every audit event is also a log record (never sampled): with observability
# on, it reaches Loki and the SIEM over OTLP with the same trace id.
log = logging.getLogger("posterra.audit")


async def record(
    actor: str,
    action: str,
    target: str = "",
    detail: dict[str, Any] | None = None,
    outcome: str = "ok",
    session: AsyncSession | None = None,
) -> None:
    """Write an audit event. Uses its own transaction unless a session is given,
    so a failed change is still recorded."""
    trace_id = current_trace_id() or None
    event = AuditEvent(
        actor=actor, action=action, target=target, outcome=outcome, detail=_clean(detail or {}), trace_id=trace_id
    )
    # Legal discovery targets (matters, people under investigation) stay in
    # the database only: admins and AIOps tools see that discovery happened.
    shown = "" if action.startswith("discovery.") else target
    log.info(
        "%s %s %s",
        action,
        shown,
        outcome,
        extra={
            "posterra.audit.action": action,
            "posterra.audit.target": shown[:300],
            "posterra.audit.outcome": outcome,
            # The actor is a person's name: the log carries the pseudonym only.
            "posterra.user.pseudo_id": pseudo_id(actor),
        },
    )
    if session is not None:
        session.add(event)
        return
    async with sessions()() as s:
        s.add(event)
        await s.commit()


_SECRET_HINTS = ("key", "secret", "password", "token")
# Names that contain a hint word but are identifiers, not secrets.
_NOT_SECRET = ("_id", "_alias", "_hint", "_name")


def _clean(detail: dict[str, Any]) -> dict[str, Any]:
    """Never write secrets to the audit log."""
    out: dict[str, Any] = {}
    for k, v in detail.items():
        name = k.lower()
        if any(h in name for h in _SECRET_HINTS) and not name.endswith(_NOT_SECRET) and isinstance(v, str) and v:
            out[k] = "***"
        else:
            out[k] = _clean_value(v)
    return out


def _clean_value(value: Any) -> Any:
    """A value with secrets removed from any dicts inside it."""
    if isinstance(value, dict):
        return _clean(value)
    if isinstance(value, (list, tuple)):
        return [_clean_value(item) for item in value]
    return value
