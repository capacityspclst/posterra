"""Who is calling.

People reach the Platform API through oauth2-proxy (console and Studio hosts),
which forwards their Keycloak access token in X-Forwarded-Access-Token. The
token is verified here as well, so a request that skips the proxy gets nothing.
Posterra components inside Langflow call internal endpoints with a shared token.
"""

from __future__ import annotations

import asyncio
import hmac
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
from fastapi import Depends, Header, HTTPException, Request, status

from .config import Settings, get_settings

_jwks_lock = asyncio.Lock()
_JWKS_TTL = 300
_jwks_cache: dict[str, Any] = {"keys": [], "at": 0.0}

TOKEN_HEADER = "X-Forwarded-Access-Token"
# Keycloak signs access tokens with an asymmetric key; never accept anything else.
_ALGS = frozenset({"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384"})


@dataclass(frozen=True)
class Principal:
    """The signed-in person: Keycloak subject, username, email and name, their roles
    and groups (role groups and workspaces/...), and the token they signed in with.
    """

    sub: str
    username: str
    email: str = ""
    name: str = ""
    roles: frozenset[str] = field(default_factory=frozenset)
    groups: frozenset[str] = field(default_factory=frozenset)
    token: str = ""

    def has(self, role: str) -> bool:
        """True when they have this role."""
        return role in self.roles


async def _jwks(settings: Settings, force: bool = False) -> list[dict[str, Any]]:
    """Keycloak's signing keys, cached for five minutes. force refetches (at most every
    30 seconds) for a key id not seen yet; after a failed fetch, retries wait a
    little.
    """
    async with _jwks_lock:
        age = time.monotonic() - _jwks_cache["at"]
        if _jwks_cache["keys"] and age < _JWKS_TTL and not (force and age > 30):
            return _jwks_cache["keys"]
        if time.monotonic() < _jwks_cache.get("retry_at", 0):
            raise ValueError("signing keys temporarily unavailable")
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(settings.oidc_jwks_url)
                r.raise_for_status()
                keys = r.json()["keys"]
                if not isinstance(keys, list) or not keys:
                    raise ValueError("no signing keys returned")
        except (httpx.HTTPError, KeyError, ValueError):
            _jwks_cache["retry_at"] = time.monotonic() + 3
            raise
        _jwks_cache.update(keys=keys, at=time.monotonic(), retry_at=0)
        return _jwks_cache["keys"]


def _pick(keys: list[dict[str, Any]], kid: str | None) -> dict[str, Any] | None:
    """The signing key with this key id; without a key id, the only signing key if
    there is just one.
    """
    sig = [k for k in keys if k.get("use", "sig") == "sig"]
    if kid:
        return next((k for k in sig if k.get("kid") == kid), None)
    return sig[0] if len(sig) == 1 else None


async def verify_token(token: str, settings: Settings) -> dict[str, Any]:
    """The claims of a valid sign-in token: signed by Keycloak with an asymmetric
    algorithm, for this audience and issuer, and not expired. Signature checks are
    skipped only with auth_insecure_dev, for local tests.
    """
    if settings.auth_insecure_dev:
        return jwt.decode(token, options={"verify_signature": False})
    header = jwt.get_unverified_header(token)
    key = _pick(await _jwks(settings), header.get("kid")) or _pick(await _jwks(settings, force=True), header.get("kid"))
    if key is None:
        raise ValueError("signing key not found")
    alg = key.get("alg") or header.get("alg") or "RS256"
    if alg not in _ALGS or key.get("kty") not in ("RSA", "EC"):
        raise ValueError(f"unsupported signing algorithm {alg}")
    return jwt.decode(
        token,
        jwt.PyJWK.from_dict(key).key,
        algorithms=[alg],
        audience=settings.oidc_audience,
        issuer=settings.oidc_issuer,
        options={"require": ["exp", "iss", "sub"]},
        leeway=30,
    )


def principal_from_claims(claims: dict[str, Any], token: str = "") -> Principal:
    """A Principal from token claims: roles from roles and realm_access, groups from
    groups and Posterra's workspace group paths.
    """
    roles = set(claims.get("roles") or [])
    roles |= set((claims.get("realm_access") or {}).get("roles") or [])
    groups = {str(group).lstrip("/") for group in claims.get("groups") or []}
    groups.update(
        path
        for group in claims.get("posterra_group_paths") or []
        if (path := str(group).lstrip("/")).startswith("workspaces/")
    )
    return Principal(
        sub=str(claims["sub"]),
        username=str(claims.get("preferred_username") or claims.get("email") or claims["sub"]),
        email=str(claims.get("email") or ""),
        name=str(claims.get("name") or ""),
        roles=frozenset(roles),
        groups=frozenset(groups),
        token=token,
    )


async def current_principal(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Principal:
    """The signed-in person, from the token oauth2-proxy forwards or a bearer token;
    401 when there is none or it isn't valid.
    """
    raw = request.headers.get(TOKEN_HEADER) or ""
    if not raw:
        auth = request.headers.get("Authorization") or ""
        raw = auth[7:] if auth.lower().startswith("bearer ") else ""
    if not raw:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in through Posterra to use this.")
    try:
        claims = await verify_token(raw.strip(), settings)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your sign-in has expired. Reload the page.") from exc
    return principal_from_claims(claims, raw.strip())


async def require_admin(
    who: Principal = Depends(current_principal), settings: Settings = Depends(get_settings)
) -> Principal:
    """Only platform admins."""
    if not who.has(settings.admin_role):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only platform admins can do this.")
    return who


async def require_builder(
    who: Principal = Depends(current_principal), settings: Settings = Depends(get_settings)
) -> Principal:
    """Only builders and platform admins."""
    if not (who.has(settings.builder_role) or who.has(settings.admin_role)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only builders can publish agents.")
    return who


def is_reviewer(who: Principal, settings: Settings) -> bool:
    """True for reviewers and platform admins."""
    return who.has(settings.reviewer_role) or who.has(settings.admin_role)


async def require_reviewer(
    who: Principal = Depends(current_principal), settings: Settings = Depends(get_settings)
) -> Principal:
    """Only reviewers and platform admins."""
    if not is_reviewer(who, settings):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only reviewers and platform admins can review agents.")
    return who


async def require_internal(
    x_posterra_internal_token: str = Header(default=""), settings: Settings = Depends(get_settings)
) -> None:
    """Only Posterra's own services, with the internal token (compared in constant
    time).
    """
    if not settings.internal_token or not hmac.compare_digest(x_posterra_internal_token, settings.internal_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "internal token required")


def is_compliance(who: Principal, settings: Settings) -> bool:
    """True for the roles that may use legal discovery."""
    return any(who.has(r) for r in settings.discovery_roles)


async def require_compliance(
    request: Request, who: Principal = Depends(current_principal), settings: Settings = Depends(get_settings)
) -> Principal:
    """Legal discovery: only the dedicated compliance role(s). Platform admin
    alone is not enough. Refusals are audited too."""
    if not settings.discovery_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Legal discovery is turned off.")
    if not is_compliance(who, settings):
        from .audit import record

        await record(who.username, "discovery.denied", request.url.path, {"method": request.method}, outcome="failed")
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only compliance officers can use legal discovery.")
    return who
