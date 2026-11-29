"""Structured diff between two plans, with a one-line German summary."""

from app.geo import haversine_km
from app.models import Plan, PlanDiff, Stop, StopChange


def _match(a: Stop, others: list[Stop]) -> Stop | None:
    for b in others:
        if a.kind == b.kind and (
            (a.charger and b.charger and a.charger.id == b.charger.id)
            or haversine_km((a.lat, a.lon), (b.lat, b.lon)) < 0.1
        ):
            return b
    return None


def diff_plans(base: Plan, proposed: Plan) -> PlanDiff:
    changes: list[StopChange] = []
    for stop in proposed.stops:
        twin = _match(stop, base.stops)
        if twin is None:
            changes.append(
                StopChange(
                    change="added",
                    name=stop.name,
                    detail=f"{stop.arrival_soc_percent:.0f} % → {stop.departure_soc_percent:.0f} %, "
                    f"{stop.charge_minutes:.0f} min",
                )
            )
        elif (
            abs(twin.charge_minutes - stop.charge_minutes) >= 1
            or abs(twin.departure_soc_percent - stop.departure_soc_percent) >= 1
        ):
            changes.append(
                StopChange(
                    change="changed",
                    name=stop.name,
                    detail=f"Laden bis {stop.departure_soc_percent:.0f} % statt {twin.departure_soc_percent:.0f} %, "
                    f"{stop.charge_minutes:.0f} statt {twin.charge_minutes:.0f} min",
                )
            )
    for stop in base.stops:
        if _match(stop, proposed.stops) is None:
            changes.append(StopChange(change="removed", name=stop.name, detail="entfällt"))

    charge_base = sum(1 for s in base.stops if s.kind == "charge")
    charge_new = sum(1 for s in proposed.stops if s.kind == "charge")
    stops_delta = charge_new - charge_base
    delta_min = proposed.total_minutes - base.total_minutes
    delta_soc = None
    if base.arrival_soc_percent is not None and proposed.arrival_soc_percent is not None:
        delta_soc = round(proposed.arrival_soc_percent - base.arrival_soc_percent, 1)

    parts = []
    if not proposed.feasible:
        parts.append("Vorschlag nicht machbar")
    if stops_delta:
        parts.append(f"{stops_delta:+d} Stopp" + ("s" if abs(stops_delta) > 1 else ""))
    elif any(c.change in ("added", "removed") for c in changes):
        parts.append("anderer Stopp")
    parts.append(f"{delta_min:+.0f} min")
    if proposed.arrival_soc_percent is not None and base.arrival_soc_percent is not None:
        parts.append(f"Ankunft {proposed.arrival_soc_percent:.0f} % statt {base.arrival_soc_percent:.0f} %")
    return PlanDiff(
        base_plan_id=base.id,
        proposed_plan_id=proposed.id,
        summary=" · ".join(parts),
        stops_delta=stops_delta,
        delta_total_minutes=delta_min,
        delta_arrival_soc_percent=delta_soc,
        base_arrival_soc_percent=base.arrival_soc_percent,
        proposed_arrival_soc_percent=proposed.arrival_soc_percent,
        changes=changes,
    )
