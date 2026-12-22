"""Find AI use in web proxy, firewall or DNS logs an admin exports.

Reads CSV (any delimiter, with a header row), JSON Lines, a JSON array, or
Squid's native access log. Column names are matched loosely (user, username,
src_user, upn; host, url, dest_host, sni; bytes, bytes_out; time, timestamp),
so exports from most proxies work without mapping. Only lines that reach a
catalog AI domain are kept; everything else is dropped as it is read.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from typing import Any

from . import catalog

USER_KEYS = ("user", "username", "user_name", "src_user", "suser", "usr", "login", "email", "upn", "cs-username")
HOST_KEYS = (
    "host",
    "hostname",
    "domain",
    "dest_host",
    "dst_host",
    "dhost",
    "destination",
    "server_name",
    "sni",
    "cs-host",
    "url",
    "uri",
    "request_url",
    "query",
)
BYTES_KEYS = ("bytes_out", "bytes_sent", "sent_bytes", "out_bytes", "cs-bytes", "request_bytes", "bytes")
TIME_KEYS = ("timestamp", "time", "@timestamp", "datetime", "date", "event_time", "_time")
MAX_BYTES = 20 * 1024 * 1024


class LogError(ValueError):
    """A log file Posterra can't read, with a message saying why."""


def _pick(row: dict[str, Any], keys: tuple[str, ...]) -> str:
    """The first non-empty value among these column names, case ignored."""
    lower = {str(k).strip().lower(): v for k, v in row.items() if k is not None}
    for k in keys:
        v = lower.get(k)
        if v not in (None, "", "-"):
            return str(v).strip()
    return ""


def _when(value: str) -> datetime | None:
    """A UTC time from a Unix timestamp or an ISO string, or None."""
    v = (value or "").strip()
    if not v:
        return None
    try:
        n = float(v)
        if n > 1e12:  # milliseconds
            n /= 1000
        return datetime.fromtimestamp(n, UTC)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def _int(value: str) -> int:
    """A count from text, never below 0."""
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def _rows(text: str) -> tuple[str, list[dict[str, Any]]]:
    """The rows of an uploaded log and its format: a JSON array, JSON lines, Squid
    access log or CSV with any common delimiter. A CSV needs a host or URL column.
    """
    stripped = text.lstrip()
    if stripped.startswith("["):
        try:
            data = json.loads(stripped)
        except ValueError as exc:
            raise LogError(f"The file looks like JSON but isn't valid: {exc}") from exc
        return "json", [r for r in data if isinstance(r, dict)]
    if stripped.startswith("{"):
        rows = []
        for n, line in enumerate(stripped.splitlines(), 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except ValueError as exc:
                raise LogError(f"Line {n} isn't valid JSON: {exc}") from exc
            if isinstance(obj, dict):
                rows.append(obj)
        return "jsonl", rows
    first = stripped.split("\n", 1)[0]
    parts = first.split()
    if len(parts) >= 7 and _looks_epoch(parts[0]):
        return "squid", [_squid(line) for line in stripped.splitlines() if line.strip()]
    try:
        dialect = csv.Sniffer().sniff(first, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(stripped), dialect=dialect)
    fields = {f.strip().lower() for f in (reader.fieldnames or [])}
    if not fields & set(HOST_KEYS):
        raise LogError(
            "Couldn't find a host or URL column. Name it host, domain, url or dest_host "
            "(and the person's column user or username)."
        )
    return "csv", list(reader)


def _looks_epoch(token: str) -> bool:
    """Whether a token looks like a Unix timestamp in seconds, as Squid logs start
    with.
    """
    try:
        return 1e9 < float(token) < 1e10
    except ValueError:
        return False


def _squid(line: str) -> dict[str, Any]:
    # time elapsed client code/status bytes method URL user hierarchy/peer type
    """The time, bytes, URL and user from a Squid access log line."""
    p = line.split()
    return {
        "time": p[0],
        "bytes": p[4] if len(p) > 4 else "",
        "url": p[6] if len(p) > 6 else "",
        "user": p[7] if len(p) > 7 and p[7] != "-" else "",
    }


def parse(text: str, source: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Observations (one per app and person) and what was read."""
    if len(text.encode()) > MAX_BYTES:
        raise LogError("The file is over 20 MB. Filter it to web traffic, or split it, and import the parts.")
    fmt, rows = _rows(text)
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    matched = 0
    fallback = datetime.now(UTC)
    for row in rows:
        app = catalog.match_host(_pick(row, HOST_KEYS))
        if app is None:
            continue
        matched += 1
        user = _pick(row, USER_KEYS).lower()
        at = _when(_pick(row, TIME_KEYS)) or fallback
        key = (app.id, user)
        cur = seen.get(key)
        if cur is None:
            seen[key] = {
                "app_id": app.id,
                "app_name": app.name,
                "source": f"log:{source}",
                "user": user,
                "events": 1,
                "bytes": _int(_pick(row, BYTES_KEYS)),
                "first_seen": at.isoformat(),
                "last_seen": at.isoformat(),
                "scopes": [],
            }
        else:
            cur["events"] += 1
            cur["bytes"] += _int(_pick(row, BYTES_KEYS))
            cur["first_seen"] = min(cur["first_seen"], at.isoformat())
            cur["last_seen"] = max(cur["last_seen"], at.isoformat())
    stats = {"format": fmt, "lines": len(rows), "matched": matched, "apps": len({k[0] for k in seen})}
    return list(seen.values()), stats
