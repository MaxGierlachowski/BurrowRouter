from app.geo import cumulative_km, decode_polyline, encode_polyline, haversine_km, point_at_km, project


def test_polyline_roundtrip() -> None:
    pts = [(48.2082, 16.3738), (47.0707, 15.4395), (45.815, 15.9819)]
    assert [tuple(round(x, 5) for x in p) for p in decode_polyline(encode_polyline(pts))] == pts


def test_known_polyline() -> None:
    # example from Google's polyline documentation
    assert encode_polyline([(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"


def test_projection_and_point_at() -> None:
    route = [(48.0, 16.0), (48.0, 17.0)]
    proj = project((48.01, 16.5), route)
    assert abs(proj.km_along - haversine_km((48.0, 16.0), (48.0, 16.5))) < 0.5
    assert 1.0 < proj.off_route_km < 1.2
    assert abs(point_at_km(route, cumulative_km(route)[-1] / 2)[1] - 16.5) < 0.01


def test_soc_conversion_and_charging(ctx) -> None:  # type: ignore[no-untyped-def]
    p = ctx.profile
    assert p.soc_to_kwh(50) == p.usable_capacity_kwh / 2
    assert abs(p.kwh_to_soc(p.soc_to_kwh(37.5)) - 37.5) < 1e-9
    fast = p.charge_minutes(10, 80, 350)
    assert 25 < fast < 35  # Polestar: 10-80 % in about 30 min
    assert p.charge_minutes(10, 80, 50) > fast * 2
    assert p.charge_minutes(80, 70, 150) == 0


def test_cold_surcharge(ctx) -> None:  # type: ignore[no-untyped-def]
    p = ctx.profile
    assert p.consumption_at(120, -5) > p.consumption_at(120, 20) * 1.15
