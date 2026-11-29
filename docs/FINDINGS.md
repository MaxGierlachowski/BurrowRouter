# Phase 0: Annahmen geprüft

Stand: 29.11.2026. Geprüft anhand von Quellcode, offizieller Doku und (wo ohne Key möglich) echten HTTP-Antworten.
Legende: **bestätigt** = in Quellcode oder offizieller Doku gelesen, **unbestätigt** = Sekundärquelle oder eigene Schlussfolgerung.

## Zusammenfassung

| # | Annahme | Ergebnis |
|---|---|---|
| 1 | `unofficial-polestar-api` unterstützt den Polestar 4 über C3 | **stimmt**, Version 0.3.3 gepinnt. Einige Funktionen fehlen beim PS4 (OTA, Ampere-Limit, Pre-Cleaning), für uns irrelevant |
| 2 | TomTom LDEVR kann keine Waypoints | **falsch**: bis 150 Waypoints, Ladepark als Waypoint möglich. Wir splitten trotzdem in Legs (siehe DECISIONS) |
| 3 | Google Places liefert Live-Verfügbarkeit in `evChargeOptions` | **stimmt**, aber teuerste SKU und praktisch kein Caching erlaubt |
| 4 | ladestellen.at ist sauber nutzbar | **nur mit Einschränkungen**: kostenlose API, aber Registrierung, domaingebundener Key, Vertragsstrafe 10.000 €, Berichtspflichten. Provider weggelassen |
| 5 | Open Charge Map als statischer Fallback | **stimmt**, Key nötig, keine Live-Daten |
| 6 | Google Maps URL mit Waypoints | **stimmt**: 3 Waypoints in mobilen Browsern, sonst 9, URL max. 2.048 Zeichen |
| 7 | Polestar 4 Daten | 94 kWh netto, 200 kW DC, 11 kW AC (22 kW optional). Ladekurve und Autobahnverbrauch nur aus Schätzquellen |

Keine Kernannahme war komplett falsch, daher ohne Stopp weiter mit Phase 1.

## 1. Polestar: `unofficial-polestar-api`

Quelle: Wheel `unofficial_polestar_api-0.3.3` von PyPI (Repo `kildahldev/unofficial-polestar-api`), Quellcode gelesen.
Verfügbare Versionen: 0.1.0, 0.2.0, 0.3.0, 0.3.1, 0.3.3. Gepinnt: `unofficial-polestar-api==0.3.3` (Abhängigkeiten `grpclib`, `httpx`, Python ≥ 3.12).

**Nutzung** (bestätigt, `client.py`): wie im Auftrag beschrieben. `async with PolestarApi(email, password, token_store=...)`
ruft `async_init()` (OIDC Login mit PKCE, danach Discovery des C3 gRPC Endpunkts), `get_vehicles()` liefert `Vehicle` Objekte
mit `vin`, `model_name`, `model_year`, `registration_no`.

**Battery** (`models/battery.py`, Protobuf Felder): `timestamp` (seconds, nanos), `charge_level` (%), `range_km`, `range_miles`,
`avg_consumption`, `time_to_full`, `time_to_target`, `time_to_min_soc`, `charger_connection_status`
(UNSPECIFIED, CONNECTED, DISCONNECTED, FAULT), `charging_status` (UNSPECIFIED, CHARGING, IDLE, SCHEDULED, DISCHARGING, ERROR,
SMART_CHARGING, DONE, SMART_CHARGING_PAUSED), `charging_type` (NONE, AC, DC, WIRELESS), `power_watts`, `current_amps`,
`voltage_volts`, diverse Verbrauchszähler, `charger_power_status`. Einheit von `time_to_target` ist im Code nicht dokumentiert,
wir nehmen Minuten an (markiert).

**Location** (`models/common.py`): `timestamp`, `coordinate {latitude, longitude}`, `altitude`, `heading`, `speed`.
`get_location()` (zuletzt bekannt) und `get_parked_location()`.

**Availability** (`models/availability.py`): `availability_status` (AVAILABLE, UNAVAILABLE), `unavailable_reason`
(NO_INTERNET, POWER_SAVING_MODE, CAR_IN_USE, OTA_INSTALLATION_IN_PROGRESS, …), `usage_mode`.

**Weitere Leseaufrufe**: `get_target_soc()` (Ladeziel), `get_weather()` (Temperatur am Auto), `get_odometer()`, `get_health()`.
Schreibend (von uns nicht genutzt außer optional Ladeziel): Klima, Schlösser, `set_target_soc(level, setting_type)`, `wakeup()`.

**Streams** (bestätigt): `stream_battery()`, `stream_location()`, `stream_exterior()` u. a. Das sind gRPC Server-Streams zur
Polestar Cloud, nicht zum Auto. Wir nutzen den Battery-Stream mit Reconnect und Backoff, Polling bleibt Fallback.

**Login und Token Refresh** (`auth.py`): OIDC Discovery, PKCE, Login per Formular (auch Keycloak Variante). Tokens in einem
`TokenStore` (wir nutzen `FileTokenStore` im Datenverzeichnis, Dateirechte 0600). Abgelaufenes Access Token: Refresh Token,
danach kompletter Re-Login mit gespeicherten Credentials.

**Fehler** (`exceptions.py`): `PolestarError` → `AuthError` (falsches Passwort), `TokenExpiredError`, `MfaRequiredError`
(2FA verlangt, wird nicht unterstützt), `ApiError`, `NetworkError`, `VehicleUnavailableError`. gRPC Fehler kommen teils als
`grpclib.exceptions.GRPCError` durch (Retry nur für transiente Status, `grpc.py`), Netzwerkfehler als `OSError`.

**12V-Batterie**: README des Autors: Die Bibliothek spricht nur mit der Polestar Cloud, pollt im HA-Modul alle 10 Minuten und hält
Streams offen. Ob das die 12V-Batterie belastet, ist unklar. Wir pollen nie öfter als `VEHICLE_POLL_INTERVAL_S` (600 s),
manuell frühestens nach 60 s, und rufen nie `wakeup()` auf.

**Polestar 4 Support**: README nennt PS4 explizit bei Einschränkungen („amp limit appears to be unavailable on Polestar 4“,
OTA und Pre-Cleaning ebenfalls). Batterie, Standort, Ladestatus sind nicht eingeschränkt. Ein echter Lauf mit unseren
Zugangsdaten steht noch aus: `scripts/smoke_polestar.py`.

## 2. TomTom Long Distance EV Routing

Quellen: https://docs.tomtom.com/long-distance-ev-routing-api/documentation/tomtom-maps/long-distance-ev-routing (Service
Version 1), https://docs.tomtom.com/pricing. Die alte Adresse unter developer.tomtom.com/routing-api leitet um bzw. ist 404.

- **Aufruf**: `POST https://api.tomtom.com/routing/1/calculateLongDistanceEVRoute/{lat,lon:lat,lon[:…]}/json?key=…`, Body Pflicht.
- **Pflichtparameter**: `vehicleEngineType=electric`, `currentChargeInkWh`, `minChargeAtDestinationInkWh` (< max),
  `minChargeAtChargingStopsInkWh`, `constantSpeedConsumptionInkWhPerHundredkm` (1 bis 25 Paare `speed,kWh`, durch `:` getrennt,
  Verbrauch bei der höchsten Geschwindigkeit ≥ dem bei der zweithöchsten). `maxChargeInkWh` ist formal optional, muss aber
  zusammen mit `currentChargeInkWh` angegeben werden.
- **Optional**: `auxiliaryPowerInkW`, `criticalMinChargeAtDestinationInkWh`, `chargingStopsStrategy`, Effizienzparameter,
  `departAt`/`arriveAt`, `avoid` (tollRoads, motorways, ferries, borderCrossings, …), `traffic` (nur true), `routeType` (nur fastest).
- **Body** `chargingParameters`: `batteryCurve` (max. 20 Punkte `stateOfChargeInkWh`, `maxPowerInkW`),
  `batteryCurveInterpolation` (`piecewiseLinear` verlangt ersten Punkt bei 0 kWh), `chargingConnectors[]` mit `currentType`
  (AC1, AC3, DC), `plugTypes`, `efficiency`, `baseLoadInkW`, `maxPowerInkW`, `chargingTimeOffsetInSec` (Default 60).
  **Abweichungen zum Auftrag**: CCS2 heißt `Combo_to_IEC_62196_Type_2_Base`, Typ 2 `IEC_62196_Type_2_Outlet` bzw.
  `IEC_62196_Type_2_Connector_Cable_Attached`. Es gibt `chargingTimeOffsetInSec`, nicht `…InMin`.
- **Waypoints**: unterstützt („The maximum allowed number of waypoints is 150“), mit `chargingWaypoints` sogar als fixierter
  Ladepark (aber nur mit TomTom `chargingParkId`). Keine widersprüchliche Stelle in der aktuellen Doku gefunden.
- **Ausschlüsse**: `avoidChargingParks` (≤ 50 UUIDs), `avoidChargingParkOperators`, `preferChargingParkOperators` (Format der
  Operator-Werte unbestätigt). **Kein Parameter für eine Mindestladeleistung** und **keiner für ein maximales Ladeziel** gefunden.
- **Antwort**: `routes[0].summary` (`lengthInMeters`, `travelTimeInSeconds` inkl. Laden, `totalChargingTimeInSeconds`,
  `remainingChargeAtArrivalInkWh`, `batteryConsumptionInkWh`). Jeder Ladestopp beendet einen Leg; `legs[].summary.chargingInformationAtEndOfLeg`
  enthält `targetChargeInkWh` (Abfahrtsladung), `chargingTimeInSeconds`, `chargingParkUuid`, `chargingParkExternalId`,
  `chargingParkName`, `chargingParkOperatorName`, `chargingParkLocation.coordinate`, `chargingParkPowerInkW`,
  `chargingConnectionInfo {chargingPlugType, chargingCurrentType, chargingPowerInkW}`, `chargingStopType`. Ankunftsladung am
  Stopp ist `remainingChargeAtArrivalInkWh` des Legs. Geometrie in `legs[].points[]` (latitude/longitude).
- **Ladekurve**: TomTom rechnet die Ladezeit aus unserer `batteryCurve` und der Ladeparkleistung, also mit der Kurve des Autos.
- **Fehler**: JSON `detailedError {code, message}` mit Codes `NO_ROUTE_FOUND`, `MAP_MATCHING_FAILURE`, `BAD_INPUT`,
  `COMPUTE_TIME_LIMIT_EXCEEDED`; 403/429 kommen als XML. HTTP Status für `NO_ROUTE_FOUND` nicht dokumentiert (vermutlich 400).
- **Limits**: 150 Waypoints, Body 10 MB; keine dokumentierte Maximaldistanz.
- **Preise** (pro Monat, kontoweit): LDEVR 2.500 Anfragen frei, danach 6,00 pro 1.000 (Währung im Rechner EUR/USD umschaltbar).
  Routing API 20.000 frei, 1,00 pro 1.000. Geocoding 20.000 frei. Auf dem Free Tier werden Anfragen über dem Kontingent blockiert.

## 3. Google Places API (New)

Quellen: https://developers.google.com/maps/documentation/places/web-service/text-search, …/reference/rest/v1/places,
…/search-along-route, …/policies, https://developers.google.com/maps/billing-and-pricing/pricing,
https://cloud.google.com/maps-platform/terms/maps-service-terms (Stand Nov. 2026).

- **Text Search** `POST https://places.googleapis.com/v1/places:searchText` mit `X-Goog-Api-Key` und Pflicht-Header
  `X-Goog-FieldMask`. Filter `includedType=electric_vehicle_charging_station`, `strictTypeFiltering`, `evOptions
  {minimumChargingRateKw, connectorTypes}`, `locationRestriction` (nur Rechteck), `pageSize` ≤ 20, max. 60 Ergebnisse.
- **Nearby Search** kennt keine `evOptions` und keine Paginierung, daher nutzen wir Text Search.
- **`evChargeOptions`**: `connectorCount`, `connectorAggregation[] {type, maxChargeRateKw, count, availableCount,
  outOfServiceCount, availabilityLastUpdateTime}`. Steckertypen `EV_CONNECTOR_TYPE_CCS_COMBO_2`, `…_TYPE_2`, `…_CHADEMO`, …
- **Search Along Route**: `searchAlongRouteParameters.polyline.encodedPolyline`, nur Text Search, Ergebnisse nur nach Umweg
  gewichtet, kein Umweg-Feld (selbst aus `routingSummaries` berechnen). Keine dokumentierte Maximallänge. Wir nutzen stattdessen
  Rechtecke entlang der Route, weil das für alle Provider gleich funktioniert.
- **Kosten**: Sobald `evChargeOptions` in der Field Mask steht, wird Text Search als **Enterprise + Atmosphere** abgerechnet:
  1.000 Anfragen pro Monat frei, danach 40 USD pro 1.000. Öffnungszeiten (für Amenities) sind Enterprise: 1.000 frei, 35 USD pro 1.000.
- **Speichern**: `place_id` darf unbegrenzt gespeichert werden, Koordinaten höchstens 30 Tage, **alle anderen Inhalte gar nicht**
  („must not pre-fetch, cache, or store Places API content beyond the allowed exceptions“).
- **Anzeige**: Places Inhalte dürfen nicht mit einer Nicht-Google-Karte verwendet werden (§15.2). Attribution „Google Maps“.
- Nicht geprüft: abweichende Bedingungen für Kunden im EWR.

## 4. ladestellen.at (E-Control)

Quellen: Antwort von `https://api.e-control.at/charge/1.0/v3/api-docs` ohne Key (HTTP 401 mit Hinweistext), Quellcode der
Home Assistant Integration https://github.com/prusuino/ha_austrian_charging_stations (`const.py`, `coordinator.py`),
Nutzungsbedingungen aus dem Bundle von https://admin.ladestellen.at.

- **Zugang**: öffentliche, kostenlose API, aber nur nach Registrierung unter admin.ladestellen.at mit Annahme der
  Nutzungsbedingungen. Key per E-Mail, gebunden an eine Domain, die per `Referer` Header geprüft wird. Doku nur mit Key.
- **Endpunkte** (aus der HA Integration): Basis `https://api.e-control.at/charge/1.0`, Header `apiKey` und `Referer`.
  `GET /search?latitude=&longitude=` (ca. 100 nächste Stationen inkl. Live-Status der Punkte),
  `GET /countries/{c}/operators/{op}/stations/{id}/points` (Punkte mit Status `AVAILABLE`, `CHARGING`, `OUTOFORDER`, …).
- **Kein Datenexport** auf data.gv.at (nur städtische Datensätze von Graz, Wien, Linz).
- **Nutzungsbedingungen**: Go-Live Meldung an E-Control, Logo und „Datenquelle: E-Control“ anzeigen, Daten unverändert
  darstellen, keine Weitergabe oder Caching als Datensatz, max. 2.500 Anfragen pro Stunde, quartalsweise Nutzungsstatistik,
  **Vertragsstrafe 10.000 € pro Verstoß**. Eine OSM-Freigabe nennt CC BY 4.0, was den API-Bedingungen widerspricht (unklar).
- **Entscheidung**: Provider weggelassen. Für ein privates Projekt sind Domainbindung, Berichtspflicht und die Strafklausel
  unverhältnismäßig. Wenn ihr ihn wollt: E-Mail an support@ladestellen.at, ob die Pflichten für eine nicht öffentliche App gelten.

## 5. Open Charge Map

Quellen: https://github.com/openchargemap/ocm-docs (OpenAPI Spec), Servercode ocm-system, https://openchargemap.org/site/about/terms,
Live-Aufruf ohne Key (HTTP 403 „You must specify an API key“).

- `GET https://api.openchargemap.io/v3/poi`, Key per `X-API-Key` Header oder `key=` Parameter, eigener User-Agent erbeten.
- Parameter: `latitude`, `longitude`, `distance`, `distanceunit` (Default Meilen!), `boundingbox=(lat,lng),(lat2,lng2)`,
  `polyline`, `maxresults`, `connectiontypeid`, `minpowerkw`, `countrycode`, `compact`, `verbose`.
- Steckertypen: CCS (Type 2) = 33, Type 2 Buchse = 25, Type 2 Kabel = 1036, CHAdeMO = 2.
- Keine Echtzeit-Verfügbarkeit (Status ist crowd-sourced). Lizenz CC BY 4.0 bzw. je Datenquelle, Attribution nötig.
- Kein numerisches Rate Limit, Fair Use.

## 6. Google Maps URLs

Quelle: https://developers.google.com/maps/documentation/urls/get-started

- `https://www.google.com/maps/dir/?api=1&origin=…&destination=…&waypoints=…&travelmode=driving`
- „up to three waypoints supported on mobile browsers, and a maximum of nine waypoints supported otherwise“. Waypoints werden
  in manchen Google Produkten ignoriert.
- Pipe als `%7C`, Komma als `%2C`, URL max. 2.048 Zeichen.
- `origin_place_id`, `destination_place_id`, `waypoint_place_ids` möglich (wir nutzen Koordinaten, weil nicht jede Station eine
  Google `place_id` hat).
- `dir_action=navigate` startet Navigation oder Vorschau; ob es mit Waypoints funktioniert, ist nicht dokumentiert. Wir setzen es
  nur beim Link „Nur nächsten Stopp navigieren“.
- Default `MAPS_MAX_WAYPOINTS=9` (Link öffnet die Google Maps App). Wird der Link im Browser geöffnet, auf 3 stellen.

## 7. Polestar 4 Fahrzeugdaten

Quellen: ev-database.org (Long Range Single/Dual Motor MY24 bis 26, SUV MY27), polestar.com/uk/polestar-4/range-and-charging,
MY27 Broschüre, EVKX Modellkurven, Top Gear Dauertest (Dual Motor).

- Batterie 100 kWh brutto, **94 kWh nutzbar** (bestätigt, ev-database). MY27 hat denselben Akku.
- DC bis **200 kW**, 10 bis 80 % in ca. 30 min (Polestar). AC **11 kW**, 22 kW optional. Stecker CCS2 und Typ 2.
- WLTP Dual Motor 19,0 bis 21,7 kWh/100 km (Polestar UK).
- Ladekurve: nur EVKX Modell (unbestätigt), Top Gear sah real nur ca. 125 kW Spitze. Im Profil die EVKX Kurve, ergibt mit
  unserem Modell 29 min für 10 bis 80 %.
- Autobahnverbrauch Dual Motor (unbestätigt): ca. 23 kWh/100 km bei 120 km/h, 25 bis 26 bei 130 km/h (Extrapolation), Winter ca. 27.
- Alles steht in `backend/vehicle_profile.yaml` und ist dort mit `ANNAHME, bitte verifizieren` markiert.

## Offene Punkte

1. Echter Polestar Lauf mit `scripts/smoke_polestar.py` (Feldbelegung, Einheit von `time_to_target`, Verhalten bei 2FA).
2. Echte TomTom und Google Antworten mit `scripts/record_fixtures.py` aufnehmen und die synthetischen Fixtures ersetzen.
3. Format der Operator-Werte für `avoidChargingParkOperators` (Name oder ID).
4. Ob `dir_action=navigate` zusammen mit Waypoints im Auto (Google built-in) funktioniert.
