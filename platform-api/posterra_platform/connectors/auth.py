"""Sign-in methods shared by connectors.

OAuth 2.0 client credentials is preferred everywhere the system supports it:
no person's password is stored, the system's admin can scope and revoke the
app, and tokens are short-lived. Basic and API-key auth exist for systems or
editions that don't offer OAuth for service accounts.
"""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable

from .base import ActionContext, ConnectorError, Setting

AUTH_LABELS = {
    "oauth2_client_credentials": "OAuth 2.0 client credentials (recommended)",
    "oauth2_refresh_token": "OAuth 2.0 refresh token",
    "basic": "Username and password",
    "bearer": "Bearer token",
    "api_key": "API key in a header",
    "none": "No sign-in",
}


def auth_settings(methods: tuple[str, ...], token_url_help: str = "", default: str = "") -> list[Setting]:
    """The form fields for a choice of sign-in methods."""
    m = methods
    out = [
        Setting(
            "auth",
            "Sign-in method",
            kind="select",
            options=m,
            default=default or m[0],
            help="OAuth is preferred where the system offers it: no password is stored and tokens are short-lived.",
        )
    ]
    oauth = tuple(x for x in m if x.startswith("oauth2"))
    if oauth:
        out += [
            Setting(
                "token_url",
                "Token URL",
                kind="url",
                required=False,
                help=token_url_help or "OAuth token endpoint. Leave empty to use the system's standard one.",
                when=("auth", oauth),
            ),
            Setting("client_id", "Client ID", when=("auth", oauth)),
            Setting("client_secret", "Client secret", secret=True, when=("auth", oauth)),
            Setting("scope", "Scope", required=False, when=("auth", oauth)),
        ]
    if "oauth2_refresh_token" in m:
        out.append(Setting("refresh_token", "Refresh token", secret=True, when=("auth", ("oauth2_refresh_token",))))
    if "basic" in m:
        out += [
            Setting("username", "Username", when=("auth", ("basic",))),
            Setting("password", "Password", secret=True, when=("auth", ("basic",))),
        ]
    if "bearer" in m:
        out.append(Setting("token", "Token", secret=True, when=("auth", ("bearer",))))
    if "api_key" in m:
        out += [
            Setting("api_key_header", "Header name", default="X-API-Key", when=("auth", ("api_key",))),
            Setting("api_key", "API key", secret=True, when=("auth", ("api_key",))),
        ]
    return out


async def sign(ctx: ActionContext, default_token_url: str = "") -> dict[str, str]:
    """Headers that sign a request for this connection."""
    method = ctx.get("auth", "none")
    if method == "none":
        return {}
    if method == "basic":
        ctx.require("username", "password")
        raw = f"{ctx.get('username')}:{ctx.secret('password')}".encode()
        return {"Authorization": "Basic " + base64.b64encode(raw).decode()}
    if method == "bearer":
        ctx.require("token")
        return {"Authorization": f"Bearer {ctx.secret('token')}"}
    if method == "api_key":
        ctx.require("api_key")
        return {ctx.get("api_key_header", "X-API-Key"): ctx.secret("api_key")}
    if method in ("oauth2_client_credentials", "oauth2_refresh_token"):
        token = await oauth(ctx, default_token_url)
        return {"Authorization": f"Bearer {token['access_token']}"}
    raise ConnectorError(f"Unknown sign-in method {method}.")


async def oauth(ctx: ActionContext, default_token_url: str = "", scope: str = "") -> dict[str, object]:
    """Get an OAuth access token for the connection, with a refresh token or client
    credentials, and cache it.
    """
    method = ctx.get("auth")
    token_url = ctx.get("token_url") or default_token_url
    if not token_url:
        raise ConnectorError("This connection needs a token URL.")
    ctx.require("client_id", "client_secret")
    form = {"client_id": ctx.get("client_id"), "client_secret": ctx.secret("client_secret")}
    if method == "oauth2_refresh_token":
        ctx.require("refresh_token")
        form |= {"grant_type": "refresh_token", "refresh_token": ctx.secret("refresh_token")}
    else:
        form["grant_type"] = "client_credentials"
    if ctx.get("scope") or scope:
        form["scope"] = ctx.get("scope") or scope
    return await ctx.oauth_token(token_url, form, cache_key=method)


def signer(ctx: ActionContext, default_token_url: str = "") -> Callable[[], Awaitable[dict[str, str]]]:
    """A function that signs a request again, for a retry after the old token was
    refused.
    """

    async def again() -> dict[str, str]:
        """Sign the request again."""
        return await sign(ctx, default_token_url)

    return again
