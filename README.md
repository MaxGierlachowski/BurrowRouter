# PS4 Route

Persönlicher EV-Routenplaner für unseren Polestar 4: Akkustand live vom Auto, Route mit Ladestopps und Ankunfts-SoC,
Ladesäulen mit Live-Verfügbarkeit, Anpassungen per Chat („Ladestopp bei einem McDonald's ungefähr nach der Hälfte“) und
Übergabe an Google Maps.

Backend: Python 3.12, FastAPI, SQLite (`backend/`). App: Expo, React Native, TypeScript (`mobile/`).
Ohne einen einzigen Key läuft alles im Mock-Modus.

> **Hinweis:** Die Polestar Anbindung nutzt die inoffizielle Bibliothek `unofficial-polestar-api`. Sie kann jederzeit brechen,
> Nutzung auf eigenes Risiko. Die App liest nur und weckt das Auto nie auf.

## Loslegen

1. **Keys besorgen** (optional, für den echten Modus): Polestar ID (E-Mail und Passwort, ohne 2FA),
   [TomTom](https://developer.tomtom.com) (Long Distance EV Routing, Geocoding),
   [Google Cloud](https://console.cloud.google.com) (Places API (New), Maps SDK for Android und iOS),
   [Open Charge Map](https://openchargemap.org) (Profil → My apps), [Anthropic](https://console.anthropic.com).
2. **`.env` füllen**: `cp .env.example .env`, dann `API_TOKEN` setzen (`openssl rand -hex 32`) und für echte Daten
   `PROVIDERS=real` plus die Keys eintragen. Fürs Ausprobieren reicht `PROVIDERS=mock`.
3. **Backend starten**: `docker compose up --build` (oder ohne Docker: `cd backend && uv sync && uv run uvicorn app.main:app --host 0.0.0.0`).
   Test: `curl http://localhost:8000/health`, API Doku unter `http://localhost:8000/docs`.
4. **Polestar prüfen** (echter Modus): `cd backend && uv run python ../scripts/smoke_polestar.py`.
5. **App starten**: `cd mobile && npm install && npx expo start`.
6. **Mit dem Handy verbinden**: Handy und Rechner im selben WLAN, Expo Go öffnen und QR-Code scannen
   (unterwegs: `npx expo start --tunnel`). In der App unter Einstellungen Backend-URL (z. B. `http://192.168.1.20:8000`)
   und Token eintragen, „Speichern und testen“.
7. **Google Karte auf dem Handy**: Für `PROVIDER_GOOGLE` braucht es einen Development Build mit Keys:
   `GOOGLE_MAPS_ANDROID_KEY=… GOOGLE_MAPS_IOS_KEY=… npx expo run:android` (bzw. `run:ios` oder `eas build --profile development`).
8. **Von außen erreichbar machen** (Homelab): Reverse Proxy mit HTTPS davor, z. B. Caddy:
   ```
   ps4route.example.at {
       reverse_proxy 127.0.0.1:8000
   }
   ```
9. **Tests**: `make test` (Backend und App, ohne Netzwerk und Keys), `make lint`.

## Demo im Mock-Modus

Mock-Auto steht in Wien Floridsdorf mit 80 %. „Zagreb“ eingeben → Plan mit einem Stopp in Maribor. Im Chat
„Plane mir einen Ladestopp bei einem McDonald's ungefähr nach der Hälfte“, Diff ansehen, Übernehmen. „In Google Maps starten“.
Live-Modus testen: Plan aktivieren, dann
`curl -X POST localhost:8000/dev/mock-vehicle -H "Authorization: Bearer dev-token" -H 'Content-Type: application/json' -d '{"soc_percent": 40, "lat": 47.1, "lon": 15.7}'`.

## Bekannte Grenzen

- Polestar: 2FA-Konten werden nicht unterstützt. Einheit von „Zeit bis Ladeziel“ ist angenommen (Minuten).
- Mock-Routing nutzt einen kleinen Straßengraphen und einen einfachen Greedy, die Stoppwahl ist schlechter als bei TomTom.
- Vertragstests laufen gegen Fixtures, die aus der Doku gebaut sind; echte Antworten mit `scripts/record_fixtures.py` aufnehmen.
- Alternativen zeigen ein geschätztes Zeitdelta; echte Ersetzungen rechnen den Plan neu.
- ladestellen.at ist nicht angebunden (Nutzungsbedingungen, siehe `docs/FINDINGS.md`).
- Google Maps Links: höchstens 9 Waypoints in der App, 3 im mobilen Browser (`MAPS_MAX_WAYPOINTS`); längere Routen werden in Teile geteilt.
- Uhrzeiten werden in der Zeitzone des Handys angezeigt (Backend speichert UTC), nicht in der des Ziels.
- Keine Push-Benachrichtigungen, kein Hintergrund-Polling: Live-Hinweise erscheinen, solange der Plan offen ist.
- `TomTom avoidChargingParkOperators`: Format der Werte (Name oder ID) unbestätigt.

Mehr: `docs/FINDINGS.md` (Phase 0 mit Quellen), `docs/ARCHITECTURE.md`, `docs/DECISIONS.md`, `docs/PROGRESS.md`.
