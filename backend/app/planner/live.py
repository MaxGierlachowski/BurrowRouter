"""Live mode: compare real SoC with the forecast at the car's position."""

import time

from app.charger_service import availability
from app.context import AppContext
from app.db import utcnow
from app.geo import decode_polyline, project
from app.models import Charger, LiveAlert, LiveState, Plan, VehicleStatus
from app.planner.core import predicted_soc

DEVIATION_ALERT_PP = 5.0
AVAILABILITY_REFRESH_S = 600  # live availability of the next stop costs a paid request


async def check(ctx: AppContext, plan: Plan, status: VehicleStatus) -> LiveState:
    state = LiveState(plan_id=plan.id, active=plan.active, checked_at=utcnow())
    if status.soc_percent is None or status.location is None or not plan.polyline:
        return state
    route = decode_polyline(plan.polyline)
    proj = project((status.location.lat, status.location.lon), route)
    # scale geometry km to the plan's distance (the polyline is simplified and excludes detours)
    geom_total = project(route[-1], route).km_along or 1
    km = proj.km_along * plan.total_distance_km / geom_total
    predicted = predicted_soc(plan, km)
    state.km_along_route = round(km, 1)
    state.actual_soc_percent = status.soc_percent
    state.predicted_soc_percent = round(predicted, 1) if predicted is not None else None
    if predicted is not None:
        state.deviation_percent = round(status.soc_percent - predicted, 1)

    alerts: list[LiveAlert] = []
    charging = status.charging_state == "charging"
    if state.deviation_percent is not None and state.deviation_percent < -DEVIATION_ALERT_PP and not charging:
        alerts.append(
            LiveAlert(
                code="soc_below_forecast",
                message=f"Akku sinkt schneller als geplant: {status.soc_percent:.0f} % statt "
                f"{predicted:.0f} % laut Plan.",
            )
        )
    ahead = [s for s in plan.stops if s.kind == "charge" and s.distance_from_start_km > km + 0.5]
    if ahead:
        nxt = ahead[0]
        state.next_stop_index = nxt.index
        if predicted is not None:
            arrival = status.soc_percent - (predicted - nxt.arrival_soc_percent)
            state.predicted_arrival_soc_next_stop = round(arrival, 1)
            if arrival < plan.request.preferences.min_soc_at_stop_percent:
                alerts.append(
                    LiveAlert(
                        code="next_stop_below_min",
                        message=f"Ankunft an {nxt.name} voraussichtlich nur mit {arrival:.0f} %.",
                    )
                )
        if nxt.charger:
            fresh = await _next_stop_charger(ctx, plan.id, nxt.charger)
            av = availability(fresh, None, ctx.settings.availability_stale_after_min)
            if av.status in ("busy", "out_of_service"):
                text = "alle Stecker belegt" if av.status == "busy" else "außer Betrieb"
                alerts.append(LiveAlert(code="next_stop_unavailable", message=f"{nxt.name}: {text}."))
    state.alerts = alerts
    ctx.db.add_live_check(
        plan.id, {**state.model_dump(mode="json"), "lat": status.location.lat, "lon": status.location.lon}
    )
    return state


async def on_snapshot(ctx: AppContext, status: VehicleStatus) -> None:
    for plan in ctx.db.active_plans():
        await check(ctx, plan, status)


async def _next_stop_charger(ctx: AppContext, plan_id: str, charger: Charger) -> Charger:
    """Fresh station data at most every 10 minutes per plan and station."""
    cache: dict[str, tuple[float, Charger]] = ctx.extras.setdefault("live_chargers", {})  # type: ignore[assignment]
    key = f"{plan_id}:{charger.id}"
    hit = cache.get(key)
    if hit and time.monotonic() - hit[0] < AVAILABILITY_REFRESH_S:
        return hit[1]
    fresh = await ctx.chargers.refresh(charger)
    cache[key] = (time.monotonic(), fresh)
    return fresh
