"""Polestar 4 via the unofficial C3 client (unofficial-polestar-api==0.3.3).

Read only. Never calls wakeup or any command except the optional target SoC (feature flag).
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from grpclib.const import Status as GrpcStatus
from grpclib.exceptions import GRPCError
from polestar_api import PolestarApi
from polestar_api.auth import FileTokenStore
from polestar_api.exceptions import AuthError, MfaRequiredError, PolestarError
from polestar_api.models.battery import Battery, ChargerConnectionStatus, ChargingStatus

from app.config import Settings
from app.db import utcnow
from app.models import ChargingState, LatLon, VehicleStatus
from app.providers.health import ProviderError

log = logging.getLogger(__name__)
NAME = "polestar"


def _ts(value: Any) -> datetime | None:
    seconds = getattr(value, "seconds", 0) or 0
    return datetime.fromtimestamp(seconds, UTC) if seconds > 0 else None


def charging_state(b: Battery) -> ChargingState:
    conn = getattr(b, "charger_connection_status", ChargerConnectionStatus.UNSPECIFIED)
    status = getattr(b, "charging_status", ChargingStatus.UNSPECIFIED)
    if status in (ChargingStatus.CHARGING, ChargingStatus.SMART_CHARGING):
        return "charging"
    if status == ChargingStatus.DONE:
        return "complete"
    if status == ChargingStatus.ERROR or conn == ChargerConnectionStatus.FAULT:
        return "error"
    if conn == ChargerConnectionStatus.DISCONNECTED:
        return "not_connected"
    if conn == ChargerConnectionStatus.CONNECTED:
        return "connected"
    return "unknown"


def to_status(
    battery: Battery | None, location: Any = None, availability: Any = None, target: Any = None, weather: Any = None
) -> VehicleStatus:
    """Tolerant mapping: missing or new fields simply become None."""
    loc = None
    coord = getattr(location, "coordinate", None)
    if coord is not None and (coord.latitude or coord.longitude):
        loc = LatLon(lat=coord.latitude, lon=coord.longitude)
    state = charging_state(battery) if battery else "unknown"
    power_w = getattr(battery, "power_watts", 0) or 0
    to_target = getattr(battery, "time_to_target", 0) or 0  # ANNAHME: Minuten
    online, reason = None, None
    if availability is not None:
        online = bool(getattr(availability, "is_available", False))
        if not online:
            reason = getattr(getattr(availability, "unavailable_reason", None), "name", None)
    level = getattr(battery, "charge_level", None) if battery else None
    temp = getattr(weather, "temperature_celsius", None)
    return VehicleStatus(
        soc_percent=float(level) if level is not None and battery is not None else None,
        range_km=float(battery.range_km) if battery and battery.range_km else None,
        charging_state=state,
        charge_power_kw=round(power_w / 1000, 1) if state == "charging" and power_w else None,
        target_soc_percent=float(target.target_level)
        if target is not None and getattr(target, "target_level", None)
        else None,
        minutes_to_target=int(to_target) if state == "charging" and to_target > 0 else None,
        location=loc,
        location_measured_at=_ts(getattr(location, "timestamp", None)),
        online=online,
        offline_reason=reason,
        outside_temp_c=float(temp) if weather is not None and temp is not None else None,
        measured_at=_ts(getattr(battery, "timestamp", None)) if battery else None,
        fetched_at=utcnow(),
        source="polestar",
    )


class PolestarVehicle:
    name = NAME

    def __init__(self, settings: Settings):
        self.settings = settings
        self._api: PolestarApi | None = None
        self._car: Any = None
        self._lock = asyncio.Lock()
        self._last_location: Any = None

    async def _ensure(self) -> Any:
        if self._car is not None:
            return self._car
        if not self.settings.polestar_email or not self.settings.polestar_password:
            raise ProviderError(NAME, "not_configured", "POLESTAR_EMAIL und POLESTAR_PASSWORD fehlen.")
        store = FileTokenStore(self.settings.data_dir / "polestar_tokens.json")
        api = PolestarApi(self.settings.polestar_email, self.settings.polestar_password, token_store=store)
        await api.async_init()
        cars = await api.get_vehicles()
        if not cars:
            raise ProviderError(NAME, "no_vehicle", "Kein Fahrzeug im Polestar-Konto gefunden.")
        wanted = self.settings.polestar_vin
        car = next((c for c in cars if c.vin == wanted), None) if wanted else cars[0]
        if car is None:
            raise ProviderError(NAME, "no_vehicle", "Die konfigurierte VIN ist nicht im Konto.")
        self._api, self._car = api, car
        return car

    async def _reset(self) -> None:
        if self._api is not None:
            try:
                await self._api.close()
            except Exception:
                pass
        self._api = self._car = None

    async def fetch(self) -> VehicleStatus:
        async with self._lock:
            for attempt in range(2):
                try:
                    car = await self._ensure()
                    battery = await car.get_battery()
                    location = await self._optional(car.get_location)
                    availability = await self._optional(car.get_availability)
                    target = await self._optional(car.get_target_soc)
                    weather = await self._optional(car.get_weather)
                    if location is not None:
                        self._last_location = location
                    return to_status(battery, location, availability, target, weather)
                except MfaRequiredError:
                    await self._reset()
                    raise ProviderError(
                        NAME, "mfa_required", "Polestar ID verlangt einen Einmalcode (2FA). Das wird nicht unterstützt."
                    )
                except AuthError as exc:
                    await self._reset()
                    raise ProviderError(NAME, "auth_failed", f"Polestar Login fehlgeschlagen: {exc}")
                except GRPCError as exc:
                    await self._reset()
                    if exc.status == GrpcStatus.UNAUTHENTICATED and attempt == 0:
                        continue  # token expired mid-request: one fresh login
                    code = "rate_limited" if exc.status == GrpcStatus.RESOURCE_EXHAUSTED else "api_error"
                    raise ProviderError(NAME, code, f"Polestar API Fehler: {exc.status.name}")
                except PolestarError as exc:
                    await self._reset()
                    raise ProviderError(NAME, "api_error", f"Polestar API Fehler: {type(exc).__name__}")
                except OSError as exc:
                    await self._reset()
                    raise ProviderError(NAME, "network", f"Polestar nicht erreichbar: {type(exc).__name__}")
            raise ProviderError(NAME, "auth_failed", "Polestar Token konnte nicht erneuert werden.")

    @staticmethod
    async def _optional(call: Callable[[], Awaitable[Any]]) -> Any:
        """Secondary data: failures must not hide the battery value."""
        try:
            return await call()
        except (GRPCError, PolestarError, OSError) as exc:
            log.info("optional polestar call %s failed: %s", getattr(call, "__name__", "?"), type(exc).__name__)
            return None

    async def start_streams(self, ingest: Callable[[VehicleStatus], Awaitable[None]]) -> None:
        """Battery stream from the Polestar cloud (not the car). Reconnects with backoff."""
        delay = 60.0
        while True:
            try:
                car = await self._ensure()
                async for battery in car.stream_battery():
                    delay = 60.0
                    await ingest(to_status(battery, self._last_location))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.info("polestar battery stream ended (%s), retry in %.0fs", type(exc).__name__, delay)
                await self._reset()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 900)

    async def set_target_soc(self, percent: int) -> None:
        if not self.settings.feature_set_target_soc:
            raise ProviderError(NAME, "disabled", "Ladeziel setzen ist deaktiviert (FEATURE_SET_TARGET_SOC).")
        car = await self._ensure()
        await car.set_target_soc(percent)

    async def close(self) -> None:
        await self._reset()
