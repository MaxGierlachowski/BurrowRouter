"""Route planning: legs, pinned stops, feasibility, enrichment with live charger data."""

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.charger_service import availability
from app.context import AppContext
from app.db import utcnow
from app.geo import Point, cumulative_km, encode_polyline, haversine_km, project, simplify, slice_route
from app.geocode import GeocodeFailed, resolve
from app.models import (
    Alternative,
    Charger,
    Connector,
    ForecastPoint,
    Leg,
    NamedPoint,
    PinnedStop,
    Plan,
    PlanError,
    PlanRequest,
    SourceRef,
    Stop,
    VehicleStatus,
)
from app.providers.health import ProviderError
from app.providers.routing.base import LegRequest, RoutedLeg, RoutingError
from app.vehicle_service import format_age

log = logging.getLogger(__name__)

DETOUR_KMH = 40.0
ASSUMED_PIN_KW = 150.0
MAX_REPLACEMENTS = 2


class PlanningFailed(Exception):
    def __init__(self, error: PlanError):
        super().__init__(error.message)
        self.error = error


@dataclass
class Anchor:
    kind: str  # via | charge | destination
    point: NamedPoint
    pin: PinnedStop | None = None
    km: float = 0.0


@dataclass
class Draft:
    """Intermediate stop before enrichment."""

    kind: str
    name: str
    lat: float
    lon: float
    km: float
    drive_minutes: float  # driving minutes from start until arrival (no charging)
    arrival_kwh: float
    departure_kwh: float
    charge_minutes: float
    power_kw: float | None = None
    operator: str | None = None
    provider_id: str | None = None
    pin: PinnedStop | None = None
    inserted: bool = False
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- public API


async def build_plan(
    ctx: AppContext, request: PlanRequest, base: Plan | None = None, status: str = "current", save: bool = True
) -> Plan:
    """Compute and store a new plan (or a new version of `base`). Never raises for planning problems."""
    now = utcnow()
    plan_id = uuid.uuid4().hex[:12]
    root = base.root_id if base else plan_id
    version = ctx.db.next_version(root) if base else 1
    try:
        plan = await _plan(ctx, request, depth=0)
    except PlanningFailed as exc:
        plan = Plan(
            id=plan_id,
            root_id=root,
            created_at=now,
            request=request,
            feasible=False,
            error=exc.error,
            depart_at=request.depart_at or now,
        )
    plan = plan.model_copy(
        update={
            "id": plan_id,
            "root_id": root,
            "parent_id": base.id if base else None,
            "version": version,
            "status": status,
            "created_at": now,
            "active": bool(base and base.active and status == "current"),
        }
    )
    if save:
        ctx.db.save_plan(plan)
        if plan.destination and status == "current":
            ctx.db.touch_destination(plan.destination.name, plan.destination.lat, plan.destination.lon)
    return plan


# ---------------------------------------------------------------- core


async def _plan(ctx: AppContext, req: PlanRequest, depth: int) -> Plan:
    s, profile = ctx.settings, ctx.profile
    prefs = req.preferences
    now = utcnow()
    depart_at = req.depart_at or now
    assumptions: list[str] = []
    warnings: list[str] = []

    status: VehicleStatus | None = None
    if req.origin is None or req.start_soc_percent is None or prefs.outside_temp_c is None:
        status = await ctx.vehicle.status()

    origin = await _origin(ctx, req, status, warnings)
    destination = await _resolve(ctx, req.destination, "Ziel")
    vias = [await _resolve(ctx, v, "Zwischenziel") for v in req.via]

    start_soc = req.start_soc_percent
    if start_soc is None:
        if status is None or status.soc_percent is None:
            raise PlanningFailed(
                PlanError(
                    code="soc_missing", message="Kein Akkustand verfügbar.", suggestions=["Akkustand manuell eingeben"]
                )
            )
        start_soc = status.soc_percent
        age = f", gemessen vor {format_age(status.age_minutes)}" if status.age_minutes is not None else ""
        assumptions.append(f"Start-Akkustand {start_soc:.0f} % aus Fahrzeugdaten ({status.source}{age}).")
        if status.stale:
            warnings.append(f"Akkustand ist {format_age(status.age_minutes or 0)} alt, Plan nutzt ihn trotzdem.")
        if status.charging_state == "charging":
            note = "Auto lädt gerade"
            if status.target_soc_percent and status.minutes_to_target:
                eta = now + timedelta(minutes=status.minutes_to_target)
                note += f", Ziel {status.target_soc_percent:.0f} % um {eta.astimezone():%H:%M}"
            warnings.append(note + ". Plan basiert auf dem aktuellen Wert.")
    else:
        assumptions.append(f"Start-Akkustand {start_soc:.0f} % vorgegeben.")

    temp = prefs.outside_temp_c
    if temp is None:
        temp = status.outside_temp_c if status and status.outside_temp_c is not None else s.default_outside_temp_c
        assumptions.append(f"Außentemperatur {temp:.0f} °C angenommen.")
    surcharge = profile.surcharge_factor(temp)
    if surcharge > 1:
        assumptions.append(f"Kälteaufschlag {100 * (surcharge - 1):.0f} % auf den Verbrauch angewendet.")
    if temp < 0:
        warnings.append("Unter 0 °C kann der Verbrauch deutlich höher sein.")
    if (depart_at - now).total_seconds() > 15 * 60:
        warnings.append("Abfahrt liegt in der Zukunft: Live-Status der Ladesäulen ist erst bei Abfahrt relevant.")
    if prefs.speed_factor != 1.0:
        assumptions.append(f"Fahrgeschwindigkeit {prefs.speed_factor * 100:.0f} % der üblichen Geschwindigkeit.")
    assumptions.append(f"Fahrzeugprofil {profile.variant}, nutzbar {profile.usable_capacity_kwh:.0f} kWh.")

    excluded_points = [(e.lat, e.lon) for e in req.excluded_chargers]
    excluded_ids = [e.charger_id for e in req.excluded_chargers]
    base_leg = LegRequest(
        origin=(origin.lat, origin.lon),
        destination=(destination.lat, destination.lon),
        start_kwh=profile.soc_to_kwh(start_soc),
        min_kwh_at_destination=profile.soc_to_kwh(prefs.min_soc_at_destination_percent),
        min_kwh_at_stop=profile.soc_to_kwh(prefs.min_soc_at_stop_percent),
        max_charge_kwh=profile.soc_to_kwh(prefs.max_charge_to_percent),
        depart_at=depart_at,
        min_charger_kw=prefs.min_charger_power_kw,
        temp_c=temp,
        speed_factor=prefs.speed_factor,
        avoid_tolls=prefs.avoid_tolls,
        avoid_ferries=prefs.avoid_ferries,
        avoid_motorways=prefs.avoid_motorways,
        avoided_operators=prefs.avoided_operators,
        preferred_operators=prefs.preferred_operators,
        excluded_points=excluded_points,
        excluded_ids=excluded_ids,
    )

    anchors = await _anchors(ctx, req, origin, vias, destination, base_leg)
    routed = await _route_legs(ctx, req, origin, anchors, base_leg)
    plan = await _assemble(ctx, req, origin, destination, start_soc, depart_at, routed, assumptions, warnings)
    if depth < MAX_REPLACEMENTS:
        plan = await _replace_bad_stops(ctx, req, plan, depth)
    return plan


async def _origin(ctx: AppContext, req: PlanRequest, status: VehicleStatus | None, warnings: list[str]) -> NamedPoint:
    if req.origin is not None:
        return await _resolve(ctx, req.origin, "Start")
    if status and status.location:
        if status.location_measured_at and (utcnow() - status.location_measured_at).total_seconds() > 1800:
            age = (utcnow() - status.location_measured_at).total_seconds() / 60
            warnings.append(f"Autostandort ist {format_age(age)} alt. Handystandort als Start möglich.")
        return NamedPoint(name="Autostandort", lat=status.location.lat, lon=status.location.lon)
    if req.phone_location:
        return NamedPoint(name="Handystandort", lat=req.phone_location.lat, lon=req.phone_location.lon)
    raise PlanningFailed(
        PlanError(
            code="origin_missing",
            message="Kein Startpunkt: Autostandort unbekannt.",
            suggestions=["Startadresse eingeben", "Handystandort verwenden"],
        )
    )


async def _resolve(ctx: AppContext, wp: object, label: str) -> NamedPoint:
    from app.models import Waypoint

    assert isinstance(wp, Waypoint)
    try:
        return await resolve(ctx.geocoder, wp)
    except GeocodeFailed as exc:
        raise PlanningFailed(PlanError(code=exc.code, message=f"{label}: {exc.message}", candidates=exc.candidates))
    except ProviderError as exc:
        raise PlanningFailed(
            PlanError(code="geocoding_failed", message=f"{label}: Geocoding fehlgeschlagen ({exc.message}).")
        )


async def _anchors(
    ctx: AppContext,
    req: PlanRequest,
    origin: NamedPoint,
    vias: list[NamedPoint],
    destination: NamedPoint,
    base_leg: LegRequest,
) -> list[Anchor]:
    """Intermediate points in driving order: via points and pinned chargers, then the destination."""
    anchors = [Anchor("via", v) for v in vias]
    anchors += [Anchor("charge", NamedPoint(name=p.name, lat=p.lat, lon=p.lon), pin=p) for p in req.pinned_stops]
    if len(anchors) > 1:
        chain = [(origin.lat, origin.lon), *[(v.lat, v.lon) for v in vias], (destination.lat, destination.lon)]
        geometry: list[Point] = []
        for a, b in zip(chain, chain[1:]):
            leg = await _call(ctx, ctx.routing.drive_leg, _with(base_leg, a, b, base_leg.start_kwh, 0))
            geometry += leg.points
        cum = cumulative_km(geometry)
        for anchor in anchors:
            anchor.km = project((anchor.point.lat, anchor.point.lon), geometry, cum).km_along
        anchors.sort(key=lambda a: a.km)
    return [*anchors, Anchor("destination", destination)]


@dataclass
class Routed:
    drafts: list[Draft]
    route: list[Point]
    distance_km: float
    drive_minutes: float
    arrival_kwh: float


async def _route_legs(
    ctx: AppContext, req: PlanRequest, origin: NamedPoint, anchors: list[Anchor], base_leg: LegRequest
) -> Routed:
    profile, prefs = ctx.profile, req.preferences
    drafts: list[Draft] = []
    route: list[Point] = []
    pos: Point = (origin.lat, origin.lon)
    kwh = base_leg.start_kwh
    km_done = 0.0
    minutes_done = 0.0

    for i, anchor in enumerate(anchors):
        target = (anchor.point.lat, anchor.point.lon)
        min_kwh = base_leg.min_kwh_at_destination if anchor.kind == "destination" else base_leg.min_kwh_at_stop
        leg = await _call(ctx, ctx.routing.plan_leg, _with(base_leg, pos, target, kwh, min_kwh), anchor)
        for stop in leg.stops:
            drafts.append(
                Draft(
                    kind="charge",
                    name=stop.name,
                    lat=stop.lat,
                    lon=stop.lon,
                    km=km_done + stop.km_from_leg_start,
                    drive_minutes=minutes_done + stop.drive_minutes_from_leg_start,
                    arrival_kwh=stop.arrival_kwh,
                    departure_kwh=stop.departure_kwh,
                    charge_minutes=stop.charge_minutes,
                    power_kw=stop.power_kw,
                    operator=stop.operator,
                    provider_id=stop.provider_id,
                    inserted=anchor.kind == "charge",
                    warnings=["Zusätzlicher Ladestopp nötig, um den fixierten Stopp zu erreichen."]
                    if anchor.kind == "charge"
                    else [],
                )
            )
        route += leg.points if not route else leg.points[1:]
        km_done += leg.distance_km
        minutes_done += leg.drive_minutes
        kwh = leg.arrival_kwh
        pos = target
        if anchor.kind == "via":
            drafts.append(Draft("via", anchor.point.name, *target, km_done, minutes_done, kwh, kwh, 0))
        elif anchor.kind == "charge" and anchor.pin:
            nxt = anchors[i + 1]
            depart = await _pinned_departure(ctx, req, anchor.pin, kwh, target, nxt, base_leg)
            charger = await ctx.chargers.match(anchor.pin.lat, anchor.pin.lon)
            power = min(charger.dc_kw() if charger and charger.dc_kw() else ASSUMED_PIN_KW, profile.max_dc_kw)
            warnings = []
            if kwh < base_leg.min_kwh_at_stop - 0.5:
                warnings.append("Ankunft unter der Mindestreserve.")
            if depart >= base_leg.max_charge_kwh - 0.1 and anchor.pin.charge_to_percent is None:
                warnings.append(f"Laden bis zum Maximum von {prefs.max_charge_to_percent:.0f} %.")
            drafts.append(
                Draft(
                    kind="charge",
                    name=anchor.pin.name,
                    lat=anchor.pin.lat,
                    lon=anchor.pin.lon,
                    km=km_done,
                    drive_minutes=minutes_done,
                    arrival_kwh=kwh,
                    departure_kwh=depart,
                    charge_minutes=profile.charge_minutes(profile.kwh_to_soc(kwh), profile.kwh_to_soc(depart), power),
                    power_kw=power,
                    operator=charger.operator if charger else None,
                    provider_id=anchor.pin.charger_id,
                    pin=anchor.pin,
                    warnings=warnings,
                )
            )
            kwh = depart
    return Routed(drafts, route, km_done, minutes_done, kwh)


async def _pinned_departure(
    ctx: AppContext,
    req: PlanRequest,
    pin: PinnedStop,
    arrival_kwh: float,
    here: Point,
    nxt: Anchor,
    base_leg: LegRequest,
) -> float:
    """Charge as little as needed for the next leg plus reserve, capped at max_charge_to_percent."""
    profile = ctx.profile
    cap = base_leg.max_charge_kwh
    if pin.charge_to_percent is not None:
        return max(arrival_kwh, min(profile.soc_to_kwh(pin.charge_to_percent), profile.usable_capacity_kwh))
    reserve = base_leg.min_kwh_at_destination if nxt.kind == "destination" else base_leg.min_kwh_at_stop
    nxt_point = (nxt.point.lat, nxt.point.lon)
    est = await _call(ctx, ctx.routing.drive_leg, _with(base_leg, here, nxt_point, cap, reserve))
    need = est.consumption_kwh + reserve + profile.soc_to_kwh(1)
    return max(arrival_kwh, min(cap, need))


def _with(base: LegRequest, a: Point, b: Point, start_kwh: float, min_dest_kwh: float) -> LegRequest:
    from dataclasses import replace

    return replace(base, origin=a, destination=b, start_kwh=start_kwh, min_kwh_at_destination=min_dest_kwh)


async def _call(ctx: AppContext, fn: object, leg: LegRequest, anchor: Anchor | None = None) -> RoutedLeg:
    try:
        return await fn(leg)  # type: ignore[operator, no-any-return]
    except RoutingError as exc:
        raise PlanningFailed(await _routing_error(ctx, exc, leg, anchor))
    except ProviderError as exc:
        raise PlanningFailed(PlanError(code=exc.code, message=f"Routing nicht möglich: {exc.message}"))


async def _routing_error(ctx: AppContext, exc: RoutingError, leg: LegRequest, anchor: Anchor | None) -> PlanError:
    profile = ctx.profile
    target = f" zum fixierten Stopp {anchor.point.name}" if anchor and anchor.kind == "charge" else ""
    if exc.code == "soc_too_low":
        # emergency radius: down to 2 % instead of the normal reserve
        usable = max(0.0, leg.start_kwh - profile.soc_to_kwh(2))
        radius_km = usable / profile.consumption_at(100, leg.temp_c) * 100
        nearby = await ctx.chargers.near(leg.origin[0], leg.origin[1], max(radius_km, 5) * 1000, min_kw=11)
        nearby = [c for c in nearby if c.compatible][:5]
        return PlanError(
            code="soc_too_low",
            message=f"Akkustand reicht nicht bis zum ersten Schnelllader{target} mit der gewünschten Reserve. "
            f"Bis 2 % Restakku sind es ca. {radius_km:.0f} km.",
            suggestions=["Einen der nahen Lader anfahren", "Mindestreserve am Stopp senken"],
            nearby_chargers=nearby,
        )
    if exc.code == "unreachable":
        return PlanError(
            code="unreachable",
            message=f"Route{target} ist mit den verfügbaren Ladern nicht machbar. {exc.message}",
            suggestions=[
                f"Mindestleistung der Lader senken (aktuell {leg.min_charger_kw:.0f} kW)",
                "AC-Laden an einem Zwischenziel einplanen",
                "Höheres Ladeziel erlauben",
            ],
        )
    return PlanError(code=exc.code, message=f"Routing fehlgeschlagen: {exc.message}")


# ---------------------------------------------------------------- assembly


async def _assemble(
    ctx: AppContext,
    req: PlanRequest,
    origin: NamedPoint,
    destination: NamedPoint,
    start_soc: float,
    depart_at: datetime,
    routed: Routed,
    assumptions: list[str],
    warnings: list[str],
) -> Plan:
    profile, prefs, s = ctx.profile, req.preferences, ctx.settings
    soc = profile.kwh_to_soc
    stops: list[Stop] = []
    charge_total = 0.0
    for idx, d in enumerate(routed.drafts):
        arrival_at = depart_at + timedelta(minutes=d.drive_minutes + charge_total)
        charge_total += d.charge_minutes
        stop = Stop(
            index=idx,
            kind="via" if d.kind == "via" else "charge",
            name=d.name,
            lat=d.lat,
            lon=d.lon,
            power_kw=round(d.power_kw) if d.power_kw else None,
            connector_type="CCS2" if d.kind == "charge" else None,
            arrival_soc_percent=round(soc(d.arrival_kwh), 1),
            departure_soc_percent=round(soc(d.departure_kwh), 1),
            charge_minutes=round(d.charge_minutes),
            arrival_at=arrival_at,
            departure_at=arrival_at + timedelta(minutes=d.charge_minutes),
            distance_from_start_km=round(d.km, 1),
            pinned=d.pin is not None and not d.pin.soft,
            inserted_by_planner=d.inserted,
            warnings=list(d.warnings),
            replaced_reason="Ersatz für eine belegte oder ausgeschlossene Station" if d.pin and d.pin.soft else None,
        )
        if d.kind == "charge":
            stop.charger = await _enrich(ctx, d)
            stop.availability = availability(stop.charger, depart_at, s.availability_stale_after_min)
            if stop.charger.access_note:
                stop.warnings.append(stop.charger.access_note)
            if stop.charger.is_24_7 is False:
                stop.warnings.append("Nicht rund um die Uhr geöffnet.")
            stop.alternatives = await _alternatives(ctx, req, stop, routed.route, depart_at)
        stops.append(stop)

    arrival_soc = round(soc(routed.arrival_kwh), 1)
    plan = Plan(
        id="",
        root_id="",
        created_at=utcnow(),
        request=req,
        feasible=True,
        origin=origin,
        destination=destination,
        start_soc_percent=round(start_soc, 1),
        depart_at=depart_at,
        arrive_at=depart_at + timedelta(minutes=routed.drive_minutes + charge_total),
        total_distance_km=round(routed.distance_km, 1),
        drive_minutes=round(routed.drive_minutes),
        charge_minutes=round(charge_total),
        total_minutes=round(routed.drive_minutes + charge_total),
        arrival_soc_percent=arrival_soc,
        polyline=encode_polyline(simplify(routed.route, 0.15)),
        stops=stops,
        assumptions=assumptions,
        warnings=warnings,
        sources=[ctx.routing.name, *[p.name for p in ctx.chargers.providers]],
    )
    plan.legs = _legs(plan, routed.route)
    plan.forecast = _forecast(plan)
    if arrival_soc < prefs.min_soc_at_destination_percent - 0.5:
        plan.warnings.append(
            f"Ankunft mit {arrival_soc:.0f} % liegt unter dem Wunsch von {prefs.min_soc_at_destination_percent:.0f} %."
        )
    for stop in stops:
        if stop.kind == "charge" and stop.arrival_soc_percent < prefs.min_soc_at_stop_percent - 0.5:
            plan.warnings.append(f"Ankunft an {stop.name} mit {stop.arrival_soc_percent:.0f} % unter der Reserve.")
    return plan


async def _enrich(ctx: AppContext, d: Draft) -> Charger:
    """Attach live data and operator from the charger providers (match within 100 m)."""
    routing_ref = SourceRef(provider=ctx.routing.name, id=d.provider_id or f"{d.lat:.5f},{d.lon:.5f}")
    try:
        found = await ctx.chargers.match(d.lat, d.lon, d.name)
    except Exception:
        log.exception("charger enrichment failed")
        found = None
    if found:
        if routing_ref.id not in {src.id for src in found.sources}:
            found = found.model_copy(update={"sources": [*found.sources, routing_ref]})
        return found
    return Charger(
        id=d.provider_id or f"{ctx.routing.name}:{d.lat:.5f},{d.lon:.5f}",
        sources=[routing_ref],
        name=d.name,
        operator=d.operator,
        lat=d.lat,
        lon=d.lon,
        connectors=[Connector(type="CCS2", max_kw=d.power_kw or ASSUMED_PIN_KW, count=1)],
    )


def _legs(plan: Plan, route: list[Point]) -> list[Leg]:
    """Plan legs between consecutive points (start, stops, destination) with their own polyline."""
    cum = cumulative_km(route)
    marks = [
        (
            plan.origin.name if plan.origin else "Start",
            0.0,
            plan.start_soc_percent or 0.0,
            plan.start_soc_percent or 0.0,
            plan.depart_at,
            plan.depart_at,
            0.0,
        )
    ]
    geom = 0.0
    for st in plan.stops:
        geom = max(geom, project((st.lat, st.lon), route, cum).km_along)
        marks.append(
            (
                st.name,
                st.distance_from_start_km,
                st.arrival_soc_percent,
                st.departure_soc_percent,
                st.arrival_at,
                st.departure_at,
                geom,
            )
        )
    marks.append(
        (
            plan.destination.name if plan.destination else "Ziel",
            plan.total_distance_km,
            plan.arrival_soc_percent or 0.0,
            0.0,
            plan.arrive_at or plan.depart_at,
            plan.depart_at,
            cum[-1],
        )
    )
    legs: list[Leg] = []
    for a, b in zip(marks, marks[1:]):
        legs.append(
            Leg(
                index=len(legs),
                from_name=a[0],
                to_name=b[0],
                distance_km=round(b[1] - a[1], 1),
                drive_minutes=round((b[4] - a[5]).total_seconds() / 60),
                start_soc_percent=a[3],
                arrival_soc_percent=b[2],
                polyline=encode_polyline(simplify(slice_route(route, a[6], max(a[6], b[6])), 0.15)),
            )
        )
    return legs


def _forecast(plan: Plan) -> list[ForecastPoint]:
    """Predicted SoC along the route: knots at stops, linear in between, sampled every 10 km."""
    knots = [(0.0, plan.start_soc_percent or 0.0)]
    for s in plan.stops:
        knots.append((s.distance_from_start_km, s.arrival_soc_percent))
        knots.append((s.distance_from_start_km, s.departure_soc_percent))
    knots.append((plan.total_distance_km, plan.arrival_soc_percent or 0.0))
    points: list[ForecastPoint] = []
    for (k0, s0), (k1, s1) in zip(knots, knots[1:]):
        points.append(ForecastPoint(km=round(k0, 1), soc_percent=round(s0, 1)))
        km = (int(k0 / 10) + 1) * 10.0
        while km < k1:
            points.append(ForecastPoint(km=km, soc_percent=round(s0 + (s1 - s0) * (km - k0) / (k1 - k0), 1)))
            km += 10
    points.append(ForecastPoint(km=round(knots[-1][0], 1), soc_percent=round(knots[-1][1], 1)))
    return points


def predicted_soc(plan: Plan, km: float) -> float | None:
    """Forecast at a route position; at a stop the value after charging counts."""
    pts = plan.forecast
    if not pts:
        return None
    if km <= pts[0].km:
        return pts[0].soc_percent
    best = None
    for a, b in zip(pts, pts[1:]):
        if a.km <= km <= b.km and b.km > a.km:
            best = a.soc_percent + (b.soc_percent - a.soc_percent) * (km - a.km) / (b.km - a.km)
    return best if best is not None else pts[-1].soc_percent


# ---------------------------------------------------------------- alternatives and replacement


async def _alternatives(
    ctx: AppContext, req: PlanRequest, stop: Stop, route: list[Point], depart_at: datetime
) -> list[Alternative]:
    """Up to 3 nearby chargers with an estimated time delta against the chosen stop."""
    profile, prefs = ctx.profile, req.preferences
    if stop.charger is None:
        return []
    cum = cumulative_km(route)
    here = project((stop.lat, stop.lon), route, cum)
    window = slice_route(route, max(0.0, here.km_along - 40), min(cum[-1], here.km_along + 25))
    try:
        nearby = await ctx.chargers.along(window, ctx.settings.corridor_km, prefs.min_charger_power_kw)
    except Exception:
        log.exception("alternatives lookup failed")
        return []
    cons = (
        profile.consumption_at(110 * prefs.speed_factor, prefs.outside_temp_c or ctx.settings.default_outside_temp_c)
        / 100
    )
    arr = profile.soc_to_kwh(stop.arrival_soc_percent)
    dep = profile.soc_to_kwh(stop.departure_soc_percent)
    result = []
    for ch in nearby:
        if _same_station(ch, stop.charger) or _is_excluded(ch, req) or not ch.dc_kw():
            continue
        proj = project((ch.lat, ch.lon), route, cum)
        d_km = proj.km_along - here.km_along
        a_kwh = arr - cons * (d_km + proj.off_route_km - here.off_route_km)
        d_kwh = dep - cons * d_km
        if (
            profile.kwh_to_soc(a_kwh) < prefs.min_soc_at_stop_percent
            or d_kwh > profile.soc_to_kwh(prefs.max_charge_to_percent) + 0.5
        ):
            continue
        kw = min(ch.dc_kw(), profile.max_dc_kw)
        minutes = profile.charge_minutes(profile.kwh_to_soc(a_kwh), profile.kwh_to_soc(max(a_kwh, d_kwh)), kw)
        delta = minutes - stop.charge_minutes + 2 * (proj.off_route_km - here.off_route_km) / DETOUR_KMH * 60
        result.append(
            Alternative(
                charger=ch,
                power_kw=round(kw),
                delta_minutes=round(delta),
                detour_km=round(2 * proj.off_route_km, 1),
                availability=availability(ch, depart_at, ctx.settings.availability_stale_after_min),
            )
        )
    return sorted(result, key=lambda a: a.delta_minutes)[:3]


def _same_station(a: Charger, b: Charger) -> bool:
    if a.id == b.id:
        return True
    return haversine_km((a.lat, a.lon), (b.lat, b.lon)) < 0.1


def _is_excluded(ch: Charger, req: PlanRequest) -> bool:
    ids = {ch.id, *(f"{s.provider}:{s.id}" for s in ch.sources), *(s.id for s in ch.sources)}
    for ex in req.excluded_chargers:
        if ex.charger_id in ids or haversine_km((ch.lat, ch.lon), (ex.lat, ex.lon)) < 0.1:
            return True
    return False


async def _replace_bad_stops(ctx: AppContext, req: PlanRequest, plan: Plan, depth: int) -> Plan:
    """Swap excluded stations, and fully occupied ones if the best alternative costs < N minutes extra."""
    limit = ctx.settings.replace_busy_max_extra_min
    for stop in plan.stops:
        if stop.kind != "charge" or stop.pinned or stop.charger is None or stop.replaced_reason:
            continue
        excluded = _is_excluded(stop.charger, req)
        weak = stop.power_kw is not None and stop.power_kw < req.preferences.min_charger_power_kw - 1
        av = stop.availability
        blocked = av.relevant and av.status in ("busy", "out_of_service")
        if not (excluded or blocked or weak):
            continue
        if excluded:
            reason = "ausgeschlossen"
        elif weak:
            reason = f"nur {stop.power_kw:.0f} kW"
        else:
            reason = f"keine freien Stecker ({av.available}/{av.total})" if av.status == "busy" else "außer Betrieb"
        excluded = excluded or weak  # both must be replaced whatever the extra time
        options = [a for a in stop.alternatives if a.availability.status not in ("busy", "out_of_service")]
        best: Plan | None = None
        for alt in options[:2]:
            pin = PinnedStop(
                charger_id=alt.charger.id, name=alt.charger.name, lat=alt.charger.lat, lon=alt.charger.lon, soft=True
            )
            trial_req = req.model_copy(update={"pinned_stops": [*req.pinned_stops, pin]})
            try:
                trial = await _plan(ctx, trial_req, depth + 1)
            except PlanningFailed:
                continue
            if best is None or trial.total_minutes < best.total_minutes:
                best = trial
        if best is not None:
            delta = best.total_minutes - plan.total_minutes
            if excluded or delta < limit:
                best = best.model_copy(update={"request": req})
                for s2 in best.stops:
                    if s2.replaced_reason:
                        s2.replaced_reason = f"Statt {stop.name} ({reason}), {delta:+.0f} min."
                return best
            stop.warnings.append(f"{stop.name}: {reason}. Beste Alternative wäre {delta:+.0f} min, daher beibehalten.")
        else:
            stop.warnings.append(f"{stop.name}: {reason}, keine brauchbare Alternative gefunden.")
        if excluded:
            plan.warnings.append(f"Ausgeschlossene Station {stop.name} ließ sich nicht ersetzen.")
    return plan
