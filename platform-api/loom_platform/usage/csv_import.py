"""Usage exports (CSV with a header row) to daily usage rows.

Columns are matched loosely, so exports from most gateways and billing
consoles work as they are: date (day, date, timestamp, usage_date),
provider (provider, vendor, system), model (model, model_name, deployment),
who (user, key, api_key, project, team, workspace, application), requests,
input tokens (input_tokens, prompt_tokens, tokens_in), output tokens
(output_tokens, completion_tokens, tokens_out), and cost in US dollars
(cost, cost_usd, spend, amount).
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

DAY = ("day", "date", "usage_date", "timestamp", "time", "start_time", "starttime")
PROVIDER = ("provider", "vendor", "system", "gen_ai.system", "llm_provider")
MODEL = ("model", "model_name", "deployment", "model_id")
PRINCIPAL = ("user", "user_id", "key", "api_key", "key_alias", "project", "team", "workspace", "application", "app")
REQUESTS = ("requests", "request_count", "calls", "num_requests", "num_model_requests")
INPUT = ("input_tokens", "prompt_tokens", "tokens_in", "input")
OUTPUT = ("output_tokens", "completion_tokens", "tokens_out", "output")
COST = ("cost_usd", "cost", "spend", "amount", "amount_usd")
MAX_BYTES = 20 * 1024 * 1024


class ImportError_(ValueError):
    """A usage file Posterra can't read, with a message saying why."""


def _pick(row: dict[str, Any], keys: tuple[str, ...]) -> str:
    """The first non-empty value among these columns."""
    for k in keys:
        v = row.get(k)
        if v not in (None, ""):
            return str(v).strip()
    return ""


def _day(value: str) -> str:
    """YYYY-MM-DD from a date, an ISO time or a Unix timestamp in seconds or
    milliseconds.
    """
    v = value.strip()
    try:
        n = float(v)
        return datetime.fromtimestamp(n / 1000 if n > 1e12 else n, UTC).strftime("%Y-%m-%d")
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ImportError_(f"Couldn't read the date {value!r}. Use YYYY-MM-DD or an ISO time.") from exc
    return (dt.astimezone(UTC) if dt.tzinfo else dt).strftime("%Y-%m-%d")


def _num(value: str) -> float:
    """A number from text with commas or a dollar sign; 0 when there's none."""
    try:
        return float(value.replace(",", "").replace("$", "")) if value else 0.0
    except ValueError:
        return 0.0


def parse(text: str, default_provider: str = "") -> tuple[list[dict[str, Any]], int]:
    """Usage rows from a CSV export, added up by day, provider, model and person, and
    the number of lines read. Each line counts as one request when there is no
    requests column.
    """
    if len(text.encode()) > MAX_BYTES:
        raise ImportError_("The file is over 20 MB. Export daily totals, or split it.")
    first = text.lstrip().split("\n", 1)[0]
    try:
        dialect = csv.Sniffer().sniff(first, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text.lstrip()), dialect=dialect)
    fields = {(f or "").strip().lower() for f in reader.fieldnames or []}
    if not fields & set(DAY):
        raise ImportError_("Couldn't find a date column. Name it date or day.")
    if not fields & set(MODEL) and not fields & set(COST):
        raise ImportError_("Couldn't find a model or cost column. Name them model and cost_usd.")
    agg: dict[tuple[str, str, str, str], dict[str, Any]] = defaultdict(
        lambda: {"requests": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "cost_known": False}
    )
    n = 0
    for raw in reader:
        row = {(k or "").strip().lower(): v for k, v in raw.items()}
        day = _pick(row, DAY)
        if not day:
            continue
        n += 1
        key = (
            _day(day),
            (_pick(row, PROVIDER) or default_provider or "unknown")[:100],
            _pick(row, MODEL)[:300],
            _pick(row, PRINCIPAL)[:300],
        )
        r = agg[key]
        r["requests"] += int(_num(_pick(row, REQUESTS)) or (1 if not fields & set(REQUESTS) else 0))
        r["input_tokens"] += int(_num(_pick(row, INPUT)))
        r["output_tokens"] += int(_num(_pick(row, OUTPUT)))
        cost = _pick(row, COST)
        if cost:
            r["cost_usd"] += _num(cost)
            r["cost_known"] = True
    out = [
        {"day": d, "provider": p, "model": m, "principal": u, "kind": "usage", **v} for (d, p, m, u), v in agg.items()
    ]
    return out, n
