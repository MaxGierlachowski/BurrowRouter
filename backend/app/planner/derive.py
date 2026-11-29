"""Build new plan requests from an existing plan (pin, exclude, preferences, replan)."""

from datetime import datetime
from typing import Any

from app.geo import decode_polyline, project
from app.models import ExcludedCharger, LatLon, PinnedStop, Plan, PlanRequest, Preferences, VehicleStatus, Waypoint


class DeriveError(Exception):
    pass


def base_request(plan: Plan) -> PlanRequest:
    """The user's request without the planner's soft replacements."""
    req = plan.request.model_copy(deep=True)
    req.pinned_stops = [p for p in req.pinned_stops if not p.soft]
    return req


def pin_stop(plan: Plan, index: int, charge_to_percent: float | None = None) -> PlanRequest:
    stop = _stop(plan, index)
    if stop.kind != "charge" or stop.charger is None:
        raise DeriveError("Nur Ladestopps können fixiert werden.")
    req = base_request(plan)
    req.pinned_stops = [p for p in req.pinned_stops if p.charger_id != stop.charger.id]
    req.pinned_stops.append(
        PinnedStop(
            charger_id=stop.charger.id,
            name=stop.charger.name,
            lat=stop.charger.lat,
            lon=stop.charger.lon,
            charge_to_percent=charge_to_percent,
        )
    )
    return req


def pin_charger(
    plan: Plan, charger_id: str, name: str, lat: float, lon: float, charge_to_percent: float | None = None
) -> PlanRequest:
    req = base_request(plan)
    req.pinned_stops = [p for p in req.pinned_stops if p.charger_id != charger_id]
    req.pinned_stops.append(
        PinnedStop(charger_id=charger_id, name=name, lat=lat, lon=lon, charge_to_percent=charge_to_percent)
    )
    req.excluded_chargers = [e for e in req.excluded_chargers if e.charger_id != charger_id]
    return req


def unpin_stop(plan: Plan, index: int) -> PlanRequest:
    stop = _stop(plan, index)
    req = base_request(plan)
    charger_id = stop.charger.id if stop.charger else None
    req.pinned_stops = [p for p in req.pinned_stops if p.charger_id != charger_id]
    return req


def exclude_charger(plan: Plan, charger_id: str, name: str | None, lat: float, lon: float) -> PlanRequest:
    req = base_request(plan)
    req.pinned_stops = [p for p in req.pinned_stops if p.charger_id != charger_id]
    if all(e.charger_id != charger_id for e in req.excluded_chargers):
        req.excluded_chargers.append(ExcludedCharger(charger_id=charger_id, name=name, lat=lat, lon=lon))
    return req


def remove_stop(plan: Plan, index: int) -> PlanRequest:
    stop = _stop(plan, index)
    if stop.kind == "via":
        req = base_request(plan)
        req.via = [v for v in req.via if (v.name or v.query) != stop.name and not _same(v, stop.lat, stop.lon)]
        return req
    if stop.pinned:
        return unpin_stop(plan, index)
    assert stop.charger is not None
    return exclude_charger(plan, stop.charger.id, stop.charger.name, stop.charger.lat, stop.charger.lon)


def update_preferences(plan: Plan, changes: dict[str, Any]) -> PlanRequest:
    req = base_request(plan)
    changes = dict(changes)
    if "depart_at" in changes:
        value = changes.pop("depart_at")
        req.depart_at = datetime.fromisoformat(value) if isinstance(value, str) else value
    if "start_soc_percent" in changes:
        req.start_soc_percent = changes.pop("start_soc_percent")
    merged = {**req.preferences.model_dump(), **changes}
    req.preferences = Preferences.model_validate(merged)
    return req


def replan_from_current(plan: Plan, status: VehicleStatus, phone_location: LatLon | None) -> PlanRequest:
    """Start from the car (or phone) position with the live SoC, keep pinned stops still ahead."""
    req = base_request(plan)
    here = status.location or phone_location
    if here is None:
        raise DeriveError("Aktueller Standort unbekannt.")
    route = decode_polyline(plan.polyline) if plan.polyline else []
    current_km = project((here.lat, here.lon), route).km_along if route else 0.0

    def ahead(lat: float, lon: float) -> bool:
        return not route or project((lat, lon), route).km_along > current_km + 1

    req.origin = Waypoint(lat=here.lat, lon=here.lon, name="Aktuelle Position")
    req.phone_location = phone_location
    req.start_soc_percent = None  # live value
    req.depart_at = None
    req.pinned_stops = [p for p in req.pinned_stops if ahead(p.lat, p.lon)]
    req.via = [v for v in req.via if v.lat is None or v.lon is None or ahead(v.lat, v.lon)]
    return req


def _stop(plan: Plan, index: int):  # type: ignore[no-untyped-def]
    if not 0 <= index < len(plan.stops):
        raise DeriveError(f"Stopp {index} existiert nicht.")
    return plan.stops[index]


def _same(v: Waypoint, lat: float, lon: float) -> bool:
    return v.lat is not None and v.lon is not None and abs(v.lat - lat) < 1e-4 and abs(v.lon - lon) < 1e-4
