"""AI ledger: one month's AI cost from every source, charged to cost centres.

Admins set up cost centres and the rules that charge use to them, per-seat
subscriptions, what each GPU server costs a month, and vendor invoices to
reconcile against. Finance takes the month as a FOCUS cost file or a
chargeback summary per cost centre.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..auth import Principal, require_admin
from ..db import (
    CostCentre,
    CostRule,
    EstateApp,
    GpuCost,
    LedgerInvoice,
    ModelServer,
    SeatPlan,
    get_session,
)
from ..ledger import compute, export

router = APIRouter(prefix="/api/ledger", tags=["ledger"])

MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"
DAY = r"^(\d{4}-\d{2}-\d{2})?$"
MAX_LINES = 500


def _month(value: str | None) -> compute.Month:
    """The ledger month from the query string, or a 400 the console can show."""
    try:
        return compute.parse_month(value)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


def _slug(text: str) -> str:
    """A cost centre id from its code or name: lower case, hyphens, at most 50
    characters.
    """
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "cost-centre"


def _suggestions(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The biggest unallocated costs, as rules an admin could add."""
    out: dict[tuple[str, str], float] = defaultdict(float)
    for x in lines:
        if x["cost_centre"] or x.get("idle"):
            continue
        cat = x["category"]
        if cat in ("gateway", "gpu"):
            for match in ("workspace", "user", "key", "agent"):
                if x.get(match):
                    out[(match, x[match])] += x["cost_usd"]
                    break
        elif cat == "outside":
            if x.get("who"):
                out[("outside_principal", x["who"])] += x["cost_usd"]
            else:
                out[("outside_source", x["service"])] += x["cost_usd"]
        elif cat == "seats":
            out[("seat_plan", x["service"])] += x["cost_usd"]
    return [
        {"match": m, "value": v, "cost_usd": round(c, 2)}
        for (m, v), c in sorted(out.items(), key=lambda kv: -kv[1])[:15]
        if c > 0
    ]


# ------------------------------------------------------------------ read
@router.get("")
async def ledger(
    month: str | None = Query(default=None, pattern=MONTH),
    session: AsyncSession = Depends(get_session),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """The AI ledger for a month: every cost line (gateway, local GPU, outside
    Posterra, seats, cards and expenses) charged to cost centres, with the cost
    centres, allocation rules, seat plans, GPU costs and invoice checks the page
    edits (admins only).
    """
    m = _month(month)
    data = await compute.build(session, m)
    centres = (await session.scalars(select(CostCentre).order_by(CostCentre.name))).all()
    rules = (await session.scalars(select(CostRule).order_by(CostRule.position, CostRule.created_at))).all()
    plans = (await session.scalars(select(SeatPlan).order_by(SeatPlan.name))).all()
    servers = (await session.scalars(select(ModelServer).order_by(ModelServer.name))).all()
    gpu = {g.server_id: g for g in (await session.scalars(select(GpuCost))).all()}
    apps = (
        await session.scalars(
            select(EstateApp).where(EstateApp.status.in_(("sanctioned", "onboarded"))).order_by(EstateApp.name)
        )
    ).all()
    lines = [{k: v for k, v in x.items() if k != "_match"} for x in data.pop("lines")]
    return {
        **data,
        "lines": lines[:MAX_LINES],
        "line_count": len(lines),
        "unallocated_top": _suggestions(lines),
        "cost_centres": [{"id": c.id, "name": c.name, "code": c.code, "owner": c.owner} for c in centres],
        "rules": [
            {
                "id": r.id,
                "cost_centre_id": r.cost_centre_id,
                "match": r.match,
                "pattern": r.pattern,
                "position": r.position,
            }
            for r in rules
        ],
        "matches": compute.MATCHES,
        "seat_plans": [_plan(p) for p in plans],
        "servers": [
            {
                "id": s.id,
                "name": s.name,
                "kind": s.kind,
                "monthly_usd": gpu[s.id].monthly_usd if s.id in gpu else 0.0,
                "notes": gpu[s.id].notes if s.id in gpu else "",
            }
            for s in servers
        ],
        "estate_apps": [{"id": a.id, "name": a.name} for a in apps],
    }


@router.get("/export")
async def export_month(
    month: str | None = Query(default=None, pattern=MONTH),
    format: str = Query(default="focus", pattern="^(focus|chargeback)$"),
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> PlainTextResponse:
    """The month as a CSV download: FOCUS lines for FinOps tools, or a chargeback per
    cost centre. Audited.
    """
    m = _month(month)
    data = await compute.build(session, m)
    body = export.focus_csv(data) if format == "focus" else export.chargeback_csv(data)
    await audit.record(who.username, "ledger.export", m.key, {"format": format, "lines": len(data["lines"])})
    name = f"posterra-ai-{'focus' if format == 'focus' else 'chargeback'}-{m.key}.csv"
    return PlainTextResponse(
        body, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )


# ------------------------------------------------------------------ cost centres
class CentreIn(BaseModel):
    """A new cost centre: name, finance code and owner."""

    name: str = Field(min_length=1, max_length=200)
    code: str = Field(default="", max_length=100)
    owner: str = Field(default="", max_length=200)


class CentrePatch(BaseModel):
    """Changes to a cost centre. Fields left out stay as they are."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=100)
    owner: str | None = Field(default=None, max_length=200)


@router.post("/cost-centres", status_code=201)
async def create_centre(
    body: CentreIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Create a cost centre. Its id comes from the code (or name), with a number added
    if taken. Audited.
    """
    base = _slug(body.code or body.name)
    cid, n = base, 2
    while await session.get(CostCentre, cid):
        cid, n = f"{base}-{n}", n + 1
    session.add(CostCentre(id=cid, name=body.name.strip(), code=body.code.strip(), owner=body.owner.strip()))
    await session.commit()
    await audit.record(who.username, "ledger.cost_centre.create", cid, body.model_dump())
    return {"id": cid}


@router.patch("/cost-centres/{centre_id}")
async def update_centre(
    centre_id: str,
    body: CentrePatch,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Rename a cost centre or change its code or owner. Audited."""
    c = await session.get(CostCentre, centre_id)
    if c is None:
        raise HTTPException(404, "That cost centre doesn't exist.")
    changed = body.model_dump(exclude_none=True)
    for k, v in changed.items():
        setattr(c, k, v.strip())
    await session.commit()
    await audit.record(who.username, "ledger.cost_centre.update", centre_id, changed)
    return {"ok": True}


@router.delete("/cost-centres/{centre_id}")
async def delete_centre(
    centre_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete a cost centre and its rules; seat plans that named it become unallocated.
    Audited.
    """
    c = await session.get(CostCentre, centre_id)
    if c is None:
        raise HTTPException(404, "That cost centre doesn't exist.")
    await session.execute(delete(CostRule).where(CostRule.cost_centre_id == centre_id))
    for p in (await session.scalars(select(SeatPlan).where(SeatPlan.cost_centre_id == centre_id))).all():
        p.cost_centre_id = ""
    await session.delete(c)
    await session.commit()
    await audit.record(who.username, "ledger.cost_centre.delete", centre_id, {"name": c.name})
    return {"ok": True}


# ------------------------------------------------------------------ rules
class RuleIn(BaseModel):
    """An allocation rule: calls whose field (one of compute.MATCHES) matches the
    pattern are charged to the cost centre.
    """

    cost_centre_id: str
    match: str = Field(pattern="^(" + "|".join(compute.MATCHES) + ")$")
    pattern: str = Field(min_length=1, max_length=300)


class RuleMove(BaseModel):
    """The new place of a rule in the list (0 is tried first)."""

    position: int = Field(ge=0)


@router.post("/rules", status_code=201)
async def create_rule(
    body: RuleIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Add an allocation rule at the end of the list. Audited."""
    if await session.get(CostCentre, body.cost_centre_id) is None:
        raise HTTPException(400, "Choose a cost centre that exists.")
    last = await session.scalar(select(func.max(CostRule.position)))
    r = CostRule(
        cost_centre_id=body.cost_centre_id,
        match=body.match,
        pattern=body.pattern.strip(),
        position=(last if last is not None else -1) + 1,
    )
    session.add(r)
    await session.commit()
    await audit.record(who.username, "ledger.rule.create", r.id, body.model_dump())
    return {"id": r.id}


@router.post("/rules/{rule_id}/move")
async def move_rule(
    rule_id: str,
    body: RuleMove,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Move a rule to a new place; rules are tried in order and the first match wins.
    Audited.
    """
    rules = list((await session.scalars(select(CostRule).order_by(CostRule.position, CostRule.created_at))).all())
    r = next((x for x in rules if x.id == rule_id), None)
    if r is None:
        raise HTTPException(404, "That rule doesn't exist.")
    rules.remove(r)
    rules.insert(min(body.position, len(rules)), r)
    for i, x in enumerate(rules):
        x.position = i
    await session.commit()
    await audit.record(who.username, "ledger.rule.move", rule_id, {"position": r.position})
    return {"ok": True}


@router.delete("/rules/{rule_id}")
async def delete_rule(
    rule_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete an allocation rule. Audited."""
    r = await session.get(CostRule, rule_id)
    if r is None:
        raise HTTPException(404, "That rule doesn't exist.")
    await session.delete(r)
    await session.commit()
    await audit.record(who.username, "ledger.rule.delete", rule_id, {"match": r.match, "pattern": r.pattern})
    return {"ok": True}


# ------------------------------------------------------------------ seats
class PlanIn(BaseModel):
    """A seat plan: a per-seat subscription (such as ChatGPT Enterprise), its seats and
    price, the dates it runs, its cost centre and the AI estate app it is for.
    """

    name: str = Field(min_length=1, max_length=200)
    vendor: str = Field(default="", max_length=100)
    estate_app_id: str = Field(default="", max_length=100)
    seats: int = Field(ge=0, le=10_000_000)
    active_seats: int | None = Field(default=None, ge=0)
    price_per_seat_usd: float = Field(ge=0, le=1_000_000)
    cost_centre_id: str = ""
    starts_on: str = Field(default="", pattern=DAY)
    ends_on: str = Field(default="", pattern=DAY)
    notes: str = Field(default="", max_length=2000)


def _plan(p: SeatPlan) -> dict[str, Any]:
    """A seat plan as the console shows it."""
    return {
        "id": p.id,
        "name": p.name,
        "vendor": p.vendor,
        "estate_app_id": p.estate_app_id,
        "seats": p.seats,
        "active_seats": p.active_seats,
        "price_per_seat_usd": p.price_per_seat_usd,
        "cost_centre_id": p.cost_centre_id,
        "starts_on": p.starts_on,
        "ends_on": p.ends_on,
        "notes": p.notes,
    }


async def _check_plan(session: AsyncSession, body: PlanIn) -> None:
    """Refuse a seat plan with an unknown cost centre, an end before its start, or more
    active seats than seats.
    """
    if body.cost_centre_id and await session.get(CostCentre, body.cost_centre_id) is None:
        raise HTTPException(400, "Choose a cost centre that exists.")
    if body.starts_on and body.ends_on and body.ends_on < body.starts_on:
        raise HTTPException(400, "The plan ends before it starts.")
    if body.active_seats is not None and body.active_seats > body.seats:
        raise HTTPException(400, "More people use it than it has seats. Raise the seats.")


@router.post("/seat-plans", status_code=201)
async def create_plan(
    body: PlanIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Add a seat plan. Audited."""
    await _check_plan(session, body)
    p = SeatPlan(**body.model_dump())
    session.add(p)
    await session.commit()
    await audit.record(who.username, "ledger.seat_plan.create", p.id, {"name": p.name, "seats": p.seats})
    return _plan(p)


@router.put("/seat-plans/{plan_id}")
async def update_plan(
    plan_id: str,
    body: PlanIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Replace a seat plan's settings. Audited."""
    p = await session.get(SeatPlan, plan_id)
    if p is None:
        raise HTTPException(404, "That seat plan doesn't exist.")
    await _check_plan(session, body)
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    await session.commit()
    await audit.record(who.username, "ledger.seat_plan.update", plan_id, {"name": p.name, "seats": p.seats})
    return _plan(p)


@router.delete("/seat-plans/{plan_id}")
async def delete_plan(
    plan_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete a seat plan. Audited."""
    p = await session.get(SeatPlan, plan_id)
    if p is None:
        raise HTTPException(404, "That seat plan doesn't exist.")
    await session.delete(p)
    await session.commit()
    await audit.record(who.username, "ledger.seat_plan.delete", plan_id, {"name": p.name})
    return {"ok": True}


# ------------------------------------------------------------------ GPU cost
class GpuIn(BaseModel):
    """What a model server costs a month (hardware over its life, power, hosting and
    support), which the ledger divides over the tokens it answered.
    """

    monthly_usd: float = Field(ge=0, le=100_000_000)
    notes: str = Field(default="", max_length=2000)


@router.put("/gpu-costs/{server_id}")
async def set_gpu_cost(
    server_id: str,
    body: GpuIn,
    session: AsyncSession = Depends(get_session),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Set a model server's monthly cost. Audited."""
    if await session.get(ModelServer, server_id) is None:
        raise HTTPException(404, "That model server doesn't exist.")
    g = await session.get(GpuCost, server_id)
    if g is None:
        g = GpuCost(server_id=server_id)
        session.add(g)
    g.monthly_usd, g.notes, g.updated_by = body.monthly_usd, body.notes, who.username
    await session.commit()
    await audit.record(who.username, "ledger.gpu_cost.set", server_id, body.model_dump())
    return {"ok": True}


# ------------------------------------------------------------------ invoices
class InvoiceIn(BaseModel):
    """What a vendor billed for a month, to check against what Posterra measured."""

    vendor: str = Field(min_length=1, max_length=100)
    month: str = Field(pattern=MONTH)
    amount_usd: float = Field(ge=0, le=1_000_000_000)
    reference: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=2000)


@router.post("/invoices", status_code=201)
async def add_invoice(
    body: InvoiceIn, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Record a vendor invoice. Invoices check the bill; they don't add to it. Audited."""
    i = LedgerInvoice(**body.model_dump(), created_by=who.username)
    session.add(i)
    await session.commit()
    await audit.record(who.username, "ledger.invoice.create", i.id, body.model_dump())
    return {"id": i.id}


@router.delete("/invoices/{invoice_id}")
async def delete_invoice(
    invoice_id: str, session: AsyncSession = Depends(get_session), who: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """Delete a vendor invoice. Audited."""
    i = await session.get(LedgerInvoice, invoice_id)
    if i is None:
        raise HTTPException(404, "That invoice doesn't exist.")
    await session.delete(i)
    await session.commit()
    await audit.record(who.username, "ledger.invoice.delete", invoice_id, {"vendor": i.vendor, "month": i.month})
    return {"ok": True}
