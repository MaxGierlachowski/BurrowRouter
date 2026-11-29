"""Mock charging stations with fake but plausible live availability."""

from datetime import timedelta
from typing import Any

from app.db import utcnow
from app.geo import haversine_km
from app.models import Charger, Connector, SourceRef
from app.providers.fixtures import load


def to_charger(raw: dict[str, Any]) -> Charger:
    updated = utcnow() - timedelta(minutes=raw["age_min"])
    total = sum(c["count"] for c in raw["connectors"])
    free_total = raw["free"] if raw["free"] is not None else max(0, total - 1)
    connectors = []
    remaining = free_total
    for c in raw["connectors"]:
        free = min(c["count"], remaining)
        remaining -= free
        connectors.append(
            Connector(
                type=c["type"],
                max_kw=c["max_kw"],
                count=c["count"],
                available_count=free,
                out_of_service_count=raw["out_of_service"] if c is raw["connectors"][0] else 0,
            )
        )
    return Charger(
        id=f"mock:{raw['id']}",
        sources=[
            SourceRef(
                provider="mock",
                id=raw["id"],
                availability_updated_at=updated,
                available_count=free_total,
                total_count=total,
            )
        ],
        name=raw["name"],
        operator=raw["operator"],
        lat=raw["lat"],
        lon=raw["lon"],
        address=raw["address"],
        connectors=connectors,
        availability_updated_at=updated,
        is_24_7=raw["is_24_7"],
        access_note=raw["access_note"],
    )


def max_kw(ch: Charger) -> float:
    return max((c.max_kw for c in ch.connectors), default=0.0)


class MockChargers:
    name = "mock"
    live = True

    def all(self) -> list[Charger]:
        return [to_charger(r) for r in load("chargers")]

    async def search_bbox(self, south: float, west: float, north: float, east: float, min_kw: float) -> list[Charger]:
        return [c for c in self.all() if south <= c.lat <= north and west <= c.lon <= east and max_kw(c) >= min_kw]

    async def search_near(self, lat: float, lon: float, radius_m: float, min_kw: float) -> list[Charger]:
        return [
            c for c in self.all() if haversine_km((lat, lon), (c.lat, c.lon)) * 1000 <= radius_m and max_kw(c) >= min_kw
        ]
