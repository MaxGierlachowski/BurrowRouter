from fastapi import APIRouter, Depends, HTTPException

from app.context import AppContext
from app.models import LatLon, ManualSocRequest, MockVehicleRequest, VehicleStatus
from app.providers.vehicle.mock import MockVehicle
from app.routes.deps import get_ctx
from app.vehicle_profile import VehicleProfile

router = APIRouter(tags=["vehicle"])


@router.get("/vehicle/status")
async def vehicle_status(refresh: bool = False, ctx: AppContext = Depends(get_ctx)) -> VehicleStatus:
    return await ctx.vehicle.status(refresh=refresh)


@router.post("/vehicle/status/manual")
async def manual_soc(body: ManualSocRequest, ctx: AppContext = Depends(get_ctx)) -> VehicleStatus:
    return await ctx.vehicle.set_manual(body.soc_percent)


@router.get("/vehicle/profile")
async def vehicle_profile(ctx: AppContext = Depends(get_ctx)) -> VehicleProfile:
    return ctx.profile


@router.post("/dev/mock-vehicle")
async def set_mock_vehicle(body: MockVehicleRequest, ctx: AppContext = Depends(get_ctx)) -> VehicleStatus:
    """Mock mode only: change the simulated car and record a snapshot immediately."""
    provider = ctx.vehicle.provider
    if not isinstance(provider, MockVehicle):
        raise HTTPException(400, "Nur im Mock-Modus verfügbar.")
    location = LatLon(lat=body.lat, lon=body.lon) if body.lat is not None and body.lon is not None else None
    provider.set_state(body.soc_percent, location, body.charging_state)
    await ctx.vehicle.ingest(await provider.fetch())
    return await ctx.vehicle.status()
