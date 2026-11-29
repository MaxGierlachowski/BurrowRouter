"""Turns free text or "lat,lon" into a point, with ambiguity detection."""

import re

from app.geo import haversine_km
from app.models import NamedPoint, Waypoint
from app.providers.geocoding.base import GeocodingProvider

COORDS = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


class GeocodeFailed(Exception):
    def __init__(self, code: str, message: str, candidates: list[NamedPoint] | None = None):
        super().__init__(message)
        self.code = code  # not_found | ambiguous
        self.message = message
        self.candidates = candidates or []


async def candidates(geocoder: GeocodingProvider, query: str) -> list[NamedPoint]:
    m = COORDS.match(query)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        return [NamedPoint(name=f"{lat:.5f}, {lon:.5f}", lat=lat, lon=lon)]
    return await geocoder.geocode(query)


async def resolve(geocoder: GeocodingProvider, wp: Waypoint) -> NamedPoint:
    if wp.lat is not None and wp.lon is not None:
        return NamedPoint(name=wp.name or wp.query or f"{wp.lat:.4f}, {wp.lon:.4f}", lat=wp.lat, lon=wp.lon)
    if not wp.query:
        raise GeocodeFailed("not_found", "Ort fehlt.")
    found = await candidates(geocoder, wp.query)
    if not found:
        raise GeocodeFailed("not_found", f"„{wp.query}“ wurde nicht gefunden.")
    if is_ambiguous(found):
        raise GeocodeFailed("ambiguous", f"„{wp.query}“ ist mehrdeutig, bitte genauer angeben.", found)
    return found[0]


def is_ambiguous(found: list[NamedPoint]) -> bool:
    if len(found) < 2:
        return False
    first, second = found[0], found[1]
    if haversine_km((first.lat, first.lon), (second.lat, second.lon)) < 5:
        return False
    if first.score is None or second.score is None:
        return True  # provider without scores (mock): several matches are ambiguous
    return second.score >= 0.9 * first.score
