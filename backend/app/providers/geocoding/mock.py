"""Mock geocoder with a small gazetteer (Wien, Graz, Zagreb, München, ...)."""

from app.models import NamedPoint
from app.providers.fixtures import load


class MockGeocoder:
    name = "mock_geocoder"

    async def geocode(self, query: str, limit: int = 5) -> list[NamedPoint]:
        q = query.lower().strip()
        entries = [e for e in load("gazetteer") if q in e["aliases"]]
        if not entries:
            entries = [e for e in load("gazetteer") if any(a in q or q in a for a in e["aliases"])][:1]
        return [NamedPoint(name=e["name"], lat=e["lat"], lon=e["lon"]) for e in entries[:limit]]
