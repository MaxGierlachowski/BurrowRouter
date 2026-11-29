"""API data models shared by routes, planner and assistant."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, computed_field

ChargingState = Literal["not_connected", "connected", "charging", "complete", "error", "unknown"]
ConnectorType = Literal["CCS2", "TYPE2", "CHADEMO", "OTHER"]
AvailabilityStatus = Literal["free", "busy", "out_of_service", "unknown"]


class LatLon(BaseModel):
    lat: float
    lon: float


# ---------- Vehicle ----------


class VehicleStatus(BaseModel):
    soc_percent: float | None
    range_km: float | None = None
    charging_state: ChargingState = "unknown"
    charge_power_kw: float | None = None
    target_soc_percent: float | None = None
    minutes_to_target: int | None = None
    location: LatLon | None = None
    location_measured_at: datetime | None = None
    online: bool | None = None
    offline_reason: str | None = None
    outside_temp_c: float | None = None
    measured_at: datetime | None = None
    fetched_at: datetime | None = None
    source: Literal["polestar", "mock", "manual"] = "mock"
    age_minutes: float | None = None
    stale: bool = False
    warnings: list[str] = []
    last_error: str | None = None


class ManualSocRequest(BaseModel):
    soc_percent: float = Field(ge=0, le=100)


class MockVehicleRequest(BaseModel):
    soc_percent: float = Field(ge=0, le=100)
    lat: float | None = None
    lon: float | None = None
    charging_state: ChargingState = "not_connected"


# ---------- Chargers and places ----------


class Connector(BaseModel):
    type: ConnectorType
    max_kw: float
    count: int = 1
    available_count: int | None = None
    out_of_service_count: int | None = None


class SourceRef(BaseModel):
    provider: str
    id: str
    availability_updated_at: datetime | None = None
    available_count: int | None = None
    total_count: int | None = None


class Charger(BaseModel):
    id: str
    sources: list[SourceRef]
    name: str
    operator: str | None = None
    lat: float
    lon: float
    address: str | None = None
    connectors: list[Connector] = []
    availability_updated_at: datetime | None = None
    is_24_7: bool | None = None
    access_note: str | None = None
    amenities_nearby: list[str] | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def compatible(self) -> bool:
        """Has a plug the Polestar 4 can use (CCS2 for DC, Type 2 for AC)."""
        return any(c.type in ("CCS2", "TYPE2") for c in self.connectors)

    def dc_kw(self) -> float:
        return max((c.max_kw for c in self.connectors if c.type == "CCS2"), default=0.0)


class Availability(BaseModel):
    status: AvailabilityStatus = "unknown"
    available: int | None = None
    total: int | None = None
    out_of_service: int | None = None
    updated_at: datetime | None = None
    age_minutes: float | None = None
    probable: bool = False  # data older than the stale threshold
    relevant: bool = True  # false when departure is in the future


class Place(BaseModel):
    id: str
    source: str
    name: str
    lat: float
    lon: float
    address: str | None = None
    distance_m: float | None = None
    open_at_arrival: bool | None = None
    types: list[str] = []


# ---------- Plans ----------


class Preferences(BaseModel):
    min_soc_at_stop_percent: float = Field(10, ge=0, le=50)
    min_soc_at_destination_percent: float = Field(15, ge=0, le=90)
    max_charge_to_percent: float = Field(80, ge=30, le=100)
    min_charger_power_kw: float = Field(100, ge=3, le=400)
    preferred_operators: list[str] = []
    avoided_operators: list[str] = []
    avoid_tolls: bool = False
    avoid_ferries: bool = False
    avoid_motorways: bool = False
    speed_factor: float = Field(1.0, ge=0.7, le=1.3)
    outside_temp_c: float | None = None
    charger_at_destination: bool = False


class Waypoint(BaseModel):
    """Either a free-text query or coordinates (or both, coordinates win)."""

    query: str | None = None
    lat: float | None = None
    lon: float | None = None
    name: str | None = None


class NamedPoint(BaseModel):
    name: str
    lat: float
    lon: float
    score: float | None = None


class PinnedStop(BaseModel):
    charger_id: str
    name: str
    lat: float
    lon: float
    charge_to_percent: float | None = None
    soft: bool = False  # set by the planner when replacing a busy or excluded stop


class ExcludedCharger(BaseModel):
    charger_id: str
    name: str | None = None
    lat: float
    lon: float


class PlanRequest(BaseModel):
    origin: Waypoint | None = None  # default: car location
    phone_location: LatLon | None = None
    destination: Waypoint
    via: list[Waypoint] = []
    start_soc_percent: float | None = Field(None, ge=0, le=100)
    depart_at: datetime | None = None
    preferences: Preferences = Preferences()
    pinned_stops: list[PinnedStop] = []
    excluded_chargers: list[ExcludedCharger] = []


class Alternative(BaseModel):
    charger: Charger
    power_kw: float
    delta_minutes: float
    detour_km: float
    availability: Availability


class Stop(BaseModel):
    index: int
    kind: Literal["charge", "via"] = "charge"
    charger: Charger | None = None
    name: str
    lat: float
    lon: float
    connector_type: ConnectorType | None = None
    power_kw: float | None = None
    arrival_soc_percent: float
    departure_soc_percent: float
    charge_minutes: float = 0
    arrival_at: datetime
    departure_at: datetime
    distance_from_start_km: float
    availability: Availability = Availability()
    alternatives: list[Alternative] = []
    pinned: bool = False
    inserted_by_planner: bool = False
    replaced_reason: str | None = None
    warnings: list[str] = []


class Leg(BaseModel):
    index: int
    from_name: str
    to_name: str
    distance_km: float
    drive_minutes: float
    start_soc_percent: float
    arrival_soc_percent: float
    polyline: str


class ForecastPoint(BaseModel):
    km: float
    soc_percent: float


class PlanError(BaseModel):
    code: str
    message: str
    suggestions: list[str] = []
    candidates: list[NamedPoint] = []
    nearby_chargers: list[Charger] = []


class Plan(BaseModel):
    id: str
    root_id: str
    parent_id: str | None = None
    version: int = 1
    status: Literal["current", "proposed", "discarded", "superseded"] = "current"
    active: bool = False
    created_at: datetime
    request: PlanRequest
    feasible: bool
    error: PlanError | None = None
    origin: NamedPoint | None = None
    destination: NamedPoint | None = None
    start_soc_percent: float | None = None
    depart_at: datetime
    arrive_at: datetime | None = None
    total_distance_km: float = 0
    drive_minutes: float = 0
    charge_minutes: float = 0
    total_minutes: float = 0
    arrival_soc_percent: float | None = None
    polyline: str = ""
    legs: list[Leg] = []
    stops: list[Stop] = []
    forecast: list[ForecastPoint] = []
    assumptions: list[str] = []
    warnings: list[str] = []
    sources: list[str] = []


class StopChange(BaseModel):
    change: Literal["added", "removed", "moved", "changed"]
    name: str
    detail: str


class PlanDiff(BaseModel):
    base_plan_id: str
    proposed_plan_id: str
    summary: str
    stops_delta: int
    delta_total_minutes: float
    delta_arrival_soc_percent: float | None
    base_arrival_soc_percent: float | None
    proposed_arrival_soc_percent: float | None
    changes: list[StopChange]


class ReplanRequest(BaseModel):
    from_current_position: bool = True
    phone_location: LatLon | None = None


class AssistantMessageRequest(BaseModel):
    plan_id: str | None = None
    text: str = Field(min_length=1, max_length=2000)


class LiveAlert(BaseModel):
    code: Literal["soc_below_forecast", "next_stop_below_min", "next_stop_unavailable"]
    message: str


class LiveState(BaseModel):
    plan_id: str
    active: bool
    checked_at: datetime | None = None
    km_along_route: float | None = None
    actual_soc_percent: float | None = None
    predicted_soc_percent: float | None = None
    deviation_percent: float | None = None
    next_stop_index: int | None = None
    predicted_arrival_soc_next_stop: float | None = None
    alerts: list[LiveAlert] = []


class MapsLink(BaseModel):
    url: str
    part: int
    parts: int
    label: str
    waypoints: list[str]


class ProviderStatus(BaseModel):
    slot: str
    name: str
    ok: bool
    last_error: str | None = None
    last_error_at: datetime | None = None
    last_ok_at: datetime | None = None
    calls_today: int = 0
    daily_limit: int | None = None
