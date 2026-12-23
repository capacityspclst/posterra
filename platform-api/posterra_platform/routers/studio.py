"""Studio catalog: which components and templates builders see.

Posterra keeps the approved list (desired state) and writes it into Langflow's own
catalog policy, which hides blocked components from the sidebar and refuses
to run flows that use them. Posterra components are always approved. The
built-in model pickers only offer the gateway (the OpenAI-compatible
provider), so every model call goes through the gateway.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import audit
from ..adapters.langflow import BuilderError
from ..addons import require_studio
from ..auth import Principal, require_admin
from ..config import Settings, get_settings
from ..db import Setting, get_session, sessions
from ..deps import adapters

router = APIRouter(tags=["studio"])
log = logging.getLogger("posterra.studio")
KEY = "studio.catalog"
POSTERRA_PREFIX = "ext:posterra:"

# Approved by default: no raw model providers, no code execution, no file
# system access, no third-party services that need their own keys, and
# nothing that fetches web addresses: flows read text written by others, and
# Studio pods can't open outside sites unless networkPolicy.studio.internet
# is set. Admins can approve the URL component and the "Summarize a web
# page" template on the Studio page once they allow that.
DEFAULT_CATALOG: dict[str, list[str]] = {
    "components": [
        # Inputs and outputs
        "ChatInput",
        "ChatOutput",
        "TextInput",
        "TextOutput",
        # Agents and prompts (models come from Posterra Model)
        "Agent",
        "Prompt Template",
        "Memory",
        # Documents and data
        "File",
        "CSVtoData",
        "JSONtoData",
        # Text and data processing
        "CombineText",
        "DataOperations",
        "DataFrameOperations",
        "DataToDataFrame",
        "ParserComponent",
        "SplitText",
        "TextOperations",
        "TypeConverterComponent",
        "RegexExtractorComponent",
        "FilterData",
        "MergeDataComponent",
        "SelectData",
        "CreateData",
        "UpdateData",
        "ParseData",
        "ParseDataFrame",
        "ParseJSONData",
        "MessagetoData",
        "JSONCleaner",
        "ExtractaKey",
        "AlterMetadata",
        "CreateList",
        "Operations",
        "OutputParser",
        "StoreMessage",
        # Language model helpers
        "StructuredOutput",
        "BatchRunComponent",
        "SmartRouter",
        "GuardrailValidatorV2",
        # Flow control
        "ConditionalRouter",
        "DataConditionalRouter",
        "LoopComponent",
        "Pass",
        "Listen",
        "Notify",
        "RunFlow",
        # Utilities
        "CalculatorComponent",
        "CalculatorTool",
        "CurrentDate",
        "IDGenerator",
    ],
    "templates": [
        "ask_your_documents",
        "assistant_with_tools",
        "email_triage",
        "agent_team",
        "it_help_desk",
        "observable_chat_bot",
        "draft_and_review_bot",
    ],
    "providers": ["openai-compatible"],
}


def configured(settings: Settings) -> dict[str, list[str]]:
    """The Studio catalog the installation starts with: from studio_catalog in the
    chart, or the defaults.
    """
    if settings.studio_catalog.strip():
        data = json.loads(settings.studio_catalog)
        return {k: list(data.get(k, DEFAULT_CATALOG[k])) for k in DEFAULT_CATALOG}
    return {k: list(v) for k, v in DEFAULT_CATALOG.items()}


async def desired(session: AsyncSession, settings: Settings) -> dict[str, list[str]]:
    """The Studio catalog an admin wants: the saved choices over the configured one."""
    row = await session.get(Setting, KEY)
    base = configured(settings)
    if row and row.value:
        saved = json.loads(row.value)
        base.update({k: v for k, v in saved.items() if k in base})
    return base


async def apply(catalog: dict[str, list[str]], reason: str) -> dict[str, Any]:
    """Push the catalog to Studio: block every component and template not allowed
    (Posterra's own components are never blocked) and set the approved providers.
    Returns the counts allowed and blocked.
    """
    builder = adapters().builder
    components = await builder.components()
    templates = await builder.templates()
    allowed = set(catalog["components"])
    blocked = sorted(k for k in components if k not in allowed and not k.startswith(POSTERRA_PREFIX))
    blocked_templates = sorted(k for k in templates if k not in set(catalog["templates"]))
    await builder.set_policy(blocked, blocked_templates, catalog["providers"], reason)
    return {
        "components_allowed": len(components) - len(blocked),
        "components_blocked": len(blocked),
        "templates_allowed": len(templates) - len(blocked_templates),
    }


async def startup_apply() -> None:
    """Apply the approved catalog once Studio answers (only when Studio is installed)."""
    if not get_settings().studio_enabled:
        return
    delay = 5
    while True:
        try:
            async with sessions()() as s:
                result = await apply(await desired(s, get_settings()), "Posterra approved catalog (startup)")
            log.info("studio catalog applied: %s", result)
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("studio catalog not applied yet (%s); retrying in %ss", exc, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 120)


@router.get("/api/studio/catalog", dependencies=[Depends(require_studio)])
async def get_catalog(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Every Studio component and template with whether it is approved and whether
    Studio shows it, the approved providers, and whether Studio is in step with the
    saved catalog (admins only).
    """
    catalog = await desired(session, settings)
    try:
        components = await adapters().builder.components()
        templates = await adapters().builder.templates()
        policy = await adapters().builder.policy()
    except BuilderError as exc:
        raise HTTPException(502, str(exc)) from exc
    allowed = set(catalog["components"])
    blocked_now = set(policy.get("blocked_component_keys", []))
    items = [
        {
            "key": k,
            **v,
            "posterra": k.startswith(POSTERRA_PREFIX),
            "approved": k.startswith(POSTERRA_PREFIX) or k in allowed,
            "visible": k not in blocked_now,
        }
        for k, v in sorted(components.items(), key=lambda kv: (kv[1]["category"], kv[1]["name"]))
    ]
    return {
        "components": items,
        "templates": [
            {"key": k, "name": n, "approved": k in set(catalog["templates"])} for k, n in sorted(templates.items())
        ],
        "providers": catalog["providers"],
        "in_sync": all(i["approved"] == i["visible"] for i in items),
        "revision": policy.get("revision"),
    }


class CatalogIn(BaseModel):
    """The components and templates to allow in Studio."""

    components: list[str] = Field(max_length=2000)
    templates: list[str] = Field(max_length=500)


@router.put("/api/studio/catalog", dependencies=[Depends(require_studio)])
async def put_catalog(
    body: CatalogIn,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    who: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Save which components and templates Studio allows, and push it to Studio. A 502
    means it was saved but Studio hasn't taken it yet. Audited.
    """
    catalog = await desired(session, settings)
    before = set(catalog["components"])
    catalog["components"] = sorted({c for c in body.components if not c.startswith(POSTERRA_PREFIX)})
    catalog["templates"] = sorted(set(body.templates))
    row = await session.get(Setting, KEY)
    if row is None:
        row = Setting(key=KEY)
        session.add(row)
    row.value = json.dumps({"components": catalog["components"], "templates": catalog["templates"]})
    await session.commit()
    detail = {
        "approved": sorted(set(catalog["components"]) - before),
        "removed": sorted(before - set(catalog["components"])),
        "templates": catalog["templates"],
    }
    try:
        result = await apply(catalog, f"Changed in Posterra Admin by {who.username}")
    except BuilderError as exc:
        await audit.record(who.username, "studio.catalog", "Studio catalog", {**detail, "error": str(exc)}, "failed")
        raise HTTPException(502, f"Saved, but Studio didn't take it yet: {exc}") from exc
    await audit.record(who.username, "studio.catalog", "Studio catalog", detail)
    return {"saved": True, **result}
