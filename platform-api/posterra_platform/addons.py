"""Add-ons: the parts of Posterra a new install can do without (docs/install/add-ons.md).

Essentials, the default, is sign-in, the console and its API, the gateway and the
database. Studio (the agent builder), traces (Langfuse) and dashboards (Prometheus,
Grafana) are add-ons from the same chart. The console asks /api/me which are on and,
on a page that needs one that's off, says what it adds and how to turn it on.
"""

from __future__ import annotations

from fastapi import Depends, HTTPException

from .config import Settings, get_settings

HOW = "An admin turns it on with the installer or the Helm chart; see docs/install/add-ons.md."
STUDIO_OFF = "Studio, the agent builder, isn't turned on in this installation. " + HOW


def addons(settings: Settings) -> dict[str, bool]:
    """Which add-ons this installation runs."""
    return {
        "studio": settings.studio_enabled,
        "traces": bool(settings.langfuse_host),
        "dashboards": bool(settings.grafana_public_url),
    }


async def require_studio(settings: Settings = Depends(get_settings)) -> None:
    """For routes that need Studio: a plain 409 when it isn't installed."""
    if not settings.studio_enabled:
        raise HTTPException(409, STUDIO_OFF)
