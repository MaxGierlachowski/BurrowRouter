"""Charging station provider interface."""

from typing import Protocol

from app.models import Charger


class ChargerProvider(Protocol):
    name: str
    live: bool  # delivers live availability

    async def search_bbox(
        self, south: float, west: float, north: float, east: float, min_kw: float
    ) -> list[Charger]: ...

    async def search_near(self, lat: float, lon: float, radius_m: float, min_kw: float) -> list[Charger]: ...
