from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel

from app.context import AppContext
from app.models import LiveState, MapsLink, Plan, PlanDiff, PlanRequest, ReplanRequest
from app.planner import derive, live
from app.planner.core import build_plan
from app.planner.diff import diff_plans
from app.planner.maps_link import maps_links, next_stop_link
from app.routes.deps import get_ctx, load_plan

router = APIRouter(tags=["plans"])


class PlanVersion(BaseModel):
    id: str
    version: int
    status: str
    created_at: str
    arrival_soc_percent: float | None
    total_minutes: float
    stops: int


class MapsLinks(BaseModel):
    links: list[MapsLink]
    next_stop: MapsLink | None


class PinBody(BaseModel):
    charge_to_percent: float | None = None


async def _new_version(ctx: AppContext, base: Plan, req: PlanRequest) -> Plan:
    plan = await build_plan(ctx, req, base=base)
    if base.status == "current":
        ctx.db.save_plan(base.model_copy(update={"status": "superseded", "active": False}))
    return plan


@router.post("/plans")
async def create_plan(req: PlanRequest, ctx: AppContext = Depends(get_ctx)) -> Plan:
    return await build_plan(ctx, req)


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: str, ctx: AppContext = Depends(get_ctx)) -> Plan:
    return load_plan(ctx, plan_id)


@router.get("/plans/{plan_id}/versions")
async def plan_versions(plan_id: str, ctx: AppContext = Depends(get_ctx)) -> list[PlanVersion]:
    plan = load_plan(ctx, plan_id)
    rows = ctx.db.execute("SELECT id FROM plans WHERE root_id = ? ORDER BY version", (plan.root_id,))
    result = []
    for row in rows:
        p = ctx.db.get_plan(row["id"])
        if p:
            result.append(
                PlanVersion(
                    id=p.id,
                    version=p.version,
                    status=p.status,
                    created_at=p.created_at.isoformat(),
                    arrival_soc_percent=p.arrival_soc_percent,
                    total_minutes=p.total_minutes,
                    stops=sum(1 for s in p.stops if s.kind == "charge"),
                )
            )
    return result


@router.post("/plans/{plan_id}/replan")
async def replan(
    plan_id: str, body: ReplanRequest = Body(default_factory=ReplanRequest), ctx: AppContext = Depends(get_ctx)
) -> Plan:
    plan = load_plan(ctx, plan_id)
    if body.from_current_position:
        status = await ctx.vehicle.status(refresh=True)
        try:
            req = derive.replan_from_current(plan, status, body.phone_location)
        except derive.DeriveError as exc:
            raise HTTPException(400, str(exc))
    else:
        req = derive.base_request(plan)
    return await _new_version(ctx, plan, req)


@router.post("/plans/{plan_id}/activate")
async def activate(plan_id: str, ctx: AppContext = Depends(get_ctx)) -> Plan:
    plan = load_plan(ctx, plan_id)
    for other in ctx.db.active_plans():
        ctx.db.save_plan(other.model_copy(update={"active": False}))
    plan = plan.model_copy(update={"active": True})
    ctx.db.save_plan(plan)
    if ctx.vehicle.last:
        await live.check(ctx, plan, await ctx.vehicle.status())
    return plan


@router.post("/plans/{plan_id}/deactivate")
async def deactivate(plan_id: str, ctx: AppContext = Depends(get_ctx)) -> Plan:
    plan = load_plan(ctx, plan_id).model_copy(update={"active": False})
    ctx.db.save_plan(plan)
    return plan


@router.post("/plans/{plan_id}/stops/{index}/pin")
async def pin(
    plan_id: str, index: int, body: PinBody = Body(default_factory=PinBody), ctx: AppContext = Depends(get_ctx)
) -> Plan:
    plan = load_plan(ctx, plan_id)
    try:
        req = derive.pin_stop(plan, index, body.charge_to_percent)
    except derive.DeriveError as exc:
        raise HTTPException(400, str(exc))
    return await _new_version(ctx, plan, req)


@router.post("/plans/{plan_id}/stops/{index}/unpin")
async def unpin(plan_id: str, index: int, ctx: AppContext = Depends(get_ctx)) -> Plan:
    plan = load_plan(ctx, plan_id)
    try:
        req = derive.unpin_stop(plan, index)
    except derive.DeriveError as exc:
        raise HTTPException(400, str(exc))
    return await _new_version(ctx, plan, req)


@router.post("/plans/{plan_id}/chargers/{charger_id}/exclude")
async def exclude(plan_id: str, charger_id: str, ctx: AppContext = Depends(get_ctx)) -> Plan:
    plan = load_plan(ctx, plan_id)
    charger = ctx.chargers.get(charger_id)
    if charger is None:
        for stop in plan.stops:
            if stop.charger and stop.charger.id == charger_id:
                charger = stop.charger
            for alt in stop.alternatives:
                if alt.charger.id == charger_id:
                    charger = alt.charger
    if charger is None:
        raise HTTPException(404, "Station unbekannt.")
    req = derive.exclude_charger(plan, charger.id, charger.name, charger.lat, charger.lon)
    return await _new_version(ctx, plan, req)


@router.post("/plans/{plan_id}/accept")
async def accept(plan_id: str, ctx: AppContext = Depends(get_ctx)) -> Plan:
    """Adopt an assistant proposal as the new current version."""
    plan = load_plan(ctx, plan_id)
    if plan.status != "proposed":
        raise HTTPException(400, "Plan ist kein offener Vorschlag.")
    base = ctx.db.get_plan(plan.parent_id) if plan.parent_id else None
    active = bool(base and base.active)
    if base:
        ctx.db.save_plan(base.model_copy(update={"status": "superseded", "active": False}))
    plan = plan.model_copy(update={"status": "current", "active": active})
    ctx.db.save_plan(plan)
    return plan


@router.post("/plans/{plan_id}/discard")
async def discard(plan_id: str, ctx: AppContext = Depends(get_ctx)) -> Plan:
    plan = load_plan(ctx, plan_id)
    if plan.status != "proposed":
        raise HTTPException(400, "Plan ist kein offener Vorschlag.")
    plan = plan.model_copy(update={"status": "discarded"})
    ctx.db.save_plan(plan)
    return plan


@router.get("/plans/{plan_id}/diff")
async def plan_diff(plan_id: str, base: str | None = None, ctx: AppContext = Depends(get_ctx)) -> PlanDiff:
    plan = load_plan(ctx, plan_id)
    base_id = base or plan.parent_id
    if not base_id:
        raise HTTPException(400, "Kein Vergleichsplan.")
    return diff_plans(load_plan(ctx, base_id), plan)


@router.get("/plans/{plan_id}/live")
async def plan_live(plan_id: str, ctx: AppContext = Depends(get_ctx)) -> LiveState:
    plan = load_plan(ctx, plan_id)
    status = await ctx.vehicle.status()  # cached, polls only after the configured interval
    return await live.check(ctx, plan, status)


@router.get("/maps-link/{plan_id}")
async def maps_link(plan_id: str, part: int | None = None, ctx: AppContext = Depends(get_ctx)) -> MapsLinks:
    plan = load_plan(ctx, plan_id)
    links = maps_links(plan, ctx.settings.maps_max_waypoints)
    if part is not None:
        links = [link for link in links if link.part == part]
    return MapsLinks(links=links, next_stop=next_stop_link(plan))


@router.get("/destinations/recent")
async def recent_destinations(ctx: AppContext = Depends(get_ctx)) -> list[dict[str, object]]:
    return ctx.db.recent_destinations()
