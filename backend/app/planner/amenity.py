"""Find a charging stop next to an amenity ("McDonald's ungefähr nach der Hälfte")."""

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from app.context import AppContext
from app.geo import cumulative_km, decode_polyline, haversine_km, project, slice_route
from app.geocode import GeocodeFailed
from app.models import Charger, Place, Plan
from app.planner.core import build_plan
from app.planner.derive import pin_charger

log = logging.getLogger(__name__)

MAX_DETOUR_MIN = 10.0
DETOUR_KMH = 40.0
MAX_FULL_PLANS = 4


@dataclass
class Candidate:
    charger: Charger
    place: Place
    km: float
    plan: Plan | None = None


@dataclass
class AmenityResult:
    found: bool
    message: str
    window_km: tuple[float, float]
    radius_m: int
    best: Candidate | None = None
    alternatives: list[Candidate] = field(default_factory=list)
    attempts: list[str] = field(default_factory=list)


async def windows(ctx: AppContext, plan: Plan, hint: dict[str, Any]) -> list[tuple[float, float, int]]:
    """Search windows (start_km, end_km, radius_m) from narrow to wide."""
    total = plan.total_distance_km
    if "after_km" in hint:
        k = float(hint["after_km"])
        return [(k - 30, k + 30, 300), (k - 60, k + 60, 500)]
    if "near_city" in hint:
        from app.geocode import candidates

        found = await candidates(ctx.geocoder, str(hint["near_city"]))
        if not found:
            raise GeocodeFailed("not_found", f"„{hint['near_city']}“ wurde nicht gefunden.")
        route = decode_polyline(plan.polyline)
        cum = cumulative_km(route)
        proj = project((found[0].lat, found[0].lon), route, cum)
        k = proj.km_along * total / (cum[-1] or 1)
        return [(k - 30, k + 30, 300), (k - 50, k + 50, 500)]
    f = float(hint.get("fraction_of_route", 0.5))
    return [(total * (f - 0.15), total * (f + 0.15), 300), (total * (f - 0.25), total * (f + 0.25), 500)]


async def find_amenity_stop(ctx: AppContext, plan: Plan, query: str, hint: dict[str, Any]) -> AmenityResult:
    if not plan.feasible or not plan.polyline:
        return AmenityResult(False, "Der Basisplan ist nicht machbar.", (0, 0), 0)
    route = decode_polyline(plan.polyline)
    cum = cumulative_km(route)
    scale = plan.total_distance_km / (cum[-1] or 1)
    prefs = plan.request.preferences
    attempts: list[str] = []
    result = AmenityResult(False, "", (0, 0), 0, attempts=attempts)
    for start_km, end_km, radius in await windows(ctx, plan, hint):
        start_km, end_km = max(0.0, start_km), min(plan.total_distance_km, end_km)
        result.window_km, result.radius_m = (round(start_km), round(end_km)), radius
        segment = slice_route(route, start_km / scale, end_km / scale)
        chargers = await ctx.chargers.along(segment, ctx.settings.corridor_km, prefs.min_charger_power_kw)
        candidates: list[Candidate] = []
        for ch in chargers:
            if not ch.dc_kw() or any(e.charger_id == ch.id for e in plan.request.excluded_chargers):
                continue
            proj = project((ch.lat, ch.lon), route, cum)
            if 2 * proj.off_route_km / DETOUR_KMH * 60 > MAX_DETOUR_MIN:
                continue
            km = proj.km_along * scale
            eta = plan.depart_at + timedelta(minutes=plan.total_minutes * km / (plan.total_distance_km or 1))
            places = await ctx.places.search_near(ch.lat, ch.lon, query, radius, at=eta)
            places = [p for p in places if p.open_at_arrival is not False]
            if places:
                candidates.append(Candidate(ch, places[0], km))
        attempts.append(f"km {start_km:.0f} bis {end_km:.0f}, Umkreis {radius} m: {len(candidates)} Treffer")
        if candidates:
            await _rank(ctx, plan, candidates)
            feasible = [c for c in candidates if c.plan and c.plan.feasible]
            if feasible:
                result.found = True
                result.best = feasible[0]
                result.alternatives = feasible[1:3]
                result.message = f"{len(feasible)} passende Ladestation(en) mit {query} gefunden."
                return result
    result.message = f"Keine Ladestation mit {query} im Umkreis von {result.radius_m} m im Suchfenster gefunden."
    return result


async def _rank(ctx: AppContext, plan: Plan, candidates: list[Candidate]) -> None:
    """Rank by total travel time of the resulting plan (candidate pinned as a stop)."""
    mid = sum(c.km for c in candidates) / len(candidates)
    candidates.sort(key=lambda c: (abs(c.km - mid), -c.charger.dc_kw()))
    for cand in candidates[:MAX_FULL_PLANS]:
        req = pin_charger(plan, cand.charger.id, cand.charger.name, cand.charger.lat, cand.charger.lon)
        cand.plan = await build_plan(ctx, req, base=plan, status="proposed")
    candidates.sort(key=lambda c: (c.plan is None or not c.plan.feasible, c.plan.total_minutes if c.plan else 1e9))
    for cand in candidates:
        cand.place.distance_m = round(
            haversine_km((cand.place.lat, cand.place.lon), (cand.charger.lat, cand.charger.lon)) * 1000
        )
