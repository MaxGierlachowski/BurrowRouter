"""Vehicle status with snapshot cache, backoff, circuit breaker and manual override."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from app.config import Settings
from app.db import Database, utcnow
from app.models import VehicleStatus
from app.providers.health import Health, ProviderError
from app.providers.vehicle.base import VehicleProvider

log = logging.getLogger(__name__)

SnapshotListener = Callable[[VehicleStatus], Awaitable[None]]


class VehicleService:
    def __init__(self, provider: VehicleProvider, db: Database, settings: Settings, health: Health):
        self.provider = provider
        self.db = db
        self.settings = settings
        self.health = health
        self.listeners: list[SnapshotListener] = []
        self.last: VehicleStatus | None = db.latest_snapshot()
        self.last_fetch_at: datetime | None = None
        self.next_allowed_at: datetime | None = None
        self.failures = 0
        self.last_error: str | None = None
        self._lock = asyncio.Lock()

    async def status(self, refresh: bool = False) -> VehicleStatus:
        async with self._lock:
            if self._should_fetch(refresh):
                await self._fetch()
        return self._decorate()

    def _should_fetch(self, refresh: bool) -> bool:
        now = utcnow()
        if self.next_allowed_at and now < self.next_allowed_at:
            return False  # backoff or open circuit
        if self.last_fetch_at is None:
            return True
        min_gap = self.settings.vehicle_manual_refresh_min_s if refresh else self.settings.vehicle_poll_interval_s
        return (now - self.last_fetch_at).total_seconds() >= min_gap

    async def _fetch(self) -> None:
        self.last_fetch_at = utcnow()
        try:
            status = await asyncio.wait_for(self.provider.fetch(), timeout=30)
        except (ProviderError, TimeoutError, OSError) as exc:
            self._fail(exc.message if isinstance(exc, ProviderError) else f"Keine Verbindung: {exc!r}")
            return
        except Exception as exc:  # unknown library errors must not crash the API
            log.exception("vehicle provider failed")
            self._fail(f"Unerwarteter Fehler der Fahrzeug-API: {type(exc).__name__}")
            return
        self.failures = 0
        self.next_allowed_at = None
        self.last_error = None
        self.health.ok(self.provider.name)
        await self.ingest(status)

    def _fail(self, message: str) -> None:
        self.failures += 1
        self.last_error = message
        self.health.error(self.provider.name, message)
        # exponential backoff, after 3 failures the circuit stays open for 5 minutes
        delay = 300 if self.failures >= 3 else min(300, 30 * 2 ** (self.failures - 1))
        self.next_allowed_at = utcnow() + timedelta(seconds=delay)
        log.warning("vehicle fetch failed (%s), next try in %ss", message, delay)

    async def ingest(self, status: VehicleStatus) -> None:
        """Store a new reading (from polling, a stream, a manual override or the mock)."""
        if self.last and self.last.source == "manual" and status.source != "manual":
            # keep the manual value until the car reports something newer
            if status.measured_at and self.last.measured_at and status.measured_at <= self.last.measured_at:
                return
        if status.location is None and self.last and self.last.location:
            status = status.model_copy(
                update={"location": self.last.location, "location_measured_at": self.last.location_measured_at}
            )
        self.db.add_snapshot(status)
        self.last = status
        for listener in self.listeners:
            try:
                await listener(status)
            except Exception:
                log.exception("snapshot listener failed")

    async def set_manual(self, soc_percent: float) -> VehicleStatus:
        now = utcnow()
        base = self.last
        manual = VehicleStatus(
            soc_percent=soc_percent,
            range_km=None,
            charging_state=base.charging_state if base else "unknown",
            location=base.location if base else None,
            location_measured_at=base.location_measured_at if base else None,
            online=base.online if base else None,
            measured_at=now,
            fetched_at=now,
            source="manual",
        )
        await self.ingest(manual)
        return self._decorate()

    def _decorate(self) -> VehicleStatus:
        now = utcnow()
        if self.last is None:
            return VehicleStatus(
                soc_percent=None,
                source="manual",
                stale=True,
                last_error=self.last_error,
                warnings=["Noch kein Fahrzeugstatus vorhanden. Bitte Akkustand manuell eingeben."],
            )
        status = self.last.model_copy()
        warnings: list[str] = []
        if status.measured_at:
            age = (now - status.measured_at).total_seconds() / 60
            status.age_minutes = round(age, 1)
            status.stale = age > self.settings.vehicle_stale_after_min
            if status.stale:
                warnings.append(f"Fahrzeugdaten sind {format_age(age)} alt.")
        if status.charging_state == "charging":
            warnings.append("Auto lädt gerade, der Akkustand ändert sich schnell.")
        if status.source == "manual":
            warnings.append("Akkustand wurde manuell eingegeben.")
        if self.last_error:
            warnings.append(f"Letzte Abfrage fehlgeschlagen: {self.last_error}")
        status.warnings = warnings
        status.last_error = self.last_error
        return status


def format_age(minutes: float) -> str:
    if minutes < 90:
        return f"{minutes:.0f} min"
    if minutes < 48 * 60:
        return f"{minutes / 60:.0f} h"
    return f"{minutes / 1440:.0f} Tage"
