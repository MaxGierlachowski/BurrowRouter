from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.charger_service import availability
from app.context import AppContext
from app.geo import decode_polyline
from app.geocode import candidates
from app.models import Availability, Charger, NamedPoint, Place
from app.providers.health import ProviderError
from app.routes.deps import get_ctx, load_plan

router = APIRouter(tags=["chargers"])


class ChargerWithAvailability(BaseModel):
    charger: Charger
    availability: Availability


class ChargerDetail(ChargerWithAvailability):
    amenities: list[Place]
    usable_for_routing: bool


def _with_av(ctx: AppContext, chargers: list[Charger]) -> list[ChargerWithAvailability]:
    stale = ctx.settings.availability_stale_after_min
    return [ChargerWithAvailability(charger=c, availability=availability(c, None, stale)) for c in chargers]


@router.get("/chargers")
async def chargers_bbox(bbox: str = Query(description="south,west,north,east"), min_kw: float = 0,
                        ctx: AppContext = Depends(get_ctx)) -> list[ChargerWithAvailability]:
    try:
        s, w, n, e = (float(x) for x in bbox.split(","))
    except ValueError:
        raise HTTPException(400, "bbox muss 'south,west,north,east' sein.")
    if (n - s) * (e - w) > 4:
        raise HTTPException(400, "Ausschnitt zu groß, bitte hineinzoomen.")
    return _with_av(ctx, await ctx.chargers.bbox(s, w, n, e, min_kw))


@router.get("/chargers/along")
async def chargers_along(plan_id: str, leg: int | None = None, corridor_km: float = 5, min_kw: float | None = None,
                         ctx: AppContext = Depends(get_ctx)) -> list[ChargerWithAvailability]:
    plan = load_plan(ctx, plan_id)
    if leg is not None:
        if not 0 <= leg < len(plan.legs):
            raise HTTPException(400, "Leg existiert nicht.")
        route = decode_polyline(plan.legs[leg].polyline)
    else:
        route = decode_polyline(plan.polyline)
    if len(route) < 2:
        return []
    kw = plan.request.preferences.min_charger_power_kw if min_kw is None else min_kw
    return _with_av(ctx, await ctx.chargers.along(route, min(corridor_km, 20), kw))


@router.get("/chargers/{charger_id}")
async def charger_detail(charger_id: str, ctx: AppContext = Depends(get_ctx)) -> ChargerDetail:
    known = ctx.chargers.get(charger_id)
    if known is None:
        raise HTTPException(404, "Station unbekannt (bitte über Karte oder Plan öffnen).")
    charger = await ctx.chargers.refresh(known)
    amenities: list[Place] = []
    for query in ("restaurant", "supermarkt", "toilette"):
        try:
            amenities += await ctx.places.search_near(charger.lat, charger.lon, query, 300)
        except ProviderError:
            break
    unique = {p.id: p for p in amenities}
    return ChargerDetail(
        charger=charger, availability=availability(charger, None, ctx.settings.availability_stale_after_min),
        amenities=sorted(unique.values(), key=lambda p: p.distance_m or 0),
        usable_for_routing=charger.dc_kw() > 0,
    )


@router.get("/places/near")
async def places_near(lat: float, lon: float, q: str, radius_m: float = 300,
                      ctx: AppContext = Depends(get_ctx)) -> list[Place]:
    try:
        return await ctx.places.search_near(lat, lon, q, min(radius_m, 5000))
    except ProviderError as exc:
        raise HTTPException(502, exc.message)


@router.get("/geocode")
async def geocode(q: str, ctx: AppContext = Depends(get_ctx)) -> list[NamedPoint]:
    try:
        return await candidates(ctx.geocoder, q)
    except ProviderError as exc:
        raise HTTPException(502, exc.message)
