"""FastAPI entry point."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.models import VehicleStatus
from app.planner import live
from app.registry import build_context
from app.routes import assistant, chargers, misc, plans, vehicle
from app.security import install_log_redaction, require_token

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
install_log_redaction()
log = logging.getLogger("app")


async def _retention_loop(app: FastAPI) -> None:
    ctx = app.state.ctx
    while True:
        ctx.db.purge(ctx.settings.snapshot_retention_days, ctx.settings.plan_retention_days)
        await asyncio.sleep(6 * 3600)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    ctx = build_context(settings)
    app.state.ctx = ctx

    async def on_snapshot(status: VehicleStatus) -> None:
        await live.on_snapshot(ctx, status)

    ctx.vehicle.listeners.append(on_snapshot)
    tasks = [asyncio.create_task(_retention_loop(app))]
    start_streams = getattr(ctx.vehicle.provider, "start_streams", None)
    if start_streams and settings.polestar_use_streams:
        tasks.append(asyncio.create_task(start_streams(ctx.vehicle.ingest)))
    if not settings.api_token:
        log.warning("API_TOKEN not set: using the demo token 'dev-token' (mock mode only)")
    log.info("providers: %s", ", ".join(f"{p.slot}={p.name}" for p in ctx.health.report()))
    yield
    for task in tasks:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    await ctx.vehicle.provider.close()


app = FastAPI(title="PS4 Route", version="0.1.0", lifespan=lifespan)

_origins = [o.strip() for o in get_settings().cors_origins.split(",") if o.strip()]
if _origins:
    app.add_middleware(CORSMiddleware, allow_origins=_origins, allow_methods=["*"],
                       allow_headers=["Authorization", "Content-Type"])


@app.get("/health", tags=["misc"])
async def health(request: Request) -> dict[str, object]:
    ctx = request.app.state.ctx
    return {"ok": True, "providers": ctx.settings.providers}


for router in (vehicle.router, plans.router, chargers.router, assistant.router, misc.router):
    app.include_router(router, dependencies=[Depends(require_token)])
