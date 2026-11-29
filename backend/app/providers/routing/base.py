"""Routing provider interface (modelled after TomTom Long Distance EV Routing)."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from app.geo import Point
from app.models import ConnectorType


@dataclass
class LegRequest:
    origin: Point
    destination: Point
    start_kwh: float
    min_kwh_at_destination: float
    min_kwh_at_stop: float
    max_charge_kwh: float  # never plan to charge above this
    depart_at: datetime
    min_charger_kw: float
    temp_c: float
    speed_factor: float = 1.0
    avoid_tolls: bool = False
    avoid_ferries: bool = False
    avoid_motorways: bool = False
    avoided_operators: list[str] = field(default_factory=list)
    preferred_operators: list[str] = field(default_factory=list)
    excluded_points: list[Point] = field(default_factory=list)  # chargers never to use
    excluded_ids: list[str] = field(default_factory=list)  # provider specific ids


@dataclass
class RoutedStop:
    lat: float
    lon: float
    name: str
    operator: str | None
    provider_id: str | None
    power_kw: float
    connector_type: ConnectorType
    arrival_kwh: float
    departure_kwh: float
    charge_minutes: float
    km_from_leg_start: float
    drive_minutes_from_leg_start: float


@dataclass
class RoutedLeg:
    points: list[Point]
    distance_km: float
    drive_minutes: float  # without charging
    arrival_kwh: float
    consumption_kwh: float
    stops: list[RoutedStop]


class RoutingError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, object] | None = None):
        super().__init__(message)
        self.code = code  # unreachable | soc_too_low | invalid_params | quota | timeout | provider
        self.message = message
        self.details = details or {}


class RoutingProvider(Protocol):
    name: str

    async def plan_leg(self, req: LegRequest) -> RoutedLeg:
        """EV route from origin to destination, inserting charging stops as needed."""
        ...

    async def drive_leg(self, req: LegRequest) -> RoutedLeg:
        """Plain route with energy estimate and no charging stops (may end below zero)."""
        ...
