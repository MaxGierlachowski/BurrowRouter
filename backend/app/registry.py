"""Builds the AppContext from settings: picks real or mock providers per slot."""

from app.charger_service import ChargerService
from app.config import Settings
from app.context import AppContext
from app.db import Database
from app.providers.chargers.base import ChargerProvider
from app.providers.geocoding.base import GeocodingProvider
from app.providers.health import Health
from app.providers.llm.base import LlmProvider
from app.providers.places.base import PlacesProvider
from app.providers.routing.base import RoutingProvider
from app.providers.vehicle.base import VehicleProvider
from app.vehicle_profile import VehicleProfile, load_profile
from app.vehicle_service import VehicleService


def build_context(settings: Settings, db: Database | None = None) -> AppContext:
    db = db or Database(settings.data_dir / "ps4route.sqlite")
    health = Health(db)
    profile = load_profile(settings.vehicle_profile_path)

    vehicle = _vehicle(settings, profile, health)
    routing = _routing(settings, profile, health)
    chargers = [_charger(name, settings, health) for name in settings.charger_provider_list()]
    places = _places(settings, health)
    geocoder = _geocoder(settings, health)
    llm = _llm(settings, health)

    health.register(vehicle.name, "vehicle")
    health.register(routing.name, "routing")
    for c in chargers:
        health.register(c.name, "chargers")
    health.register(places.name, "places")
    health.register(geocoder.name, "geocoding")
    if llm:
        health.register(llm.name, "llm")

    return AppContext(
        settings=settings,
        db=db,
        health=health,
        profile=profile,
        vehicle=VehicleService(vehicle, db, settings, health),
        chargers=ChargerService(chargers, db, settings, health),
        routing=routing,
        places=places,
        geocoder=geocoder,
        llm=llm,
    )


def _vehicle(s: Settings, profile: VehicleProfile, health: Health) -> VehicleProvider:
    if s.provider_for("vehicle") == "polestar":
        from app.providers.vehicle.polestar import PolestarVehicle

        return PolestarVehicle(s)
    from app.providers.vehicle.mock import MockVehicle

    return MockVehicle(profile)


def _routing(s: Settings, profile: VehicleProfile, health: Health) -> RoutingProvider:
    if s.provider_for("routing") == "tomtom":
        from app.providers.routing.tomtom import TomTomRouting

        health.limits["tomtom_ldevr"] = s.budget_tomtom_ldevr_per_day
        health.limits["tomtom_route"] = s.budget_tomtom_other_per_day
        return TomTomRouting(s.tomtom_api_key, profile, health)
    from app.providers.routing.mock import MockRouting

    return MockRouting(profile)


def _charger(name: str, s: Settings, health: Health) -> ChargerProvider:
    if name == "google_places":
        from app.providers.chargers.google_places import GooglePlacesChargers

        health.limits["google_places"] = s.budget_google_per_day
        return GooglePlacesChargers(s.google_maps_api_key, health)
    if name == "open_charge_map":
        from app.providers.chargers.open_charge_map import OpenChargeMap

        health.limits["open_charge_map"] = s.budget_ocm_per_day
        return OpenChargeMap(s.ocm_api_key, health)
    if name == "mock":
        from app.providers.chargers.mock import MockChargers

        return MockChargers()
    raise ValueError(f"Unknown charger provider {name!r} (ladestellen_at is intentionally not implemented)")


def _places(s: Settings, health: Health) -> PlacesProvider:
    if s.provider_for("places") == "google_places":
        from app.providers.places.google_places import GooglePlaces

        health.limits["google_places"] = s.budget_google_per_day
        return GooglePlaces(s.google_maps_api_key, health)
    from app.providers.places.mock import MockPlaces

    return MockPlaces()


def _geocoder(s: Settings, health: Health) -> GeocodingProvider:
    if s.provider_for("geocoding") == "tomtom":
        from app.providers.geocoding.tomtom import TomTomGeocoder

        health.limits["tomtom_geocode"] = s.budget_tomtom_other_per_day
        return TomTomGeocoder(s.tomtom_api_key, health)
    from app.providers.geocoding.mock import MockGeocoder

    return MockGeocoder()


def _llm(s: Settings, health: Health) -> LlmProvider | None:
    kind = s.provider_for("llm")
    if kind == "anthropic":
        if not s.anthropic_api_key:
            return None
        from app.providers.llm.anthropic import AnthropicLlm

        return AnthropicLlm(s)
    from app.providers.llm.mock import MockLlm

    return MockLlm()
