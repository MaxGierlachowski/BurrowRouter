"""Shared helpers for Google Places API (New)."""

import math
from typing import Any

import httpx

from app.providers.health import Health, ProviderError

SEARCH_TEXT = "https://places.googleapis.com/v1/places:searchText"
NAME = "google_places"


def rectangle(lat: float, lon: float, radius_m: float) -> dict[str, Any]:
    dlat = radius_m / 111_000
    dlon = radius_m / (111_000 * max(0.1, math.cos(math.radians(lat))))
    return {
        "rectangle": {
            "low": {"latitude": lat - dlat, "longitude": lon - dlon},
            "high": {"latitude": lat + dlat, "longitude": lon + dlon},
        }
    }


async def search_text(
    client: httpx.AsyncClient, key: str, health: Health, body: dict[str, Any], field_mask: str
) -> list[dict[str, Any]]:
    health.spend(NAME)
    headers = {"X-Goog-Api-Key": key, "X-Goog-FieldMask": field_mask, "Content-Type": "application/json"}
    try:
        r = await client.post(SEARCH_TEXT, json=body, headers=headers)
    except httpx.HTTPError as exc:
        health.error(NAME, type(exc).__name__)
        raise ProviderError(NAME, "network", "Google Places nicht erreichbar.")
    if r.status_code in (401, 403):
        health.error(NAME, str(r.status_code))
        raise ProviderError(NAME, "auth", "Google Places: API-Key ungültig oder API nicht aktiviert.")
    if r.status_code == 429:
        health.error(NAME, "429")
        raise ProviderError(NAME, "quota", "Google Places: Kontingent erschöpft.")
    if r.status_code != 200:
        health.error(NAME, str(r.status_code))
        raise ProviderError(NAME, "http", f"Google Places Fehler {r.status_code}.")
    health.ok(NAME)
    return r.json().get("places", [])  # type: ignore[no-any-return]
