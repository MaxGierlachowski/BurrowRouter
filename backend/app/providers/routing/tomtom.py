"""TomTom Long Distance EV Routing (and Calculate Route for energy estimates).

Docs: docs.tomtom.com/long-distance-ev-routing-api (POST calculateLongDistanceEVRoute).
"""

import logging
from typing import Any

import httpx

from app.db import utcnow
from app.geo import Point
from app.models import ConnectorType
from app.providers.health import Health, ProviderError
from app.providers.routing.base import LegRequest, RoutedLeg, RoutedStop, RoutingError
from app.vehicle_profile import VehicleProfile

log = logging.getLogger(__name__)
BASE = "https://api.tomtom.com/routing/1"
SPEEDS = (30, 50, 80, 100, 110, 120, 130, 150)
PLUGS: dict[str, ConnectorType] = {
    "Combo_to_IEC_62196_Type_2_Base": "CCS2",
    "IEC_62196_Type_2_Outlet": "TYPE2",
    "IEC_62196_Type_2_Connector_Cable_Attached": "TYPE2",
    "CHAdeMO": "CHADEMO",
}


class TomTomRouting:
    name = "tomtom"

    def __init__(self, api_key: str, profile: VehicleProfile, health: Health, client: httpx.AsyncClient | None = None):
        self.key = api_key
        self.profile = profile
        self.health = health
        self.client = client or httpx.AsyncClient(timeout=25)

    # ---------- request building ----------

    def consumption_param(self, req: LegRequest) -> str:
        """speed,kWh/100km pairs. speed_factor > 1 means driving faster than TomTom's speed profile."""
        pairs = [f"{v},{self.profile.drive_consumption_at(v * req.speed_factor, req.temp_c):.2f}" for v in SPEEDS]
        return ":".join(pairs)

    def params(self, req: LegRequest) -> list[tuple[str, str]]:
        p = self.profile
        params = [
            ("key", self.key),
            ("vehicleEngineType", "electric"),
            ("constantSpeedConsumptionInkWhPerHundredkm", self.consumption_param(req)),
            ("currentChargeInkWh", f"{max(0.1, req.start_kwh):.2f}"),
            ("maxChargeInkWh", f"{p.usable_capacity_kwh:.2f}"),
            ("minChargeAtDestinationInkWh", f"{min(req.min_kwh_at_destination, p.usable_capacity_kwh - 1):.2f}"),
            ("minChargeAtChargingStopsInkWh", f"{req.min_kwh_at_stop:.2f}"),
            ("auxiliaryPowerInkW", f"{p.auxiliary_kw * p.surcharge_factor(req.temp_c):.2f}"),
            ("traffic", "true"),
        ]
        if (req.depart_at - utcnow()).total_seconds() > 300:
            params.append(("departAt", req.depart_at.isoformat()))
        for flag, value in (
            (req.avoid_tolls, "tollRoads"),
            (req.avoid_ferries, "ferries"),
            (req.avoid_motorways, "motorways"),
        ):
            if flag:
                params.append(("avoid", value))
        return params

    def body(self, req: LegRequest) -> dict[str, Any]:
        """Charging model. The curve is cut at max_charge_kwh (1 kW above it) so TomTom never
        plans charging beyond the user's limit; TomTom has no parameter for that."""
        p = self.profile
        curve = []
        for soc, kw in p.charge_curve:
            kwh = p.soc_to_kwh(soc)
            curve.append({"stateOfChargeInkWh": round(kwh, 2), "maxPowerInkW": kw if kwh <= req.max_charge_kwh else 1})
        if all(abs(c["stateOfChargeInkWh"] - req.max_charge_kwh) > 0.5 for c in curve):
            curve.append({"stateOfChargeInkWh": round(req.max_charge_kwh, 2), "maxPowerInkW": 1})
            curve.sort(key=lambda c: c["stateOfChargeInkWh"])
        body: dict[str, Any] = {
            "chargingParameters": {
                "batteryCurveInterpolation": "piecewiseLinear",
                "batteryCurve": curve[:20],
                "chargingConnectors": [
                    {
                        "currentType": "AC3",
                        "plugTypes": ["IEC_62196_Type_2_Outlet", "IEC_62196_Type_2_Connector_Cable_Attached"],
                        "efficiency": 0.9,
                        "baseLoadInkW": 0.2,
                        "maxPowerInkW": p.max_ac_kw,
                    },
                    {
                        "currentType": "DC",
                        "plugTypes": ["Combo_to_IEC_62196_Type_2_Base"],
                        "efficiency": 0.93,
                        "baseLoadInkW": 0.2,
                        "maxPowerInkW": p.max_dc_kw,
                    },
                ],
                "chargingTimeOffsetInSec": int(p.charging_overhead_min * 60),
            }
        }
        avoid_parks = [i.split(":", 1)[1] for i in req.excluded_ids if i.startswith("tomtom:")]
        if avoid_parks:
            body["avoidChargingParks"] = avoid_parks[:50]
        if req.avoided_operators:
            body["avoidChargingParkOperators"] = req.avoided_operators[:40]  # unverified: expects names or ids
        if req.preferred_operators:
            body["preferChargingParkOperators"] = req.preferred_operators[:20]
        return body

    # ---------- calls ----------

    async def plan_leg(self, req: LegRequest) -> RoutedLeg:
        self.health.spend(self.name, "tomtom_ldevr")
        url = f"{BASE}/calculateLongDistanceEVRoute/{_loc(req.origin)}:{_loc(req.destination)}/json"
        data = await self._send("POST", url, req, json=self.body(req))
        return self.parse_ldevr(data, req)

    async def drive_leg(self, req: LegRequest) -> RoutedLeg:
        self.health.spend(self.name, "tomtom_route")
        url = f"{BASE}/calculateRoute/{_loc(req.origin)}:{_loc(req.destination)}/json"
        params = [
            p for p in self.params(req) if p[0] not in ("minChargeAtDestinationInkWh", "minChargeAtChargingStopsInkWh")
        ]
        data = await self._send("GET", url, req, params=params)
        route = data["routes"][0]
        s = route["summary"]
        consumption = float(s.get("batteryConsumptionInkWh", 0))
        return RoutedLeg(
            points=_points(route),
            distance_km=s["lengthInMeters"] / 1000,
            drive_minutes=s["travelTimeInSeconds"] / 60 / req.speed_factor,
            arrival_kwh=req.start_kwh - consumption,
            consumption_kwh=consumption,
            stops=[],
        )

    async def _send(self, method: str, url: str, req: LegRequest, **kwargs: Any) -> dict[str, Any]:
        params: Any = kwargs.pop("params", None) or self.params(req)
        try:
            r = await self.client.request(method, url, params=params, **kwargs)
        except httpx.TimeoutException:
            self.health.error(self.name, "Zeitüberschreitung")
            raise RoutingError("timeout", "TomTom hat nicht rechtzeitig geantwortet.")
        except httpx.HTTPError as exc:
            self.health.error(self.name, type(exc).__name__)
            raise ProviderError(self.name, "network", "TomTom nicht erreichbar.")
        if r.status_code == 200:
            self.health.ok(self.name)
            return r.json()  # type: ignore[no-any-return]
        raise self._error(r, req)

    def _error(self, r: httpx.Response, req: LegRequest) -> Exception:
        code, message = "", r.text[:300]
        try:
            detail = r.json().get("detailedError", {})
            code, message = detail.get("code", ""), detail.get("message", message)
        except ValueError:
            pass
        self.health.error(self.name, f"{r.status_code} {code}".strip())
        if r.status_code in (403, 429):
            return ProviderError(self.name, "quota", "TomTom: API-Key ungültig oder Kontingent erschöpft.")
        if "NO_ROUTE_FOUND" in message or code == "NO_ROUTE_FOUND":
            if req.start_kwh <= req.min_kwh_at_stop + 2:
                return RoutingError("soc_too_low", "Mit dem aktuellen Akkustand ist kein Lader erreichbar.")
            return RoutingError("unreachable", "TomTom findet keine machbare Route mit Ladestopps.")
        if "MAP_MATCHING_FAILURE" in message:
            return RoutingError("invalid_params", "Start oder Ziel liegt nicht an einer befahrbaren Straße.")
        if "COMPUTE_TIME_LIMIT_EXCEEDED" in message or r.status_code >= 500:
            return RoutingError("timeout", "TomTom konnte die Route nicht rechtzeitig berechnen.")
        log.warning("tomtom error %s: %s", r.status_code, message)
        return RoutingError("invalid_params", f"TomTom lehnt die Anfrage ab: {message[:160]}")

    # ---------- parsing ----------

    def parse_ldevr(self, data: dict[str, Any], req: LegRequest) -> RoutedLeg:
        route = data["routes"][0]
        summary = route["summary"]
        stops: list[RoutedStop] = []
        km = minutes = 0.0
        for leg in route.get("legs", []):
            s = leg["summary"]
            km += s["lengthInMeters"] / 1000
            minutes += s["travelTimeInSeconds"] / 60
            info = s.get("chargingInformationAtEndOfLeg")
            if not info:
                continue
            coord = info.get("chargingParkLocation", {}).get("coordinate", {})
            conn = info.get("chargingConnectionInfo", {})
            charge_min = info.get("chargingTimeInSeconds", 0) / 60
            # ANNAHME: leg travel time excludes charging at its end (route summary includes it)
            stops.append(
                RoutedStop(
                    lat=coord.get("latitude", 0.0),
                    lon=coord.get("longitude", 0.0),
                    name=info.get("chargingParkName") or "Ladestation",
                    operator=info.get("chargingParkOperatorName"),
                    provider_id=f"tomtom:{info['chargingParkUuid']}" if info.get("chargingParkUuid") else None,
                    power_kw=float(conn.get("chargingPowerInkW") or info.get("chargingParkPowerInkW") or 0),
                    connector_type=PLUGS.get(conn.get("chargingPlugType", ""), "OTHER"),
                    arrival_kwh=float(s.get("remainingChargeAtArrivalInkWh", 0)),
                    departure_kwh=float(info.get("targetChargeInkWh", 0)),
                    charge_minutes=charge_min,
                    km_from_leg_start=km,
                    drive_minutes_from_leg_start=minutes / req.speed_factor,
                )
            )
        total_charge = summary.get("totalChargingTimeInSeconds", 0) / 60
        drive = (summary["travelTimeInSeconds"] / 60 - total_charge) / req.speed_factor
        arrival = float(summary.get("remainingChargeAtArrivalInkWh", 0))
        charged = sum(st.departure_kwh - st.arrival_kwh for st in stops)
        return RoutedLeg(
            points=_points(route),
            distance_km=summary["lengthInMeters"] / 1000,
            drive_minutes=drive,
            arrival_kwh=arrival,
            consumption_kwh=req.start_kwh + charged - arrival,
            stops=stops,
        )


def _loc(p: Point) -> str:
    return f"{p[0]:.6f},{p[1]:.6f}"


def _points(route: dict[str, Any]) -> list[Point]:
    pts: list[Point] = []
    for leg in route.get("legs", []):
        for pt in leg.get("points", []):
            pts.append((pt["latitude"], pt["longitude"]))
    return pts
