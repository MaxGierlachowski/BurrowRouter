"""Provider contract tests against recorded (documentation based) responses. No network."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app.providers.chargers.google_places import GooglePlacesChargers, parse_place
from app.providers.chargers.open_charge_map import parse_poi
from app.providers.geocoding.tomtom import TomTomGeocoder
from app.providers.health import Health, ProviderError
from app.providers.places.google_places import GooglePlaces, open_at
from app.providers.routing.base import LegRequest, RoutingError
from app.providers.routing.tomtom import TomTomRouting

REC = Path(__file__).resolve().parents[1] / "fixtures" / "recorded"


def rec(name: str) -> dict:  # type: ignore[type-arg]
    return json.loads((REC / name).read_text())


def leg_request(profile, soc: float = 30) -> LegRequest:  # type: ignore[no-untyped-def]
    return LegRequest(
        origin=(48.2082, 16.3738),
        destination=(48.1351, 11.582),
        start_kwh=profile.soc_to_kwh(soc),
        min_kwh_at_destination=profile.soc_to_kwh(15),
        min_kwh_at_stop=profile.soc_to_kwh(10),
        max_charge_kwh=profile.soc_to_kwh(80),
        depart_at=datetime.now(UTC),
        min_charger_kw=100,
        temp_c=10,
    )


def client_for(responses: dict[str, tuple[int, object]], seen: list[httpx.Request]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        for key, (status, body) in responses.items():
            if key in str(request.url):
                return (
                    httpx.Response(status, json=body)
                    if not isinstance(body, str)
                    else httpx.Response(status, text=body)
                )
        return httpx.Response(404, json={})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture
def health() -> Health:
    return Health(Database(":memory:"))


async def test_tomtom_ldevr_request_and_parse(ctx, health) -> None:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    tt = TomTomRouting(
        "KEY", ctx.profile, health, client_for({"calculateLongDistanceEVRoute": (200, rec("tomtom_ldevr.json"))}, seen)
    )
    leg = await tt.plan_leg(leg_request(ctx.profile))
    req = seen[0]
    assert req.method == "POST"
    params = dict(req.url.params)
    for name in (
        "vehicleEngineType",
        "constantSpeedConsumptionInkWhPerHundredkm",
        "currentChargeInkWh",
        "maxChargeInkWh",
        "minChargeAtDestinationInkWh",
        "minChargeAtChargingStopsInkWh",
    ):
        assert name in params
    pairs = [tuple(map(float, p.split(","))) for p in params["constantSpeedConsumptionInkWhPerHundredkm"].split(":")]
    assert pairs[-1][1] >= pairs[-2][1]  # TomTom rule: highest speed consumes at least as much
    body = json.loads(req.content)
    cp = body["chargingParameters"]
    assert cp["batteryCurveInterpolation"] == "piecewiseLinear" and cp["batteryCurve"][0]["stateOfChargeInkWh"] == 0
    dc = next(c for c in cp["chargingConnectors"] if c["currentType"] == "DC")
    assert dc["plugTypes"] == ["Combo_to_IEC_62196_Type_2_Base"]
    cap = ctx.profile.soc_to_kwh(80)
    assert all(p["maxPowerInkW"] == 1 for p in cp["batteryCurve"] if p["stateOfChargeInkWh"] > cap + 0.01)

    assert len(leg.stops) == 1
    stop = leg.stops[0]
    assert stop.name == "IONITY Ansfelden" and stop.provider_id == "tomtom:a4b60dff-b599-339a-0a1b-aae200153b86"
    assert stop.connector_type == "CCS2" and stop.power_kw == 200
    assert stop.arrival_kwh == 12.1 and stop.departure_kwh == 62.0 and stop.charge_minutes == 33
    assert abs(leg.distance_km - 436.2) < 0.01 and leg.arrival_kwh == 14.8
    assert abs(leg.drive_minutes - (17520 - 1980) / 60) < 0.01
    assert len(leg.points) == 6


async def test_tomtom_errors_are_mapped(ctx, health) -> None:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    tt = TomTomRouting(
        "KEY", ctx.profile, health, client_for({"calculate": (400, rec("tomtom_error_no_route.json"))}, seen)
    )
    with pytest.raises(RoutingError) as err:
        await tt.plan_leg(leg_request(ctx.profile, 60))
    assert err.value.code == "unreachable"
    tt2 = TomTomRouting("KEY", ctx.profile, health, client_for({"calculate": (403, "<xml>Forbidden</xml>")}, seen))
    with pytest.raises(ProviderError) as perr:
        await tt2.plan_leg(leg_request(ctx.profile, 60))
    assert perr.value.code == "quota"


async def test_tomtom_budget_hard_limit(ctx, health) -> None:  # type: ignore[no-untyped-def]
    health.limits["tomtom_ldevr"] = 1
    seen: list[httpx.Request] = []
    tt = TomTomRouting(
        "KEY", ctx.profile, health, client_for({"calculateLongDistanceEVRoute": (200, rec("tomtom_ldevr.json"))}, seen)
    )
    await tt.plan_leg(leg_request(ctx.profile))
    with pytest.raises(ProviderError) as err:
        await tt.plan_leg(leg_request(ctx.profile))
    assert err.value.code == "budget_exceeded" and len(seen) == 1


async def test_tomtom_geocode(health) -> None:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    geo = TomTomGeocoder("KEY", health, client_for({"geocode/graz": (200, rec("tomtom_geocode.json"))}, seen))
    found = await geo.geocode("graz")
    assert found[0].name == "Graz, Steiermark" and found[0].score == 7.91 and len(found) == 2


def test_google_ev_parse() -> None:
    places = rec("google_places_ev.json")["places"]
    ionity = parse_place(places[0])
    assert ionity and ionity.id == "gp:ChIJmockIONITYAnsfelden" and ionity.is_24_7 is True
    conn = ionity.connectors[0]
    assert conn.type == "CCS2" and conn.max_kw == 350 and conn.available_count == 2 and conn.out_of_service_count == 1
    assert ionity.availability_updated_at == datetime(2026, 12, 1, 7, 58, tzinfo=UTC)
    hotel = parse_place(places[1])
    assert hotel and hotel.connectors[0].type == "TYPE2" and hotel.connectors[0].available_count is None
    assert parse_place(places[2]) is None  # closed permanently


async def test_google_request_shape(health) -> None:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    g = GooglePlacesChargers("KEY", health, client_for({"searchText": (200, rec("google_places_ev.json"))}, seen))
    result = await g.search_near(48.2, 14.29, 1000, 100)
    req = seen[0]
    assert req.headers["X-Goog-Api-Key"] == "KEY" and "places.evChargeOptions" in req.headers["X-Goog-FieldMask"]
    body = json.loads(req.content)
    assert body["includedType"] == "electric_vehicle_charging_station" and "rectangle" in body["locationRestriction"]
    assert body["evOptions"]["minimumChargingRateKw"] == 100
    assert len(result) == 2


async def test_google_amenity_and_opening_hours(health) -> None:  # type: ignore[no-untyped-def]
    seen: list[httpx.Request] = []
    places = GooglePlaces("KEY", health, client_for({"searchText": (200, rec("google_places_amenity.json"))}, seen))
    monday_noon = datetime(2026, 11, 30, 11, 0, tzinfo=UTC)  # 12:00 local (+60)
    found = await places.search_near(48.208, 14.292, "McDonald's", 300, at=monday_noon)
    assert [p.name for p in found] == ["McDonald's Ansfelden"]
    assert found[0].open_at_arrival is True and found[0].distance_m and found[0].distance_m < 300
    raw = rec("google_places_amenity.json")["places"][0]
    assert open_at(raw, datetime(2026, 11, 30, 3, 0, tzinfo=UTC)) is False  # 04:00 local Monday
    assert open_at(raw, datetime(2026, 11, 30, 23, 30, tzinfo=UTC)) is True  # 00:30 local, until 01:00


def test_ocm_parse() -> None:
    pois = rec("ocm_poi.json")
    ch = parse_poi(pois[0])
    assert ch and ch.id == "ocm:123456" and ch.operator == "SMATRICS"
    types = sorted(c.type for c in ch.connectors)
    assert types == ["CCS2", "CHADEMO"]  # the non-operational Type 2 is dropped
    assert all(c.available_count is None for c in ch.connectors)  # no live data from OCM
    assert parse_poi(pois[1]) is None


def test_polestar_mapping() -> None:
    from polestar_api.models.availability import Availability, AvailabilityStatus, UnavailableReason
    from polestar_api.models.battery import Battery, ChargerConnectionStatus, ChargingStatus
    from polestar_api.models.common import Coordinate, Location, Timestamp

    from app.providers.vehicle.polestar import to_status

    battery = Battery(
        timestamp=Timestamp(seconds=1764585600),
        charge_level=67.0,
        range_km=341.0,
        charger_connection_status=ChargerConnectionStatus.CONNECTED,
        charging_status=ChargingStatus.CHARGING,
        power_watts=48000,
        time_to_target=35,
    )
    loc = Location(timestamp=Timestamp(seconds=1764585000), coordinate=Coordinate(longitude=16.39, latitude=48.25))
    avail = Availability(
        availability_status=AvailabilityStatus.UNAVAILABLE, unavailable_reason=UnavailableReason.POWER_SAVING_MODE
    )
    st = to_status(battery, loc, avail)
    assert st.soc_percent == 67.0 and st.range_km == 341.0 and st.charging_state == "charging"
    assert st.charge_power_kw == 48.0 and st.minutes_to_target == 35
    assert st.location and st.location.lat == 48.25
    assert st.online is False and st.offline_reason == "POWER_SAVING_MODE"
    assert st.measured_at == datetime.fromtimestamp(1764585600, UTC) and st.source == "polestar"
    empty = to_status(Battery(), None, None)  # tolerant: missing fields become None
    assert empty.location is None and empty.measured_at is None and empty.charging_state == "unknown"
