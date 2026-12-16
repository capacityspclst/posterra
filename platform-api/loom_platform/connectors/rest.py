"""Any REST API, limited to the paths an admin allows.

For internal or less common systems that don't have their own connector yet.
GET requests are reads; POST, PUT, PATCH and DELETE are writes.
"""

from __future__ import annotations

import posixpath
from typing import Any

import httpx

from .auth import auth_settings, sign, signer
from .base import Action, ActionContext, Connector, ConnectorError, Setting, param, schema

WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def _url(ctx: ActionContext, path: str) -> str:
    """The full URL for a path on this connection's API. Refuses full URLs, encoded or
    query characters, paths outside the allowed list, and anything that would leave
    the API's host.
    """
    ctx.require("base_url")
    base = httpx.URL(ctx.get("base_url").rstrip("/") + "/")
    raw = "/" + (path or "").lstrip("/")
    if "://" in raw or "\\" in raw:
        raise ConnectorError("Give a path on this API, not a full URL.")
    # Encoded characters (%2e%2e, %2f) would be decoded by the API after the
    # allowed-path check, and ? or # would hide part of the path from it.
    # Query parameters go in `query`.
    if any(c in raw for c in "%?#") or any(ord(c) < 0x20 for c in raw):
        raise ConnectorError("Give a plain path, without %, ? or #. Put query parameters in query.")
    clean = posixpath.normpath(raw)
    allowed = [p.strip() for p in ctx.get("allowed_paths", "/").replace("\n", ",").split(",") if p.strip()]
    if not any(clean == p.rstrip("/") or clean.startswith(p.rstrip("/") + "/") or p == "/" for p in allowed):
        raise ConnectorError(f"{clean} isn't allowed on this connection. Allowed paths: {', '.join(allowed)}.", 403)
    url = base.join(clean.lstrip("/"))
    if url.host != base.host:
        raise ConnectorError("That path leaves the API's host.", 403)
    return str(url)


def _headers(ctx: ActionContext) -> dict[str, str]:
    """The extra headers set on the connection, one Name: value per line."""
    out: dict[str, str] = {}
    for line in ctx.get("extra_headers").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


async def get(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """GET a path on the API, with query parameters."""
    url = _url(ctx, a.get("path", ""))
    headers = _headers(ctx) | await sign(ctx)
    return await ctx.request("GET", url, headers=headers, params=a.get("query") or None, retry_auth=signer(ctx))


async def send(ctx: ActionContext, a: dict[str, Any]) -> Any:
    """Send a write (POST, PUT, PATCH or DELETE) to a path on the API, with a JSON
    body.
    """
    method = str(a.get("method") or "POST").upper()
    if method not in WRITE_METHODS:
        raise ConnectorError(f"Use one of {', '.join(WRITE_METHODS)}.")
    url = _url(ctx, a.get("path", ""))
    headers = _headers(ctx) | await sign(ctx)
    return await ctx.request(
        method, url, headers=headers, params=a.get("query") or None, json=a.get("body"), retry_auth=signer(ctx)
    )


async def test(ctx: ActionContext) -> str:
    """GET the test path to prove the connection works."""
    path = ctx.get("test_path", "/")
    await get(ctx, {"path": path})
    return f"Reached {ctx.get('base_url')}{path}."


CONNECTOR = Connector(
    type="rest",
    name="REST API",
    vendor="Any",
    description="Call an internal or third-party REST API, limited to the paths you allow.",
    icon="globe",
    docs="docs/connectors/rest-and-mcp.md",
    settings=[
        Setting("base_url", "Base URL", kind="url", placeholder="https://api.example.com/v1"),
        *auth_settings(("oauth2_client_credentials", "bearer", "api_key", "basic", "none")),
        Setting(
            "allowed_paths",
            "Allowed paths",
            kind="list",
            default="/",
            help="Comma-separated path prefixes agents may call, for example /tickets,/customers.",
        ),
        Setting("test_path", "Path for the connection test", required=False, default="/"),
        Setting(
            "extra_headers",
            "Extra headers",
            kind="textarea",
            required=False,
            help="One per line, for example Accept-Language: en.",
        ),
    ],
    actions=[
        Action(
            "get",
            "Read (GET)",
            "GET a path on the API.",
            schema(
                ["path"],
                path=param("string", "Path, for example /customers/42."),
                query=param("object", "Query string parameters."),
            ),
            run=get,
        ),
        Action(
            "send",
            "Change (POST, PUT, PATCH, DELETE)",
            "Send a change to a path on the API.",
            schema(
                ["path"],
                path=param("string", "Path."),
                method=param("string", "HTTP method.", enum=list(WRITE_METHODS)),
                query=param("object", "Query string parameters."),
                body=param("object", "JSON body."),
            ),
            write=True,
            run=send,
        ),
    ],
    test=test,
)
