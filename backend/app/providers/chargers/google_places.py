"""Charging stations with live availability from Google Places API (New), evChargeOptions.

Billing: evChargeOptions is an Enterprise + Atmosphere field (most expensive Text Search SKU).
Storage: only place_id may be stored; this provider keeps results in memory only (see DECISIONS.md).
"""

from datetime import datetime
from typing import Any

import httpx

from app.models import Charger, Connector, ConnectorType, SourceRef
from app.providers.google_common import NAME, rectangle, search_text
from app.providers.health import Health

FIELDS = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.location",
        "places.businessStatus",
        "places.evChargeOptions",
        "places.regularOpeningHours.periods",
        "places.attributions",
    ]
)
CONNECTORS: dict[str, ConnectorType] = {
    "EV_CONNECTOR_TYPE_CCS_COMBO_2": "CCS2",
    "EV_CONNECTOR_TYPE_TYPE_2": "TYPE2",
    "EV_CONNECTOR_TYPE_CHADEMO": "CHADEMO",
}


def parse_place(place: dict[str, Any]) -> Charger | None:
    if place.get("businessStatus") in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"):
        return None
    loc = place.get("location", {})
    ev = place.get("evChargeOptions", {})
    connectors: list[Connector] = []
    updated: datetime | None = None
    for agg in ev.get("connectorAggregation", []):
        ts = agg.get("availabilityLastUpdateTime")
        if ts:
            t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            updated = t if updated is None or t < updated else updated  # oldest of the groups counts
        connectors.append(
            Connector(
                type=CONNECTORS.get(agg.get("type", ""), "OTHER"),
                max_kw=float(agg.get("maxChargeRateKw", 0)),
                count=int(agg.get("count", 1)),
                available_count=agg.get("availableCount"),
                out_of_service_count=agg.get("outOfServiceCount"),
            )
        )
    periods = place.get("regularOpeningHours", {}).get("periods")
    always_open = None
    if periods is not None:
        always_open = len(periods) == 1 and "close" not in periods[0]
    name = place.get("displayName", {}).get("text", "Ladestation")
    available = [c.available_count for c in connectors if c.available_count is not None]
    return Charger(
        id=f"gp:{place['id']}",
        sources=[
            SourceRef(
                provider=NAME,
                id=place["id"],
                availability_updated_at=updated,
                available_count=sum(available) if available else None,
                total_count=sum(c.count for c in connectors) or None,
            )
        ],
        name=name,
        operator=None,
        lat=loc.get("latitude", 0.0),
        lon=loc.get("longitude", 0.0),
        address=place.get("formattedAddress"),
        connectors=connectors,
        availability_updated_at=updated,
        is_24_7=always_open,
    )


class GooglePlacesChargers:
    name = NAME
    live = True

    def __init__(self, api_key: str, health: Health, client: httpx.AsyncClient | None = None):
        self.key = api_key
        self.health = health
        self.client = client or httpx.AsyncClient(timeout=10)

    async def _search(self, restriction: dict[str, Any], min_kw: float) -> list[Charger]:
        body: dict[str, Any] = {
            "textQuery": "EV charging station",
            "includedType": "electric_vehicle_charging_station",
            "strictTypeFiltering": True,
            "locationRestriction": restriction,
            "pageSize": 20,
            "evOptions": {"connectorTypes": ["EV_CONNECTOR_TYPE_CCS_COMBO_2", "EV_CONNECTOR_TYPE_TYPE_2"]},
            "languageCode": "de",
        }
        if min_kw >= 1:
            body["evOptions"]["minimumChargingRateKw"] = min_kw
        places = await search_text(self.client, self.key, self.health, body, FIELDS)
        return [c for c in (parse_place(p) for p in places) if c is not None]

    async def search_bbox(self, south: float, west: float, north: float, east: float, min_kw: float) -> list[Charger]:
        return await self._search(
            {
                "rectangle": {
                    "low": {"latitude": south, "longitude": west},
                    "high": {"latitude": north, "longitude": east},
                }
            },
            min_kw,
        )

    async def search_near(self, lat: float, lon: float, radius_m: float, min_kw: float) -> list[Charger]:
        return await self._search(rectangle(lat, lon, radius_m), min_kw)
