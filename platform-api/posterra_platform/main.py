"""Posterra Platform API: the backend of the Posterra Admin Console and of publishing."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from . import __version__, coding_keys, telemetry
from .config import get_settings
from .db import create_schema, init_engine, sessions
from .deps import Adapters, adapters, set_adapters
from .gateway import reconcile, seed
from .inventory.lifecycle import leaver_loop
from .records import prepare_store
from .routers import (
    agent_sources,
    agents,
    aiops,
    compliance,
    connections,
    copilot,
    dev_tools,
    discovery,
    estate,
    finops,
    gateway,
    health,
    hub,
    ide,
    inventory,
    key_governance,
    key_requests,
    keys,
    ledger,
    misc,
    models,
    my_ai,
    observability,
    policies,
    providers,
    savings,
    setup,
    skills,
    studio,
    tool_sign_in,
    usage,
    users,
    value,
)
from .routing import shadow

log = logging.getLogger("posterra")


async def _startup_sync() -> None:
    """Seed the chart's starter aliases once, then keep retrying until the
    gateway has taken the desired state (LiteLLM may still be starting)."""
    settings = get_settings()
    async with sessions()() as s:
        if await seed(s, settings.seed):
            log.info("loaded the starter model aliases from the chart")
        if n := await keys.migrate_budgets(s):
            log.info("converted %s agent token budget(s) to dollars", n)
    delay = 3
    while True:
        try:
            async with sessions()() as s:
                result = await reconcile(s, adapters().gateway)
            log.info("gateway in sync: %s", result)
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("gateway not in sync yet (%s); retrying in %ss", exc, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start the Platform API: database and schema, adapters, chart-seeded connections,
    then the background tasks (gateway sync, key sweeps, key request polling, usage
    sync, leaver checks, agent discovery, budget, health and key checks, shadow
    tests, and legal discovery indexing and retention when it is on). They are
    cancelled on shutdown.
    """
    settings = get_settings()
    init_engine(settings.database_url)
    await create_schema()
    await prepare_store(settings.discovery_embedding_dims)
    set_adapters(Adapters.from_settings(settings))
    async with sessions()() as s:
        try:
            if n := await connections.seed(s, settings, settings.connectors_seed):
                log.info("created %s starter connections from the chart", n)
        except Exception as exc:  # noqa: BLE001
            log.warning("starter connections not created: %s", exc)
    tasks = [
        asyncio.create_task(_startup_sync()),
        asyncio.create_task(models.track_deployments()),
        asyncio.create_task(studio.startup_apply()),
        asyncio.create_task(keys.sweep_loop()),
        asyncio.create_task(coding_keys.poll_loop()),
        asyncio.create_task(usage.sync_loop()),
        asyncio.create_task(leaver_loop()),
        asyncio.create_task(agent_sources.discovery_loop()),
        asyncio.create_task(finops.check_loop()),
        asyncio.create_task(aiops.check_loop()),
        asyncio.create_task(key_governance.check_loop()),
        asyncio.create_task(shadow.loop()),
    ]
    if settings.discovery_enabled:
        tasks += [asyncio.create_task(discovery.index_loop()), asyncio.create_task(discovery.retention_loop())]
    if settings.observability_enabled:
        tasks.append(asyncio.create_task(observability.startup()))
    yield
    for t in tasks:
        t.cancel()
    await adapters().close()


def create_app() -> FastAPI:
    """The Platform API app: routers, health checks, error shape, a refusal of
    cross-site changes, and Studio's /posterra-api/ prefix.
    """
    telemetry.setup("posterra-platform-api", get_settings().telemetry_salt or get_settings().internal_token)
    app = FastAPI(
        title="Posterra Platform API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    for r in (
        gateway.router,
        models.router,
        users.router,
        health.router,
        agents.router,
        studio.router,
        misc.router,
        providers.router,
        keys.router,
        key_requests.router,
        discovery.router,
        connections.router,
        estate.router,
        usage.router,
        ledger.router,
        value.router,
        finops.router,
        aiops.router,
        key_governance.router,
        observability.router,
        policies.router,
        agent_sources.router,  # before inventory: /api/inventory/sources isn't an agent id
        inventory.router,
        savings.router,
        compliance.router,
        copilot.router,
        my_ai.router,
        dev_tools.router,
        ide.router,
        skills.router,
        tool_sign_in.router,
        setup.router,
    ):
        app.include_router(r)
    telemetry.instrument_app(app)
    if not get_settings().connector_hub_url:
        # No separate Connector Hub (development, tests): serve its routes here.
        app.include_router(hub.router)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        """Liveness: the process answers."""
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz() -> dict[str, str]:
        """Readiness: the database answers within two seconds."""
        try:
            async with asyncio.timeout(2), sessions()() as session:
                await session.execute(text("SELECT 1"))
        except (TimeoutError, SQLAlchemyError, OSError) as exc:
            raise HTTPException(503, "Database unavailable") from exc
        return {"status": "ready"}

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        """Errors as {"detail": ...} with the exception's headers."""
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)

    # Cross-site request forgery: the sign-in cookie is SameSite=Lax, which
    # still rides along on requests from sibling hosts (studio., traces.,
    # grafana. ...). A browser marks every request with Sec-Fetch-Site; the
    # console and Studio only ever call this API from their own origin, so a
    # change that a browser sends from any other site is refused. Clients that
    # aren't browsers (coding tools, other gateways, Studio components) don't
    # send the header and are unaffected.
    @app.middleware("http")
    async def same_origin_writes(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Refuse changes a browser sends from another site (Sec-Fetch-Site), as a
        second line of defence after cookies.
        """
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            site = request.headers.get("sec-fetch-site", "").lower()
            if site in ("cross-site", "same-site"):
                return JSONResponse({"detail": "Changes can only be made from Posterra's own pages."}, status_code=403)
        return await call_next(request)

    # Studio reaches the API under /posterra-api (same sign-in as Studio).
    @app.middleware("http")
    async def studio_prefix(request: Request, call_next):  # type: ignore[no-untyped-def]
        """Serve /posterra-api/* (how Studio's pages reach the API on Studio's host) as
        /api/*. Legal discovery is never reachable that way.
        """
        path = request.scope["path"]
        # Legal discovery is console-only: never reachable through Studio's host.
        if path.startswith("/posterra-api/discovery"):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        if path.startswith("/posterra-api/"):
            request.scope["path"] = "/api/" + path[len("/posterra-api/") :]
        return await call_next(request)

    console = Path(get_settings().console_dir)
    if (console / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=console / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            """Serve the console: a file from its build if one matches, otherwise
            index.html so the console's own routes work. API paths are never served here."""
            if path.startswith(("api/", "internal/")):
                raise HTTPException(404)
            target = (console / path).resolve()
            if path and target.is_file() and console.resolve() in target.parents:
                return FileResponse(target)
            return FileResponse(console / "index.html", headers={"Cache-Control": "no-cache"})

    return app


@contextlib.asynccontextmanager
async def hub_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start the Connector Hub: database and schema only."""
    settings = get_settings()
    init_engine(settings.database_url)
    await create_schema()
    yield


def create_hub_app() -> FastAPI:
    """The Connector Hub: runs connector actions for Studio flows, MCP clients
    and the console. It is the only Posterra service that reaches business systems."""
    telemetry.setup("posterra-connector-hub", get_settings().telemetry_salt or get_settings().internal_token)
    app = FastAPI(
        title="Posterra Connector Hub", version=__version__, lifespan=hub_lifespan, docs_url=None, openapi_url=None
    )
    app.include_router(hub.router)
    telemetry.instrument_app(app)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        """Liveness: the process answers."""
        return {"status": "ok"}

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        """Errors as {"detail": ...} with the exception's headers."""
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)

    return app


def __getattr__(name: str) -> FastAPI:
    # Built on first use so `posterra-platform connectors` doesn't also build the API.
    """Build app or hub_app on first use, so starting one doesn't also build the other."""
    global app, hub_app
    if name == "app":
        app = create_app()
        return app
    if name == "hub_app":
        hub_app = create_hub_app()
        return hub_app
    raise AttributeError(name)
