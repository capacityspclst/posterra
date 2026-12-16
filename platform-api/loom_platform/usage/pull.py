"""Read organisation usage and cost from providers' admin APIs.

This is how Posterra sees model API keys bought outside it: the provider reports
every key's use, not only the traffic that went through the gateway.

- OpenAI: GET /v1/organization/usage/completions (tokens and requests by day,
  model and API key) and GET /v1/organization/costs (billed USD by day and
  line item), with an organisation admin key.
- Anthropic: GET /v1/organizations/usage_report/messages (tokens by day, model
  and API key) and GET /v1/organizations/cost_report (billed amounts by day and
  description, in cents), with an Admin API key.

Cost rows carry the money and token rows carry the volume, so neither is
counted twice.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

MAX_PAGES = 20
_transport: httpx.AsyncBaseTransport | None = None

DEFAULT_URLS = {"openai": "https://api.openai.com", "anthropic": "https://api.anthropic.com"}


class PullError(RuntimeError):
    """Reading a provider's usage failed, with a message to show the admin."""


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Tests route provider calls to fakes."""
    global _transport
    _transport = transport


async def _pages(
    client: httpx.AsyncClient, url: str, params: list[tuple[str, Any]], headers: dict[str, str]
) -> list[dict[str, Any]]:
    """Every bucket from a paged usage or cost endpoint, up to MAX_PAGES pages. Network
    errors, a refused key and other failures raise PullError.
    """
    buckets: list[dict[str, Any]] = []
    page = None
    for _ in range(MAX_PAGES):
        q = params + ([("page", page)] if page else [])
        try:
            r = await client.get(url, params=q, headers=headers, timeout=30)
        except httpx.HTTPError as exc:
            raise PullError(f"Couldn't reach {httpx.URL(url).host} ({exc.__class__.__name__}).") from exc
        if r.status_code in (401, 403):
            raise PullError(f"{httpx.URL(url).host} refused the key ({r.status_code}). Use an organisation admin key.")
        if r.status_code >= 400:
            raise PullError(f"{httpx.URL(url).host} answered {r.status_code}: {r.text[:200]}")
        body = r.json()
        buckets += body.get("data") or []
        page = body.get("next_page")
        if not body.get("has_more") or not page:
            break
    return buckets


def _day_of(value: Any) -> str:
    """YYYY-MM-DD from a Unix timestamp or an ISO string."""
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, UTC).strftime("%Y-%m-%d")
    return str(value or "")[:10]


async def _openai(base: str, key: str, start: datetime, client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """OpenAI usage since the start date: tokens and requests by day, model and key,
    then billed cost by day and line item.
    """
    headers = {"Authorization": f"Bearer {key}"}
    since = int(start.timestamp())
    rows: list[dict[str, Any]] = []
    usage = await _pages(
        client,
        f"{base}/v1/organization/usage/completions",
        [
            ("start_time", since),
            ("bucket_width", "1d"),
            ("group_by", "model"),
            ("group_by", "api_key_id"),
            ("limit", 31),
        ],
        headers,
    )
    for b in usage:
        day = _day_of(b.get("start_time"))
        for r in b.get("results") or []:
            rows.append(
                {
                    "day": day,
                    "provider": "openai",
                    "model": r.get("model") or "",
                    "principal": r.get("api_key_id") or "",
                    "kind": "usage",
                    "requests": int(r.get("num_model_requests") or 0),
                    "input_tokens": int(r.get("input_tokens") or 0),
                    "output_tokens": int(r.get("output_tokens") or 0),
                    "cost_usd": 0.0,
                    "cost_known": False,
                }
            )
    costs = await _pages(
        client,
        f"{base}/v1/organization/costs",
        [("start_time", since), ("bucket_width", "1d"), ("group_by", "line_item"), ("limit", 31)],
        headers,
    )
    for b in costs:
        day = _day_of(b.get("start_time"))
        for r in b.get("results") or []:
            amount = r.get("amount") or {}
            if str(amount.get("currency") or "usd").lower() != "usd":
                continue
            rows.append(_cost_row(day, "openai", r.get("line_item") or "", float(amount.get("value") or 0)))
    return rows


async def _anthropic(base: str, key: str, start: datetime, client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """Anthropic usage since the start date: tokens by day, model and key, then billed
    cost by day and description.
    """
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    since = start.strftime("%Y-%m-%dT00:00:00Z")
    rows: list[dict[str, Any]] = []
    usage = await _pages(
        client,
        f"{base}/v1/organizations/usage_report/messages",
        [
            ("starting_at", since),
            ("bucket_width", "1d"),
            ("group_by[]", "model"),
            ("group_by[]", "api_key_id"),
            ("limit", 31),
        ],
        headers,
    )
    for b in usage:
        day = _day_of(b.get("starting_at"))
        for r in b.get("results") or []:
            cache = r.get("cache_creation") or {}
            input_tokens = (
                int(r.get("uncached_input_tokens") or 0)
                + int(r.get("cache_read_input_tokens") or 0)
                + sum(int(v or 0) for v in cache.values() if isinstance(v, int | float))
            )
            rows.append(
                {
                    "day": day,
                    "provider": "anthropic",
                    "model": r.get("model") or "",
                    # Playground use has no API key
                    "principal": r.get("api_key_id") or "console",
                    "kind": "usage",
                    "requests": 0,  # the report counts tokens, not requests
                    "input_tokens": input_tokens,
                    "output_tokens": int(r.get("output_tokens") or 0),
                    "cost_usd": 0.0,
                    "cost_known": False,
                }
            )
    costs = await _pages(
        client,
        f"{base}/v1/organizations/cost_report",
        [("starting_at", since), ("bucket_width", "1d"), ("group_by[]", "description"), ("limit", 31)],
        headers,
    )
    for b in costs:
        day = _day_of(b.get("starting_at"))
        for r in b.get("results") or []:
            if str(r.get("currency") or "USD").upper() != "USD":
                continue
            # Amounts are decimal strings in cents.
            cents = float(r.get("amount") or 0)
            rows.append(_cost_row(day, "anthropic", r.get("description") or r.get("model") or "", cents / 100))
    return rows


def _cost_row(day: str, provider: str, item: str, usd: float) -> dict[str, Any]:
    """A billed-cost row, with no tokens, in the same shape as a usage row."""
    return {
        "day": day,
        "provider": provider,
        "model": item,
        "principal": "",
        "kind": "cost",
        "requests": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_usd": usd,
        "cost_known": True,
    }


PULLERS: dict[str, Callable[..., Any]] = {"openai": _openai, "anthropic": _anthropic}


async def pull(kind: str, key: str, days: int, base_url: str = "") -> list[dict[str, Any]]:
    """Daily rows for the last `days` days (today included)."""
    fn = PULLERS.get(kind)
    if fn is None:
        raise PullError(f"Posterra can't pull usage from {kind}.")
    if not key:
        raise PullError("Add the provider's admin key first.")
    start = (datetime.now(UTC) - timedelta(days=max(1, days) - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    base = (base_url or DEFAULT_URLS[kind]).rstrip("/")
    async with httpx.AsyncClient(transport=_transport) as client:
        return await fn(base, key, start, client)
