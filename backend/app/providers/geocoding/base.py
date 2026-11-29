"""Geocoding provider interface."""

from typing import Protocol

from app.models import NamedPoint


class GeocodingProvider(Protocol):
    name: str

    async def geocode(self, query: str, limit: int = 5) -> list[NamedPoint]: ...
