"""Posterra single sign-in for Langflow (Posterra Studio).

Langflow 1.13 can trust an identity issued by an upstream proxy
(LANGFLOW_EXTERNAL_AUTH_*), map it to a local user and create that user on
first sign-in. oauth2-proxy signs the person in with Keycloak and forwards the
Keycloak access token in X-Forwarded-Access-Token. This resolver checks that
token and returns its claims, so Studio shows no second login.

Why a custom resolver instead of Langflow's built-in JWKS check: the built-in
check only accepts an https JWKS URL (or localhost), and inside the cluster
Keycloak is reached over plain http on its Service name. The signature, issuer,
audience, expiry and group checks are the same, plus one more: the person must
be in one of the Posterra groups allowed into Studio.

Settings (environment):
  POSTERRA_OIDC_JWKS_URL        Keycloak certs endpoint (in-cluster URL)
  POSTERRA_OIDC_ISSUER          public issuer URL (what tokens carry in "iss")
  POSTERRA_OIDC_AUDIENCE        expected "aud" (the oauth2-proxy client id)
  POSTERRA_STUDIO_ALLOWED_GROUPS  comma-separated Keycloak groups allowed into Studio
"""

from __future__ import annotations

import os
import time
from typing import Any

import httpx
import jwt

_CACHE_TTL = 300
_MIN_REFRESH = 30
_jwks: dict[str, Any] = {"keys": [], "fetched": 0.0}


try:  # Langflow only treats its own error type as "credential rejected".
    from langflow.services.auth.exceptions import InvalidTokenError as _Base
except ImportError:  # unit tests outside Langflow
    _Base = Exception


class PosterraAuthError(_Base):
    """Raised when the forwarded token is not acceptable."""


def _setting(name: str) -> str:
    """A required environment variable. Raises PosterraAuthError when it isn't set."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise PosterraAuthError(f"{name} is not set")
    return value


def _allowed_groups() -> set[str]:
    """The Keycloak groups allowed into Studio, from POSTERRA_STUDIO_ALLOWED_GROUPS."""
    raw = os.environ.get("POSTERRA_STUDIO_ALLOWED_GROUPS", "")
    return {g.strip().lstrip("/") for g in raw.split(",") if g.strip()}


async def _fetch_jwks(force: bool = False) -> list[dict[str, Any]]:
    """Keycloak's signing keys, cached for 5 minutes. A forced refresh (for an unknown
    key id) happens at most every 30 seconds.
    """
    now = time.monotonic()
    age = now - _jwks["fetched"]
    if _jwks["keys"] and (age < _CACHE_TTL) and (not force or age < _MIN_REFRESH):
        return _jwks["keys"]
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(_setting("POSTERRA_OIDC_JWKS_URL"))
        response.raise_for_status()
        keys = response.json().get("keys") or []
    _jwks.update(keys=keys, fetched=now)
    return keys


def _find_key(keys: list[dict[str, Any]], kid: str | None) -> dict[str, Any] | None:
    """The signing key with this key id; with no key id, the only signing key if there
    is just one.
    """
    signing = [k for k in keys if k.get("use", "sig") == "sig"]
    if kid:
        return next((k for k in signing if k.get("kid") == kid), None)
    return signing[0] if len(signing) == 1 else None


async def verify(token: str) -> dict[str, Any]:
    """Return the verified claims of a Keycloak access token."""
    header = jwt.get_unverified_header(token)
    kid = header.get("kid")
    key = _find_key(await _fetch_jwks(), kid)
    if key is None:  # key rotation: refetch once
        key = _find_key(await _fetch_jwks(force=True), kid)
    if key is None:
        raise PosterraAuthError("signing key not found")
    alg = key.get("alg") or header.get("alg") or "RS256"
    if alg not in {"RS256", "RS384", "RS512", "PS256", "ES256"}:
        raise PosterraAuthError(f"unsupported algorithm {alg}")
    claims = jwt.decode(
        token,
        jwt.PyJWK.from_dict(key).key,
        algorithms=[alg],
        audience=_setting("POSTERRA_OIDC_AUDIENCE"),
        issuer=_setting("POSTERRA_OIDC_ISSUER"),
        options={"require": ["exp", "iss", "sub"]},
        leeway=30,
    )
    allowed = _allowed_groups()
    if allowed:
        groups = {str(g).lstrip("/") for g in claims.get("groups") or []}
        if not groups & allowed:
            raise PosterraAuthError("user is not in a group allowed into Studio")
    return claims


async def resolve(token: str, auth_settings: Any = None) -> dict[str, Any]:
    """Langflow external-auth resolver entry point (module:attribute)."""
    try:
        return await verify(token)
    except PosterraAuthError:
        raise
    except Exception as exc:  # noqa: BLE001 - never leak details to the client
        raise PosterraAuthError("token validation failed") from exc
