"""Amenities (McDonald's, supermarkets, toilets) via Google Places Text Search (New)."""

from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.geo import haversine_km
from app.models import Place
from app.providers.google_common import NAME, rectangle, search_text
from app.providers.health import Health

FIELDS = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.location",
        "places.formattedAddress",
        "places.types",
        "places.regularOpeningHours.periods",
        "places.utcOffsetMinutes",
        "places.businessStatus",
    ]
)


def open_at(place: dict[str, Any], at: datetime) -> bool | None:
    """Evaluate regularOpeningHours.periods at a time (place local time via utcOffsetMinutes)."""
    periods = place.get("regularOpeningHours", {}).get("periods")
    offset = place.get("utcOffsetMinutes")
    if periods is None or offset is None:
        return None
    if len(periods) == 1 and "close" not in periods[0]:
        return True  # open 24/7
    local = at.astimezone(timezone(timedelta(minutes=offset)))
    day = (local.weekday() + 1) % 7  # Google: 0 = Sunday
    now_min = day * 1440 + local.hour * 60 + local.minute
    for p in periods:
        o, c = p.get("open", {}), p.get("close", {})
        start = o.get("day", 0) * 1440 + o.get("hour", 0) * 60 + o.get("minute", 0)
        end = c.get("day", 0) * 1440 + c.get("hour", 0) * 60 + c.get("minute", 0)
        if end <= start:
            end += 7 * 1440
        if start <= now_min < end or start <= now_min + 7 * 1440 < end:
            return True
    return False


class GooglePlaces:
    name = NAME

    def __init__(self, api_key: str, health: Health, client: httpx.AsyncClient | None = None):
        self.key = api_key
        self.health = health
        self.client = client or httpx.AsyncClient(timeout=10)

    async def search_near(
        self, lat: float, lon: float, query: str, radius_m: float, at: datetime | None = None
    ) -> list[Place]:
        body = {
            "textQuery": query,
            "locationRestriction": rectangle(lat, lon, radius_m),
            "pageSize": 10,
            "languageCode": "de",
        }
        raw = await search_text(self.client, self.key, self.health, body, FIELDS)
        result = []
        for p in raw:
            if p.get("businessStatus") in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"):
                continue
            loc = p.get("location", {})
            dist = haversine_km((lat, lon), (loc.get("latitude", 0), loc.get("longitude", 0))) * 1000
            if dist > radius_m:
                continue
            result.append(
                Place(
                    id=f"gp:{p['id']}",
                    source=NAME,
                    name=p.get("displayName", {}).get("text", "?"),
                    lat=loc.get("latitude", 0.0),
                    lon=loc.get("longitude", 0.0),
                    address=p.get("formattedAddress"),
                    distance_m=round(dist),
                    open_at_arrival=open_at(p, at) if at else None,
                    types=p.get("types", []),
                )
            )
        return sorted(result, key=lambda x: x.distance_m or 0)
