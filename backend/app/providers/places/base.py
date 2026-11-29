"""Places (amenities) provider interface."""

from datetime import datetime
from typing import Protocol

from app.models import Place


class PlacesProvider(Protocol):
    name: str

    async def search_near(
        self, lat: float, lon: float, query: str, radius_m: float, at: datetime | None = None
    ) -> list[Place]:
        """Places matching query within radius. If `at` is given, fill open_at_arrival when known."""
        ...
