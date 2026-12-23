"""Who am I, console settings, and the audit log."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import __version__, releases
from ..addons import addons
from ..auth import Principal, current_principal, is_compliance, is_reviewer, require_admin
from ..config import Settings, get_settings
from ..db import AuditEvent, get_session

router = APIRouter(tags=["misc"])


@router.get("/api/me")
async def me(who: Principal = Depends(current_principal), settings: Settings = Depends(get_settings)) -> dict[str, Any]:
    """Who is signed in: their name, roles, what they may do in the console, and the
    installation's version and links.
    """
    return {
        "username": who.username,
        "name": who.name,
        "email": who.email,
        "roles": sorted(who.roles),
        "is_admin": who.has(settings.admin_role),
        "is_compliance": settings.discovery_enabled and is_compliance(who, settings),
        "is_reviewer": is_reviewer(who, settings),
        "is_builder": who.has(settings.builder_role) or who.has(settings.admin_role),
        "studio_url": settings.studio_public_url if settings.studio_enabled else "",
        "addons": addons(settings),
        "gateway_url": settings.gateway_public_url,
        "console_url": settings.console_public_url,
        "version": __version__,
        # Admins get links to the underlying tools' own UIs
        "tools": tools(settings) if who.has(settings.admin_role) else [],
    }


def tools(settings: Settings) -> list[dict[str, str]]:
    """The UIs of the components Posterra is built from, for when an admin needs
    more than the console offers. Only those installed (with a public URL)."""

    def url(base: str, path: str = "") -> str:
        """A tool's URL, or empty when it has no public URL."""
        return base.rstrip("/") + path if base else ""

    out = [
        {
            "id": "studio",
            "name": "Studio (Langflow)",
            "description": "The visual agent builder.",
            "url": url(settings.studio_public_url) if settings.studio_enabled else "",
        },
        {
            "id": "gateway",
            "name": "Gateway (LiteLLM)",
            "description": "LiteLLM's own admin UI: keys, spend logs and models. Opens with your Posterra sign-in.",
            # Posterra opens the UI session for the signed-in admin (tool_sign_in.py).
            "url": url(settings.gateway_public_url, "/posterra-sso/gateway-ui"),
        },
        {
            "id": "grafana",
            "name": "Dashboards (Grafana)",
            "description": "Metrics, logs and traces for every service.",
            "url": url(settings.grafana_public_url),
        },
        {
            "id": "traces",
            "name": "Traces (Langfuse)",
            "description": "Agent runs, prompts and model calls.",
            "url": url(settings.traces_public_url),
        },
        {
            "id": "keycloak",
            "name": "Sign-in admin (Keycloak)",
            "description": (
                "Keycloak's admin console for the Posterra realm: users and groups. Opens with your Posterra sign-in."
            ),
            # The Posterra realm's own admin console: platform admins manage users and
            # groups there (keycloak.adminConsole.roles). kcadmin (master realm) stays
            # the break-glass sign-in with full control.
            "url": url(settings.auth_public_url, f"/admin/{settings.keycloak_realm}/console/"),
        },
    ]
    return [t for t in out if t["url"]]


@router.get("/api/releases")
async def release_history(who: Principal = Depends(current_principal)) -> dict[str, Any]:
    """Posterra's release notes (CHANGELOG.md), newest first, and the running version."""
    return {
        "current": __version__,
        "repository": releases.REPOSITORY,
        "releases": releases.as_json(releases.load()),
    }


@router.get("/api/audit")
async def audit_log(
    limit: int = Query(default=100, ge=1, le=1000),
    action: str | None = None,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
    settings: Settings = Depends(get_settings),
) -> list[dict[str, Any]]:
    # Admins see that legal discovery happened and by whom, but not what was
    # searched or viewed: the subject of an investigation may be an admin.
    """The latest audit events, filtered by action prefix if given (admins only). Legal
    discovery events keep their target and details from anyone who isn't a
    compliance officer.
    """
    sees_discovery = is_compliance(who, settings)
    q = select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)
    if action:
        q = q.where(AuditEvent.action.startswith(action))
    return [
        {
            "id": e.id,
            "at": e.at,
            "actor": e.actor,
            "action": e.action,
            "target": e.target if sees_discovery or not e.action.startswith("discovery.") else "",
            "outcome": e.outcome,
            "trace_id": e.trace_id or "",
            "detail": e.detail if sees_discovery or not e.action.startswith("discovery.") else {},
        }
        for e in (await session.scalars(q)).all()
    ]
