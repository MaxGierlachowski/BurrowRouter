"""Phase 0 smoke test: read SoC, range, location and charging status from the real car.

Usage (from the repo root):
    cd backend && POLESTAR_EMAIL=... POLESTAR_PASSWORD=... uv run python ../scripts/smoke_polestar.py

Read only: it never wakes the car or sends commands. The VIN is masked in the output.
"""

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import Settings  # noqa: E402
from app.providers.health import ProviderError  # noqa: E402
from app.providers.vehicle.polestar import PolestarVehicle  # noqa: E402


async def main() -> int:
    settings = Settings()
    if not (settings.polestar_email and settings.polestar_password):
        print("POLESTAR_EMAIL und POLESTAR_PASSWORD setzen (Umgebung oder backend/.env).")
        return 2
    provider = PolestarVehicle(settings)
    try:
        status = await provider.fetch()
    except ProviderError as exc:
        print(f"Fehler ({exc.code}): {exc.message}")
        return 1
    finally:
        await provider.close()
    car = provider._car
    vin = getattr(car, "vin", "") or ""
    print(f"Fahrzeug:       {getattr(car, 'model_name', '?')} MY{getattr(car, 'model_year', '?')}, VIN ***{vin[-4:]}")
    print(f"Akkustand:      {status.soc_percent} %")
    print(f"Reichweite:     {status.range_km} km")
    power, target = status.charge_power_kw, status.target_soc_percent
    print(f"Ladestatus:     {status.charging_state} (Leistung {power} kW, Ziel {target} %)")
    print(f"Online:         {status.online} {status.offline_reason or ''}")
    if status.location and os.environ.get("SHOW_LOCATION") == "1":
        print(f"Standort:       {status.location.lat:.5f}, {status.location.lon:.5f}")
    else:
        print(f"Standort:       {'vorhanden (SHOW_LOCATION=1 zum Anzeigen)' if status.location else 'nicht verfügbar'}")
    print(f"Gemessen:       {status.measured_at}  (abgefragt {status.fetched_at})")
    print(f"Außentemperatur: {status.outside_temp_c} °C")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
