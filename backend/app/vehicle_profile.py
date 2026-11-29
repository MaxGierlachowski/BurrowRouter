"""Vehicle profile (vehicle_profile.yaml) and the small energy model built on it."""

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel


class TempSurcharge(BaseModel):
    below_c: float
    percent: float


class VehicleProfile(BaseModel):
    variant: str
    model_year: int | None = None
    gross_capacity_kwh: float
    usable_capacity_kwh: float
    max_dc_kw: float
    max_ac_kw: float
    connectors: list[str]
    charge_curve: list[tuple[float, float]]
    consumption_kwh_per_100km: dict[int, float]
    auxiliary_kw: float = 0.8
    charging_overhead_min: float = 2
    temperature_surcharge: list[TempSurcharge] = []

    def soc_to_kwh(self, soc_percent: float) -> float:
        return self.usable_capacity_kwh * soc_percent / 100

    def kwh_to_soc(self, kwh: float) -> float:
        return 100 * kwh / self.usable_capacity_kwh

    def surcharge_factor(self, temp_c: float) -> float:
        for row in sorted(self.temperature_surcharge, key=lambda r: r.below_c):
            if temp_c < row.below_c:
                return 1 + row.percent / 100
        return 1.0

    def drive_consumption_at(self, speed_kmh: float, temp_c: float) -> float:
        """kWh/100 km for driving only (no auxiliaries), including the cold surcharge."""
        table = sorted(self.consumption_kwh_per_100km.items())
        return _interpolate(table, speed_kmh) * self.surcharge_factor(temp_c)

    def consumption_at(self, speed_kmh: float, temp_c: float) -> float:
        """kWh/100 km at a constant speed including auxiliaries and the cold surcharge."""
        aux = self.auxiliary_kw / max(speed_kmh, 10) * 100 * self.surcharge_factor(temp_c)
        return self.drive_consumption_at(speed_kmh, temp_c) + aux

    def curve_kw(self, soc_percent: float) -> float:
        return _interpolate(self.charge_curve, soc_percent)

    def charge_minutes(self, from_soc: float, to_soc: float, charger_kw: float) -> float:
        """Charging time with the car's curve, capped by the charger (1 % steps)."""
        if to_soc <= from_soc:
            return 0.0
        minutes = self.charging_overhead_min
        soc = from_soc
        while soc < to_soc:
            step = min(1.0, to_soc - soc)
            power = max(1.0, min(self.curve_kw(soc + step / 2), charger_kw, self.max_dc_kw))
            minutes += self.soc_to_kwh(step) / power * 60
            soc += step
        return minutes


def _interpolate(points: list[tuple[float, float]] | list[tuple[int, float]], x: float) -> float:
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


@lru_cache
def load_profile(path: Path) -> VehicleProfile:
    return VehicleProfile.model_validate(yaml.safe_load(path.read_text()))
