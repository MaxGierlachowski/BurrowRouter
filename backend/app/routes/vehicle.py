from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.context import AppContext
from app.models import LatLon, ManualSocRequest, MockVehicleRequest, VehicleStatus
from app.providers.health import ProviderError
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


class TargetSocBody(BaseModel):
    percent: int = Field(ge=50, le=100)


@router.post("/vehicle/target-soc")
async def set_target_soc(body: TargetSocBody, ctx: AppContext = Depends(get_ctx)) -> dict[str, object]:
    """Optional write access, off unless FEATURE_SET_TARGET_SOC=true."""
    if not ctx.settings.feature_set_target_soc:
        raise HTTPException(403, "Ladeziel setzen ist deaktiviert (FEATURE_SET_TARGET_SOC).")
    setter = getattr(ctx.vehicle.provider, "set_target_soc", None)
    if setter is None:
        raise HTTPException(400, "Der Fahrzeug-Provider unterstützt das nicht.")
    try:
        await setter(body.percent)
    except ProviderError as exc:
        raise HTTPException(502, exc.message)
    return {"ok": True, "target_soc_percent": body.percent}
