from app.context import AppContext
from app.models import Plan, PlanRequest, Waypoint
from app.planner.core import build_plan


async def plan(ctx: AppContext, origin: str | None, destination: str, soc: float | None = 80, **kw: object) -> Plan:
    req = PlanRequest(
        origin=Waypoint(query=origin) if origin else None,
        destination=Waypoint(query=destination),
        start_soc_percent=soc,
        **kw,
    )  # type: ignore[arg-type]
    return await build_plan(ctx, req)


def charge_stops(p: Plan) -> list:  # type: ignore[type-arg]
    return [s for s in p.stops if s.kind == "charge"]
