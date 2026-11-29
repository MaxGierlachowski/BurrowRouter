"""Record real provider responses as contract test fixtures (needs real keys, costs a few requests).

    cd backend && RECORD_FIXTURES=1 uv run python ../scripts/record_fixtures.py

Uses only public places (Wien Zentrum, Ansfelden, München), never the car or your home.
Review the files before committing.
"""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import Settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.providers.chargers.google_places import FIELDS as EV_FIELDS  # noqa: E402
from app.providers.health import Health  # noqa: E402
from app.providers.places.google_places import FIELDS as PLACE_FIELDS  # noqa: E402
from app.providers.routing.base import LegRequest  # noqa: E402
from app.providers.routing.tomtom import BASE, TomTomRouting  # noqa: E402
from app.vehicle_profile import load_profile  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "backend" / "fixtures" / "recorded"


def save(name: str, data: object) -> None:
    text = json.dumps(data, indent=1, ensure_ascii=False)
    for secret in (s.tomtom_api_key, s.google_maps_api_key, s.ocm_api_key):
        if secret:
            text = text.replace(secret, "REDACTED")
    (OUT / name).write_text(text)
    print("wrote", name)


s = Settings()


async def main() -> None:
    if os.environ.get("RECORD_FIXTURES") != "1":
        raise SystemExit("Set RECORD_FIXTURES=1 to confirm (uses paid API requests).")
    profile = load_profile(s.vehicle_profile_path)
    async with httpx.AsyncClient(timeout=30) as client:
        if s.tomtom_api_key:
            tt = TomTomRouting(s.tomtom_api_key, profile, Health(Database(":memory:")), client)
            req = LegRequest(
                origin=(48.2082, 16.3738),
                destination=(48.1351, 11.582),
                start_kwh=profile.soc_to_kwh(30),
                min_kwh_at_destination=profile.soc_to_kwh(15),
                min_kwh_at_stop=profile.soc_to_kwh(10),
                max_charge_kwh=profile.soc_to_kwh(80),
                depart_at=datetime.now(UTC),
                min_charger_kw=100,
                temp_c=10,
            )
            url = f"{BASE}/calculateLongDistanceEVRoute/48.2082,16.3738:48.1351,11.5820/json"
            r = await client.post(url, params=tt.params(req), json=tt.body(req))
            save("tomtom_ldevr.json", r.json())
            g = await client.get(
                "https://api.tomtom.com/search/2/geocode/graz.json",
                params={"key": s.tomtom_api_key, "limit": 5, "language": "de-DE"},
            )
            save("tomtom_geocode.json", g.json())
        if s.google_maps_api_key:
            headers = {"X-Goog-Api-Key": s.google_maps_api_key, "Content-Type": "application/json"}
            box = {
                "rectangle": {
                    "low": {"latitude": 48.19, "longitude": 14.27},
                    "high": {"latitude": 48.22, "longitude": 14.31},
                }
            }
            ev = await client.post(
                "https://places.googleapis.com/v1/places:searchText",
                headers={**headers, "X-Goog-FieldMask": EV_FIELDS},
                json={
                    "textQuery": "EV charging station",
                    "includedType": "electric_vehicle_charging_station",
                    "strictTypeFiltering": True,
                    "locationRestriction": box,
                    "pageSize": 5,
                },
            )
            save("google_places_ev.json", ev.json())
            am = await client.post(
                "https://places.googleapis.com/v1/places:searchText",
                headers={**headers, "X-Goog-FieldMask": PLACE_FIELDS},
                json={"textQuery": "McDonald's", "locationRestriction": box, "pageSize": 5},
            )
            save("google_places_amenity.json", am.json())
        if s.ocm_api_key:
            o = await client.get(
                "https://api.openchargemap.io/v3/poi",
                params={
                    "latitude": 48.08,
                    "longitude": 14.06,
                    "distance": 3,
                    "distanceunit": "km",
                    "maxresults": 5,
                    "compact": "false",
                    "verbose": "false",
                },
                headers={"X-API-Key": s.ocm_api_key, "User-Agent": "ps4-route/0.1"},
            )
            save("ocm_poi.json", o.json())


asyncio.run(main())
