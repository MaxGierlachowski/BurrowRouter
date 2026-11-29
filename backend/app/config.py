"""Runtime configuration from environment variables (.env)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "mock" runs everything without keys; "real" picks the real provider for each slot.
    providers: str = "mock"
    vehicle_provider: str | None = None  # polestar | mock
    routing_provider: str | None = None  # tomtom | mock
    charger_providers: str | None = None  # comma list: google_places,open_charge_map,mock
    places_provider: str | None = None  # google_places | mock
    geocoding_provider: str | None = None  # tomtom | mock
    llm_provider: str | None = None  # anthropic | mock

    api_token: str = ""
    cors_origins: str = ""
    data_dir: Path = BACKEND_DIR / "data"
    vehicle_profile_path: Path = BACKEND_DIR / "vehicle_profile.yaml"

    polestar_email: str = ""
    polestar_password: str = ""
    polestar_vin: str = ""  # optional, first car on the account otherwise
    polestar_use_streams: bool = True
    feature_set_target_soc: bool = False

    tomtom_api_key: str = ""
    google_maps_api_key: str = ""
    ocm_api_key: str = ""

    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    anthropic_effort: str = "medium"
    anthropic_refusal_fallback: bool = True

    # Vehicle polling (protect the 12 V battery: never poll faster than this)
    vehicle_poll_interval_s: int = 600
    vehicle_manual_refresh_min_s: int = 60
    vehicle_stale_after_min: int = 30
    snapshot_retention_days: int = 90
    plan_retention_days: int = 30

    # Planner
    replace_busy_max_extra_min: float = 10.0
    default_outside_temp_c: float = 10.0
    corridor_km: float = 5.0
    availability_stale_after_min: int = 15

    # Caching and cost limits
    cache_static_ttl_s: int = 24 * 3600
    cache_availability_ttl_s: int = 120
    budget_tomtom_ldevr_per_day: int = 80
    budget_tomtom_other_per_day: int = 500
    budget_google_per_day: int = 150
    budget_ocm_per_day: int = 500

    # Assistant
    assistant_max_tool_calls: int = 8
    assistant_timeout_s: float = 60.0
    assistant_history_messages: int = 20

    maps_max_waypoints: int = 9

    def provider_for(self, slot: str) -> str:
        explicit = getattr(self, f"{slot}_provider", None)
        if explicit:
            return explicit
        if self.providers == "mock":
            return "mock"
        return {
            "vehicle": "polestar",
            "routing": "tomtom",
            "places": "google_places",
            "geocoding": "tomtom",
            "llm": "anthropic",
        }[slot]

    def charger_provider_list(self) -> list[str]:
        if self.charger_providers:
            return [p.strip() for p in self.charger_providers.split(",") if p.strip()]
        if self.providers == "mock":
            return ["mock"]
        return ["google_places", "open_charge_map"]

    @property
    def effective_api_token(self) -> str:
        if self.api_token:
            return self.api_token
        # Convenience for the keyless demo only. Real setups must set API_TOKEN.
        return "dev-token" if self.providers == "mock" else ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
