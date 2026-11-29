"""TomTom Geocoding (search/2/geocode)."""

from typing import Any
from urllib.parse import quote

import httpx

from app.models import NamedPoint
from app.providers.health import Health, ProviderError


class TomTomGeocoder:
    name = "tomtom_geocode"

    def __init__(self, api_key: str, health: Health, client: httpx.AsyncClient | None = None):
        self.key = api_key
        self.health = health
        self.client = client or httpx.AsyncClient(timeout=10)

    async def geocode(self, query: str, limit: int = 5) -> list[NamedPoint]:
        self.health.spend(self.name, "tomtom_geocode")
        url = f"https://api.tomtom.com/search/2/geocode/{quote(query, safe='')}.json"
        try:
            r = await self.client.get(url, params={"key": self.key, "limit": limit, "language": "de-DE"})
        except httpx.HTTPError:
            self.health.error(self.name, "network")
            raise ProviderError(self.name, "network", "Geocoding nicht erreichbar.")
        if r.status_code != 200:
            self.health.error(self.name, str(r.status_code))
            raise ProviderError(self.name, "http", f"Geocoding Fehler {r.status_code}.")
        self.health.ok(self.name)
        return [parse(item) for item in r.json().get("results", [])]


def parse(item: dict[str, Any]) -> NamedPoint:
    address = item.get("address", {})
    pos = item.get("position", {})
    assert isinstance(address, dict) and isinstance(pos, dict)
    return NamedPoint(
        name=str(address.get("freeformAddress", "?")),
        lat=float(pos["lat"]),
        lon=float(pos["lon"]),
        score=float(item["score"]) if "score" in item else None,
    )
