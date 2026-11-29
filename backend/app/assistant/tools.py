"""Tools the assistant may call. All numbers come from here, never from the model."""

import json
import re
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError

from app.charger_service import availability
from app.context import AppContext
from app.geo import decode_polyline, project
from app.geocode import GeocodeFailed, candidates
from app.models import Availability, Charger, Plan, PlanRequest, Preferences, Waypoint
from app.planner import derive
from app.planner.amenity import find_amenity_stop
from app.planner.core import build_plan
from app.planner.diff import diff_plans
from app.providers.health import ProviderError

LOCAL_TZ = ZoneInfo("Europe/Vienna")


def clean(value: str | None, limit: int = 60) -> str | None:
    """Third-party text (names, addresses) as plain data: no control chars, no markup, short."""
    if value is None:
        return None
    value = re.sub(r"[\x00-\x1f<>{}\[\]`]", " ", value)
    return re.sub(r"\s+", " ", value).strip()[:limit]


def local_time(dt: datetime | None) -> str | None:
    return dt.astimezone(LOCAL_TZ).strftime("%H:%M") if dt else None


def availability_text(av: Availability) -> str:
    if av.status == "unknown" or av.available is None:
        return "unbekannt"
    text = f"{av.available}/{av.total} frei"
    if av.status == "out_of_service":
        text = "außer Betrieb"
    if av.probable:
        text += " (vermutlich, Daten alt)"
    if not av.relevant:
        text += " (erst bei Abfahrt relevant)"
    return text


def plan_summary(plan: Plan) -> dict[str, Any]:
    if not plan.feasible:
        return {
            "plan_id": plan.id,
            "feasible": False,
            "error": plan.error.message if plan.error else "unbekannt",
            "suggestions": plan.error.suggestions if plan.error else [],
            "candidates": [clean(c.name) for c in plan.error.candidates] if plan.error else [],
        }
    prefs = plan.request.preferences
    return {
        "plan_id": plan.id,
        "feasible": True,
        "from": clean(plan.origin.name if plan.origin else None),
        "to": clean(plan.destination.name if plan.destination else None),
        "distance_km": round(plan.total_distance_km),
        "drive_min": round(plan.drive_minutes),
        "charge_min": round(plan.charge_minutes),
        "total_min": round(plan.total_minutes),
        "depart": local_time(plan.depart_at),
        "depart_iso": plan.depart_at.isoformat(),
        "arrive": local_time(plan.arrive_at),
        "start_soc_percent": round(plan.start_soc_percent or 0),
        "arrival_soc_percent": round(plan.arrival_soc_percent or 0),
        "charging_stops": [
            {
                "index": s.index,
                "charger_id": s.charger.id if s.charger else None,
                "name": clean(s.name),
                "operator": clean(s.charger.operator if s.charger else None),
                "km": round(s.distance_from_start_km),
                "power_kw": s.power_kw,
                "arrival_soc_percent": round(s.arrival_soc_percent),
                "departure_soc_percent": round(s.departure_soc_percent),
                "charge_min": round(s.charge_minutes),
                "arrival": local_time(s.arrival_at),
                "availability": availability_text(s.availability),
                "pinned": s.pinned,
            }
            for s in plan.stops
            if s.kind == "charge"
        ],
        "via": [clean(s.name) for s in plan.stops if s.kind == "via"],
        "preferences": {
            "min_soc_at_stop_percent": prefs.min_soc_at_stop_percent,
            "min_soc_at_destination_percent": prefs.min_soc_at_destination_percent,
            "max_charge_to_percent": prefs.max_charge_to_percent,
            "min_charger_power_kw": prefs.min_charger_power_kw,
        },
        "excluded_chargers": [clean(e.name) for e in plan.request.excluded_chargers],
        "warnings": plan.warnings[:3],
    }


def charger_summary(ch: Charger, av: Availability) -> dict[str, Any]:
    return {
        "charger_id": ch.id,
        "name": clean(ch.name),
        "operator": clean(ch.operator),
        "max_kw": round(ch.dc_kw() or max((c.max_kw for c in ch.connectors), default=0)),
        "availability": availability_text(av),
    }


# ---------------------------------------------------------------- schemas


class PositionHint(BaseModel):
    fraction_of_route: float | None = Field(None, ge=0, le=1)
    near_city: str | None = None
    after_km: float | None = Field(None, ge=0)


class PlanRouteInput(BaseModel):
    origin: str | None = None
    destination: str
    via: list[str] = []
    start_soc_percent: float | None = Field(None, ge=0, le=100)
    depart_at: datetime | None = None
    preferences: dict[str, Any] = {}


class FindChargersInput(BaseModel):
    near: dict[str, float] | None = None
    along_plan_leg: dict[str, Any] | None = None
    min_kw: float = 100
    operator: str | None = None
    max_detour_min: float = 10


class PlacesInput(BaseModel):
    lat: float
    lon: float
    query: str
    radius_m: float = Field(300, le=5000)


class AmenityInput(BaseModel):
    plan_id: str
    amenity_query: str
    position_hint: PositionHint = PositionHint(fraction_of_route=0.5)


class ConstrainInput(BaseModel):
    plan_id: str
    charger_id: str
    charge_to_percent: float | None = Field(None, ge=10, le=100)


class RemoveStopInput(BaseModel):
    plan_id: str
    stop_index: int


class ExcludeInput(BaseModel):
    plan_id: str
    charger_id: str


class PreferencesInput(BaseModel):
    plan_id: str
    changes: dict[str, Any]


class PlanIdInput(BaseModel):
    plan_id: str


class GeocodeInput(BaseModel):
    query: str


def _schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


PREF_PROPS = {k: v for k, v in Preferences.model_json_schema()["properties"].items()}
POSITION_HINT = {
    "type": "object",
    "description": "Genau eines: fraction_of_route (0..1), near_city (Ortsname) oder after_km.",
    "properties": {
        "fraction_of_route": {"type": "number"},
        "near_city": {"type": "string"},
        "after_km": {"type": "number"},
    },
    "additionalProperties": False,
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_vehicle_status",
        "description": "Aktueller Akkustand, Reichweite, Ladezustand und Alter der Daten.",
        "input_schema": _schema({}, []),
    },
    {
        "name": "geocode",
        "description": "Ort oder Adresse suchen. Liefert Kandidaten mit Koordinaten.",
        "input_schema": _schema({"query": {"type": "string"}}, ["query"]),
    },
    {
        "name": "get_plan",
        "description": "Kompakte Zusammenfassung eines Plans.",
        "input_schema": _schema({"plan_id": {"type": "string"}}, ["plan_id"]),
    },
    {
        "name": "plan_route",
        "description": "Neuen Plan berechnen (Vorschlag). Ohne origin startet er am Autostandort, ohne "
        "start_soc_percent mit dem Live-Akkustand.",
        "input_schema": _schema(
            {
                "origin": {"type": "string"},
                "destination": {"type": "string"},
                "via": {"type": "array", "items": {"type": "string"}},
                "start_soc_percent": {"type": "number"},
                "depart_at": {"type": "string", "description": "ISO 8601"},
                "preferences": {"type": "object", "properties": PREF_PROPS},
            },
            ["destination"],
        ),
    },
    {
        "name": "find_chargers",
        "description": "Ladestationen nahe einem Punkt (near: {lat, lon}) oder entlang eines Plan-Abschnitts "
        "(along_plan_leg: {plan_id, leg}).",
        "input_schema": _schema(
            {
                "near": {"type": "object", "properties": {"lat": {"type": "number"}, "lon": {"type": "number"}}},
                "along_plan_leg": {
                    "type": "object",
                    "properties": {"plan_id": {"type": "string"}, "leg": {"type": "integer"}},
                },
                "min_kw": {"type": "number"},
                "operator": {"type": "string"},
                "max_detour_min": {"type": "number"},
            },
            [],
        ),
    },
    {
        "name": "find_places_near",
        "description": "Orte wie McDonald's, Supermarkt oder Toilette im Umkreis.",
        "input_schema": _schema(
            {
                "lat": {"type": "number"},
                "lon": {"type": "number"},
                "query": {"type": "string"},
                "radius_m": {"type": "number"},
            },
            ["lat", "lon", "query"],
        ),
    },
    {
        "name": "find_chargers_with_amenity",
        "description": "Ladestopp an einer Station mit einer Einrichtung (z. B. McDonald's) im Umkreis von 300 m "
        "suchen und als Vorschlag einplanen. Liefert den besten Vorschlag plus Alternativen.",
        "input_schema": _schema(
            {"plan_id": {"type": "string"}, "amenity_query": {"type": "string"}, "position_hint": POSITION_HINT},
            ["plan_id", "amenity_query"],
        ),
    },
    {
        "name": "constrain_stop",
        "description": "Station als fixen Ladestopp einplanen (Vorschlag), optional mit Ladeziel.",
        "input_schema": _schema(
            {"plan_id": {"type": "string"}, "charger_id": {"type": "string"}, "charge_to_percent": {"type": "number"}},
            ["plan_id", "charger_id"],
        ),
    },
    {
        "name": "remove_stop",
        "description": "Stopp entfernen (Vorschlag). Automatische Stopps werden dabei ausgeschlossen.",
        "input_schema": _schema(
            {"plan_id": {"type": "string"}, "stop_index": {"type": "integer"}}, ["plan_id", "stop_index"]
        ),
    },
    {
        "name": "exclude_charger",
        "description": "Station für diesen Plan nie verwenden (Vorschlag).",
        "input_schema": _schema(
            {"plan_id": {"type": "string"}, "charger_id": {"type": "string"}}, ["plan_id", "charger_id"]
        ),
    },
    {
        "name": "update_preferences",
        "description": "Präferenzen ändern und neu planen (Vorschlag). changes darf Felder der Präferenzen sowie "
        "depart_at (ISO 8601) und start_soc_percent enthalten.",
        "input_schema": _schema(
            {
                "plan_id": {"type": "string"},
                "changes": {
                    "type": "object",
                    "properties": {
                        **PREF_PROPS,
                        "depart_at": {"type": "string"},
                        "start_soc_percent": {"type": "number"},
                    },
                },
            },
            ["plan_id", "changes"],
        ),
    },
]


# ---------------------------------------------------------------- runner


class ToolRunner:
    def __init__(self, ctx: AppContext, base: Plan | None):
        self.ctx = ctx
        self.base = base
        self.proposal: Plan | None = None
        self.results: list[str] = []
        self._failed: set[str] = set()

    async def run(self, name: str, raw: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        signature = f"{name}:{json.dumps(raw, sort_keys=True, default=str)}"
        if signature in self._failed:
            return {
                "error": "Dieser Aufruf ist gerade mit denselben Parametern fehlgeschlagen. Nicht wiederholen, "
                "sondern dem Nutzer den Fehler erklären."
            }, True
        handler = getattr(self, f"_t_{name}", None)
        if handler is None:
            return {"error": f"Unbekanntes Tool {name}."}, True
        try:
            result = await handler(raw)
            is_error = "error" in result
        except ValidationError as exc:
            result, is_error = {"error": f"Ungültige Parameter: {exc.errors()[0]['msg']}"}, True
        except (derive.DeriveError, GeocodeFailed) as exc:
            result, is_error = {"error": str(exc)}, True
        except ProviderError as exc:
            result, is_error = {"error": f"Datenquelle {exc.provider} nicht verfügbar: {exc.message}"}, True
        if is_error:
            self._failed.add(signature)
        self.results.append(json.dumps(result, ensure_ascii=False, default=str))
        return result, is_error

    # -- helpers --

    def _plan(self, plan_id: str) -> Plan:
        plan = self.ctx.db.get_plan(plan_id)
        if plan is None:
            raise derive.DeriveError(f"Plan {plan_id} existiert nicht.")
        return plan

    async def _propose(self, base: Plan | None, req: PlanRequest) -> dict[str, Any]:
        plan = await build_plan(self.ctx, req, base=base, status="proposed")
        summary = plan_summary(plan)
        if plan.feasible:
            self.proposal = plan
            reference = self.base or base
            if reference is not None:
                d = diff_plans(reference, plan)
                summary["diff"] = {
                    "summary": d.summary,
                    "delta_total_min": d.delta_total_minutes,
                    "delta_arrival_soc_percent": d.delta_arrival_soc_percent,
                    "stops_delta": d.stops_delta,
                }
        else:
            summary["note"] = "Nicht machbar, daher kein Vorschlag erstellt."
        return summary

    def _known_charger(self, plan: Plan, charger_id: str) -> Charger:
        ch = self.ctx.chargers.get(charger_id)
        if ch:
            return ch
        for stop in plan.stops:
            if stop.charger and stop.charger.id == charger_id:
                return stop.charger
            for alt in stop.alternatives:
                if alt.charger.id == charger_id:
                    return alt.charger
        raise derive.DeriveError(f"Station {charger_id} ist unbekannt. Zuerst mit find_chargers suchen.")

    # -- tools --

    async def _t_get_vehicle_status(self, raw: dict[str, Any]) -> dict[str, Any]:
        st = await self.ctx.vehicle.status()
        return {
            "soc_percent": st.soc_percent,
            "range_km": st.range_km,
            "charging_state": st.charging_state,
            "age_minutes": round(st.age_minutes) if st.age_minutes is not None else None,
            "source": st.source,
            "stale": st.stale,
        }

    async def _t_geocode(self, raw: dict[str, Any]) -> dict[str, Any]:
        args = GeocodeInput.model_validate(raw)
        found = await candidates(self.ctx.geocoder, args.query)
        return {"candidates": [{"name": clean(c.name), "lat": round(c.lat, 5), "lon": round(c.lon, 5)} for c in found]}

    async def _t_get_plan(self, raw: dict[str, Any]) -> dict[str, Any]:
        return plan_summary(self._plan(PlanIdInput.model_validate(raw).plan_id))

    async def _t_plan_route(self, raw: dict[str, Any]) -> dict[str, Any]:
        args = PlanRouteInput.model_validate(raw)
        prefs = self.base.request.preferences.model_dump() if self.base else {}
        req = PlanRequest(
            origin=Waypoint(query=args.origin) if args.origin else None,
            destination=Waypoint(query=args.destination),
            via=[Waypoint(query=v) for v in args.via],
            start_soc_percent=args.start_soc_percent,
            depart_at=args.depart_at,
            preferences=Preferences.model_validate({**prefs, **args.preferences}),
        )
        return await self._propose(self.base, req)

    async def _t_find_chargers(self, raw: dict[str, Any]) -> dict[str, Any]:
        args = FindChargersInput.model_validate(raw)
        stale = self.ctx.settings.availability_stale_after_min
        corridor = max(0.5, args.max_detour_min / 60 * 40 / 2)
        if args.along_plan_leg:
            plan = self._plan(str(args.along_plan_leg.get("plan_id")))
            leg = args.along_plan_leg.get("leg")
            route = decode_polyline(plan.legs[int(leg)].polyline if leg is not None and plan.legs else plan.polyline)
            found = await self.ctx.chargers.along(route, corridor, args.min_kw)
        elif args.near:
            found = await self.ctx.chargers.near(args.near["lat"], args.near["lon"], 15000, args.min_kw)
            route = []
        else:
            return {"error": "near oder along_plan_leg angeben."}
        if args.operator:
            found = [c for c in found if args.operator.lower() in (c.operator or "").lower()]
        out = []
        for ch in found[:10]:
            item = charger_summary(ch, availability(ch, None, stale))
            if route:
                proj = project((ch.lat, ch.lon), route)
                item["detour_km"] = round(2 * proj.off_route_km, 1)
            out.append(item)
        return {"chargers": out}

    async def _t_find_places_near(self, raw: dict[str, Any]) -> dict[str, Any]:
        args = PlacesInput.model_validate(raw)
        found = await self.ctx.places.search_near(args.lat, args.lon, args.query, args.radius_m)
        return {
            "places": [
                {"name": clean(p.name), "distance_m": p.distance_m, "open": p.open_at_arrival} for p in found[:8]
            ]
        }

    async def _t_find_chargers_with_amenity(self, raw: dict[str, Any]) -> dict[str, Any]:
        args = AmenityInput.model_validate(raw)
        plan = self._plan(args.plan_id)
        hint = {k: v for k, v in args.position_hint.model_dump().items() if v is not None} or {"fraction_of_route": 0.5}
        res = await find_amenity_stop(self.ctx, plan, args.amenity_query, hint)
        out: dict[str, Any] = {
            "found": res.found,
            "message": res.message,
            "search_window_km": list(res.window_km),
            "radius_m": res.radius_m,
            "attempts": res.attempts,
        }
        reference = self.base or plan

        def describe(c: Any) -> dict[str, Any]:
            stop = next((s for s in c.plan.stops if s.charger and s.charger.id == c.charger.id), None)
            d = diff_plans(reference, c.plan)
            return {
                "plan_id": c.plan.id,
                "charger_id": c.charger.id,
                "charger": clean(c.charger.name),
                "operator": clean(c.charger.operator),
                "max_kw": round(c.charger.dc_kw()),
                "amenity": clean(c.place.name),
                "amenity_distance_m": c.place.distance_m,
                "km": round(stop.distance_from_start_km) if stop else round(c.km),
                "arrival_soc_percent": round(stop.arrival_soc_percent) if stop else None,
                "departure_soc_percent": round(stop.departure_soc_percent) if stop else None,
                "charge_min": round(stop.charge_minutes) if stop else None,
                "availability": availability_text(stop.availability) if stop else "unbekannt",
                "destination_arrival_soc_percent": round(c.plan.arrival_soc_percent or 0),
                "total_min": round(c.plan.total_minutes),
                "diff": {
                    "summary": d.summary,
                    "delta_total_min": d.delta_total_minutes,
                    "delta_arrival_soc_percent": d.delta_arrival_soc_percent,
                },
            }

        if res.best and res.best.plan:
            self.proposal = res.best.plan
            out["best"] = describe(res.best)
            out["alternatives"] = [describe(c) for c in res.alternatives if c.plan]
        return out

    async def _t_constrain_stop(self, raw: dict[str, Any]) -> dict[str, Any]:
        args = ConstrainInput.model_validate(raw)
        plan = self._plan(args.plan_id)
        ch = self._known_charger(plan, args.charger_id)
        return await self._propose(
            plan, derive.pin_charger(plan, ch.id, ch.name, ch.lat, ch.lon, args.charge_to_percent)
        )

    async def _t_remove_stop(self, raw: dict[str, Any]) -> dict[str, Any]:
        args = RemoveStopInput.model_validate(raw)
        plan = self._plan(args.plan_id)
        return await self._propose(plan, derive.remove_stop(plan, args.stop_index))

    async def _t_exclude_charger(self, raw: dict[str, Any]) -> dict[str, Any]:
        args = ExcludeInput.model_validate(raw)
        plan = self._plan(args.plan_id)
        ch = self._known_charger(plan, args.charger_id)
        return await self._propose(plan, derive.exclude_charger(plan, ch.id, ch.name, ch.lat, ch.lon))

    async def _t_update_preferences(self, raw: dict[str, Any]) -> dict[str, Any]:
        args = PreferencesInput.model_validate(raw)
        plan = self._plan(args.plan_id)
        return await self._propose(plan, derive.update_preferences(plan, args.changes))


ToolName = Literal[
    "get_vehicle_status",
    "geocode",
    "get_plan",
    "plan_route",
    "find_chargers",
    "find_places_near",
    "find_chargers_with_amenity",
    "constrain_stop",
    "remove_stop",
    "exclude_charger",
    "update_preferences",
]
