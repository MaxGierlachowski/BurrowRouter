"""Everything a request handler, the planner or the assistant needs, in one place."""

from dataclasses import dataclass, field

from app.charger_service import ChargerService
from app.config import Settings
from app.db import Database
from app.providers.geocoding.base import GeocodingProvider
from app.providers.health import Health
from app.providers.llm.base import LlmProvider
from app.providers.places.base import PlacesProvider
from app.providers.routing.base import RoutingProvider
from app.vehicle_profile import VehicleProfile
from app.vehicle_service import VehicleService


@dataclass
class AppContext:
    settings: Settings
    db: Database
    health: Health
    profile: VehicleProfile
    vehicle: VehicleService
    chargers: ChargerService
    routing: RoutingProvider
    places: PlacesProvider
    geocoder: GeocodingProvider
    llm: LlmProvider | None
    extras: dict[str, object] = field(default_factory=dict)
