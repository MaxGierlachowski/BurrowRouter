import time

import pytest

from app.charger_service import availability, merge
from app.db import utcnow
from app.models import Charger, Connector, LatLon, SourceRef
from app.planner import derive
from app.planner.amenity import find_amenity_stop
from app.planner.core import build_plan, predicted_soc
from app.planner.diff import diff_plans
from app.planner.maps_link import maps_links
from app.providers.fixtures import load
from tests.helpers import charge_stops, plan


async def test_wien_floridsdorf_zagreb_80(ctx) -> None:  # acceptance 4
    start = time.monotonic()
    p = await plan(ctx, "Wien Floridsdorf", "Zagreb", 80)
    assert time.monotonic() - start < 10
    assert p.feasible
    stops = charge_stops(p)
    assert len(stops) in (0, 1)
    for s in stops:
        assert s.connector_type == "CCS2" and s.charger and s.charger.dc_kw() >= 100
        assert s.arrival_soc_percent >= 10 - 0.5
    assert p.arrival_soc_percent is not None and p.arrival_soc_percent >= 15 - 0.5
    assert p.legs and p.forecast and p.polyline


async def test_wien_muenchen_30(ctx) -> None:  # acceptance 5
    p = await plan(ctx, "Wien", "München", 30)
    assert p.feasible
    stops = charge_stops(p)
    assert len(stops) >= 1
    for s in stops:
        av = s.availability
        assert av.status == "unknown" or av.updated_at is not None


async def test_short_route_without_stops(ctx) -> None:
    p = await plan(ctx, "Wien", "Wien", 50)
    assert p.feasible and not p.stops and p.total_distance_km < 1
    p2 = await plan(ctx, "Wien", "Wiener Neustadt", 80)
    assert p2.feasible and not charge_stops(p2)


async def test_ambiguous_and_unknown_places(ctx) -> None:
    p = await plan(ctx, "Wien", "St. Pölten")
    assert not p.feasible and p.error and p.error.code == "ambiguous" and len(p.error.candidates) == 2
    p2 = await plan(ctx, "Wien", "Atlantis")
    assert not p2.feasible and p2.error and p2.error.code == "not_found"


async def test_unreachable_destination_explained(ctx) -> None:
    p = await plan(ctx, "Wien", "Lissabon", 80)
    assert not p.feasible and p.error and p.error.code == "unreachable"
    assert "km" in p.error.message and p.error.suggestions
    assert not p.stops


async def test_soc_too_low_offers_nearby_chargers(ctx) -> None:
    p = await plan(ctx, "Wien Floridsdorf", "Zagreb", 9)
    assert not p.feasible and p.error and p.error.code == "soc_too_low"
    assert p.error.nearby_chargers


async def test_pinned_stop_inserts_extra_stop_when_needed(ctx) -> None:
    base = await plan(ctx, "Wien Floridsdorf", "Zagreb", 25)
    zagreb_charger = next(c for c in ctx.chargers.providers[0].all() if "Zagreb" in c.name)
    req = derive.pin_charger(base, zagreb_charger.id, zagreb_charger.name, zagreb_charger.lat, zagreb_charger.lon)
    p = await build_plan(ctx, req, base=base)
    assert p.feasible
    assert any(s.pinned and s.name == zagreb_charger.name for s in p.stops)
    assert any(s.inserted_by_planner for s in p.stops)


async def test_pinned_stop_survives_replan_and_exclusion_sticks(ctx) -> None:  # acceptance 9
    base = await plan(ctx, "Wien", "München", 30)
    stop = charge_stops(base)[-1]
    pinned = await build_plan(ctx, derive.pin_stop(base, stop.index), base=base)
    assert any(s.pinned and s.charger and s.charger.id == stop.charger.id for s in pinned.stops)
    status = await ctx.vehicle.status()
    status.location = LatLon(lat=48.2082, lon=16.3738)
    replanned = await build_plan(ctx, derive.replan_from_current(pinned, status, None), base=pinned)
    assert any(s.pinned and s.charger and s.charger.id == stop.charger.id for s in replanned.stops)

    first = charge_stops(base)[-1]  # the first stop is the only one reachable with 30 %
    excluded = await build_plan(
        ctx,
        derive.exclude_charger(base, first.charger.id, first.charger.name, first.charger.lat, first.charger.lon),
        base=base,
    )
    assert excluded.feasible
    assert all(s.charger is None or s.charger.id != first.charger.id for s in excluded.stops)
    again = await build_plan(
        ctx, derive.update_preferences(excluded, {"min_soc_at_destination_percent": 20}), base=excluded
    )
    assert all(s.charger is None or s.charger.id != first.charger.id for s in again.stops)


@pytest.fixture
def busy_maribor(monkeypatch):  # type: ignore[no-untyped-def]
    raw = [dict(c) for c in load("chargers")]
    for c in raw:
        if c["id"] == "maribor":
            c["free"] = 0
    monkeypatch.setattr("app.providers.chargers.mock.load", lambda name: raw)
    monkeypatch.setattr("app.providers.routing.mock.load", lambda name: load(name))


async def test_busy_station_replaced_when_cheap(ctx, busy_maribor) -> None:  # acceptance 10
    p = await plan(ctx, "Wien Floridsdorf", "Zagreb", 80)
    names = [s.name for s in charge_stops(p)]
    assert "Petrol Maribor Tezno" not in names
    replaced = [s for s in charge_stops(p) if s.replaced_reason]
    assert replaced and "Maribor" in (replaced[0].replaced_reason or "")


async def test_busy_station_kept_with_warning_when_expensive(ctx, busy_maribor) -> None:  # acceptance 10
    ctx.settings.replace_busy_max_extra_min = -60  # every alternative counts as too slow
    p = await plan(ctx, "Wien Floridsdorf", "Zagreb", 80)
    stop = next(s for s in charge_stops(p) if s.name == "Petrol Maribor Tezno")
    assert stop.availability.status == "busy"
    assert any("beibehalten" in w for w in stop.warnings)


async def test_amenity_halfway_mcdonalds(ctx) -> None:  # acceptance 6 (planner part)
    base = await plan(ctx, "Wien", "München", 30)
    res = await find_amenity_stop(ctx, base, "McDonald's", {"fraction_of_route": 0.5})
    assert res.found and res.best and res.best.plan
    assert res.best.place.distance_m is not None and res.best.place.distance_m <= 300
    assert any(s.pinned and s.charger and s.charger.id == res.best.charger.id for s in res.best.plan.stops)
    d = diff_plans(base, res.best.plan)
    assert d.delta_arrival_soc_percent is not None and "min" in d.summary


async def test_amenity_window_expands(ctx) -> None:
    base = await plan(ctx, "Wien Floridsdorf", "Zagreb", 80)
    res = await find_amenity_stop(ctx, base, "Spar", {"fraction_of_route": 0.5})
    assert res.found and len(res.attempts) == 2 and res.radius_m == 500


async def test_amenity_none_found_is_honest(ctx) -> None:
    base = await plan(ctx, "Wien", "München", 30)
    res = await find_amenity_stop(ctx, base, "Burger King", {"fraction_of_route": 0.5})
    assert not res.found and res.best is None and "Keine" in res.message


def _charger(cid: str, provider: str, lat: float, minutes_ago: float, free: int | None, op: str = "IONITY") -> Charger:
    from datetime import timedelta

    ts = utcnow() - timedelta(minutes=minutes_ago)
    return Charger(
        id=cid,
        sources=[SourceRef(provider=provider, id=cid)],
        name="IONITY Test",
        operator=op,
        lat=lat,
        lon=16.0,
        connectors=[Connector(type="CCS2", max_kw=350, count=4, available_count=free, out_of_service_count=0)],
        availability_updated_at=ts if free is not None else None,
    )


def test_dedupe_merges_and_newest_wins() -> None:
    a = _charger("gp:1", "google_places", 48.0, minutes_ago=10, free=1)
    b = _charger("ocm:1", "open_charge_map", 48.0003, minutes_ago=1, free=3)  # ~33 m away
    c = _charger("ocm:2", "open_charge_map", 48.01, minutes_ago=1, free=2)  # ~1 km away
    merged = merge([[a], [b, c]])
    assert len(merged) == 2
    first = merged[0]
    assert {s.provider for s in first.sources} == {"google_places", "open_charge_map"}
    assert first.connectors[0].available_count == 3


def test_missing_availability_is_never_free() -> None:
    ch = _charger("x", "open_charge_map", 48.0, minutes_ago=0, free=None)
    assert availability(ch, None, 15).status == "unknown"
    stale = _charger("y", "google_places", 48.0, minutes_ago=40, free=2)
    av = availability(stale, None, 15)
    assert av.status == "free" and av.probable


async def test_future_departure_marks_availability_irrelevant(ctx) -> None:
    from datetime import timedelta

    p = await plan(ctx, "Wien", "München", 30, depart_at=utcnow() + timedelta(hours=5))
    assert any("erst bei Abfahrt" in w for w in p.warnings)
    assert all(not s.availability.relevant for s in charge_stops(p))


async def test_maps_link_order_and_parts(ctx) -> None:  # acceptance 11
    p = await plan(ctx, "Wien", "München", 30)
    links = maps_links(p, 9)
    assert len(links) == 1
    url = links[0].url
    stops = charge_stops(p)
    positions = [url.index(f"{s.lat:.6f}%2C{s.lon:.6f}") for s in stops]
    assert positions == sorted(positions)
    assert url.index("origin=") < url.index("destination=")
    many = p.model_copy(update={"stops": stops * 6})
    parts = maps_links(many, 3)
    assert len(parts) > 1 and all(len(link.waypoints) <= 3 for link in parts)
    assert parts[0].label.startswith("Teil 1 von")


async def test_forecast_and_prediction(ctx) -> None:
    p = await plan(ctx, "Wien", "München", 30)
    assert predicted_soc(p, 0) == p.start_soc_percent
    s = charge_stops(p)[0]
    assert abs((predicted_soc(p, s.distance_from_start_km) or 0) - s.departure_soc_percent) < 0.5
