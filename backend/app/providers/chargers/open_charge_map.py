"""Open Charge Map: free static station data (no live availability). CC BY 4.0 / per provider licence."""

from typing import Any

import httpx

from app.models import Charger, Connector, ConnectorType, SourceRef
from app.providers.health import Health, ProviderError

URL = "https://api.openchargemap.io/v3/poi"
NAME = "open_charge_map"
CONNECTION_TYPES: dict[int, ConnectorType] = {33: "CCS2", 25: "TYPE2", 1036: "TYPE2", 2: "CHADEMO"}


def parse_poi(poi: dict[str, Any]) -> Charger | None:
    addr = poi.get("AddressInfo") or {}
    if addr.get("Latitude") is None:
        return None
    connectors = []
    for conn in poi.get("Connections") or []:
        status = conn.get("StatusType") or {}
        if status.get("IsOperational") is False:
            continue
        connectors.append(
            Connector(
                type=CONNECTION_TYPES.get(conn.get("ConnectionTypeID") or 0, "OTHER"),
                max_kw=float(conn.get("PowerKW") or 0),
                count=int(conn.get("Quantity") or 1),
            )
        )
    usage = poi.get("UsageType") or {}
    note = "Mitgliedschaft nötig" if usage.get("IsMembershipRequired") else None
    if usage.get("IsAccessKeyRequired"):
        note = "Zugangsschlüssel nötig"
    town = ", ".join(x for x in (addr.get("AddressLine1"), addr.get("Town")) if x)
    return Charger(
        id=f"ocm:{poi['ID']}",
        sources=[SourceRef(provider=NAME, id=str(poi["ID"]))],
        name=addr.get("Title") or "Ladestation",
        operator=(poi.get("OperatorInfo") or {}).get("Title"),
        lat=float(addr["Latitude"]),
        lon=float(addr["Longitude"]),
        address=town or None,
        connectors=connectors,
        access_note=note,
    )


class OpenChargeMap:
    name = NAME
    live = False

    def __init__(self, api_key: str, health: Health, client: httpx.AsyncClient | None = None):
        self.key = api_key
        self.health = health
        self.client = client or httpx.AsyncClient(timeout=15, headers={"User-Agent": "ps4-route/0.1"})

    async def _get(self, params: dict[str, Any]) -> list[Charger]:
        self.health.spend(self.name)
        base: dict[str, Any] = {
            "maxresults": 200,
            "compact": "false",
            "verbose": "false",
            "connectiontypeid": "33,25,1036",
        }
        try:
            r = await self.client.get(URL, params={**base, **params}, headers={"X-API-Key": self.key})
        except httpx.HTTPError:
            self.health.error(self.name, "network")
            raise ProviderError(self.name, "network", "Open Charge Map nicht erreichbar.")
        if r.status_code != 200:
            self.health.error(self.name, str(r.status_code))
            raise ProviderError(self.name, "http", f"Open Charge Map Fehler {r.status_code}.")
        self.health.ok(self.name)
        return [c for c in (parse_poi(p) for p in r.json()) if c is not None]

    async def search_bbox(self, south: float, west: float, north: float, east: float, min_kw: float) -> list[Charger]:
        params: dict[str, Any] = {"boundingbox": f"({south},{west}),({north},{east})"}
        if min_kw >= 1:
            params["minpowerkw"] = min_kw
        return await self._get(params)

    async def search_near(self, lat: float, lon: float, radius_m: float, min_kw: float) -> list[Charger]:
        params: dict[str, Any] = {"latitude": lat, "longitude": lon, "distance": radius_m / 1000, "distanceunit": "km"}
        if min_kw >= 1:
            params["minpowerkw"] = min_kw
        return await self._get(params)
