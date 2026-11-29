"""Small geometry helpers: distances, Google polyline codec, projection onto a route."""

import math
from dataclasses import dataclass

Point = tuple[float, float]  # (lat, lon)

EARTH_RADIUS_KM = 6371.0


def haversine_km(a: Point, b: Point) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(h))


def encode_polyline(points: list[Point], precision: int = 5) -> str:
    factor = 10**precision
    out: list[str] = []
    prev_lat = prev_lon = 0
    for lat, lon in points:
        ilat, ilon = round(lat * factor), round(lon * factor)
        for delta in (ilat - prev_lat, ilon - prev_lon):
            value = ~(delta << 1) if delta < 0 else delta << 1
            while value >= 0x20:
                out.append(chr((0x20 | (value & 0x1F)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        prev_lat, prev_lon = ilat, ilon
    return "".join(out)


def decode_polyline(encoded: str, precision: int = 5) -> list[Point]:
    factor = 10**precision
    points: list[Point] = []
    index = lat = lon = 0
    while index < len(encoded):
        deltas = []
        for _ in range(2):
            shift = result = 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lon += deltas[1]
        points.append((lat / factor, lon / factor))
    return points


def cumulative_km(points: list[Point]) -> list[float]:
    dist = [0.0]
    for a, b in zip(points, points[1:]):
        dist.append(dist[-1] + haversine_km(a, b))
    return dist


@dataclass
class Projection:
    km_along: float
    off_route_km: float
    point: Point


def project(point: Point, route: list[Point], cum: list[float] | None = None) -> Projection:
    """Closest point on the route (flat-earth approximation per segment, fine for a few km)."""
    cum = cum or cumulative_km(route)
    best = Projection(0.0, float("inf"), route[0])
    lat0 = math.radians(point[0])
    for i, (a, b) in enumerate(zip(route, route[1:])):
        ax, ay = a[1] * math.cos(lat0), a[0]
        bx, by = b[1] * math.cos(lat0), b[0]
        px, py = point[1] * math.cos(lat0), point[0]
        dx, dy = bx - ax, by - ay
        seg = dx * dx + dy * dy
        t = 0.0 if seg == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg))
        closest = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        d = haversine_km(point, closest)
        if d < best.off_route_km:
            best = Projection(cum[i] + t * (cum[i + 1] - cum[i]), d, closest)
    if len(route) == 1:
        best = Projection(0.0, haversine_km(point, route[0]), route[0])
    return best


def point_at_km(route: list[Point], km: float, cum: list[float] | None = None) -> Point:
    cum = cum or cumulative_km(route)
    if km <= 0:
        return route[0]
    for i in range(1, len(route)):
        if cum[i] >= km:
            seg = cum[i] - cum[i - 1]
            t = 0 if seg == 0 else (km - cum[i - 1]) / seg
            a, b = route[i - 1], route[i]
            return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
    return route[-1]


def slice_route(route: list[Point], start_km: float, end_km: float) -> list[Point]:
    cum = cumulative_km(route)
    inner = [p for p, d in zip(route, cum) if start_km < d < end_km]
    return [point_at_km(route, start_km, cum), *inner, point_at_km(route, end_km, cum)]


def simplify(route: list[Point], min_step_km: float) -> list[Point]:
    """Drop points closer than min_step_km to the previous kept point (keeps the last point)."""
    if len(route) < 3:
        return route
    kept = [route[0]]
    for p in route[1:-1]:
        if haversine_km(kept[-1], p) >= min_step_km:
            kept.append(p)
    kept.append(route[-1])
    return kept


def bbox_around(points: list[Point], margin_km: float) -> tuple[float, float, float, float]:
    """(south, west, north, east) with a margin."""
    dlat = margin_km / 111.0
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    dlon = margin_km / (111.0 * max(0.1, math.cos(math.radians(sum(lats) / len(lats)))))
    return min(lats) - dlat, min(lons) - dlon, max(lats) + dlat, max(lons) + dlon
