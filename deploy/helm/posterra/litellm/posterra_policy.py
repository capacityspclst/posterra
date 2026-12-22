"""LiteLLM pre-call hook: ask Posterra's policies before every model call.

Loaded by the gateway from config.yaml (litellm_settings.callbacks:
posterra_policy.proxy_handler_instance). Before a chat or responses call goes to a
model, it sends who is calling, the model alias and the messages to the
Platform API's /internal/policy/check, which runs the built-in checks
(personal data, secrets, jailbreaks) and the live Rego policies. Then it:

- lets the call through unchanged (allow, or a policy in monitor mode);
- replaces detected personal data or secrets in the messages (redact);
- refuses the call with the policies' reasons (deny).

If the Platform API can't be reached within POSTERRA_POLICY_TIMEOUT seconds, the
call goes through when POSTERRA_POLICY_FAIL_OPEN is true (the default) and is
refused otherwise.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

try:
    from fastapi import HTTPException
    from litellm.integrations.custom_logger import CustomLogger
except ImportError:  # unit tests run without LiteLLM
    CustomLogger = object  # type: ignore[assignment,misc]

    class HTTPException(Exception):  # type: ignore[no-redef]
        """Stands in for FastAPI's HTTPException in tests."""

        def __init__(self, status_code: int, detail: Any = None):
            super().__init__(detail)
            self.status_code, self.detail = status_code, detail


log = logging.getLogger("posterra.policy")

URL = (
    os.environ.get("POSTERRA_PLATFORM_URL", "http://posterra-platform-api:8080").rstrip("/")
    + "/internal/policy/check"
)
TOKEN = os.environ.get("POSTERRA_INTERNAL_TOKEN", "")
TIMEOUT = float(os.environ.get("POSTERRA_POLICY_TIMEOUT", "3"))
FAIL_OPEN = os.environ.get("POSTERRA_POLICY_FAIL_OPEN", "true").lower() == "true"
CHECKED = {
    "completion",
    "acompletion",
    "text_completion",
    "atext_completion",
    "responses",
    "aresponses",
    "anthropic_messages",
}


def _get(obj: Any, name: str) -> Any:
    """A field from a dict or an object."""
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def request_body(
    user_api_key_dict: Any, data: dict[str, Any], call_type: str
) -> dict[str, Any] | None:
    """What the Platform API needs to decide, or None if there's nothing to check."""
    if call_type not in CHECKED:
        return None
    messages = data.get("messages")
    if messages is None and isinstance(data.get("input"), str):
        messages = [{"role": "user", "content": data["input"]}]
    if not isinstance(messages, list) or not messages:
        return None
    key_meta = _get(user_api_key_dict, "metadata") or {}
    meta = data.get("metadata") or {}
    requester = meta.get("requester_metadata") or {}
    team = str(_get(user_api_key_dict, "team_id") or "")
    workspace = (
        key_meta.get("posterra_workspace")
        or key_meta.get("workspace")
        or _get(user_api_key_dict, "team_alias")
        or ""
    )
    if not workspace and team.startswith("ws-"):
        workspace = team[3:]
    user = (
        _get(user_api_key_dict, "user_id")
        or _get(user_api_key_dict, "end_user_id")
        or data.get("user")
        or requester.get("posterra_user")
        or ""
    )
    if user in ("default_user_id", "litellm-proxy-admin"):
        user = ""
    return {
        "point": "gateway",
        "user": str(user),
        "key": str(_get(user_api_key_dict, "key_alias") or requester.get("posterra_key_alias") or ""),
        "workspace": str(workspace),
        "agent": str(key_meta.get("agent") or ""),
        "model": str(data.get("model") or ""),
        "call_type": call_type,
        "messages": messages,
    }


def apply(data: dict[str, Any], verdict: dict[str, Any]) -> dict[str, Any]:
    """Change the request as the policies decided, or refuse it."""
    action = verdict.get("action", "allow")
    if action == "deny":
        reasons = "; ".join(verdict.get("reasons") or []) or "a Posterra policy"
        raise HTTPException(
            status_code=400,
            detail={"error": f"Blocked by Posterra policy: {reasons}", "type": "posterra_policy"},
        )
    if action == "redact" and isinstance(verdict.get("messages"), list):
        if "messages" in data:
            data["messages"] = verdict["messages"]
        elif isinstance(data.get("input"), str) and verdict["messages"]:
            data["input"] = verdict["messages"][0].get("content", data["input"])
    return data


class PosterraPolicy(CustomLogger):
    """A LiteLLM hook that asks Posterra's policies about every call before it goes to
    a model.
    """

    def __init__(self) -> None:
        super().__init__()
        self.client: httpx.AsyncClient | None = None

    async def async_pre_call_hook(
        self, user_api_key_dict: Any, cache: Any, data: dict[str, Any], call_type: str
    ) -> Any:
        """Check a call with Posterra and deny it, redact it or let it through. When
        the check can't be reached, the call goes through if POSTERRA_POLICY_FAIL_OPEN
        is true (the default) and gets a 503 if not.
        """
        body = request_body(user_api_key_dict, data, call_type)
        if body is None:
            return data
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=TIMEOUT)
        try:
            r = await self.client.post(URL, json=body, headers={"X-Posterra-Internal-Token": TOKEN})
            r.raise_for_status()
            verdict = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            if FAIL_OPEN:
                log.warning(
                    "policy check unavailable (%s); letting the call through",
                    exc.__class__.__name__,
                )
                return data
            raise HTTPException(
                status_code=503,
                detail={
                    "error": "Posterra's policy check is unavailable. Try again shortly.",
                    "type": "posterra_policy",
                },
            ) from exc
        return apply(data, verdict)


proxy_handler_instance = PosterraPolicy()
