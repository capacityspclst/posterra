"""Ledger exports for finance: FOCUS cost data and a chargeback summary."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def _cell(v: Any) -> Any:
    """Text that a spreadsheet would run as a formula (a merchant or agent name
    such as =HYPERLINK(...)) gets a leading apostrophe. Numbers are unchanged."""
    return f"'{v}" if isinstance(v, str) and v.startswith(_FORMULA) else v


# FinOps Open Cost and Usage Specification (FOCUS) 1.0 columns, plus Posterra's
# own x_ columns. Columns that don't apply to AI usage are left empty.
FOCUS_COLUMNS = [
    "BilledCost",
    "BillingAccountId",
    "BillingAccountName",
    "BillingCurrency",
    "BillingPeriodEnd",
    "BillingPeriodStart",
    "ChargeCategory",
    "ChargeClass",
    "ChargeDescription",
    "ChargeFrequency",
    "ChargePeriodEnd",
    "ChargePeriodStart",
    "CommitmentDiscountCategory",
    "CommitmentDiscountId",
    "CommitmentDiscountName",
    "CommitmentDiscountType",
    "ConsumedQuantity",
    "ConsumedUnit",
    "ContractedCost",
    "ContractedUnitPrice",
    "EffectiveCost",
    "InvoiceIssuerName",
    "ListCost",
    "ListUnitPrice",
    "PricingCategory",
    "PricingQuantity",
    "PricingUnit",
    "ProviderName",
    "PublisherName",
    "RegionId",
    "RegionName",
    "ResourceId",
    "ResourceName",
    "ResourceType",
    "ServiceCategory",
    "ServiceName",
    "SkuId",
    "SkuPriceId",
    "SubAccountId",
    "SubAccountName",
    "Tags",
    "x_CostCentreId",
    "x_CostCentreCode",
    "x_CostCentreName",
    "x_LedgerCategory",
    "x_Requests",
]

PROVIDER_NAMES = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "azure": "Microsoft",
    "aws.bedrock": "Amazon Web Services",
    "gcp.vertex_ai": "Google Cloud",
    "gcp.gemini": "Google",
    "mistral_ai": "Mistral AI",
    "groq": "Groq",
    "x_ai": "xAI",
    "local": "Self-hosted",
}


def _provider_name(line: dict[str, Any]) -> str:
    """The provider's display name for a ledger line: its vendor when it has one."""
    if line.get("vendor"):
        return line["vendor"]
    p = line.get("provider") or ""
    return PROVIDER_NAMES.get(p, p)


def focus_rows(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """The month's ledger as FOCUS cost and usage rows, one per ledger line, with the
    cost centre as a tag.
    """
    centres = {c["id"]: c for c in ledger["by_cost_centre"]}
    start = ledger["period"]["from"] + "T00:00:00Z"
    # FOCUS periods are end-exclusive: the first instant of the next month.
    y, m = (int(x) for x in ledger["month"].split("-"))
    end = f"{y + m // 12:04d}-{m % 12 + 1:02d}-01T00:00:00Z"
    rows = []
    for line in ledger["lines"]:
        cat = line["category"]
        c = centres.get(line["cost_centre"]) or {}
        cost = round(line["cost_usd"], 6)
        provider = _provider_name(line)
        tokens = line["unit"] == "tokens"
        tags = {
            k: v
            for k, v in {
                "x_User": line.get("who") if cat != "seats" else "",
                "x_Workspace": line.get("workspace", ""),
                "x_Agent": line.get("agent", ""),
                "x_Key": line.get("key", ""),
                "x_Source": line.get("service", ""),
                "x_GpuServer": line.get("gpu_server", ""),
            }.items()
            if v
        }
        rows.append(
            {
                # GPU cost is an internal allocation, not a vendor bill.
                "BilledCost": 0 if cat == "gpu" else cost,
                "BillingAccountId": "posterra",
                "BillingAccountName": "Posterra AI ledger",
                "BillingCurrency": "USD",
                "BillingPeriodEnd": end,
                "BillingPeriodStart": start,
                "ChargeCategory": "Purchase" if cat in ("seats", "expenses") else "Usage",
                "ChargeClass": "",
                "ChargeDescription": line.get("description")
                or (
                    f"{line['service']}: {line['quantity']} seats"
                    if cat == "seats"
                    else f"{line['service']}: {line.get('model') or 'model use'}"
                ),
                "ChargeFrequency": "Recurring"
                if cat == "seats"
                else "One-Time"
                if cat == "expenses"
                else "Usage-Based",
                "ChargePeriodEnd": end,
                "ChargePeriodStart": start,
                "CommitmentDiscountCategory": "",
                "CommitmentDiscountId": "",
                "CommitmentDiscountName": "",
                "CommitmentDiscountType": "",
                "ConsumedQuantity": line["quantity"] if tokens else "",
                "ConsumedUnit": "Tokens" if tokens else "",
                "ContractedCost": cost,
                "ContractedUnitPrice": "",
                "EffectiveCost": cost,
                "InvoiceIssuerName": "Internal" if cat == "gpu" else provider,
                "ListCost": cost,
                "ListUnitPrice": "",
                "PricingCategory": "Standard",
                "PricingQuantity": line["quantity"],
                "PricingUnit": "Tokens" if tokens else "Charges" if cat == "expenses" else "Seats",
                "ProviderName": provider,
                "PublisherName": provider,
                "RegionId": "",
                "RegionName": "",
                "ResourceId": line.get("seat_plan_id") or line.get("model") or line.get("gpu_server") or "",
                "ResourceName": line["service"] if cat == "seats" else (line.get("app") or line.get("model") or ""),
                "ResourceType": "Seat plan" if cat == "seats" else "AI app" if cat == "expenses" else "Model",
                "ServiceCategory": "AI and Machine Learning",
                "ServiceName": line["service"],
                "SkuId": line.get("model") or "",
                "SkuPriceId": "",
                "SubAccountId": line.get("workspace") or "",
                "SubAccountName": line.get("workspace") or "",
                "Tags": json.dumps(tags, sort_keys=True) if tags else "",
                "x_CostCentreId": line["cost_centre"],
                "x_CostCentreCode": c.get("code", ""),
                "x_CostCentreName": c.get("name", "Unallocated"),
                "x_LedgerCategory": cat,
                "x_Requests": line.get("requests", 0),
            }
        )
    return rows


def focus_csv(ledger: dict[str, Any]) -> str:
    """The FOCUS rows as CSV."""
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=FOCUS_COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows({k: _cell(v) for k, v in row.items()} for row in focus_rows(ledger))
    return out.getvalue()


def chargeback_csv(ledger: dict[str, Any]) -> str:
    """A chargeback CSV: what each cost centre owes for the month, by category, with
    its code and owner.
    """
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(
        [
            "month",
            "cost_centre",
            "code",
            "owner",
            "gateway_usd",
            "local_gpu_usd",
            "outside_posterra_usd",
            "seats_usd",
            "cards_and_expenses_usd",
            "total_usd",
        ]
    )
    for c in ledger["by_cost_centre"]:
        w.writerow(
            [
                ledger["month"],
                _cell(c["name"]),
                _cell(c["code"]),
                _cell(c["owner"]),
                f"{c['gateway']:.2f}",
                f"{c['gpu']:.2f}",
                f"{c['outside']:.2f}",
                f"{c['seats']:.2f}",
                f"{c['expenses']:.2f}",
                f"{c['total_usd']:.2f}",
            ]
        )
    return out.getvalue()
