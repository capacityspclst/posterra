"""Users and sign-in: local users, roles and workspaces in Keycloak."""

from __future__ import annotations

import asyncio
import secrets
import string
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import audit
from ..adapters.keycloak import ROLE_GROUPS, IdentityError
from ..auth import Principal, require_admin
from ..deps import adapters

router = APIRouter(prefix="/api", tags=["users"])


def temp_password() -> str:
    """A random 16-character temporary password with at least one upper case letter,
    one lower case letter and one digit. The user changes it at first sign-in.
    """
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(16))
        if any(c.isdigit() for c in pw) and any(c.isupper() for c in pw) and any(c.islower() for c in pw):
            return pw


class UserIn(BaseModel):
    """A new user: Keycloak username, name and email, their role groups (builder by default) and workspaces."""

    username: str = Field(min_length=2, max_length=60, pattern=r"^[a-zA-Z0-9._@-]+$")
    email: str = ""
    first_name: str = ""
    last_name: str = ""
    roles: list[str] = Field(default_factory=lambda: ["posterra-builders"])
    workspaces: list[str] = Field(default_factory=list)


class UserPatch(BaseModel):
    """Changes to a user. Fields left out stay as they are."""

    enabled: bool | None = None
    roles: list[str] | None = None
    workspaces: list[str] | None = None
    email: str | None = None
    first_name: str | None = None
    last_name: str | None = None


class WorkspaceIn(BaseModel):
    """A new workspace: a team, kept as a Keycloak group, with its own keys and budgets."""

    name: str = Field(min_length=2, max_length=60, pattern=r"^[a-zA-Z0-9 ._-]+$")


async def _group_index() -> tuple[dict[str, str], dict[str, str]]:
    """(role group name -> id, workspace name -> id)"""
    kc = adapters().identity
    groups = await kc.groups()
    roles = {g["name"]: g["id"] for g in groups if g["name"] in ROLE_GROUPS}
    workspaces = {g["name"]: g["id"] for g in await kc.workspaces()}
    return roles, workspaces


def _wrap(exc: IdentityError) -> HTTPException:
    """Turn a Keycloak error into a 502 the console can show."""
    return HTTPException(502, f"Keycloak did not accept the change: {exc}")


@router.get("/users")
async def list_users(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Every Keycloak user with their roles and workspaces, plus the workspace list,
    for the Users page (admins only).
    """
    kc = adapters().identity
    try:
        users = await kc.users()
        memberships = await asyncio.gather(*(kc.user_groups(u["id"]) for u in users))
        _, workspaces = await _group_index()
    except IdentityError as exc:
        raise _wrap(exc) from exc
    out = []
    for u, groups in zip(users, memberships, strict=True):
        names = [g["name"] for g in groups]
        paths = [g.get("path", "") for g in groups]
        out.append(
            {
                "id": u["id"],
                "username": u["username"],
                "email": u.get("email", ""),
                "first_name": u.get("firstName", ""),
                "last_name": u.get("lastName", ""),
                "enabled": u.get("enabled", True),
                "created": u.get("createdTimestamp"),
                "federated": bool(u.get("federationLink")) or bool(u.get("federatedIdentities")),
                "roles": [n for n in names if n in ROLE_GROUPS],
                "workspaces": [p.rsplit("/", 1)[-1] for p in paths if p.startswith("/workspaces/")],
            }
        )
    return {
        "users": sorted(out, key=lambda x: x["username"]),
        "roles": [{"group": k, "label": v} for k, v in ROLE_GROUPS.items()],
        "workspaces": sorted(workspaces),
    }


async def _join(user_id: str, group_id: str, label: str) -> None:
    """Add a user to one group. Keycloak answers 403 when the group would give the
    user a role the Platform API's own service account doesn't hold (it refuses to
    let an account hand out more than it has); say that plainly instead of passing
    on Keycloak's bare "HTTP 403 Forbidden".
    """
    try:
        await adapters().identity.add_to_group(user_id, group_id)
    except IdentityError as exc:
        if exc.status == 403:
            raise IdentityError(
                f"Keycloak would not let Posterra give this user {label}. The group carries a "
                "Keycloak admin role that Posterra's own service account does not hold, so Keycloak "
                "refuses the grant. Upgrade Posterra (the group's roles are corrected on upgrade) "
                "or keep keycloak.adminConsole.roles to the roles Posterra holds.",
                403,
            ) from exc
        raise


async def _sync_groups(user_id: str, roles: list[str] | None, workspaces: list[str] | None) -> None:
    """Make the user's Keycloak role and workspace groups match these lists. None
    leaves that kind of group alone; unknown names are refused with a 400.
    """
    kc = adapters().identity
    role_ids, ws_ids = await _group_index()
    current = await kc.user_groups(user_id)
    if roles is not None:
        bad = [r for r in roles if r not in role_ids]
        if bad:
            raise HTTPException(400, f"Unknown role: {', '.join(bad)}")
        have = {g["name"] for g in current if g["name"] in ROLE_GROUPS}
        for r in set(roles) - have:
            await _join(user_id, role_ids[r], ROLE_GROUPS[r])
        for r in have - set(roles):
            await kc.remove_from_group(user_id, role_ids[r])
    if workspaces is not None:
        bad = [w for w in workspaces if w not in ws_ids]
        if bad:
            raise HTTPException(400, f"Unknown workspace: {', '.join(bad)}")
        have = {g["path"].rsplit("/", 1)[-1] for g in current if g.get("path", "").startswith("/workspaces/")}
        for w in set(workspaces) - have:
            await _join(user_id, ws_ids[w], f"the {w} workspace")
        for w in have - set(workspaces):
            await kc.remove_from_group(user_id, ws_ids[w])


@router.post("/users")
async def create_user(body: UserIn, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Create a user in Keycloak with a temporary password, put them in their groups
    and return the password once. All or nothing: if a group can't be set, the user
    is deleted again. Audited.
    """
    password = temp_password()
    kc = adapters().identity
    try:
        user_id = await kc.create_user(body.username, body.email, body.first_name, body.last_name, password)
    except IdentityError as exc:
        await audit.record(who.username, "users.create", body.username, body.model_dump(), "failed")
        raise _wrap(exc) from exc
    try:
        await _sync_groups(user_id, body.roles, body.workspaces)
    except (IdentityError, HTTPException) as exc:
        # All or nothing: a user left without their roles can't be used (the
        # temporary password was never shown) and blocks adding them again.
        try:
            await kc.delete_user(user_id)
        except IdentityError:
            pass  # the original error is the one to show
        await audit.record(who.username, "users.create", body.username, body.model_dump(), "failed")
        if isinstance(exc, HTTPException):
            raise
        raise _wrap(exc) from exc
    await audit.record(who.username, "users.create", body.username, body.model_dump())
    return {"id": user_id, "temporary_password": password}


@router.patch("/users/{user_id}")
async def update_user(user_id: str, body: UserPatch, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Change a user's details, groups or whether they can sign in. Admins can't turn
    off their own account or remove their own platform admin role. Audited.
    """
    kc = adapters().identity
    try:
        user = await kc.user(user_id)
        if body.enabled is False and user["username"] == who.username:
            raise HTTPException(400, "You cannot turn off your own account.")
        if body.roles is not None and user["username"] == who.username and "posterra-platform-admins" not in body.roles:
            raise HTTPException(400, "You cannot remove your own platform admin role.")
        fields = {
            k: v
            for k, v in {
                "enabled": body.enabled,
                "email": body.email,
                "firstName": body.first_name,
                "lastName": body.last_name,
            }.items()
            if v is not None
        }
        if fields:
            await kc.update_user(user_id, fields)
        await _sync_groups(user_id, body.roles, body.workspaces)
    except IdentityError as exc:
        await audit.record(who.username, "users.update", user_id, body.model_dump(exclude_none=True), "failed")
        raise _wrap(exc) from exc
    await audit.record(who.username, "users.update", user["username"], body.model_dump(exclude_none=True))
    return {"updated": user_id}


@router.post("/users/{user_id}/reset-password")
async def reset_password(user_id: str, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Give a user a new temporary password, returned once; they must change it at next sign-in. Audited."""
    password = temp_password()
    try:
        user = await adapters().identity.user(user_id)
        await adapters().identity.reset_password(user_id, password, temporary=True)
    except IdentityError as exc:
        raise _wrap(exc) from exc
    await audit.record(who.username, "users.reset_password", user["username"])
    return {"temporary_password": password}


@router.delete("/users/{user_id}")
async def delete_user(user_id: str, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Delete a user from Keycloak. Admins can't delete their own account. Audited."""
    try:
        user = await adapters().identity.user(user_id)
        if user["username"] == who.username:
            raise HTTPException(400, "You cannot delete your own account.")
        await adapters().identity.delete_user(user_id)
    except IdentityError as exc:
        raise _wrap(exc) from exc
    await audit.record(who.username, "users.delete", user["username"])
    return {"deleted": user_id}


@router.post("/workspaces")
async def create_workspace(body: WorkspaceIn, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Create a workspace group in Keycloak. Audited."""
    try:
        gid = await adapters().identity.create_workspace(body.name.strip())
    except IdentityError as exc:
        raise _wrap(exc) from exc
    await audit.record(who.username, "workspaces.create", body.name)
    return {"id": gid, "name": body.name}


@router.delete("/workspaces/{name}")
async def delete_workspace(name: str, who: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Delete an empty workspace group (409 while it still has members). Audited."""
    _, ws = await _group_index()
    if name not in ws:
        raise HTTPException(404, "No such workspace.")
    try:
        if await adapters().identity.group_members(ws[name]):
            raise HTTPException(409, "Move this workspace's members out first.")
        await adapters().identity.delete_group(ws[name])
    except IdentityError as exc:
        raise _wrap(exc) from exc
    await audit.record(who.username, "workspaces.delete", name)
    return {"deleted": name}
