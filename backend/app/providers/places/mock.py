"""Mock amenities (McDonald's, supermarkets, toilets) near the mock chargers."""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.geo import haversine_km
from app.models import Place
from app.providers.fixtures import load

SYNONYMS = {
    "mäci": "mcdonalds",
    "maci": "mcdonalds",
    "mcd": "mcdonalds",
    "mcdonald": "mcdonalds",
    "mcdonald's": "mcdonalds",
    "mcdonalds": "mcdonalds",
    "klo": "toilet",
    "toilette": "toilet",
    "wc": "toilet",
    "toiletten": "toilet",
    "supermarkt": "supermarket",
    "einkaufen": "supermarket",
    "kaffee": "cafe",
    "café": "cafe",
    "essen": "essen",
    "restaurant": "restaurant",
    "billa": "billa",
    "spar": "spar",
}


def query_tokens(query: str) -> set[str]:
    words = query.lower().replace("'", "").replace("’", "").replace("-", " ").split()
    return {SYNONYMS.get(w, w) for w in words if len(w) > 1}


class MockPlaces:
    name = "mock_places"

    async def search_near(
        self, lat: float, lon: float, query: str, radius_m: float, at: datetime | None = None
    ) -> list[Place]:
        tokens = query_tokens(query)
        result = []
        for raw in load("places"):
            haystack = set(raw["types"]) | set(raw["name"].lower().replace("'", "").split())
            if not tokens & haystack:
                continue
            dist = haversine_km((lat, lon), (raw["lat"], raw["lon"])) * 1000
            if dist > radius_m:
                continue
            open_at = None
            if at is not None:
                hour = at.astimezone(ZoneInfo("Europe/Vienna")).hour
                open_at = raw["open_from"] <= hour < raw["open_to"]
            result.append(
                Place(
                    id=f"mock:{raw['id']}",
                    source="mock",
                    name=raw["name"],
                    lat=raw["lat"],
                    lon=raw["lon"],
                    address=raw["address"],
                    distance_m=round(dist),
                    open_at_arrival=open_at,
                    types=raw["types"],
                )
            )
        return sorted(result, key=lambda p: p.distance_m or 0)
