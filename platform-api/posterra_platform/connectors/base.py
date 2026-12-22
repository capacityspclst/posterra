"""The connector model.

A *connector* is a kind of system (Microsoft Graph, ServiceNow, ...). It
declares the settings an admin fills in, how it signs in, and a list of typed
*actions*, each one either a read or a write.

A *connection* (db.Connection) is one configured instance of a connector:
its settings, its encrypted credentials and the admin's rules (which actions
are on, whether writes are allowed, which workspaces may use it).

Actions only run inside the Connector Hub (hub.py), which checks those rules
and records every call.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

# Secret settings may point at a mounted Kubernetes Secret instead of holding
# the value: "${secret:servicenow-password}" reads
# <secret_dir>/servicenow-password (enterprise: synced from Key Vault).
SECRET_REF_PREFIX = "${secret:"
MAX_RESULT_CHARS = 24_000


class ConnectorError(RuntimeError):
    """A problem the admin or builder can act on, phrased for them."""

    # 400 by default (bad input or settings); 502 when a system can't be
    # reached; otherwise the status the system answered with.
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Setting:
    """One field on the connection form."""

    name: str
    label: str
    help: str = ""
    secret: bool = False
    required: bool = True
    default: str = ""
    placeholder: str = ""
    # text | url | select | textarea | list
    kind: str = "text"
    options: tuple[str, ...] = ()
    # Show only when another setting has one of these values: ("auth", ("basic",))
    when: tuple[str, tuple[str, ...]] | None = None

    def public(self) -> dict[str, Any]:
        """The field as the console's connection form needs it."""
        out = {
            "name": self.name,
            "label": self.label,
            "help": self.help,
            "secret": self.secret,
            "required": self.required,
            "default": self.default,
            "placeholder": self.placeholder,
            "kind": self.kind,
            "options": list(self.options),
        }
        if self.when:
            out["when"] = {"setting": self.when[0], "values": list(self.when[1])}
        return out


@dataclass(frozen=True)
class Action:
    """Something an agent can do through a connection."""

    name: str
    title: str
    description: str
    # JSON Schema (type: object) for the arguments
    params: dict[str, Any]
    write: bool = False
    run: Callable[[ActionContext, dict[str, Any]], Awaitable[Any]] | None = None

    def public(self) -> dict[str, Any]:
        """The action as the console and agents see it."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "params": self.params,
            "write": self.write,
        }


@dataclass
class Connector:
    """A kind of system Posterra can connect to."""

    type: str
    name: str
    vendor: str
    description: str
    icon: str
    settings: list[Setting]
    actions: list[Action]
    # Proves the connection works (signs in and makes one harmless read).
    test: Callable[[ActionContext], Awaitable[str]] | None = None
    # Connectors whose actions are discovered from the remote system (MCP).
    dynamic: bool = False
    docs: str = ""

    def action(self, name: str) -> Action | None:
        """The action with this name, or None."""
        return next((a for a in self.actions if a.name == name), None)

    def public(self) -> dict[str, Any]:
        """The connector, with its settings and actions, as the console shows it."""
        return {
            "type": self.type,
            "name": self.name,
            "vendor": self.vendor,
            "description": self.description,
            "icon": self.icon,
            "settings": [s.public() for s in self.settings],
            "actions": [a.public() for a in self.actions],
            "dynamic": self.dynamic,
            "docs": self.docs,
        }


def param(kind: str, description: str, **extra: Any) -> dict[str, Any]:
    """A JSON Schema property for an action parameter."""
    return {"type": kind, "description": description, **extra}


def schema(required: list[str] | None = None, **props: dict[str, Any]) -> dict[str, Any]:
    """A JSON Schema object for an action's parameters, with no other properties
    allowed.
    """
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


# --------------------------------------------------------------------- auth
_TOKENS: dict[str, tuple[str, float, dict[str, Any]]] = {}


def forget_tokens(prefix: str) -> None:
    """Drop the cached access tokens whose key starts with this prefix, for example
    when a connection changes.
    """
    for k in [k for k in _TOKENS if k.startswith(prefix)]:
        _TOKENS.pop(k, None)


@dataclass
class ActionContext:
    """What an action needs: settings, credentials and an HTTP client that
    signs requests the way this connection is configured to."""

    connection_id: str
    config: dict[str, Any]
    secrets: dict[str, str]
    client: httpx.AsyncClient
    extra: dict[str, Any] = field(default_factory=dict)

    def get(self, name: str, default: str = "") -> str:
        """A setting, or a secret of the same name, trimmed; the default when neither
        is set.
        """
        v = self.config.get(name)
        if v in (None, ""):
            v = self.secrets.get(name)
        return str(v).strip() if v not in (None, "") else default

    def secret(self, name: str) -> str:
        """A secret, trimmed, or an empty string."""
        return (self.secrets.get(name) or "").strip()

    def require(self, *names: str) -> None:
        """Raise ConnectorError naming any of these settings that aren't filled in."""
        missing = [n for n in names if not self.get(n)]
        if missing:
            raise ConnectorError(f"This connection is missing: {', '.join(missing)}. Ask your admin to finish it.")

    # -------------------------------------------------------- tokens
    async def oauth_token(
        self,
        token_url: str,
        form: dict[str, str],
        cache_key: str,
        basic_auth: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        """Fetch (and cache) an OAuth 2.0 token. Returns the token response,
        which also carries vendor extras such as Salesforce's instance_url."""
        key = f"{self.connection_id}:{cache_key}"
        hit = _TOKENS.get(key)
        if hit and hit[1] - 60 > time.monotonic():
            return hit[2]
        try:
            r = await self.client.post(token_url, data=form, auth=basic_auth, timeout=20)
        except httpx.HTTPError as exc:
            raise ConnectorError(
                f"Couldn't reach the sign-in endpoint {token_url} ({exc.__class__.__name__}).", 502
            ) from exc
        if r.status_code != 200:
            raise ConnectorError(f"Sign-in was refused ({r.status_code}): {_error_text(r)}", r.status_code)
        body = r.json()
        if not body.get("access_token"):
            raise ConnectorError("Sign-in returned no access token.")
        ttl = float(body.get("expires_in") or 1800)
        _TOKENS[key] = (body["access_token"], time.monotonic() + ttl, body)
        return body

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        auth: Any = None,
        retry_auth: Callable[[], Awaitable[dict[str, str]]] | None = None,
        **kw: Any,
    ) -> Any:
        """Make a call and return parsed JSON (or text). Raises ConnectorError
        with the system's own error message."""
        hdrs = {"Accept": "application/json", **self.extra.get("trace_headers", {}), **(headers or {})}
        try:
            r = await self.client.request(method, url, headers=hdrs, auth=auth, timeout=30, **kw)
            if r.status_code == 401 and retry_auth is not None:
                forget_tokens(self.connection_id)
                hdrs.update(await retry_auth())
                r = await self.client.request(method, url, headers=hdrs, auth=auth, timeout=30, **kw)
        except httpx.HTTPError as exc:
            raise ConnectorError(f"Couldn't reach {httpx.URL(url).host} ({exc.__class__.__name__}).", 502) from exc
        if r.status_code >= 400:
            raise ConnectorError(f"{httpx.URL(url).host} answered {r.status_code}: {_error_text(r)}", r.status_code)
        if r.status_code == 204 or not r.content:
            return {"ok": True}
        try:
            return r.json()
        except ValueError:
            return {"text": r.text[:MAX_RESULT_CHARS]}


def _error_text(r: httpx.Response) -> str:
    """The error message from a vendor's response, cut to 300 characters, from whatever
    shape its body has.
    """
    try:
        body = r.json()
    except ValueError:
        return r.text[:300]
    if isinstance(body, list) and body:
        body = body[0]
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("detail") or err)[:300]
        for k in ("error_description", "message", "detail", "error"):
            if body.get(k):
                return str(body[k])[:300]
    return json.dumps(body)[:300]


def resolve_secret(value: str, secret_dir: str) -> str:
    """Read "${secret:name}" references from mounted Secret files."""
    if not (value.startswith(SECRET_REF_PREFIX) and value.endswith("}")):
        return value
    name = value[len(SECRET_REF_PREFIX) : -1].strip()
    if not name or "/" in name or name.startswith("."):
        raise ConnectorError(f"{value} is not a valid secret reference.")
    path = Path(secret_dir) / name
    if not path.is_file():
        raise ConnectorError(f"The secret {name} isn't mounted for the Connector Hub. Ask your admin to add it.")
    return path.read_text().strip()


def trim(result: Any) -> Any:
    """Keep results small enough for a model's context window."""
    text = json.dumps(result, default=str)
    if len(text) <= MAX_RESULT_CHARS:
        return result
    if isinstance(result, dict):
        for key in ("value", "result", "records", "data", "Report_Entry", "items"):
            items = result.get(key)
            if isinstance(items, list) and len(items) > 1:
                keep = dict(result)
                n = len(items)
                while n > 1 and len(json.dumps(keep, default=str)) > MAX_RESULT_CHARS:
                    n = max(1, n // 2)
                    keep[key] = items[:n]
                keep["_posterra_note"] = f"Showing {n} of {len(items)} results. Narrow the search to see the rest."
                return keep
    return {"text": text[:MAX_RESULT_CHARS], "_posterra_note": "The result was cut to fit."}
