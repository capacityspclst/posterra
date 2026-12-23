"""The recommended setup on the console's setup checklist (recommended.py)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import recommended
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..db import get_session
from .keys import DURATION

router = APIRouter(prefix="/api/setup", tags=["setup"])


class ApplyIn(BaseModel):
    """The items to apply (all that apply when left out), and the budget per person."""

    items: list[str] | None = None
    budget_usd: float = Field(default=recommended.BUDGET_USD, gt=0, le=100_000)
    budget_duration: str = Field(default=recommended.BUDGET_DURATION, pattern=DURATION)


@router.get("/recommended")
async def get_recommended(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Each recommended setting, whether it's already in place, and what it does."""
    return await recommended.state(session, settings)


@router.post("/recommended")
async def apply_recommended(
    body: ApplyIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Turn on the recommended settings asked for, each on its own. Audited per change."""
    return await recommended.apply(session, settings, who.username, body.items, body.budget_usd, body.budget_duration)
