"""One Posterra sign-in for the component UIs that can't use Keycloak themselves.

LiteLLM's admin UI signs people in with the master key; its own SSO is an
enterprise feature (free for at most five gateway users, a count that includes
every key owner). Instead, the gateway's sign-in proxy forwards /posterra-sso/ here,
so only a Posterra platform admin who has already signed in with Keycloak reaches
this. The Platform API, which holds the master key, opens a LiteLLM admin UI
session for them and records who did it. The master key never reaches the
browser; the session the UI gets is the same one its own sign-in form issues.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import audit
from ..adapters.litellm import GatewayError
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..deps import adapters

router = APIRouter(prefix="/posterra-sso", tags=["sign-in"])


def _host(url_or_host: str) -> str:
    """The host name from a URL or a bare host, lower case."""
    raw = url_or_host if "//" in url_or_host else f"//{url_or_host}"
    return (urlsplit(raw).hostname or "").lower()


@router.get("/gateway-ui", include_in_schema=False)
async def gateway_ui(
    request: Request,
    who: Principal = Depends(require_admin),
    settings: Settings = Depends(get_settings),
) -> RedirectResponse:
    """Sign an admin in to the gateway's own admin UI and send them there. Only served
    on the gateway's address, since the session cookie belongs to it. Audited.
    """
    gateway = settings.gateway_public_url.rstrip("/")
    # The UI's session cookie belongs to the gateway's address only.
    if not gateway or _host(request.headers.get("host", "")) != _host(gateway):
        raise HTTPException(404, "Open the gateway admin UI from the console's Tools menu.")
    try:
        token = await adapters().gateway.ui_session_token()
    except GatewayError as exc:
        await audit.record(
            who.username, "gateway.ui_sign_in", "litellm-ui", outcome="error", detail={"error": str(exc)}
        )
        raise HTTPException(502, "The gateway did not open an admin session. Try again in a minute.") from exc
    await audit.record(who.username, "gateway.ui_sign_in", "litellm-ui")
    response = RedirectResponse(f"{gateway}/ui/", status_code=303)
    # Same cookie LiteLLM's own sign-in sets. Not HttpOnly: the UI reads it.
    response.set_cookie(
        "token",
        token,
        secure=gateway.startswith("https://"),
        httponly=False,
        samesite="lax",
        path="/",
        max_age=8 * 3600,
    )
    response.headers["Cache-Control"] = "no-store"
    return response
