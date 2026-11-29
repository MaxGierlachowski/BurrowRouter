"""Mock vehicle: in-memory state, adjustable through the dev endpoint."""

from datetime import timedelta

from app.db import utcnow
from app.models import ChargingState, LatLon, VehicleStatus
from app.vehicle_profile import VehicleProfile


class MockVehicle:
    name = "mock_vehicle"

    def __init__(self, profile: VehicleProfile):
        self.profile = profile
        self.soc = 80.0
        self.location = LatLon(lat=48.2566, lon=16.3990)  # Wien Floridsdorf
        self.charging_state: ChargingState = "not_connected"
        self.measured_at = utcnow() - timedelta(minutes=4)
        self.target_soc = 90.0

    def set_state(self, soc: float, location: LatLon | None, charging_state: ChargingState) -> None:
        self.soc = soc
        if location:
            self.location = location
        self.charging_state = charging_state
        self.measured_at = utcnow()

    async def fetch(self) -> VehicleStatus:
        kwh = self.profile.soc_to_kwh(self.soc)
        return VehicleStatus(
            soc_percent=self.soc,
            range_km=round(kwh / 19.0 * 100),
            charging_state=self.charging_state,
            charge_power_kw=None,
            target_soc_percent=self.target_soc,
            location=self.location,
            location_measured_at=self.measured_at,
            online=True,
            outside_temp_c=8.0,
            measured_at=self.measured_at,
            fetched_at=utcnow(),
            source="mock",
        )

    async def set_target_soc(self, percent: int) -> None:
        self.target_soc = float(percent)

    async def close(self) -> None:
        return None
