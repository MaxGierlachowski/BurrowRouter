"""Aggregates charger providers: caching, deduplication, compatibility, availability."""

import logging
import time
from datetime import datetime
from typing import Any

from app.config import Settings
from app.db import Database, utcnow
from app.geo import Point, bbox_around, haversine_km, project
from app.models import Availability, AvailabilityStatus, Charger, Connector
from app.providers.chargers.base import ChargerProvider
from app.providers.health import Health, ProviderError

log = logging.getLogger(__name__)

MERGE_DISTANCE_M = 50
MATCH_DISTANCE_M = 100


class ChargerService:
    def __init__(self, providers: list[ChargerProvider], db: Database, settings: Settings, health: Health):
        self.providers = providers
        self.db = db
        self.settings = settings
        self.health = health
        self.seen: dict[str, Charger] = {}  # id -> last seen charger, for detail lookups
        self._memory: dict[str, tuple[float, list[Charger]]] = {}

    # ---------- queries ----------

    async def bbox(self, south: float, west: float, north: float, east: float, min_kw: float = 0) -> list[Charger]:
        key = f"bbox:{south:.2f}:{west:.2f}:{north:.2f}:{east:.2f}:{min_kw:.0f}"
        return await self._query(key, lambda p: p.search_bbox(south, west, north, east, min_kw))

    async def near(self, lat: float, lon: float, radius_m: float, min_kw: float = 0) -> list[Charger]:
        key = f"near:{lat:.3f}:{lon:.3f}:{radius_m:.0f}:{min_kw:.0f}"
        found = await self._query(key, lambda p: p.search_near(lat, lon, radius_m, min_kw))
        return sorted(found, key=lambda c: haversine_km((lat, lon), (c.lat, c.lon)))

    async def along(self, route: list[Point], corridor_km: float, min_kw: float = 0) -> list[Charger]:
        """Chargers within corridor_km of the route, sorted by position along the route."""
        found: dict[str, Charger] = {}
        for chunk in _chunks(route, 40):
            s, w, n, e = bbox_around(chunk, corridor_km)
            for ch in await self.bbox(s, w, n, e, min_kw):
                found[ch.id] = ch
        result = []
        for ch in found.values():
            proj = project((ch.lat, ch.lon), route)
            if proj.off_route_km <= corridor_km:
                result.append((proj.km_along, ch))
        return [ch for _, ch in sorted(result, key=lambda r: r[0])]

    async def match(self, lat: float, lon: float, name: str | None = None) -> Charger | None:
        """Best known station within 100 m of a routing stop (for live data and operator)."""
        nearby = await self.near(lat, lon, MATCH_DISTANCE_M * 3)
        close = [c for c in nearby if haversine_km((lat, lon), (c.lat, c.lon)) * 1000 <= MATCH_DISTANCE_M]
        return close[0] if close else None

    def get(self, charger_id: str) -> Charger | None:
        return self.seen.get(charger_id)

    async def refresh(self, charger: Charger) -> Charger:
        """Fresh copy of a station (availability), falling back to what we have."""
        fresh = await self.match(charger.lat, charger.lon)
        return fresh or charger

    # ---------- internals ----------

    async def _query(self, key: str, call: Any) -> list[Charger]:
        lists: list[list[Charger]] = []
        for provider in self.providers:
            pkey = f"chargers:{provider.name}:{key}"
            cached = self._cache_get(provider, pkey)
            if cached is not None:
                lists.append(cached)
                continue
            try:
                result = await call(provider)
                self.health.ok(provider.name)
            except ProviderError as exc:
                self.health.error(provider.name, exc.message)
                log.warning("charger provider %s failed: %s", provider.name, exc.message)
                continue
            except Exception as exc:
                self.health.error(provider.name, f"{type(exc).__name__}: {exc}")
                log.exception("charger provider %s failed", provider.name)
                continue
            self._cache_set(provider, pkey, result)
            lists.append(result)
        merged = [c for c in (normalize(ch) for ch in merge(lists)) if c is not None]
        for c in merged:
            self.seen[c.id] = c
        return merged

    def _cache_get(self, provider: ChargerProvider, key: str) -> list[Charger] | None:
        if provider.name == "mock":
            return None
        if provider.name == "google_places":
            # Google Places content must not be stored: short in-memory TTL only (see DECISIONS.md).
            hit = self._memory.get(key)
            if hit and time.monotonic() - hit[0] < self.settings.cache_availability_ttl_s:
                return hit[1]
            return None
        raw = self.db.cache_get(key)
        return [Charger.model_validate(c) for c in raw] if raw is not None else None

    def _cache_set(self, provider: ChargerProvider, key: str, chargers: list[Charger]) -> None:
        if provider.name == "mock":
            return
        if provider.name == "google_places":
            self._memory[key] = (time.monotonic(), chargers)
            return
        ttl = self.settings.cache_availability_ttl_s if provider.live else self.settings.cache_static_ttl_s
        self.db.cache_set(key, [c.model_dump(mode="json") for c in chargers], ttl)


def _chunks(route: list[Point], length_km: float) -> list[list[Point]]:
    """Consecutive pieces of about length_km (sharing their end points)."""
    chunks, current, acc = [], [route[0]], 0.0
    for a, b in zip(route, route[1:]):
        current.append(b)
        acc += haversine_km(a, b)
        if acc >= length_km:
            chunks.append(current)
            current, acc = [b], 0.0
    if len(current) > 1 or not chunks:
        chunks.append(current)
    return chunks


def normalize(ch: Charger) -> Charger | None:
    """Drop plugs the Polestar 4 cannot use. Stations with only CHAdeMO are dropped,
    stations with unknown plugs stay (shown grey, never used for routing)."""
    connectors = [c for c in ch.connectors if c.type != "CHADEMO"]
    if not connectors:
        return None
    return ch.model_copy(update={"connectors": connectors})


def _similar(a: Charger, b: Charger) -> bool:
    if haversine_km((a.lat, a.lon), (b.lat, b.lon)) * 1000 > MERGE_DISTANCE_M:
        return False
    op_a, op_b = (a.operator or "").lower(), (b.operator or "").lower()
    if op_a and op_b and (op_a in op_b or op_b in op_a):
        return True
    words_a = {w for w in a.name.lower().split() if len(w) > 2}
    words_b = {w for w in b.name.lower().split() if len(w) > 2}
    return bool(words_a & words_b) or not (op_a and op_b)


def merge(lists: list[list[Charger]]) -> list[Charger]:
    """Merge the same physical station reported by several providers.

    The first provider in the list wins for name and id; live availability comes from the
    source with the newest timestamp; all sources stay listed.
    """
    merged: list[Charger] = []
    for chargers in lists:
        for ch in chargers:
            twin = next((m for m in merged if _similar(m, ch)), None)
            if twin is None:
                merged.append(ch)
                continue
            idx = merged.index(twin)
            merged[idx] = _combine(twin, ch)
    return merged


def _combine(a: Charger, b: Charger) -> Charger:
    newer = b if _ts(b.availability_updated_at) > _ts(a.availability_updated_at) else a
    connectors = (
        newer.connectors
        if any(c.available_count is not None for c in newer.connectors)
        else (a.connectors or b.connectors)
    )
    return a.model_copy(
        update={
            "sources": a.sources + [s for s in b.sources if s not in a.sources],
            "operator": a.operator or b.operator,
            "address": a.address or b.address,
            "connectors": connectors,
            "availability_updated_at": newer.availability_updated_at,
            "is_24_7": a.is_24_7 if a.is_24_7 is not None else b.is_24_7,
            "access_note": a.access_note or b.access_note,
        }
    )


def _ts(dt: datetime | None) -> float:
    return dt.timestamp() if dt else 0.0


def availability(
    charger: Charger, depart_at: datetime | None, stale_after_min: float, dc_only: bool = True
) -> Availability:
    """Availability summary over the usable connectors. Missing data is 'unknown', never 'free'."""
    now = utcnow()
    usable: list[Connector] = [c for c in charger.connectors if c.type == "CCS2" or (not dc_only and c.type == "TYPE2")]
    relevant = depart_at is None or (depart_at - now).total_seconds() < 15 * 60
    total = sum(c.count for c in usable)
    if not usable or any(c.available_count is None for c in usable):
        return Availability(status="unknown", total=total or None, relevant=relevant)
    free = sum(c.available_count or 0 for c in usable)
    oos = sum(c.out_of_service_count or 0 for c in usable)
    updated = charger.availability_updated_at
    age = (now - updated).total_seconds() / 60 if updated else None
    status: AvailabilityStatus
    if total - oos <= 0:
        status = "out_of_service"
    elif free == 0:
        status = "busy"
    else:
        status = "free"
    return Availability(
        status=status,
        available=free,
        total=total,
        out_of_service=oos,
        updated_at=updated,
        age_minutes=round(age, 1) if age is not None else None,
        probable=age is None or age > stale_after_min,
        relevant=relevant,
    )
