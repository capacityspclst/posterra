"""LiteLLM callback: send every model call to Posterra's prompt record store.

Loaded by the gateway from config.yaml (litellm_settings.callbacks:
posterra_prompt_record.proxy_handler_instance). It copies each completed or
failed call (prompt, response, key, user, agent, workspace, model) into a
queue, and a background task posts batches to the Platform API's
/internal/prompt-records endpoint. It never blocks or fails a request: if the
Platform API is down it retries with backoff and keeps up to
POSTERRA_RECORD_QUEUE_MAX calls in memory, logging loudly if it has to drop any.

Embedding calls are skipped unless POSTERRA_RECORD_EMBEDDINGS=true (they carry
document chunks being indexed, not conversations, and are high volume).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import UTC, datetime
from typing import Any

import httpx

try:
    from litellm.integrations.custom_logger import CustomLogger
except ImportError:  # unit tests run without LiteLLM
    CustomLogger = object  # type: ignore[assignment,misc]

log = logging.getLogger("posterra.prompt_record")

URL = os.environ.get("POSTERRA_PLATFORM_URL", "http://posterra-platform-api:8080").rstrip("/") + "/internal/prompt-records"
TOKEN = os.environ.get("POSTERRA_INTERNAL_TOKEN", "")
QUEUE_MAX = int(os.environ.get("POSTERRA_RECORD_QUEUE_MAX", "20000"))
BATCH = 100
RECORD_EMBEDDINGS = os.environ.get("POSTERRA_RECORD_EMBEDDINGS", "false").lower() == "true"
SKIP_CALL_TYPES = {"aembedding", "embedding", "amoderation", "moderation", "aimage_generation", "image_generation"}


def _iso(value: Any) -> str | None:
    """An ISO time from a datetime or a Unix timestamp, in UTC; other values as text."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    try:
        return datetime.fromtimestamp(float(value), UTC).isoformat()
    except (TypeError, ValueError, OSError):
        return str(value)


def _response_text(slo: dict[str, Any], response_obj: Any) -> Any:
    """The model's answer: each choice's message content with any tool calls as JSON,
    or the output of a Responses API call.
    """
    resp = slo.get("response")
    if isinstance(resp, dict):
        choices = resp.get("choices") or []
        parts = []
        for c in choices:
            msg = (c or {}).get("message") or {}
            text = msg.get("content") or ""
            if msg.get("tool_calls"):
                # JSON, not Python repr, so exports and searches see the real call.
                calls = json.dumps(msg["tool_calls"], default=str, ensure_ascii=False)
                text = (str(text) + "\n" + calls).strip()
            parts.append(str(text))
        if parts:
            return "\n\n".join(parts)
        if resp.get("output") is not None:  # Responses API
            return resp.get("output")
    return resp


def normalize(kwargs: dict[str, Any], response_obj: Any, start_time: Any, end_time: Any, failed: bool) -> dict | None:
    """One gateway call as a prompt record for Posterra, or None when it isn't
    recorded: embeddings (unless POSTERRA_RECORD_EMBEDDINGS is on), moderation and image
    calls, and Posterra's own shadow-test replays and judge calls.
    """
    slo = kwargs.get("standard_logging_object") or {}
    call_type = str(slo.get("call_type") or kwargs.get("call_type") or "")
    if call_type in SKIP_CALL_TYPES and not (RECORD_EMBEDDINGS and "embedding" in call_type):
        return None
    meta = slo.get("metadata") or {}
    params_meta = (kwargs.get("litellm_params") or {}).get("metadata") or {}
    key_meta = params_meta.get("user_api_key_metadata") or meta.get("user_api_key_metadata") or {}
    requester = meta.get("requester_metadata") or params_meta.get("requester_metadata") or {}
    # Posterra's own shadow-test replays and judge calls (docs/savings.md) are not usage.
    tags = slo.get("request_tags") or params_meta.get("tags") or []
    if requester.get("posterra_shadow") or params_meta.get("posterra_shadow") or "posterra-shadow" in tags:
        return None
    team = str(meta.get("user_api_key_team_id") or "")
    workspace = key_meta.get("posterra_workspace") or key_meta.get("workspace") or meta.get("user_api_key_team_alias") or ""
    if not workspace and team.startswith("ws-"):
        workspace = team[3:]
    owner_type = key_meta.get("posterra_owner_type") or ("agent" if key_meta.get("posterra_agent_id") else "")
    user = (
        meta.get("user_api_key_user_id")
        or meta.get("user_api_key_end_user_id")
        or slo.get("end_user")
        or requester.get("posterra_user")
        or ""
    )
    if user in ("default_user_id", "litellm-proxy-admin"):
        user = ""
    return {
        "request_id": slo.get("id") or kwargs.get("litellm_call_id") or "",
        "call_type": call_type,
        "status": "failed" if failed or slo.get("status") == "failure" else "ok",
        "started_at": _iso(slo.get("startTime") or start_time),
        "ended_at": _iso(slo.get("endTime") or end_time),
        "user": user,
        "key_alias": meta.get("user_api_key_alias") or requester.get("posterra_key_alias") or "",
        "key_hash": meta.get("user_api_key_hash") or "",
        "posterra_key_id": key_meta.get("posterra_key_id") or "",
        "key_owner_type": owner_type,
        "agent_id": key_meta.get("posterra_agent_id") or requester.get("posterra_flow_id") or "",
        "agent_name": key_meta.get("agent") or "",
        "workspace": workspace,
        "session_id": requester.get("session_id") or "",
        "model_alias": slo.get("model_group") or kwargs.get("model") or "",
        "model": slo.get("model") or "",
        "provider": slo.get("custom_llm_provider") or "",
        "prompt": slo.get("messages") if slo.get("messages") is not None else kwargs.get("messages"),
        "response": None if failed else _response_text(slo, response_obj),
        "prompt_tokens": slo.get("prompt_tokens") or 0,
        "completion_tokens": slo.get("completion_tokens") or 0,
        "cost": slo.get("response_cost") or 0,
        "error": str(slo.get("error_str") or kwargs.get("exception") or "")[:4000] if failed else "",
        "meta": {
            "tags": slo.get("request_tags") or [],
            "team_id": team,
            "api_base": slo.get("api_base") or "",
            "stream": bool(slo.get("stream")),
            "trace_id": slo.get("trace_id") or "",
        },
    }


class PosterraPromptRecord(CustomLogger):
    """A LiteLLM callback that sends every recorded call to the Platform API in the
    background, so recording never slows or breaks a request.
    """

    def __init__(self) -> None:
        super().__init__()
        self.queue: asyncio.Queue[dict[str, Any]] | None = None
        self.task: asyncio.Task[None] | None = None
        self.dropped = 0

    def _enqueue(self, item: dict[str, Any] | None) -> None:
        """Queue a record and start the sender if it isn't running. Drops the record,
        and logs it, when the queue is full.
        """
        if item is None:
            return
        if self.queue is None:
            self.queue = asyncio.Queue()
        if self.task is None or self.task.done():
            self.task = asyncio.get_running_loop().create_task(self._flush_forever())
        if self.queue.qsize() >= QUEUE_MAX:
            self.queue.get_nowait()
            self.dropped += 1
            log.error("Posterra prompt record queue is full: dropped %s records so far", self.dropped)
        self.queue.put_nowait(item)

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):  # noqa: ANN001
        """Record a call that worked."""
        try:
            self._enqueue(normalize(kwargs, response_obj, start_time, end_time, failed=False))
        except Exception:  # noqa: BLE001 - never break a request
            log.exception("could not record a model call for Posterra")

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):  # noqa: ANN001
        """Record a call that failed."""
        try:
            self._enqueue(normalize(kwargs, response_obj, start_time, end_time, failed=True))
        except Exception:  # noqa: BLE001
            log.exception("could not record a failed model call for Posterra")

    async def _flush_forever(self) -> None:
        """Send queued records in batches of up to 100. Retries with backoff up to a
        minute while the API is down or busy; a batch the API rejects as malformed
        is dropped so it can't block the rest.
        """
        assert self.queue is not None
        delay = 1.0
        async with httpx.AsyncClient(timeout=30, headers={"X-Posterra-Internal-Token": TOKEN}) as client:
            while True:
                batch = [await self.queue.get()]
                while len(batch) < BATCH and not self.queue.empty():
                    batch.append(self.queue.get_nowait())
                while True:
                    try:
                        r = await client.post(URL, json={"records": batch})
                        if r.status_code < 300:
                            delay = 1.0
                            break
                        if 400 <= r.status_code < 500 and r.status_code not in (401, 403, 408, 429):
                            # Retrying a malformed batch would block every record behind it.
                            log.error("Posterra rejected %s prompt records: %s %s", len(batch), r.status_code, r.text[:300])
                            break
                        log.warning("Posterra refused %s prompt records: %s %s", len(batch), r.status_code, r.text[:200])
                    except httpx.HTTPError as exc:
                        log.warning("Posterra Platform API unreachable (%s); retrying %s records", exc, len(batch))
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 60.0)


proxy_handler_instance = PosterraPromptRecord()
