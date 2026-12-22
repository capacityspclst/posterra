"""Read card transactions and expense lines from expense and card systems.

Every system's lines are read for the window, matched against the AI vendors
(vendors.py), and only the matches are returned. The rest is never kept.

- **SAP Concur**: OAuth 2 with a company-level refresh token (an app with the
  Web Services Admin role and the EXPRPT scope). Reports changed in the window
  (GET /api/v3.0/expense/reports?user=ALL&modifiedDateAfter=...), then each
  report's entries (GET /api/v3.0/expense/entries?reportID=...). An entry with
  a CompanyCardTransactionID was paid on a company card.
- **Ramp**: client credentials (POST /developer/v1/token, scopes
  transactions:read users:read), GET /developer/v1/transactions?from_date=...
  and GET /developer/v1/users/{id} for the card holder's email.
- **Brex**: a user token with transactions.card.readonly, cards and users read.
  GET /v2/transactions/card/primary?posted_at_start=..., amounts in cents, and
  the card's owner through GET /v2/cards/{id} and GET /v2/users/{id}.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from . import vendors

MAX_PAGES = 50
MAX_REPORTS = 2000
_transport: httpx.AsyncBaseTransport | None = None

DEFAULT_URLS = {
    "concur": "https://us.api.concursolutions.com",
    "ramp": "https://api.ramp.com",
    "brex": "https://platform.brexapis.com",
}
NAMES = {"concur": "SAP Concur", "ramp": "Ramp", "brex": "Brex"}


class PullError(RuntimeError):
    """Reading an expense system failed, with a message to show the admin."""


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Tests route expense-system calls to fakes."""
    global _transport
    _transport = transport


class Result:
    """What one pull found: the AI-related charges, how many lines were looked at, and
    a rotated credential to save if the system issued one.
    """

    def __init__(self) -> None:
        self.charges: list[dict[str, Any]] = []
        self.scanned = 0
        # A credential the system rotated, to save in place of the old one
        self.new_secret: dict[str, str] | None = None


def charge(
    *,
    external_id: str,
    day: str,
    merchant: str,
    description: str = "",
    amount: float,
    currency: str = "USD",
    employee: str = "",
    employee_name: str = "",
    paid_with: str = "",
    report: str = "",
) -> dict[str, Any] | None:
    """A line as Posterra keeps it, or None when it isn't an AI vendor."""
    v = vendors.match(merchant, description)
    if v is None:
        return None
    return {
        "external_id": str(external_id)[:200],
        "day": str(day or "")[:10],
        "merchant": (merchant or "")[:300],
        "description": (description or "")[:500],
        "amount": round(float(amount or 0), 2),
        "currency": (currency or "USD").upper()[:3],
        "employee": (employee or "").strip().lower()[:300],
        "employee_name": (employee_name or "").strip()[:200],
        "paid_with": paid_with,
        "app_id": v.app_id,
        "provider": v.provider,
        "report": (report or "")[:200],
    }


async def _get(client: httpx.AsyncClient, url: str, system: str, **kw: Any) -> Any:
    """GET JSON from an expense system, turning network, sign-in and other errors into
    PullError with a plain message.
    """
    try:
        r = await client.get(url, timeout=30, **kw)
    except httpx.HTTPError as exc:
        raise PullError(f"Couldn't reach {NAMES[system]} ({exc.__class__.__name__}).") from exc
    if r.status_code in (401, 403):
        raise PullError(
            f"{NAMES[system]} refused the credentials ({r.status_code}). Check the app's access and scopes."
        )
    if r.status_code >= 400:
        raise PullError(f"{NAMES[system]} answered {r.status_code}: {r.text[:200]}")
    try:
        return r.json()
    except ValueError as exc:
        raise PullError(f"{NAMES[system]} didn't answer with JSON.") from exc


async def _token(client: httpx.AsyncClient, url: str, system: str, **kw: Any) -> dict[str, Any]:
    """Get an access token from an expense system. Raises PullError if it refuses the
    credentials.
    """
    try:
        r = await client.post(url, timeout=30, **kw)
    except httpx.HTTPError as exc:
        raise PullError(f"Couldn't reach {NAMES[system]} to sign in ({exc.__class__.__name__}).") from exc
    if r.status_code >= 400:
        raise PullError(f"{NAMES[system]} didn't accept the client credentials ({r.status_code}).")
    body = r.json()
    if not body.get("access_token"):
        raise PullError(f"{NAMES[system]} didn't return an access token.")
    return body


# ------------------------------------------------------------------ Concur
async def _concur(base: str, secret: dict[str, str], start: datetime, client: httpx.AsyncClient) -> Result:
    """SAP Concur: the expense entries on reports since the start date. If Concur
    issues a new refresh token, it comes back in new_secret.
    """
    res = Result()
    tok = await _token(
        client,
        f"{base}/oauth2/v0/token",
        "concur",
        data={
            "grant_type": "refresh_token",
            "client_id": secret.get("client_id", ""),
            "client_secret": secret.get("client_secret", ""),
            "refresh_token": secret.get("refresh_token", ""),
        },
    )
    if tok.get("refresh_token") and tok["refresh_token"] != secret.get("refresh_token"):
        res.new_secret = {**secret, "refresh_token": tok["refresh_token"]}
    api = (tok.get("geolocation") or base).rstrip("/")
    headers = {"Authorization": f"Bearer {tok['access_token']}", "Accept": "application/json"}

    reports: list[dict[str, Any]] = []
    url: str | None = f"{api}/api/v3.0/expense/reports"
    params: dict[str, Any] | None = {"user": "ALL", "modifiedDateAfter": start.strftime("%Y-%m-%d"), "limit": 100}
    for _ in range(MAX_PAGES):
        if not url:
            break
        body = await _get(client, url, "concur", params=params, headers=headers)
        reports += body.get("Items") or []
        url, params = body.get("NextPage"), None
        if len(reports) >= MAX_REPORTS:
            break

    for rep in reports[:MAX_REPORTS]:
        rid = rep.get("ID") or ""
        owner = rep.get("OwnerLoginID") or ""
        owner_name = rep.get("OwnerName") or ""
        url, params = f"{api}/api/v3.0/expense/entries", {"reportID": rid, "user": owner or "ALL", "limit": 100}
        for _ in range(MAX_PAGES):
            if not url:
                break
            body = await _get(client, url, "concur", params=params, headers=headers)
            for e in body.get("Items") or []:
                res.scanned += 1
                posted = e.get("PostedAmount")
                c = charge(
                    external_id=e.get("ID") or "",
                    day=e.get("TransactionDate") or "",
                    merchant=e.get("VendorDescription") or e.get("VendorListItemName") or "",
                    description=" ".join(x for x in (e.get("ExpenseTypeName"), e.get("Description")) if x),
                    # The posted amount is in the report's currency; the transaction's in the vendor's.
                    amount=posted if posted is not None else e.get("TransactionAmount"),
                    currency=(rep.get("CurrencyCode") if posted is not None else "")
                    or e.get("TransactionCurrencyCode")
                    or "USD",
                    employee=e.get("ReportOwnerID") or owner,
                    employee_name=owner_name,
                    paid_with="card" if e.get("CompanyCardTransactionID") else "expense",
                    report=rep.get("Name") or rid,
                )
                if c and c["day"] >= start.strftime("%Y-%m-%d"):
                    res.charges.append(c)
            url, params = body.get("NextPage"), None
    return res


# ------------------------------------------------------------------ Ramp
async def _ramp(base: str, secret: dict[str, str], start: datetime, client: httpx.AsyncClient) -> Result:
    """Ramp: card transactions since the start date."""
    res = Result()
    tok = await _token(
        client,
        f"{base}/developer/v1/token",
        "ramp",
        auth=(secret.get("client_id", ""), secret.get("client_secret", "")),
        data={"grant_type": "client_credentials", "scope": "transactions:read users:read"},
    )
    headers = {"Authorization": f"Bearer {tok['access_token']}", "Accept": "application/json"}
    emails: dict[str, str] = {}
    url: str | None = f"{base}/developer/v1/transactions"
    params: dict[str, Any] | None = {"from_date": start.strftime("%Y-%m-%dT00:00:00Z"), "page_size": 100}
    for _ in range(MAX_PAGES):
        if not url:
            break
        body = await _get(client, url, "ramp", params=params, headers=headers)
        for t in body.get("data") or []:
            res.scanned += 1
            holder = t.get("card_holder") or {}
            name = " ".join(x for x in (holder.get("first_name"), holder.get("last_name")) if x)
            c = charge(
                external_id=t.get("id") or "",
                day=t.get("user_transaction_time") or t.get("settlement_date") or "",
                merchant=t.get("merchant_descriptor") or t.get("merchant_name") or "",
                description=t.get("merchant_name") or "",
                amount=t.get("amount") or 0,
                currency=t.get("currency_code") or "USD",
                employee_name=name,
                paid_with="card",
            )
            if c is None:
                continue
            uid = holder.get("user_id") or ""
            if uid and uid not in emails:
                try:
                    u = await _get(client, f"{base}/developer/v1/users/{uid}", "ramp", headers=headers)
                    emails[uid] = u.get("email") or ""
                except PullError:
                    emails[uid] = ""  # users:read missing: keep the name
            c["employee"] = (emails.get(uid) or name).lower()
            res.charges.append(c)
        url, params = (body.get("page") or {}).get("next"), None
    return res


# ------------------------------------------------------------------ Brex
async def _brex(base: str, secret: dict[str, str], start: datetime, client: httpx.AsyncClient) -> Result:
    """Brex: card purchases and refunds since the start date, with each card's owner
    looked up once.
    """
    res = Result()
    headers = {"Authorization": f"Bearer {secret.get('token', '')}", "Accept": "application/json"}
    owners: dict[str, tuple[str, str]] = {}

    async def owner_of(card_id: str) -> tuple[str, str]:
        """The email and name of a card's owner, cached per card. Empty if Brex won't
        say.
        """
        if card_id in owners:
            return owners[card_id]
        email = name = ""
        try:
            card = await _get(client, f"{base}/v2/cards/{card_id}", "brex", headers=headers)
            uid = (card.get("owner") or {}).get("user_id") or ""
            if uid:
                u = await _get(client, f"{base}/v2/users/{uid}", "brex", headers=headers)
                email = u.get("email") or ""
                name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x)
        except PullError:
            pass  # the token can't read cards or users: the charge stays unassigned
        owners[card_id] = (email, name)
        return owners[card_id]

    cursor = ""
    for _ in range(MAX_PAGES):
        params: dict[str, Any] = {"posted_at_start": start.strftime("%Y-%m-%dT00:00:00Z"), "limit": 100}
        if cursor:
            params["cursor"] = cursor
        body = await _get(client, f"{base}/v2/transactions/card/primary", "brex", params=params, headers=headers)
        for t in body.get("items") or []:
            res.scanned += 1
            if t.get("type") not in ("PURCHASE", "REFUND"):
                continue
            amount = t.get("amount") or {}
            cents = float(amount.get("amount") or 0)
            if t.get("type") == "REFUND" and cents > 0:
                cents = -cents
            c = charge(
                external_id=t.get("id") or "",
                day=t.get("initiated_at_date") or t.get("posted_at_date") or "",
                merchant=(t.get("merchant") or {}).get("raw_descriptor") or "",
                description=t.get("description") or "",
                amount=cents / 100,
                currency=amount.get("currency") or "USD",
                paid_with="card",
            )
            if c is None:
                continue
            if t.get("card_id"):
                c["employee"], c["employee_name"] = await owner_of(t["card_id"])
                c["employee"] = c["employee"].lower()
            res.charges.append(c)
        cursor = body.get("next_cursor") or ""
        if not cursor:
            break
    return res


PULLERS = {"concur": _concur, "ramp": _ramp, "brex": _brex}


async def pull(kind: str, secret: dict[str, str], days: int, base_url: str = "") -> Result:
    """Read the last `days` days of charges from one expense system: concur, ramp or
    brex.
    """
    if kind not in PULLERS:
        raise PullError(f"Posterra can't read {kind}.")
    base = (base_url or DEFAULT_URLS[kind]).rstrip("/")
    start = (datetime.now(UTC) - timedelta(days=max(1, days) - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    async with httpx.AsyncClient(transport=_transport) as client:
        return await PULLERS[kind](base, secret, start, client)
